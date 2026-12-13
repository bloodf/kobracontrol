// Settings as pages: every link that opens a settings page names a page that exists, every page has an id and a label
// in each language, and the narrow layout's Back and the list's "needs fixing" label are translated.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const SRC = fileURLToPath(new URL('../../src/', import.meta.url));
const files = (dir: string): string[] => readdirSync(dir).flatMap(n => (statSync(join(dir, n)).isDirectory() ? files(join(dir, n)) : [join(dir, n)]));
const view = readFileSync(join(SRC, 'components/SettingsView.vue'), 'utf8');
const pages = [...view.matchAll(/\{ id: '([a-z-]+)', label: t\('([^']+)'\)/g)].map(m => ({ id: m[1], label: m[2] }));
// A page is whatever carries its id (a section, or a block of several); a topic inside a page keeps an id of its own.
const anchors = new Set(files(SRC).filter(f => f.endsWith('.vue')).flatMap(f => [...readFileSync(f, 'utf8').matchAll(/\sid="([a-z-]+-h)"/g)].map(m => m[1])));
const locales = files(SRC).filter(f => /core[\/\\](messages|locales[\/\\][a-zA-Z-]+)\.ts$/.test(f));

test('the seven settings pages are listed once and each is drawn', () => {
  assert.deepEqual(pages.map(p => p.id), ['conn-h', 'printers-h', 'print-h', 'sm-s-h', 'bridge-h', 'web-h', 'needs-h']);
  for (const p of pages) assert.ok(anchors.has(p.id), 'something drawn for ' + p.id);
});

test('every link into Settings opens a page or a topic that exists', () => {
  const links = files(SRC).flatMap(f => [...readFileSync(f, 'utf8').matchAll(/openSettings\('([a-z-]+)'\)/g)].map(m => ({ f, id: m[1] })));
  assert.ok(links.length >= 2, 'links found: ' + links.length);
  for (const l of links) assert.ok(anchors.has(l.id), l.f + ' opens ' + l.id + ', which is nowhere in Settings');
  // the ones named in a table instead of a call (Requirements: the page that fixes a failed check)
  const table = readFileSync(join(SRC, 'components/Requirements.vue'), 'utf8').match(/const PAGE[^\n]*/)?.[0] ?? '';
  for (const m of table.matchAll(/'([a-z-]+-h)'/g)) assert.ok(anchors.has(m[1]), 'Requirements opens ' + m[1] + ', which is nowhere in Settings');
});

test('page names, Back and the error label are translated in every language', () => {
  assert.ok(locales.length >= 5, 'locale files: ' + locales.length);
  const keys = [...new Set([...pages.map(p => p.label), 'settings.back', 'settings.hasError'])];
  for (const f of locales) {
    const text = readFileSync(f, 'utf8');
    for (const k of keys) {
      const n = text.split("'" + k + "':").length - 1;
      assert.ok(n >= (/[\/\\]messages\.ts$/.test(f) ? 2 : 1), f + ' lacks ' + k);
    }
  }
});
