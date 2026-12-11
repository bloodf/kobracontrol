// The cloud camera: a Stop whose leave() finishes after a newer Start never hides that Start's picture (review r3).
import { test } from 'node:test';
import assert from 'node:assert/strict';

(globalThis as any).window = globalThis;   // the class reads window.setTimeout / clearTimeout and window.isSecureContext
const { CloudCamera } = await import('../../src/core/cloudCamera.ts');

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
