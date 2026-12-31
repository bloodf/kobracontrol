// The print dialog's page rules (src/core/printsetup.ts), the same cases as tests/test_printsetup.py.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { checkChoice, issueKey, trayList, type PdFilament, type PdSlot } from '../../src/core/printsetup.ts';

const fam = (type: string) => type.split(' ')[0];
const slot = (tray: number, type: string, colour: string, usable = true): PdSlot =>
  ({ tray, global_index: tray - 4, box_id: 0, index: tray - 4, type, family: fam(type), material: type, colour, usable, spool: '' });
const fil = (index: number, type: string, colour: string): PdFilament => ({ index, type, family: fam(type), material: type, colour, grams: 1 });
const SLOTS = [slot(4, 'PLA', '#FF0000'), slot(5, 'PETG', '#0000FF'), slot(6, '', '#000000', false), slot(7, 'PLA', '#00FF00')];

test('blocking, warning and hint kinds', () => {
  const fils = [fil(0, 'PLA', '#FF0000'), fil(1, 'PETG', '#FF0000'), fil(2, 'PLA', '#FFFFFF'), fil(3, 'PLA', '#FF0000'), fil(4, 'PLA', '#FF0000'),
    fil(5, 'PLA SILK', '#FF0000')];
  const { blocking, warnings, hints } = checkChoice(fils, SLOTS, { 0: 4, 1: 4, 2: 7, 3: 6, 4: -1, 5: 4 }, ['2:7', '0:5']);
  assert.deepEqual(blocking.map(b => [b.kind, b.f]), [['material', 1], ['empty', 3], ['none', 4]]);
  assert.deepEqual(warnings.map(w => w.id), ['variant:5:4']);
  assert.deepEqual(hints.map(h => h.id), ['colour:2:7']);
});

test('a missing slot and a filament with no choice block printing', () => {
  assert.equal(checkChoice([fil(0, 'PLA', '#FF0000')], SLOTS, { 0: 99 }).blocking[0].kind, 'empty');
  assert.equal(checkChoice([fil(0, 'PLA', '#FF0000')], SLOTS, {}).blocking[0].kind, 'none');
});

test('a clean match has no issue', () => {
  const r = checkChoice([fil(0, 'PLA', '#FF0000')], SLOTS, { 0: 4 });
  assert.deepEqual([r.blocking, r.warnings, r.hints], [[], [], []]);
});

test('the colour hint is the plugin\'s verdict (delta_e), never the page\'s own RGB distance', () => {
  // Neon review #10: the page no longer measures colours; the plugin's list (filmatch.delta_e) decides.
  const blues = [slot(4, 'PLA', '#0000FF'), slot(5, 'PLA', '#0050FF')];
  assert.deepEqual(checkChoice([fil(0, 'PLA', '#0000FF')], blues, { 0: 5 }, []).hints, []);
  assert.deepEqual(checkChoice([fil(0, 'PLA', '#0000FF')], blues, { 0: 5 }, ['0:5']).hints.map(h => h.id), ['colour:0:5']);
});

test('an untagged plain slot takes a variant preset as OrcaSlicer sent it (printsetup._matched, GitHub #247)', () => {
  // The ACE says "PLA" for any spool it has no tag for ("loose"): a PLA Matte preset's job (sent "PLA") takes it without
  // a warning; an RFID plain PLA slot, a slot naming its variant and what OrcaSlicer sent itself still warn.
  const matte: PdFilament = { ...fil(0, 'PLA MATTE', '#FF0000'), sent_material: 'PLA' };
  const silk = fil(1, 'PLA SILK', '#FF0000');   // a Goofoo preset: OrcaSlicer sent "PLA Silk" itself
  const loose = { ...slot(4, 'PLA', '#FF0000'), loose: true }, tagged = slot(5, 'PLA', '#FF0000'), named = slot(6, 'PLA MATTE', '#FF0000');
  const all = [loose, tagged, named];
  const warns = (f: PdFilament, tray: number) => checkChoice([f], all, { [f.index]: tray }).warnings.map(w => w.id);
  assert.deepEqual([warns(matte, 4), warns(matte, 5), warns(matte, 6)], [[], ['variant:0:5'], []]);
  assert.deepEqual([warns(silk, 4), warns(silk, 6)], [['variant:1:4'], ['variant:1:6']]);
  assert.deepEqual(warns(fil(2, 'PLA', '#FF0000'), 6), ['variant:2:6']);
});

test('a confirmation key ignores order', () => {
  const a = { id: 'material:1:4', kind: 'material' as const, f: 1, tray: 4 }, b = { ...a, id: 'material:0:5' };
  assert.equal(issueKey([a, b]), issueKey([b, a]));
});

test('trayList: file_print trays and filaments indexed by project filament (printsetup.tray_list)', () => {
  const r = trayList([fil(0, 'PLA', '#FF0000'), fil(2, 'PETG', '#0000FF')], { 0: 7, 2: 5 });
  assert.deepEqual(r.trays, [7, -1, 5]);
  assert.deepEqual(r.filaments, [{ colour: '#FF0000', type: 'PLA' }, { colour: '#FFFFFF', type: '' }, { colour: '#0000FF', type: 'PETG' }]);
  assert.deepEqual(trayList([fil(1, 'PLA', '#FF0000')], {}).trays, [-1, -1], 'no choice yet: -1');
});
