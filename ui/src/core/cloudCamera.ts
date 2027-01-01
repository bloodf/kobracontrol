// The Anycubic Cloud camera: the printer's picture over Agora, played into the page's own <video>. The plugin asks the
// cloud for a ticket (cloud_camera.py, order 1001) and hands over the Agora Web SDK (agora-rtc-sdk-ng, MIT), which is
// not part of this page: it is run once, on the first start, under the page's script nonce (the Device tab's CSP).
// Stopping only leaves the channel: the printer stops streaming once its last viewer is gone.
import type { EncryptionMode, IAgoraRTC, IAgoraRTCClient } from 'agora-rtc-sdk-ng';
import type { MessageKey } from './messages';

export interface AgoraTicket {
  kind: 'agora'; appid: string; channel: string; token: string | null; uid: number | string | null;
  printer_uid: number | string | null; encryption: { mode: string; key: string; salt: string };
}
/** The plugin's answer to cloud_camera: a ticket, or why there is none (nothing was sent to the printer). */
export type Ticket = AgoraTicket | { kind: 'lan' | 'none' | 'kvs' };
export type CloudCamState = 'off' | 'loading' | 'live' | 'error';
/** unsupported: no WebRTC in this web view (webrtcSupport); linux: the same on Linux, where most OrcaSlicer web views
 *  lack it (one that has it plays in a secure context, as on macOS); insecure: WebRTC is there but crypto.subtle is not,
 *  because the page is not a secure context or the web view lacks it anyway; Agora's join() needs it for the
 *  encrypted channel Anycubic hands out. OrcaSlicer on Windows loads the plugin tab with WebView2's NavigateToString,
 *  which drops the file:// base URL. The Device tab page (http://127.0.0.1, the bridge: printer agents off, the
 *  preset's host on the bridge) is a secure context. none: the printer
 *  has no camera; kvs: a camera type not supported yet; expired: the viewing token ran out (start again); nokey: the
 *  ticket names an encryption mode without its key or salt. */
export type CloudCamError = 'unsupported' | 'linux' | 'insecure' | 'none' | 'kvs' | 'sdk' | 'ticket' | 'join' | 'nokey' | 'timeout' | 'left' | 'network' | 'expired';
const CLOUD_WHY: Record<CloudCamError, MessageKey> = {
  unsupported: 'cam.cloud.unsupported', linux: 'cam.cloud.linux', insecure: 'cam.cloud.insecure', none: 'cam.cloud.none', kvs: 'cam.cloud.kvs', sdk: 'cam.cloud.sdk',
  ticket: 'cam.cloud.ticket', join: 'cam.cloud.join', nokey: 'cam.cloud.nokey', timeout: 'cam.cloud.timeout', left: 'cam.cloud.left', network: 'cam.cloud.network',
  expired: 'cam.cloud.expired',
};
/** The text of a reason. In the Device tab (core/host.ts deviceTab) the insecure one can't send anyone to the Device
 *  tab, so only LAN mode is left; web access never gets that far (the cloud camera stays in OrcaSlicer there). */
export const cloudWhy = (e: CloudCamError, inDeviceTab: boolean): MessageKey =>
  (e === 'insecure' && inDeviceTab ? 'cam.cloud.insecureHere' : CLOUD_WHY[e]);
export interface VideoReport { n: number; action: string; state: string; code: number | null }

declare global { interface Window { AgoraRTC?: IAgoraRTC } }
const NO_VIDEO_MS = 30000;   // no picture this long after starting: give up (what Anycubic's own app waits)

/** What the web view offers for the cloud camera (Settings > Diagnostics shows it). */
export function webrtcSupport(): { rtc: boolean; secure: boolean; subtle: boolean } {
  return { rtc: typeof RTCPeerConnection === 'function', secure: window.isSecureContext === true, subtle: !!globalThis.crypto?.subtle };
}
export const onLinux = (): boolean => /Linux/.test(navigator.userAgent) && !/Android/.test(navigator.userAgent);

/** The SDK, fetched in parts and run once under the nonce of the page's own scripts. */
const loaded = (): IAgoraRTC | undefined => window.AgoraRTC;   // a call: not narrowed away by the check before the run
// One load at a time, shared by every start: a Stop then Start during the download waits for it instead of asking the
// plugin again (one cloud_camera_sdk at a time: a second one is refused as busy). Forgotten when it fails.
let sdkLoad: Promise<IAgoraRTC> | null = null;
function sharedSdk(part: (n: number) => Promise<{ text: string; parts: number }>): Promise<IAgoraRTC> {
  sdkLoad ??= loadSdk(part).catch(e => { sdkLoad = null; throw e; });
  return sdkLoad;
}
// The ticket asked last: a new start waits for one still on its way (one cloud_camera at a time), then asks its own.
let ticketing: Promise<unknown> = Promise.resolve();
async function loadSdk(part: (n: number) => Promise<{ text: string; parts: number }>): Promise<IAgoraRTC> {
  if (loaded()) return loaded()!;
  let code = '', parts = 1;
  for (let i = 0; i < parts; i++) { const r = await part(i); code += r.text; parts = r.parts; }
  const el = document.createElement('script');
  const own = document.querySelector<HTMLScriptElement>('script[nonce]');   // Safari < 15.4: no .nonce, the attribute
  const nonce = own?.nonce || own?.getAttribute('nonce') || '';
  if (nonce) el.setAttribute('nonce', nonce);
  el.textContent = code;
  document.head.appendChild(el);
  el.remove();
  const rtc = loaded();
  if (!rtc) throw new Error('sdk');
  rtc.setLogLevel(4);   // errors only
  rtc.disableLogUpload();
  return rtc;
}

const b64bytes = (s: string): Uint8Array => Uint8Array.from(atob(s), c => c.charCodeAt(0));

export interface CloudCameraApi {
  sdk: (part: number) => Promise<{ text: string; parts: number }>;
  ticket: () => Promise<Ticket>;
}

export class CloudCamera {
  private client: IAgoraRTCClient | null = null;
  private timer = 0;
  private run = 0;   // the current start; a stop or a newer start makes an older one's callbacks do nothing
  private published = false;   // the printer published its picture in this run
  private lastN = 0;            // the newest video/report seen; startN: the newest one when this run asked for its ticket
  private startN = Infinity;
  private failedN = 0;          // the newest startCapture failure the printer reported
  private video: () => HTMLVideoElement | null;
  private api: CloudCameraApi;
  private onState: (s: CloudCamState, e?: CloudCamError, detail?: string) => void;
  // plain fields, not parameter properties: node --test strips the types of this file (tests/unit/cloud-camera.test.ts)
  constructor(video: () => HTMLVideoElement | null, api: CloudCameraApi,
              onState: (s: CloudCamState, e?: CloudCamError, detail?: string) => void) {
    this.video = video; this.api = api; this.onState = onState;
  }

  async start(): Promise<void> {
    const run = ++this.run;
    const can = webrtcSupport();
    if (!can.rtc) return this.onState('error', onLinux() ? 'linux' : 'unsupported');
    // the SDK's join() calls crypto.subtle for any encryption mode; without it the join fails after a ticket was spent
    if (!can.secure || !can.subtle) return this.onState('error', 'insecure');
    this.onState('loading');   // at once: a second press finds it starting
    this.published = false;
    await this.leave();
    let rtc: IAgoraRTC, t: Ticket;
    try { rtc = await sharedSdk(this.api.sdk); } catch { return this.fail(run, 'sdk'); }
    if (run !== this.run) return;
    this.startN = this.lastN;   // a report after this one answers this run's start
    try {
      const asked = ticketing.catch(() => undefined).then(() => this.api.ticket());
      ticketing = asked;
      t = await asked;
    } catch (e) { return this.fail(run, 'ticket', e instanceof Error ? e.message : String(e)); }
    if (run !== this.run) return;
    if (t.kind !== 'agora') return this.fail(run, t.kind === 'kvs' ? 'kvs' : 'none');
    const { mode, key, salt } = t.encryption;
    // a channel that says it is encrypted but lacks its key or salt would join and never show a picture
    if (mode && (!key || !salt)) return this.fail(run, 'nokey');
    const client = rtc.createClient({ mode: 'live', codec: 'h264', role: 'host' });   // as Anycubic's app; never publishes
    this.client = client;
    if (this.failedN > this.startN) return this.fail(run, 'network');   // refused while the ticket was on its way
    this.timer = window.setTimeout(() => this.fail(run, 'timeout'), NO_VIDEO_MS);
    client.on('user-published', async (user, kind) => {
      if (kind !== 'video' || run !== this.run) return;
      // the printer's picture only: another viewer of the account that publishes is not the camera
      if (t.kind === 'agora' && t.printer_uid != null && String(user.uid) !== String(t.printer_uid)) return;
      this.published = true;
      try {
        await client.subscribe(user, 'video');
        const track = user.videoTrack?.getMediaStreamTrack();
        const v = this.video();
        if (!track || !v || run !== this.run) return;
        v.srcObject = new MediaStream([track]);
        v.muted = true;
        await v.play();
        window.clearTimeout(this.timer);
        if (run === this.run) this.onState('live');
      } catch { this.fail(run, 'join'); }
    });
    // Only the printer leaving ends the picture; other viewers of the account come and go.
    client.on('user-left', user => { if (t.kind === 'agora' && t.printer_uid != null && String(user.uid) === String(t.printer_uid)) this.fail(run, 'left'); });
    client.on('token-privilege-did-expire', () => this.fail(run, 'expired'));
    client.on('connection-state-change', (cur, _prev, reason) => {
      if (cur === 'DISCONNECTED') this.fail(run, reason === 'TOKEN_EXPIRE' ? 'expired' : 'network');
    });
    try {
      if (mode) client.setEncryptionConfig(mode as EncryptionMode, key, b64bytes(salt));
      await client.join(t.appid, t.channel, t.token, t.uid as number | null);
    } catch { this.fail(run, 'join'); return; }
    // stopped (or started again) while joining: a leave() during join() may not hold, so leave again now it is done
    if (this.client !== client) { client.removeAllListeners(); await client.leave().catch(() => undefined); }
  }

  /** Leave the channel and show nothing. Never a stopCapture: it would cut every other viewer. */
  async stop(): Promise<void> {
    const run = ++this.run;
    await this.leave();
    if (run === this.run) this.onState('off');   // a start since (back on the Dashboard) owns the picture now
  }

  /** The printer's video/report (the plugin passes it on in the status): act only while this page watches. */
  report(r: VideoReport): void {
    if (r.n < this.lastN) this.lastN = this.startN = this.failedN = 0;   // the plugin's count started again (a reload)
    this.lastN = Math.max(this.lastN, r.n);
    // the start failing on the printer: only a report that came after this run asked (not one left from before)
    if (r.action === 'startCapture' && ['pushFailed', 'initFailed', 'connectError'].includes(r.state)) {
      this.failedN = r.n;
      if (this.client && (this.published || r.n > this.startN)) this.fail(this.run, 'network');
      return;
    }
    if (!this.client) return;
    if (!this.published) return;   // a report left from the session before this start
    // code 200: another viewer stopped it; no code at all is unknown, not the printer stopping
    if ((r.action === 'stopCapture' || r.state === 'pushStopped') && r.code != null && r.code !== 200) this.fail(this.run, 'left');
  }

  private fail(run: number, e: CloudCamError, detail?: string): void {
    if (run !== this.run) return;
    this.run++;
    void this.leave();
    this.onState('error', e, detail);
  }

  private async leave(): Promise<void> {
    window.clearTimeout(this.timer);
    const c = this.client;
    this.client = null;
    const v = this.video();
    if (v) v.srcObject = null;
    if (c) { c.removeAllListeners(); try { await c.leave(); } catch { /* already gone */ } }
  }
}
