// What the shipped Agora SDK (src/kobracontrol/ui/agora-rtc.min.js) needs from the page for the cloud camera's join, in
// genuinely secure and insecure contexts of a real headless Chrome: the reason core/cloudCamera.ts refuses to start
// without a secure context and crypto.subtle (reported by tdue21 on Orca Cloud: OrcaSlicer on Windows loads the Kobra
// Control tab with WebView2's NavigateToString, which is no secure context). Only observers are added to the page
// (importKey, fetch, XMLHttpRequest and WebSocket are wrapped to record calls, then passed through unchanged).
//
// The pages come from a server on 127.0.0.1. "insecure.test" resolves to it too, but as a name that is not loopback its
// pages are not a secure context. Every other name resolves to nothing and everything else goes to a closed proxy port,
// so the join never reaches Agora or anything else off this machine. Prints the findings as JSON; exit 1 on a mismatch.
//
// What each outcome rests on:
// - STOPPED: join() rejected with the TypeError of reading importKey from a missing crypto.subtle, before any request.
// - PAST: join() went on to ask Agora's access point for the channel (a request to a webrtc2-* host; the SDK's
//   statistics requests don't count). With encryption on, the
//   key was also imported first (crypto.subtle.importKey resolved), so the encryption step is known to be done.
// - Anything else (a join that neither failed at importKey nor made a request within the time allowed) is reported as
//   it is and fails the case. Limit: that the join would then succeed against Agora is not tested (no network here).
import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { launch } from './cdp.mjs';

const SDK = await readFile(new URL('../../../src/kobracontrol/ui/agora-rtc.min.js', import.meta.url), 'utf8');
const PAST = 'past the encryption step';
const STOPPED = 'stopped at crypto.subtle';
const WAIT = 10000;   // ms for the join to show either signal, and for the framed page to say it is ready
// Before the SDK loads, so it picks up the wrapped functions whatever references it keeps.
const OBSERVE = `<script>
window.__seen = { imported: 0, requests: [] };
if (globalThis.SubtleCrypto) {
  const ik = SubtleCrypto.prototype.importKey;
  SubtleCrypto.prototype.importKey = function (...a) { return ik.apply(this, a).then(k => { __seen.imported++; return k; }); };
}
const note = u => { try { const h = new URL(String(u), location.href).host; if (h !== location.host) __seen.requests.push(h); } catch {} };
const f = window.fetch; window.fetch = function (input, init) { note(input && input.url || input); return f.call(this, input, init); };
const open = XMLHttpRequest.prototype.open; XMLHttpRequest.prototype.open = function (m, u, ...a) { note(u); return open.call(this, m, u, ...a); };
const WS = window.WebSocket; window.WebSocket = new Proxy(WS, { construct(T, a) { note(a[0]); return Reflect.construct(T, a); } });
</script>`;
const PAGE = `<!doctype html><meta charset=utf-8>${OBSERVE}<script src="/sdk.js"></script><script>
window.probe = async mode => {
  const r = { secure: isSecureContext, subtle: !!globalThis.crypto?.subtle, rtc: typeof RTCPeerConnection === 'function' };
  AgoraRTC.setLogLevel(4); AgoraRTC.disableLogUpload();
  const c = AgoraRTC.createClient({ mode: 'live', codec: 'h264', role: 'host' });   // as core/cloudCamera.ts
  if (mode) c.setEncryptionConfig(mode, 'k3y', new Uint8Array(32));
  const requested = () => __seen.requests.some(h => /^webrtc2[-.]/.test(h));   // the access point, not statistics
  const past = () => requested() && (!mode || __seen.imported > 0);   // encrypted: also wait until importKey's then() has counted the key
  let failed = null;
  const joined = c.join('0123456789abcdef0123456789abcdef', 'ch1', 'tok', 4242).then(() => 'joined', e => { failed = e; });
  const end = Date.now() + ${WAIT};
  while (!failed && !past() && Date.now() < end) await Promise.race([joined, new Promise(res => setTimeout(res, 50))]);
  const msg = String(failed && failed.message || '');
  r.join = failed && /importKey/.test(msg) && !__seen.requests.length ? ${JSON.stringify(STOPPED)}
    : past() ? ${JSON.stringify(PAST)}
    : 'no signal: ' + (failed ? msg : 'no access point request and no error') + ', keys imported: ' + __seen.imported;
  c.leave().catch(() => {});
  return r;
};
if (window.top !== window) {
  addEventListener('message', async e => { if (e.data && 'probe' in e.data) parent.postMessage({ res: await probe(e.data.probe) }, '*'); });
  parent.postMessage({ ready: true }, '*');
}
</script>`;
// The parent listens before the iframe exists, so it can't miss the framed page's ready message.
const FRAMER = port => `<!doctype html><meta charset=utf-8><script>
window.frameReady = new Promise(r => addEventListener('message', e => { if (e.data && e.data.ready) r(); }));
</script><iframe src="http://127.0.0.1:${port}/page.html"></iframe>`;
const server = createServer((q, s) => {
  const body = { '/sdk.js': SDK, '/page.html': PAGE, '/framer.html': FRAMER(server.address().port) }[q.url];
  s.writeHead(body ? 200 : 404, { 'content-type': q.url === '/sdk.js' ? 'text/javascript' : 'text/html' });
  s.end(body ?? '');
});
await new Promise(r => server.listen(0, '127.0.0.1', r));
const port = server.address().port;
const browser = await launch({ args: ['--host-resolver-rules=MAP insecure.test 127.0.0.1, EXCLUDE 127.0.0.1, MAP * ~NOTFOUND',
  '--proxy-server=http://127.0.0.1:9', '--proxy-bypass-list=insecure.test;127.0.0.1'] });
const MODE = 'aes-256-gcm2';   // what Anycubic Cloud's tickets name (tests/test_cloud_camera.py)
const cases = [
  ['top-level http://insecure.test, encrypted', `http://insecure.test:${port}/page.html`, MODE, false,
    { secure: false, subtle: false, rtc: true, join: STOPPED }],
  ['top-level http://127.0.0.1, encrypted', `http://127.0.0.1:${port}/page.html`, MODE, false,
    { secure: true, subtle: true, rtc: true, join: PAST }],
  ['http://127.0.0.1 in an iframe of http://insecure.test, encrypted', `http://insecure.test:${port}/framer.html`, MODE, true,
    { secure: false, subtle: false, rtc: true, join: STOPPED }],
  ['top-level http://insecure.test, no encryption', `http://insecure.test:${port}/page.html`, '', false,
    { secure: false, subtle: false, rtc: true, join: PAST }],
];
const found = {};
let bad = 0;
try {
  for (const [name, url, mode, framed, want] of cases) {
    const p = await browser.newPage();
    try {
      await p.goto(url);
      const bounded = (what, promise) => `Promise.race([${promise}, new Promise((_, no) => setTimeout(() => no(new Error(${JSON.stringify(what)})), ${WAIT * 2}))])`;
      const expression = framed
        ? bounded('the framed page never said it was ready, or never answered', `frameReady.then(() => new Promise(r => {
            addEventListener('message', e => { if (e.data && e.data.res) r(e.data.res); });
            frames[0].postMessage({ probe: ${JSON.stringify(mode)} }, '*');
          }))`)
        : bounded('the probe never answered', `probe(${JSON.stringify(mode)})`);
      const res = await p.call('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
      const got = res.result?.value ?? { error: res.exceptionDetails?.exception?.description };
      found[name] = got;
      if (JSON.stringify(got) !== JSON.stringify(want)) { bad++; console.error(`mismatch: ${name}: ${JSON.stringify(got)} !== ${JSON.stringify(want)}`); }
    } finally { await p.close(); }
  }
} finally {
  await browser.close();
  server.close();
}
console.log(JSON.stringify(found, null, 2));
process.exit(bad ? 1 : 0);
