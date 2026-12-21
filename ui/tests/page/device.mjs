// The Kobra Control page in OrcaSlicer's Device tab, through a real upload bridge (tests/test_device_tab.py starts the
// plugin, its bridge and a fake printer, then runs this): node ui/tests/page/device.mjs <bridge URL> <API key>
// The page is loaded the way PrinterWebView loads it: from the bridge's URL, with the fetch() wrapper OrcaSlicer 2.5.3
// adds once the page loaded (PrinterWebView::SendAPIKey, copied below) and no window.orca. Then once without the key,
// as in a browser outside OrcaSlicer. Prints one JSON line: what the page showed.
import { launch } from '@orca-plugins/ui-foundation/testing/chrome.mjs';

const [url, key] = process.argv.slice(2);
if (!url || !key) throw new Error('usage: device.mjs <bridge URL> <API key>');

// OrcaSlicer's own user script (src/slic3r/GUI/PrinterWebView.cpp, SendAPIKey), the key in place of its %s.
const ORCA_KEY_SCRIPT = `
    if (window.fetch) {
        const originalFetch = window.fetch;
        window.fetch = function(input, init = {}) {
            init.headers = init.headers || {};
            init.headers['X-API-Key'] = ${JSON.stringify(key)};
            return originalFetch(input, init);
        };
    }`;
const PROBES = `window.__t = { violations: [], errors: [], rejections: [] };
  document.addEventListener('securitypolicyviolation', e => __t.violations.push(e.violatedDirective + ' ' + e.blockedURI));
  window.addEventListener('error', e => __t.errors.push(String(e.message)));
  window.addEventListener('unhandledrejection', e => __t.rejections.push(String(e.reason)));`;

// The channel as the page sees it: hellos sent, and polls failing while __net.down (the plugin restarting, a sleep).
const NET = `window.__net = { down: false, hellos: 0 };
  { const f = window.fetch; window.fetch = function(input, init = {}) {
      const path = String(input);
      if (path.endsWith('/orca/message') && String(init.body || '').includes('"type":"hello"')) __net.hellos++;
      if (__net.down && path.endsWith('/orca/poll')) return Promise.reject(new TypeError('Failed to fetch'));
      const answer = f(input, init);
      // printer keys as the tab gets them: the plugin never sends them here, and the page must not list them either
      return path.endsWith('/orca/poll') ? answer.then(async r => new Response((await r.text())
        .replace('"printer_keys": []', '"printer_keys": [{"id": "p1", "name": "Shop", "key": "KEY-shop"}]'), { status: r.status })) : answer;
  } }`;

const until = `async function until(fn, what, ms = 20000) {
  const end = Date.now() + ms;
  for (;;) { const v = fn(); if (v) return v; if (Date.now() > end) throw new Error('timed out: ' + what); await new Promise(r => setTimeout(r, 50)); }
}`;
const text = sel => `(document.querySelector(${JSON.stringify(sel)})?.textContent ?? '').trim()`;

const browser = await launch();
const out = {};
try {
  const p = await browser.newPage();
  await p.size(1280, 900);
  await p.init(PROBES + NET + ORCA_KEY_SCRIPT);
  await p.goto(url);
  out.withKey = await p.evaluate(`(async () => { ${until}
    await until(() => document.querySelector('#app > *'), 'app mounted');
    await until(() => document.querySelector('[data-test="devicetab-note"]'), 'Device tab note');
    await until(() => ${text('[data-test="link"]')} === 'Connected', 'connected to the printer');
    await until(() => document.querySelector('[data-test="sync-project"]'), 'ACE card with its sync button');
    const sync = document.querySelector('[data-test="sync-project"]');
    // GitHub #214: the channel back after it was offline says hello again, so a restarted plugin has the printer.
    const hellos = __net.hellos;
    __net.down = true;
    await until(() => document.querySelector('[data-test="devicetab-offline"]'), 'offline banner');
    __net.down = false;
    await until(() => __net.hellos > hellos, 'hello again once the channel is back');
    await until(() => ${text('[data-test="link"]')} === 'Connected', 'connected again');
    document.querySelector('[data-tab="settings"]').click();
    (await until(() => document.querySelector('.oui-settings-link[data-section="bridge-h"]'), 'Settings')).click();
    const key = await until(() => document.querySelector('[data-test="bridge-key"]'), 'the upload bridge settings');
    const bridge = { key: key.value, printerKeys: !!document.querySelector('[data-test="bridge-printer-keys"]') };
    return { bridge, rehello: __net.hellos - hellos, orca: typeof window.orca, link: ${text('[data-test="link"]')}, note: ${text('[data-test="devicetab-note"]')},
      syncDisabled: sync.disabled, syncTitle: sync.title, refused: !!document.querySelector('[data-test="devicetab-refused"]'),
      violations: __t.violations, errors: __t.errors, rejections: __t.rejections };
  })()`);
  await p.close();

  const q = await browser.newPage();
  await q.init(PROBES);
  await q.goto(url);
  out.withoutKey = await q.evaluate(`(async () => { ${until}
    await until(() => document.querySelector('[data-test="devicetab-refused"]'), 'refused banner');
    return { refused: ${text('[data-test="devicetab-refused"]')}, violations: __t.violations, errors: __t.errors, rejections: __t.rejections };
  })()`);
  await q.close();
} finally {
  await browser.close();
}
console.log(JSON.stringify(out));
