// Web access (GitHub #206, src/kobracontrol/webaccess.py): the page in a browser outside OrcaSlicer. Its transport is the
// foundation's browser host: every request same-origin with the session cookie (credentials 'same-origin'), never a key
// of its own; a refused session (401) stops polling so a signed-out page doesn't hammer the server. Sign out ends the
// session and reloads (the server's sign-in page); Settings' host names are cleaned the way the plugin stores them.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { copyFileSync, mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { hostList, signOut } from '../../src/core/remote.ts';

// The shipped transport itself: node strips types only outside node_modules, so a copy of the foundation's file is loaded.
const source = fileURLToPath(new URL('../../node_modules/@orca-plugins/ui-foundation/src/browserHost.ts', import.meta.url));
const copy = join(mkdtempSync(join(tmpdir(), 'kc-host-')), 'browserHost.ts');
copyFileSync(source, copy);
const { browserHostState, installBrowserHost } = await import(pathToFileURL(copy).href);

test('sign out posts /logout same-origin, then reloads, even when the server is gone', async () => {
  const calls: [string, RequestInit][] = [];
  let reloaded = 0;
  await signOut(async (p, i) => { calls.push([p, i]); return { ok: true, status: 204 }; }, () => { reloaded++; });
  assert.deepEqual(calls.map(([p, i]) => [p, i.method, i.credentials]), [['/logout', 'POST', 'same-origin']]);
  assert.equal(reloaded, 1);
  await assert.rejects(signOut(async () => { throw new Error('offline'); }, () => { reloaded++; }));
  assert.equal(reloaded, 2);
});

test('host names: commas or spaces, lower case, no repeats, no blanks', () => {
  assert.deepEqual(hostList(' My-PC.tail1.ts.net, my-pc.tail1.ts.net  nas.local ,,'), ['my-pc.tail1.ts.net', 'nas.local']);
  assert.deepEqual(hostList(''), []);
});

test('the browser transport sends the cookie, no key, and stops polling once the session is refused', async () => {
  const requests: { path: string; init: any }[] = [];
  let polls = 0;
  const win: any = {
    location: { protocol: 'http:' },
    crypto: { getRandomValues: (a: Uint8Array) => a.fill(7) },
    setTimeout: (fn: () => void) => { fn(); return 0; },
    fetch: async (path: string, init: any) => {
      requests.push({ path, init });
      if (path === '/orca/poll') polls++;
      return { ok: false, status: 401, json: async () => ({}) };
    },
  };
  assert.equal(installBrowserHost({ offlineText: () => 'offline' }, win), true);
  const replies: any[] = [];
  win.orca.onMessage((m: any) => replies.push(m));
  win.orca.postMessage({ type: 'hello', id: 1 });
  await new Promise(r => setTimeout(r, 20));
  assert.equal(browserHostState(), 'refused');
  assert.equal(polls, 1);   // a refused session is not polled again
  for (const r of requests) {
    assert.equal(r.init.credentials, 'same-origin');
    assert.equal(r.init.method, 'POST');
    assert.ok(!('X-Api-Key' in r.init.headers), 'no key from the page');
    assert.match(r.init.headers['X-Orca-Session'], /^[0-9a-f]{32}$/);
  }
  assert.deepEqual(replies, [{ type: 'reply', id: 1, error: 'offline' }]);   // the page is not left waiting
});
