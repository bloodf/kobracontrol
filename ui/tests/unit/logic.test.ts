// Pure rules of the page (node --test runs this TypeScript directly).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { parseTarget, parseWhole, family, hexOf, groupSlots, skippable, platePreview, thumbSrc, boundSlots, withPendingLinks, listFiles, clipLength, fingerprintText, finishAt, heaterPhase } from '../../src/core/logic.ts';
import { normalizeLocale, resolveLocale, interpolate } from '../../src/core/i18n-core.ts';

test('a blank target is never 0; 0 typed is Off; out of range refused', () => {
  assert.deepEqual(parseTarget('', 300), { kind: 'empty' });
  assert.deepEqual(parseTarget(null, 300), { kind: 'empty' });
  assert.deepEqual(parseTarget(0, 300), { kind: 'off' });
  assert.deepEqual(parseTarget('215,4', 300), { kind: 'heat', value: 215 });
  assert.deepEqual(parseTarget(999, 300), { kind: 'invalid' });
  assert.deepEqual(parseTarget(101, 100), { kind: 'invalid' });
  assert.deepEqual(parseTarget(-1, 300), { kind: 'invalid' });
  assert.deepEqual(parseTarget('abc', 300), { kind: 'invalid' });
});

test('whole numbers inside a range; blank and text are null', () => {
  assert.equal(parseWhole('', 30, 80), null);
  assert.equal(parseWhole(null, 30, 80), null);
  assert.equal(parseWhole(29, 30, 80), null);
  assert.equal(parseWhole(81, 30, 80), null);
  assert.equal(parseWhole('45,4', 30, 80), 45);
  assert.equal(parseWhole('x', 30, 80), null);
});

test('material family ignores suffixes', () => {
  assert.equal(family('PLA+'), 'PLA');
  assert.equal(family('pla-cf'), 'PLA');
  assert.equal(family(''), '');
});

test('slot colour [r,g,b] becomes #rrggbb; malformed is blank', () => {
  assert.equal(hexOf([255, 0, 16]), '#ff0010');
  assert.equal(hexOf([255, 0, 16, 128]), '#ff0010');
  assert.equal(hexOf([300, -5, 0]), '#ff0000');
  assert.equal(hexOf([1, 2]), '');
  assert.equal(hexOf(null), '');
  assert.equal(hexOf(['a', 0, 0]), '');
});

test('slots group by box, ACE units by id, then the spool holder, slots by index', () => {
  const sl = (g: number, box: number, i: number) => ({ global_index: g, box_id: box, index: i });
  const groups = groupSlots([sl(7, 1, 0), sl(1, -1, 1), sl(0, -1, 0), sl(3, 0, 0)]);
  assert.deepEqual(groups.map(g => [g.boxId, g.slots.map(s => s.global_index)]), [[0, [3]], [1, [7]], [-1, [0, 1]]]);
  assert.deepEqual(groupSlots([]), []);
});

test('skippable objects: the printer’s objects minus the skipped ones', () => {
  assert.deepEqual(skippable(['a', 'b', 'c', 'a', ''], ['b']), ['a', 'c']);
  assert.deepEqual(skippable([], []), []);
  assert.deepEqual(skippable(null, null), []);
  assert.deepEqual(skippable(['x', 3, null], 'y'), ['x']);
});

test('plate preview (GitHub #205): outlines numbered in the printer’s order, Y up, skipped ones marked', () => {
  const sq = (x: number, y: number) => ({ center: [x + 5, y + 5], polygon: [[x, y], [x + 10, y], [x + 10, y + 10], [x, y + 10]] });
  const p = platePreview(['a', 'b', 'c', 'a'], ['b'], { a: sq(0, 0), b: sq(20, 40), c: { polygon: [[0, 0], [1, 'x']] } }, [[0, 0], [100, 0], [100, 100], [0, 100]]);
  assert.ok(p);
  assert.deepEqual(p.items.map(o => [o.name, o.n, o.skipped]), [['a', 1, false], ['b', 2, true]]);
  assert.deepEqual(p.box, [-2, -2, 104, 104]);   // the bed and a 2 % margin
  assert.equal(p.bed, '0,100 100,100 100,0 0,0');
  assert.equal(p.items[0].points, '0,100 10,100 10,90 0,90');   // y = 0 at the front, drawn at the bottom
  assert.deepEqual([p.items[1].x, p.items[1].y], [25, 55]);
  assert.equal(p.label, 4);
  assert.deepEqual(p.numbers, { a: 1, b: 2, c: 3 });
});

test('plate preview: nothing to draw without an outline; no bed, the objects’ own bounds; no center, the mean point', () => {
  assert.equal(platePreview(['a'], [], {}, []), null);
  assert.equal(platePreview(['a'], [], { a: { polygon: [[0, 0], [1, 1]] } }, []), null);
  assert.equal(platePreview(null, null, null, null), null);
  const p = platePreview(['t'], [], { t: { center: null, polygon: [[0, 0], [30, 0], [0, 30]] } }, [[1, 1]]);
  assert.ok(p);
  assert.equal(p.bed, '');
  assert.deepEqual(p.box.map(v => Math.round(v * 10) / 10), [-0.6, -0.6, 31.2, 31.2]);
  assert.deepEqual([p.items[0].x, p.items[0].y], [10, 20]);
});

test('thumbnails: data URL as is, bare base64 as PNG, junk nothing', () => {
  assert.equal(thumbSrc('data:image/png;base64,AAAA'), 'data:image/png;base64,AAAA');
  assert.equal(thumbSrc('iVBORw0KGgo='), 'data:image/png;base64,iVBORw0KGgo=');
  assert.equal(thumbSrc('<script>'), '');
  assert.equal(thumbSrc(undefined), '');
});

test('bound spools: the live status wins; a null live value unbinds', () => {
  assert.deepEqual(boundSlots({ 0: 7, 1: null }, { '1': 9, '2': 11 }), { 0: 7, 2: 11 });
  assert.deepEqual(boundSlots({}, { '3': 5 }), { 3: 5 });
});

test('locale resolution: explicit choice, host, browser, English', () => {
  const cases: [unknown, string | null][] = [['pt_BR', 'pt-BR'], ['en-GB', 'en'], ['es', 'es'], ['es_ES', 'es'], ['es-419', 'es'],
    ['de', 'de'], ['de_AT', 'de'], ['zh_CN', 'zh-CN'], ['zh_TW', 'zh-CN'], ['zh-Hant-TW', 'zh-CN'], ['pl', 'pl'], ['pl_PL', 'pl'], ['pl-PL', 'pl'], ['PL', 'pl'], ['ru', 'ru'], ['ru_RU', 'ru'], ['ru-RU', 'ru'], ['fr', null], ['', null], [null, null]];
  for (const [code, want] of cases) assert.equal(normalizeLocale(code), want, String(code));
  assert.equal(resolveLocale('pt-BR', 'en', ['en']), 'pt-BR');
  assert.equal(resolveLocale('de', 'zh_CN', ['es']), 'de');
  assert.equal(resolveLocale('auto', 'pt', ['en']), 'pt-BR');
  assert.equal(resolveLocale('auto', 'zh_TW', ['en']), 'zh-CN');
  assert.equal(resolveLocale('auto', 'pl_PL', ['en']), 'pl');
  assert.equal(resolveLocale('auto', null, ['fr', 'pl-PL']), 'pl');
  assert.equal(resolveLocale('auto', 'ja', ['fr', 'es-MX']), 'es');
  assert.equal(resolveLocale('auto', null, ['fr']), 'en');
  assert.equal(interpolate('{a} and {b}', { a: 1 }), '1 and {b}');
});

test('files: search ignores case and spaces around it; the four orders', () => {
  const files = [{ name: 'b.gcode', size: 5, timestamp: 20 }, { name: 'cube.gcode', size: 9, timestamp: 30 }, { name: 'Arch.gcode', size: 1, timestamp: 10 }];
  const names = (q: string, sort: Parameters<typeof listFiles>[2]) => listFiles(files, q, sort).map(f => f.name);
  assert.deepEqual(names('', 'newest'), ['cube.gcode', 'b.gcode', 'Arch.gcode']);
  assert.deepEqual(names('', 'oldest'), ['Arch.gcode', 'b.gcode', 'cube.gcode']);
  assert.deepEqual(names('', 'name'), ['Arch.gcode', 'b.gcode', 'cube.gcode']);
  assert.deepEqual(names('', 'largest'), ['cube.gcode', 'b.gcode', 'Arch.gcode']);
  assert.deepEqual(names('  CU ', 'newest'), ['cube.gcode']);
  assert.deepEqual(names('zzz', 'newest'), []);
  assert.equal(files[0].name, 'b.gcode', 'the input is not reordered');
});

test('a video length reads m:ss, h:mm:ss from an hour on; nothing for no length', () => {
  assert.equal(clipLength(6), '0:06');
  assert.equal(clipLength(83), '1:23');
  assert.equal(clipLength(59.6), '1:00');
  assert.equal(clipLength(3725), '1:02:05');
  assert.equal(clipLength(0.2), '0:01', 'a video that has a length is never 0:00');
  for (const none of [0, -3, NaN, Infinity, null, undefined, '83']) assert.equal(clipLength(none), '');
});

test('fingerprints read in pairs; anything that is not hex is shown as is', () => {
  assert.equal(fingerprintText('ab01ff'), 'AB:01:FF');
  assert.equal(fingerprintText(''), '');
  assert.equal(fingerprintText('xyz'), 'xyz');
});

test('the finish time needs a running print that is not preparing and a remaining time', () => {
  const st = { state: 'printing', preparing: false, remaining_s: 600, updated_at: 1000 };
  assert.equal(finishAt(st, 5000), 1600);
  assert.equal(finishAt({ ...st, updated_at: 0 }, 5000), 5600);
  assert.equal(finishAt({ ...st, preparing: true }, 5000), null);
  assert.equal(finishAt({ ...st, remaining_s: 0 }, 5000), null);
  assert.equal(finishAt({ ...st, state: 'paused' }, 5000), null);
  assert.equal(finishAt(null, 5000), null);
});

test('heater phase: off, heating, at target (within 2 °C), cooling; unknown without a target or a reading', () => {
  assert.equal(heaterPhase(25, 0), 'off');
  assert.equal(heaterPhase(150, 220), 'heating');
  assert.equal(heaterPhase(218.5, 220), 'target');
  assert.equal(heaterPhase(240, 220), 'cooling');
  assert.equal(heaterPhase(25, undefined), null);
  assert.equal(heaterPhase(undefined, 220), null);
});

test('a link being written shows on its slot over a status that predates it; other slots and a quiet page are untouched', () => {
  const st = { state: 'idle', slots: [{ global_index: 0, spool_id: null }, { global_index: 1, spool_id: 4 }] };
  assert.equal(withPendingLinks(st, new Map()), st);
  const shown = withPendingLinks(st, new Map<number, number | null>([[0, 7], [1, null]]));
  assert.deepEqual(shown.slots.map(x => x.spool_id), [7, null]);
  assert.deepEqual(st.slots.map(x => x.spool_id), [null, 4]);   // the input is not changed
  assert.equal(withPendingLinks({ state: 'x' }, new Map([[0, 1]])).state, 'x');
});

test('review r4: a Cloud + Rinkhals printer is not "cloud only" (its moves go over Rinkhals)', async () => {
  const { cloudOnly } = await import('../../src/core/logic.ts');
  assert.equal(cloudOnly({ transport: 'cloud' }), true);
  assert.equal(cloudOnly({ transport: 'cloud', rinkhals_host: '192.0.2.5' }), false);
  assert.equal(cloudOnly({ transport: 'lan' }), false);
  assert.equal(cloudOnly(null), false);
});

test('review r4: a config over an edited form keeps only the edits; a switched printer brings its own address', async () => {
  const { keepEdits } = await import('../../src/core/logic.ts');
  const before = { host: '', name: 'Cloud K2', spoolman: 'http://a:7912' };
  const form = { ...before, spoolman: 'http://b:7912' };   // typed, not saved
  const next = { host: '192.0.2.50', name: 'S1', spoolman: 'http://a:7912' };   // the other printer's config
  assert.deepEqual(keepEdits(form, before, next), { host: '192.0.2.50', name: 'S1', spoolman: 'http://b:7912' });
  assert.deepEqual(keepEdits(form, null, next), next);
});
