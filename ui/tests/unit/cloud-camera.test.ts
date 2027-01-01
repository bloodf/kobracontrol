// The cloud camera: a Stop whose leave() finishes after a newer Start never hides that Start's picture (review r3).
import { test } from 'node:test';
import assert from 'node:assert/strict';

(globalThis as any).window = globalThis;   // the class reads window.setTimeout / clearTimeout and window.isSecureContext
const { CloudCamera, cloudWhy } = await import('../../src/core/cloudCamera.ts');
const { en } = await import('../../src/core/messages.ts');

test("an older stop's late leave does not turn a newer start off", async () => {
  const states: string[] = [];
  const cam = new CloudCamera(() => null, { sdk: async () => ({ text: '', parts: 1 }), ticket: async () => ({ kind: 'none' }) },
    s => states.push(s));
  let release!: () => void;
  const slow = { removeAllListeners() {}, leave: () => new Promise<void>(r => { release = r; }) };
  (cam as any).client = slow;   // watching: Agora's leave() takes a while
  const stopping = cam.stop();   // left the Dashboard
  void cam.start();   // back before leave() finished (this web view has no WebRTC: it ends in 'error' at once)
  release();
  await stopping;
  assert.ok(!states.includes('off'), states.join());
});

// review r4: a start the printer refuses fails at once (not after 30 s), and a Stop during join() leaves the channel
let current: unknown;
function fakeAgora(join: () => Promise<void>) {
  const left: string[] = [];
  const client = { on() {}, removeAllListeners() {}, setEncryptionConfig() {}, join, leave: async () => { left.push('left'); } };
  current = client;   // the page loads the SDK once: one fake whose next client is this one
  (globalThis as any).AgoraRTC ??= { createClient: () => current, setLogLevel() {}, disableLogUpload() {} };
  (globalThis as any).RTCPeerConnection = function () {};
  Object.defineProperty(globalThis, 'isSecureContext', { value: true, configurable: true });
  return { client, left };
}
const TICKET = { kind: 'agora', appid: 'a', channel: 'c', token: null, uid: null, printer_uid: null, encryption: { mode: '', key: '', salt: '' } };

test("the printer's startCapture failure ends a start that has no picture yet, an older one does not", async () => {
  fakeAgora(async () => {});
  const states: string[] = [];
  const cam = new CloudCamera(() => null, { sdk: async () => ({ text: '', parts: 1 }), ticket: async () => TICKET as any },
    (s, e) => states.push(e ? `${s}:${e}` : s));
  cam.report({ n: 4, action: 'startCapture', state: 'pushFailed', code: 1 });   // from before this start
  await cam.start();
  cam.report({ n: 4, action: 'startCapture', state: 'pushFailed', code: 1 });   // the same old one again
  assert.ok(!states.includes('error:network'), states.join());
  cam.report({ n: 5, action: 'startCapture', state: 'pushFailed', code: 1 });
  assert.ok(states.includes('error:network'), states.join());
  await cam.stop();
});

test('a stop while joining leaves the channel once the join is done', async () => {
  let joined!: () => void;
  const { left } = fakeAgora(() => new Promise<void>(r => { joined = r; }));
  const cam = new CloudCamera(() => null, { sdk: async () => ({ text: '', parts: 1 }), ticket: async () => TICKET as any }, (s, e) => seen.push(e ? s + ':' + e : s));
  const seen: string[] = [];
  const starting = cam.start();
  for (let i = 0; i < 100 && !joined; i++) await new Promise(r => setTimeout(r, 5));
  assert.ok(joined, 'joining: ' + seen.join());
  await cam.stop();
  const before = left.length;
  joined();
  await starting;
  assert.equal(left.length, before + 1, 'left again after the join resolved');
});

test("a refusal that comes while the ticket is on its way ends the start", async () => {
  fakeAgora(async () => {});
  const states: string[] = [];
  let give!: () => void;
  const cam = new CloudCamera(() => null, { sdk: async () => ({ text: '', parts: 1 }),
    ticket: () => new Promise<any>(r => { give = () => r(TICKET); }) }, (s, e) => states.push(e ? `${s}:${e}` : s));
  cam.report({ n: 10, action: 'info', state: '', code: null });
  const starting = cam.start();
  for (let i = 0; i < 100 && !give; i++) await new Promise(r => setTimeout(r, 5));
  cam.report({ n: 11, action: 'startCapture', state: 'initFailed', code: 1 });
  give();
  await starting;
  assert.ok(states.includes('error:network'), states.join());
});

test("a refusal counted before the plugin's count restarted does not end a new start", async () => {
  fakeAgora(async () => {});
  const states: string[] = [];
  const cam = new CloudCamera(() => null, { sdk: async () => ({ text: '', parts: 1 }), ticket: async () => TICKET },
    (s, e) => states.push(e ? `${s}:${e}` : s));
  cam.report({ n: 40, action: 'startCapture', state: 'pushFailed', code: 1 });   // the old connection's count
  cam.report({ n: 2, action: 'info', state: '', code: null });                     // a new connection counts from 1
  await cam.start();
  assert.ok(!states.includes('error:network'), states.join());
  await cam.stop();
});

// GitHub #243: Linux is turned away only when its web view lacks WebRTC, a secure context or crypto.subtle; one that
// offers all three plays as on macOS and Windows. Each case sets what the web view offers and puts it back after.
const LINUX = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/605.1.15 (KHTML, like Gecko)';
const MAC = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko)';
const ANDROID = 'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko)';
async function startIn(ua: string, offers: { rtc: boolean; secure: boolean; subtle: boolean }) {
  fakeAgora(async () => {});
  const g = globalThis as any;
  const kept = ['navigator', 'crypto', 'isSecureContext', 'RTCPeerConnection'].map(k => [k, Object.getOwnPropertyDescriptor(g, k)] as const);
  Object.defineProperty(g, 'navigator', { value: { userAgent: ua }, configurable: true });
  Object.defineProperty(g, 'isSecureContext', { value: offers.secure, configurable: true });
  Object.defineProperty(g, 'RTCPeerConnection', { value: offers.rtc ? function () {} : undefined, configurable: true, writable: true });
  if (!offers.subtle) Object.defineProperty(g, 'crypto', { value: {}, configurable: true });
  const states: string[] = [], asked: string[] = [];
  const cam = new CloudCamera(() => null, { sdk: async () => { asked.push('sdk'); return { text: '', parts: 1 }; },
    ticket: async () => { asked.push('ticket'); return { kind: 'none' } as any; } }, (s, e) => states.push(e ? `${s}:${e}` : s));
  try { await cam.start(); } finally {
    for (const [k, d] of kept) { if (d) Object.defineProperty(g, k, d); else delete g[k]; }
  }
  return { states, asked };
}

test('Linux with RTCPeerConnection, a secure context and crypto.subtle asks for the ticket like any other system', async () => {
  const { states, asked } = await startIn(LINUX, { rtc: true, secure: true, subtle: true });
  assert.deepEqual(states, ['loading', 'error:none'], 'past the check: the ticket decided (no camera here)');
  assert.deepEqual(asked, ['ticket'], 'the SDK already ran in this page (fakeAgora), so only the ticket');
});

test('Linux without WebRTC says why, on Linux, and asks the plugin for nothing', async () => {
  const { states, asked } = await startIn(LINUX, { rtc: false, secure: true, subtle: true });
  assert.deepEqual([states, asked], [['error:linux'], []]);
});

// tdue21 on Orca Cloud: Windows' Kobra Control tab has WebRTC but is no secure context (WebView2's NavigateToString),
// so no crypto.subtle, which the SDK's encrypted join needs. It said "no WebRTC"; it now says what is missing, on
// every system, without asking for the SDK or a ticket (a ticket makes the printer stream).
test('WebRTC without a secure context or crypto.subtle is its own reason, not "no WebRTC", and asks for nothing', async () => {
  const WIN = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Edg/131.0.0.0';
  for (const ua of [WIN, MAC, LINUX]) {
    for (const offers of [{ rtc: true, secure: false, subtle: false }, { rtc: true, secure: false, subtle: true }, { rtc: true, secure: true, subtle: false }]) {
      const { states, asked } = await startIn(ua, offers);
      assert.deepEqual([states, asked], [['error:insecure'], []], ua + ' ' + JSON.stringify(offers));
    }
  }
  const { states } = await startIn(WIN, { rtc: false, secure: false, subtle: false });
  assert.deepEqual(states, ['error:unsupported'], 'no WebRTC at all stays that reason');
});

// Both variants of that reason's text: the Kobra Control tab's sends the user to the Device tab (with its setup) or LAN
// mode; the Device tab's own can only say LAN mode. Every other reason reads the same in both.
test('the missing-browser-features text has a Device tab variant that leaves only LAN mode', () => {
  assert.equal(cloudWhy('insecure', false), 'cam.cloud.insecure');
  assert.equal(cloudWhy('insecure', true), 'cam.cloud.insecureHere');
  const [tab, here] = [en[cloudWhy('insecure', false)], en[cloudWhy('insecure', true)]];
  assert.ok(tab.includes('Settings > Upload bridge') && tab.includes('Device tab') && tab.includes('LAN mode'), tab);
  assert.ok(here.includes('LAN mode') && !/Device tab|Upload bridge|printer agents/.test(here), here);
  for (const e of ['unsupported', 'linux', 'none', 'kvs', 'sdk', 'ticket', 'join', 'nokey', 'timeout', 'left', 'network', 'expired'] as const) {
    assert.equal(cloudWhy(e, true), cloudWhy(e, false), e);
  }
});

test('other systems without WebRTC keep the general reason, Android too; with it they play as before', async () => {
  for (const ua of [MAC, ANDROID]) {
    const { states, asked } = await startIn(ua, { rtc: false, secure: true, subtle: true });
    assert.deepEqual([states, asked], [['error:unsupported'], []], ua);
  }
  const { states } = await startIn(MAC, { rtc: true, secure: true, subtle: true });
  assert.deepEqual(states, ['loading', 'error:none']);
});
