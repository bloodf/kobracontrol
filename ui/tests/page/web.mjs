// The Kobra Control page through web access (GitHub #206; tests/test_webaccess.py starts the plugin, the web access
// server and a fake printer, then runs this): node ui/tests/page/web.mjs <web access URL> <access token>
// A plain browser: no window.orca, no OrcaSlicer fetch() wrapper. It gets the sign-in form, signs in with the token, and
// the page connects with the remote role (no Settings, a Sign out button); Sign out brings the form back.
// Prints one JSON line: what the page showed.
import { launch } from '@orca-plugins/ui-foundation/testing/chrome.mjs';

const [url, token] = process.argv.slice(2);
if (!url || !token) throw new Error('usage: web.mjs <web access URL> <access token>');

const PROBES = `window.__t = { violations: [], errors: [], rejections: [] };
  document.addEventListener('securitypolicyviolation', e => __t.violations.push(e.violatedDirective + ' ' + e.blockedURI));
  window.addEventListener('error', e => __t.errors.push(String(e.message)));
  window.addEventListener('unhandledrejection', e => __t.rejections.push(String(e.reason)));`;
const until = `async function until(fn, what, ms = 20000) {
  const end = Date.now() + ms;
  for (;;) { const v = fn(); if (v) return v; if (Date.now() > end) throw new Error('timed out: ' + what); await new Promise(r => setTimeout(r, 50)); }
}`;
const text = sel => `(document.querySelector(${JSON.stringify(sel)})?.textContent ?? '').trim()`;

/** evaluate() again while the page navigates (a form post, a reload): the old document's context goes away. */
async function settled(page, expression, ms = 30000) {
  const end = Date.now() + ms;
  for (;;) {
    try { return await page.evaluate(expression); } catch (e) { if (Date.now() > end) throw e; }
    await new Promise(r => setTimeout(r, 200));
  }
}

const browser = await launch();
const out = {};
try {
  const p = await browser.newPage();
  await p.size(1280, 900);
  await p.init(PROBES);
  await p.goto(url);
  out.form = await p.evaluate(`({ form: !!document.querySelector('form[action="/login"]'), scripts: document.scripts.length })`);
  await p.evaluate(`(() => { document.querySelector('#token').value = ${JSON.stringify('wrong-' + token)}; document.querySelector('form').submit(); })()`);
  out.wrong = await settled(p, `(async () => { ${until}
    await until(() => document.querySelector('.err'), 'wrong token message');
    return { error: ${text('.err')} };
  })()`);
  await p.evaluate(`(() => { document.querySelector('#token').value = ${JSON.stringify(token)}; document.querySelector('form').submit(); })()`);
  out.signedIn = await settled(p, `(async () => { ${until}
    await until(() => document.querySelector('#app > *'), 'app mounted');
    await until(() => ${text('[data-test="link"]')} === 'Connected', 'connected to the printer');
    await until(() => document.querySelector('[data-test="web-note"]'), 'web access note');
    return { orca: typeof window.orca, link: ${text('[data-test="link"]')}, note: ${text('[data-test="web-note"]')},
      settingsTab: !!document.querySelector('[data-tab="settings"]'), signOut: !!document.querySelector('[data-test="web-sign-out"]'),
      cookie: document.cookie, violations: __t.violations, errors: __t.errors, rejections: __t.rejections };
  })()`);
  await p.evaluate(`document.querySelector('[data-test="web-sign-out"]').click()`);
  out.signedOut = await settled(p, `(async () => { ${until}
    await until(() => document.querySelector('form[action="/login"]'), 'sign-in form again');
    return { form: true };
  })()`);
  await p.close();
} finally {
  await browser.close();
}
console.log(JSON.stringify(out));
