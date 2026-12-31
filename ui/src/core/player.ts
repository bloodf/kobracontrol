// The camera's own player: fragmented MP4 from the plugin (camera.Relay, camera.FfmpegRelay, fmp4.py) into Media Source
// Extensions, so the printer's own stream needs no ffmpeg. WebKit (OrcaSlicer on macOS, Linux) gets ManagedMediaSource
// through srcObject: a MediaSource object URL never opens there from the page's file:// origin. Chromium (WebView2)
// gets MediaSource.
type MS = typeof MediaSource;
const W = window as unknown as { ManagedMediaSource?: MS; MediaSource?: MS };
const Source = (): MS | undefined => W.ManagedMediaSource ?? W.MediaSource;
const LIVE_LAG_S = 1.0, KEEP_S = 10, MAX_QUEUE = 150, OPEN_MS = 5000;   // 150 messages: 5 s of 30 fps sent one by one
// Back to live, LIVE_AHEAD_S before the end: three frames of a 6.67 fps stream to play (0.1 s left none, and WebKitGTK
// stayed at readyState 2). Media that keeps coming while the picture stays still for STUCK_MS: this web view can't play
// the stream, the plugin's ffmpeg takes over. A pause in the media longer than GAP_MS starts that count again (#248).
const LIVE_AHEAD_S = 0.5, STUCK_MS = 10000, GAP_MS = 2000;

/** The page can play the Kobra X stream (H.264 High) itself; sent in every lease. */
export function playable(): boolean {
  try { return Source()?.isTypeSupported('video/mp4; codecs="avc1.640028"') === true; } catch { return false; }
}

const bytes = (b64: string): Uint8Array<ArrayBuffer> => Uint8Array.from(atob(b64), c => c.charCodeAt(0));
interface Part { buf: Uint8Array<ArrayBuffer>; key: boolean; init?: boolean }
export interface PlayerEvents {
  playing: () => void;   // frames are on screen
  // This stream can't be played here: the plugin falls back to ffmpeg. stuck: media kept coming and the picture never
  // moved, which this web view will do again with this stream, so the plugin keeps ffmpeg for the camera session (#248).
  failed: (stuck: boolean) => void;
  reset: () => void;     // fragments but no init segment (the page reloaded): ask the plugin for it again
}

export class Player {
  private ms: MediaSource | null = null;
  private sb: SourceBuffer | null = null;
  private queue: Part[] = [];
  private url = '';
  private waitKey = true;     // after an init or dropped fragments the decoder can only start at a keyframe
  private askedReset = false;
  private openTimer = 0;
  private jumped = false;   // sent back to live and not played since: not again, or each append seeks while it starts
  private seen = 0;         // where the picture was last seen (or sent back to)
  private since = 0;        // when it last moved, or media came after a pause; 0: no media yet
  private mediaAt = 0;      // when the last media came
  private readonly onError = () => this.fail(false);
  private readonly video: HTMLVideoElement;
  private readonly on: PlayerEvents;
  constructor(video: HTMLVideoElement, on: PlayerEvents) {   // plain fields: node --test strips types only
    this.video = video; this.on = on;
    video.addEventListener('playing', () => { if (this.ms) on.playing(); });
    video.addEventListener('error', this.onError);
  }

  /** A new stream (first start, reconnect, new token, a page reload): a fresh MediaSource, the init segment first. */
  init(codec: string, init: string): void {
    this.close();
    const S = Source();
    if (!S) { this.on.failed(false); return; }
    const ms = new S();
    this.ms = ms;
    this.queue = [{ buf: bytes(init), key: true, init: true }];
    this.waitKey = true; this.askedReset = false;
    this.jumped = false; this.seen = this.since = this.mediaAt = 0;
    const ended = () => { if (this.ms === ms) this.fail(false); };   // closed by anyone but close()
    this.openTimer = window.setTimeout(() => { if (this.ms === ms && !this.sb) this.fail(false); }, OPEN_MS);   // never opened
    ms.addEventListener('sourceopen', () => {
      if (this.ms !== ms) return;
      window.clearTimeout(this.openTimer);
      try { this.sb = ms.addSourceBuffer(`video/mp4; codecs="${codec}"`); } catch { this.fail(false); return; }
      this.sb.mode = 'segments';
      this.sb.addEventListener('updateend', () => this.pump());
      this.sb.addEventListener('error', this.onError);
      ms.addEventListener('sourceclose', ended);
      ms.addEventListener('sourceended', ended);
      this.pump();
    }, { once: true });
    const v = this.video;
    v.disableRemotePlayback = true;   // ManagedMediaSource opens only without AirPlay
    if (S === W.ManagedMediaSource && 'srcObject' in v) v.srcObject = ms as unknown as MediaProvider;
    else v.src = this.url = URL.createObjectURL(ms);
  }

  append(data: string, key: boolean): void {
    if (!this.ms) {
      if (!this.askedReset) { this.askedReset = true; this.on.reset(); }
      return;
    }
    if (this.waitKey && !key) return;
    this.waitKey = false;
    const now = performance.now();
    if (!this.mediaAt || now - this.mediaAt > GAP_MS) this.since = now;   // the first media, or after a pause: no reason to have moved
    this.mediaAt = now;
    if (this.queue.length >= MAX_QUEUE) {   // too far behind: keep only a not yet appended init segment
      this.queue = this.queue.filter(p => p.init); this.waitKey = !key; if (!key) return;
    }
    this.queue.push({ buf: bytes(data), key });
    this.pump();
  }

  private pump(): void {
    const sb = this.sb, v = this.video;
    if (!sb || sb.updating || !this.ms || this.ms.readyState !== 'open') return;
    const b = sb.buffered, end = b.length ? b.end(b.length - 1) : 0, t = v.currentTime, now = performance.now();
    // It plays: past a seek's rounding, and after a jump past all that was buffered then. Moving inside that half second
    // is the jump's own doing: a web view that plays a frame or two after each jump and stalls again is still stuck (#248).
    if (t > this.seen + (this.jumped ? LIVE_AHEAD_S : 0) + 0.01) { this.seen = t; this.since = now; this.jumped = false; }
    else if (v.paused || document.hidden) this.since = now;   // not asked to play, or not on screen: not stuck
    else if (end && this.since && now - this.since > STUCK_MS) { this.fail(true); return; }
    if (end && end - t > LIVE_LAG_S && !this.jumped) {   // fell behind: back to live, inside what is buffered
      v.currentTime = this.seen = Math.max(b.start(b.length - 1), end - LIVE_AHEAD_S);
      this.jumped = true;
    }
    try {
      if (b.length && v.currentTime - b.start(0) > KEEP_S * 2) sb.remove(0, v.currentTime - KEEP_S);
      else if (this.queue.length) { sb.appendBuffer(this.queue[0].buf); this.queue.shift(); }   // shifted only once accepted
    } catch (e) {
      if ((e as DOMException)?.name !== 'QuotaExceededError') { this.fail(false); return; }
      if (b.length && v.currentTime - b.start(0) > 1) sb.remove(0, v.currentTime - 1);   // make room, then retry
      else { this.queue = this.queue.slice(1); this.dropToKey(); }
    }
    if (v.paused && end) void v.play().catch(() => {});
  }

  /** Skip queued fragments up to the next keyframe (the decoder can't use the ones in between). */
  private dropToKey(): void {
    const inits = this.queue.filter(p => p.init), media = this.queue.filter(p => !p.init);
    const k = media.findIndex(p => p.key);
    this.queue = [...inits, ...(k < 0 ? [] : media.slice(k))];   // an init not yet appended always stays
    this.waitKey = k < 0;
  }

  private fail(stuck: boolean): void {
    if (!this.ms) return;
    this.close();
    this.on.failed(stuck);
  }

  close(): void {
    window.clearTimeout(this.openTimer);
    this.ms = null; this.sb = null; this.queue = [];
    const v = this.video;
    v.removeAttribute('src'); v.srcObject = null; v.load();
    if (this.url) { URL.revokeObjectURL(this.url); this.url = ''; }
  }
}
