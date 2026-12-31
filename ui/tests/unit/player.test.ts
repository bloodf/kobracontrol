// The built-in camera player's live edge and its give-up rule (GitHub #248), on a scripted media stack: a 6.67 fps
// stream (a frame every 150 ms, one fragment per message, as Relay sends the Kobra X's) and a decoder that plays, starts
// late, or never moves (the Snap's WebKitGTK stayed at readyState 2 and never fired `playing`).
import { test } from 'node:test';
import assert from 'node:assert/strict';

let now = 0;   // ms: the page's clock (performance.now)
Object.defineProperty(performance, 'now', { value: () => now, configurable: true });
const page = globalThis as any;
page.window = globalThis;
page.document = { hidden: false };

class Ranges {
  private r: number[][];
  constructor(r: number[][]) { this.r = r; }
  get length() { return this.r.length; }
  start(i: number) { return this.r[i][0]; }
  end(i: number) { return this.r[i][1]; }
}
// A message is "start,duration" (s) of media, or "init". Appends finish on a later turn, as a SourceBuffer's do.
class FakeBuffer extends EventTarget {
  mode = ''; updating = false; ranges: number[][] = []; inits = 0;
  get buffered() { return new Ranges(this.ranges.map(r => [...r])); }
  appendBuffer(buf: Uint8Array) {
    this.updating = true;
    setImmediate(() => {
      const text = new TextDecoder().decode(buf);
      if (text === 'init') this.inits++;
      else {
        const [at, d] = text.split(',').map(Number), last = this.ranges[this.ranges.length - 1];
        if (last && Math.abs(last[1] - at) < 1e-6) last[1] = at + d; else this.ranges.push([at, at + d]);
      }
      this.updating = false;
      this.dispatchEvent(new Event('updateend'));
    });
  }
  remove(a: number, b: number) {
    this.ranges = this.ranges.map(([s, e]) => [s < b && s >= a ? Math.min(b, e) : s, e]).filter(([s, e]) => e > s);
    this.updating = true;
    setImmediate(() => { this.updating = false; this.dispatchEvent(new Event('updateend')); });
  }
}
class FakeSource extends EventTarget {
  readyState = 'closed'; sb: FakeBuffer | null = null;
  addSourceBuffer() { return (this.sb = new FakeBuffer()); }
  open() { this.readyState = 'open'; this.dispatchEvent(new Event('sourceopen')); }
}
page.ManagedMediaSource = FakeSource;

type Decoder = 'plays' | 'never' | { startsAfterMs: number } | { freezesAfterMs: number };
class FakeVideo extends EventTarget {
  t = 0; paused = true; seeks: number[] = []; disableRemotePlayback = false; source: FakeSource | null = null;
  playRefused = false; started = false; decoder: Decoder; private playingSince = -1;
  constructor(decoder: Decoder = 'plays') { super(); this.decoder = decoder; }
  get currentTime() { return this.t; }
  set currentTime(x: number) { this.t = x; this.seeks.push(x); }
  get srcObject() { return this.source; }
  set srcObject(ms: any) { this.source = ms; if (ms) setImmediate(() => ms.open()); }
  play() {
    if (this.playRefused) return Promise.reject(new Error('NotAllowedError'));
    if (this.paused) { this.paused = false; this.playingSince = now; }
    return Promise.resolve();
  }
  removeAttribute() {}
  load() { this.paused = true; this.t = 0; }
  /** The media clock: dt ms of wall time, played up to what is buffered at the current position. */
  tick(dt: number) {
    const d = this.decoder, sb = this.source?.sb;
    if (this.paused || !sb || d === 'never') return;
    if (typeof d === 'object' && 'startsAfterMs' in d && now - this.playingSince < d.startsAfterMs) return;
    if (typeof d === 'object' && 'freezesAfterMs' in d && now - this.playingSince >= d.freezesAfterMs) return;
    const r = sb.ranges.find(([s, e]) => this.t >= s - 1e-6 && this.t < e);
    if (!r) return;
    const was = this.t;
    this.t = Math.min(r[1], this.t + dt / 1000);
    if (this.t > was && !this.started) { this.started = true; this.dispatchEvent(new Event('playing')); }
  }
}

const { Player } = await import('../../src/core/player.ts');
const turn = () => new Promise(r => setImmediate(r));
const settle = async () => { for (let i = 0; i < 4; i++) await turn(); };
const msg = (s: string) => Buffer.from(s).toString('base64');
const LIVE = 1.1;   // the page's own live rule: at most LIVE_LAG_S behind, give or take a frame

/** A player fed the way Relay feeds it: init, then one 150 ms fragment every 150 ms of wall time from `at` s. */
async function run(video: FakeVideo, ms: number, opts: { at?: number, gapFromMs?: number, gapMs?: number, on?: Record<string, () => void> } = {}) {
  const events = { playing: 0, failed: 0, reset: 0 };
  const p = new Player(video as unknown as HTMLVideoElement, {
    playing: () => { events.playing++; }, failed: () => { events.failed++; opts.on?.failed?.(); }, reset: () => { events.reset++; },
  });
  p.init('avc1.64c028', msg('init'));
  await settle();
  let at = opts.at ?? 0, frames = 0;
  const failedAt: number[] = [];
  for (let t = 0; t < ms; t += 150) {
    now += 150;
    video.tick(150);
    const gap = opts.gapFromMs !== undefined && t >= opts.gapFromMs && t < opts.gapFromMs + (opts.gapMs ?? 0);
    if (!gap) {
      const was = events.failed;
      p.append(msg(at + ',0.15'), frames % 10 === 0);   // a keyframe every 1.5 s, as the reporter's stream
      at += 0.15; frames++;
      await settle();
      if (events.failed > was) failedAt.push(t);
    }
  }
  return { p, events, failedAt };
}

test('#248: a decoder that never starts is seeked to live once, then handed to ffmpeg once (not "Starting" for ever)', async () => {
  const v = new FakeVideo('never');
  const { events, failedAt } = await run(v, 20000);
  assert.ok(v.seeks.length <= 1, 'one jump back to live at most, not one per second: ' + v.seeks.map(s => s.toFixed(2)));
  assert.equal(events.failed, 1, 'video_error once');
  assert.ok(failedAt[0] >= 10000 && failedAt[0] <= 12000, 'after about 10 s of media: ' + failedAt[0]);
  assert.equal(events.playing, 0);
});

test('#248: the jump back to live leaves frames to play (a 6.67 fps stream has none 0.1 s before its end)', async () => {
  const v = new FakeVideo({ startsAfterMs: 3000 });   // a slow first start: data piles up meanwhile
  const { events } = await run(v, 12000);
  // one jump while it starts, one more once it played (it is 2 s behind live by then), none after
  assert.equal(v.seeks.length, 2, 'jumps: ' + v.seeks);
  const end = 1.05;   // what was buffered when it fell 1 s behind: seven frames
  assert.ok(v.seeks[0] <= end - 0.45, 'at least three frames ahead of the jump: ' + v.seeks[0]);
  assert.ok(events.playing >= 1 && events.failed === 0, JSON.stringify(events));
  const sb = v.source!.sb!, live = sb.ranges[sb.ranges.length - 1][1];
  assert.ok(live - v.t <= LIVE, 'it plays on, live: ' + v.t + ' of ' + live);
});

test('#248: the count starts with the first media, also on a page loaded a moment ago (its clock near 0)', async () => {
  now = 0;
  const v = new FakeVideo('never');
  v.paused = false; v.load = () => { v.t = 0; };   // a web view that says it plays from the start
  const { events, failedAt } = await run(v, 13000);
  assert.equal(events.failed, 1);
  assert.ok(failedAt[0] >= 10000 && failedAt[0] <= 11000, 'after about 10 s of media: ' + failedAt[0]);
});

test('#248: a stream that plays at 6.67 fps is never seeked nor given up', async () => {
  const v = new FakeVideo('plays');
  const { events } = await run(v, 20000);
  assert.deepEqual(v.seeks, []);
  assert.equal(events.failed, 0);
  assert.ok(events.playing >= 1);
});

test('#248: a pause in the data (the printer stalls, then sends again) is not a stuck player', async () => {
  const v = new FakeVideo('plays');
  const { events } = await run(v, 30000, { gapFromMs: 5000, gapMs: 15000 });
  assert.equal(events.failed, 0, 'no video_error after a 15 s gap');
});

test('#248: a picture that freezes while media keeps coming is handed to ffmpeg', async () => {
  const v = new FakeVideo({ freezesAfterMs: 4000 });
  const { events, failedAt } = await run(v, 20000);
  assert.equal(events.failed, 1);
  assert.ok(failedAt[0] >= 13500 && failedAt[0] <= 15500, 'about 10 s after it froze (at 4 s): ' + failedAt[0]);
});

test('#248: a paused player (play() refused) or a hidden page is not stuck', async () => {
  const v = new FakeVideo('never');
  v.playRefused = true;
  assert.equal((await run(v, 15000)).events.failed, 0, 'paused');
  page.document.hidden = true;
  try {
    assert.equal((await run(new FakeVideo('never'), 15000)).events.failed, 0, 'hidden');
  } finally { page.document.hidden = false; }
});

test('#248: a player attached mid-stream jumps into what is buffered, and a new stream starts the count again', async () => {
  const v = new FakeVideo('plays');
  const { events } = await run(v, 3000, { at: 523.4 });   // video_reset: the stream's own times, far from 0
  assert.equal(v.seeks.length, 1);
  assert.ok(v.seeks[0] >= 523.4, 'inside the buffered media: ' + v.seeks[0]);
  assert.equal(events.failed, 0);

  const w = new FakeVideo('never');
  const first = await run(w, 8000);   // 8 s stuck
  assert.equal(first.events.failed, 0);
  first.p.init('avc1.64c028', msg('init'));   // a reconnect or a new stream token: a fresh start
  await settle();
  let at = 0;
  for (let t = 0; t < 8000; t += 150) { now += 150; first.p.append(msg(at + ',0.15'), t === 0); at += 0.15; await settle(); }
  assert.equal(first.events.failed, 0, 'the count started over with the new stream');
});
