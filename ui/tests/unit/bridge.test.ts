// bridge.request (KBR-007): a reply that never comes rejects with the ReplyError callers already handle.
import { test } from 'node:test';
import assert from 'node:assert/strict';

const sent: any[] = [];
let handler: (m: unknown) => void = () => {};
(globalThis as any).window = { orca: { postMessage: (m: unknown) => sent.push(m), onMessage: (h: (m: unknown) => void) => { handler = h; } } };
const bridge = await import('../../src/core/bridge.ts');
bridge.attach();
bridge.setNoReplyText(() => 'No answer from Kobra Control');

test('a request without a reply rejects with a ReplyError after its timeout', async () => {
  await assert.rejects(bridge.request({ type: 'hello' }, 20), (e: unknown) => e instanceof bridge.ReplyError && e.message === 'No answer from Kobra Control');
});

test('a reply in time resolves; a late reply after the timeout is not taken for it', async () => {
  const p = bridge.command('files', {}, 1, 1000);
  handler({ type: 'reply', id: sent.at(-1).id, result: { files: [] } });
  assert.deepEqual(await p, { files: [] });
  const late = bridge.request({ type: 'config' }, 20);
  const id = sent.at(-1).id;
  await assert.rejects(late, bridge.ReplyError);
  handler({ type: 'reply', id, result: {} });   // goes to the listeners, not to a waiter
});

test('0 waits for an answer however long it takes (a dialog, the Tracker’s own timeout)', async () => {
  const p = bridge.request({ type: 'allow_hosts' }, 0);
  await new Promise(r => setTimeout(r, 40));
  handler({ type: 'reply', id: sent.at(-1).id, result: 'yes' });
  assert.equal(await p, 'yes');
});

test('the default is a minute', () => { assert.equal(bridge.REQUEST_TIMEOUT_MS, 60_000); });
