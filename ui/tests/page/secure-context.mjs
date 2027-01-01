// What the shipped Agora SDK (src/kobracontrol/ui/agora-rtc.min.js) needs from the page for the cloud camera's join, in
// genuinely secure and insecure contexts of a real headless Chrome (nothing stubbed): the reason core/cloudCamera.ts
// refuses to start without a secure context and crypto.subtle (reported by tdue21 on Orca Cloud: OrcaSlicer on Windows
// loads the Kobra Control tab with WebView2's NavigateToString, which is no secure context).
//
// The pages come from a server on 127.0.0.1. "insecure.test" resolves to it too, but as a name that is not loopback its
// pages are not a secure context. Every other name resolves to nothing and everything else goes to a closed proxy port,
// so the join never reaches Agora or anything else off this machine. Prints the findings as JSON; exit 1 on a mismatch.
import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { launch } from './cdp.mjs';

const SDK = await readFile(new URL('../../../src/kobracontrol/ui/agora-rtc.min.js', import.meta.url), 'utf8');
const PAST = 'past the encryption step';   // still joining, or failed later without the network
const STOPPED = 'stopped at crypto.subtle';  // TypeError: Cannot read properties of undefined (reading 'importKey')
const PAGE = `<!doctype html><meta charset=utf-8><script src="/sdk.js"></script><script>
window.probe = async mode => {
  const r = { secure: isSecureContext, subtle: !!globalThis.crypto?.subtle, rtc: typeof RTCPeerConnection === 'function' };
  AgoraRTC.setLogLevel(4); AgoraRTC.disableLogUpload();
  const c = AgoraRTC.createClient({ mode: 'live', codec: 'h264', role: 'host' });   // as core/cloudCamera.ts
  if (mode) c.setEncryptionConfig(mode, 'k3y', new Uint8Array(32));
  r.join = await Promise.race([
    c.join('0123456789abcdef0123456789abcdef', 'ch1', 'tok', 4242).then(() => 'joined',
      e => (/importKey/.test(String(e && e.message)) ? ${JSON.stringify(STOPPED)} : ${JSON.stringify(PAST)})),
    new Promise(res => setTimeout(() => res(${JSON.stringify(PAST)}), 3000))]);
  c.leave().catch(() => {});
  return r;
};
if (window.top !== window) addEventListener('message', async e => parent.postMessage({ res: await probe(e.data.probe) }, '*'));
</script>`;
const server = createServer((q, s) => {
  const body = { '/sdk.js': SDK, '/page.html': PAGE, '/framer.html': `<!doctype html><iframe src="http://127.0.0.1:${server.address().port}/page.html"></iframe>` }[q.url];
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
      const expression = framed
        ? `new Promise(r => { addEventListener('message', e => r(e.data.res)); setTimeout(() => frames[0].postMessage({ probe: ${JSON.stringify(mode)} }, '*'), 1000); })`
        : `probe(${JSON.stringify(mode)})`;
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
