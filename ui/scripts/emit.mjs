// Copy the single-file build to the plugin's asset path and record its hash, so tests can tell the committed
// page from a stale or hand-edited one. Usage: node scripts/emit.mjs (after vite build).
import { createHash } from 'node:crypto';
import { readFile, writeFile } from 'node:fs/promises';
import { deflateRawSync, gzipSync } from 'node:zlib';

const built = await readFile(new URL('../dist/index.html', import.meta.url), 'utf8');
for (const marker of ['__BOOT__']) {
  if (built.split(marker).length !== 2) throw new Error(`built page must contain ${marker} exactly once`);
}
// "@import" alone also matches PrimeVue 5's CSS sanitizer regex; only a real @import url(...)/"..." counts.
if (/<script[^>]+src=|<link[^>]+href="http|@import\s*(?:url\(|['"])|url\(http/i.test(built)) throw new Error('built page references an external resource');
if (/\bnew Function\b|\beval\(/.test(built)) throw new Error('built page uses eval / new Function');
// The page's one module script ships deflated and base64-encoded in #kobra-js, run by scripts/page-loader.js: Cyrillic
// and the other translations took the plain page over scripts/build.py PAGE_MAX (WebView2's limit on Windows).
const modules = [...built.matchAll(/<script type="module"[^>]*>([\s\S]*?)<\/script>/g)];
if (modules.length !== 1 || !built.includes('</body>')) throw new Error('built page must have one module script and a </body>');
const [found] = modules;
const packed = deflateRawSync(Buffer.from(found[1], 'utf8'), { level: 9 }).toString('base64');
const loader = (await readFile(new URL('./page-loader.js', import.meta.url), 'utf8')).replace(/\r\n/g, '\n');
const html = (built.slice(0, found.index) + `<script type="text/plain" id="kobra-js">${packed}</script>` + built.slice(found.index + found[0].length))
  .replace('</body>', () => `<script type="module">\n${loader}</script>\n</body>`);
const out = new URL('../../src/kobracontrol/ui/app.html', import.meta.url);
await writeFile(out, html);
const sha256 = createHash('sha256').update(html).digest('hex');
const info = { file: 'src/kobracontrol/ui/app.html', sha256, bytes: Buffer.byteLength(html), gzip: gzipSync(html, { level: 9 }).length };
await writeFile(new URL('../build.json', import.meta.url), JSON.stringify(info, null, 2) + '\n');
console.log(JSON.stringify(info));
// The shared filament matcher, the project filament sync and the Device tab's page host (Python) ship in the foundation package; the plugin keeps
// committed copies among its modules, with LF line ends (a git checkout on Windows may give CRLF). projectsync imports
// filmatch and ships beside it; pagehost serves the page in OrcaSlicer's Device tab (bridge.py).
// filmatch, mesh and wizard: the foundation's slim copies (no docstrings or comments; filmatch without its OFD part), made for tight wheels.
const SLIM = new Set(['filmatch', 'mesh', 'wizard']);
for (const name of ['filmatch', 'projectsync', 'pagehost', 'mesh', 'wizard']) {
  const from = SLIM.has(name) ? `slim/${name}` : name;
  const text = await readFile(new URL(`../node_modules/@orca-plugins/ui-foundation/python/${from}.py`, import.meta.url), 'utf8');
  await writeFile(new URL(`../../src/kobracontrol/${name}.py`, import.meta.url), text.replace(/\r\n/g, '\n'));
}
// The Agora Web SDK for the cloud camera (agora-rtc-sdk-ng, MIT), unmodified: the wheel ships it beside app.html and the
// page asks the plugin for it on its first cloud camera start (src/kobracontrol/cloud_camera.py), so the page stays small.
const sdk = await readFile(new URL('../node_modules/agora-rtc-sdk-ng/AgoraRTC_N-production.min.js', import.meta.url), 'utf8');
if (!sdk.includes('Copyright AgoraInc.')) throw new Error('agora-rtc-sdk-ng: copyright header missing');
await writeFile(new URL('../../src/kobracontrol/ui/agora-rtc.min.js', import.meta.url), sdk.replace(/\r\n/g, '\n'));
// plugin.py names the foundation version mesh.py and wizard.py come from (published in the mesh entry): the installed one.
const { version: foundation } = JSON.parse(await readFile(new URL('../node_modules/@orca-plugins/ui-foundation/package.json', import.meta.url), 'utf8'));
const pluginPy = new URL('../../src/kobracontrol/plugin.py', import.meta.url);
const pluginText = await readFile(pluginPy, 'utf8');
if (!/^FOUNDATION = "/m.test(pluginText)) throw new Error('plugin.py has no FOUNDATION line');
const pinned = pluginText.replace(/^FOUNDATION = "[^"]*"/m, `FOUNDATION = "${foundation}"`);
if (pinned !== pluginText) await writeFile(pluginPy, pinned);
