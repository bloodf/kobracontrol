// dist/kobra-kamera.py: helper/kobra_kamera.py with its receiver page and the Agora SDK packed in, one file to run.
// Usage (after npm ci in ui/): node scripts/build_helper.mjs
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { deflateSync } from 'node:zlib';
import { createRequire } from 'node:module';

const root = new URL('../', import.meta.url);
const { build } = await import(createRequire(new URL('ui/package.json', root)).resolve('vite'));
const out = await build({ root: new URL('helper/', root).pathname, logLevel: 'error', configFile: false,
  build: { write: false, minify: true, lib: { entry: new URL('helper/receiver.ts', root).pathname, formats: ['iife'], name: 'receiver' } } });
const js = [out].flat()[0].output[0].code.replaceAll('</script', '<\\/script');
const html = `<!doctype html><meta charset="utf-8"><title>Kobra Kamera</title><video muted autoplay playsinline></video><script>${js}</script>`;
const pack = buf => deflateSync(buf, { level: 9 }).toString('base64');
const sdk = await readFile(new URL('src/kobracontrol/ui/agora-rtc.min.js', root));
const py = (await readFile(new URL('helper/kobra_kamera.py', root), 'utf8'))
  .replace('"@RECEIVER@"', () => `"${pack(Buffer.from(html))}"`).replace('"@SDK@"', () => `"${pack(sdk)}"`);
await mkdir(new URL('dist/', root), { recursive: true });
await writeFile(new URL('dist/kobra-kamera.py', root), py, { mode: 0o755 });
console.log('dist/kobra-kamera.py', py.length, 'bytes');
