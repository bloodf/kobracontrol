// The print setup's slot names, numbers and ink (src/print/slots.ts, KBR-033). slots.ts reads the page catalogue
// (core/i18n), whose imports leave out ".ts" as Vite allows: a resolve hook adds it, and a bare document stands in.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { register } from 'node:module';

register('data:text/javascript,' + encodeURIComponent(`export async function resolve(spec, ctx, next) {
  try { return await next(spec, ctx); } catch (e) { if (spec.startsWith('.') && !/\\.\\w+$/.test(spec)) return next(spec + '.ts', ctx); throw e; } }`));
(globalThis as any).document = { getElementById: () => null, createElement: () => ({}) };
const { inkOn, slotName, slotNumber } = await import('../../src/print/slots.ts');

const slot = (box_id: number, index: number) => ({ tray: 0, global_index: 0, box_id, index, type: 'PLA', family: 'PLA', material: 'PLA', colour: '#fff', usable: true, spool: '' });

test('ink: dark on light colours, white on dark ones, dark for anything unreadable', () => {
  assert.equal(inkOn('#FFFFFF'), '#111');
  assert.equal(inkOn('#FFFF00'), '#111');
  assert.equal(inkOn('#000000'), '#fff');
  assert.equal(inkOn('1E3A8A'), '#fff');
  assert.equal(inkOn(''), '#111');
  assert.equal(inkOn(undefined as unknown as string), '#111');
});

test('numbers: 1..4 with one ACE, ACE-slot with several, H for the spool holder', () => {
  const one = [slot(0, 0), slot(0, 3), slot(-1, 0)];
  assert.equal(slotNumber(one[1], one), '4');
  assert.equal(slotNumber(one[2], one), 'H1');
  const two = [...one, slot(1, 2)];
  assert.equal(slotNumber(two[3], two), '2-3');
  assert.equal(slotNumber(two[1], two), '1-4');
});

test('names: ACE n · Slot m, the spool holder by its name, "?" for no slot', () => {
  assert.equal(slotName(slot(0, 1)), 'ACE 1 · Slot 2');
  assert.match(slotName(slot(-1, 0)), / · Slot 1$/);
  assert.equal(slotName(undefined), '?');
});
