// The page tests' host double, helpers and CSP. Chrome itself comes from ui-foundation's shared launcher
// (testing/chrome.mjs): at most 4 browsers machine-wide, one per run, --use-mock-keychain --password-store=basic,
// cleaned up on any exit.
export { launch, workers } from '@orca-plugins/ui-foundation/testing/chrome.mjs';

export const CSP = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; media-src blob:; connect-src 'none'; font-src data:";

/** Installed before the page's own scripts: a scripted OrcaSlicer bridge plus probes for CSP, errors and rejections. */
export const MOCK_HOST = `
window.__t = { sent: [], handler: null, submits: [], violations: [], rejections: [], errors: [], acks: new Set(), seq: 0 };
window.orca = {
  postMessage(m) { __t.sent.push(JSON.parse(JSON.stringify(m))); },
  onMessage(h) { __t.handler = h; },
  submit(r) { __t.submits.push(JSON.parse(JSON.stringify(r))); },
};
document.addEventListener('securitypolicyviolation', e => __t.violations.push(e.violatedDirective + ' ' + e.blockedURI));
window.addEventListener('unhandledrejection', e => __t.rejections.push(String(e.reason && e.reason.message || e.reason)));
window.addEventListener('error', e => __t.errors.push(String(e.message)));
`;

/** Scenario helpers, evaluated in the page before each scenario body. */
export const HELPERS = `
const doc = document;
const sleep = ms => new Promise(r => setTimeout(r, ms));   // only for polling in until() and for asserting that nothing happens
const frame = () => new Promise(r => requestAnimationFrame(() => r()));
// settle: the page is quiet when its DOM has not changed for three animation frames (frames slow down under load,
// so the wait scales with the machine); capped, so an animated page cannot hang a scenario.
async function settle() {
  await sleep(0);
  let quiet = 0, dirty = false;
  const obs = new MutationObserver(() => { dirty = true; });
  obs.observe(document, { subtree: true, childList: true, attributes: true, characterData: true });
  const end = performance.now() + 5000;
  while (quiet < 3 && performance.now() < end) { dirty = false; await frame(); quiet = dirty ? 0 : quiet + 1; }
  obs.disconnect();
}
async function until(test, what, ms = 15000) { const end = performance.now() + ms; while (!test()) { if (performance.now() > end) throw new Error('timed out: ' + (what || test)); await sleep(20); } }
function assert(c, what) { if (!c) throw new Error('assertion failed: ' + what); }
// Every DOM node serializes to {}, so any two elements would be equal: give each node its own name, to compare the real ones.
const __nodes = new WeakMap(); let __node = 0;
const nodeKey = (k, v) => { if (!(v instanceof Node)) return v; if (!__nodes.has(v)) __nodes.set(v, ++__node); return 'node ' + __nodes.get(v) + ' ' + (v.outerHTML || v.nodeName).slice(0, 120); };
function eq(a, b, what) { const x = JSON.stringify(a, nodeKey), y = JSON.stringify(b, nodeKey); if (x !== y) throw new Error(what + ': ' + x + ' !== ' + y); }
const sent = () => __t.sent;
const last = (type, cmd) => [...__t.sent].reverse().find(m => m.type === type && (cmd === undefined || m.cmd === cmd));
const cmds = name => __t.sent.filter(m => m.type === 'cmd' && m.cmd === name);
async function post(m) { if (!__t.handler) await until(() => __t.handler, 'bridge handler'); __t.handler(JSON.parse(JSON.stringify(m))); await settle(); }
const reply = (msg, result) => post({ type: 'reply', id: msg.id, result });
const fail = (msg, error, extra) => post({ type: 'reply', id: msg.id, error, ...(extra || {}) });
const q = (sel, root = document) => root.querySelector(sel);
const qa = (sel, root = document) => [...root.querySelectorAll(sel)];
// An overlay is settled when no animation is running on it (foundation 6 animates with CSS, it has no enter-active class).
const settled = el => !!el && !(el.getAnimations?.().length);
const byTest = name => document.querySelector('[data-test="' + name + '"]');
const text = el => (el ? el.textContent.replace(/\\s+/g, ' ').trim() : '');
const btn = (label, root = document) => qa('button', root).find(b => text(b) === label || b.getAttribute('aria-label') === label);
const dialogEl = () => document.querySelector('.oui-dialog');
const dialogOpen = () => !!dialogEl();
// Settings show one section at a time (OuiSettings tabs): acting on a field in another section opens its tab first, as a user would.
async function reveal(el) { const sec = el && el.closest && el.closest('.oui-settings-body [hidden]'); if (!sec) return;
  const tab = document.querySelector('.oui-settings-link[data-section="' + CSS.escape(sec.id) + '"]'); if (tab) { tab.click(); await settle(); } }
async function click(el) { assert(el, 'element to click'); await reveal(el); el.click(); await settle(); }
let __n = 0;
async function cdp(req) { const id = 'r' + (++__n); __cdp(JSON.stringify({ ...req, id })); await until(() => __t.acks.has(id), 'cdp ' + req.op); await settle(); }
async function type(el, value) { assert(el, 'element to type into'); await reveal(el); el.focus(); if (el.select) el.select(); await cdp({ op: 'key', key: 'Backspace' }); if (value !== '') await cdp({ op: 'type', text: value }); }
const press = (key, shift) => cdp({ op: 'key', key, shift: !!shift });
// A drag with the real mouse: press on an element, move to others with the button held, release (each at the element's centre).
const centre = el => { const r = el.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; };
async function mdown(el) { assert(el, 'element to press'); el.scrollIntoView({ block: 'nearest' }); await settle(); const [x, y] = centre(el); await cdp({ op: 'mouse', type: 'mousePressed', x, y }); }
async function mmove(el) { assert(el, 'element to move to'); const [x, y] = centre(el); await cdp({ op: 'mouse', type: 'mouseMoved', x, y }); }
async function mup(el) { assert(el, 'element to release on'); const [x, y] = centre(el); await cdp({ op: 'mouse', type: 'mouseReleased', x, y }); }
async function mouse(el) { assert(el, 'element for a real click'); await reveal(el); el.scrollIntoView({ block: 'center' }); await settle(); const r = el.getBoundingClientRect(); await cdp({ op: 'clickAt', x: r.left + r.width / 2, y: r.top + r.height / 2 }); }
async function answer(which) { await until(dialogOpen, 'dialog'); const el = dialogEl(); await click(q('[data-dlg="' + which + '"]', el)); await until(() => dialogEl() !== el, 'dialog closed'); }
const yes = () => answer('yes');
const no = () => answer('no');
const dialogText = () => text(dialogEl());
`;

/** Fill the boot JSON the way the plugin does (json_for_html) and add the CSP meta. */
export function preparePage(html, boot) {
  const json = JSON.stringify(boot).replace(/</g, '\\u003c').replace(/>/g, '\\u003e').replace(/&/g, '\\u0026');
  if (!html.includes('__BOOT__')) throw new Error('page has no __BOOT__ slot');
  return html.replace('__BOOT__', () => json).replace('<head>', `<head><meta http-equiv="Content-Security-Policy" content="${CSP}">`);
}
