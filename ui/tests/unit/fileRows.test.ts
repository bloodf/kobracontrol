import { test } from 'node:test';
import assert from 'node:assert/strict';
import { cloudRows, fileRevision } from '../../src/core/fileRows.ts';

const file = { name: 'Plate #1.gcode', size: 42, timestamp: 123 };
const a = { ...file, cloud_ref: 'first-object' };
const b = { ...file, cloud_ref: 'other-object' };

test('cloud row ids follow the full revision when a namesake arrives first', () => {
  const original = cloudRows([a], [], 1);
  const next = cloudRows([b, a, { ...a, size: 43 }, { ...a, timestamp: 124 }], original, 2);
  assert.equal(next[1].id, original[0].id);
  assert.equal(new Set(next.map(f => f.id)).size, 4);
  assert.ok(next.every(f => f.ambiguous && !f.id.includes(f.cloud_ref!)));
  assert.deepEqual(cloudRows([...next].reverse(), next, 3).map(f => f.id), next.map(f => f.id).reverse());
  assert.deepEqual(fileRevision(a), [42, 123, 'first-object']);
  assert.deepEqual(fileRevision(file), [42, 123]);
});

test('identical or missing cloud references never merge rows or change a distinct name', () => {
  const other = { ...file, name: 'Plate #1.gcode (2)' };
  const entries = [file, a, other, file, a, { ...file, name: '/1/0' }];
  const rows = cloudRows(entries, [], 1);
  assert.deepEqual(rows.map(f => f.name), entries.map(f => f.name));
  assert.equal(new Set(rows.map(f => f.id)).size, entries.length);
  assert.ok(rows.filter(f => f.name === file.name).every(f => f.ambiguous));
  assert.deepEqual(rows[2], { ...other, id: other.name });
  assert.deepEqual(cloudRows(entries, rows, 2), rows);
  assert.deepEqual(cloudRows([a], rows, 3), [{ ...a, id: a.name }]);
});
