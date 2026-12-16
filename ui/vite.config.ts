import { defineConfig, type Plugin } from 'vite';
import vue from '@vitejs/plugin-vue';
import tailwindcss from '@tailwindcss/vite';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { viteSingleFile } from 'vite-plugin-singlefile';

// The page sits close to the size OrcaSlicer's WebView2 on Windows still shows (scripts/build.py PAGE_MAX), and every
// translation repeats the 800-odd message keys of English. So the build keeps the keys once: each other language ships as
// its texts in English's key order (null where it has none) plus any keys of its own (Polish plural forms). English
// groups keys by prefix so each prefix is stored once. The sources stay plain objects. Ported from u1control.
const MESSAGES = /[\\/]src[\\/]core[\\/](messages|locales[\\/][\w-]+)\.ts$/;
const isTexts = (v: unknown) => !!v && typeof v === 'object' && Object.values(v as object).every(x => typeof x === 'string');
function compactMessages(): Plugin {
  const english = fileURLToPath(new URL('./src/core/messages.ts', import.meta.url));
  return {
    name: 'compact-messages', enforce: 'pre',
    async transform(_code, id) {
      if (!MESSAGES.test(id)) return null;
      const { en } = await import(pathToFileURL(english).href) as { en: Record<string, string> };
      const own = id === english;
      const mod = await import(pathToFileURL(id).href) as Record<string, unknown>;
      const groups: Record<string, Record<string, string>> = {};
      for (const [key, text] of Object.entries(en)) {
        const split = key.indexOf('.') + 1;
        (groups[key.slice(0, split)] ??= {})[key.slice(split)] = text;
      }
      const keys = Object.entries(groups).flatMap(([prefix, texts]) => Object.keys(texts).map(key => prefix + key));
      let out = (own ? `export const en = Object.fromEntries(Object.entries(${JSON.stringify(groups)}).flatMap(([p, d]) => Object.entries(d).map(([k, v]) => [p + k, v])));\n`
        : `import { en } from '${/[\\/]locales[\\/]/.test(id) ? '../messages' : './messages'}';\n`)
        + 'const texts = (values, extra) => { const o = {}; Object.keys(en).forEach((k, i) => { if (values[i] !== null) o[k] = values[i]; }); return Object.assign(o, extra); };\n';
      for (const [name, dict] of Object.entries(mod)) {
        if (name === 'en') continue;
        if (!isTexts(dict)) throw new Error(`${id}: export ${name} is not a dictionary of texts`);
        const d = dict as Record<string, string>;
        const extra = Object.fromEntries(Object.entries(d).filter(([k]) => !(k in en)));
        const values = keys.map(k => k in d ? d[k]! : null);
        // Array encoding when a translation uses the separator or is empty.
        const packed = values.some(value => value === '' || value?.includes('|'))
          ? JSON.stringify(values)
          : `${JSON.stringify(values.join('|'))}.split('|').map(value => value || null)`;
        out += `export const ${name} = texts(${packed}, ${JSON.stringify(extra)});\n`;
      }
      return { code: out, map: null };
    },
  };
}

// One self-contained page (no CDN, no remote font, no eval). The plugin serves it for the tab and for the
// print setup window; the boot JSON the plugin fills in picks the mode.
export default defineConfig({
  // tailwindcss() first: it compiles the foundation's base.css.
  plugins: [tailwindcss(), compactMessages(), vue(), viteSingleFile({ removeViteModuleLoader: true })],
  // The foundation's primitives and this page's SFCs are <script setup>: no Options API.
  define: { __VUE_OPTIONS_API__: false, __VUE_PROD_DEVTOOLS__: false, __VUE_PROD_HYDRATION_MISMATCH_DETAILS__: false },
  build: {
    // The shared components are imported through their index, which also names the ones this page never uses: their styles are
    // side effects, so unused components and primitives are dropped. cssTarget is Tailwind CSS 4's floor: with safari14 for CSS,
    // logical properties would be rewritten into :lang() rule pairs that beat the state rules.
    target: 'safari14', cssTarget: ['chrome111', 'safari16.4'], outDir: 'dist', emptyOutDir: true, reportCompressedSize: false,
    rollupOptions: { treeshake: { moduleSideEffects: (id) => !/\/ui-foundation\/src\/(?:components|ui)\/[^/?]+\.vue$/.test(id) } },
  },
});
