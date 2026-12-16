// OrcaSlicer's injected element styles go into the lowest cascade layer, so foundation 6's layered ones win.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { layerHostStyles } from '../../src/core/host-styles.ts';

function fakeDoc(host: { textContent: string } | null) {
  const head: { textContent: string }[] = [];
  return {
    head, doc: {
      getElementById: (id: string) => (id === 'orca-plugin-defaults' ? host : null),
      createElement: () => ({ textContent: '' }),
      head: { prepend: (el: { textContent: string }) => { head.unshift(el); } },
    } as unknown as Document,
  };
}

test('the host\'s default styles move into a layer declared before all others', () => {
  const host = { textContent: 'button{color:#fff}' };
  const { head, doc } = fakeDoc(host);
  layerHostStyles(doc);
  assert.equal(head[0].textContent, '@layer orca-host;');
  assert.equal(host.textContent, '@layer orca-host { button{color:#fff} }');
});

test('without the host\'s styles (a browser over web access) the page adds nothing', () => {
  const { head, doc } = fakeDoc(null);
  layerHostStyles(doc);
  assert.equal(head.length, 0);
});
