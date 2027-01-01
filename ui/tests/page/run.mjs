// Behaviour tests of the built Kobra Control page (src/kobracontrol/ui/app.html), in owned headless Chrome under a
// host-like CSP, with a scripted OrcaSlicer bridge. Each scenario gets a fresh page.
//   node tests/page/run.mjs [name-filter]          PAGE=<page with icons> is set by tests/test_ui_page.py
import { readFile } from 'node:fs/promises';
import { execFileSync } from 'node:child_process';
import { pathToFileURL } from 'node:url';
import { writeFile, mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { launch, workers as poolSize, MOCK_HOST, HELPERS, preparePage } from './cdp.mjs';
import { PRINT_DATA } from './print-data.mjs';
import { es } from '../../src/core/locales/es.ts';
import { de } from '../../src/core/locales/de.ts';
import { zhCN } from '../../src/core/locales/zh-CN.ts';
import { pl } from '../../src/core/locales/pl.ts';
import { ru } from '../../src/core/locales/ru.ts';

const here = dirname(fileURLToPath(import.meta.url));
const repo = resolve(here, '../../..');

async function pageWithIcons() {
  if (process.env.PAGE) return readFile(process.env.PAGE, 'utf8');
  return execFileSync('python3', ['-c', 'import sys; sys.path.insert(0, "scripts"); import build; sys.stdout.write(build.page_html("app.html"))'],
    { cwd: repo, encoding: 'utf8', maxBuffer: 64 << 20 });
}

// Web access (KBR-033): the remote role as the server has it (webaccess.role, a config cut by webaccess.outbound), and
// its own check of what a remote page sent. A scenario with { remote: true } runs with that boot data, and fails when
// the page sent anything allowed() refuses: the page's gate and the server's table can't drift.
const PY_WEB = 'import sys, json; sys.path.insert(0, "src/kobracontrol"); import webaccess; ';
const REMOTE = JSON.parse(execFileSync('python3', ['-c', PY_WEB + `cfg = {"type": "config", "version": "0.1.0", "limits": {"nozzle_max": 300, "bed_max": 100},
  "settings": {"host": "192.168.1.50", "printer_name": "Bench Kobra", "ui_language": "auto", "camera_enabled": False, "auto_leveling": True,
    "vibration_compensation": True, "spoolman_url": "http://box:7912", "spoolman_auto": True, "spoolman_report_usage": True, "printers": []},
  "certificate": {"found": True, "source": "bundled"}, "spooler": {"installed": True, "url": "https://example.org/spooler"}, "located": None}
print(json.dumps({"role": webaccess.role(), "config": webaccess.outbound(cfg)}))`], { cwd: repo, encoding: 'utf8' }));
// KBR-008: the print window's options over Anycubic Cloud, as the plugin's print_features gives them (all unsupported):
// the Files tab must send the same, never a default the window would lock.
const CLOUD_OPTIONS = JSON.parse(execFileSync('python3', ['-c', 'import sys, json; sys.path[:0] = ["src/kobracontrol", "tests"]; import fake_orca; fake_orca.install_orca(); '
  + 'import plugin, printsetup; f = plugin.print_features("cloud:42", {"features": {}}); print(json.dumps({k: f[printsetup.FEATURES[k]] for k in printsetup.OPTIONS}))'],
  { cwd: repo, encoding: 'utf8' }));
const refusedByServer = sent => JSON.parse(execFileSync('python3', ['-c', PY_WEB + 'print(json.dumps([m for m in json.load(sys.stdin) if not webaccess.allowed(m)]))'],
  { cwd: repo, encoding: 'utf8', input: JSON.stringify(sent) }));

const PRELUDE = `
const DRY0 = {status: 0, target_temp: 0, duration: 0, remain_time: 0, humidity: null, current_temp: null};
const slot = (g, box, i, o) => ({global_index: g, box_id: box, box_pos: box < 0 ? 0 : box + 1, index: i, status: 5, type: 'PLA', color: [229, 72, 77], rfid: null, sku: null,
  activity: '', tray: g, usable: true, spool_id: null, ...o});
const SLOTS = () => [slot(0, -1, 0, {type: 'PETG', color: [62, 99, 221]}), slot(1, -1, 1, {status: 0, type: '', color: [255, 255, 255]}), slot(2, -1, 2),
  slot(3, 0, 0, {activity: 'loaded'}), slot(4, 0, 1, {type: 'ABS', color: [20, 20, 20]}), slot(5, 0, 2, {status: 0, type: ''}), slot(6, 0, 3, {activity: 'loading'})];
const VIEW = extra => ({connected: true, state: 'idle', preparing: false, kobra_state: 'free', printer_name: 'Bench Kobra', model: 'Kobra X', firmware: '1.0',
  filename: '', progress: 0, layer: 0, total_layers: 0, elapsed_s: 0, remaining_s: 0, task_id: '', nozzle_temp: 25, nozzle_target: 0, bed_temp: 24, bed_target: 0,
  fan_pct: 30, light_on: false, speed_mode: 2, storage: {}, skipped_objects: [], pause_reason: null, last_error: null,
  box_set_failed: false, updated_at: 1700000000, mode: 'ace_hub', slots: SLOTS(), loaded_slot: 3,
  ace_units: [{id: 0, auto_feed: false, drying: DRY0}], can: {pause: false, resume: false, stop: false, move: true, heat: true, feed: true, print: true},
  profile: {known: true, verified: true, name: 'Anycubic Kobra X', mode_id: '20030', single_client: false}, ...extra});
const PRINTING = extra => VIEW({state: 'printing', kobra_state: 'printing', job_id: 'run-a', filename: 'benchy.gcode', progress: 37, layer: 142, total_layers: 380, elapsed_s: 4100, remaining_s: 7000,
  nozzle_temp: 219.6, nozzle_target: 220, bed_temp: 59.8, bed_target: 60, can: {pause: true, resume: false, stop: true, move: false, heat: true, feed: false, print: false}, ...extra});
const ASSIST = {'0': true, '3': false, '4': true, '5': false};
const CERT = {found: true, source: 'Anycubic Slicer Next'};
const SETTINGS = {host: '', printer_name: 'Bench Kobra', ui_language: 'auto', ffmpeg_path: '', camera_enabled: false, auto_leveling: true, vibration_compensation: true,
  spoolman_url: 'http://box:7912', spoolman_auto: true, spoolman_report_usage: true, spooler_hint_dismissed: false};
const CONFIG = extra => ({type: 'config', settings: SETTINGS, certificate: CERT, spooler: {installed: true, url: 'https://example.org/spooler', dismissed: false}, version: '0.1.0',
  limits: {nozzle_max: 300, bed_max: 100}, ...extra});
const REQS = (o) => ({type: 'requirements', checking: false, items: [{id: 'ffmpeg', state: 'missing', details: ''},
  {id: 'anycubic_slicer', state: 'missing', details: ''}, {id: 'printer_agents', state: 'missing', details: ''},
  {id: 'spoolman', state: 'ok', details: 'http://box:7912'}, {id: 'certificate', state: 'ok', details: 'bundled'},
  {id: 'spooler', state: 'ok', details: ''}].map(i => ({...i, ...((o || {})[i.id] || {})}))});
async function connect(gen) {
  await until(() => last('hello'), 'hello sent');
  await reply(last('hello'), {address: '192.168.1.50', printer: 'Bench Kobra', generation: gen || 1});
}
async function ready(view, gen) { await connect(gen); await post(CONFIG()); await post({type: 'status', data: view || VIEW()}); }
async function tab(name) { await click(q('[data-tab="' + name + '"]')); }
async function pick(root, label) {
  assert(root, 'select to open'); await reveal(root); root.click(); await until(() => q('[data-oui-overlay=select]') && settled(q('[data-oui-overlay=select]')), 'select overlay open');
  // the overlay is positioned when the option stops moving (a filtered list shifts while it focuses its search field)
  const first = qa('[data-oui-overlay=select] [role=option]')[0];
  let at = '', steady = 0;
  await until(() => { const r = first.getBoundingClientRect(), now = r.top + ':' + r.left; steady = now === at ? steady + 1 : 0; at = now; return steady >= 5; }, 'overlay in place');
  // a printer option has its address on a second line (foundation 5.16 OuiPrinterChoice address)
  const opt = qa('[data-oui-overlay=select] [role=option]').find(o => text(o) === label || text(o.querySelector('.oui-printer-option > .oui-truncate') ?? o) === label);
  assert(opt, 'option ' + label + ' in ' + qa('[data-oui-overlay=select] [role=option]').map(text).join('|'));
  opt.click(); await settle(); await until(() => !q('[data-oui-overlay=select]'), 'overlay closed'); await settle();
}
// A slot card's colour-first spool picker: open it, set the material chip ('' is All), then choose a colour ('#rrggbb') that
// one spool has (several open a dialog); colour null is "No spool".
async function pickSpool(slot, o) {
  const root = q('[data-pick="' + slot + '"]'); assert(root, 'picker of slot ' + slot); await click(root);
  const panel = () => q('[data-pick-panel="' + slot + '"]');
  await until(panel, 'picker open');
  if (o.material !== undefined) await click(o.material ? q('.oui-spick-mat[data-material="' + o.material + '"]', panel()) : q('.oui-spick-mat:not([data-material])', panel()));
  if (o.colour === null) { await click(q('[data-spick="none"]', panel())); return; }
  const sw = q('[data-colour="' + o.colour + '"]', panel());
  assert(sw, 'colour ' + o.colour + ' in ' + qa('[data-colour]', panel()).map(e => e.dataset.colour).join('|'));
  await click(sw);
}
// Errors: banners in an alert region and error toasts (role=alert). What commands answered is a toast, bottom-right.
const toastText = el => [text(q('.oui-toast-text > strong', el)), text(q('.oui-toast-body', el))].filter(Boolean).join(' ');
const alerts = () => [...qa('[role=alert] .oui-banner').map(text), ...qa('.oui-toast[role=alert]').map(toastText)].join(' | ');
const toasts = () => qa('.oui-toast').map(toastText).join(' | ');
// The job's state chip, then what the printer is doing in it (phase, pause or error reason).
const statusText = () => [text(q('[data-test="state"]')), text(q('[data-test="state-detail"]'))].filter(Boolean).join(' · ');
const ROWS = [{id: 7, filament_id: 70, name: 'Matte Black', vendor: 'Generic', material: 'ABS', colour: '#111111', colours: [], remaining: 500, initial: 1000, low: false, use_first: false, location: 'Shelf A'},
  {id: 11, filament_id: 110, name: 'White', vendor: 'Acme', material: 'PETG', colour: '#FAFAFA', colours: [], remaining: 40, initial: 1000, low: true, use_first: true, location: ''}];
const STOCK = extra => ({spooler: {state: 'active', text: 'Spooler is running', detail: '', version: '0.21.0'},
  stock: {state: 'ok', code: 'ok', text: '', rows: ROWS, key: 's1:3', ts: Date.now() / 1000}, same_spoolman: true, usage: 'kobracontrol', bindings: {},
  available: true, reason: null, ...extra});
const PNG = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==';
const ENTRY = {id: 'abc', at: null, spool: 7, grams: 12.5, slot: 4, file: 'gcodes/benchy.gcode', error: 'Spoolman timeout', job: 'j1', printer: '192.168.1.50', printer_name: 'Bench Kobra', spoolman: 'http://box:7912'};
const USAGE = extra => ({pending: [], unconfirmed: [], acknowledged: [], acknowledged_total: 0, save_error: '', restore_notice: '', ...extra});
const DETAILS = extra => ({name: 'benchy.gcode', thumbnail: PNG,
  info: {estimated_s: 25816, layers: 1875, filament_g: 102.99, layer_height: 0.16, nozzle_temp: 205, bed_temp: 60, nozzle: 0.4, printer_model: 'Anycubic Kobra X', model_ok: true},
  materials: [{paint_index: 0, material: 'PETG', colour: '#3E63DD', grams: 84.11, slot: 0, slot_type: 'PETG', slot_colour: '#3E63DD', check: 'ok'},
    {paint_index: 4, material: 'PLA', colour: '#E10600', grams: 18.88, slot: 4, slot_type: 'ABS', slot_colour: '#141414', check: 'differs'}], ...extra});
// KBR-038: the print setup's slot rows under a printer file (file_details' "pick", files.slot_choice).
const PSLOT = (tray, type, colour, usable = true) => ({tray, global_index: tray, box_id: 0, index: tray, type, family: type, material: type, colour, usable, spool: '', fraction: usable ? 0.5 : null});
const PICK = extra => ({filaments: [{index: 0, colour: '#3E63DD', type: 'PETG', family: 'PETG', material: 'PETG', grams: 84.11},
  {index: 4, colour: '#E10600', type: 'PLA', family: 'PLA', material: 'PLA', grams: 18.88}],
  slots: [PSLOT(0, 'PETG', '#3E63DD'), PSLOT(1, 'ABS', '#141414'), PSLOT(2, 'PLA', '#E10600'), PSLOT(3, '', '#000000', false)],
  trays: {0: 0, 4: 1}, colour_far: [], ...extra});
async function openDetails(details) {
  await ready(VIEW());
  await tab('files');
  await reply(last('cmd', 'files'), {files: [{name: 'benchy.gcode', size: 4200000, timestamp: 1700000000}]});
  await click(fileRow('benchy.gcode'));
  await reply(last('cmd', 'file_details'), details);
  await until(() => q('.oui-files-preview img'), 'file details shown');
}
// The Files tab is the shared file browser over a storage that only lists and deletes (the Kobra X has no folders), so
// it has no folder tree: rows carry data-file,
// the switch between the printer's two lists carries data-list, and the bar over the table holds
// the count and, with a selection, Clear and Delete. Its own confirmation answers to data-dlg="confirm" / "cancel".
const fileRow = name => q('[data-view="files"] [data-file="' + name + '"]');
const fileNames = () => qa('[data-view="files"] [data-file]').map(e => e.getAttribute('data-file'));
const filesBar = () => q('[data-view="files"] .oui-files-bar');
const filesCount = () => text(q('[data-view="files"] .oui-files-bar [aria-live]'));
const check = name => click(q('.oui-files-check input', fileRow(name)));
const CUBE = 'cube-20261107101500_1.mp4';
const VIDEOS = () => [{filename: 'benchy-20261116215053_8.mp4', name: 'benchy', created: 1794838471, duration: 83, size: 4109048, empty: false},
  {filename: CUBE, name: 'cube', created: 1794000000, duration: 0, size: 156, empty: true}];
const videoRow = name => fileRow(name);
const tick = row => click(q('input[type=checkbox]', row));
async function openVideos(videos, view) {
  await ready(view || VIEW());
  await tab('files');
  eq(cmds('videos'), [], 'the time-lapses are not asked for until their list is opened');
  await click(q('[data-list="videos"]'));
  await until(() => last('cmd', 'videos'), 'videos asked');
  await reply(last('cmd', 'videos'), {videos: videos || VIDEOS()});
}
// After a delete the keyboard stays in the list (a row, or the list itself when it is empty), never on <body>.
const focusInList = () => { const list = q('[data-view="files"] .oui-files-list'); return !!list && list.contains(document.activeElement); };
// Shown to the user: in the page and not display: none (a hidden tab's content is neither).
const visible = el => !!el && !!el.offsetParent;
`;

const scenarios = [];
const test = (name, body, opts = {}) => scenarios.push({ name, body, ...opts });

// ------------------------------------------------------------------ connect and status
for (const lang of ['en', 'pt-BR', 'es', 'de', 'zh-CN', 'pl', 'ru']) {
  test(`controls: narrow dock keeps labels and actions visible (${lang})`, `
    await ready(VIEW({ transport: 'cloud', slots: [], ace_units: [], loaded_slot: null }));
    await document.fonts.ready;
    for (const state of [VIEW({ transport: 'cloud' }), PRINTING({ transport: 'cloud' }), PRINTING()]) {
      await post({type: 'status', data: state});
      await settle();
      const panel = byTest('temps');
      const controls = qa('.oui-control-row button,.oui-control-row input,.kc-speed,.kc-heat-set button,.kc-heat-set input', panel);
      assert(controls.length >= 7, 'machine and heater actions visible');
      const box = panel.getBoundingClientRect();
      const bad = controls.filter(el => {
        const r = el.getBoundingClientRect();
        return r.width < 1 || r.left < box.left - 1 || r.right > box.right + 1 || r.right > innerWidth + 1;
      }).map(el => el.dataset.focusKey || el.dataset.test || el.id || el.tagName);
      eq(bad, [], 'heater, fan, speed and light actions fit in the panel');
      const labels = qa('.oui-control-row-label,.kc-heat-label', panel);
      assert(labels.length >= 5, 'heater and machine labels visible');
      eq(labels.filter(el => el.scrollWidth > el.clientWidth + 1).map(el => [text(el), el.scrollWidth, el.clientWidth]), [], 'labels fit');
    }
    eq(cmds('set_light').length + cmds('set_speed').length + cmds('set_fan').length, 0, 'layout sends nothing');
  `, {lang, size: [280, 760]});
}
test('connect: hello first, the status renders, blank numbers are not zero', `
  await until(() => last('hello'), 'hello sent');
  assert(text(byTest('link')).includes('Connecting'), 'connecting pill: ' + text(byTest('link')));
  await connect();
  await post(CONFIG());
  assert(text(byTest('link')) === 'Connected', 'connected pill');
  assert(text(byTest('blank')).includes('Connecting to Bench Kobra') && !byTest('printer-head'), 'no status yet: one line says so: ' + text(byTest('blank')));
  eq(qa('[data-view="dash"] .oui-empty').filter(visible).length, 1, 'not a page of cards each saying it');
  eq(qa('[data-view="dash"] .oui-banner').length, 0, 'and no banner on top of it');
  await post({type: 'status', data: VIEW({updated_at: 0, nozzle_temp: 0, bed_temp: 0, nozzle_target: 0, bed_target: 0, fan_pct: 0})});
  assert(!byTest('blank') && text(byTest('printer-head')).includes('Bench Kobra') && text(byTest('printer-head')).includes('192.168.1.50'), 'printer and address in the page header: ' + text(byTest('printer-head')));
  assert(!text(byTest('printer-head')).includes('1.0') && !q('[data-test="rename"]', byTest('printer-head')), 'the firmware and Rename are the Printer card’s, not the header’s');
  assert(!text(q('.oui-appbar')).includes('192.168.1.50'), 'the app bar holds the state only');
  assert(text(q('[data-heater-row="nozzle"] .kc-heat-read')).includes('—'), 'no report yet: nozzle is a dash, not 0: ' + text(q('[data-heater-row="nozzle"] .kc-heat-read')));
  await post({type: 'status', data: PRINTING()});
  eq(statusText(), 'Printing', 'state');
  const job = text(byTest('job-card'));
  assert(job.includes('benchy.gcode') && job.includes('37%'), 'file and progress: ' + job);
  assert(job.includes('Layer 142 / 380'), 'layers');
  assert(job.includes('1 h 8 min') && job.includes('1 h 56 min'), 'elapsed and remaining: ' + job);
  assert(text(q('[data-heater-row="nozzle"] .kc-heat-read')).includes('219.6') && text(q('[data-heater-row="bed"] .kc-heat-read')).includes('59.8'), 'temperatures');
  eq(q('[data-test="job-card"] [role=progressbar]').getAttribute('aria-valuenow'), '37', 'progress bar');
`);

test('requests carry the printer generation', `
  await ready(PRINTING(), 7);
  await click(q('[data-test="pause"]'));
  eq(cmds('pause').map(m => m.gen), [7], 'pause for generation 7');
`);

test('a status of another generation: dropped right after hello, hello again once it persists (GitHub #214)', `
  await ready(VIEW({nozzle_temp: 25}), 3);
  const hellos = () => sent().filter(m => m.type === 'hello').length;
  await post({type: 'status', gen: 2, data: VIEW({nozzle_temp: 77})});
  await sleep(200);
  eq(hellos(), 1, 'the printer before a switch, still on its way: dropped, no hello');
  assert(!text(q('[data-heater-row="nozzle"] .kc-heat-read')).includes('77'), 'its numbers are not shown');
  await sleep(5200);
  await post({type: 'status', gen: 1, data: VIEW({nozzle_temp: 77})});   // the plugin restarted: it counts from 1 again
  await until(() => hellos() === 2, 'hello again: the page missed the switch');
  await reply(last('hello'), {address: '192.168.1.50', printer: 'Bench Kobra', generation: 1});
  await post({type: 'status', gen: 1, data: VIEW({nozzle_temp: 77})});
  await until(() => text(q('[data-heater-row="nozzle"] .kc-heat-read')).includes('77'), 'the current status shows: ' + text(q('[data-heater-row="nozzle"] .kc-heat-read')));
  await post({type: 'status', gen: 9, data: VIEW()});
  await sleep(200);
  eq(hellos(), 2, 'at most one hello every 5 s');
`);

test('preparation phases read as printing with the phase named; pause says why', `
  await ready(VIEW({state: 'printing', preparing: true, kobra_state: 'auto_leveling', filename: 'x.gcode', can: {pause: false, resume: false, stop: true, move: false, heat: true, feed: false, print: false}}));
  eq(statusText(), 'Printing · auto-leveling', 'phase named');
  assert(q('[data-test="pause"]').disabled, 'pause off while preparing');
  eq(q('[data-test="pause"]').getAttribute('aria-describedby'), 'kc-busy', 'it points at the page’s words');
  assert(text(byTest('busy-why')).includes('Pause: Available once the print has finished preparing'), 'which say why: ' + text(byTest('busy-why')));
  eq(q('[data-test="pause"]').title, 'Available once the print has finished preparing', 'and so does its tooltip');
  assert(!byTest('busy-banner') && !qa('[data-view="dash"] .oui-banner').length, 'no banner over the dashboard for the whole print');
  assert(!q('[data-test="stop"]').title, 'a button that works has no reason to give');
  assert(!q('[data-test="stop"]').disabled, 'stop allowed');
  await post({type: 'status', data: VIEW({state: 'printing', preparing: true, kobra_state: 'nozzle_heating', can: {pause: false, resume: false, stop: true, move: false, heat: true, feed: false, print: false}})});
  eq(statusText(), 'Printing · heating the nozzle', 'phase follows');
  await post({type: 'status', data: VIEW({state: 'printing', preparing: true, kobra_state: 'ace_filament_unfeeding', can: {pause: false, resume: false, stop: true, move: false, heat: true, feed: false, print: false}})});
  eq(statusText(), 'Printing · retracting filament', 'mid-print ACE phase named');
  assert(!q('[data-test="stop"]').disabled, 'stop stays allowed through every phase');
  await post({type: 'status', data: VIEW({state: 'printing', preparing: true, kobra_state: 'ace_filament_feeding', phase_unit: 1, phase_channel: 2, can: {pause: false, resume: false, stop: true, move: false, heat: true, feed: false, print: false}})});
  eq(statusText(), 'Printing · feeding filament · ACE 1 · Slot 2', 'the slot being worked on is named');
  await post({type: 'status', data: VIEW({state: 'printing', preparing: true, kobra_state: 'nozzle_heating', phase_unit: null, phase_channel: null, can: {pause: false, resume: false, stop: true, move: false, heat: true, feed: false, print: false}})});
  eq(statusText(), 'Printing · heating the nozzle', 'no slot when the report carries none');
`);

test('only the print actions that apply are shown: none when idle, Pause while printing, Resume while paused', `
  await ready(VIEW());
  for (const k of ['pause', 'resume', 'stop', 'skip-open']) assert(!byTest(k), k + ' is not shown with no print');
  assert(text(byTest('job-card')).includes('No print is running'), 'the block says so: ' + text(byTest('job-card')));
  assert(!q('[data-test="job-card"] [role=progressbar]').offsetParent, 'no progress bar without a print');
  await post({type: 'status', data: PRINTING()});
  assert(!q('[data-test="pause"]').disabled && !byTest('resume') && !q('[data-test="stop"]').disabled, 'printing: Pause and Stop, no Resume');
  assert(q('[data-test="stop"]').classList.contains('oui-btn-outlined') && q('[data-test="stop"]').classList.contains('oui-btn-danger'), 'Stop is outlined red, not solid');
  await post({type: 'status', data: PRINTING({state: 'paused', can: {pause: false, resume: true, stop: true, move: true, heat: true, feed: true, print: false}})});
  assert(!byTest('pause') && !q('[data-test="resume"]').disabled, 'paused: Resume takes its place');
  await click(q('[data-test="resume"]'));
  eq(cmds('resume').length, 1, 'resume sent without asking');
`);

test('a command under way spins its button and moves nothing; errors persist with the reason', `
  await ready(PRINTING());
  const top = q('[data-test="job-card"]').getBoundingClientRect().top;
  await click(q('[data-test="pause"]'));
  assert(q('[data-test="pause"]').classList.contains('oui-btn-loading'), 'the button shows it is waiting');
  assert(!qa('[data-view="dash"] .oui-banner').length, 'no banner for a command under way');
  eq(q('[data-test="job-card"]').getBoundingClientRect().top, top, 'the page did not jump');
  assert(q('[data-test="pause"]').disabled, 'no double send');
  await fail(last('cmd', 'pause'), 'printer refused the pause');
  assert(alerts().includes('Pause failed: printer refused the pause'), 'error shown: ' + alerts());
  await post({type: 'status', data: PRINTING()});
  assert(alerts().includes('printer refused'), 'error persists across status updates');
  await click(q('.oui-toast[role=alert] .oui-toast-close'));
  await until(() => !alerts(), 'closed by the user');
`);

// ------------------------------------------------------------------ protected actions
test('stop asks first: cancel sends nothing, confirm sends stop', `
  await ready(PRINTING(), 3);
  await click(q('[data-test="stop"]'));
  assert(dialogOpen() && dialogText().includes('Bench Kobra'), 'asks, naming the printer: ' + dialogText());
  await no();
  eq(cmds('stop'), [], 'cancel sends nothing');
  await click(q('[data-test="stop"]'));
  await yes();
  eq(cmds('stop').map(m => [m.args, m.gen]), [[{job_id: 'run-a'}, 3]], 'confirmed stop for this run on generation 3');
  await reply(last('cmd', 'stop'), true);
  await until(() => toasts().includes('Stop sent'), 'result shown');
`);

test('dialog keeps focus inside and returns it', `
  await ready(PRINTING());
  q('[data-test="stop"]').focus();
  await press('Enter');
  await until(dialogOpen, 'stop asks');
  await until(() => dialogEl().contains(document.activeElement), 'focus moves into the dialog');
  for (let i = 0; i < 4; i++) { await press('Tab'); assert(dialogEl().contains(document.activeElement), 'Tab stays inside the dialog'); }
  await press('Tab', true);
  assert(dialogEl().contains(document.activeElement), 'Shift+Tab stays inside');
  eq(dialogEl().getAttribute('role'), 'dialog', 'role'); eq(dialogEl().getAttribute('aria-modal'), 'true', 'modal');
  await press('Escape');
  await until(() => !dialogOpen(), 'Escape cancels');
  await until(() => document.activeElement === q('[data-test="stop"]'), 'focus returns to the Stop button');
  eq(cmds('stop'), [], 'cancel sends nothing');
`);

test('heating asks first; blank never sends 0; limits come from config; Off needs no question', `
  await ready(VIEW());
  assert(q('[data-set="nozzle"]').disabled, 'Set disabled while blank');
  assert(!q('[data-off="nozzle"]') && !q('[data-off="bed"]'), 'heaters off: no Turn off to read as a status');
  await type(q('#temp-nozzle'), '220');
  await click(q('[data-set="nozzle"]'));
  assert(dialogOpen() && dialogText().includes('220') && dialogText().includes('Bench Kobra'), 'names value and printer: ' + dialogText());
  assert(text(q('[data-dlg="yes"]')).includes('220'), 'the confirm button names the value');
  await no();
  eq(cmds('set_temp'), [], 'cancel sends nothing');
  await click(q('[data-set="nozzle"]'));
  await yes();
  eq(cmds('set_temp').map(m => m.args), [{nozzle: 220}], 'confirmed heat');
  await reply(last('cmd', 'set_temp'), true);
  await type(q('#temp-bed'), '60');
  await click(q('[data-set="bed"]'));
  await yes();
  eq(cmds('set_temp').map(m => m.args), [{nozzle: 220}, {bed: 60}], 'bed on its own');
  await reply(last('cmd', 'set_temp'), true);
  await post({type: 'status', data: VIEW({nozzle_target: 220, bed_target: 60})});
  eq(text(q('[data-off="nozzle"]')), 'Turn off', 'a heater that is on can be turned off');
  await click(q('[data-off="nozzle"]'));
  assert(!dialogOpen(), 'Off needs no confirmation');
  eq(cmds('set_temp').map(m => m.args)[2], {nozzle: 0}, 'off sends 0');
  await type(q('#temp-nozzle'), '999');
  assert(q('[data-set="nozzle"]').disabled, '999 refused before sending');
  assert(text(q('#temp-why-nozzle')).includes('300'), 'says the real limit from config: ' + text(q('#temp-why-nozzle')));
  await type(q('#temp-bed'), '101');
  assert(text(q('#temp-why-bed')).includes('100'), 'bed limit: ' + text(q('#temp-why-bed')));
  await type(q('#temp-nozzle'), '');
  assert(q('[data-set="nozzle"]').disabled, 'emptied: still no Set');
  eq(cmds('set_temp').length, 3, 'no command from blank or invalid fields');
`);

test('S1 Max chamber: a heater row like the nozzle and bed, asks first, limit 65 from the model; none without a chamber', `
  await ready(VIEW());
  assert(!q('[data-heater-row="chamber"]'), 'Kobra X: no chamber row');
  await post({type: 'status', data: VIEW({model: 'Kobra S1 Max', chamber_temp: 31.5, chamber_target: 0, limits: {nozzle_max: 350, bed_max: 120, chamber_max: 65}})});
  await until(() => q('[data-heater-row="chamber"]'), 'the chamber row once the printer reports one');
  assert(text(q('[data-heater-row="chamber"] .kc-heat-read')).includes('31.5'), 'reads the chamber: ' + text(q('[data-heater-row="chamber"] .kc-heat-read')));
  await type(q('#temp-chamber'), '70');
  assert(q('[data-set="chamber"]').disabled && text(q('#temp-why-chamber')).includes('65'), 'over 65 refused, saying the limit');
  await type(q('#temp-chamber'), '50');
  await click(q('[data-set="chamber"]'));
  assert(dialogOpen() && dialogText().includes('50'), 'asks first: ' + dialogText());
  await yes();
  eq(cmds('set_temp').map(m => m.args), [{chamber: 50}], 'confirmed chamber target');
  await reply(last('cmd', 'set_temp'), true);
  await post({type: 'status', data: VIEW({model: 'Kobra S1 Max', chamber_temp: 31.5, chamber_target: 50, limits: {nozzle_max: 350, bed_max: 120, chamber_max: 65}, can: {pause: false, resume: false, stop: false, move: false, heat: false, feed: false, print: false}})});
  await until(() => q('#temp-chamber').disabled, 'heating not allowed: the chamber field is off too');
`);

test('S1 Max chamber: its readings draw a small chart like the nozzle and bed', `
  const S1 = extra => VIEW({model: 'Kobra S1 Max', chamber_temp: 30, chamber_target: 45, limits: {nozzle_max: 350, bed_max: 120, chamber_max: 65}, ...extra});
  const realNow = Date.now; let shift = 0; Date.now = () => realNow() + shift;
  try {
    await ready(S1());
    for (const c of [32, 34]) { shift += 31000; await post({type: 'status', data: S1({chamber_temp: c})}); }
    await until(() => q('[data-heater-row="nozzle"] .kc-heat-spark:not([aria-hidden])'), 'the nozzle chart (control)');
    assert(q('[data-heater-row="chamber"] .kc-heat-spark:not([aria-hidden])'), 'the chamber chart');
  } finally { Date.now = realNow; }
`);

test('heat is refused by the page when the printer does not allow it', `
  await ready(VIEW({nozzle_target: 200, can: {pause: false, resume: false, stop: false, move: false, heat: false, feed: false, print: false}}));
  assert(q('#temp-nozzle').disabled && q('[data-off="nozzle"]').disabled, 'heating off');
  // said once for screen readers, and each greyed control says it in its tooltip
  assert(text(byTest('busy-why')).includes('doesn’t allow heating'), 'says why: ' + text(byTest('busy-why')));
  eq(qa('[data-view="dash"] .oui-banner').length, 0, 'without a banner');
  eq(q('#temp-nozzle').getAttribute('aria-describedby'), 'kc-busy', 'the field points at the reason');
  assert(q('[data-set="nozzle"]').title.includes('doesn’t allow heating') && q('[data-off="nozzle"]').title.includes('doesn’t allow heating'), 'the buttons say why: ' + q('[data-set="nozzle"]').title);
`);

test('confirmed:false shows "sent, waiting"; confirmed:true shows success; a second home while one runs shows the error', `
  await ready(PRINTING());
  await click(q('[data-test="pause"]'));
  await reply(last('cmd', 'pause'), {confirmed: false});
  assert(toasts().includes('Pause sent; waiting for the printer'), 'waiting text: ' + toasts());
  assert(!qa('.oui-toast[data-toast-tone="success"]').length, 'not shown as success');
  await post({type: 'status', data: PRINTING({state: 'paused', can: {pause: false, resume: true, stop: true, move: true, heat: true, feed: true, print: false}})});
  await click(q('[data-test="resume"]'));
  await reply(last('cmd', 'resume'), {confirmed: true});
  assert(toasts().includes('Resume sent.') && qa('.oui-toast[data-toast-tone="success"]').length === 1, 'confirmed: plain success: ' + toasts());
  await click(q('[data-move="x+"]'));
  await reply(last('cmd', 'move'), {confirmed: false});
  assert(toasts().includes('Move sent; waiting'), 'move waits');
  await click(q('[data-home="z"]')); await yes();
  await reply(last('cmd', 'home'), {confirmed: false});
  assert(toasts().includes('Home sent; waiting'), 'home waits');
  await click(q('[data-home="xy"]')); await yes();
  await fail(last('cmd', 'home'), 'home is already running; try again when it ends');
  assert(alerts().includes('home is already running'), 'error persists: ' + alerts());
`);

test('motion: moves, step choice, home and motors off ask where they must', `
  await ready(VIEW());
  await click(q('[data-move="x+"]'));
  eq(cmds('move').map(m => m.args), [{axis: 'x', distance: 10}], 'default 10 mm step');
  await reply(last('cmd', 'move'), true);
  await click(q('[data-step="1"]'));
  await click(q('[data-move="z-"]'));
  eq(cmds('move').map(m => m.args)[1], {axis: 'z', distance: -1}, 'signed distance');
  await reply(last('cmd', 'move'), true);
  await click(q('[data-home="xyz"]'));
  assert(dialogOpen(), 'home asks'); await no();
  eq(cmds('home'), [], 'cancel homes nothing');
  await click(q('[data-home="xy"]')); await yes();
  eq(cmds('home').map(m => m.args), [{axes: 'xy'}], 'home xy');
  await reply(last('cmd', 'home'), true);
  await click(q('[data-test="motors-off"]'));
  assert(dialogOpen() && dialogText().includes('home'), 'motors off asks, and says homing is needed: ' + dialogText()); await yes();
  eq(cmds('motors_off').length, 1, 'motors off');
  await post({type: 'status', data: PRINTING()});
  assert(q('[data-move="x+"]').disabled && q('[data-home="z"]').disabled && q('[data-test="motors-off"]').disabled, 'moves off while printing');
  assert(text(byTest('busy-why')).includes('idle or paused'), 'the page says why: ' + text(byTest('busy-why')));
  eq(q('[data-move="x+"]').getAttribute('aria-describedby'), 'kc-busy', 'and the buttons point at it');
  assert(q('[data-move="x+"]').title.includes('idle or paused') && q('[data-test="motors-off"]').title.includes('idle or paused'), 'and say it in their tooltip: ' + q('[data-move="x+"]').title);
`);

test('job identity: a new run of the same file cancels Stop and Skip and drops late objects', `
  await ready(PRINTING());
  await click(byTest('stop'));
  assert(dialogOpen(), 'Stop asks first');
  await post({type: 'status', data: PRINTING({job_id: 'run-b'})});
  await until(() => !dialogOpen(), 'Stop question closed');
  eq(cmds('stop'), [], 'nothing stopped');
  await click(byTest('skip-open'));
  const first = last('cmd', 'objects');
  await post({type: 'status', data: PRINTING({job_id: 'run-c'})});
  await reply(first, {objects: ['old'], skipped: []});
  await click(byTest('skip-open'));
  eq(last('cmd', 'objects').args, {job_id: 'run-c'}, 'asked for the new job');
  await reply(last('cmd', 'objects'), {objects: ['cube_1', 'cube_2'], skipped: []});
  await click(q('#obj-1'));
  await click(byTest('skip'));
  assert(dialogOpen(), 'Skip asks first');
  await post({type: 'status', data: VIEW()});
  await post({type: 'status', data: PRINTING({job_id: 'run-d'})});
  await until(() => !dialogOpen(), 'Skip question closed');
  eq(cmds('skip_objects'), [], 'nothing skipped');
  assert(!q('#obj-1'), 'no selection from the previous run');
`);
test('job identity: an unknown model explains why skipping is unavailable', `
  await ready(PRINTING({profile: {known: false}, can: {pause: true, stop: true, skip: false}}));
  await click(byTest('skip-open'));
  assert(text(byTest('job-card')).includes('supported printer'), 'explains the model restriction');
  eq(cmds('objects'), [], 'no object lookup');
  assert(!byTest('stop').disabled && !byTest('pause').disabled, 'pause and stop still available');
`);
test('object skip: the objects command runs when the section opens; list, confirm, skip, error path', `
  await ready(PRINTING());
  assert(!byTest('skip-body') && cmds('objects').length === 0, 'closed: nothing asked yet');
  await click(byTest('skip-open'));
  eq(cmds('objects').map(m => m.args), [{job_id: 'run-a'}], 'objects asked for this run');
  assert(text(byTest('skip-body')).includes('Asking the printer'), 'loading state: ' + text(byTest('skip-body')));
  await reply(last('cmd', 'objects'), {filename: 'benchy.gcode', objects: ['cube_1', 'cube_2', 'cube_3'], skipped: ['cube_3']});
  eq(qa('[data-object]').map(e => e.getAttribute('data-object')), ['cube_1', 'cube_2'], 'objects minus skipped');
  assert(byTest('skip').disabled, 'nothing chosen: disabled');
  await click(q('#obj-1'));
  await click(byTest('skip'));
  assert(dialogOpen() && dialogText().includes('cube_2'), 'asks, naming the object: ' + dialogText()); await no();
  eq(cmds('skip_objects'), [], 'cancel skips nothing');
  await click(byTest('skip')); await yes();
  eq(cmds('skip_objects').map(m => m.args), [{names: ['cube_2'], job_id: 'run-a'}], 'skip sent for this run');
  await reply(last('cmd', 'skip_objects'), true);
  await until(() => cmds('objects').length === 2, 'list asked again after a skip');
  await reply(last('cmd', 'objects'), {filename: 'benchy.gcode', objects: ['cube_1', 'cube_2', 'cube_3'], skipped: ['cube_3', 'cube_2']});
  eq(qa('[data-object]').map(e => e.getAttribute('data-object')), ['cube_1'], 'list refreshed');
`);

test('jog pad: 44 px buttons on a touch screen (KBR-030)', `
  await ready(VIEW());
  const rules = [...document.styleSheets].flatMap(sh => { try { return [...sh.cssRules]; } catch { return []; } })
    .filter(r => r.media && r.media.mediaText.includes('pointer: coarse')).map(r => r.cssText).join(' ');
  assert(rules.includes('.kc-jogxy') && rules.includes('repeat(3, 44px) / repeat(3, 44px)') && rules.includes('.kc-z') && rules.includes('44px 44px 44px / 44px'), 'coarse pointer sizes: ' + rules);
  const b = q('[data-move="x+"]').getBoundingClientRect();
  assert(b.width >= 24 && b.height >= 24, 'and at least 24 px with a mouse (WCAG 2.2 minimum): ' + b.width + 'x' + b.height);
`);

test('object skip: Skip follows the page-wide controls-off reason; a skip without an answer reads the list again (KBR-027)', `
  await ready(PRINTING());
  await click(byTest('skip-open'));
  await reply(last('cmd', 'objects'), {filename: 'benchy.gcode', objects: ['cube_1', 'cube_2'], skipped: []});
  await click(q('#obj-1'));
  assert(!byTest('skip').disabled, 'on with an object chosen');
  await post({type: 'offline', error: 'mqtt lost'});
  assert(byTest('skip').disabled, 'off while the printer is out of reach');
  eq(byTest('skip').getAttribute('aria-describedby'), 'kc-why', 'pointing at the page’s reason');
  assert(byTest('skip').title && byTest('skip').title === byTest('skip-open').title, 'and saying it, as the other controls do: ' + byTest('skip').title);
  await post({type: 'status', data: PRINTING()});
  await click(byTest('skip')); await yes();
  eq(cmds('skip_objects').length, 1, 'sent');
  const asked = cmds('objects').length;
  await until(() => cmds('objects').length > asked, 'no answer in time: the list is read again, it may have been applied', 30000);
`);

test('object skip (GitHub #205): the plate picture marks objects by click or key, lists them in the question, greys skipped ones', `
  await ready(PRINTING());
  await click(byTest('skip-open'));
  const sq = (x, y) => ({center: [x + 5, y + 5], polygon: [[x, y], [x + 10, y], [x + 10, y + 10], [x, y + 10]]});
  await reply(last('cmd', 'objects'), {filename: 'benchy.gcode', objects: ['cube_1', 'cube_2', 'cube_3', 'cone'], skipped: ['cube_3'],
    shapes: {cube_1: sq(10, 10), cube_2: sq(40, 10), cube_3: sq(70, 10)}, bed: [[0, 0], [100, 0], [100, 100], [0, 100]]});
  const plate = byTest('skip-plate');
  assert(plate && plate.getAttribute('aria-label').includes('Plate preview'), 'the picture is drawn');
  assert(!byTest('skip-no-outlines'), 'no outline hint with a picture');
  const obj = n => q('[data-plate-object="' + n + '"]');
  eq(qa('[data-plate-object]').map(e => e.getAttribute('data-plate-object')), ['cube_1', 'cube_2', 'cube_3'], 'outlined objects only');
  eq(obj('cube_3').getAttribute('data-state'), 'skipped', 'a skipped object is grey');
  assert(!obj('cube_3').hasAttribute('tabindex') && obj('cube_3').getAttribute('role') === 'img', 'and not offered');
  eq(obj('cube_1').getAttribute('role'), 'checkbox', 'objects are checkboxes');
  eq(obj('cube_1').getAttribute('aria-label'), '1. cube_1', 'numbered in the printer order');
  eq(q('#obj-2').closest('label').textContent.trim(), '4. cone', 'the list carries the same numbers');
  const hit = async (el, init) => { el.dispatchEvent(init ? new KeyboardEvent('keydown', {key: init, bubbles: true, cancelable: true}) : new MouseEvent('click', {bubbles: true})); await settle(); };
  await hit(obj('cube_1'));
  eq(obj('cube_1').getAttribute('data-state'), 'chosen', 'a click marks it');
  // KBR-030: not by colour alone: a hatch and a thicker outline
  const cs = getComputedStyle(q('polygon', obj('cube_1'))), plain = getComputedStyle(q('polygon', obj('cube_2')));
  assert(cs.fill.includes('url(') && cs.fill.includes('kc-skip-hatch'), 'hatched: ' + cs.fill);
  assert(parseFloat(cs.strokeWidth) >= 2 * parseFloat(plain.strokeWidth), 'outlined thicker: ' + cs.strokeWidth + ' vs ' + plain.strokeWidth);
  eq(obj('cube_1').getAttribute('aria-checked'), 'true', 'checked for a screen reader');
  assert(q('#obj-0').checked, 'the list follows the picture');
  await hit(obj('cube_1'));
  assert(!obj('cube_1').hasAttribute('data-state'), 'a second click unmarks it');
  await hit(obj('cube_2'), ' ');
  await hit(obj('cube_1'), 'Enter');
  await hit(obj('cube_3'));
  eq([...['cube_1', 'cube_2', 'cube_3']].map(n => obj(n).getAttribute('data-state')), ['chosen', 'chosen', 'skipped'], 'Space and Enter mark; a skipped one cannot be');
  await click(byTest('skip'));
  assert(dialogOpen() && dialogText().includes('cube_2') && dialogText().includes('cube_1'), 'the question names them: ' + dialogText());
  await yes();
  eq(cmds('skip_objects').map(m => m.args), [{names: ['cube_2', 'cube_1'], job_id: 'run-a'}], 'skip sent for this run');
`);

test('object skip (GitHub #205): no outlines says how to get them; over the cloud or Rinkhals it says why and asks nothing', `
  await ready(PRINTING());
  await click(byTest('skip-open'));
  await reply(last('cmd', 'objects'), {filename: 'benchy.gcode', objects: ['a'], skipped: [], shapes: {}, bed: []});
  assert(!byTest('skip-plate') && text(byTest('skip-no-outlines')).includes('Exclude objects'), 'hint: ' + text(byTest('skip-no-outlines')));
  await click(byTest('skip-open'));
  await post({type: 'status', data: PRINTING({transport: 'cloud', can: {...PRINTING().can, skip: false}})});
  await click(byTest('skip-open'));
  eq(cmds('objects').length, 1, 'nothing asked over the cloud');
  assert(text(byTest('skip-unavailable')).includes('Anycubic Cloud'), 'cloud: ' + text(byTest('skip-unavailable')));
  await click(byTest('skip-open'));
  await post({type: 'status', data: PRINTING({transport: 'rinkhals', can: {...PRINTING().can, skip: false}})});
  await click(byTest('skip-open'));
  assert(text(byTest('skip-unavailable')).includes('Rinkhals'), 'Rinkhals: ' + text(byTest('skip-unavailable')));
`);

test('object skip: an error is shown with a retry; an empty list says so; the section closes with the print', `
  await ready(PRINTING());
  await click(byTest('skip-open'));
  await fail(last('cmd', 'objects'), 'no print is running');
  assert(text(byTest('skip-error')).includes('no print is running'), 'error: ' + text(byTest('skip-error')));
  await click(byTest('skip-retry'));
  eq(cmds('objects').length, 2, 'retry asks again');
  await reply(last('cmd', 'objects'), {filename: 'benchy.gcode', objects: [], skipped: []});
  assert(text(byTest('skip-body')).includes('no objects that can be skipped'), 'empty: ' + text(byTest('skip-body')));
  await post({type: 'status', data: VIEW()});
  assert(!byTest('skip-body'), 'closed when the print ends');
  assert(!byTest('skip-open'), 'nothing to skip with no print: the action is gone');
`);

test('fan, light and speed mode', `
  await ready(PRINTING());
  assert(q('[data-focus-key="fan"]').disabled, 'no Set for a blank fan field');
  await type(q('#fan'), '60');
  await click(q('[data-focus-key="fan"]'));
  eq(cmds('set_fan').map(m => m.args), [{pct: 60}], 'fan');
  await reply(last('cmd', 'set_fan'), true);
  await click(q('#light'));
  eq(cmds('set_light').map(m => m.args), [{on: true}], 'light on');
  await reply(last('cmd', 'set_light'), true);
  await pick(byTest('speed'), 'Sport');
  await click(btn('Apply', byTest('temps')));
  eq(cmds('set_speed').map(m => m.args), [{mode: 3}], 'speed mode number');
  await post({type: 'status', data: VIEW()});
  assert(text(byTest('speed-why')).includes('No print is running'), 'speed needs a print, and says so');
`);

// ------------------------------------------------------------------ ACE
test('ACE card: units, slots, loaded slot, empty slot, activity', `
  await ready(VIEW());
  assert(text(byTest('ace-mode')).includes('Spool holder and ACE together'), 'mode: ' + text(byTest('ace-mode')));
  eq(qa('.ace-g').map(text), ['ACE 1', 'Spool holder'], 'groups: the ACE, then the spool holder');
  eq(qa('[data-slot]').length, 7, 'one tile per slot');
  eq([qa('.kc-group[data-box="0"] [data-slot]').length, qa('.kc-group[data-box="-1"] [data-slot]').length], [4, 3], '4 ACE slots and 3 holder positions');
  assert(text(q('.kc-group[data-box="-1"] [data-slot="0"]')).includes('PETG'), 'a holder position shows its filament');
  assert(text(q('[data-slot="3"] [data-test="slot-state"]')) === 'Loaded' && text(q('[data-slot="3"]')).includes('Slot 1'), 'loaded slot: ' + text(q('[data-slot="3"]')));
  eq(q('[data-slot="3"] [data-test="slot-state"]').title, 'Loaded in the print head', 'the long form is the chip’s tooltip');
  assert(text(q('[data-slot="1"]')).includes('Empty'), 'empty slot');
  assert(text(q('[data-slot="6"]')).includes('Loading'), 'activity: ' + text(q('[data-slot="6"]')));
  assert(text(q('[data-slot="4"]')).includes('ABS'), 'material');
  assert(q('[data-feed="1"]').disabled && text(q('[data-slot="1"]')).includes('No filament in this slot'), 'feed refused on an empty slot, with the reason');
  eq(q('[data-feed="1"]').title, 'No filament in this slot', 'which its tooltip shows to everyone');
  // an unlinked slot names its material once, and with no spools to link says nothing about linking
  eq(text(q('[data-slot="4"] .oui-slot-id')), 'ABS', 'the material once: ' + text(q('[data-slot="4"] .oui-slot-id')));
  assert(!/toolhead|\\bT[1-4]\\b/i.test(text(byTest('ace-card'))), 'no U1 wording');
`);

test('ACE 2 Pro: transient loading shows the material, without letting the user feed it again', `
  const slots = SLOTS().map(s => s.global_index === 3 ? {...s, status: 4, activity: 'loading', usable: false, color: [255, 255, 0]} : s);
  await ready(VIEW({transport: 'cloud', slots, loaded_slot: -1}));
  const card = q('[data-slot="3"]');
  assert(text(card).includes('PLA') && text(card).includes('Loading') && !text(card).includes('Empty'), text(card));
  assert(q('.oui-spool', card) && q('.oui-slot-strip', card), 'a reel and its colour stay visible');
  assert(q('[data-feed="3"]').disabled && q('[data-retract="3"]').disabled, 'no feed or retract until ready');
  eq(q('[data-feed="3"]').title, 'Loading…', 'disabled reason matches activity');
  assert(!text(card).includes('No filament'), 'screen readers get the activity too');
  await post({type: 'status', data: VIEW({slots: slots.map(s => ({...s, activity: ''})), loaded_slot: -1})});
  assert(text(q('[data-slot="3"]')).includes('Empty'), 'no stale activity');
`);

test('slot cards: the OrcaSlicer preset the Device tab reports, by a clean name only; Change remembers another', `
  await ready(VIEW());
  await until(() => last('preset_matches'), 'the cards ask for the presets once the slots are known');
  const ask = last('preset_matches');
  const full = '_local/spooler/Polymaker PLA @Anycubic Kobra X';
  const choices = [{name: 'Generic PLA', score: 25, reasons: [['material', 'PLA'], ['generic', '']]},
                   {name: full, score: 20, reasons: [['material', 'PLA']]}];
  const row = {slot: 2, name: 'Generic PLA', source: 'generic', score: 25, reasons: choices[0].reasons, confident: false, candidates: choices, remembered_key: ''};
  await reply(ask, {matches: [row]});
  await until(() => q('[data-match="2"]'), 'slot 3 shows its preset');
  const card = q('[data-match="2"]');
  assert(text(card).includes('Generic PLA') && !text(card).includes('material PLA') && !text(card).includes('Score'), 'the name only: ' + text(card));
  assert(q('.oui-match-unsure', card) && !q('.oui-chip', card) && !q('.oui-status', card), 'a close call is one warning icon, no chips');
  assert(!q('[data-match="1"]'), 'an empty slot has no preset line');
  await click(q('.oui-match-change', card));
  await until(() => qa('.oui-match-option', card).length === 2, 'the candidates');
  assert(text(qa('.oui-match-option', card)[1]) === 'Polymaker PLA', 'candidates by clean name: ' + text(qa('.oui-match-option', card)[1]));
  await click(qa('.oui-match-option', card)[1]);
  const pick = last('preset_pick');
  eq([pick.slot, pick.name], [2, full], 'remembered for that slot, by its full name');
  await reply(pick, {matches: [{...row, name: full, source: 'remembered', score: 20, reasons: choices[1].reasons, confident: true, remembered_key: 'mat:|pla|'}]});
  await until(() => q('[data-match="2"] .oui-match-trigger') && text(q('[data-match="2"] .oui-match-trigger')) === 'Polymaker PLA', 'the new pick, by its clean name');
  assert(!q('[data-match="2"] .sl-match-warn') && !/Snapmaker|_local|@/.test(text(q('[data-match="2"]'))), 'confident: no warning, no internal name');
  await click(q('.oui-match-change', q('[data-match="2"]')));
  const auto = () => qa('.oui-match-option', q('[data-match="2"]')).find(b => text(b).includes('Automatic'));
  await until(auto, 'Automatic offered');
  await click(auto());
  eq(last('preset_pick').name, null, 'Automatic forgets the pick');
`);

test('slot cards: Change stays inside its card at four ACE columns and three holder columns', `
  await ready(VIEW({slots: SLOTS().map(s => ({...s, status: 5, type: s.type || 'PLA', color: s.type ? s.color : [229, 72, 77]}))}));   // all seven sources filled: the empty ones draw no preset line
  await until(() => last('preset_matches'), 'the cards ask for the presets');
  const c = [{name: 'Generic PLA', score: 25, reasons: [['material', 'PLA']]}];
  await reply(last('preset_matches'), {matches: [0, 1, 2, 3, 4, 5, 6].map(n => ({slot: n, name: 'Polymaker PLA Matte @Anycubic Kobra X', source: 'generic', score: 25, reasons: c[0].reasons, confident: false, candidates: c, remembered_key: ''}))});
  await until(() => qa('.sl-match').length === 7, 'every slot shows its preset');
  const cols = {};
  for (const width of ['', '1400px', '1200px', '1100px', '1000px', '900px']) {
    q('#app').style.width = width; q('#app').style.maxWidth = width || '';
    await settle();
    for (const box of ['0', '-1']) {
      const all = qa('.kc-group[data-box="' + box + '"] .oui-slot');
      cols[box] = Math.max(cols[box] || 0, new Set(all.map(t => Math.round(t.getBoundingClientRect().left))).size);
      for (const tile of all.filter(t => q('.sl-match', t))) {
        const t = tile.getBoundingClientRect(), chg = q('.oui-match-change', tile).getBoundingClientRect();
        assert(chg.left >= t.left - 1 && chg.right <= t.right + 1, 'Change inside its card (box ' + box + ', ' + (width || 'wide') + '): ' + [t.left, t.right, chg.left, chg.right]);
      }
    }
  }
  eq([cols['0'], cols['-1']], [4, 3], 'the widths reached four ACE columns and three holder columns');
  q('#app').style.width = ''; q('#app').style.maxWidth = '';
`);

test('slot cards: opening Change floats over the dashboard without growing it, stays in view above or below, and keyboard picks that preset', `
  await ready(VIEW({slots: SLOTS().map(s => ({...s, status: 5, type: s.type || 'PLA', color: s.type ? s.color : [229, 72, 77]}))}));
  await until(() => last('preset_matches'), 'the cards ask for the presets');
  const many = Array.from({length: 12}, (_, n) => ({name: 'Candidate PLA ' + n + ' @Anycubic Kobra X', score: 25 - n, reasons: [['material', 'PLA']]}));
  await reply(last('preset_matches'), {matches: [0, 1, 2, 3, 4, 5, 6].map(n => ({slot: n, name: many[0].name, source: 'generic', score: 25, reasons: many[0].reasons, confident: false, candidates: many, remembered_key: ''}))});
  await until(() => qa('.sl-match').length === 7, 'every slot shows its preset');
  const tile = q('[data-slot="4"]'), grid = tile.closest('.kc-group');
  const size = () => { const t = tile.getBoundingClientRect(), g = grid.getBoundingClientRect(); return [t.height, t.width, g.height, document.documentElement.scrollHeight]; };
  // Both placements: the card at the top of the view (list opens below) and at the bottom of it (list opens above).
  for (const edge of ['start', 'end']) {
    tile.scrollIntoView({block: edge}); await settle();
    const before = size();
    await click(q('.oui-match-change', tile));
    await until(() => qa('.oui-match-option', tile).length === 12, 'all twelve candidates are rendered (' + edge + ')');
    await settle();
    eq(size(), before, 'the card, its group and the page keep their size while the list is open (' + edge + ')');
    const list = q('.oui-match-list', tile), r = list.getBoundingClientRect(), opts = qa('.oui-match-option', tile);
    eq(getComputedStyle(list).position, 'absolute', 'the list floats (' + edge + ')');
    assert(r.top >= 0 && r.bottom <= innerHeight, 'the list is inside the viewport (' + edge + '): ' + [r.top, r.bottom, innerHeight]);
    const top = opts[0].getBoundingClientRect(), hit = document.elementFromPoint(top.left + top.width / 2, top.top + top.height / 2);
    assert(hit && opts[0].contains(hit), 'the first option is not covered or clipped by the dashboard (' + edge + ')');
    assert(opts.every(o => o.tabIndex >= 0 && !o.disabled), 'every option is a focusable button (' + edge + ')');
    await click(q('.oui-match-change', tile));
    await until(() => !q('.oui-match-list', tile), 'Change closes the list (' + edge + ')');
  }
  tile.scrollIntoView({block: 'end'}); await settle();
  await click(q('.oui-match-change', tile));
  await until(() => qa('.oui-match-option', tile).length === 12, 'the list reopens');
  const opt = qa('.oui-match-option', tile)[3];
  opt.focus(); eq(document.activeElement === opt, true, 'an option takes keyboard focus');
  await press('Enter');
  const pick = last('preset_pick');
  eq([pick.slot, pick.name], [4, many[3].name], 'Enter on an option remembers that candidate for that slot');
  await until(() => !q('.oui-match-list', tile), 'the list closes after a pick');
`, {size: [1280, 560]});

test('slot reports: brand, material name, percent and weight from the printer; box humidity when not drying', `
  await ready(VIEW({slots: SLOTS().map(s => (s.global_index === 4 ? {...s, brand: 'Acme', material_name: 'ABS Pro', percent: 40, weight: 400} : s)),
    ace_units: [{id: 0, auto_feed: false, humidity: 32, temp: 45, drying: DRY0}]}));
  const t = text(q('[data-slot="4"]'));
  assert(t.includes('Acme ABS Pro') && text(q('[data-slot="4"] [data-test="slot-left"]')) === '≈ 160 g left (40%)', 'what is left, in grams: ' + t);
  eq(q('[data-slot="4"] .oui-spool').dataset.level, '5', 'the spool is drawn at the ACE percentage (40%)');
  const unknown = q('[data-slot="2"] .oui-spool');
  eq([unknown.dataset.level, unknown.hasAttribute('data-unknown'), unknown.querySelector('.oui-spool-unknown')?.textContent], ['1', true, '?'],
    'loaded, no Spoolman spool and no percentage: the full reel in its colour with the unknown badge, never a made-up level');
  assert(!q('[data-slot="1"] .oui-spool-unknown'), 'an empty slot is one plain row, with no unknown badge');
  assert(text(byTest('unit-humidity')).includes('32'), 'box humidity: ' + text(q('[data-unit="0"]')));
  await post({type: 'status', data: VIEW({ace_units: [{id: 0, auto_feed: true, humidity: 30, temp: 44, drying: {status: 1, target_temp: 50, duration: 86400, remain_time: 901, humidity: null, current_temp: null}}]})});
  const d = text(byTest('drying'));
  assert(d.includes('15 h 1 min left') && d.includes('Humidity 30 %') && d.includes('44'), 'drying uses box readings and remain_time minutes: ' + d);
  assert(!d.includes('86400') && !d.includes('24 h'), 'the constant duration is never shown');
`);

test('toolhead-only printer: only the print head group, no unit controls', `
  await ready(VIEW({mode: 'toolhead', slots: SLOTS().slice(0, 3), ace_units: [], loaded_slot: 0}));
  eq(qa('.ace-g').map(text), ['Spool holder'], 'one group');
  assert(!q('[data-unit]'), 'no auto-feed or drying without an ACE');
  assert(text(byTest('ace-mode')).includes('no ACE'), 'mode text');
`);

test('slot edit sends slot_set with the global index and #RRGGBB; the form survives status refreshes', `
  await ready(VIEW());
  await click(q('[data-edit="4"]'));
  const colour = q('#e4-c');
  assert(colour && q('label[for="e4-c"]'), 'labelled colour field');
  assert(colour.value === '#141414', 'starts from the slot colour: ' + colour.value);
  colour.value = '#00ff00'; colour.dispatchEvent(new Event('input', {bubbles: true})); await settle();
  await post({type: 'status', data: VIEW()});
  eq(q('#e4-c').value, '#00ff00', 'the edit survives a refresh');
  await click(btn('Save', q('.sl-form')));
  eq(cmds('slot_set').map(m => m.args), [{slot: 4, type: 'ABS', colour: '#00ff00'}], 'slot_set');
  assert(!dialogOpen(), 'no confirmation for an edit');
  await reply(last('cmd', 'slot_set'), true);
  await until(() => !q('.sl-form'), 'form closed after success');
`);

test('slot edit: the material can be changed', `
  await ready(VIEW());
  await click(q('[data-edit="3"]'));
  await pick(q('[data-edit-type="3"]'), 'PETG');
  await click(btn('Save', q('.sl-form')));
  eq(cmds('slot_set').map(m => m.args.type), ['PETG'], 'material');
`);

test('feed and retract ask first and send the slot', `
  await ready(VIEW());
  await click(q('[data-feed="4"]'));
  assert(dialogOpen() && dialogText().includes('ACE 1 · Slot 2') && dialogText().includes('Bench Kobra'), 'asks, naming slot and printer: ' + dialogText()); await no();
  eq(cmds('slot_feed'), [], 'cancel feeds nothing');
  await click(q('[data-feed="4"]')); await yes();
  eq(cmds('slot_feed').map(m => m.args), [{slot: 4}], 'feed');
  await reply(last('cmd', 'slot_feed'), true);
  assert(q('[data-retract="4"]').disabled && q('[data-retract="4"]').getAttribute('aria-describedby') === 'slot-other-4',
    'slot 3 is loaded: the printer would unload it, so slot 4 offers no Retract');
  await click(q('[data-retract="3"]')); await yes();
  eq(cmds('slot_retract').map(m => m.args), [{slot: 3}], 'retract');
  await reply(last('cmd', 'slot_retract'), true);
  eq(q('[data-retract="4"]').title, 'Another slot is loaded: Retract unloads only the loaded slot', 'and says why in its tooltip');
  await post({type: 'status', data: PRINTING()});
  assert(!q('[data-feed]') && !q('[data-retract]'), 'while printing (can.feed) Feed and Retract are not drawn at all');
  assert(q('[data-edit="4"]').disabled && q('[data-edit="4"]').title.includes('not available right now'), 'the pencil stays, greyed, and says why: ' + q('[data-edit="4"]').title);
`);

test('auto-feed switch per unit', `
  await ready(VIEW());
  await click(q('#auto-0'));
  eq(cmds('auto_feed').map(m => m.args), [{ace: 0, on: true}], 'auto_feed');
`);

test('drying: start with temperature and time asks first; invalid values are refused', `
  await ready(VIEW());
  eq([q('#dry-t-0').value, q('#dry-h-0').value], ['50 °C', '4 h'], 'starts at a usual drying');
  assert(!q('[data-dry-start="0"]').disabled, 'so Start works at once');
  await type(q('#dry-h-0'), '');
  assert(q('[data-dry-start="0"]').disabled, 'no start without a time');
  await type(q('#dry-h-0'), '25');
  assert(q('[data-dry-start="0"]').disabled && text(q('#dry-why-0')).includes('0.5–24 h'), 'more than a day refused, with the limits: ' + text(q('#dry-why-0')));
  await type(q('#dry-h-0'), '2');
  await type(q('#dry-t-0'), '90');
  assert(q('[data-dry-start="0"]').disabled, '90 °C refused');
  await type(q('#dry-t-0'), '50');
  assert(!q('[data-dry-start="0"]').disabled, 'valid');
  await click(q('[data-dry-start="0"]'));
  assert(dialogOpen() && dialogText().includes('50 °C') && dialogText().includes('2 h'), 'asks with the values: ' + dialogText()); await no();
  eq(cmds('dry_start'), [], 'cancel starts nothing');
  await click(q('[data-dry-start="0"]')); await yes();
  eq(cmds('dry_start').map(m => m.args), [{aces: [0], temp: 50, minutes: 120}], 'dry_start');
`);

test('drying: running unit shows remaining time, humidity and temperature; stop needs no question', `
  const drying = {status: 1, target_temp: 55, duration: 240, remain_time: 90, humidity: 31, current_temp: 52.4};
  await ready(VIEW({ace_units: [{id: 0, auto_feed: true, drying}]}));
  const t = text(byTest('drying'));
  assert(t.includes('Drying at 55 °C') && t.includes('1 h 30 min left') && t.includes('Humidity 31 %') && t.includes('52.4'), 'drying details: ' + t);
  assert(!q('[data-dry-start]'), 'no start form while drying');
  await click(q('[data-dry-stop="0"]'));
  assert(!dialogOpen(), 'stop asks nothing');
  eq(cmds('dry_stop').map(m => m.args), [{aces: [0]}], 'dry_stop');
  await post({type: 'status', data: VIEW({ace_units: [{id: 0, auto_feed: false, drying: {...DRY0, status: 1, target_temp: 45, remain_time: 30}}]})});
  assert(!text(byTest('drying')).includes('Humidity'), 'blank humidity is not shown as 0');
`);

// ------------------------------------------------------------------ Spoolman and stock
for (const change of ['printer', 'server', 'binding', 'tag']) {
  test('Spoolman: delayed actions expire on changed ' + change, `
    const change = ${JSON.stringify(change)};
    const tagged = (spool_id, tag = 'KC-0042') => SLOTS().map(s => s.global_index === 4 ? {...s, spool_id, tag} : s);
    await connect();
    await post(CONFIG({settings: {...SETTINGS, spoolman_tag_field: 'kobra_tag'}}));
    await post({type: 'status', data: VIEW({slots: tagged(null)})});
    await reply(last('cmd', 'spools'), {spools: ROWS, bindings: {}});
    await pickSpool(4, {material: '', colour: '#fafafa'});
    await reply(last('cmd', 'bind'), {link_token: 'mine'});
    await until(() => qa('.oui-toast-action').length === 2, 'Undo and Remember');
    if (change === 'printer') {
      await post({type: 'selection_changed'});
      await reply(last('hello'), {address: '192.0.2.28', printer: 'Other Kobra', generation: 2});
      await post({type: 'status', data: VIEW({slots: tagged(11)})});
    } else if (change === 'server') {
      await post(CONFIG({settings: {...SETTINGS, spoolman_tag_field: 'kobra_tag', spoolman_url: 'http://other.invalid'}}));
    } else {
      await post({type: 'status', data: VIEW({slots: change === 'tag' ? tagged(11, 'OTHER') : tagged(7)})});
    }
    await click(qa('.oui-toast-action').find(b => text(b) === 'Remember'));
    if (change !== 'tag') await click(qa('.oui-toast-action').find(b => text(b) === 'Undo'));
    eq(cmds('remember_tag'), [], 'never save a stale tag');
    eq(cmds('unbind'), [], 'never clear a different spool');
    assert(toasts().includes('expired'), 'says why the action stopped');
  `);
}

test('Spoolman: a slot links and unlinks at once; the notification undoes it', `
  await ready(VIEW({slots: SLOTS().map(s => (s.global_index === 3 ? {...s, spool_id: 7} : s))}));
  await reply(last('cmd', 'spools'), {spools: ROWS, bindings: {}, via: 'direct'});
  eq(qa('[data-pick]').filter(visible).length, 7, 'one picker per slot, on the Dashboard');
  eq(qa('[data-pick-panel], .oui-spick').length, 0, 'no picker is drawn until one is opened');
  await tab('stock');
  assert(visible(byTest('spool-source')) && text(byTest('spool-source')).includes('2 spools'), 'source line in the Stock tab’s header: ' + text(byTest('spool-source')));
  await tab('dash');
  // the spool is written once on a linked card: its name is the picker, there is no second field repeating it
  eq(text(q('[data-pick="3"]')), 'Generic Matte Black', 'a linked slot’s name: ' + text(q('[data-pick="3"]')));
  eq(text(q('[data-slot="3"] .oui-slot-id .oui-meta')), 'ABS', 'its material under it, never its Spoolman number');
  eq((text(q('[data-slot="3"]')).match(/Matte Black/g) || []).length, 1, 'the spool’s name once: ' + text(q('[data-slot="3"]')));
  assert(!q('[data-edit="3"]') && q('[data-edit="4"]'), 'a linked spool says the material and colour: no pencil there');
  eq(text(q('[data-pick="4"]')), 'Choose a Spoolman spool…', 'an unlinked slot asks for one');
  await pickSpool(4, {material: '', colour: '#fafafa'});   // one white spool: picked at once, no dialog
  assert(!dialogOpen(), 'linking asks nothing: it is undone in one click');
  eq(cmds('bind').map(m => m.args), [{slot: 4, spool_id: 11}], 'bind');
  await reply(last('cmd', 'bind'), {link_token: 'linked'});
  await until(() => toasts().includes('Acme White linked to ACE 1 · Slot 2.'), 'said: ' + toasts());
  eq(text(q('.oui-toast-action')), 'Undo', 'with Undo');
  await click(q('.oui-toast-action'));
  eq(cmds('unbind').map(m => m.args), [{slot: 4, link_token: 'linked'}], 'Undo puts back what was there: nothing');
  await reply(last('cmd', 'unbind'), {});
  await pickSpool(3, {colour: null});
  assert(!dialogOpen(), 'unlinking asks nothing either');
  eq(cmds('unbind').map(m => m.args)[1], {slot: 3}, 'unbind');
  await reply(last('cmd', 'unbind'), {link_token: 'unlinked'});
  await until(() => toasts().includes('Spool unlinked from ACE 1 · Slot 1.'), 'said: ' + toasts());
  await click(qa('.oui-toast-action').pop());
  eq(cmds('bind').map(m => m.args)[1], {slot: 3, spool_id: 7, link_token: 'unlinked'}, 'Undo links the spool it had');
`);

test('Spoolman RFID tag (#155): a hand link to a slot with an unknown tag offers to remember it', `
  const TAGGED = () => SLOTS().map(s => (s.global_index === 4 ? {...s, tag: 'KC-0042'} : s));
  await connect(); await post(CONFIG({settings: {...SETTINGS, spoolman_tag_field: 'kobra_tag'}})); await post({type: 'status', data: VIEW({slots: TAGGED()})});
  await reply(last('cmd', 'spools'), {spools: ROWS, bindings: {}, via: 'direct'});
  await pickSpool(4, {material: '', colour: '#fafafa'});
  await reply(last('cmd', 'bind'), {link_token: 'with-tag'});
  await until(() => toasts().includes('Remember tag KC-0042'), 'offered: ' + toasts());
  assert(toasts().includes('a factory tag’s code is the same on every spool'), 'says it is for self-written tags: ' + toasts());
  const remember = qa('.oui-toast-action').find(b => text(b) === 'Remember');
  assert(remember, 'a Remember button: ' + qa('.oui-toast-action').map(text));
  await click(remember);
  eq(cmds('remember_tag').map(m => m.args), [{slot: 4, spool_id: 11, tag: 'KC-0042', link_token: 'with-tag'}], 'remember_tag');
  await reply(last('cmd', 'remember_tag'), {});
  await until(() => toasts().includes('Tag KC-0042 saved on Acme White in Spoolman.'), 'said: ' + toasts());
`);

test('Spoolman RFID tag (#155): no offer when a spool already has the tag or no tag field is set', `
  const TAGGED = () => SLOTS().map(s => (s.global_index === 4 ? {...s, tag: 'KC-0042'} : s));
  await connect(); await post(CONFIG({settings: {...SETTINGS, spoolman_tag_field: 'kobra_tag'}})); await post({type: 'status', data: VIEW({slots: TAGGED()})});
  await reply(last('cmd', 'spools'), {spools: ROWS.map(r => (r.id === 7 ? {...r, extra: {kobra_tag: 'kc-0042 '}} : r)), bindings: {}, via: 'direct'});
  await pickSpool(4, {material: '', colour: '#fafafa'});
  await reply(last('cmd', 'bind'), {});
  await until(() => toasts().includes('Acme White linked to'), 'linked: ' + toasts());
  assert(!toasts().includes('Remember tag'), 'a tag another spool has is not offered: ' + toasts());
  await post(CONFIG()); await post({type: 'status', data: VIEW({slots: TAGGED()})});
  await pickSpool(4, {material: '', colour: '#111111'});
  await reply(last('cmd', 'bind'), {});
  await until(() => toasts().includes('Generic Matte Black linked to'), 'linked: ' + toasts());
  assert(!toasts().includes('Remember tag'), 'no tag field, no offer: ' + toasts());
`);

test('Spoolman: the last list is pickable at once; a link shows before Spoolman answers and is undone when refused', `
  await ready(VIEW({slots: SLOTS()}));
  await reply(last('cmd', 'spools_cache'), {spools: ROWS, bindings: {}, cached: true});
  eq(qa('[data-pick]').filter(visible).length, 7, 'the cached list is pickable while the live read is still out');
  assert(!qa('[data-view="dash"] .oui-banner').map(text).join().includes('Load Spoolman spools'), 'reading the list is not a banner');
  await pickSpool(4, {material: '', colour: '#fafafa'});
  eq(cmds('bind').length, 1, 'bind sent');
  assert(text(q('[data-slot="4"] .oui-slot-id')).includes('Acme White') && !text(q('[data-slot="4"] .oui-slot-id')).includes('#11'), 'linked at once, never its number: ' + text(q('[data-slot="4"] .oui-slot-id')));
  await post({type: 'status', data: VIEW({slots: SLOTS()})});   // a status that predates the write
  assert(text(q('[data-slot="4"] .oui-slot-id')).includes('Acme White'), 'kept over an older status: ' + text(q('[data-slot="4"] .oui-slot-id')));
  await fail(last('cmd', 'bind'), 'Spoolman said HTTP 500');
  assert(!text(q('[data-slot="4"] .oui-slot-id')).includes('Acme White'), 'undone when refused: ' + text(q('[data-slot="4"] .oui-slot-id')));
`);

test('Spoolman: colour first; a colour with several spools opens a dialog fullest first; material chips start at the slot’s; unlink', `
  const row = (id, colour, material, remaining) => ({...ROWS[0], id, filament_id: id * 10, vendor: 'Acme', name: 'Spool ' + id, material, colour, remaining, initial: 1000});
  const SP = [row(21, '#E5484D', 'PLA', 100), row(22, '#e5484d', 'PLA+', 800), row(23, '#e5484d', 'PLA', null), row(24, '#3e63dd', 'PETG', 500), row(25, '#111111', 'ABS', 900)];
  await ready(VIEW());
  await reply(last('cmd', 'spools'), {spools: SP, bindings: {}, via: 'direct'});
  await click(q('[data-pick="2"]'));   // slot 3 holds red PLA
  const panel = () => q('[data-pick-panel="2"]');
  await until(panel, 'picker open');
  eq(text(q('.oui-spick-mat[aria-pressed="true"]', panel())), 'PLA', 'the material chip starts at the slot’s family (PLA+ counts as PLA)');
  eq(qa('[data-colour]', panel()).map(e => e.dataset.colour), ['#e5484d'], 'one swatch per colour of that material, not one row per spool');
  eq(text(q('[data-colour="#e5484d"] .oui-spick-n', panel())), '3', 'with how many spools share it');
  assert(document.activeElement && panel().contains(document.activeElement), 'focus moves into the picker');
  await click(q('.oui-spick-mat:not([data-material])', panel()));
  eq(qa('[data-colour]', panel()).length, 3, 'All: every colour');
  await click(q('.oui-spick-mat[data-material="PLA"]', panel()));
  await click(q('[data-colour="#e5484d"]', panel()));
  await until(() => qa('[data-spick="dialog"] [data-spool]').length === 3, 'the dialog of red');
  eq(qa('[data-spick="dialog"] [data-spool]').map(e => e.dataset.spool), ['22', '21', '23'], 'fullest first, an unknown weight last');
  assert(text(q('[data-spick="dialog"] [data-spool="22"]')).includes('800'), 'with the grams: ' + text(q('[data-spick="dialog"] [data-spool="22"]')));
  eq(cmds('bind').length, 0, 'nothing is linked before a spool is chosen');
  await click(q('[data-spick="dialog"] [data-spool="21"]'));
  await until(() => !q('[data-spick="dialog"]') && !panel(), 'dialog and picker closed');
  eq(cmds('bind').map(m => m.args), [{slot: 2, spool_id: 21}], 'the spool chosen in the dialog is linked');
  await reply(last('cmd', 'bind'), {});
  assert(text(q('[data-slot="2"] .oui-slot-id')).includes('Acme Spool 21'), 'the card shows it: ' + text(q('[data-slot="2"] .oui-slot-id')));
  await click(q('[data-pick="2"]'));
  await until(panel, 'opened again');
  eq(q('[data-colour][aria-current="true"]', panel())?.dataset.colour, '#e5484d', 'the linked colour is marked');
  await press('Escape'); await settle();
  assert(!panel(), 'Escape closes the picker');
  await click(q('[data-pick="2"]')); await until(panel, 'opened again');
  document.body.dispatchEvent(new PointerEvent('pointerdown', {bubbles: true})); await settle();
  assert(!panel(), 'a press outside closes it');
  await post({type: 'status', data: VIEW({slots: SLOTS().map(s => (s.global_index === 2 ? {...s, spool_id: 21} : s))})});
  await pickSpool(2, {colour: null});
  eq(cmds('unbind').map(m => m.args), [{slot: 2}], 'No spool unlinks');
`);

test('Spoolman: the spool picker with 2000 spools opens at once and draws one swatch per colour; search finds one by id', `
  const N = 2000, COLOURS = ['#e5484d', '#3e63dd', '#30a46c', '#ffc53d', '#8e4ec6', '#f76b15', '#12a594', '#d6409f', '#111111', '#fafafa', '#8d8d8d', '#a18072', '#0090ff', '#bdee63', '#ff977d'];
  await ready(VIEW());
  await reply(last('cmd', 'spools'), {spools: Array.from({length: N}, (_, k) => ({...ROWS[0], id: k + 1, filament_id: k + 1, vendor: 'Acme', name: 'Spool ' + (k + 1),
    material: k % 3 ? 'PLA' : 'PETG', colour: COLOURS[k % COLOURS.length]})), bindings: {}, via: 'direct'});
  const root = q('[data-pick="4"]'); await reveal(root);
  const t0 = performance.now();
  root.click();
  await until(() => qa('[data-pick-panel="4"] [data-colour]').length, 'the picker opens');
  const opened = performance.now() - t0;
  eq(qa('[data-pick-panel="4"] [data-colour]').length, COLOURS.length, 'one swatch per colour, not ' + N + ' rows');
  assert(opened < 750, 'opens at once: ' + Math.round(opened) + ' ms');
  for (let k = 0; k < 3; k++) await post({type: 'status', data: VIEW()});
  assert(q('[data-pick-panel="4"]'), 'status refreshes leave the picker open');
  await type(q('[data-pick-panel="4"] .oui-spick-q'), '#1999'); await settle();
  eq(qa('[data-pick-panel="4"] [data-colour]').map(e => e.dataset.colour), [COLOURS[1998 % COLOURS.length]], 'search finds one spool among ' + N);
  await click(q('[data-pick-panel="4"] [data-colour]'));
  eq(cmds('bind').map(m => m.args), [{slot: 4, spool_id: 1999}], 'the only spool of that search is picked');
`);

test('Spoolman: the spool picker search is fuzzy over brand, name and material; an id finds only that spool', `
  await ready(VIEW());
  const row = (id, vendor, name, material, colour) => ({...ROWS[0], id, filament_id: id * 10, vendor, name, material, colour});
  const SP = [row(1, 'Prusament', 'Rosé Verde', 'PLA', '#30a46c'), row(11, 'Acme', 'White', 'PETG', '#fafafa'), row(110, 'Polymaker', 'Marine', 'PLA', '#0090ff'), row(7, '3D Fuel', 'Wood 1', 'PLA', '#a18072')];
  await reply(last('cmd', 'spools'), {spools: SP, bindings: {}, via: 'direct'});
  await click(q('[data-pick="4"]'));
  await until(() => q('[data-pick-panel="4"] .oui-spick-q'), 'the search field');
  const byColour = Object.fromEntries(SP.map(sp => [sp.colour, String(sp.id)]));
  const ids = () => qa('[data-pick-panel="4"] [data-colour]').map(e => byColour[e.dataset.colour]).join(',');
  // typed with real key events, like a user: the search field is Vue-controlled, a set value and a fake event would not reach its model
  const found = async query => { await type(q('[data-pick-panel="4"] .oui-spick-q'), query); await settle(); return ids(); };
  eq(await found('prus'), '1', 'a brand');
  eq(await found('ROSE'), '1', 'a name, any case and without the accent');
  eq(await found('pmk'), '110', 'the letters in order');
  eq(await found('PETG'), '11', 'a material');
  eq(await found('1'), '1', 'a plain id is that spool only: not #11, #110 or "3D Fuel Wood 1"');
  eq(await found('3'), '', 'a plain id no spool has finds nothing, though "3D Fuel" has the digit');
  eq(await found('#11'), '11', '#id is that spool only, not #110');
  eq(await found('zzz'), '', 'nothing matches');
  eq(cmds('bind').length, 0, 'filtering books nothing');
`);

test('status: a long file name wraps after _ - . first, two lines at most, full name in the tooltip', `
  await ready(PRINTING({filename: 'desk_organiser_plate-1.gcode'}));
  const n = byTest('job-name');
  eq(text(n), 'desk_organiser_plate-1.gcode', 'whole name shown');
  eq(n.getAttribute('title'), 'desk_organiser_plate-1.gcode', 'tooltip');
  eq(n.querySelectorAll('wbr').length, 4, 'a break opportunity after each _ - .');
  eq(getComputedStyle(n).webkitLineClamp, '2', 'two lines at most');
  eq(qa('[data-test="job-card"] .oui-job-name, [data-test="job-card"] .kc-job-name').filter(e => e.offsetParent).length, 1, 'the name is shown once');
`);

test('status: the photo spools are the print head slots, coloured like their slot cards; Spoolman first, then the ACE', `
  const MULTI = {id: 12, name: 'Rainbow', vendor: 'Acme', material: 'PLA', colour: '#ff0000', colours: ['#ff0000', '#00ff00', '#0000ff'], remaining: 250, initial: 1000};
  const HEAD = () => SLOTS().map(s => (s.global_index === 0 ? {...s, color: [250, 250, 250], spool_id: 11} : s.global_index === 2 ? {...s, spool_id: 12} : s));
  await ready(VIEW({slots: HEAD(), loaded_slot: 0}));
  const fig = () => q('[data-test="printer-figure"]');
  const spool = n => q('[data-test="printer-figure"] [data-figure-slot="' + n + '"]');
  const colours = () => [1, 2, 3, 4].map(n => spool(n).getAttribute('data-colors') || '');
  assert(fig() && fig().getAttribute('role') === 'img', 'photo in the status card');
  const box = fig().closest('.oui-job-thumb').getBoundingClientRect(), pic = fig().getBoundingClientRect();
  eq([box.width, box.height], [72, 72], 'in the status block’s fixed 72 px picture box');
  assert(pic.height <= 72 && pic.width <= 72, 'the photo fits it: ' + pic.width + 'x' + pic.height);
  eq(colours(), ['#fafafa', '', '#e5484d', ''], 'before Spoolman answers: the ACE colours of the print head slots');
  await reply(last('cmd', 'spools'), {spools: [...ROWS, MULTI], bindings: {}, via: 'direct'});
  eq(colours(), ['#fafafa', '', '#ff0000 #00ff00 #0000ff', ''], 'Spoolman colours, one band per colour');
  // each spool is painted like its slot card on the same page
  for (const n of [1, 2, 3]) {
    // the 4 px strip across the top of the slot card; an empty slot has none
    const head = q('[data-slot="' + (n - 1) + '"] .oui-slot-strip');
    const bands = qa('[data-test="printer-figure"] [data-figure-slot="' + n + '"] .kx-band').map(r => getComputedStyle(r).fill);
    if (!head) { assert(spool(n).hasAttribute('data-empty') && !bands.length, 'slot ' + n + ': empty card, empty reel'); continue; }
    const card = getComputedStyle(head);
    if (bands.length === 1) eq(bands[0], card.backgroundColor, 'slot ' + n + ' colour matches its card');
    else assert(bands.every(c => card.backgroundImage.includes(c)), 'slot ' + n + ' bands ' + bands.join() + ' in the card ' + card.backgroundImage);
  }
  assert(spool(4).hasAttribute('data-empty'), 'the fourth spool is empty: the head reports three slots next to an ACE');
  assert(spool(1).hasAttribute('data-active') && !spool(3).hasAttribute('data-active'), 'loaded slot marked');
  eq(text(byTest('figure-digit')), '1', 'toolhead shows the feeding slot');
  eq(fig().getAttribute('aria-label'), 'The printer and its spools: Slot 1 white PETG (feeding), Slot 2 empty, Slot 3 multicolour PLA, Slot 4 empty', 'label');
  await post({type: 'status', data: PRINTING({slots: HEAD(), loaded_slot: 2})});
  assert(byTest('figure-tube-active'), 'the feeding tube glows');
  eq(fig().getAttribute('data-tone'), 'busy', 'printing tone');
  eq(text(byTest('figure-digit')), '3', 'feeding slot 3');
  assert(fig().getAttribute('aria-label').includes('Slot 3 multicolour PLA (feeding)'), 'label follows the feeding slot');
  await post({type: 'status', data: PRINTING({slots: HEAD(), loaded_slot: 3})});
  assert(!byTest('figure-digit') && !byTest('figure-tube-active'), 'an ACE slot feeding: none of the four is marked');
`);

test('Spoolman without an address says where to set it', `
  await connect();
  await post(CONFIG({settings: {...SETTINGS, spoolman_url: ''}}));
  await post({type: 'status', data: VIEW()});
  await until(() => last('cmd', 'spools'), 'spools asked');
  await fail(last('cmd', 'spools'), 'Spoolman: no address set: enter one under Settings, or use Spooler with Spoolman');
  eq(qa('[data-pick]').length, 0, 'no spool chooser in the slot cards without Spoolman');
  await tab('stock');
  assert(!byTest('spool-source'), 'nothing to count: the header has no line under it');
  assert(visible(byTest('spoolman-card')) && text(byTest('spoolman-card')).includes('Set a Spoolman address under Settings'), 'where to set it: ' + text(byTest('spoolman-card')));
  await click(btn('Open Settings', byTest('spoolman-card')));
  assert(visible(q('#sm-s-h')), 'and its button opens Settings > Spoolman');
`);

test('Spoolman: the address Spooler uses is taken when none is set here, and Settings says so', `
  await connect();
  await post(CONFIG({settings: {...SETTINGS, spoolman_url: ''}, located: {address: '10.0.0.5', source: 'discovered', preset_host: '', preset_agent: '',
    spoolman_url: 'http://box:7912', spoolman_source: 'spooler'}}));
  await post({type: 'status', data: VIEW()});
  await reply(last('cmd', 'spools'), {spools: ROWS, bindings: {}});
  eq(qa('[data-pick]').filter(visible).length, 7, 'the slot pickers work from the Spoolman of Spooler');
  await tab('stock');
  eq(text(byTest('spool-source')), '2 spools', 'and the Stock tab counts its spools');
  assert(!text(q('[data-view="stock"]')).includes('Set a Spoolman address'), 'no contradiction: nothing asks for an address');
  await tab('settings');
  assert(text(byTest('sm-from')).includes('Spooler’s Spoolman is used: http://box:7912'), 'source: ' + text(byTest('sm-from')));
`);

test('stock tab: choose the slot once on the left, then one Link per row; the notification undoes it', `
  await ready(VIEW());
  await reply(last('cmd', 'stock'), STOCK());
  await reply(last('cmd', 'spools'), {spools: ROWS, bindings: {}});
  await until(() => byTest('stock-card'), 'stock list');
  assert(!q('[data-view="dash"] [data-stock]') && !q('[data-view="dash"] [data-test="stock-card"]'), 'the stock is not on the dashboard');
  assert(text(q('[data-tab="stock"]')).includes('Stock') && text(q('[data-tab="stock"]')).includes('2'), 'its own tab, with the spool count: ' + text(q('[data-tab="stock"]')));
  await tab('stock');
  assert(byTest('stock-card').offsetParent, 'shown');
  eq(qa('[data-stock]').length, 2, 'two spools listed');
  const targets = qa('[data-stock-target]');
  eq(targets.map(b => b.getAttribute('data-stock-target')), ['3', '4', '5', '6', '0', '1', '2'], 'every slot is a place a spool can go, the ACE first, then the spool holder');
  eq(q('[data-test="stock-slot"]').getAttribute('role'), 'radiogroup', 'one of them is chosen');
  eq(targets.filter(b => b.getAttribute('aria-checked') === 'true').map(b => b.getAttribute('data-stock-target')), ['3'], 'the first one to start with');
  assert(text(q('[data-stock-target="1"]')).includes('Empty'), 'an empty slot says so: ' + text(q('[data-stock-target="1"]')));
  await click(q('[data-stock-target="4"]'));
  eq(q('[data-stock-target="4"]').getAttribute('aria-checked'), 'true', 'ACE 1 · Slot 2 chosen');
  // the slot holds ABS and the stock has ABS: the list starts on it
  assert(q('#stock-fit').checked, 'same material as the slot, by itself');
  eq(qa('[data-stock]').map(b => b.dataset.stock), ['7'], 'the ABS spool');
  eq(text(q('[data-stock="7"]')), 'Link', 'every row’s button reads the same');
  assert(text(byTest('stock-bar')).includes('Linking to ACE 1 · Slot 2'), 'the bar says once which slot it fills: ' + text(byTest('stock-bar')));
  eq(q('[data-stock="7"]').getAttribute('aria-label'), 'Link Generic Matte Black to ACE 1 · Slot 2', 'in full for a screen reader');
  await click(q('[data-stock="7"]'));
  assert(!dialogOpen(), 'linking asks nothing: it is undone in one click');
  eq(cmds('stock_assign').map(m => m.args), [{slot: 4, spool_id: 7, key: 's1:3'}], 'stock_assign');
  await reply(last('cmd', 'stock_assign'), {link_token: 'stock-link'});
  await until(() => toasts().includes('Generic Matte Black linked to ACE 1 · Slot 2.'), 'said: ' + toasts());
  await click(q('.oui-toast-action'));
  eq(cmds('unbind').map(m => m.args), [{slot: 4, link_token: 'stock-link'}], 'Undo puts the slot back as it was: unlinked');
`);

test('stock tab: inventory grouping by material, manufacturer or location keeps totals, search and linking', `
  const mk = (id, name, vendor, material, location, remaining, initial) => ({id, filament_id: id * 10, name, vendor, material, colour: '#336699', colours: [], remaining, initial, low: false, use_first: false, location});
  const GROWS = [mk(1, 'Red', 'Acme', 'PLA', 'Shelf A', 500, 1000), mk(2, 'Blue', 'Acme', 'PLA', 'Shelf A', 250, 1000), mk(3, 'Grey', 'Bolt', 'PETG', '', 100, 1000),
    mk(4, 'Mystery', '', '', '', null, null), mk(5, 'Odd', 'Acme', 'No material', '', 10, 100)];
  await ready(VIEW());
  await reply(last('cmd', 'stock'), STOCK({stock: {...STOCK().stock, rows: GROWS}}));
  await reply(last('cmd', 'spools'), {spools: GROWS, bindings: {}});
  await until(() => byTest('stock-card'), 'stock list');
  await tab('stock');
  const ids = () => qa('[data-view="stock"] [data-spool]').map(r => r.dataset.spool);
  const heads = () => qa('[data-view="stock"] .sc-ghead');
  const head = label => heads().find(h => text(q('strong', h)) === label);
  // default: a flat list, no headers, on the chosen slot's material (ACE 1 · Slot 1 holds PLA)
  eq(text(q('[data-test="stock-group"]')).includes('No grouping'), true, 'default is no grouping: ' + text(q('[data-test="stock-group"]')));
  eq(ids(), ['1', '2'], 'the PLA to start with');
  assert(text(byTest('stock-bar')).includes('2 of 5 spools'), 'and the bar says it is part of the stock: ' + text(byTest('stock-bar')));
  await click(q('#stock-fit'));
  eq(ids(), ['1', '2', '3', '4', '5'], 'flat list');
  eq(heads().length, 0, 'no group headers by default');
  // material: a missing material and a material literally named "No material" are two groups
  await pick(q('[data-test="stock-group"]'), 'Group by material');
  await until(() => heads().length === 4, 'four material groups');
  eq(heads().map(h => text(q('strong', h))), ['No material', 'No material', 'PETG', 'PLA'], 'alphabetical, the two No material apart');
  const pla = head('PLA');
  assert(text(pla).includes('2 spools') && text(pla).includes('750 g'), 'PLA count and summed grams: ' + text(pla));
  assert(text(head('PETG')).includes('1 spool') && text(head('PETG')).includes('100 g'), 'PETG: ' + text(head('PETG')));
  eq(heads().map(h => h.getAttribute('aria-expanded')), ['true', 'true', 'true', 'true'], 'all open');
  eq(ids().length, 5, 'every spool still listed');
  // collapse hides only that group's rows; the header stays
  const before = cmds('stock_assign').length;
  await click(pla);
  eq(cmds('stock_assign').length, before, 'a header click links nothing');
  eq(head('PLA').getAttribute('aria-expanded'), 'false', 'PLA closed');
  eq(ids().sort(), ['3', '4', '5'], 'PLA rows hidden');
  assert(q('[data-stock="3"]') && !q('[data-stock="1"]'), 'other rows keep their Link buttons');
  // the closed group is per mode and value: another mode starts open, back again it is still closed
  await pick(q('[data-test="stock-group"]'), 'Group by manufacturer');
  await until(() => head('Acme'), 'manufacturer groups');
  eq(heads().map(h => text(q('strong', h))), ['Acme', 'Bolt', 'No manufacturer'], 'manufacturer groups');
  assert(text(head('Acme')).includes('3 spools') && text(head('Acme')).includes('760 g'), 'Acme: ' + text(head('Acme')));
  eq(ids().length, 5, 'nothing closed in this mode');
  await pick(q('[data-test="stock-group"]'), 'Group by location');
  await until(() => head('Shelf A'), 'location groups');
  eq(heads().map(h => text(q('strong', h))), ['No location', 'Shelf A'], 'location groups');
  assert(text(head('No location')).includes('3 spools'), 'No location: ' + text(head('No location')));
  await pick(q('[data-test="stock-group"]'), 'Group by material');
  await until(() => head('PLA'), 'material again');
  eq(head('PLA').getAttribute('aria-expanded'), 'false', 'PLA is still closed');
  await click(head('PLA'));
  eq(ids().length, 5, 'opened again');
  // search narrows the groups; their totals follow
  await type(q('[data-view="stock"] input[type=search]'), 'blue');
  await until(() => ids().length === 1, 'filtered');
  eq(heads().map(h => text(q('strong', h))), ['PLA'], 'only the matching group stays');
  assert(text(head('PLA')).includes('1 spool') && text(head('PLA')).includes('250 g'), 'totals of what is shown: ' + text(head('PLA')));
  await type(q('[data-view="stock"] input[type=search]'), '');
  await until(() => ids().length === 5, 'cleared');
  // linking is unchanged by grouping
  await click(q('[data-stock="3"]'));
  eq(cmds('stock_assign').map(m => m.args), [{slot: 3, spool_id: 3, key: 's1:3'}], 'stock_assign');
  // back to the flat list
  await pick(q('[data-test="stock-group"]'), 'No grouping');
  await until(() => heads().length === 0, 'headers gone');
  eq(ids(), ['1', '2', '3', '4', '5'], 'flat again');
`);

test('stock tab: rows say which slot holds them, and the spool in the chosen slot reads Linked', `
  await ready(VIEW());
  await reply(last('cmd', 'stock'), STOCK({stock: {...STOCK().stock, rows: [{...ROWS[0], bound_slot: 3}, {...ROWS[1], bound_slot: null}]}}));
  await until(() => byTest('stock-card'), 'stock list');
  await tab('stock');
  eq(text(q('[data-spool="7"] [data-test="stock-in"]')), 'ACE 1 · Slot 1', 'which slot it is in');
  eq(qa('[data-view="stock"] thead th').map(text)[2], 'Slot', 'under a column that says slot (“Loaded” means in the print head on the dashboard)');
  assert(!q('[data-spool="11"] [data-test="stock-in"]'), 'a spool in no slot has no chip');
  await click(q('[data-stock-target="0"]'));
  await click(q('#stock-fit'));   // every material, not only the PETG that slot holds
  assert(q('[data-stock="7"]') && !q('[data-linked]'), 'another slot is chosen: it can be linked there');
  await click(q('[data-stock-target="3"]'));
  eq(text(q('[data-linked="7"]')), 'Linked', 'already in the chosen slot');
  assert(!q('[data-stock="7"]') && q('[data-stock="11"]'), 'no Link button for it, one for the other');
  // level bars: green, amber when low, red when almost empty
  eq(q('[data-spool="7"] .oui-level').getAttribute('data-tone'), 'normal', '500 of 1000 g');
  eq(q('[data-spool="11"] .oui-level').getAttribute('data-tone'), 'critical', '40 of 1000 g is almost empty');
  assert(text(q('[data-spool="11"]')).includes('low'), 'and said in words: ' + text(q('[data-spool="11"]')));
`);

test('stock tab: search, material and same-material filters; Refresh reads Spoolman and the stock again', `
  await ready(VIEW());
  await reply(last('cmd', 'stock'), STOCK());
  await reply(last('cmd', 'spools'), {spools: ROWS, bindings: {}});
  await until(() => byTest('stock-card'), 'stock list');
  await tab('stock');
  const ids = () => qa('[data-view="stock"] [data-spool]').map(r => r.dataset.spool);
  eq(ids(), ['7', '11'], 'both spools');
  assert(/^2 spools · updated [0-9]+ s ago$/.test(text(q('.oui-pagehead-meta', byTest('stock-head')))), 'count and age under the page title, no plumbing (which program, which version): ' + text(q('.oui-pagehead-meta', byTest('stock-head'))));
  await type(q('[data-view="stock"] input[type=search]'), 'shelf a');
  await until(() => ids().length === 1, 'filtered');
  eq(ids(), ['7'], 'search finds a location');
  assert(text(q('[data-view="stock"] .oui-toolbar')).includes('1 of 2 spools'), 'count: ' + text(q('[data-view="stock"] .oui-toolbar')));
  await type(q('[data-view="stock"] input[type=search]'), '');
  await until(() => ids().length === 2, 'cleared');
  assert(!q('#stock-fit').checked, 'the chosen slot holds PLA and the stock has none: nothing to narrow to, never an empty list by default');
  await click(q('[data-stock-target="0"]'));
  assert(q('#stock-fit').checked, 'on by itself while the stock has the slot’s material');
  eq(ids(), ['11'], 'same material as the chosen slot (Spool holder · Slot 1 holds PETG)');
  await click(q('[data-stock-target="4"]'));
  eq(ids(), ['7'], 'follows the chosen slot (ACE 1 · Slot 2 holds ABS)');
  await click(q('[data-stock-target="1"]'));
  eq(ids(), ['7', '11'], 'an empty slot fits any material');
  await click(q('[data-stock-target="0"]'));
  await click(q('#stock-fit'));
  eq(ids(), ['7', '11'], 'unticked: everything, and it stays as set');
  await click(q('[data-stock-target="4"]'));
  eq(ids(), ['7', '11'], 'for another slot too');
  const stock = cmds('stock').length, spools = cmds('spools').length;
  await click(byTest('stock-refresh'));
  await until(() => cmds('spools').length === spools + 1 && cmds('stock').length > stock, 'both asked again');
  assert(cmds('stock').some(m => m.args.refresh === true), 'the stock with refresh: ' + JSON.stringify(cmds('stock').map(m => m.args)));
`);

test('stock tab lists only a usable list; the lease flag follows; Settings says what is missing', `
  await ready(VIEW());
  await reply(last('cmd', 'stock'), STOCK());
  await until(() => byTest('stock-card'), 'usable list: shown');
  await until(() => last('lease').stock === true, 'lease: stock on', 15000);
  const states = [
    ['Spooler absent', STOCK({available: false, reason: 'absent', spooler: {state: 'absent', text: '', version: ''}})],
    ['Spooler without a list for this plugin', STOCK({available: false, reason: 'unsupported', stock: {state: 'missing', code: 'no_origin', text: 'none', rows: [], key: ''}})],
    ['Spooler waiting for its first list', STOCK({available: false, reason: 'waiting'})],
    ['stale list', STOCK({available: false, reason: 'stale', stock: {...STOCK().stock, state: 'stale'}})],
    ['unreadable list', STOCK({available: false, reason: 'unreadable', stock: {...STOCK().stock, state: 'error', code: 'unreadable'}})],
  ];
  for (const [what, view] of states) {
    const n = cmds('stock').length;
    await until(() => cmds('stock').length > n, 'the page asks for the stock again', 8000);   // every 5 s
    await reply(last('cmd', 'stock'), view);
    assert(!byTest('stock-card') && !q('[data-stock]'), what + ': no list');
    assert(byTest('spoolman-card'), what + ': the Stock tab keeps its place and says why');
    assert(!/[0-9]/.test(text(q('[data-tab="stock"]'))), what + ': no count on the tab: ' + text(q('[data-tab="stock"]')));
  }
  await until(() => last('lease').stock === false, 'lease: stock off when there is no usable list (sent when it changes)');
  await tab('settings');
  assert(text(byTest('spooler-no-stock')).includes('needs a Spooler version that supports Kobra Control'), 'Settings says why: ' + text(q('.sv')));
`);

test('stock without Spooler\'s list: Kobra Control\'s own Spoolman list, never an endless wait', `
  await ready(VIEW());
  await tab('stock');
  const own = STOCK({same_spoolman: null, spooler_reason: 'waiting', stock: {...STOCK().stock, code: 'own', source: 'spoolman', key: 'spoolman:http://box:7912', ts: null}});
  await reply(last('cmd', 'stock'), own);
  await until(() => byTest('stock-card') && q('[data-stock="7"]'), 'the own list is shown');
  assert(text(byTest('stock-head')).includes('2 spools') && !text(byTest('stock-head')).includes('updated'), 'the header counts them: ' + text(byTest('stock-head')));
  assert(text(byTest('stock-own')).includes('comes straight from Spoolman'), 'says why: ' + text(byTest('stock-own')));
  const n = cmds('stock').length;
  await until(() => cmds('stock').length > n, 'asked again', 8000);
  await reply(last('cmd', 'stock'), STOCK({available: false, reason: 'unsupported', stock: {state: 'missing', code: 'waiting', text: 'Waiting for Spooler\\u2019s stock list…', rows: [], key: ''}}));
  await until(() => byTest('spoolman-card'), 'no list');
  assert(text(byTest('spoolman-card')).includes('doesn’t share its stock with Kobra Control'), 'no endless wait: ' + text(byTest('spoolman-card')));
  assert(qa('[data-test="spoolman-card"] button:not([data-test="stock-get-spooler"])').length === 1, 'with the way to Settings');   // the Spooler link is a button too
  assert(byTest('stock-get-spooler'), 'and to a Spooler that shares its stock');
  assert(!byTest('spool-source'), 'no count over a list that is not there');
`);

test('same printer: a selection_changed keeps the Spoolman spools (they used to vanish until the next refresh)', `
  await ready(VIEW());
  await until(() => last('cmd', 'spools'), 'spools asked');
  const first = last('cmd', 'spools');
  await post({type: 'selection_changed'});
  await until(() => sent().filter(m => m.type === 'hello').length === 2, 'hello again');
  await reply(last('hello'), {address: '192.168.1.50', printer: 'Bench Kobra', generation: 1});
  await post({type: 'status', data: VIEW()});
  await reply(first, {spools: ROWS, bindings: {}});
  await tab('stock');
  await until(() => text(byTest('spool-source')).includes('2 spools'), 'the spools stay: ' + text(byTest('spool-source')));
  await post({type: 'selection_changed'});
  await reply(last('hello'), {address: '192.0.2.60', printer: 'Other Kobra', generation: 2});
  await until(() => !text(byTest('spool-source')).includes('2 spools'), 'another printer: read again, not shown from the old one');
`);

test('setup hints: an OctoPrint physical printer is called out; no print host: save the presets; the bridge or the agent: nothing to say', `
  await connect();
  await post(CONFIG({setup: {kobra: true, agent: '', host_type: 'octoprint', host: '192.0.2.88'}}));
  await post({type: 'status', data: VIEW()});
  await until(() => byTest('setup-octoprint'), 'OctoPrint warning');
  assert(text(byTest('setup-octoprint')).includes('192.0.2.88') && text(byTest('setup-octoprint')).includes('no OctoPrint server'), text(byTest('setup-octoprint')));
  assert(!byTest('setup-steps'), 'one hint at a time');
  await click(byTest('setup-octo-bridge'));
  await until(() => visible(byTest('bridge-enable')), 'the OctoPrint notice opens the upload bridge settings');
  assert(!byTest('bridge-address') && !byTest('bridge-steps'), 'off: no address, key or steps to copy yet');
  await tab('dash');
  await post(CONFIG({setup: {kobra: true, agent: '', host_type: 'octoprint', host: ''}}));
  await until(() => byTest('setup-steps') && !byTest('setup-octoprint'), 'no print host: the steps');
  assert(text(byTest('setup-steps')).includes('upload bridge') && !text(byTest('setup-steps')).includes('Printer Agent'), 'no agent steps: ' + text(byTest('setup-steps')));
  assert(!text(byTest('setup-octoprint') || document.body).includes('printer agent instead'), 'the agent is never asked for');
  await click(byTest('setup-dismiss'));
  eq(last('save_settings').settings, {setup_hint_dismissed: true}, 'Don\\'t show again is saved');
  await post(CONFIG({setup: {kobra: true, agent: '', host_type: 'octoprint', host: '127.0.0.1', bridged: true}}));
  await until(() => !byTest('setup-steps') && !byTest('setup-octoprint'), 'sent to the upload bridge: nothing to say');
  await post(CONFIG({setup: {kobra: true, agent: 'kobracontrol', host_type: 'octoprint', host: '192.0.2.88'}}));
  await until(() => !byTest('setup-steps') && !byTest('setup-octoprint'), 'with the kobracontrol agent: nothing to say');
  await post(CONFIG({setup: {kobra: false, agent: '', host_type: 'octoprint', host: '192.0.2.9'}}));
  await until(() => !byTest('setup-octoprint'), 'not a Kobra X preset: nothing to say');
`);

test('sync to project: the filament card asks the plugin, a note is info and a failed slot an error', `
  await ready(VIEW());
  const btn = () => byTest('sync-project');
  await until(() => btn(), 'Sync to project on the filament card');
  eq(text(btn()), 'Sync to project', 'its label');
  assert(btn().title.includes('print order'), 'what it does: ' + btn().title);
  await click(btn());
  await until(() => last('sync_project'), 'asked');
  assert(btn().disabled || btn().getAttribute('aria-busy') === 'true' || btn().classList.contains('oui-btn-loading'), 'busy while it runs');
  await reply(last('sync_project'), {severity: 'warn', text: 'Project filaments updated. Set the colours by hand.'});
  await until(() => toasts().includes('Set the colours by hand'), 'the summary: ' + toasts());
  assert(!alerts().includes('Set the colours by hand'), 'a note is not an error: ' + alerts());
  await click(btn());
  await until(() => sent().filter(m => m.type === 'sync_project').length === 2, 'asked again');
  await reply(last('sync_project'), {severity: 'error', text: 'Filament 2 could not be changed.'});
  await until(() => alerts().includes('Filament 2 could not be changed'), 'a failed slot is an error: ' + alerts());
`);

// ------------------------------------------------------------------ filament use
test('filament use: nothing pending shows no card, and the page asked for it', `
  await ready(VIEW());
  await until(() => last('cmd', 'usage'), 'usage asked');
  eq(last('cmd', 'usage').args, {}, 'no arguments');
  await reply(last('cmd', 'usage'), USAGE());
  assert(!byTest('usage-card')?.checkVisibility(), 'no empty card');
  await post({type: 'status', data: VIEW()});
  assert(!byTest('usage-card')?.checkVisibility(), 'still none');
`);

test('filament use: a print waiting to be booked is normal operation and announces nothing', `
  await ready(PRINTING());
  await until(() => last('cmd', 'usage'));
  await reply(last('cmd', 'usage'), USAGE({pending: [{file: 'gcodes/benchy.gcode', printer: '192.168.1.50', grams: {'3': 12.5, '4': 3}}]}));
  assert(!byTest('usage-card')?.checkVisibility(), 'no card for a booking that is only waiting for the print to end');
  eq(qa('[data-view="dash"] .oui-banner').length, 0, 'and no banner for the whole print');
  assert(!q('[data-ack]'), 'nothing to acknowledge');
`);

test('filament use: a failed booking lists its identity and reason; marking it checked is local and asks first', `
  await ready(VIEW());
  await until(() => last('cmd', 'usage'));
  await reply(last('cmd', 'usage'), USAGE({unconfirmed: [ENTRY], restore_notice: '2 unreadable unconfirmed entries were skipped'}));
  const card = byTest('usage-card');
  assert(card, 'card shown');
  assert(text(byTest('usage-banner')).includes('1 filament use is not confirmed in Spoolman'), 'one banner says it: ' + text(byTest('usage-banner')));
  assert(!q('[data-ack]'), 'the list is behind Review');
  await click(byTest('usage-review'));
  const t = text(card);
  for (const s of ['1 unconfirmed use', 'benchy.gcode', 'Bench Kobra', 'ACE 1 · Slot 2', '12.5', 'time unknown', 'Spoolman timeout', 'never sends them again', 'unreadable'])
    assert(t.includes(s), 'shows ' + s + ': ' + t);
  assert(!t.includes('#7') && (t.includes('Matte Black') || t.includes('linked spool')), 'the spool by name, never its number: ' + t);
  const before = sent().length;
  await click(btn('Mark the use on ACE 1 · Slot 2 of benchy.gcode as checked'));
  assert(dialogText().includes('nothing is sent to Spoolman'), 'says nothing is booked: ' + dialogText());
  await no();
  eq(cmds('usage_ack'), [], 'cancel changes nothing');
  await click(btn('Mark the use on ACE 1 · Slot 2 of benchy.gcode as checked'));
  await yes();
  eq(cmds('usage_ack').map(m => m.args), [{id: 'abc'}], 'only the local acknowledgement');
  assert(!sent().slice(before).some(m => m.type === 'cmd' && !['usage_ack', 'usage', 'stock', 'spools'].includes(m.cmd)), 'no booking command');
  await reply(last('cmd', 'usage_ack'), USAGE({acknowledged: [{...ENTRY, acknowledged_at: 1794300000}], acknowledged_total: 1}));
  assert(!byTest('usage-card')?.checkVisibility(), 'nothing left to show once checked: no empty card');
`);

test('filament use: Review shows 20 of 21 and checking one brings the older use into the list', `
  await ready(VIEW());
  await until(() => last('cmd', 'usage'));
  const uses = Array.from({length: 21}, (_, i) => ({...ENTRY, id: 'u' + i, file: 'part-' + i + '.gcode'}));
  const ids = () => qa('#usage-list [data-ack]').map(b => b.dataset.ack);
  const banner = () => text(byTest('usage-banner'));
  await reply(last('cmd', 'usage'), USAGE({unconfirmed: uses.slice(0, 20), unconfirmed_total: 21}));
  assert(banner().includes('21 filament uses are not confirmed in Spoolman') && banner().includes('20 more'), 'includes the older use: ' + banner());
  assert(!q('#usage-list'), 'Review starts closed');
  const review = byTest('usage-review');
  review.focus(); await press('Enter');
  assert(document.activeElement === review && review.getAttribute('aria-expanded') === 'true', 'Review keeps focus');
  eq(text(q('#usage-list .oui-chip')), '20/21 unconfirmed uses', 'visible and total');
  eq(ids(), uses.slice(0, 20).map(e => e.id), 'only the entries supplied');
  await click(q('[data-ack="u3"]'));
  assert(dialogText().includes('part-3.gcode'), 'asks about the chosen print');
  eq(cmds('usage_ack'), [], 'waits for confirmation');
  await yes();
  eq(cmds('usage_ack').map(m => m.args), [{id: 'u3'}], 'only the chosen print');
  const left = uses.filter(e => e.id !== 'u3');
  await reply(last('cmd', 'usage_ack'), USAGE({unconfirmed: left, unconfirmed_total: 20,
    acknowledged: [{...uses[3], acknowledged_at: 1794300000}], acknowledged_total: 1}));
  eq(ids(), left.map(e => e.id), 'Review stays open and now includes u20');
  eq(text(q('#usage-list .oui-chip')), '20 unconfirmed uses', 'all are visible');
  assert(banner().includes('20 filament uses are not confirmed') && banner().includes('19 more'), 'updated summary: ' + banner());
  eq(cmds('usage_ack').length, 1, 'no automatic check');
  eq(cmds('usage_retry'), [], 'no automatic retry');
`);

test('filament use: another print brings the banner back even when the list stays at 20', `
  await ready(VIEW());
  await until(() => last('cmd', 'usage'));
  const rows = Array.from({length: 20}, (_, i) => ({...ENTRY, id: 'u' + i}));
  await reply(last('cmd', 'usage'), USAGE({unconfirmed: rows}));
  assert(text(byTest('usage-banner')).includes('19 more'), 'old reply without a total counts the visible uses');
  await click(q('.oui-banner-close', byTest('usage-banner')));
  assert(!byTest('usage-banner'), 'closed');
  const n = cmds('usage').length;
  await until(() => cmds('usage').length > n, 'the next usage poll', 15000);
  await reply(last('cmd', 'usage'), USAGE({unconfirmed: [{...ENTRY, id: 'new', file: 'new.gcode'}, ...rows.slice(0, 19)], unconfirmed_total: 21}));
  const banner = text(byTest('usage-banner'));
  assert(banner.includes('21 filament uses') && banner.includes('new.gcode'), 'the new print is announced: ' + banner);
  assert(!q('#usage-list'), 'Review still opens by hand');
`);

test('filament use: a stale total never counts fewer uses than are visible', `
  await ready(VIEW());
  await until(() => last('cmd', 'usage'));
  await reply(last('cmd', 'usage'), USAGE({unconfirmed: [ENTRY, {...ENTRY, id: 'def'}], unconfirmed_total: 1}));
  const banner = text(byTest('usage-banner'));
  assert(banner.includes('2 filament uses') && banner.includes('1 more'), 'both are counted: ' + banner);
  await click(byTest('usage-review'));
  eq(text(q('#usage-list .oui-chip')), '2 unconfirmed uses', 'no misleading fraction');
`);

test('filament use: Try again only where the plugin offers it; it books through the plugin and says what happened', `
  await ready(VIEW());
  await until(() => last('cmd', 'usage'));
  await reply(last('cmd', 'usage'), USAGE({unconfirmed: [{...ENTRY, retry: true}, {...ENTRY, id: 'def', file: 'gcodes/cube.gcode', retry: false}]}));
  await click(byTest('usage-review'));
  eq(qa('[data-retry]').map(b => b.dataset.retry), ['abc'], 'Try again only on the entry the plugin can check');
  eq(text(q('[data-retry="abc"]')), 'Try again', 'named as everywhere');
  await click(btn('Try booking the use on ACE 1 · Slot 2 of benchy.gcode in Spoolman again'));
  eq(cmds('usage_retry').map(m => m.args), [{id: 'abc'}], 'one command, by id');
  await fail(last('cmd', 'usage_retry'), 'Nothing was sent: Spoolman did not answer');
  assert(alerts().includes('Nothing was sent') && q('[data-retry="abc"]'), 'the reason, and the entry stays: ' + alerts());
  await click(q('[data-retry="abc"]'));
  await reply(last('cmd', 'usage_retry'), USAGE({unconfirmed: [{...ENTRY, id: 'def', file: 'gcodes/cube.gcode'}],
    acknowledged: [{...ENTRY, acknowledged_at: 1794300000, found: true}], acknowledged_total: 1}));
  await until(() => !q('[data-retry="abc"]'), 'gone once booked');
  assert(text(byTest('usage-recent')).includes('already in Spoolman'), 'the history says it was found, not booked twice: ' + text(byTest('usage-recent')));
`);

test('filament use: a failed acknowledgement keeps the entry and says why', `
  await ready(VIEW());
  await until(() => last('cmd', 'usage'));
  await reply(last('cmd', 'usage'), USAGE({unconfirmed: [{...ENTRY, spool: null, at: 1794300000}]}));
  assert(text(byTest('usage-card')).includes('none linked'), 'unlinked spool said, not hidden');
  await click(byTest('usage-review'));
  await click(btn('Mark the use on ACE 1 · Slot 2 of benchy.gcode as checked')); await yes();
  await fail(last('cmd', 'usage_ack'), "can't save the print ledger (disk full)");
  assert(alerts().includes('disk full') && text(byTest('usage-card')).includes('benchy.gcode'), 'entry kept, error shown: ' + alerts());
`);

test('filament use: the error path of usage is shown with the reason; a ledger that cannot be saved too', `
  await ready(VIEW());
  await until(() => last('cmd', 'usage'));
  await fail(last('cmd', 'usage'), 'ledger unreadable');
  assert(byTest('usage-card') && text(byTest('usage-card')).includes('Couldn’t read the filament-use ledger: ledger unreadable'), 'load error shown: ' + text(byTest('usage-card')));
  const n = cmds('usage').length;
  await until(() => cmds('usage').length > n, 'asked again later', 20000);   // every 10 s while the Dashboard is on screen
  await reply(last('cmd', 'usage'), USAGE({save_error: 'disk full'}));
  assert(text(byTest('usage-card')).includes('The ledger can’t be saved: disk full') && !text(byTest('usage-card')).includes('Couldn’t read'), 'recovers, and shows the save error');
`);

test('filament use: pt-BR', `
  await ready(VIEW());
  await until(() => last('cmd', 'usage'));
  await reply(last('cmd', 'usage'), USAGE({unconfirmed: [ENTRY]}));
  assert(text(byTest('usage-review')) === 'Conferir', 'Review in Portuguese');
  await click(byTest('usage-review'));
  const t = text(byTest('usage-card'));
  assert(t.includes('Consumo de filamento no Spoolman') && t.includes('1 consumo não confirmado') && t.includes('Já conferi no Spoolman'), 'Portuguese: ' + t);
`, { lang: 'pt-BR' });

// ------------------------------------------------------------------ camera
test('camera: off by default in a box that keeps its size; frames are acknowledged; leases follow it', `
  await ready(VIEW());
  const off = q('.cam-card .oui-camera[data-state="off"]');
  assert(off && !q('.cam-view'), 'off: the picture box says so, with Turn on');
  const was = off.getBoundingClientRect(), wasY = scrollY;   // page positions: focus may scroll the page to the camera
  assert(Math.abs(was.width / was.height - 16 / 9) < 0.02, 'a 16:9 box: ' + was.width + 'x' + was.height);
  assert(last('lease').camera === false, 'lease: camera off');
  await click(byTest('camera'));
  assert(last('lease').camera === true, 'lease: camera on');
  await post({type: 'frame', image: PNG});
  await until(() => q('.cam-view img'), 'frame shown');
  await until(() => last('frame_ack'), 'frame acknowledged');
  const now = q('.cam-view').getBoundingClientRect();
  assert(Math.abs(now.height - was.height) < 1 && Math.abs(now.top + scrollY - was.top - wasY) < 1, 'turning it on does not move the page: ' + was.height + ' -> ' + now.height);
  assert(text(q('.cam-view .oui-camera-overlay')).includes('Live'), 'marked live');
  await tab('settings');
  await until(() => last('lease').camera === false, 'lease drops when the Dashboard is not on screen (the lease is sent when it changes)');
`);

test('camera errors: a plain explanation per reason', `
  await ready(VIEW());
  await click(byTest('camera'));
  await post({type: 'camera_error', error: 'ffmpeg not found', reason: 'no_ffmpeg'});
  assert(text(q('.cam-empty')).includes('ffmpeg is not installed') && text(q('.cam-empty')).includes('Settings > Camera'), 'no_ffmpeg: ' + text(q('.cam-empty')));
  await click(byTest('cam-settings'));
  assert(visible(q('#c-ffmpeg')) && visible(q('#cam-s-h')), 'the button leads to the ffmpeg path field (Settings > Printing > Camera)');
  await tab('dash');
  await post({type: 'camera_error', error: 'ffmpeg lacks an FLV demuxer', reason: 'no_flv'});
  assert(text(q('.cam-empty')).includes('FLV') && text(q('.cam-empty')).includes('Flatpak'), 'actionable FLV guidance');
  assert(byTest('cam-settings'), 'can change the decoder');
  await post({type: 'camera_error', error: 'synthetic private error', reason: 'bad_input'});
  assert(text(q('.cam-empty')).includes('stream') && !text(q('.cam-empty')).includes('synthetic'), 'does not display raw stderr');
  await post({type: 'camera_error', error: 'no rtsp', reason: 'no_stream'});
  assert(text(q('.cam-empty')).includes('isn’t sending a camera stream'), 'no_stream: ' + text(q('.cam-empty')));
  assert(!byTest('cam-settings'), 'no ffmpeg button for another reason');
  await post({type: 'camera_error', error: 'exit 1', reason: 'failed'});
  assert(text(q('.cam-empty')).includes('The camera stopped: exit 1'), 'failed: ' + text(q('.cam-empty')));
  await post({type: 'frame', image: PNG});
  await until(() => q('.cam-view img'), 'recovers when frames come back');
`);

// The printer's real stream (tests/kobra_x_camera.flv, 3.5 s from a Kobra X) remuxed by fmp4.py, as Relay sends it.
const CAMERA = JSON.parse(execFileSync('python3', ['-c', `import base64, json, sys
sys.path.insert(0, "src/kobracontrol")
import fmp4
ev = fmp4.Remuxer().feed(open("tests/kobra_x_camera.flv", "rb").read())
b = lambda x: base64.b64encode(x).decode()
print(json.dumps({"codec": ev[0][1], "init": b(ev[0][2]), "media": [b(e[1]) for e in ev[1:]], "keys": [e[2] for e in ev[1:]]}))`], { cwd: repo, encoding: 'utf8', maxBuffer: 64 << 20 }));

test('camera: the page plays the printer stream itself (no ffmpeg) and says it can in the lease', `
  await ready(VIEW());
  await click(byTest('camera'));
  assert(last('lease').mse === true, 'lease: this page plays H.264');
  const cam = ${JSON.stringify(CAMERA)};
  await until(() => last('video_reset'), 'the attached player asks for the stream init');
  await post({type: 'video', data: cam.media[0], key: true});
  assert(sent().filter(m => m.type === 'video_reset').length >= 1 && q('.cam-empty'), 'data without init: not shown, init asked for');
  await post({type: 'video', codec: cam.codec, init: cam.init});
  assert(q('.cam-empty'), 'still "starting" until frames actually play');
  for (let i = 0; i < cam.media.length; i++) await post({type: 'video', data: cam.media[i], key: cam.keys[i]});
  eq(sent().filter(m => m.type === 'video_ack').length, cam.media.length + 1, 'every fragment acknowledged (Relay backpressure)');
  const v = q('[data-test="cam-video"]');
  await until(() => v.videoWidth === 1280 && v.videoHeight === 720 && v.currentTime > 0, 'the stream plays: ' + v.videoWidth + 'x' + v.videoHeight + ' t=' + v.currentTime + ' err=' + (v.error && v.error.message));
  await until(() => !q('.cam-empty') && !v.classList.contains('cam-hidden'), 'shown once playing');
  assert(!q('.cam-view img'), 'no JPEG');
  await post({type: 'camera_error', error: 'gone', reason: 'failed'});
  assert(q('.cam-empty') && v.classList.contains('cam-hidden'), 'an error replaces the picture');
`);

// The same stream retimed to 30 fps and batched by fmp4.FragmentBatch, posted at the pace Relay would send it.
const CAMERA30 = JSON.parse(execFileSync('python3', ['-c', `import base64, json, sys
sys.path.insert(0, "src/kobracontrol")
import fmp4
remux, events, out, now = fmp4.Remuxer(), [], [], [0.0]
for n, (kind, ts, body) in enumerate(t for _ in range(3) for t in fmp4.FlvReader().feed(open("tests/kobra_x_camera.flv", "rb").read()) if t[0] == 9 and (t[2][1] == 1 or _ == 0)):
    cts = int.from_bytes(body[2:5], "big", signed=True)
    remux._config(body[5:], events) if body[1] == 0 else remux._frame((n * 100 // 3, cts, body[0] >> 4 == 1, body[5:]), events)
batch = fmp4.FragmentBatch(lambda e: out.append((now[0], e)), lambda: now[0])
for n, e in enumerate(events):
    now[0] = n / 30
    batch.add(e)
b = lambda x: base64.b64encode(x).decode()
print(json.dumps({"codec": out[0][1][1], "init": b(out[0][1][2]), "frames": len(events) - 1,
                  "media": [{"at": at * 1000, "data": b(e[1]), "key": e[2]} for at, e in out[1:]]}))`], { cwd: repo, encoding: 'utf8', maxBuffer: 64 << 20 }));

test('camera: 30 frames a second in batches play smoothly and stay live', `
  await ready(VIEW());
  await click(byTest('camera'));
  await until(() => last('video_reset'), 'player attached');
  const cam = ${JSON.stringify(CAMERA30)};
  assert(cam.media.length < cam.frames * 0.6, 'batched: ' + cam.media.length + ' messages for ' + cam.frames + ' frames');
  await post({type: 'video', codec: cam.codec, init: cam.init});
  const v = q('[data-test="cam-video"]'), began = performance.now();
  for (const m of cam.media) {
    await new Promise(r => setTimeout(r, Math.max(0, began + m.at - performance.now())));
    await post({type: 'video', data: m.data, key: m.key});
  }
  await until(() => v.currentTime > 2.5, 'played: ' + v.currentTime);
  const shown = v.getVideoPlaybackQuality();
  assert(shown.totalVideoFrames > cam.frames * 0.8, 'frames decoded: ' + shown.totalVideoFrames + ' of ' + cam.frames);
  const end = v.buffered.end(v.buffered.length - 1);
  assert(end > 3 && end - v.currentTime <= 1.1, 'live: ' + v.currentTime + ' of ' + end);
  assert(!last('video_error') && !v.error, 'no failure');
`);

test('camera: a stream the page cannot decode is handed back to the plugin (video_error)', `
  await ready(VIEW());
  await click(byTest('camera'));
  await until(() => last('video_reset'), 'player attached');
  const cam = ${JSON.stringify(CAMERA)};
  await post({type: 'video', codec: 'avc1.ffffff', init: cam.init});
  await until(() => last('video_error'), 'an unplayable codec reports video_error');
  assert(last('video_error').stuck === false, 'refused, not stuck: the plugin tries the built-in player again later (#248)');
  assert(q('.cam-empty'), 'nothing shown as playing');
  await post({type: 'video', codec: cam.codec, init: cam.init});   // the next stream (or a retry) plays again
  for (let i = 0; i < cam.media.length; i++) await post({type: 'video', data: cam.media[i], key: cam.keys[i]});
  const v = q('[data-test="cam-video"]');
  await until(() => v.videoWidth === 1280 && !q('.cam-empty'), 'recovers on a new init');
`);

test('camera: delta frames before a keyframe are skipped, and a long burst still plays', `
  await ready(VIEW());
  await click(byTest('camera'));
  await until(() => last('video_reset'), 'player attached');
  // 16 s of stream sent as fast as this host goes. Not one clip sent three times over: its picture stops at the clip's
  // end while media keeps coming, and on a slow host that lasted past the player's STUCK_MS (#248), a real failure.
  const cam = ${JSON.stringify(camera667(3))};
  await post({type: 'video', codec: cam.codec, init: cam.init});
  for (let i = 1; i < 10; i++) await post({type: 'video', data: cam.media[i].data, key: false});   // mid-GOP: unusable
  for (const m of cam.media) await post({type: 'video', data: m.data, key: m.key});
  const v = q('[data-test="cam-video"]');
  await until(() => v.videoWidth === 1280 && !v.error, 'plays from the first keyframe: err=' + (v.error && v.error.message));
  assert(!last('video_error'), 'no failure reported');
`);

// GitHub #248: the Kobra X stream at 6.67 fps (a frame every 150 ms, a keyframe every 1.5 s), one fragment per message
// as Relay sends it at that rate, `loops` times over (5.4 s each). A declaration: the scenario above uses it too.
function camera667(loops) { return JSON.parse(execFileSync('python3', ['-c', `import base64, json, sys
sys.path.insert(0, "src/kobracontrol")
import fmp4
remux, events, out, now = fmp4.Remuxer(), [], [], [0.0]
for n, (kind, ts, body) in enumerate(t for _ in range(${loops}) for t in fmp4.FlvReader().feed(open("tests/kobra_x_camera.flv", "rb").read()) if t[0] == 9 and (t[2][1] == 1 or _ == 0)):
    cts = int.from_bytes(body[2:5], "big", signed=True)
    remux._config(body[5:], events) if body[1] == 0 else remux._frame((n * 150, cts, body[0] >> 4 == 1, body[5:]), events)
batch = fmp4.FragmentBatch(lambda e: out.append((now[0], e)), lambda: now[0])
for n, e in enumerate(events):
    now[0] = n * 0.15
    batch.add(e)
b = lambda x: base64.b64encode(x).decode()
print(json.dumps({"codec": out[0][1][1], "init": b(out[0][1][2]), "frames": len(events) - 1,
                  "media": [{"at": at * 1000, "data": b(e[1]), "key": e[2]} for at, e in out[1:]]}))`], { cwd: repo, encoding: 'utf8', maxBuffer: 64 << 20 })); }
const PACED = `
  async function paced(cam, v) {   // the messages at Relay's pace; the seeks the page makes meanwhile
    const seeks = [], began = performance.now();
    v.addEventListener('seeking', () => seeks.push(+(performance.now() - began).toFixed(0)));
    await post({type: 'video', codec: cam.codec, init: cam.init});
    for (const m of cam.media) {
      await new Promise(r => setTimeout(r, Math.max(0, began + m.at - performance.now())));
      __t.handler({type: 'video', data: m.data, key: m.key});
    }
    return seeks;
  }`;

test('camera: a 6.67 fps stream plays live without seeking (#248)', PACED + `
  await ready(VIEW());
  await click(byTest('camera'));
  await until(() => last('video_reset'), 'player attached');
  const cam = ${JSON.stringify(camera667(2))};
  assert(cam.media.length === cam.frames, 'one fragment per message at 6.67 fps: ' + cam.media.length + ' for ' + cam.frames);
  const v = q('[data-test="cam-video"]');
  const seeks = await paced(cam, v);
  await until(() => v.currentTime > cam.frames * 0.15 - 1.5, 'played: ' + v.currentTime);
  const end = v.buffered.end(v.buffered.length - 1);
  assert(end - v.currentTime <= 1.1, 'live: ' + v.currentTime + ' of ' + end);
  eq(seeks, [], 'no jumps back to live');
  assert(!last('video_error') && !v.error && !q('.cam-empty') && !v.classList.contains('cam-hidden'), 'shown, no failure');
`);

test('camera: media that keeps coming while the picture never moves goes to ffmpeg once (#248)', PACED + `
  await ready(VIEW());
  await click(byTest('camera'));
  await until(() => last('video_reset'), 'player attached');
  // A web view whose decoder never starts (the Snap's WebKitGTK: play() taken, readyState 2, no playing event)
  const v = q('[data-test="cam-video"]');
  v.autoplay = false; v.play = () => Promise.resolve();
  Object.defineProperty(v, 'paused', { get: () => false });
  const seeks = await paced(${JSON.stringify(camera667(3))}, v);   // 16 s
  assert(seeks.length <= 1, 'one jump back to live at most, not one a second: ' + seeks);
  eq(sent().filter(m => m.type === 'video_error').length, 1, 'video_error once, after about 10 s of media (t=' + v.currentTime +
    ' readyState=' + v.readyState + ' hidden=' + document.hidden + ' seeks=' + seeks + ')');
  assert(q('.cam-empty') && v.classList.contains('cam-hidden'), 'never shown as playing');
  await post({type: 'frame', image: PNG});   // the plugin's ffmpeg pictures take over
  await until(() => q('.cam-view img') && !q('.cam-empty'), 'the fallback picture shows');
`);

// GitHub #249: ffmpeg at fps=30 repeats each frame of a 6.67 fps camera (a still scene repeats them all), and the plugin
// (camera.Camera._send) sends the latest picture only once the last one was acknowledged, else ACK_TIMEOUT (5 s) later.
const CAMERA_FFMPEG = `
  const pics = [];
  const pic = n => pics[n] ??= (() => { const c = document.createElement('canvas'); c.width = 64; c.height = 36;
    const g = c.getContext('2d'); g.fillStyle = 'hsl(' + (n * 47 % 360) + ' 80% 50%)'; g.fillRect(0, 0, 64, 36);
    g.fillStyle = '#000'; g.fillText(String(n), 8, 22); return c.toDataURL('image/jpeg', 0.8); })();
  const acks = () => sent().filter(m => m.type === 'frame_ack').length;
  // ms of the camera; source(t): the picture the camera has at t ms. What the page got: [ms, picture] per message.
  async function ffmpeg(ms, source) {
    const out = [], began = performance.now();
    let latest = null, lastOut = -1, awaiting = false, sentAt = -1e9, due = 0, acked = acks();
    while (performance.now() - began < ms) {
      const t = performance.now() - began, n = Math.floor(t / (1000 / 30));
      if (n > lastOut) { lastOut = n; latest = pic(source(t)); }   // fps=30: one JPEG per 33 ms, a repeat is byte-identical
      if (acks() > acked) { acked = acks(); awaiting = false; }
      if (latest && !(awaiting && t - sentAt < 5000) && t >= due) {
        __t.handler({type: 'frame', image: latest});
        out.push([t, latest]); latest = null; awaiting = true; sentAt = t; due = Math.max(due, t - 1000 / 60) + 1000 / 30;
      }
      await sleep(4);
    }
    return out;
  }
  const changes = out => out.filter((m, i) => i === 0 || m[1] !== out[i - 1][1]).map(m => m[0]);
  const longest = ts => Math.max(...ts.map((t, i) => (i ? t - ts[i - 1] : 0)));`;

test('camera: ffmpeg pictures of a 6.67 fps camera come at its rate, repeats acknowledged at once (#249)', CAMERA_FFMPEG + `
  await ready(VIEW());
  await click(byTest('camera'));
  const out = await ffmpeg(6000, t => Math.floor(t / 150));
  const shown = changes(out), gap = longest(shown);
  assert(shown.length >= 6 * 5.5, 'pictures shown: ' + shown.length + ' in 6 s');
  assert(gap < 400, 'longest wait for a new picture: ' + gap.toFixed(0) + ' ms');
  assert(acks() <= out.length && acks() >= out.length - 1, 'one acknowledgement per picture: ' + acks() + ' for ' + out.length);
  assert(q('.cam-view img') && q('.cam-view img').src === out[out.length - 1][1], 'the latest picture is on screen');
`);

test('camera: a still picture keeps being acknowledged, so the next change shows at once (#249)', CAMERA_FFMPEG + `
  await ready(VIEW());
  await click(byTest('camera'));
  const out = await ffmpeg(7000, t => (t < 6000 ? 0 : 1));   // nothing moves for 6 s, then it does
  const changed = out.find(m => m[1] === pic(1));
  assert(changed && changed[0] - 6000 < 200, 'the change went out ' + (changed ? (changed[0] - 6000).toFixed(0) + ' ms' : 'never') + ' after it happened');
  const still = out.filter(m => m[0] < 6000).map(m => m[0]);
  assert(longest(still) < 400, 'no ACK_TIMEOUT hold on the still picture: ' + longest(still).toFixed(0) + ' ms');
  assert(acks() <= out.length, 'never more acknowledgements than pictures: ' + acks() + ' for ' + out.length);
  await until(() => q('.cam-view img') && q('.cam-view img').src === pic(1), 'the new picture is on screen');
`);

test('the camera starts on only when the saved setting says so', `
  await connect();
  await post(CONFIG({settings: {...SETTINGS, camera_enabled: true}}));
  await post({type: 'status', data: VIEW()});
  assert(q('.cam-view') && last('lease').camera === true, 'camera on from the setting');
`);

// ------------------------------------------------------------------ requirements
const CHECKUP = `
  await ready(VIEW(), 4);
  await tab('settings');
  await click(q('.oui-settings-link[data-section="needs-h"]'));
  const local = {type: 'requirements', checking: false, items: [{id: 'certificate', state: 'ok', details: ''}]};
  const row = (id, state, reason = '') => ({id, state, reason, detail: '', action: ''});
  const good = [row('printer', 'pass'), row('cloud', 'off', 'off')];
  const summary = () => text(byTest('check-summary'));
  async function start(items = local.items) {
    const n = cmds('checkup').length;
    await click(byTest('req-check'));
    eq(cmds('checkup').length, n + 1, 'one manual check');
    await post({...local, items});
    eq(summary(), '', 'no previous summary while waiting');
    return last('cmd', 'checkup');
  }
  async function pass() {
    await reply(await start(), good);
    eq(summary(), 'Everything works.', 'a current pass');
  }
`;
test('requirements: health: errors discard the previous pass, but keep local checks and allow recovery', CHECKUP + `
  await pass();
  await fail(await start(), 'diagnostic unavailable');
  assert(text(q('.rq-error')).includes('diagnostic unavailable'), 'inline error');
  eq(summary(), '', 'no success beside the error');
  eq(qa('[data-need]').map(r => r.dataset.need), ['certificate'], 'only local rows');
  await pass();
  assert(!q('.rq-error'), 'the new result replaces the error');
`);
test('requirements: health: a timeout and its late reply cannot restore a pass', CHECKUP + `
  await pass();
  const native = window.setTimeout;
  let expire, pending;
  window.setTimeout = (fn, ms, ...args) => {
    if (ms === 90000) { expire = fn; return 0; }
    return native(fn, ms, ...args);
  };
  try { pending = await start([]); } finally { window.setTimeout = native; }
  expire(); await settle();
  eq(qa('.oui-toast').filter(t => toastText(t).includes('no answer after 90 s')).length, 1, 'one timeout notice');
  eq(summary(), '', 'no success after the timeout');
  eq(text(q('.rq-wait')), 'Not checked', 'no longer checking');
  await reply(pending, good);
  eq([summary(), cmds('checkup').length], ['', 2], 'no late result or automatic retry');
`);
test('requirements: health: empty, invalid and skipped replies are not a pass', CHECKUP + `
  for (const bad of [[], {}, [row('printer', 'unknown')], [row('extra', 'pass')], [good[0], null], [good[0], good[0]]]) {
    await reply(await start([]), bad);
    eq([summary(), text(q('.rq-wait'))], ['', 'Not checked'], 'unusable reply ' + JSON.stringify(bad));
  }
  await reply(await start([]), [row('printer', 'off', 'cloud')]);
  eq(summary(), '', 'no item checked');
  assert(text(byTest('check-fix')).includes('local network is not checked'), 'keep the reason');
`);
test('requirements: health: reconnecting clears the result and switching invalidates an outstanding check', CHECKUP + `
  await pass();
  await post({type: 'selection_changed'});
  await connect(4);
  eq(summary(), '', 'same printer and generation, new connection');
  const pending = await start();
  await post({type: 'selection_changed'});
  await reply(last('hello'), {address: 'cloud:42', printer: 'Other Kobra', generation: 5});
  await post({type: 'status', gen: 5, data: VIEW({transport: 'cloud'})});
  await reply(pending, good);
  eq(summary(), '', 'the old printer answered');
  eq(qa('[data-need]').map(r => r.dataset.need), ['certificate'], 'no details from the previous printer');
  await reply(await start(), [row('cloud', 'fail', 'signed_out')]);
  eq(summary(), 'Needs attention: 1', 'new result');
  assert(byTest('check-fix') && byTest('check-open'), 'the failing item still has guidance and a shortcut');
`);

test('requirements: health: a permission for a previous selection cannot start another check', CHECKUP + `
  await reply(await start(), [{...row('printer', 'fail', 'denied'), action: 'allow_printer'}]);
  await click(byTest('check-allow'));
  const permission = last('allow_now');
  await post(CONFIG({settings: {...SETTINGS, active_printer: 'other', host: '192.0.2.12'}}));
  await reply(permission, {allowed: true});
  eq(cmds('checkup').length, 1, 'no recheck of the new selection before its hello');
  eq(summary(), '', 'no previous result');
  assert(!byTest('check-allow'), 'no action for the other printer');
`);

test('settings: health: connection describes only the active route and a recent answer', `
  await connect(); await post(CONFIG()); await tab('settings');
  const panel = q('#c-host').closest('.oui-formsection');
  const read = () => [text(q('.oui-formsection-desc', panel)), text(q(':scope > header .oui-status', panel))];
  eq(read(), ['', ''], 'no first status');
  await post({type: 'status', data: VIEW({updated_at: 0})});
  eq(read(), ['', ''], 'no report yet');
  for (const [data, description] of [
    [{transport: 'cloud'}, 'Anycubic Cloud'], [{transport: 'cloud', rinkhals_host: '192.0.2.20'}, 'Anycubic Cloud + Rinkhals'],
    [{transport: 'rinkhals'}, 'Rinkhals'], [{}, 'Kobra Control talks to the printer directly on your network.'],
  ]) {
    await post({type: 'status', data: VIEW(data)});
    eq(read(), [description, 'Answering'], 'active route');
  }
  const real = Date.now;
  try {
    Date.now = () => real() + 30000;
    await until(() => text(byTest('target-banner')).includes('out of date'), 'stale status');
    eq(read(), ['', 'Last known'], 'an old status is not a live answer');
  } finally { Date.now = real; }
  await post({type: 'status', data: VIEW({connected: false})});
  eq(read(), ['', ''], 'disconnected status');
  await post({type: 'status', data: VIEW()});
  await post({type: 'offline', error: 'unavailable'});
  eq(read(), ['', ''], 'offline overrides a connected status');
`);

test('requirements: no ffmpeg keeps the built-in player; a page without it turns the camera off with one reason', `
  await connect();
  await post(CONFIG({settings: {...SETTINGS, camera_enabled: true}}));
  await post({type: 'status', data: VIEW()});
  await post(REQS());
  assert(q('.cam-view') && last('lease').mse === true, 'the built-in player needs no ffmpeg');
  await post({type: 'status', data: VIEW({camera_url: 'http://192.168.1.50:8080/?action=stream'})});
  assert(q('.cam-view'), 'plain HTTP MJPEG needs no ffmpeg either');
  await post({type: 'frame', image: PNG});
  await until(() => q('.cam-view img.oui-camera-picture') && last('frame_ack'), 'its pictures show');
  await post({type: 'status', data: VIEW({camera_url: 'rtsp://192.168.1.50/live'})});   // only ffmpeg plays RTSP
  assert(!q('.cam-view'), 'no camera picture area without ffmpeg');
  assert(text(byTest('cam-why')).includes('ffmpeg isn’t installed'), 'one-line reason: ' + text(byTest('cam-why')));
  assert(!byTest('camera'), 'nothing to turn on: one row with the reason');
  await post({...REQS(), checking: true});
  assert(text(byTest('cam-why')).includes('Looking for ffmpeg'), 'a re-check says so: ' + text(byTest('cam-why')));
  await post(REQS());
  await click(byTest('cam-req'));
  assert(q('[data-need="ffmpeg"]') && !q('#needs-h').hidden, 'the button leads to Settings > Requirements');
  eq(text(q('[data-need="ffmpeg"] .oui-status')), 'Needs attention', 'needed for RTSP, so not optional');
  await post(REQS({ffmpeg: {state: 'ok', details: '/opt/homebrew/bin/ffmpeg'}}));
  await tab('dash');
  await until(() => q('.cam-view'), 'found again: the camera is back on');
`);

test('requirements: an executable can still lack FLV support', `
  await ready(VIEW());
  await post(REQS({ffmpeg: {state: 'ok', details: '/usr/bin/ffmpeg'}}));
  await click(byTest('camera'));
  await post({type: 'camera_error', error: 'flv', reason: 'no_flv'});
  await tab('settings');
  await click(q('.oui-settings-link[data-section="needs-h"]'));
  const row = q('[data-need="ffmpeg"]');
  assert(text(row).includes('Format support is checked during playback'), 'scope of executable check');
  assert(text(row).includes('Flatpak') && text(q('.oui-status', row)) !== 'OK', 'actual session error overrides a green file check');
`);
test('requirements: before the first check the camera can be turned on and says it is starting', `
  await ready(VIEW());
  await post({type: 'requirements', checking: true, items: [{id: 'ffmpeg', state: 'unknown', details: ''}]});
  assert(!byTest('camera').disabled, 'not off without a reason');
  assert(text(q('.cam-card')).includes('Looking for ffmpeg'), 'says it is checking: ' + text(q('.cam-card')));
  await click(byTest('camera'));
  assert(text(q('.cam-empty')).length > 0 && q('.cam-view'), 'starting, with its text: ' + text(q('.cam-empty')));
`);

test('requirements: one list in one vocabulary, each with why and how; one Check again asks for all of it', `
  await ready(VIEW());
  await post(REQS());
  await tab('settings');
  await click(q('.oui-settings-link[data-section="needs-h"]'));
  const row = id => q('[data-need="' + id + '"]');
  const state = id => q('.oui-status', row(id));
  eq(qa('[data-need]').map(r => r.dataset.need), ['certificate', 'printer_agents', 'spoolman', 'ffmpeg', 'anycubic_slicer', 'spooler'], 'one row each, one list');
  eq(qa('[data-test="requirements"]').length, 1, 'one Requirements list');
  eq(qa('[data-test="requirements"] button:not([data-test="check-link"])').map(text), ['Check again'], 'and one button for all of it');
  eq([...new Set(qa('[data-need] .oui-status').map(text))].sort(), ['OK', 'Optional'], 'one vocabulary; nothing needs attention with the agents off');
  assert(!q('[data-test="requirements"] .oui-mono'), 'no monospace');
  eq(text(state('ffmpeg')), 'Optional', 'ffmpeg missing: optional, the page plays the camera itself');
  assert(text(row('ffmpeg')).includes('brew install ffmpeg') && text(row('ffmpeg')).includes('winget install Gyan.FFmpeg')
    && text(row('ffmpeg')).includes('sudo apt install ffmpeg') && text(row('ffmpeg')).includes('ffmpeg path'), 'install help per OS: ' + text(row('ffmpeg')));
  // a button, never a link: a middle click would load the site inside OrcaSlicer's tab (review r2)
  assert(!q('a', row('ffmpeg')), 'no link');
  await click(q('[data-test="check-link"]', row('ffmpeg')));
  await until(() => last('cmd', 'open_link'), 'the official page, in the system browser');
  eq(last('cmd', 'open_link').args, {url: 'https://ffmpeg.org/download.html'}, 'official link');
  assert(text(state('anycubic_slicer')) === 'Optional' && text(row('anycubic_slicer')).includes('bundled certificate stops working'), 'slicer optional');
  eq(text(state('printer_agents')), 'Optional', 'agents: not seen in use, and not needed (Print and Send work without them)');
  eq(state('printer_agents').dataset.state, 'idle', 'no warning');
  assert(text(row('printer_agents')).includes('Optional. Only for'), 'says optional: ' + text(row('printer_agents')));
  assert(text(row('printer_agents')).includes('Use printer agents instead of print hosts') && text(row('printer_agents')).includes('restart OrcaSlicer'), 'how, for who wants the Device tab');
  eq(text(state('spoolman')), 'OK', 'spoolman');
  assert(text(row('spoolman')).includes('http://box:7912'), 'says which Spoolman: ' + text(row('spoolman')));
  assert(!q('[data-test="check-link"]', row('spoolman')), 'no install help once there');
  assert(text(state('certificate')) === 'OK' && text(row('certificate')).includes('built in'), 'certificate: ' + text(row('certificate')));
  eq(text(state('spooler')), 'OK', 'Spooler');
  await post(REQS({printer_agents: {state: 'unknown'}, ffmpeg: {state: 'ok', details: '/usr/bin/ffmpeg'}}));
  eq(text(state('printer_agents')), 'Not checked', 'unknown is not a warning');
  eq(state('printer_agents').dataset.state, 'idle', 'no warn badge');
  assert(text(row('ffmpeg')).includes('/usr/bin/ffmpeg'), 'says where: ' + text(row('ffmpeg')));
  const navWarn = () => !!q('.oui-settings-link[data-section="needs-h"][data-state="warn"]');
  assert(!navWarn(), 'no warning on the nav either');
  await post(REQS({certificate: {state: 'missing'}}));
  eq(state('certificate').dataset.state, 'warn', 'a missing certificate warns');
  assert(navWarn(), 'and the nav says so');
  await post(REQS());
  await until(() => last('cmd', 'spools'), 'spools asked on connect');
  await reply(last('cmd', 'spools'), {spools: []});
  await until(() => text(row('spoolman')).includes('0 spools'), 'the count from Spoolman: ' + text(row('spoolman')));
  const spools = cmds('spools').length;
  await click(byTest('req-check'));
  assert(last('check_requirements'), 'Check again asks the plugin to look again');
  eq(cmds('checkup').length, 1, 'runs the read-only pass');
  eq(cmds('spools').length, spools + 1, 'and loads the spools again');
  assert(byTest('req-check').disabled, 'no second check while one runs');
  eq(text(state('spoolman')), 'Checking…', 'the rows say so');
  await post({...REQS(), checking: true});
  eq(text(state('ffmpeg')), 'Checking…', 'the file checks too');
`);

test('requirements: each other installed copy is named with where it is and its version', `
  await ready(VIEW());
  await post({...REQS(), copies: [{path: 'C:/Orca/orca_plugins/kobracontrol_any (1).whl', version: '0.19.1'}, {path: 'C:/Orca/orca_plugins/old', version: ''}]});
  await tab('settings');
  await click(q('.oui-settings-link[data-section="needs-h"]'));
  const rows = qa('[data-need^="copy-"]');
  eq(rows.length, 2, 'one row per other copy');
  eq(rows[0].dataset.state, 'attention', 'needs attention');
  assert(text(rows[0]).includes('Another copy of Kobra Control') && text(rows[0]).includes('kobracontrol_any (1).whl') && text(rows[0]).includes('0.19.1'), 'path and version: ' + text(rows[0]));
  assert(text(rows[1]).includes('version unknown') && text(rows[1]).includes('Plugins window'), 'unknown version, how to fix: ' + text(rows[1]));
  assert(q('.oui-settings-link[data-section="needs-h"][data-state="warn"]'), 'the nav warns');
  await post(REQS());
  eq(qa('[data-need^="copy-"]').length, 0, 'gone once removed');
`);

test('requirements: no Anycubic Slicer Next turns off the default search only; a typed path still searches', `
  await ready(VIEW());
  await post(REQS());
  await tab('settings');
  await click(q('[data-test="cert-advanced"] summary'));
  assert(byTest('find-cert').disabled, 'Find certificate off without an install');
  assert(text(q('#set-cert-why')).includes('isn’t in its usual folder'), 'says why: ' + text(q('#set-cert-why')));
  await type(q('#set-cert-path'), '/opt/anycubic');
  assert(!byTest('find-cert').disabled, 'a typed path can be searched');
  await click(byTest('find-cert'));
  eq(cmds('find_certificate').map(m => m.args), [{path: '/opt/anycubic'}], 'path sent');
`);

test('requirements: without Spoolman, refreshing and linking spools are off', `
  await connect();
  await post(CONFIG({settings: {...SETTINGS, spoolman_url: ''}}));
  await post({type: 'status', data: VIEW()});
  await tab('stock');
  assert(visible(byTest('stock-refresh')) && byTest('stock-refresh').disabled, 'Refresh is off on the Stock tab');
  await tab('settings');
  const refresh = qa('button', q('#sm-s-h').closest('section')).find(b => text(b).includes('Refresh spools'));
  assert(refresh && refresh.disabled, 'Refresh spools off in Settings');
  assert(text(q('#sm-s-h').closest('section')).includes('No Spoolman address'), 'says why');
`);

// ------------------------------------------------------------------ first-run, offline, stale
test('first run: no certificate is one clear task, and Find certificate recovers', `
  await until(() => last('hello'));
  await fail(last('hello'), 'no Anycubic certificate', {no_certificate: true});
  const box = byTest('first-run-cert');
  assert(box, 'certificate panel');
  const t = text(box);
  assert(t.includes('The built-in printer certificate did not load') && t.includes('Kobra Control can use its copy'), 'explains, in two sentences: ' + t);
  assert(!t.includes('Details') && !t.includes('no Anycubic certificate'), 'the plugin’s own error text is not repeated under it: ' + t);
  assert(!q('[data-test="pause"]') && !byTest('ace-card'), 'no empty cards');
  assert(text(byTest('link')) === 'No certificate', 'pill');
  await click(byTest('find-cert'));
  eq(cmds('find_certificate').map(m => m.args), [{}], 'looks in the usual places');
  assert(byTest('find-cert').classList.contains('oui-btn-loading'), 'the button shows it is looking');
  await reply(last('cmd', 'find_certificate'), {found: true, source: 'AnycubicSlicerNext.app'});
  await until(() => sent().filter(m => m.type === 'hello').length === 2, 'reconnects after finding it');
  assert(toasts().includes('Certificate found'), 'success shown');
  await reply(last('hello'), {address: 'x', printer: 'Bench Kobra', generation: 1});
  await post({type: 'status', data: VIEW()});
  assert(byTest('ace-card'), 'the dashboard is back');
`);

test('first run: a typed path goes with Find certificate; not found explains', `
  await until(() => last('hello'));
  await fail(last('hello'), 'no cert', {no_certificate: true});
  await type(q('#fr-cert-path'), '/Applications/Anycubic');
  await click(byTest('find-cert'));
  eq(cmds('find_certificate').map(m => m.args), [{path: '/Applications/Anycubic'}], 'path sent');
  await reply(last('cmd', 'find_certificate'), {found: false, source: ''});
  assert(text(q('#fr-cert-why')).includes('No Anycubic certificate was found there'), 'explains: ' + text(q('#fr-cert-why')));
  eq(sent().filter(m => m.type === 'hello').length, 1, 'no reconnect without a certificate');
`);

test('first run: a failed search shows the error and keeps the form', `
  await until(() => last('hello'));
  await fail(last('hello'), 'no cert', {no_certificate: true});
  await click(byTest('find-cert'));
  await fail(last('cmd', 'find_certificate'), 'permission denied');
  assert(alerts().includes('Find certificate failed: permission denied'), 'error persists: ' + alerts());
  assert(byTest('find-cert') && !byTest('find-cert').disabled, 'can try again');
`);

test('first run: no printer found has the address field in the card, and Search again', `
  await until(() => last('hello'));
  await post(CONFIG());
  const WHY = 'No Kobra X answered the network search. Enter the printer’s own address under Settings > Printer address';
  await fail(last('hello'), WHY, {no_target: true, candidates: []});
  const box = byTest('first-run-target');
  assert(box && text(q('.oui-empty', box)).includes('No printer found') && text(q('.oui-empty', box)).includes('Is it on and in LAN mode?'), 'one short explanation: ' + text(box));
  assert(!q('details', box).open && text(byTest('fr-target-why')) === WHY, 'what the search said, word for word, is behind Details');
  assert(text(byTest('link')) === 'No printer found', 'pill');
  assert(byTest('fr-connect').disabled, 'nothing to connect to yet');
  await type(byTest('fr-host'), ' 192.0.2.10 ');
  await click(byTest('fr-connect'));
  eq(last('save_settings').settings.host, '192.0.2.10', 'the address is saved as Settings > Printer address');
  await reply(last('save_settings'), {saved: true});
  await until(() => sent().filter(m => m.type === 'hello').length === 2, 'and the printer is tried at once');
  await fail(last('hello'), WHY, {no_target: true, candidates: []});
  await tab('files');
  assert(text(byTest('files-why')).includes('No Anycubic printer found yet'), 'Files says what is missing');
  eq(cmds('files'), [], 'no file request without a printer');
  await tab('dash');
  await click(byTest('search-again'));
  eq(cmds('search_printer').length, 1, 'Search again searches');
  await fail(last('cmd', 'search_printer'), 'still nothing', {no_target: true});
  await until(() => sent().filter(m => m.type === 'hello').length === 3, 'then says hello again');
`);

test('offline: unreachable printer, retry, and recovery when it answers again', `
  await until(() => last('hello'));
  await fail(last('hello'), 'printer not reachable at 192.168.1.50');
  assert(text(byTest('target-banner')).includes('is offline') && text(byTest('target-banner')).includes('Printer not reachable at 192.168.1.50.'), 'banner: ' + text(byTest('target-banner')));
  assert(text(byTest('link')) === 'Offline', 'pill');
  assert(btn('Connection settings', byTest('target-banner')) && btn('Try now', byTest('target-banner')), 'two actions: the settings and trying now');
  await click(btn('Try now', byTest('target-banner')));
  eq(sent().filter(m => m.type === 'hello').length, 2, 'retry');
  await reply(last('hello'), {address: 'x', printer: 'Bench Kobra', generation: 2});
  await post({type: 'status', data: PRINTING()});
  assert(!text(byTest('target-banner')).includes('offline'), 'cleared');
  await post({type: 'offline', error: 'mqtt lost'});
  assert(text(byTest('target-banner')).includes('Bench Kobra is offline') && text(byTest('target-banner')).includes('Mqtt lost.'), 'offline message, as a sentence: ' + text(byTest('target-banner')));
  assert(q('[data-test="pause"]').disabled, 'controls off');
  eq(q('[data-test="pause"]').getAttribute('aria-describedby'), 'kc-why', 'they point at the one reason');
  assert(text(q('#kc-why')).includes('is offline'), 'which says the printer is offline: ' + text(q('#kc-why')));
  eq(q('[data-test="pause"]').title, 'The printer doesn’t answer', 'and the button’s tooltip says why it is off');
  await post({type: 'status', data: PRINTING()});
  assert(!q('[data-test="pause"]').disabled, 'a status brings controls back');
`);

test('cannot connect: statuses of a disconnected printer keep one steady error and never say hello again', `
  await until(() => last('hello'));
  eq(last('hello').retry, false, 'opening the tab is not a Retry');
  await fail(last('hello'), 'MQTT 192.168.1.50:9883: no answer on the printer\u2019s MQTT port');
  const banner = () => text(byTest('target-banner'));
  for (let i = 0; i < 5; i++) {   // the plugin publishes a status and an offline message every second
    await post({type: 'status', data: VIEW({connected: false})});
    assert(banner().includes('no answer on the printer'), 'steady error after status ' + i + ': ' + banner());
    await post({type: 'offline', error: 'MQTT 192.168.1.50:9883: no answer on the printer\u2019s MQTT port'});
    assert(banner().includes('no answer on the printer') && !banner().includes('Connecting'), 'no flicker: ' + banner());
  }
  eq(sent().filter(m => m.type === 'hello').length, 1, 'a disconnected status does not retry the connection');
  await click(btn('Try now', byTest('target-banner')));
  eq(sent().filter(m => m.type === 'hello').map(m => m.retry), [false, true], 'Retry asks for a retry');
  await post({type: 'offline', error: 'the old error'});
  assert(!banner().includes('the old error'), 'while retrying the old error stays out: ' + banner());
  await fail(last('hello'), 'MQTT 192.168.1.50:9883: the printer closed the connection during the TLS/MQTT login');
  assert(banner().includes('closed the connection during the TLS/MQTT login'), 'the new reason: ' + banner());
  await post({type: 'status', data: VIEW()});
  await until(() => sent().filter(m => m.type === 'hello').length === 3, 'a connected status says hello');
  eq(last('hello').retry, false, 'not a Retry');
`);

test('offline: a printer that is switched off is a calm state, no alert or toast, and comes back silently', `
  await until(() => last('hello'));
  const seen = Date.now() / 1000 - 300;
  await fail(last('hello'), 'Bench Kobra is offline on Anycubic Cloud', {offline: true, last_seen: seen});
  eq(text(byTest('link')), 'Offline', 'the badge says it');
  const line = () => text(byTest('asleep'));
  assert(line().includes('is offline') && line().includes('Last seen 5 min ago'), 'one calm line with when it was last seen: ' + line());
  eq(alerts(), '', 'no alert');
  eq(toasts(), '', 'no toast');
  assert(!byTest('retry-in'), 'no countdown');
  assert(btn('Try now', byTest('asleep')) && btn('Connection settings', byTest('asleep')), 'trying now and the settings stay one click away');
  for (let i = 0; i < 5; i++) {   // the plugin publishes a status and an offline message every second while it is off
    await post({type: 'status', data: VIEW({connected: false, state: 'offline'})});
    await post({type: 'offline', error: 'Bench Kobra is offline on Anycubic Cloud', quiet: true, last_seen: seen, retry_at: Date.now() / 1000 + 30});
  }
  eq(alerts(), '', 'still no alert');
  eq(toasts(), '', 'still no toast');
  assert(text(q('#kc-why')).includes('is offline'), 'the controls still point at the reason');
  await post({type: 'status', data: VIEW()});
  await until(() => sent().filter(m => m.type === 'hello').length === 2, 'back: says hello');
  await reply(last('hello'), {address: 'x', printer: 'Bench Kobra', generation: 2});
  await post({type: 'status', data: VIEW()});
  await until(() => !byTest('asleep'), 'the line goes');
  eq(toasts(), '', 'coming back says nothing either');
  await post({type: 'offline', error: 'connection to the printer lost (closed); reconnecting', quiet: true});
  eq(alerts(), '', 'a drop after a long session is the same calm state');
  await post({type: 'offline', error: 'Anycubic Cloud ended this session', quiet: false});
  assert(text(byTest('target-banner')).includes('ended this session'), 'what the user must act on is still said: ' + text(byTest('target-banner')));
`);

test('offline: badge, banner, Status card, camera and every control agree, and the next try is shown', `
  await connect();
  await post(CONFIG());
  await post({type: 'status', data: VIEW({connected: false, state: 'offline'})});
  await post({type: 'offline', error: 'Something answers at 192.0.2.41, but it is not a Kobra X in LAN mode', retry_at: Date.now() / 1000 + 32});
  eq(text(byTest('link')), 'Offline', 'badge');
  const banner = text(byTest('target-banner'));
  assert(banner.includes('Bench Kobra is offline') && banner.includes('not a Kobra X in LAN mode') && !banner.includes('Connecting'), 'banner: ' + banner);
  // Derived from retry_at and the time the message was posted, not a fixed window: the page's 1 s clock may lag.
  const n = +(/Retrying in ([0-9]+) s/.exec(text(byTest('retry-in'))) || [])[1];
  assert(n >= 1 && n <= 32, 'next try within retry_at: ' + text(byTest('retry-in')));
  eq(text(byTest('state')), 'Offline', 'Status card');
  eq((text(byTest('dash-grid')).match(/Last known/g) || []).length, 1, 'the values are the last known ones: said once, in the status card, not on every panel');
  assert(text(byTest('cam-why')).includes('doesn’t answer'), 'camera gives the same reason: ' + text(byTest('cam-why')));
  assert(!text(document.body).includes('Select a printer first'), 'no "no printer" text while one is selected');
  // every printer control in the printer's panels (job, temperatures, move, camera, filament) is off
  const roots = [byTest('dash-grid'), byTest('printer-head')];
  eq(roots.filter(Boolean).length, 2, 'the dashboard and the page header');
  assert(byTest('job-card') && byTest('ace-card') && byTest('temps') && byTest('move'), 'the printer widgets are on it');
  // (the (i) buttons explain; they are not printer controls)
  // (the console, Maximise and Edit layout are the page's own, not the printer's)
  const live = roots.flatMap(root => qa('button:not(.oui-hint-btn), input, [role="checkbox"]', root)).filter(el => !el.closest('[data-widget="console"]') && !['widget-max', 'dash-edit'].includes(el.dataset.test) && !el.disabled && !el.closest('[data-disabled]') && el.getAttribute('aria-disabled') !== 'true'
    && !el.closest('.oui-disabled') && !el.closest('details:not([open])'));
  eq(live.map(el => (el.textContent || el.getAttribute('aria-label') || el.outerHTML).trim().slice(0, 60)), [], 'every printer control is off');
  for (const b of roots.flatMap(root => qa('button.oui-btn', root)).filter(el => !el.closest('[data-widget="console"]') && !['widget-max', 'dash-edit'].includes(el.dataset.test))) {
    const st = getComputedStyle(b);
    assert(parseFloat(st.opacity) <= 0.7 || st.cursor === 'not-allowed', 'looks disabled: ' + text(b) + ' opacity ' + st.opacity);
  }
`);

test('a found printer is never used or allowed without a click (GUI test 2026-11-20)', `
  await until(() => last('hello'));
  await fail(last('hello'), 'Found Workshop KX (Anycubic Kobra X) at 10.0.0.41 on the network. Use it? Kobra Control connects only to a printer you choose.',
    {no_target: true, candidates: [{ip: '10.0.0.41', name: 'Workshop KX', model: 'Anycubic Kobra X', needs_allow: false, different: false}], pending: []});
  const box = byTest('first-run-target');
  await until(() => text(box).includes('Anycubic printer found'), 'one printer: the title says one');
  assert(!text(box).includes('Several'), 'not "several" for one: ' + text(box));
  await settle();
  eq(sent().filter(m => m.type === 'allow_hosts').length, 0, 'no OrcaSlicer dialog by itself');
  eq(cmds('choose_printer').length, 0, 'not used by itself');
  await click(q('[data-pick-ip="10.0.0.41"]'));
  eq(cmds('choose_printer').map(m => m.args), [{host: '10.0.0.41'}], 'used on the click');
`);

test('a found printer OrcaSlicer must allow first: the dialog comes only from Allow and use', `
  await until(() => last('hello'));
  await fail(last('hello'), 'Found a printer at 10.0.0.41. Choose “Allow and use” to let Kobra Control reach it.',
    {no_target: true, candidates: [{ip: '10.0.0.41', name: '', model: '', needs_allow: true, different: false}], pending: ['10.0.0.41']});
  await settle();
  eq(sent().filter(m => m.type === 'allow_hosts').length, 0, 'no dialog by itself, even with an old plugin naming it pending');
  await click(q('[data-pick-ip="10.0.0.41"]'));
  await until(() => last('allow_hosts'), 'asks the plugin to show the dialog');
  eq(last('allow_hosts').hosts, ['10.0.0.41'], 'that address');
  eq(last('allow_hosts').user, true, 'the user clicked');
  await reply(last('allow_hosts'), {allowed: ['10.0.0.41'], refused: []});
  await until(() => sent().filter(m => m.type === 'hello').length === 2, 'hello again after the Yes');
`);

test('a dialog that does not allow the printer leaves a clear next step, not a wait', `
  await until(() => last('hello'));
  await fail(last('hello'), 'Found a printer at 10.0.0.41.', {no_target: true, candidates: [{ip: '10.0.0.41', name: '', model: '', needs_allow: true}], pending: []});
  await click(q('[data-pick-ip="10.0.0.41"]'));
  await until(() => last('allow_hosts'));
  await reply(last('allow_hosts'), {allowed: [], refused: ['10.0.0.41']});
  await until(() => text(byTest('first-run-target')).includes('may not reach 10.0.0.41 yet'), 'what to do');
  assert(text(byTest('first-run-target')).includes('Search again'), 'with Search again');
`);

test('a different Kobra X is offered as a choice, and one OrcaSlicer must allow is allowed on the click', `
  await until(() => last('hello'));
  await fail(last('hello'), 'A different Kobra X answered at 10.0.0.3. Use it? Kobra Control does not switch to another printer by itself.',
    {no_target: true, candidates: [{ip: '10.0.0.3', name: 'Right KX', model: 'Anycubic Kobra X', needs_allow: false, different: true},
      {ip: '10.0.0.4', name: '', model: '', needs_allow: true, different: true}], pending: []});
  const box = byTest('first-run-target');
  assert(text(box).includes('A different Kobra X answered') && text(box).includes('does not switch to another printer by itself'), 'says so: ' + text(box));
  assert(!q('[data-pick-ip="10.0.0.3"]').classList.contains('oui-btn-secondary') && !q('.oui-mono', box), 'the answer to “Use it?” is the main button, and nothing is set in monospace');
  const order = [q('[data-pick-ip="10.0.0.3"]'), byTest('search-again')].map(e => e.getBoundingClientRect().top);
  assert(order[0] < order[1], 'the printers come before the other ways out');
  eq(sent().filter(m => m.type === 'allow_hosts').length, 0, 'no OrcaSlicer dialog by itself for a choice');
  await click(q('[data-pick-ip="10.0.0.4"]'));
  eq(last('allow_hosts').hosts, ['10.0.0.4'], 'allow on the click');
  eq(last('allow_hosts').user, true, 'the user chose it');
  await click(q('[data-pick-ip="10.0.0.3"]'));
  eq(cmds('choose_printer').map(m => m.args), [{host: '10.0.0.3'}], 'an explicit choice');
`);

test('a known printer lost and another one answering: the offer stays across hellos and statuses, and choosing it connects', `
  await connect(3);
  await post(CONFIG());
  await post({type: 'status', data: VIEW()});
  const offer = {no_target: true, pending: [], candidates: [{ip: '10.0.0.3', name: 'Right KX', model: 'Anycubic Kobra X', needs_allow: false, different: true}]};
  await post({type: 'selection_changed'});
  await until(() => sent().filter(m => m.type === 'hello').length === 2, 'hello again');
  await fail(last('hello'), 'printer not reachable at 10.0.0.2. A different Kobra X answered at 10.0.0.3. Use it? Kobra Control does not switch to another printer by itself.', offer);
  const card = () => text(byTest('first-run-target'));
  assert(card().includes('A different Kobra X answered') && card().includes('Right KX'), 'offer: ' + card());
  for (let i = 0; i < 3; i++) {
    await post({type: 'status', data: VIEW({connected: false, state: 'offline'})});
    await post({type: 'offline', error: 'printer not reachable at 10.0.0.2', retry_at: Date.now() / 1000 + 30});
    assert(card().includes('Use it?') || card().includes('Right KX'), 'still offered after status ' + i + ': ' + card());
  }
  await post({type: 'selection_changed'});
  await until(() => sent().filter(m => m.type === 'hello').length === 3, 'another hello');
  assert(card().includes('Right KX'), 'still offered while the plugin is asked again: ' + card());
  await fail(last('hello'), 'printer not reachable at 10.0.0.2. A different Kobra X answered at 10.0.0.3. Use it?', offer);
  await click(q('[data-pick-ip="10.0.0.3"]'));
  eq(cmds('choose_printer').map(m => m.args), [{host: '10.0.0.3'}], 'chosen');
  await reply(last('cmd', 'choose_printer'), {address: '10.0.0.3'});
  await until(() => sent().filter(m => m.type === 'hello').length === 4, 'connects to it');
  await reply(last('hello'), {address: '10.0.0.3', printer: 'Bench Kobra', generation: 4, source: 'chosen'});
  eq(text(byTest('link')), 'Connected', 'connected');
  assert(!byTest('first-run-target'), 'the offer is gone');
`);

test('first run: several printers found, pick one', `
  await until(() => last('hello'));
  await fail(last('hello'), '2 Kobra X printers answer on this network: choose one.', {no_target: true,
    candidates: [{ip: '10.0.0.2', name: 'Left KX', model: 'Anycubic Kobra X'}, {ip: '10.0.0.3', name: 'Right KX', model: 'Anycubic Kobra X'}]});
  const box = byTest('first-run-target');
  assert(text(box).includes('Several Anycubic printers found') && text(box).includes('Right KX') && text(box).includes('10.0.0.3'), 'picker: ' + text(box));
  await click(q('[data-pick-ip="10.0.0.3"]'));
  eq(cmds('choose_printer').map(m => m.args), [{host: '10.0.0.3'}], 'choice sent');
  await reply(last('cmd', 'choose_printer'), {address: '10.0.0.3'});
  await until(() => sent().filter(m => m.type === 'hello').length === 2, 'connects to it');
`);

test('settings: the address in use, how it was found, Search again, and the other printer agent', `
  await until(() => last('hello'));
  await post(CONFIG({located: {address: '', source: '', preset_host: '192.0.2.41', preset_agent: 'moonraker', other_agent: 'moonraker', spoolman_url: '', spoolman_source: ''}}));
  await reply(last('hello'), {address: '192.0.2.41', printer: 'Bench Kobra', generation: 1, source: 'discovered',
    note: 'The printer preset points to 192.0.2.41, which is not a Kobra X in LAN mode; found the Kobra X at 192.0.2.41 and using that.'});
  await post({type: 'status', data: VIEW()});
  assert(toasts().includes('points to 192.0.2.41'), 'one quiet line: ' + toasts());
  assert(toasts().includes('“moonraker” printer agent'), 'agent note once: ' + toasts());
  await tab('settings');
  eq(text(byTest('in-use')), 'In use: 192.0.2.41 (found on the network).', 'in use');
  assert(text(byTest('other-agent')).includes('Printer Agent > kobracontrol'), 'how to switch: ' + text(byTest('other-agent')));
  await click(byTest('search-again-settings'));
  eq(cmds('search_printer').length, 1, 'search again');
  await type(q('#c-host'), '192.0.2.50');
  assert(byTest('search-again-settings').disabled, 'no search while an address is typed here');
`);

test('another vendor\'s preset, or printer agents off: no word about its printer agent', `
  await until(() => last('hello'));
  // The plugin leaves other_agent empty (a U1 preset with the "snapmaker" agent, or OrcaSlicer's printer agents off).
  await post(CONFIG({located: {address: '', source: '', preset_host: '', preset_agent: 'snapmaker', other_agent: '', spoolman_url: '', spoolman_source: ''}}));
  await reply(last('hello'), {address: '192.0.2.41', printer: 'Bench Kobra', generation: 1, source: 'discovered'});
  await post({type: 'status', data: VIEW()});
  await settle();
  assert(!toasts().includes('printer agent'), 'no agent note: ' + toasts());
  await tab('settings');
  assert(!byTest('other-agent'), 'no agent line in Settings');
`);

test('stock table: thumbnails stay small and nothing overlaps, with many spools, at wide and narrow widths', `
  const many = Array.from({length: 55}, (_, i) => ({...ROWS[i % 2], id: 100 + i, name: 'Spool ' + i}));
  await ready(VIEW());
  await reply(last('cmd', 'stock'), STOCK({stock: {...STOCK().stock, rows: many}}));
  await until(() => byTest('stock-card'), 'stock list');
  await tab('stock');
  // the owner's web view drew each spool as a tall narrow strip; without aspect-ratio support it must still be a square
  const style = document.createElement('style'); style.textContent = '.oui-spool { aspect-ratio: auto !important; }'; document.head.appendChild(style);
  for (const width of ['', '380px']) {
    q('#app').style.width = width; q('#app').style.maxWidth = width || '';
    await settle();
    const wrap = q('[data-test="stock-card"] .sc-wrap');
    for (const fig of qa('.oui-spool', wrap).slice(0, 6)) {
      const r = fig.getBoundingClientRect();
      assert(Math.abs(r.width - 36) < 1 && Math.abs(r.height - 36) < 1, 'thumbnail 36x36 at ' + (width || 'wide') + ', got ' + r.width + 'x' + r.height);
    }
    const rows = qa('tbody tr', wrap).slice(0, 6).map(tr => tr.getBoundingClientRect().height);
    assert(Math.max(...rows) < 90, 'compact rows at ' + (width || 'wide') + ': ' + rows.join(','));
    // Neon review #15: one scroll owner. The list grows with its spools and the page scrolls; the list never scrolls
    // up and down inside a page that scrolls too (two scrollbars, nested).
    assert(wrap.scrollHeight <= wrap.clientHeight + 1, 'the list does not scroll inside: ' + wrap.scrollHeight + ' > ' + wrap.clientHeight);
    const pageEl = wrap.closest('.oui-page');
    const scrollsY = el => /(auto|scroll)/.test(getComputedStyle(el).overflowY) && el.scrollHeight > el.clientHeight + 1;
    const nested = qa('*', pageEl).filter(scrollsY);
    assert(!nested.length, 'no vertical scroller inside the Stock page: ' + nested.map(e => e.className).join(' | '));
    assert(document.documentElement.scrollWidth <= innerWidth, 'the page does not scroll sideways at ' + (width || 'wide'));
  }
  style.remove();
`);

test('stale status shows its age', `
  await ready(PRINTING());
  const real = Date.now;
  Date.now = () => real() + 30000;
  await until(() => text(byTest('target-banner')).includes('out of date'), 'stale banner', 15000);
  assert(text(byTest('target-banner')).includes('Last printer status'), 'says the age: ' + text(byTest('target-banner')));
  // the reasons the disabled controls point at stay on screen beside it: an old status does not hide them
  assert(q('[data-move="x+"]').disabled, 'moves are still off');
  assert(q('#kc-busy') && text(q('#kc-busy')).includes('idle or paused'), 'the busy banner is still there: ' + text(byTest('target-banner')));
  eq(q('[data-move="x+"]').getAttribute('aria-describedby'), 'kc-busy', 'and the control points at it');
  Date.now = real;
`);

test('stale selection: selection_changed cancels a question, clears data and asks again', `
  await ready(PRINTING(), 4);
  await click(q('[data-test="stop"]'));
  assert(dialogOpen(), 'asks');
  await post({type: 'selection_changed'});
  await until(() => !dialogOpen(), 'dialog closed on printer change');
  eq(cmds('stop'), [], 'nothing stopped');
  eq(sent().filter(m => m.type === 'hello').length, 2, 'hello again');
  eq(qa('[data-slot]').length, 0, 'old slots cleared');
  await reply(last('hello'), {address: 'y', printer: 'Other Kobra', generation: 5});
  await post({type: 'status', data: PRINTING()});
  await click(q('[data-test="pause"]'));
  eq(cmds('pause').map(m => m.gen), [5], 'the new generation is used');
`);

// ------------------------------------------------------------------ files
test('files: compact dock leaves the selected file clear of the top navigation', `
  await ready(VIEW());
  await tab('files');
  await reply(last('cmd', 'files'), {files: Array.from({length: 30}, (_, i) => ({name: 'row-' + i + '.gcode', size: 1000, timestamp: 1700000000 + i}))});
  const target = fileRow('row-12.gcode');
  target.scrollIntoView({block: 'start'});
  await settle();
  const r = target.getBoundingClientRect(), bar = q('.oui-appbar').getBoundingClientRect();
  assert(r.top >= -1 && r.bottom <= innerHeight + 1 && r.top >= bar.bottom - 1,
    'the chosen row must be visible below the app bar: ' + [r.top, r.bottom, bar.bottom]);
  await tab('settings');
  eq(getComputedStyle(q('.oui-appbar')).position, 'sticky', 'settings retain the regular navigation');
`, {size: [320, 320]});
for (const [width, height, lang, picker = false, sticky = true] of [
  [421, 320, 'en'], [420, 361, 'en'], [320, 640, 'de'], [421, 220, 'ru', true],
  [421, 180, 'ru', true, false], [960, 400, 'ru'], [1280, 900, 'en'],
]) {
  test(`files: scrolling a row below navigation (${width} x ${height}, ${lang})`, `
    await ready(VIEW());
    if (${picker}) {
      const printers = ['Bench Kobra', 'Desk'].map((name, i) => ({id: 'p' + i, name, host: '192.168.1.' + (50 + i), cloud: ''}));
      await post(CONFIG({settings: {...SETTINGS, printers, active_printer: 'p0'}}));
      assert(byTest('printer-pick'), 'the printer picker is present');
    }
    await tab('files');
    await reply(last('cmd', 'files'), {files: Array.from({length: 30}, (_, i) => ({name: 'row-' + i + '.gcode', size: 1000, timestamp: 1700000000 + i}))});
    await document.fonts.ready;
    const target = fileRow('row-12.gcode'), bar = q('.oui-appbar');
    target.scrollIntoView({block: 'start'});
    await settle();
    eq(getComputedStyle(bar).position, '${sticky ? "sticky" : "relative"}', 'navigation matches the dock height');
    const r = target.getBoundingClientRect(), nav = bar.getBoundingClientRect();
    if (${sticky}) assert(Math.abs(nav.top) < 1, 'navigation at the top of the window');
    assert(r.top >= Math.max(0, nav.bottom) - 1 && r.bottom <= innerHeight + 1 && r.left >= -1 && r.right <= innerWidth + 1,
      'whole row below navigation: ' + [r.top, r.bottom, nav.bottom]);
    const [x, y] = centre(target);
    for (const at of [r.top + 1, y, r.bottom - 1]) assert(target.contains(document.elementFromPoint(x, at)), 'row hit at ' + at);
    // mouse() would scroll the row again before clicking.
    await cdp({op: 'clickAt', x, y});
    eq(cmds('file_details').map(m => m.args.name), ['row-12.gcode'], 'click opens this file');
    if (!${sticky}) {
      await tab('settings');
      eq(getComputedStyle(q('.oui-appbar')).position, 'sticky', 'other tabs stay pinned');
    }
  `, { size: [width, height], lang });
}
test('files: target changes discard pending details, previews and old lists', `
  await openDetails(DETAILS());
  await post({type: 'selection_changed'});
  await reply(last('hello'), {address: '192.0.2.28', printer: 'Other Kobra', generation: 2});
  await post({type: 'status', data: VIEW({transport: 'cloud', printer_name: 'Other Kobra'})});
  await reply(last('cmd', 'files'), {files: [{name: 'benchy.gcode', size: 22, timestamp: 1700000002}]});
  await until(() => fileRow('benchy.gcode'), 'new row');
  assert(!q('img', fileRow('benchy.gcode')) && !byTest('print-panel'), 'no picture or selection from the other printer');
  await click(byTest('refresh'));
  const cloud = last('cmd', 'files');
  await click(q('[data-list="usb"]'));
  const usb = last('cmd', 'files');
  eq(usb.args, {place: 'usb'}, 'USB queried');
  await reply(usb, {files: [{name: 'stick.gcode', size: 5, timestamp: 1700000000}]});
  eq(fileNames(), ['stick.gcode'], 'USB visible first');
  await reply(cloud, {files: [{name: 'account.gcode', size: 50, timestamp: 1700000001}]});
  eq(fileNames(), ['stick.gcode'], 'old cloud list did not replace USB files');
`);
test('files: wait for safety checks, then replace stale warnings and decisions', `
  await ready(VIEW());
  await tab('files');
  await reply(last('cmd', 'files'), {files: [{name: 'benchy.gcode', size: 200, timestamp: 20}]});
  await click(fileRow('benchy.gcode'));
  assert(byTest('print-start').disabled, 'checking model and materials');
  await reply(last('cmd', 'file_details'), DETAILS({info: {printer_model: 'Other model', model_ok: false}, pick: PICK()}));
  await click(byTest('print-start'));
  assert(dialogOpen() && dialogText().includes('Other model') && dialogText().includes('ABS'), 'both warnings visible');
  await post({type: 'status', data: VIEW({slots: SLOTS().map(s => ({...s, type: 'PETG'}))})});
  await until(() => !dialogOpen(), 'changed slots close the question');
  eq(cmds('file_print'), [], 'no automatic print');
  assert(byTest('print-start').disabled, 'new slot check pending');
  await fail(last('cmd', 'file_details'), 'printer timed out');
  await click(byTest('print-start'));
  assert(dialogOpen() && dialogText().includes('printer timed out'), 'the user knows the check failed');
  await no();
  await click(byTest('retry-details'));
  assert(byTest('print-start').disabled, 'requires the new reply');
  await reply(last('cmd', 'file_details'), DETAILS());
  assert(!byTest('retry-details') && !byTest('print-start').disabled, 'retry got the missing details');
  await click(byTest('refresh'));
  await reply(last('cmd', 'files'), {files: [{name: 'benchy.gcode', size: 200, timestamp: 21}]});
  assert(!q('img', fileRow('benchy.gcode')), 'a replacement has no inherited preview');
  assert(!byTest('print-start') || byTest('print-start').disabled, 'new details needed before approval');
`);
test('files: a same-size, same-time cloud replacement needs new details and confirmation', `
  await ready(VIEW({transport: 'cloud'}));
  await tab('files');
  const name = 'plate.gcode';
  const listed = cloud_ref => reply(last('cmd', 'files'), {files: [{name, size: 20, timestamp: 30, cloud_ref}]});
  await listed('original');
  await click(fileRow(name));
  await reply(last('cmd', 'file_details'), {name});
  await click(byTest('print-start'));
  assert(dialogOpen(), 'asked about the original file');
  await click(byTest('refresh'));
  await listed('replacement');
  await until(() => !dialogOpen(), 'old confirmation withdrawn');
  eq(cmds('file_print'), [], 'the old selection did not print');
  if (!byTest('print-panel')) await click(fileRow(name));
  eq(cmds('file_details').length, 2, 'new identity requires new details');
  assert(byTest('print-start').disabled, 'waits for the replacement');
  await reply(last('cmd', 'file_details'), {name});
  await click(byTest('print-start'));
  assert(dialogOpen() && dialogText().includes(name), 'asks again');
  await yes();
  eq(cmds('file_print').map(m => m.args.revision), [[20, 30, 'replacement']], 'only the confirmed reference');
`);
test('files: duplicate cloud names on refresh cannot inherit a print or multiply the selection', `
  await ready(VIEW({transport: 'cloud'})); await tab('files');
  const a = {name: 'Plate.gcode', size: 20, timestamp: 30, cloud_ref: 'original'};
  const b = {...a, cloud_ref: 'other'}, tail = {...a, name: 'Tail.gcode', cloud_ref: 'tail'};
  await reply(last('cmd', 'files'), {files: [a, tail]});
  await check(a.name); await reply(last('cmd', 'file_details'), {name: a.name});
  await click(byTest('print-start')); assert(dialogOpen(), 'original print question');
  await click(byTest('refresh')); await reply(last('cmd', 'files'), {files: [a, b, tail]});
  await until(() => !dialogOpen(), 'withdrawn on refresh');
  const rows = qa('[data-view="files"] [data-file]');
  eq(new Set(fileNames()).size, 3, 'three independent rows');
  eq(rows.filter(r => r.tabIndex === 0).length, 1, 'one tab stop');
  eq(filesCount(), '3 files', 'the ambiguous selection was cleared');
  rows[0].focus(); await press('Space');
  eq(filesCount(), '1 selected', 'one tick');
  eq(rows.map(r => q('input', r).checked), [true, false, false], 'only that row checked');
  eq(rows.map(r => r.getAttribute('aria-selected')), ['true', 'false', 'false'], 'only that row marked');
  assert(btn('Delete', filesBar()).disabled && text(byTest('delete-why')).includes('verify'), 'explains the refusal');
  await press('ArrowDown'); assert(document.activeElement === rows[1], 'next namesake');
  await press('Space'); eq(filesCount(), '2 selected', 'two independent ticks');
  eq(text(q('.oui-files-detailname')), '2 selected', 'matching detail count');
  await press('ArrowDown'); assert(document.activeElement === rows[2], 'past both namesakes');
  await press('Delete'); assert(!dialogOpen(), 'checked namesakes still block Delete on a different row');
  await press('Space'); await press('Delete');
  assert(!dialogOpen() && btn('Delete', filesBar()).disabled, 'no partial batch');
  await press('ArrowUp'); await press('Enter');
  assert(!byTest('print-start') || byTest('print-start').disabled, 'no print for a namesake');
  eq(cmds('file_details').length, 1, 'no ambiguous name lookup');
  eq([cmds('file_print'), cmds('file_delete')], [[], []], 'nothing sent');
`);
test('files: duplicate cloud rows have separate menu targets and leave unique files usable', `
  await ready(VIEW({transport: 'cloud'})); await tab('files');
  const a = {name: 'Plate.gcode', size: 20, timestamp: 30, cloud_ref: 'same'};
  const safe = {...a, name: 'Other.gcode', cloud_ref: 'only'};
  await reply(last('cmd', 'files'), {files: [a, a, safe]});
  const [first, second, other] = qa('[data-view="files"] [data-file]');
  const menu = async row => {
    row.dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true, clientX: 20, clientY: 20}));
    await settle();
    return q('.oui-menu [data-menu="delete"]');
  };
  await check(safe.name);
  assert((await menu(second)).disabled, 'the new target is ambiguous even after a safe selection');
  assert(second.hasAttribute('aria-current') && !first.hasAttribute('aria-current'), 'only the intended row');
  assert(document.activeElement === q('.oui-menu [data-menu="refresh"]'), 'Refresh remains available for duplicate names');
  await press('Escape'); assert(document.activeElement === second, 'back to the exact opener');
  await press('Delete'); assert(!dialogOpen(), 'no question for an ambiguous row');
  await press('ArrowDown'); await press('Delete');
  assert(dialogOpen() && dialogText().includes(safe.name), 'Delete on a different, unticked row uses its own permissions');
  await answer('cancel');
  first.focus(); await press('F10', true);
  assert(q('.oui-menu [data-menu="delete"]').disabled, 'keyboard menu also refuses a namesake');
  await press('Escape');
  await press('Escape'); await press('ArrowDown'); await press('ArrowDown'); await press('Delete');
  assert(dialogOpen() && dialogText().includes(safe.name), 'Delete on the unique row also works without a selection');
  await answer('cancel');
  first.focus(); await press('Enter');
  const action = await menu(other);
  assert(!action.disabled, 'a unique file can still be deleted');
  await click(action); assert(dialogText().includes(safe.name) && !dialogText().includes(a.name), 'only the unique file');
  await answer('confirm');
  eq(cmds('file_delete').map(m => m.args), [{names: [safe.name], cloud_refs: {[safe.name]: 'only'}}], 'the exact object');
`);
test('files: duplicate cloud names invalidate the whole question and any outstanding details', `
  await ready(VIEW({transport: 'cloud'})); await tab('files');
  const a = {name: 'Plate.gcode', size: 20, timestamp: 30, cloud_ref: 'before'};
  const b = {...a, cloud_ref: 'after'}, safe = {...a, name: 'Safe.gcode', cloud_ref: 'safe'};
  const listed = files => reply(last('cmd', 'files'), {files});
  await listed([a, safe]); await check(a.name);
  const old = last('cmd', 'file_details');
  await check(safe.name); await click(btn('Delete', filesBar()));
  assert(dialogOpen(), 'original batch');
  await click(byTest('refresh')); await listed([b, a, safe]);
  await until(() => !dialogOpen(), 'whole question withdrawn');
  assert(!btn('Delete', filesBar()), 'no reduced batch');
  await tick(qa('[data-view="files"] [data-file]')[1]);
  await reply(old, {name: a.name, thumbnail: PNG});
  assert(!byTest('print-panel') && !q('.oui-files-preview img'), 'no stale details on a namesake');
  await click(byTest('refresh')); await listed([b, safe]);
  assert(!byTest('print-panel') && !btn('Delete', filesBar()), 'the remaining object needs a new selection');
  eq([cmds('file_delete'), cmds('file_print')], [[], []], 'nothing sent');
  await click(fileRow(b.name)); await reply(last('cmd', 'file_details'), {name: b.name});
  await click(byTest('print-start')); await yes();
  eq(cmds('file_print').map(m => m.args.revision), [[20, 30, 'after']], 'only the newly confirmed revision');
`);
test('files: Enter waits for details, keeps the print button focused and respects later navigation', `
  await ready(VIEW({transport: 'cloud'})); await tab('files');
  const a = 'one.gcode', b = 'two.gcode';
  await reply(last('cmd', 'files'), {files: [a, b].map(name => ({name, size: 20, timestamp: 30, cloud_ref: name}))});
  fileRow(a).focus(); await press('Enter');
  assert(document.activeElement === fileRow(a) && byTest('print-start').disabled, 'stay on the file while checking');
  await reply(last('cmd', 'file_details'), {name: a});
  assert(document.activeElement === byTest('print-start'), 'enabled button keeps focus after rendering');
  fileRow(b).focus(); await press('Enter'); await press('ArrowUp');
  await reply(last('cmd', 'file_details'), {name: b});
  assert(document.activeElement === fileRow(a), 'a late reply leaves the other row alone');
  await press('ArrowDown'); await press('Enter');
  assert(document.activeElement === byTest('print-start'), 'also works with details already present');
  fileRow(a).focus(); await press('Enter'); await press('ArrowDown'); await press('ArrowUp');
  await reply(last('cmd', 'file_details'), {name: a});
  assert(document.activeElement === fileRow(a), 'moving away cancelled the request even when returning');
  eq(cmds('file_print'), [], 'Enter never starts printing');
`);
test('files: replacing one cloud file withdraws the whole delete question and binds new references', `
  await ready(VIEW({transport: 'cloud'})); await tab('files');
  const a = 'Plate 1.gcode', b = 'peça.gcode';
  const first = {name: a, size: 12, timestamp: 45, cloud_ref: 'keep-a'};
  const other = cloud_ref => ({name: b, size: 24, timestamp: 67, cloud_ref});
  const listed = files => reply(last('cmd', 'files'), {files});
  await listed([first, other('before')]);
  await check(a); await check(b);
  await click(btn('Delete', filesBar()));
  assert(dialogOpen() && dialogText().includes(a) && dialogText().includes(b), 'asked about both original files');
  await click(byTest('refresh'));
  await listed([first, other('after')]);
  await until(() => !dialogOpen(), 'the previous confirmation was withdrawn');
  eq(cmds('file_delete'), [], 'no old batch sent');
  await click(btn('Delete', filesBar()));
  assert(dialogOpen() && dialogText().includes(b), 'asked again before deleting the replacement');
  await answer('confirm');
  eq(cmds('file_delete').map(m => m.args), [{names: [a, b], cloud_refs: {[a]: 'keep-a', [b]: 'after'}}], 'one exact reference per selected path');
  await reply(last('cmd', 'file_delete'), {files: []});
  await listed([]);
  await click(byTest('refresh'));
  await listed([first, other('another')]);
  await click(q('.oui-files-table thead input'));
  await click(btn('Delete', filesBar()));
  assert(dialogOpen(), 'another batch');
  await click(byTest('refresh'));
  await listed([first]);
  await until(() => !dialogOpen(), 'no reduced batch after one file vanished');
  eq(cmds('file_delete').length, 1, 'no partial second delete');
  await click(btn('Delete', filesBar())); await answer('confirm');
  eq(last('cmd', 'file_delete').args, {names: [a], cloud_refs: {[a]: 'keep-a'}}, 'single file also bound');
`);
test('files: Portuguese delete warning identifies the items and account storage', `
  await ready(VIEW({transport: 'cloud'})); await tab('files');
  const name = 'plate.gcode';
  await reply(last('cmd', 'files'), {files: [{name, size: 20, timestamp: 30, cloud_ref: 'account-file'}]});
  await check(name); await click(btn('Excluir', filesBar())); await until(dialogOpen);
  const question = dialogText();
  assert(question.includes(name) && question.includes('Anycubic Cloud') && question.includes('itens'), 'names the file and storage');
  await answer('cancel');
  eq(cmds('file_delete'), [], 'cancel keeps the file');
`, { lang: 'pt-BR' });

test('files: a cloud delete cannot follow an equal name to another storage', `
  await ready(VIEW({transport: 'cloud'})); await tab('files');
  const name = 'plate.gcode', row = {name, size: 20, timestamp: 30};
  await reply(last('cmd', 'files'), {files: [{...row, cloud_ref: 'account-file'}]});
  await check(name); await click(btn('Delete', filesBar()));
  assert(dialogOpen(), 'asked about the cloud file');
  assert(dialogText().includes('Anycubic Cloud'), 'confirmation identifies account storage');
  await click(q('[data-list="usb"]'));
  await reply(last('cmd', 'files'), {files: [row]});
  await until(() => !dialogOpen(), 'storage changed');
  eq(cmds('file_delete'), [], 'nothing sent to either storage');
  await check(name); await click(btn('Delete', filesBar()));
  assert(dialogText().includes('USB stick') && !dialogText().includes('Anycubic Cloud'), 'USB is a different destination');
  await answer('confirm');
  eq(last('cmd', 'file_delete').args, {names: [name], place: 'usb'}, 'USB still deletes by name alone');
`);
test('files: a cloud delete never silently drops hidden or unverified files', `
  await ready(VIEW({transport: 'cloud'})); await tab('files');
  const first = {name: 'plate.gcode', size: 99, timestamp: 8, cloud_ref: 'first'};
  const second = {name: 'cube.gcode', size: 45, timestamp: 9};
  await reply(last('cmd', 'files'), {files: [first, {...second, cloud_ref: 'second'}]});
  await check(first.name); await check(second.name);
  await click(btn('Delete', filesBar()));
  assert(dialogOpen(), 'asked about both');
  await type(byTest('files-q'), 'cube');
  await until(() => !dialogOpen(), 'changing the visible selection invalidated the whole batch');
  eq(cmds('file_delete'), [], 'hidden member was not silently removed from a pending batch');
  await type(byTest('files-q'), '');
  await click(byTest('refresh'));
  await reply(last('cmd', 'files'), {files: [first, second]});
  await check(first.name);
  eq(filesCount(), '2 selected', 'includes the file without a reference');
  await click(btn('Delete', filesBar())); await answer('confirm');
  eq(cmds('file_delete'), [], 'no name-only command and no partial delete');
  assert(toasts().includes('verify the selected cloud files'), 'explains how to recover');
`);
test('files: an acknowledged but unverified delete is never retried', `
  await ready(VIEW());
  await tab('files');
  await reply(last('cmd', 'files'), {files: [{name: 'a.gcode', size: 1, timestamp: 17}]});
  await click(q('.oui-files-table thead input'));
  await click(btn('Delete', filesBar())); await answer('confirm');
  await reply(last('cmd', 'file_delete'), {acknowledged: ['a.gcode'], unverified: true});
  await until(() => cmds('files').length === 2, 'refresh, not another delete');
  await reply(last('cmd', 'files'), {files: []});
  assert(toasts().includes('could not verify') && !toasts().includes('Delete failed'), 'reports uncertainty: ' + toasts());
  eq(cmds('file_delete').length, 1, 'no repeat');
`);
test('files: active and paused print files stop deletion of the batch, not unrelated files', `
  await ready(PRINTING());
  await tab('files');
  const rows = ['benchy', 'other'].map(name => ({name: name + '.gcode', size: 7, timestamp: 17}));
  await reply(last('cmd', 'files'), {files: rows});
  await check('benchy.gcode'); await check('other.gcode');
  assert(btn('Delete', filesBar()).disabled && text(byTest('delete-why')).includes('benchy.gcode'), 'active job explains disabled Delete');
  await post({type: 'status', data: PRINTING({state: 'paused'})});
  assert(btn('Delete', filesBar()).disabled, 'pause still protects the file');
  await check('benchy.gcode');
  assert(!btn('Delete', filesBar()).disabled, 'other file can be removed');
  await click(btn('Delete', filesBar()));
  assert(dialogOpen(), 'asks to delete the unrelated file');
  await post({type: 'status', data: PRINTING({filename: 'other.gcode', job_id: 'replacement'})});
  await until(() => !dialogOpen(), 'print began before confirmation');
  eq(cmds('file_delete'), [], 'nothing sent');
  await post({type: 'status', data: VIEW()});
  await click(btn('Delete', filesBar())); await answer('confirm');
  eq(last('cmd', 'file_delete').args.names, ['other.gcode'], 'deletable after printing');
`);
test('files: the active storage matters for equal names in cloud files', `
  await ready(PRINTING({transport: 'cloud', job_place: 'usb'})); await tab('files');
  const rows = [{name: 'benchy.gcode', size: 7, timestamp: 17}];
  await reply(last('cmd', 'files'), {files: rows});
  await check('benchy.gcode');
  assert(!btn('Delete', filesBar()).disabled, 'different cloud copy is unaffected');
  await post({type: 'status', data: PRINTING({transport: 'cloud', job_place: 'cloud'})});
  assert(btn('Delete', filesBar()).disabled, 'active cloud copy protected');
  await click(q('[data-list="usb"]'));
  await reply(last('cmd', 'files'), {files: rows});
  await check('benchy.gcode');
  assert(btn('Delete', filesBar()).disabled, 'cloud USB deletes require idle, as on the server');
`);
test('files: a partial delete reports the remaining name count and never repeats', `
  await ready(VIEW());
  await tab('files');
  const rows = ['a', 'b'].map(name => ({name: name + '.gcode', size: 1, timestamp: 17}));
  await reply(last('cmd', 'files'), {files: rows});
  await click(q('.oui-files-table thead input'));
  await click(btn('Delete', filesBar())); await answer('confirm');
  await reply(last('cmd', 'file_delete'), {files: [rows[1]]});
  await until(() => cmds('files').length === 2, 'refresh');
  await reply(last('cmd', 'files'), {files: [rows[1]]});
  assert(toasts().includes('1 of 2 could not be deleted') && !toasts().includes('2 files deleted'), 'reports the partial delete: ' + toasts());
  eq(cmds('file_delete').length, 1, 'no repeat');
`);
test('files: list, select a file for its details, the print options, print and cancel', `
  await ready(VIEW({storage: {total: 8000, used: 2000}}));
  await tab('files');
  await until(() => last('cmd', 'files'), 'files asked');
  await reply(last('cmd', 'files'), {files: [{name: 'cube.gcode', size: 900000, timestamp: 1699000000}, {name: 'benchy.gcode', size: 4200000, timestamp: 1700000000}]});
  eq(fileNames(), ['benchy.gcode', 'cube.gcode'], 'rows, newest first');
  eq(filesCount(), '2 files', 'count over the table');
  assert(text(byTest('disk')).includes('2 GB') && text(byTest('disk')).includes('8 GB'), 'storage: ' + text(byTest('disk')));
  assert(!text(fileRow('benchy.gcode')).includes('G-code') && text(fileRow('benchy.gcode')).includes('4.2 MB'), 'its size, and no “G-code” tag on every row: ' + text(fileRow('benchy.gcode')));
  assert(!byTest('print-panel') && cmds('file_details').length === 0, 'no details asked until a file is selected');
  await click(fileRow('benchy.gcode'));
  eq(fileRow('benchy.gcode').getAttribute('aria-current'), 'true', 'looked at');
  eq(cmds('file_details').map(m => m.args), [{name: 'benchy.gcode'}], 'details asked');
  await reply(last('cmd', 'file_details'), {name: 'benchy.gcode', thumbnail: PNG, objects: []});
  await until(() => q('.oui-files-preview img'), 'thumbnail');
  assert(q('img', fileRow('benchy.gcode')), 'and in its row');
  assert(q('input#opt-level').checked !== false, 'auto-leveling starts on from the setting');
  await click(q('input#opt-vib'));
  assert(q('input#opt-flow') && !q('input#opt-flow').checked && q('input#opt-tl') && !q('input#opt-tl').checked, 'flow calibration and time-lapse start off');
  await click(q('input#opt-tl'));
  await click(byTest('print-start'));
  assert(dialogOpen() && dialogText().includes('benchy.gcode') && dialogText().includes('Bench Kobra'), 'asks: ' + dialogText());
  assert(text(dialogEl()).includes('Start this print?') && !/leveling|Time-lapse|calibration/i.test(dialogText()), 'the question does not read the switches back: ' + dialogText());
  await no();
  eq(cmds('file_print'), [], 'cancel prints nothing');
  await click(byTest('print-start')); await yes();
  eq(cmds('file_print').map(m => m.args), [{name: 'benchy.gcode', revision: [4200000, 1700000000], auto_leveling: true, vibration_compensation: false, flow_calibration: false, timelapse: true}],
    'file_print with each option');
  await reply(last('cmd', 'file_print'), true);
  await until(() => !byTest('print-panel'), 'panel closes when printing');
  eq(qa('[data-view="files"] [data-file][aria-selected="true"], [data-view="files"] [data-file][aria-current]').length, 0, 'nothing selected any more');
`);

test('files: flow calibration and time-lapse follow the printer features and the saved defaults', `
  await connect(); await post(CONFIG({settings: {...SETTINGS, flow_calibration: true, timelapse: true}}));
  await post({type: 'status', data: VIEW({features: {flow_calibration_support: true, camera_timelapse_support: false}})});
  await tab('files');
  await reply(last('cmd', 'files'), {files: [{name: 'benchy.gcode', size: 1, timestamp: 1700000000}]});
  await click(fileRow('benchy.gcode'));
  await reply(last('cmd', 'file_details'), {name: 'benchy.gcode', thumbnail: PNG, objects: []});
  await until(() => q('.oui-files-preview img'), 'panel');
  assert(q('input#opt-flow').checked, 'flow calibration on from the setting');
  assert(!q('input#opt-tl'), 'no time-lapse switch on a printer without it');
  await click(byTest('print-start')); await yes();
  eq(cmds('file_print').map(m => [m.args.flow_calibration, m.args.timelapse]), [[true, false]], 'time-lapse never sent where unsupported');
`);

// ------------------------------------------------------------------ the printer's details and Print Assist
test('printer panel: idle cloud and Rinkhals printers do not trigger LAN details', `
  await ready(VIEW({transport: 'cloud'}));
  await settle();
  eq(cmds('device'), [], 'no LAN details request through Anycubic Cloud');
  await post({type: 'status', data: VIEW({transport: 'rinkhals'})});
  await settle();
  eq(cmds('device'), [], 'no LAN details request through Rinkhals');
  await post({type: 'status', data: VIEW()});
  await until(() => last('cmd', 'device'), 'LAN details are requested on returning to LAN');
  eq(cmds('device').length, 1, 'one request');
`);
test('printer panel: details are asked once the printer is idle, never during a print', `
  await ready(PRINTING());
  await sleep(300);
  eq(cmds('device'), [], 'nothing asked while printing');
  assert(text(byTest('assist-none')).includes('once it is idle'), 'says when: ' + text(byTest('assist-none')));
  assert(byTest('assist-none').getBoundingClientRect().top > q('[data-test="assist"] .oui-label').getBoundingClientRect().bottom - 1, 'on its own line under the heading, not beside it');
  await post({type: 'status', data: VIEW()});
  await until(() => last('cmd', 'device'), 'asked when idle');
  await post({type: 'status', data: PRINTING()}); await post({type: 'status', data: VIEW()}); await settle();
  eq(cmds('device').length, 1, 'once per connection');
`);

test('printer panel: a failed ask is made again the next time the printer is idle', `
  await ready(VIEW());
  await until(() => last('cmd', 'device'), 'asked');
  await fail(last('cmd', 'device'), 'reading the printer’s details is not possible while the printer is printing');
  await settle();
  eq(cmds('device').length, 1, 'no retry loop while nothing changed');
  await post({type: 'status', data: PRINTING()}); await post({type: 'status', data: VIEW()});
  await until(() => cmds('device').length === 2, 'asked again once idle');
  await reply(last('cmd', 'device'), {sent: true, assist: true});
  await post({type: 'status', data: PRINTING()}); await post({type: 'status', data: VIEW()}); await settle();
  eq(cmds('device').length, 2, 'a successful ask is not repeated');
`);

test('printer panel: details are asked on connect; only reported counters show', `
  await ready(VIEW());
  await until(() => last('cmd', 'device'), 'device asked after hello');
  eq(cmds('device').length, 1, 'once per connection');
  const panel = () => text(byTest('device'));
  assert(text(byTest('printer-head')).includes('Bench Kobra') && panel().includes('1.0'), 'the name in the page header, the firmware here: ' + panel());
  assert(!panel().includes('MAC address') && !panel().includes('Prints') && !panel().includes('Total print time'), 'nothing unreported: ' + panel());
  await post({type: 'status', data: VIEW({mac: 'AA:BB:CC:00:11:22', stats: {print_count: 12, filament_g: 1520}})});
  assert(panel().includes('MAC address') && !panel().includes('Network address') && panel().includes('AA:BB:CC:00:11:22') && panel().includes('Prints') && panel().includes('12') && panel().includes('1.52 kg'), 'reported ones: ' + panel());
  assert(!panel().includes('Total print time'), 'a counter the firmware did not send stays hidden');
  await post({type: 'status', data: VIEW({stats: {print_minutes: 605}})});
  assert(panel().includes('10 h 5 min'), 'print time: ' + panel());
  assert(text(byTest('assist-none')).includes('Asking'), 'while the printer is asked: ' + text(byTest('assist-none')));
  await reply(last('cmd', 'device'), {sent: true, assist: false});
  await until(() => text(byTest('assist-none')).includes('did not report'), 'a firmware that does not answer says so');
  eq(qa('[data-assist]').map(e => e.getAttribute('data-assist')), ['autoFeed'], 'auto-feed is the ACE’s own and always there');
`);

test('printer panel: Print Assist switches flip at once, with what each does under its name; only reported ones show', `
  await ready(VIEW({assist: ASSIST}));
  eq(qa('[data-assist]').map(e => e.getAttribute('data-assist')), ['breakAlert', 'jamAlert', 'autoFeed', 'remain', 'belt'], 'reported switches, Anycubic’s order');
  assert(!q('#assist-breakAlert').checked && q('#assist-jamAlert').checked, 'values from the printer');
  assert(text(q('[data-assist="breakAlert"]').closest('.kc-assist-row')).includes('Pauses the print when the filament breaks'), 'what a switch does is under its name');
  assert(q('#assist-breakAlert').getAttribute('aria-describedby').includes('assist-breakAlert-help'), 'and is its description');
  await click(q('#assist-breakAlert'));
  assert(!dialogOpen(), 'a switch is flipped back the same way: it asks nothing');
  eq(cmds('assist').map(m => m.args), [{option: 'breakAlert', on: true}], 'assist sent');
  assert(!q('#assist-breakAlert').checked, 'the switch shows the printer’s value, not the click, until the printer reports it');
  await reply(last('cmd', 'assist'), {confirmed: true});
  await until(() => toasts().includes('Filament break alert is on'), 'result shown');
  await click(q('#assist-autoFeed'));
  eq(cmds('assist').map(m => m.args)[1], {option: 'autoFeed', on: true}, 'auto-feed for every ACE');
`);

test('printer panel: changes are refused while printing, with the reason', `
  await ready(PRINTING({assist: ASSIST}));
  assert(q('#assist-belt').disabled && byTest('rename').disabled, 'switches and rename off');
  assert(text(byTest('busy-why')).includes('while it is idle'), 'the page says why: ' + text(byTest('busy-why')));
  eq(q('#assist-belt').getAttribute('aria-describedby'), 'assist-belt-help kc-busy', 'the reason is announced after what the switch does');
  eq(byTest('rename').getAttribute('aria-describedby'), 'kc-busy', 'for Rename too');
  assert(q('[data-assist="belt"]').title.includes('while it is idle') && byTest('rename').title.includes('while it is idle'), 'and each says it in its tooltip: ' + byTest('rename').title);
`);

test('printer panel: rename asks for the name and checks it', `
  await ready(VIEW());
  await click(byTest('rename'));
  assert(dialogOpen() && dialogText().includes('Rename the printer'), 'asks: ' + dialogText());
  await no();
  eq(cmds('rename'), [], 'cancel renames nothing');
  await click(byTest('rename'));
  const input = q('.oui-dialog input');
  eq(input.value, 'Bench Kobra', 'starts from the current name');
  await type(input, 'Shop <X>'); await yes();
  eq(cmds('rename'), [], 'an invalid name is not sent');
  await until(() => toasts().includes('without quotes'), 'says why');
  await click(byTest('rename'));
  await type(q('.oui-dialog input'), 'é'.repeat(17)); await yes();
  eq(cmds('rename'), [], '34 bytes is too long, as the plugin counts it');
  await until(() => toasts().includes('without quotes'), 'says why');
  await click(byTest('rename'));
  await type(q('.oui-dialog input'), '  Shop   Kobra '); await yes();
  eq(cmds('rename').map(m => m.args), [{name: 'Shop Kobra'}], 'rename sent, spaces tidied');
`);

test('pt-BR: the printer panel is translated', `
  await ready(VIEW({assist: ASSIST, mac: 'AA:BB', stats: {print_count: 3}}));
  const panel = text(byTest('device'));
  for (const w of ['Impressora', 'Endereço MAC', 'Impressões', 'Assistente de impressão', 'Alerta de filamento rompido', 'Detecção de correia'])
    assert(panel.includes(w), w + ' in ' + panel);
  eq(text(q('[data-test="rename"]', byTest('device'))), 'Renomear', 'Rename, on the Printer card');
  // what each switch does is under its name
  assert(panel.includes('Pausa a impressão quando o filamento rompe'), 'help under the switch: ' + panel);
`, { lang: 'pt-BR' });

test('files: print is refused while the printer cannot start, with the reason', `
  await ready(PRINTING());
  await tab('files');
  await reply(last('cmd', 'files'), {files: [{name: 'a.gcode', size: 1, timestamp: 1700000000}]});
  await click(fileRow('a.gcode'));
  assert(byTest('print-start').disabled, 'start disabled');
  assert(text(byTest('busy-banner')).includes('can’t start a print right now'), 'the page banner says why: ' + text(byTest('busy-banner')));
  eq(byTest('print-start').getAttribute('aria-describedby'), 'kc-busy', 'and the button points at it');
  assert(!text(byTest('busy-banner')).includes('Moves'), 'only what this tab is about');
`);

test('files: select several, delete asks once with the count and the names, and sends one batch', `
  await ready(VIEW());
  await tab('files');
  const F = n => ({name: n + '.gcode', size: 1000, timestamp: 1700000000 + n.charCodeAt(0)});
  await reply(last('cmd', 'files'), {files: ['a', 'b', 'c'].map(F)});
  eq(fileNames(), ['c.gcode', 'b.gcode', 'a.gcode'], 'listed');
  assert(!btn('Delete', filesBar()), 'no Delete with nothing selected');
  await check('a.gcode'); await check('c.gcode');
  eq(filesCount(), '2 selected', 'the bar counts the selection');
  eq(qa('[data-view="files"] [data-file][aria-selected="true"]').length, 2, 'both rows marked');
  assert(text(q('[data-view="files"] .oui-files-detail')).includes('2 selected') && !byTest('print-panel'), 'the detail lists them; nothing to print');
  eq(cmds('file_details').map(m => m.args.name), ['a.gcode'], 'details were asked for the first while it was alone, not for the pair');
  assert(btn('Delete', filesBar()).classList.contains('oui-btn-outlined'), 'Delete is outlined red in the page');
  await click(btn('Delete', filesBar()));
  assert(dialogOpen() && dialogText().includes('Delete 2 files?') && dialogText().includes('a.gcode') && dialogText().includes('c.gcode'), 'asks, with the count and the names: ' + dialogText());
  assert(q('[data-dlg="confirm"]').classList.contains('oui-btn-danger') && !q('[data-dlg="confirm"]').classList.contains('oui-btn-outlined'), 'the confirm button is the solid red');
  await answer('cancel');
  eq(cmds('file_delete'), [], 'going back deletes nothing');
  eq(filesCount(), '2 selected', 'and keeps the selection');
  await click(btn('Delete', filesBar())); await answer('confirm');
  eq(cmds('file_delete').map(m => m.args), [{names: ['a.gcode', 'c.gcode']}], 'one file_delete with both names');
  await reply(last('cmd', 'file_delete'), {files: [F('b')]});
  await until(() => cmds('files').length === 2, 'list refreshed');
  await reply(last('cmd', 'files'), {files: [F('b')]});
  assert(toasts().includes('2 files deleted.'), 'says so: ' + toasts());
  eq(fileNames(), ['b.gcode'], 'the rest stays');
  eq(filesCount(), '1 file', 'selection cleared');
  await until(focusInList, 'the keyboard stays in the list, not lost');
  // the keyboard: Delete on the focused row asks at the first press, with nothing selected before
  fileRow('b.gcode').focus();
  await press('Delete');
  assert(dialogOpen() && dialogText().includes('Delete 1 file?') && dialogText().includes('b.gcode'), 'Delete key asks: ' + dialogText());
  await answer('confirm');
  eq(cmds('file_delete').map(m => m.args)[1], {names: ['b.gcode']}, 'deleted from the keyboard');
  await reply(last('cmd', 'file_delete'), {files: []});
  await until(() => cmds('files').length === 3, 'list refreshed');
  await reply(last('cmd', 'files'), {files: []});
  assert(text(q('[data-view="files"] .oui-files-scroll')).includes('No files on the printer'), 'empty state');
  assert(toasts().includes('File deleted.'), 'one file: ' + toasts());
`);

test('files: the Kobra X has no folders, so no folder tree and no Move; a refused delete reads the list again', `
  await ready(VIEW());
  await tab('files');
  await reply(last('cmd', 'files'), {files: [{name: 'a.gcode', size: 1, timestamp: 1700000000}, {name: 'b.gcode', size: 1, timestamp: 1700000001}]});
  // no folder tree, no breadcrumb, no "Move to": the storage only lists and deletes, so the browser offers nothing else
  const files = q('[data-view="files"]');
  eq(qa('.oui-files-rail, .oui-files-path, .oui-files-move, [data-folder], [role=treeitem]', files).length, 0, 'none of it is in the page');
  assert(q('.oui-files-grid', files).hasAttribute('data-flat'), 'the browser is in its no-folder layout');
  eq(qa('style').filter(st => /\.kc-files\s+\.oui-files-/.test(st.textContent)).length, 0, 'and the page has no style rule reaching into the browser');
  eq(qa('[data-list]', files).map(b => [b.dataset.list, text(b), b.getAttribute('aria-pressed')]), [['local', 'Print files', 'true'], ['videos', 'Time-lapses', 'false']], 'the two lists');
  const list = q('.oui-files-list', files).getBoundingClientRect(), box = q('.oui-files-grid', files).getBoundingClientRect();
  assert(Math.abs(list.left - box.left) < 1.5, 'the list starts at the browser\u2019s edge: no empty column where the tree was (' + list.left + ' / ' + box.left + ')');
  await click(q('.oui-files-table thead input'));
  eq(filesCount(), '2 selected', 'select all');
  // A drag with the real mouse (trusted pointer events, as in OrcaSlicer's web views) does nothing: no file follows the
  // pointer, no place takes a drop, the release leaves the selection as it was.
  await mdown(fileRow('a.gcode')); await mmove(q('[data-list="videos"]'));
  eq(qa('.oui-files-ghost, [data-drop], [data-refused], [data-dragged]').length, 0, 'nothing is dragged');
  assert(!document.documentElement.dataset.ouiDrag, 'the cursor is not a drag cursor');
  await mup(q('[data-list="videos"]'));
  await settle();
  eq(qa('[data-folder], [data-files-mkdir], [data-files-newname]', files).length, 0, 'no folder can be made either');
  eq(fileNames().sort(), ['a.gcode', 'b.gcode'], 'nothing moved');
  eq(sent().filter(m => m.type === 'cmd' && /move|rename|mkdir/.test(m.cmd)), [], 'and no such command exists');
  await click(btn('Delete', filesBar())); await answer('confirm');
  await fail(last('cmd', 'file_delete'), 'the printer refused the delete (code 10112): busy');
  assert(alerts().includes('Delete failed') && alerts().includes('10112'), 'the reason stays on screen: ' + alerts());
  await until(() => cmds('files').length === 2, 'the list is read again: it shows what is on the printer');
  await reply(last('cmd', 'files'), {files: [{name: 'a.gcode', size: 1, timestamp: 1700000000}, {name: 'b.gcode', size: 1, timestamp: 1700000001}]});
  eq(fileNames().length, 2, 'both still there');
  assert(!toasts().includes('files deleted'), 'not reported as deleted');
`);

for (const [width, height] of [[420, 900], [720, 560]]) {
  test(`files (${width} x ${height}): the details go under the list and never squeeze it away`, `
  await ready(VIEW());
  await tab('files');
  await reply(last('cmd', 'files'), {files: ['a', 'b', 'c', 'd', 'e', 'f'].map((n, i) => ({name: n + '.gcode', size: 1000, timestamp: 1700000000 + i}))});
  await click(fileRow('f.gcode'));
  await reply(last('cmd', 'file_details'), DETAILS({name: 'f.gcode'}));
  await until(() => byTest('mat-warn'), 'details shown');
  const files = q('[data-view="files"]'), box = q('.oui-files-grid', files).getBoundingClientRect();
  const scroll = q('.oui-files-scroll', files).getBoundingClientRect(), detail = q('.oui-files-detail', files), d = detail.getBoundingClientRect();
  assert(d.top >= scroll.bottom - 0.5, 'the details are under the list: ' + d.top + ' / ' + scroll.bottom);
  const row = fileRow('f.gcode').getBoundingClientRect();
  assert(scroll.height >= 44 && row.top >= scroll.top - 0.5 && row.bottom <= scroll.bottom + 0.5, 'the selected file is still on screen in the list: list ' + scroll.height + ' px, row ' + row.top + '-' + row.bottom + ' in ' + scroll.top + '-' + scroll.bottom);
  // fill: a narrow or short window has no room for both panes, so the browser grows with its content and the page is
  // the one scroller (foundation 5.17.2); else the details keep to their share and scroll inside it.
  const grows = !!q('.oui-files[data-grow]', files);
  if (grows) assert(detail.scrollHeight <= detail.clientHeight + 1, 'the details do not scroll inside the scrolling page');
  else {
    assert(d.bottom <= box.bottom + 0.5 && d.height <= box.height * 0.6, 'the details keep to their share of the browser: ' + d.height + ' of ' + box.height);
    assert(detail.scrollHeight > detail.clientHeight, 'and scroll inside it');
  }
  const q0 = byTest('files-q').getBoundingClientRect();
  assert(q0.height > 20 && q0.bottom <= scroll.top + 0.5, 'the search field is whole, above the table: ' + q0.bottom + ' / ' + scroll.top);
  byTest('print-start').scrollIntoView({block: 'nearest'}); await settle();
  const start = byTest('print-start').getBoundingClientRect(), now = detail.getBoundingClientRect();
  assert(grows ? start.top >= 0 && start.bottom <= innerHeight + 0.5 : start.top >= now.top - 0.5 && start.bottom <= now.bottom + 0.5, 'Start printing can be reached by scrolling');
`, { size: [width, height] });
}

test('files: delete and select are off while the printer is away, pointing at the page banner', `
  await ready(VIEW());
  await tab('files');
  await reply(last('cmd', 'files'), {files: [{name: 'a.gcode', size: 1, timestamp: 1700000000}]});
  await check('a.gcode');
  await post({type: 'offline', error: 'mqtt lost'});
  const del = btn('Delete', filesBar());
  assert(del.disabled, 'Delete off');
  eq(del.getAttribute('aria-describedby'), 'kc-why', 'for the page’s one reason');
  assert(text(q('#kc-why')).includes('is offline'), 'which is on this tab too: ' + text(q('#kc-why')));
  fileRow('a.gcode').focus();
  await press('Delete');
  assert(!dialogOpen(), 'the Delete key asks nothing either');
  assert(byTest('print-start').disabled, 'and no print can start');
`);

test('files: a list error says so in place of the table and can be retried', `
  await ready(VIEW());
  await tab('files');
  await fail(last('cmd', 'files'), 'printer timed out');
  const area = () => q('[data-view="files"] .oui-files-scroll');
  assert(text(area()).includes('Couldn’t read the file list') && text(area()).includes('printer timed out'), 'error shown: ' + text(area()));
  assert(q('[role=alert]', area()), 'announced');
  eq(fileNames(), [], 'not shown as an empty list');
  assert(!text(area()).includes('No files on the printer'), 'a failed read is not "no files"');
  await click(btn('Try again', area()));
  eq(cmds('files').length, 2, 'retry');
  await reply(last('cmd', 'files'), {files: [{name: 'a.gcode', size: 1, timestamp: 1700000000}]});
  eq(fileNames(), ['a.gcode'], 'the list once it is read');
`);

// ------------------------------------------------------------------ time-lapses (Files tab)
test('time-lapses: a second list in the browser; each video shows its print, date, length and size; an empty one is marked; no download', `
  await openVideos();
  eq(qa('[data-list]').map(b => b.dataset.list), ['local', 'videos'], 'a second list beside the print files');
  eq([text(q('[data-list="videos"]')), q('[data-list="videos"]').getAttribute('aria-pressed'), q('[data-list="local"]').getAttribute('aria-pressed')], ['Time-lapses', 'true', 'false'], 'named, and open');
  eq(q('[data-test="files-lists"]').getAttribute('role'), 'group', 'the switch is one group');
  eq(filesCount(), '2 videos', 'count');
  eq(fileNames(), ['benchy-20261116215053_8.mp4', CUBE], 'newest first');
  const cells = qa('td', videoRow('benchy-20261116215053_8.mp4')).map(text);
  assert(cells[1].includes('benchy') && !cells[1].includes('.mp4') && !cells[1].includes('20261116') && cells[1].includes('1:23'), 'listed by its print, not the printer’s file name, with its length: ' + cells[1]);
  eq(cells[2], '4.1 MB', 'size');
  assert(/\\d/.test(cells[3]), 'date: ' + cells[3]);
  eq(qa('[data-view="files"] thead th').map(text).slice(1), ['Name', 'Size', 'Recorded'], 'columns');
  const empty = videoRow(CUBE);
  assert(text(empty).includes('Empty') && !text(videoRow('benchy-20261116215053_8.mp4')).includes('Empty'), 'only the empty one is marked');
  eq(qa('td', empty).map(text)[2], 'Empty', 'in place of a size of nothing');
  await click(empty);
  const detail = text(q('[data-view="files"] .oui-files-detail'));
  assert(detail.includes('cube') && detail.includes('Nothing was recorded'), 'its print, and why it is empty: ' + detail);
  assert(!byTest('print-panel'), 'a video is not printed');
  await tick(empty);
  assert(btn('Delete', filesBar()) && !btn('Delete', filesBar()).disabled, 'an empty one can be deleted');
  eq(qa('[data-view="files"] .oui-files-list img, [data-view="files"] .oui-files-detail img').length, 0, 'no cover picture is fetched');
  await click(q('[data-list="local"]'));
  await reply(last('cmd', 'files'), {files: [{name: 'a.gcode', size: 1, timestamp: 1700000000}]});
  eq([filesCount(), q('[data-list="local"]').getAttribute('aria-pressed')], ['1 file', 'true'], 'back to the print files, read again, with nothing selected');
  assert(text(byTest('videos-note')).includes('can’t be downloaded'), 'says why there is no download: ' + text(byTest('videos-note')));
  assert(!qa('button, a', q('[data-view="files"]')).some(b => /download/i.test(text(b))), 'no download control');
`);

test('time-lapses: delete asks first, sends each file name, refreshes the list and keeps the focus', `
  await openVideos();
  await tick(videoRow(CUBE));
  btn('Delete', filesBar()).focus();
  await click(btn('Delete', filesBar()));
  assert(dialogOpen() && dialogText().includes('Delete 1 time-lapse?') && dialogText().includes('cube') && !dialogText().includes('.mp4'), 'asks, naming the video by its print: ' + dialogText());
  eq(text(q('[data-dlg="confirm"]')), 'Delete', 'the action is named');
  assert(q('[data-dlg="confirm"]').classList.contains('oui-btn-danger'), 'destructive action is red');
  await until(() => document.activeElement === q('[data-dlg="cancel"]'), 'focus starts on the way back');
  await answer('cancel');
  eq(cmds('video_delete'), [], 'going back deletes nothing');
  await click(btn('Delete', filesBar())); await answer('confirm');
  eq(cmds('video_delete').map(m => m.args), [{name: CUBE}], 'video_delete with the file name');
  eq(cmds('videos').length, 1, 'the list waits for the delete');
  await reply(last('cmd', 'video_delete'), {deleted: CUBE});
  await until(() => cmds('videos').length === 2, 'list asked again');
  await reply(last('cmd', 'videos'), {videos: VIDEOS().slice(0, 1)});
  eq(fileNames(), ['benchy-20261116215053_8.mp4'], 'the deleted video is gone');
  eq(filesCount(), '1 video', 'count follows');
  assert(toasts().includes('Time-lapse deleted.'), 'says it is deleted: ' + toasts());
  await until(focusInList, 'the keyboard stays in the list, not lost');
  eq(cmds('file_delete'), [], 'never the file command');
`);

for (const switching of [true, false]) test('time-lapses: switch during deletion, connecting = ' + switching, `
  const V = (n, t) => ({filename: n + '.mp4', name: n, created: t, duration: 60, size: 1000, empty: false});
  await openVideos([V('a', 3), V('b', 2)]);
  await click(q('.oui-files-table thead input'));
  await click(btn('Delete', filesBar())); await answer('confirm');
  await until(() => cmds('video_delete').length === 1, 'first sent');
  const first = last('cmd', 'video_delete');
  await post({type: 'selection_changed'});
  if (!${switching}) {
    await reply(last('hello'), {address: '192.0.2.28', printer: 'Different printer', generation: 2});
    await post({type: 'status', data: VIEW({printer_name: 'Different printer'})});
  }
  await reply(first, {deleted: 'a.mp4'});
  await until(() => toasts().includes('1 of 2'), 'count of skipped deletions');
  eq(cmds('video_delete').map(m => [m.args.name, m.gen]), [['a.mp4', 1]], 'second deletion never sent');
`);
test('time-lapses: several are deleted one message each, in turn, behind one question; a failure says how many are left', `
  const V = (n, t) => ({filename: n + '.mp4', name: n, created: t, duration: 60, size: 1000, empty: false});
  await openVideos([V('a', 3), V('b', 2), V('c', 1)]);
  await click(q('.oui-files-table thead input'));
  eq(filesCount(), '3 selected', 'all three');
  await click(btn('Delete', filesBar()));
  assert(dialogText().includes('Delete 3 time-lapses?'), 'asks once for the three: ' + dialogText());
  await answer('confirm');
  await until(() => cmds('video_delete').length === 1, 'the first is sent');
  eq(cmds('video_delete').map(m => m.args), [{name: 'a.mp4'}], 'one video per message');
  assert(btn('Delete', filesBar()).disabled, 'no second delete while this one runs');
  await reply(last('cmd', 'video_delete'), {deleted: 'a.mp4'});
  await until(() => cmds('video_delete').length === 2, 'then the second');
  await fail(last('cmd', 'video_delete'), 'the printer refused the delete (code 10110): busy');
  await until(() => cmds('video_delete').length === 3, 'the third still goes');
  eq(cmds('videos').length, 1, 'the list waits for the last one');
  await reply(last('cmd', 'video_delete'), {deleted: 'c.mp4'});
  await until(() => cmds('videos').length === 2, 'the list is read once, at the end');
  await reply(last('cmd', 'videos'), {videos: [V('b', 2)]});
  assert(alerts().includes('Delete time-lapse failed') && alerts().includes('1 of 3 could not be deleted') && alerts().includes('10110'), 'says how many failed, and why: ' + alerts());
  assert(!toasts().includes('deleted.'), 'a partial delete is not reported as done: ' + toasts());
  eq(fileNames(), ['b.mp4'], 'what is left on the printer');
  eq(filesCount(), '1 selected', 'the one that could not be deleted is still selected, to try again');
  // all of them going is one line
  await click(btn('Delete', filesBar())); await answer('confirm');
  await reply(last('cmd', 'video_delete'), {deleted: 'b.mp4'});
  await until(() => cmds('videos').length === 3, 'read again');
  await reply(last('cmd', 'videos'), {videos: []});
  assert(toasts().includes('Time-lapse deleted.'), 'done: ' + toasts());
`);

test('time-lapses: the focus is kept when the printer answers before the dialog has closed', `
  await openVideos();
  await tick(videoRow(CUBE));
  btn('Delete', filesBar()).focus();
  await click(btn('Delete', filesBar()));
  await until(dialogOpen, 'dialog');
  q('[data-dlg="confirm"]').click();   // no waiting for the dialog to leave: both answers arrive while it closes
  await until(() => last('cmd', 'video_delete'), 'delete sent');
  __t.handler({type: 'reply', id: last('cmd', 'video_delete').id, result: {deleted: CUBE}});
  await until(() => cmds('videos').length === 2, 'list asked again');
  __t.handler({type: 'reply', id: last('cmd', 'videos').id, result: {videos: VIDEOS().slice(0, 1)}});
  await until(() => !videoRow(CUBE) && !dialogOpen(), 'row gone and dialog closed');
  await until(focusInList, 'the keyboard is in the list, not lost');
`);

test('time-lapses: empty list, a list error with retry, and a refused delete reads the list again', `
  await openVideos([]);
  const area = () => q('[data-view="files"] .oui-files-scroll');
  assert(text(area()).includes('No time-lapses on the printer'), 'empty state: ' + text(area()));
  eq(filesCount(), '0 videos', 'none');
  await click(byTest('refresh'));
  eq(cmds('videos').length, 2, 'refresh asks again');
  eq(cmds('files').length, 1, 'only for the list that is open');
  await fail(last('cmd', 'videos'), 'the printer did not answer the time-lapse list');
  assert(text(area()).includes('Couldn’t read the time-lapses') && text(area()).includes('did not answer the time-lapse list'), 'error shown: ' + text(area()));
  assert(q('[role=alert]', area()), 'announced');
  await click(btn('Try again', area()));
  eq(cmds('videos').length, 3, 'retry');
  await reply(last('cmd', 'videos'), {videos: VIDEOS()});
  await tick(videoRow(CUBE));
  await click(btn('Delete', filesBar())); await answer('confirm');
  await fail(last('cmd', 'video_delete'), 'the printer refused the delete (code 10110): busy');
  assert(alerts().includes('Delete time-lapse failed') && alerts().includes('10110'), 'the reason stays on screen: ' + alerts());
  await until(() => cmds('videos').length === 4, 'the list is read again: it shows what is on the printer');
  await reply(last('cmd', 'videos'), {videos: VIDEOS()});
  assert(videoRow(CUBE), 'the video stays and can be tried again');
  assert(!toasts().includes('Time-lapse deleted.'), 'not reported as deleted');
`);

test('time-lapses: offered only for a connected printer, also while it prints', `
  await until(() => last('hello'), 'hello sent');
  await tab('files');
  assert(!q('[data-list]'), 'no list to switch to before the printer answered');
  eq([cmds('videos'), cmds('files')], [[], []], 'nothing asked without a printer');
  await ready(PRINTING(), 4);
  await until(() => last('cmd', 'files'), 'the open list is read once connected');
  await click(q('[data-list="videos"]'));
  await until(() => last('cmd', 'videos'), 'asked when its list is opened');
  eq(last('cmd', 'videos').gen, 4, 'for this printer');
  await reply(last('cmd', 'videos'), {videos: VIDEOS()});
  await tick(videoRow(CUBE));
  assert(!btn('Delete', filesBar()).disabled && !byTest('refresh').disabled, 'usable during a print');
  await click(btn('Delete', filesBar())); await answer('confirm');
  eq(cmds('video_delete').map(m => [m.args, m.gen]), [[{name: CUBE}, 4]], 'delete during a print, for this printer');
  await post({type: 'selection_changed'});
  assert(!q('[data-list="videos"]'), 'gone with the printer');
`);

test('pt-BR: the files browser and its time-lapses are translated', `
  await openVideos();
  eq(filesCount(), '2 vídeos', 'count');
  eq(qa('[data-view="files"] thead th').map(text).slice(1), ['Nome', 'Tamanho', 'Gravado'], 'columns');
  eq(qa('[data-list]').map(text), ['Arquivos de impressão', 'Time-lapses'], 'the two lists');
  eq(q('[data-test="files-lists"]').getAttribute('aria-label'), 'Na impressora', 'the switch is named');
  assert(text(videoRow(CUBE)).includes('Vazio'), 'empty: ' + text(videoRow(CUBE)));
  assert(text(byTest('videos-note')).includes('Ainda não é possível baixar'), 'note: ' + text(byTest('videos-note')));
  await click(videoRow(CUBE));
  assert(text(q('[data-view="files"] .oui-files-detail')).includes('Nada foi gravado'), 'why it is empty: ' + text(q('[data-view="files"] .oui-files-detail')));
  await tick(videoRow(CUBE));
  eq(filesCount(), '1 selecionado', 'selection');
  await click(btn('Excluir', filesBar()));
  assert(dialogText().includes('Excluir 1 time-lapse?') && dialogText().includes('não pode ser desfeita') && !dialogText().includes('Eles'), 'dialog: ' + dialogText());
  eq([text(q('[data-dlg="cancel"]')), text(q('[data-dlg="confirm"]'))], ['Cancelar', 'Excluir'], 'both answers named');
  await answer('cancel');
  await click(btn('Limpar', filesBar()));
  eq(text(q('[data-view="files"] .oui-files-detail')), 'Nenhum arquivo selecionado', 'nothing selected');
`, { lang: 'pt-BR' });

test('files: the print panel shows what the file needs and which slot prints each filament', `
  await openDetails(DETAILS());
  const info = text(q('[data-view="files"] .oui-files-detail'));
  for (const want of ['benchy.gcode', '4.2 MB', '7 h 10 min', '1,875', '103 g', '0.16 mm', 'Temperatures205 °C nozzle · 60 °C bed', 'Nozzle size0.4 mm']) assert(info.includes(want), want + ' in ' + info);
  eq(qa('[data-mat]').length, 2, 'one row per filament');
  assert(text(q('[data-mat="0"]')).includes('Spool holder · Slot 1') && text(q('[data-mat="0"]')).includes('PETG'), 'slot of filament 1: ' + text(q('[data-mat="0"]')));
  assert(text(byTest('mat-warn')).includes('ACE 1 · Slot 2') && text(byTest('mat-warn')).includes('ABS'), 'mismatch named: ' + text(byTest('mat-warn')));
  assert(!byTest('model-warn'), 'sliced for a Kobra X: no model warning');
  await click(byTest('print-start'));
  assert(dialogOpen() && dialogText().includes('ABS'), 'the confirmation repeats the mismatch: ' + dialogText());
  await no();
  eq(cmds('file_print'), [], 'nothing printed');
`);

test('files: the slot picker maps each filament to a slot and Start printing sends the choice', `
  const chip = f => q('[data-test="slot-pick"] [data-test="slot-' + f + '"]');
  async function choose(f, tray) { chip(f).click(); await until(() => q('[data-oui-overlay=popover] [role=radio]') && settled(q('[data-oui-overlay=popover]')), 'picker open'); await settle();
    q('[data-oui-overlay=popover] [data-tray="' + tray + '"]').click(); await until(() => !q('[data-oui-overlay=popover]'), 'picker closed'); await settle(); }
  await openDetails(DETAILS({pick: PICK()}));
  eq(qa('[data-test="slot-pick"] [data-mat]').length, 2, 'one picker row per filament');
  assert(!byTest('mat-warn'), 'the pickers replace the read-only rows');
  assert(text(chip(4)).includes('PLA') && text(chip(4)).includes('ACE 1 · Slot 2'), 'filament 5 starts where the print maps it: ' + text(chip(4)));
  assert(text(byTest('pick-issues')).includes('ACE 1 · Slot 2') && text(byTest('pick-issues')).includes('ABS'), 'the other material is named: ' + text(byTest('pick-issues')));
  assert(!byTest('print-start').disabled, 'untouched: prints as before (the loaded slots)');
  await click(byTest('print-start'));
  assert(dialogText().includes('ABS'), 'the confirmation repeats the mismatch: ' + dialogText());
  await no();
  await choose(0, 0);   // a choice: every filament's slot is now sent, so the ABS slot blocks
  assert(byTest('print-start').disabled && byTest('pick-blocked'), 'another material blocks once slots are chosen');
  chip(4).click(); await until(() => q('[data-oui-overlay=popover] [role=radio]'), 'picker open');
  eq(q('[data-oui-overlay=popover] [data-tray="1"]').getAttribute('aria-disabled'), 'true', 'a slot of another material cannot be picked');
  eq(q('[data-oui-overlay=popover] [data-tray="3"]').getAttribute('aria-disabled'), 'true', 'nor an empty slot');
  q('[data-oui-overlay=popover] [data-tray="2"]').click(); await until(() => !q('[data-oui-overlay=popover]'), 'picker closed'); await settle();
  assert(!byTest('pick-issues') && !byTest('pick-blocked') && !byTest('print-start').disabled, 'a clean choice: no issue, printable');
  await click(byTest('print-start'));
  assert(!dialogText().includes('ABS'), 'no mismatch left: ' + dialogText());
  await yes();
  const args = last('cmd', 'file_print').args;
  eq([args.name, args.trays, args.filaments.map(f => f.type)], ['benchy.gcode', [0, -1, -1, -1, 2], ['PETG', '', '', '', 'PLA']], 'the chosen slots sent');
`);

test('files: another printer answering reads the file details again, for that printer', `
  await openDetails(DETAILS({pick: PICK()}));
  const first = last('cmd', 'file_details').gen;
  await post({type: 'selection_changed'});   // the printer in use changed: its slots are other slots
  await until(() => sent().filter(m => m.type === 'hello').length === 2, 'hello again');
  await reply(last('hello'), {address: '192.0.2.60', printer: 'Other Kobra', generation: 7});
  await post({type: 'status', data: VIEW()});
  if (last('cmd', 'files').gen === 7) await reply(last('cmd', 'files'), {files: [{name: 'benchy.gcode', size: 4200000, timestamp: 1700000000}]});
  await until(() => fileRow('benchy.gcode'), 'the new printer listed a file with that name');
  assert(fileRow('benchy.gcode').getAttribute('aria-selected') !== 'true', 'the new file is not selected');
  await click(fileRow('benchy.gcode'));
  await until(() => last('cmd', 'file_details').gen === 7, 'details asked of the new printer');
  assert(first !== 7, 'first asked of the earlier printer');
  eq(cmds('file_details').filter(m => m.gen == null).length, 0, 'never asked with no printer');
  assert(!byTest('slot-pick'), 'no picker until the new printer answers');
  await reply(last('cmd', 'file_details'), DETAILS({pick: PICK({trays: {0: 0, 4: 2}})}));
  await until(() => byTest('slot-pick'), 'picker for the new printer');
  assert(text(q('[data-test="slot-pick"] [data-test="slot-4"]')).includes('ACE 1 · Slot 3'), 'its own starting slot');
`);

test('files: through Rinkhals the slot picker says why it is not offered', `
  await ready(VIEW({transport: 'rinkhals', lan_mode: true}));
  await tab('files');
  await reply(last('cmd', 'files'), {files: [{name: 'benchy.gcode', size: 4200000, timestamp: 1700000000}]});
  await click(fileRow('benchy.gcode'));
  await reply(last('cmd', 'file_details'), {name: 'benchy.gcode', thumbnail: PNG, pick: null});
  await until(() => byTest('pick-rinkhals'), 'reason shown');
  assert(text(byTest('pick-rinkhals')).includes('Rinkhals') && !byTest('slot-pick'), 'no picker: ' + text(byTest('pick-rinkhals')));
  assert(!q('[data-list="videos"]'), 'no unsupported time-lapses');
  assert(byTest('print-options').disabled && text(byTest('print-options')).includes('Rinkhals'), 'options disabled with reason');
  assert(!qa('[data-test="print-options"] input').some(i => i.checked), 'unsupported options off');
  await click(byTest('print-start')); await yes();
  const args = last('cmd', 'file_print').args;
  assert(!args.auto_leveling && !args.vibration_compensation && !args.flow_calibration && !args.timelapse, 'no unsupported options sent');
`);

test('files: a file sliced for another printer or with no loaded slot is flagged', `
  await openDetails(DETAILS({info: {...DETAILS().info, printer_model: 'Anycubic Kobra 3', model_ok: false},
    materials: [{paint_index: 7, material: 'PLA', colour: '#E10600', grams: 5, slot: null, slot_type: '', slot_colour: '', check: 'missing'}]}));
  assert(text(byTest('model-warn')).includes('Anycubic Kobra 3'), 'model named: ' + text(byTest('model-warn')));
  assert(text(byTest('mat-warn')).includes('Filament 8'), 'missing slot named: ' + text(byTest('mat-warn')));
`);

test('files: details without the new fields still show the panel', `
  await openDetails({name: 'benchy.gcode', thumbnail: PNG});
  eq(qa('[data-mat]').length, 0, 'no material rows');
  assert(!byTest('mat-warn') && !byTest('model-warn'), 'no warnings');
  await click(byTest('print-start'));
  assert(dialogOpen() && !dialogText().includes('Not as sliced'), 'plain confirmation');
  await no();
`);

test('files: fuzzy search, best match first; a grid of pictures, kept for next time; the menu only deletes', `
  await ready(VIEW());
  await tab('files');
  const names = ['my_bench_2.gcode', 'xbenchx.gcode', 'benchy_PLA.gcode', 'Bench.gcode', 'clip.gcode'];
  await reply(last('cmd', 'files'), {files: names.map((name, i) => ({name, size: 1000, timestamp: 1700000000 - i}))});
  await type(byTest('files-q'), 'bench');
  await until(() => fileNames().length === 4, 'filtered');
  eq(fileNames(), ['Bench.gcode', 'benchy_PLA.gcode', 'my_bench_2.gcode', 'xbenchx.gcode'], 'exact, prefix, word start, inside a word');
  eq(text(q('[data-view="files"] .oui-files-hit')), 'Bench', 'the match is marked');
  await type(byTest('files-q'), 'bnch pla');
  await until(() => fileNames().length === 1);
  eq(fileNames(), ['benchy_PLA.gcode'], 'letters in order, separators skipped, any case');
  await type(byTest('files-q'), '');
  await until(() => fileNames().length === 5, 'cleared');
  // The grid: the same files as cards, the choice kept for the plugin.
  await click(q('[data-view="files"] [data-files-view="grid"]'));
  eq([qa('[data-view="files"] .oui-files-card[data-file]').length, !!q('[data-view="files"] .oui-files-table')], [5, false], 'cards instead of the table');
  eq(localStorage.getItem('oui-files-view:' + location.pathname + ':kobracontrol'), 'grid', 'kept');
  await click(fileRow('clip.gcode'));
  eq(fileRow('clip.gcode').getAttribute('aria-current'), 'true', 'a card is looked at like a row');
  // The context menu: the Kobra X can only delete, so that is all it offers.
  fileRow('clip.gcode').dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true, clientX: 10, clientY: 10}));
  await until(() => q('.oui-menu'), 'a menu');
  eq(qa('.oui-menu [role=menuitem]').map(text), ['Delete'], 'only Delete');
  await click(q('.oui-menu [role=menuitem]'));
  await answer('confirm');
  eq(last('cmd', 'file_delete').args, {names: ['clip.gcode']}, 'deletes after asking');
  await click(q('[data-view="files"] [data-files-view="list"]'));
`);

test('files: right-click on the empty list and on a time-lapse: only what the Kobra X can do', `
  await openVideos();
  const menuAt = (el, x, y) => el.dispatchEvent(new MouseEvent('contextmenu', {bubbles: true, cancelable: true, clientX: x, clientY: y}));
  const items = () => qa('.oui-menu [role=menuitem]').map(text);
  menuAt(videoRow(CUBE), 20, 20);
  await until(() => q('.oui-menu'), 'a time-lapse’s menu');
  eq(items(), ['Delete'], 'a time-lapse can only be deleted (the Kobra X does not give the file)');
  await press('Escape');
  await click(q('[data-list="local"]'));
  await until(() => last('cmd', 'files'));
  await reply(last('cmd', 'files'), {files: [{name: 'a.gcode', size: 1, timestamp: 1700000000}, {name: 'b.gcode', size: 1, timestamp: 1700000001}]});
  await until(() => fileNames().length === 2);
  const scroll = q('[data-view="files"] .oui-files-scroll'), r = scroll.getBoundingClientRect();
  menuAt(scroll, r.left + r.width / 2, r.bottom - 8);
  await until(() => q('.oui-menu'), 'a menu on the empty list');
  eq(items(), ['Select all files', 'Grid', 'Refresh'], 'no folders, so no New folder');
  await click(q('.oui-menu [data-menu="select-all"]'));
  eq(filesCount(), '2 selected', 'Select all');
  const asked = cmds('files').length;
  menuAt(scroll, r.left + r.width / 2, r.bottom - 8);
  await until(() => q('.oui-menu'));
  await click(q('.oui-menu [data-menu="refresh"]'));
  await until(() => cmds('files').length > asked, 'Refresh reads the list again');
  await reply(last('cmd', 'files'), {files: []});
`);

test('files: an empty list says 0 files (Portuguese puts 0 in the plural rule "one")', `
  await ready(VIEW());
  await tab('files');
  await reply(last('cmd', 'files'), {files: []});
  await until(() => filesCount());
  eq(filesCount(), '0 arquivos', 'not "1 arquivo"');
`, { lang: 'pt-BR' });

test('files: search and sort the list', `
  await ready(VIEW());
  await tab('files');
  await reply(last('cmd', 'files'), {files: [{name: 'benchy.gcode', size: 4200000, timestamp: 1700000000}, {name: 'cube.gcode', size: 900000, timestamp: 1699000000},
    {name: 'Arch.gcode', size: 9000000, timestamp: 1698000000}]});
  const names = fileNames;
  eq(names(), ['benchy.gcode', 'cube.gcode', 'Arch.gcode'], 'newest first by default');
  await type(byTest('files-q'), 'CU');
  await until(() => names().length === 1, 'filtered');
  eq(names(), ['cube.gcode'], 'search ignores case');
  eq(filesCount(), 'Showing 1 of 3 files', 'count');
  await type(byTest('files-q'), 'zzz');
  await until(() => !names().length, 'no match');
  assert(text(q('[data-view="files"] .oui-files-scroll')).includes('No file matches “zzz”'), 'says what found nothing: ' + text(q('[data-view="files"] .oui-files-scroll')));
  await type(byTest('files-q'), '');
  await until(() => names().length === 3, 'cleared');
  const head = label => btn(label, q('[data-view="files"] thead'));
  await click(head('Name'));
  eq(names(), ['Arch.gcode', 'benchy.gcode', 'cube.gcode'], 'by name');
  await click(head('Size'));
  eq(names(), ['Arch.gcode', 'benchy.gcode', 'cube.gcode'], 'largest first');
  await click(head('Added'));
  eq(names(), ['benchy.gcode', 'cube.gcode', 'Arch.gcode'], 'newest first');
  await click(head('Added'));
  eq(names(), ['Arch.gcode', 'cube.gcode', 'benchy.gcode'], 'oldest first');
`);

// Two programmatic clicks in one turn exercise the old dialog before Vue unmounts it.
// A real pointer cannot reach the storage switch through the modal mask.
for (const [from, to] of [['account', 'usb'], ['account', 'printer'], ['usb', 'printer'], ['printer', 'usb'],
  ['printer', 'account'], ['usb', 'account'], ['local', 'videos'], ['videos', 'local']]) {
  for (const count of [1, 2]) test(`files: a pending delete stays with its storage (${from} to ${to}, ${count})`, `
    const from = '${from}', to = '${to}', count = ${count};
    const button = p => q('[data-list="' + (p === 'account' ? 'local' : p) + '"]');
    const list = p => p === 'videos' ? 'videos' : 'files';
    const files = ['a.gcode', 'b.gcode'].slice(0, count).map((name, i) => ({name, size: 20, timestamp: 40 - i}));
    const videos = VIDEOS().slice(0, count);
    const data = p => p === 'videos' ? {videos} : {files: p === 'account' ? files.map(f => ({...f, cloud_ref: 'ref-' + f.name})) : files};
    const select = async p => {
      await reply(last('cmd', list(p)), data(p));
      for (const id of fileNames()) await check(id);
      await click(btn('Delete', filesBar()));
      await until(() => dialogOpen() && document.activeElement === q('[data-dlg="cancel"]'), 'safe focus');
      eq(qa('.oui-files-names li', dialogEl()).length, count, 'whole question');
      assert(!dialogText().includes('ref-'), 'no private reference in the question');
    };
    await ready(VIEW(['local', 'videos'].includes(from) ? {} : {transport: 'cloud'}), 7);
    await tab('files');
    if (from !== 'account' && from !== 'local') {
      await reply(last('cmd', 'files'), {files: []});
      await click(button(from));
    }
    await select(from);
    const old = q('[data-dlg="confirm"]'), reads = cmds(list(to)).length;
    button(to).click();
    old.click();
    await settle();
    eq([cmds('file_delete'), cmds('video_delete'), cmds('file_print')], [[], [], []], 'no write to either storage');
    assert(!dialogOpen() && !old.isConnected && !btn('Delete', filesBar()), 'question and selection withdrawn');
    eq(cmds(list(to)).length, reads + 1, 'only the new list is requested');
    assert(document.activeElement === button(to) && button(to).getAttribute('aria-pressed') === 'true', 'focus on the new switch');
    await select(to);
    old.click(); await settle();
    assert(dialogOpen() && !cmds('file_delete').length && !cmds('video_delete').length, 'old button cannot answer the new question');
    await answer('confirm');
    if (to === 'videos') {
      for (const [i, v] of videos.entries()) {
        eq(cmds('video_delete').length, i + 1, 'one video at a time');
        const m = last('cmd', 'video_delete');
        eq([m.gen, m.args], [7, {name: v.filename}], 'confirmed recording');
        await reply(m, {deleted: v.filename});
      }
      eq(cmds('file_delete'), [], 'no file delete');
    } else {
      const names = files.map(f => f.name);
      const args = to === 'account' ? {names, cloud_refs: Object.fromEntries(names.map(n => [n, 'ref-' + n]))}
        : to === 'local' ? {names} : {names, place: to};
      eq(cmds('file_delete').map(m => [m.gen, m.args]), [[7, args]], 'one freshly confirmed batch');
      eq(cmds('video_delete'), [], 'no video delete');
      await reply(last('cmd', 'file_delete'), {files: []});
    }
    await reply(last('cmd', list(to)), to === 'videos' ? {videos: []} : {files: []});
    await until(focusInList, 'list retains focus after the fresh deletion');
  `);
}

test('files: a same-turn round trip cannot revive a question or inherit cloud references', `
  await ready(VIEW({transport: 'cloud'})); await tab('files');
  const name = 'same.gcode';
  const listed = cloud_ref => reply(last('cmd', 'files'), {files: [{name, size: 7, timestamp: 12, cloud_ref}]});
  await listed('before'); await check(name); await click(btn('Delete', filesBar()));
  const old = q('[data-dlg="confirm"]');
  q('[data-list="usb"]').click(); q('[data-list="local"]').click(); old.click();
  await settle();
  eq(cmds('file_delete'), [], 'the original question expired');
  eq(cmds('files').map(m => m.args), [{}, {}], 'only the final storage is reloaded');
  await listed('after');
  assert(!dialogOpen() && !btn('Delete', filesBar()), 'new selection required');
  await check(name); await click(btn('Delete', filesBar())); await answer('confirm');
  eq(last('cmd', 'file_delete').args, {names: [name], cloud_refs: {[name]: 'after'}}, 'new question and new identity');
`);

for (const change of ['account', 'local', 'printer', 'tab']) test(`files: the host invalidates a pending delete synchronously (${change})`, `
  const change = '${change}', cloud = change === 'local';
  await ready(VIEW(cloud ? {transport: 'cloud'} : {})); await tab('files');
  const name = 'part.gcode';
  await reply(last('cmd', 'files'), {files: [{name, size: 7, timestamp: 9, ...(cloud ? {cloud_ref: 'from-account'} : {})}]});
  await check(name); await click(btn('Delete', filesBar()));
  await until(() => dialogOpen() && document.activeElement === q('[data-dlg="cancel"]'), 'focus in old question');
  const old = q('[data-dlg="confirm"]');
  if (change === 'printer') __t.handler({type: 'selection_changed'});
  else if (change === 'tab') __t.handler({type: 'show_tab', tab: 'dash'});
  else __t.handler({type: 'status', data: VIEW(cloud ? {} : {transport: 'cloud'})});
  old.click(); await settle();
  eq([cmds('file_delete'), cmds('video_delete')], [[], []], 'no command after a host change');
  assert(!old.isConnected && !dialogOpen(), 'old dialog gone');
  if (change === 'printer') assert(document.activeElement === q('[data-tab="files"]'), 'Files tab while connecting');
  else if (change !== 'tab') assert(document.activeElement === q('[data-list="local"]'), 'focused switch for the new transport');
`);

test('files: refresh cannot reduce a pending local delete to the remaining name', `
  await ready(VIEW()); await tab('files');
  const files = ['a.gcode', 'b.gcode'].map(name => ({name, size: 1, timestamp: 7}));
  await reply(last('cmd', 'files'), {files});
  await check('a.gcode'); await check('b.gcode'); await click(btn('Delete', filesBar()));
  const old = q('[data-dlg="confirm"]');
  await click(byTest('refresh'));
  await reply(last('cmd', 'files'), {files: files.slice(0, 1)});
  old.click(); await settle();
  eq(cmds('file_delete'), [], 'no reduced batch');
  await until(() => !dialogOpen(), 'old question dismissed after refresh', 3000);
  await click(btn('Delete', filesBar())); await answer('confirm');
  eq(last('cmd', 'file_delete').args, {names: ['a.gcode']}, 'a new question permits the remaining file');
`);

test('files: losing permission invalidates the delete before the next render', `
  await ready(VIEW()); await tab('files');
  await reply(last('cmd', 'files'), {files: [{name: 'a.gcode', size: 1, timestamp: 7}]});
  await check('a.gcode'); await click(btn('Delete', filesBar()));
  const confirm = q('[data-dlg="confirm"]');
  __t.handler({type: 'offline', error: 'connection lost'}); confirm.click();
  await settle();
  eq(cmds('file_delete'), [], 'permissions checked before the next render');
  eq(btn('Delete', filesBar()).getAttribute('aria-describedby'), 'kc-why', 'the disabled action explains why');
`);

for (const change of ['refresh', 'offline']) test(`time-lapses: recheck permission and list between messages (${change})`, `
  await openVideos();
  await click(q('.oui-files-table thead input'));
  await click(btn('Delete', filesBar())); await answer('confirm');
  const first = last('cmd', 'video_delete');
  if ('${change}' === 'refresh') {
    await click(byTest('refresh'));
    await reply(last('cmd', 'videos'), {videos: VIDEOS().slice(1)});
  } else await post({type: 'offline', error: 'connection lost'});
  await reply(first, {deleted: first.args.name});
  await until(() => toasts().includes('1 of 2') || cmds('video_delete').length > 1, 'result of the interrupted batch');
  eq(cmds('video_delete').map(m => m.args.name), [VIDEOS()[0].filename], 'no second delete');
  assert(toasts().includes('1 of 2'), 'the skipped recording is reported');
`);

test('time-lapses: the question distinguishes equal print titles even when filtered or recorded in one minute', `
  const clips = VIDEOS().map((v, i) => ({...v, name: 'Cubo', filename: 'take-' + i + '.mp4', created: 1700000100 - i * 60}));
  await openVideos(clips);
  const labels = clips.map(v => text(q('.oui-files-name .oui-truncate', videoRow(v.filename))));
  assert(labels[0] !== labels[1] && labels.every(name => name.includes('Cubo')), 'distinguishable names in the list');
  for (const [i, v] of clips.entries()) {
    assert(q('input', videoRow(v.filename)).getAttribute('aria-label').includes(labels[i]), 'same accessible name');
    await check(v.filename);
  }
  await click(btn('Delete', filesBar()));
  eq(qa('.oui-files-names li', dialogEl()).map(text), labels, 'both recordings identified');
  await answer('cancel'); await click(btn('Clear', filesBar()));
  await type(byTest('files-q'), 'take-1.mp4');
  eq(fileNames(), ['take-1.mp4'], 'search by physical name');
  await check('take-1.mp4'); await click(btn('Delete', filesBar()));
  eq(text(q('.oui-files-names li', dialogEl())), labels[1], 'filter does not hide the disambiguation');
  await answer('confirm');
  eq(cmds('video_delete').map(m => m.args), [{name: 'take-1.mp4'}], 'only the confirmed recording');
  await reply(last('cmd', 'video_delete'), {deleted: 'take-1.mp4'});
  await reply(last('cmd', 'videos'), {videos: clips.map(v => ({...v, created: clips[0].created}))});
  await type(byTest('files-q'), ''); await click(q('.oui-files-table thead input'));
  await click(btn('Delete', filesBar()));
  const names = qa('.oui-files-names li', dialogEl()).map(text);
  assert(clips.every((v, i) => names[i].includes(v.filename)), 'file names break a tie in the displayed dates');
  await answer('cancel');
  eq(cmds('video_delete').length, 1, 'no extra deletion');
`);

test('status: a running print says when it will finish', `
  const at = Math.floor(Date.now() / 1000);
  await ready(PRINTING({updated_at: at, remaining_s: 7000}));
  const want = new Intl.DateTimeFormat('en', {timeStyle: 'short'}).format(new Date((at + 7000) * 1000));
  assert(text(byTest('eta')).includes(want), 'finish time ' + want + ' in ' + text(byTest('eta')));
  await post({type: 'status', data: PRINTING({updated_at: at, remaining_s: 0})});
  assert(!byTest('eta'), 'no remaining time: no finish time');
  await post({type: 'status', data: PRINTING({updated_at: at, remaining_s: 7000, preparing: true, kobra_state: 'nozzle_heating'})});
  assert(!byTest('eta'), 'preparing: the printer reports no real remaining time yet');
`);

test('tls: a changed printer certificate is shown, the fingerprint is in Settings', `
  await ready(VIEW({tls: {fingerprint: 'ab'.repeat(32), changed_from: ''}}));
  assert(!byTest('tls-changed'), 'same certificate: no warning');
  await post({type: 'status', data: VIEW({tls: {fingerprint: 'ab'.repeat(32), changed_from: 'cd'.repeat(32)}})});
  await until(() => byTest('tls-changed'), 'warning');
  assert(text(byTest('tls-changed')).includes('certificate changed') && text(byTest('tls-changed')).includes('Bench Kobra'), 'warning: ' + text(byTest('tls-changed')));
  await tab('settings');
  assert(text(byTest('tls-fp')).includes('AB:AB:AB'), 'fingerprint: ' + text(byTest('tls-fp')));
  assert(text(byTest('tls-fp')).includes('CD:CD:CD'), 'previous fingerprint: ' + text(byTest('tls-fp')));
  assert(byTest('tls-changed'), 'the warning stays on every tab');
`);

// ------------------------------------------------------------------ notices
test('toasts: a command result appears bottom-right with a Close button and goes away when closed', `
  await ready(PRINTING());
  await click(q('[data-test="pause"]'));
  await fail(last('cmd', 'pause'), 'printer refused the pause');
  const t = q('.oui-toast[role=alert]');
  assert(t && toastText(t) === 'Pause failed: printer refused the pause', 'error toast: ' + toasts());
  eq(q('.oui-toasts').getAttribute('aria-label'), 'Notifications', 'the region is named');
  const r = t.getBoundingClientRect();
  assert(innerWidth - r.right < 40 && innerHeight - r.bottom < 40, 'bottom-right: ' + JSON.stringify(r));
  assert(!qa('[data-view="dash"] .oui-banner').length, 'not a banner under the app bar');
  const close = q('.oui-toast-close', t);
  eq(close.getAttribute('aria-label'), 'Close', 'close button named');
  await post({type: 'status', data: PRINTING()});
  assert(q('.oui-toast[role=alert]'), 'an error stays across status updates');
  await click(close);
  await until(() => !q('.oui-toast'), 'closed');
`);

test('banners: a closed banner stays closed while its condition lasts and comes back when it changes', `
  const tls = (fp, from) => VIEW({tls: {fingerprint: fp, changed_from: from}});
  await ready(tls('ab'.repeat(32), 'cd'.repeat(32)));
  await until(() => byTest('tls-changed'), 'warning');
  const close = q('.oui-banner-close', byTest('tls-changed'));
  eq(close.getAttribute('aria-label'), 'Close', 'close button named');
  await click(close);
  assert(!byTest('tls-changed'), 'closed');
  for (let i = 0; i < 3; i++) await post({type: 'status', data: tls('ab'.repeat(32), 'cd'.repeat(32))});
  await tab('files'); await tab('dash');
  assert(!byTest('tls-changed'), 'same certificate: stays closed across polls and re-renders');
  await post({type: 'status', data: tls('ef'.repeat(32), 'ab'.repeat(32))});
  await until(() => byTest('tls-changed'), 'another certificate: the warning is back');
`);

test('banners: the unconfirmed filament use banner can be closed and returns for another entry', `
  await ready(VIEW());
  await until(() => last('cmd', 'usage'));
  await reply(last('cmd', 'usage'), USAGE({unconfirmed: [ENTRY]}));
  await until(() => byTest('usage-banner'), 'banner');
  await click(q('.oui-banner-close', byTest('usage-banner')));
  assert(!byTest('usage-banner'), 'closed');
  for (const view of [USAGE({unconfirmed: [ENTRY]}), USAGE({unconfirmed: [ENTRY, {...ENTRY, id: 'def', file: 'gcodes/cube.gcode'}]})]) {
    const n = cmds('usage').length;
    await until(() => cmds('usage').length > n, 'the page polls the use again', 15000);   // every 10 s
    await reply(last('cmd', 'usage'), view);
    if (view.unconfirmed.length === 1) assert(!byTest('usage-banner'), 'same entry: stays closed');
  }
  await until(() => byTest('usage-banner'), 'another entry: the banner is back');
  assert(text(byTest('usage-banner')).includes('2 filament uses are not confirmed'), 'says both: ' + text(byTest('usage-banner')));
`);

test('banners: a closed banner stays closed when its condition blinks off for a poll and the same entries come back', `
  await ready(VIEW());
  await until(() => last('cmd', 'usage'));
  await reply(last('cmd', 'usage'), USAGE({unconfirmed: [ENTRY]}));
  await until(() => byTest('usage-banner'), 'banner');
  await click(q('.oui-banner-close', byTest('usage-banner')));
  assert(!byTest('usage-banner'), 'closed');
  for (const view of [USAGE(), USAGE({unconfirmed: [ENTRY]})]) {
    const n = cmds('usage').length;
    await until(() => cmds('usage').length > n, 'the page polls the use again', 15000);   // every 10 s
    await reply(last('cmd', 'usage'), view);
    if (!view.unconfirmed.length) assert(!byTest('usage-banner') && !byTest('usage-card')?.checkVisibility(), 'cleared: nothing shown');
  }
  await settle();
  assert(!byTest('usage-banner'), 'the same entry within a minute: still closed (core/dismissals.ts forgets it after a minute gone)');
`);

test('alerts: one line each, Details opens the rest, Close hides it for good; a printing printer adds none on the Dashboard', `
  const TLS = {tls: {fingerprint: 'ab'.repeat(32), changed_from: 'cd'.repeat(32)}};
  await ready(VIEW(TLS));
  const alert = () => byTest('tls-changed');
  await until(alert, 'an alert');
  const line = q('.oui-banner-body', alert());
  eq(getComputedStyle(line).whiteSpace, 'nowrap', 'one line');
  assert(alert().getBoundingClientRect().height <= 44, 'compact: ' + alert().getBoundingClientRect().height);
  const more = q('[data-test="banner-more"]', alert());
  assert(more, 'its text does not fit: Details is offered ' + line.scrollWidth + '/' + line.clientWidth + ' ' + text(alert()));
  eq(more.getAttribute('aria-expanded'), 'false', 'closed');
  await click(more);
  eq(getComputedStyle(q('.oui-banner-body', alert())).whiteSpace, 'normal', 'Details shows all of it');
  eq(q('[data-test="banner-more"]', alert()).getAttribute('aria-expanded'), 'true', 'and says so');
  assert(text(alert()).includes('another device on your network'), 'all of it: ' + text(alert()));
  await click(q('.oui-banner-close', alert()));
  assert(!alert(), 'one click closes it');
  const prep = kobra_state => VIEW({...TLS, state: 'printing', preparing: true, kobra_state, filename: 'x.gcode', can: {pause: false, resume: false, stop: true, move: false, heat: true, feed: false, print: false}});
  for (const phase of ['auto_leveling', 'nozzle_heating', 'ace_filament_feeding']) await post({type: 'status', data: prep(phase)});
  await post({type: 'status', data: PRINTING(TLS)});
  await settle();
  assert(!alert(), 'stays closed through the polls');
  eq(qa('[data-view="dash"] .oui-banner').length, 0, 'and a printing printer puts no banner over the dashboard');
  await tab('files');
  await until(() => byTest('busy-banner'), 'Files says what it can not do: it explains its one main button');
  assert(text(byTest('busy-banner')).includes('can’t start a print right now'), text(byTest('busy-banner')));
`);

// #91: WebView2 can deny the document its storage; then even reading window.sessionStorage throws a SecurityError.
const DENY_STORAGE = `for (const k of ['sessionStorage', 'localStorage']) Object.defineProperty(window, k, { configurable: true,
  get() { throw new DOMException('Access is denied for this document.', 'SecurityError'); } });`;
test('storage denied (WebView2): the page still mounts and alerts close', `
  let denied = false;
  try { void window.sessionStorage; } catch (e) { denied = e.name === 'SecurityError'; }
  assert(denied, 'the stub denies sessionStorage');
  const TLS = {tls: {fingerprint: 'ab'.repeat(32), changed_from: 'cd'.repeat(32)}};
  await ready(VIEW(TLS));
  assert(text(byTest('link')) === 'Connected', 'connected pill');
  await until(() => byTest('tls-changed'), 'an alert');
  await click(q('.oui-banner-close', byTest('tls-changed')));
  assert(!byTest('tls-changed'), 'closes: kept in memory');
  await post({type: 'status', data: VIEW({...TLS, fan_pct: 40})});
  await settle();
  assert(!byTest('tls-changed'), 'and stays closed on the next poll');
`, { init: DENY_STORAGE });

test('alerts: an error starts opened and closes with one click; another error shows again', `
  await until(() => last('hello'));
  await fail(last('hello'), 'printer not reachable at 192.0.2.50');
  const why = () => q('#kc-why');
  await until(why, 'the offline alert');
  assert('open' in why().dataset, 'an error starts opened: what is wrong is read without a click');
  await click(q('.oui-banner-close', why()));
  assert(!why(), 'closed');
  await post({type: 'offline', error: 'printer not reachable at 192.0.2.50'});
  await settle();
  assert(!why(), 'the same error on the next poll: still closed');
  await post({type: 'offline', error: 'mqtt lost'});
  await until(why, 'a different error shows again');
  assert(text(why()).includes('Mqtt lost'), text(why()));
`);

test('requirements: Check again also passes over every connection and permission, in the same list; fixes in plain words, Allow asks OrcaSlicer', `
  await ready(VIEW());
  await post(REQS());
  await tab('settings');
  await click(q('.oui-settings-link[data-section="needs-h"]'));
  const before = sent().filter(m => m.type === 'check_requirements').length;
  await click(byTest('req-check'));
  eq(sent().filter(m => m.type === 'check_requirements').length, before + 1, 'the requirements are read again first');
  await until(() => last('cmd', 'checkup'), 'the check runs in the plugin');
  await post(REQS());   // the plugin's answer to check_requirements
  assert(!byTest('target-banner')?.textContent.includes('Check again'), 'no waiting banner on the page for it');
  const R = (id, state, reason, detail, action) => ({id, state, reason: reason || '', detail: detail || '', action: action || ''});
  await reply(last('cmd', 'checkup'), [R('printer', 'pass', '', '192.168.1.50'), R('login', 'pass', '', 'Kobra X · 2.1.0'),
    R('certificate', 'pass', '', 'bundled'), R('printer_agents', 'off', 'not_seen'),
    R('spoolman', 'fail', 'denied', "can't reach Spoolman at http://box:7912 (audit permission required)", 'allow_spoolman'), R('cloud', 'off', 'off')]);
  await until(() => qa('[data-need]').length === 9, 'one row each, in the one list');
  eq(qa('[data-need]').map(r => r.dataset.need + ':' + r.dataset.state),
    ['printer:ok', 'login:ok', 'certificate:ok', 'printer_agents:optional', 'spoolman:attention', 'cloud:optional', 'ffmpeg:optional', 'anycubic_slicer:optional', 'spooler:ok'],
    'what was checked and what the plugin found, in one vocabulary');
  eq(qa('[data-test="requirements"] .oui-reqs').length, 1, 'not two lists');
  eq(text(byTest('check-summary')), 'Needs attention: 1', 'a summary');
  const row = id => q('[data-need="' + id + '"]');
  eq(text(q('.oui-status', row('cloud'))), 'Optional', 'not configured is not a failure');
  assert(text(row('printer')).includes('192.168.1.50') && text(row('login')).includes('Kobra X · 2.1.0'), 'what was found: ' + text(row('printer')));
  assert(!q('[data-test="check-fix"]', row('printer')), 'a pass needs no fix');
  assert(text(row('spoolman')).includes('Press Allow and answer Yes'), 'plain-English fix: ' + text(row('spoolman')));
  assert(text(row('printer_agents')).includes('Use printer agents instead of print hosts'), 'how: ' + text(row('printer_agents')));
  assert(!q('[data-test="check-allow"]', row('printer_agents')), 'no Allow where OrcaSlicer has no permission to give');
  await click(q('[data-test="check-allow"]', row('spoolman')));
  await until(() => last('allow_now'), 'OrcaSlicer is asked');
  eq(last('allow_now').what, 'spoolman', 'for Spoolman');
  const n = cmds('checkup').length;
  await reply(last('allow_now'), {allowed: true});
  await until(() => cmds('checkup').length > n, 'allowed: checked again');
  await post(REQS({printer_agents: {state: 'ok'}}));
  await reply(last('cmd', 'checkup'), [R('printer', 'pass'), R('spoolman', 'pass', '', 'http://box:7912')]);
  await until(() => text(byTest('check-summary')) === 'Everything works.', 'all pass: ' + text(byTest('check-summary')));
  await click(byTest('req-check'));
  await until(() => cmds('checkup').length > n + 1);
  await reply(last('cmd', 'checkup'), [R('printer', 'fail', 'denied', 'not allowed', 'allow_printer')]);
  await until(() => q('[data-need="printer"] [data-test="check-allow"]'));
  await click(q('[data-need="printer"] [data-test="check-allow"]'));
  await until(() => last('allow_now')?.what === 'printer', 'the printer too');
  await reply(last('allow_now'), {allowed: false});
  await until(() => q('.oui-toast'), 'refused: says so');
  assert(text(q('.oui-toast')).includes('OrcaSlicer did not allow it'), text(q('.oui-toast')));
`);

test('pt-BR: the new file, finish-time and certificate texts are translated', `
  const at = Math.floor(Date.now() / 1000);
  await ready(PRINTING({updated_at: at, remaining_s: 7000, tls: {fingerprint: 'ab'.repeat(32), changed_from: 'cd'.repeat(32)}}));
  assert(text(byTest('job-card')).includes('Termina') && byTest('eta'), 'eta: ' + text(byTest('job-card')));
  assert(text(byTest('tls-changed')).includes('certificado da impressora mudou'), 'tls: ' + text(byTest('tls-changed')));
  await post({type: 'status', data: VIEW()});
  await tab('files');
  await reply(last('cmd', 'files'), {files: [{name: 'benchy.gcode', size: 1, timestamp: 1700000000}, {name: 'cube.gcode', size: 1, timestamp: 1}]});
  await type(byTest('files-q'), 'cube');
  await until(() => qa('[data-file]').length === 1, 'filtered');
  eq(filesCount(), 'Mostrando 1 de 2 arquivos', 'count');
  await click(fileRow('cube.gcode'));
  await reply(last('cmd', 'file_details'), DETAILS({name: 'cube.gcode'}));
  await until(() => byTest('mat-warn'), 'details');
  assert(text(q('[data-view="files"] .oui-files-detail')).includes('Tempo estimado'), 'info: ' + text(q('[data-view="files"] .oui-files-detail')));
  assert(text(byTest('mat-warn')).includes('ABS'), 'mismatch: ' + text(byTest('mat-warn')));
`, { lang: 'pt-BR' });

// ------------------------------------------------------------------ settings
test('settings: what is typed waits for Save, a switch saves at once; unsaved is flagged; Saved only after the answer', `
  await ready(VIEW());
  await tab('settings');
  assert(q('#c-host').value === '' && q('#c-name').value === 'Bench Kobra' && q('#c-ffmpeg').value === '', 'filled from config');
  assert(!text(q('.sv')).includes('Unsaved'), 'clean at first');
  assert(byTest('save').disabled && byTest('discard').disabled, 'nothing to save: Save is off');
  await type(q('#c-host'), '192.168.1.60');
  await type(q('#c-ffmpeg'), '/opt/ffmpeg');
  assert(text(q('.sv')).includes('Unsaved changes') && !byTest('save').disabled, 'flagged, and Save is live');
  assert(text(q('.oui-settings-foot')).includes('Printer address') && text(q('.oui-settings-foot')).includes('ffmpeg path'), 'naming what is not saved: ' + text(q('.oui-settings-foot')));
  await click(q('input#c-vib'));
  const flip = last('save_settings');
  eq(flip.settings, {vibration_compensation: false}, 'a switch saves at once, alone: what is typed and not saved yet does not go with it');
  await post(CONFIG({settings: {...SETTINGS, vibration_compensation: false}}));
  await reply(flip, {});
  eq(q('#c-host').value, '192.168.1.60', 'a config message does not wipe what is being edited');
  eq(sent().filter(x => x.type === 'hello').length, 1, 'a switch does not reconnect the printer');
  await click(byTest('save'));
  const m = last('save_settings');
  eq(m.settings, {host: '192.168.1.60', ffmpeg_path: '/opt/ffmpeg'}, 'only the settings changed since the config (review r4 A4)');
  assert(!toasts().includes('Settings saved'), 'not saved before the answer');
  await reply(m, {});
  assert(toasts().includes('Settings saved'), 'saved after the answer');
  await until(() => sent().filter(x => x.type === 'hello').length === 2, 'reconnects with the new address');
`);

test('settings: printer drafts and guarded saves stay with the editor that owns them', `
  const list = [{id: 'a', name: 'Office', host: '192.0.2.11', cloud: '', camera_url: 'https://a.invalid/live'},
                {id: 'b', name: 'Desk', host: '192.0.2.12', cloud: '', camera_url: 'https://b.invalid/live'}];
  const config = (n, revision) => CONFIG({settings: {...SETTINGS, printers: list, active_printer: list[n].id,
    host: list[n].host, printer_name: list[n].name, camera_url: list[n].camera_url}, printer_guard: {id: list[n].id, revision}});
  await ready(VIEW()); await post(config(0, 'office1')); await tab('settings');
  await type(q('#c-host'), '192.0.2.30');
  await type(q('#c-name'), 'Study');
  await type(q('#c-cam-url'), 'https://study.invalid/live');
  await type(q('#c-ffmpeg'), '/opt/ffmpeg');
  await post(config(1, 'desk1'));
  eq([q('#c-host').value, q('#c-name').value, q('#c-cam-url').value], [list[1].host, 'Desk', list[1].camera_url], 'no Office draft on Desk');
  eq(q('#c-ffmpeg').value, '/opt/ffmpeg', 'global draft stays');
  await type(q('#c-name'), 'Corner');
  await post(config(0, 'office1'));
  eq([q('#c-host').value, q('#c-name').value, q('#c-cam-url').value], ['192.0.2.30', 'Study', 'https://study.invalid/live'], 'Office draft restored');
  await click(byTest('save'));
  const m = last('save_settings');
  eq(m.printer_guard, {id: 'a', revision: 'office1'}, 'save checks the displayed printer again');
  eq(m.settings, {host: '192.0.2.30', printer_name: 'Study', ffmpeg_path: '/opt/ffmpeg', camera_url: 'https://study.invalid/live'}, 'only this draft');
  await fail(m, 'The saved printer changed.');
  list[0].name = 'Library';
  await post(config(0, 'office2'));
  eq(q('#c-name').value, 'Study', 'failed edit stays visible');
  await click(byTest('save'));
  eq(last('save_settings').printer_guard, {id: 'a', revision: 'office1'}, 'newer config cannot silently rebase the old edit');
  await fail(last('save_settings'), 'The saved printer changed.');
  await click(byTest('discard'));
  eq(q('#c-name').value, 'Library', 'discard restores current settings');
  await post(config(1, 'desk1'));
  eq(q('#c-name').value, 'Corner', 'the separate Desk draft remains');
  await post(config(0, 'office2'));
  eq(q('#c-name').value, 'Library', 'discarded draft stays gone');
`);
test('settings: a failed save keeps the typed values and says why', `
  await ready(VIEW());
  await tab('settings');
  await type(q('#c-host'), '10.0.0.9');
  await click(byTest('save'));
  await fail(last('save_settings'), 'address is not valid');
  assert(alerts().includes('weren’t saved: address is not valid'), 'error stays: ' + alerts());
  eq(q('#c-host').value, '10.0.0.9', 'typed values stay');
`);

test('settings: a refused setting is named by its label in the page language and its field is marked (KBR-028)', `
  await ready(VIEW());
  await tab('settings');
  await type(q('#c-cam-url'), 'ftp://x');
  await click(byTest('save'));
  eq(last('save_settings').settings, {camera_url: 'ftp://x'}, 'sent');
  await fail(last('save_settings'), 'not a valid setting: camera_url; nothing was saved', {invalid: ['camera_url']});
  assert(alerts().includes('weren’t saved: check Camera stream URL'), 'the field by its label, never the key: ' + alerts());
  assert(!alerts().includes('camera_url'), 'no internal name');
  eq(q('#c-cam-url').getAttribute('aria-invalid'), 'true', 'the field is marked');
  assert(q('#c-cam-url').classList.contains('oui-invalid'), 'visibly');
  eq(q('#c-host').getAttribute('aria-invalid'), null, 'only that one');
  await type(q('#c-cam-url'), 'http://cam/s');
  await click(byTest('save'));
  await reply(last('save_settings'), {});
  eq(q('#c-cam-url').getAttribute('aria-invalid'), null, 'a save that goes through clears the mark');
`);
test('settings (de): a refused setting is named in German', `
  await ready(VIEW());
  await tab('settings');
  await type(q('#c-host'), '10.0.0.9');
  await click(byTest('save'));
  await fail(last('save_settings'), 'x', {invalid: ['host', 'web_port']});
  const want = ${JSON.stringify([de['settings.notSaved'].replace('{error}', de['settings.invalid'].split('{fields}')[0]), de['conn.host'], de['web.port']])};
  assert(want.every(w => alerts().includes(w)) && !/host|web_port/.test(alerts()), 'want ' + want.join(' … ') + ' in ' + alerts());
`, { lang: 'de' });
test('settings: a save that could not connect says so', `
  await ready(VIEW());
  await tab('settings');
  await type(q('#c-host'), '10.0.0.9');
  await click(byTest('save'));
  await reply(last('save_settings'), {connect_error: 'printer not reachable'});
  assert(alerts().includes('the printer didn’t connect: printer not reachable'), 'says so: ' + alerts());
`);

test('settings: certificate status and Find certificate', `
  await ready(VIEW());
  await tab('settings');
  eq(text(byTest('cert-status')), 'Certificate: built in.', 'the normal state');
  assert(text(q('#cert-h').closest('section')).includes('Anycubic Slicer Next is not needed'), 'no install needed');
  assert(!byTest('cert-advanced').open, 'reading the Anycubic install is an advanced, closed action');
  await post(CONFIG({certificate: {found: true, source: 'saved'}}));
  eq(text(byTest('cert-status')), 'Certificate: copied from your Anycubic Slicer Next install.', 'saved copy');
  await post(CONFIG({certificate: {found: false, source: ''}}));
  assert(text(byTest('cert-status')).includes('No certificate found yet'), 'missing: ' + text(byTest('cert-status')));
  await until(() => byTest('cert-advanced').open, 'a missing certificate is the one thing to do there: its part opens by itself');
  assert(q('.oui-settings-link[data-section="conn-h"][data-state="warn"]'), 'and its page is marked in the list');
  await type(q('#set-cert-path'), '/opt/anycubic');
  await click(byTest('find-cert'));
  eq(cmds('find_certificate').map(m => m.args), [{path: '/opt/anycubic'}], 'optional path');
`);

test('settings: switches save at once under the plugin names, one save at a time; a refused one goes back', `
  await ready(VIEW());
  await tab('settings');
  await click(byTest('cam-default'));
  const first = last('save_settings');
  eq(first.settings, {camera_enabled: true}, 'the switch alone, under its plugin name');
  await click(byTest('def-leveling'));
  await click(q('input#c-sm-usage'));
  eq(sent().filter(m => m.type === 'save_settings').length, 1, 'one save at a time');
  await post(CONFIG({settings: {...SETTINGS, camera_enabled: true}}));
  await reply(first, {});
  await until(() => sent().filter(m => m.type === 'save_settings').length === 2, 'the switches flipped meanwhile follow');
  eq(last('save_settings').settings, {auto_leveling: false, spoolman_report_usage: false}, 'together, and only they');
  assert(byTest('save').disabled && !text(q('.sv')).includes('Unsaved'), 'a switch leaves nothing for the save bar');
  await fail(last('save_settings'), 'disk full');
  assert(alerts().includes('weren’t saved: disk full'), 'a refused save says why: ' + alerts());
  assert(q('input#c-level').checked && q('input#c-sm-usage').checked && q('input#c-cam').checked, 'and the switches show what is saved');
  eq(sent().filter(m => m.type === 'save_settings').length, 2, 'without trying again by itself');
`);

test('settings: upload bridge is off by default; on, it shows its address, key, new key and OrcaSlicer steps', `
  await ready(VIEW());
  const BRIDGE = extra => ({enabled: true, running: true, port: 8765, host: '127.0.0.1', key: 'KEY-aaaaaaaaaaaaaaaaaaaaaa', error: '', ...extra});
  await post(CONFIG({bridge: BRIDGE({enabled: false, running: false})}));
  await tab('settings');
  await click(q('.oui-settings-link[data-section="bridge-h"]'));
  eq(q('input#c-bridge').checked, false, 'off by default');
  eq(text(byTest('bridge-chip')), 'Off', 'chip');
  assert(!byTest('bridge-key') && !byTest('bridge-address') && !byTest('bridge-steps'), 'off: no empty key to copy, no steps to follow');
  await click(q('input#c-bridge'));
  const m = last('save_settings');
  eq(m.settings, {bridge_enabled: true}, 'the switch saves at once');
  await post(CONFIG({settings: {...SETTINGS, bridge_enabled: true}, bridge: BRIDGE()}));
  await reply(m, {});
  eq(byTest('bridge-key').value, 'KEY-aaaaaaaaaaaaaaaaaaaaaa', 'key shown');
  eq(byTest('bridge-address').value, '127.0.0.1:8765', 'address shown, to copy into the OctoPrint physical printer');
  assert(text(byTest('bridge-steps')).includes('OctoPrint') && text(byTest('bridge-steps')).includes('127.0.0.1:8765'), 'steps: ' + text(byTest('bridge-steps')));
  assert(!q('#bridge-h .oui-formrow[data-stacked]'), 'its rows are like every other row: label left, control right');
  eq(text(byTest('bridge-state')), 'Listening on 127.0.0.1:8765', 'running');
  await click(byTest('bridge-new-key'));
  await until(() => last('bridge_new_key'), 'new key asked');
  await reply(last('bridge_new_key'), {renewed: true});
  await until(() => toasts().includes('old one no longer works'), 'new key said');
  await post(CONFIG({settings: {...SETTINGS, bridge_enabled: true}, bridge: BRIDGE({running: false, key: 'k', error: 'port 8765 could not be opened (Address already in use)'})}));
  assert(text(byTest('bridge-state')).includes('Address already in use'), 'error shown: ' + text(byTest('bridge-state')));
`);
test('settings: upload bridge lists each saved printer’s own key to copy, while the bridge is on', `
  await ready(VIEW());
  Object.defineProperty(navigator, 'clipboard', {configurable: true, value: {writeText: async v => { window.__copied = v; }}});
  const BRIDGE = extra => ({enabled: true, running: true, port: 8765, host: '127.0.0.1', key: 'KEY-master', error: '',
    printer_keys: [{id: 'p1', name: 'Shop', key: 'KEY-shop'}, {id: 'p2', name: 'Garage', key: 'KEY-garage'}], ...extra});
  await post(CONFIG({settings: {...SETTINGS, bridge_enabled: true}, bridge: BRIDGE()}));
  await tab('settings');
  await click(q('.oui-settings-link[data-section="bridge-h"]'));
  eq(qa('[data-test="bridge-printer-key"]').map(i => [i.labels[0].textContent, i.value, i.readOnly]), [['Shop', 'KEY-shop', true], ['Garage', 'KEY-garage', true]], 'one key per printer');
  assert(text(q('#bridge-h')).includes('New key replaces all of them'), 'says what New key does');
  eq(qa('[data-test="bridge-printer-copy"]').map(b => b.getAttribute('aria-label')), ['Copy: Shop', 'Copy: Garage'], 'each Copy names its printer');
  await click(qa('[data-test="bridge-printer-copy"]')[1]);
  await until(() => window.__copied === 'KEY-garage', 'that printer’s key is copied');
  assert(toasts().includes('API key copied'), 'and said');
  Object.defineProperty(navigator, 'clipboard', {configurable: true, value: {writeText: async () => { throw new Error('refused'); }}});
  document.execCommand = () => { window.__copied = String(document.activeElement.value).slice(document.activeElement.selectionStart, document.activeElement.selectionEnd); return true; };
  await click(qa('[data-test="bridge-printer-copy"]')[0]);
  await until(() => window.__copied === 'KEY-shop', 'without the clipboard API its field is selected and copied');
  await post(CONFIG({settings: {...SETTINGS, bridge_enabled: true}, bridge: BRIDGE({printer_keys: []})}));
  assert(!byTest('bridge-printer-keys'), 'no saved printers: no list');
  await post(CONFIG({bridge: BRIDGE({enabled: false, running: false})}));
  assert(!byTest('bridge-printer-keys'), 'off: no list');
`);
test('settings: web access is off and on 127.0.0.1 by default; another address warns; a token shows once', `
  await ready(VIEW());
  const WEB = extra => ({enabled: false, running: false, bind: '127.0.0.1', port: 8780, error: '', has_token: false, ...extra});
  await post(CONFIG({web: WEB()}));
  await tab('settings');
  await click(q('.oui-settings-link[data-section="web-h"]'));
  eq(q('input#c-web').checked, false, 'off by default');
  eq(text(byTest('web-chip')), 'Off', 'chip');
  assert(!byTest('web-warning'), 'no warning while only this computer can reach it');
  assert(!byTest('web-token'), 'no token shown before one is made');
  await pick(byTest('web-bind'), 'All networks (LAN, VPN)');
  assert(byTest('web-warning') && text(byTest('web-warning')).includes('not encrypted'), 'all networks: the plain HTTP warning');
  await pick(byTest('web-bind'), 'One address of this computer');
  assert(byTest('web-bind-address'), 'one address: a field for it');
  await pick(byTest('web-bind'), 'This computer only (127.0.0.1)');
  assert(!byTest('web-warning'), 'back to this computer: no warning');
  await click(byTest('web-new-token'));
  await until(() => last('web_new_token'), 'token asked');
  await reply(last('web_new_token'), {token: 'TOKEN-bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb'});
  await until(() => byTest('web-token'), 'token shown');
  eq(byTest('web-token').value, 'TOKEN-bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb', 'the token, once');
  // KBR-043: not left on screen: Copy takes it away and says so
  Object.defineProperty(navigator, 'clipboard', {configurable: true, value: {writeText: async v => { window.__copied = v; }}});
  await click(byTest('web-token-copy'));
  eq(window.__copied, 'TOKEN-bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb', 'copied');
  assert(!byTest('web-token') && !text(document.body).includes('TOKEN-b'), 'and gone from the page');
  assert(text(q('#web-h') ?? document.body).includes('Copied. The token is no longer shown here'), 'with a note');
  await post(CONFIG({web: WEB({enabled: true, running: true, has_token: true})}));
  eq(text(byTest('web-state')), 'Listening on http://127.0.0.1:8780', 'running');
  const asked = __t.sent.filter(m => m.type === 'web_new_token').length;
  await click(byTest('web-new-token'));
  await until(() => q('[data-dlg="yes"]'), 'a new token asks first');
  await click(q('[data-dlg="no"]'));
  eq(__t.sent.filter(m => m.type === 'web_new_token').length, asked, 'cancelled: no new token');
  // a token nobody copied goes after a minute (the page's minute timer, run at once here)
  await until(() => !dialogOpen(), 'the last question gone');
  await click(byTest('web-new-token')); await yes();
  await until(() => __t.sent.filter(m => m.type === 'web_new_token').length > asked, 'asked');
  const real = window.setTimeout;   // after the ask: its own reply timeout is a minute too
  window.setTimeout = (fn, ms, ...a) => real(fn, ms === 60000 ? 0 : ms, ...a);
  await reply(last('web_new_token'), {token: 'TOKEN-cccccccccccccccccccccccccccccccccccccccc'});
  await until(() => !byTest('web-token'), 'gone after its minute');
  window.setTimeout = real;
  assert(!text(document.body).includes('TOKEN-c') && text(q('#web-h') ?? document.body).includes('The token is no longer shown here. Make a new one'), 'with its note: ' + text(q('#web-h') ?? document.body));
`);
const CLOUD_JS = `
const CLOUD_ON = extra => CONFIG({settings: {...SETTINGS, cloud_enabled: true, cloud_printer: '', ...extra}});
const CLOUD_PRINTERS = [{id: '42', name: 'Garage K2', model: 'Kobra 2 Pro', online: true, printing: false},
  {id: '77', name: 'Office K2', model: 'Kobra 2 Max', online: false, printing: false}];
const accountState = (revision, email = 'first@example.org') => ({enabled: true, signed_in: !!email, email, account_revision: revision,
  login_url: 'https://uc.makeronline.com/login/oauth/authorize?state=' + revision});
async function accountPage(state, settings) {
  await ready(VIEW());
  await post(CLOUD_ON(settings));
  await tab('settings');
  const request = last('cmd', 'cloud_state');
  eq(request.args, {with_revision: true}, 'requested the account revision');
  await reply(request, state);
}
async function accountRows(state, printers) {
  const request = last('cmd', 'cloud_printers');
  eq(request.args, {with_state: true}, 'state and printers requested together');
  await reply(request, {state, printers});
  await reply(last('config'), {});
}
`;
test('anycubic cloud: a failed initial state offers a retry and rechecks on reopen without a printer', CLOUD_JS + `
  await until(() => last('hello'), 'initial hello');
  await post(CLOUD_ON({printers: [], printer_name: ''}));
  await fail(last('hello'), 'No printer', {no_target: true, candidates: [], pending: []});
  await tab('settings');
  await fail(last('cmd', 'cloud_state'), 'changed');
  assert(visible(byTest('cloud-state-retry')) && !text(q('#cloud-h')).includes('Checking the sign-in'), 'checking ended');
  const n = cmds('cloud_state').length;
  await click(byTest('cloud-state-retry'));
  eq(cmds('cloud_state').length, n + 1, 'one deliberate retry');
  await fail(last('cmd', 'cloud_state'), 'busy');
  await tab('dash'); await tab('settings');
  eq(cmds('cloud_state').length, n + 2, 'reopened after a second failure');
  await reply(last('cmd', 'cloud_state'), accountState('new', ''));
  assert(byTest('cloud-browser') && !byTest('cloud-state-retry'), 'sign-in available again');
`);
test('anycubic cloud: a denied opener replaces a spent link after a failed state read', CLOUD_JS + `
  const first = accountState('spent', ''), next = accountState('fresh', '');
  await accountPage(first);
  assert(byTest('cloud-token').getAttribute('aria-describedby').includes('c-cloud-browser-hint')
    && text(q('#c-cloud-browser-hint')).includes('don’t paste'), 'the paste field warns about a loaded redirect');
  await type(byTest('cloud-token'), 'MockSingleUseCode');
  await click(byTest('cloud-token-sign-in'));
  await reply(last('cmd', 'cloud_sign_in'), {email: 'first@example.org'});
  await fail(last('cmd', 'cloud_state'), 'busy');
  await accountRows(accountState('logged-in'), CLOUD_PRINTERS);
  await click(byTest('cloud-sign-out')); await yes();
  await reply(last('cmd', 'cloud_sign_out'), {});
  assert(!byTest('cloud-link') && !byTest('cloud-printers'), 'sign-out cleared the previous link and rows');
  const pending = last('cmd', 'cloud_state');
  await click(byTest('cloud-browser'));
  await reply(last('cmd', 'cloud_open_sign_in'), {opened: false, url: next.login_url});
  assert(byTest('cloud-link').open && text(byTest('cloud-link')).includes(next.login_url), 'current manual fallback');
  await reply(pending, first);
  assert(byTest('cloud-link').open && !text(byTest('cloud-link')).includes(first.login_url), 'an older read cannot replace the current link');
  await click(byTest('cloud-browser'));
  await reply(last('cmd', 'cloud_open_sign_in'), {opened: false, url: 'https://uc.makeronline.com.evil.example/login/oauth/authorize?state=x'});
  eq(byTest('cloud-link'), null, 'no untrusted or stale address to copy');
`);
test('anycubic cloud: refresh and selection never pair rows with a different account', CLOUD_JS + `
  const first = accountState('a'), second = accountState('b', 'second@example.org');
  const saved = [{id: 'lan', name: 'Desk', cloud: '', host: '192.0.2.19'}, {id: 'shop', name: 'Office K2', cloud: '77', host: ''}];
  await accountPage(first, {printers: saved, active_printer: 'lan'});
  await accountRows(first, [CLOUD_PRINTERS[0]]);
  const n = cmds('cloud_state').length;
  await click(byTest('cloud-refresh'));
  eq(cmds('cloud_state').length, n + 1, 'refresh checks the account');
  eq(byTest('cloud-printers'), null, 'previous choices withdrawn while checking');
  await reply(last('cmd', 'cloud_state'), first);
  await accountRows(second, [CLOUD_PRINTERS[1]]);
  assert(text(byTest('cloud-email')).includes(second.email) && text(byTest('cloud-printers')).includes('Office K2'), 'list includes its own state');
  await click(byTest('cloud-use'));
  const replacement = accountState('c', second.email);
  await accountRows(replacement, [CLOUD_PRINTERS[1]]);
  assert(!last('fleet') && !last('save_settings'), 'same email and ID under a new sign-in still need a fresh choice');
  await click(byTest('cloud-use'));
  await accountRows(replacement, [CLOUD_PRINTERS[1]]);
  eq([last('fleet').printer, last('fleet').account_revision], ['shop', 'c'], 'Use is bound to the rechecked account');
  await fail(last('fleet'), 'account changed');
  eq(byTest('cloud-printers'), null, 'selection failure requests the latest account');
  await reply(last('cmd', 'cloud_state'), first);
  await accountRows(first, [CLOUD_PRINTERS[0]]);
  await click(byTest('cloud-add'));
  await accountRows(first, []);
  assert(!last('save_settings') && !byTest('cloud-add'), 'a printer that left the account cannot be added');
  await click(byTest('cloud-refresh'));
  await reply(last('cmd', 'cloud_state'), first);
  await accountRows(first, [CLOUD_PRINTERS[0]]);
  await click(byTest('cloud-add'));
  await accountRows(first, [CLOUD_PRINTERS[0]]);
  const add = last('save_settings');
  eq([add.account_revision, add.settings.printers.map(p => p.cloud)], ['a', ['', '77', '42']], 'Add preserves saved entries');
`);
test('anycubic cloud: a list error removes stale choices and rechecks the account', CLOUD_JS + `
  const first = accountState('a');
  await accountPage(first);
  await accountRows(first, CLOUD_PRINTERS);
  await click(byTest('cloud-add'));
  await fail(last('cmd', 'cloud_printers'), 'account unavailable');
  assert(!byTest('cloud-printers') && !last('save_settings'), 'a failed membership check cannot save');
  await reply(last('cmd', 'cloud_state'), first);
  assert(text(q('#cloud-h')).includes('Press Refresh') && !byTest('cloud-refresh').disabled, 'retry available');
  await click(byTest('cloud-refresh'));
  await reply(last('cmd', 'cloud_state'), first);
  const delayed = last('cmd', 'cloud_printers');
  await click(byTest('cloud-sign-out')); await yes();
  await reply(last('cmd', 'cloud_sign_out'), {});
  await reply(last('cmd', 'cloud_state'), accountState('b', ''));
  await reply(delayed, {state: first, printers: CLOUD_PRINTERS});
  assert(byTest('cloud-browser') && !byTest('cloud-printers') && !byTest('cloud-email'), 'no stale list after sign-out');
`);
test('anycubic cloud: a late sign-in reconciles the current account without replaying the code', CLOUD_JS + `
  await accountPage(accountState('start', ''));
  await type(byTest('cloud-token'), 'MockDelayedCode');
  const native = window.setTimeout;
  let expire;
  window.setTimeout = (fn, ms, ...args) => {
    if (ms === 60000 && !expire) { expire = fn; return 0; }
    return native(fn, ms, ...args);
  };
  await click(byTest('cloud-token-sign-in'));
  window.setTimeout = native;
  expire(); await settle();
  assert(toasts().includes('no answer after 60 s'), 'timeout reports unknown outcome');
  const n = cmds('cloud_state').length;
  await reply(last('cmd', 'cloud_sign_in'), {email: 'outdated@example.org'});
  assert(toasts().includes('answered late') && !byTest('cloud-email'), 'a late reply cannot supply the account directly');
  eq(cmds('cloud_state').length, n + 1, 'fresh state read');
  const live = accountState('live');
  await reply(last('cmd', 'cloud_state'), live);
  await accountRows(live, CLOUD_PRINTERS);
  assert(text(byTest('cloud-email')).includes(live.email) && byTest('cloud-printers'), 'current account and printers');
  eq([cmds('cloud_sign_in').length, cmds('cloud_find').length], [1, 0], 'no automatic retry or import');
`);
for (const lang of ['en', 'pt-BR', 'es', 'de', 'zh-CN', 'pl', 'ru']) {
  test(`anycubic cloud: narrow account and printer controls (${lang})`, CLOUD_JS + `
    await until(() => last('hello'), 'first activation');
    await post(CLOUD_ON({printers: [], printer_name: ''}));
    await fail(last('hello'), 'No printer', {no_target: true, candidates: [], pending: []});
    await tab('settings');
    await click(q('.oui-settings-link[data-section="conn-h"]'));
    await until(() => last('cmd', 'cloud_state'), 'account');
    const off = {...accountState('out', ''), can_import: true};
    await reply(last('cmd', 'cloud_state'), off);
    await click(q('[data-test="cloud-other"] summary'));
    const outside = [];
    function check(el) {
      const r = el.getBoundingClientRect();
      assert(r.width > 0, 'control visible ' + el.dataset.test);
      if (r.left < -1 || r.right > innerWidth + 1 || el.scrollWidth > el.clientWidth + 2)
        outside.push(el.dataset.test || el.tagName);
    }
    await document.fonts.ready;
    await settle();
    for (const id of ['cloud-browser', 'cloud-token', 'cloud-find']) check(byTest(id));
    await click(byTest('cloud-browser'));
    await reply(last('cmd', 'cloud_open_sign_in'), {opened: false, url: off.login_url});
    await type(byTest('cloud-token'), 'https://login/?code=Example');
    await click(byTest('cloud-token-sign-in'));
    const state = accountState('live', 'a.very.long.test.email.with.narrow.wrapping@example.invalid');
    await reply(last('cmd', 'cloud_sign_in'), {email: state.email});
    await reply(last('cmd', 'cloud_state'), state);
    await accountRows(state, [{...CLOUD_PRINTERS[0], name: 'Kobra-' + 'Z'.repeat(55), printing: true}, CLOUD_PRINTERS[1]]);
    await settle();
    for (const id of ['cloud-email', 'cloud-sign-out', 'cloud-refresh', 'cloud-printers', 'cloud-add']) check(byTest(id));
    for (const printer of qa('.cs-printer')) check(printer);
    eq(outside, [], 'account and printer actions fit without scrolling sideways');
    eq(cmds('cloud_find').length, 0, 'expanding help never imports');
  `, {lang, size: [280, 800]});
}
test('anycubic cloud: off by default; turning it on and saving shows the sign-in', CLOUD_JS + `
  await ready(VIEW());
  await tab('settings');
  assert(visible(q('#cloud-h')) && !q('.oui-settings-link[data-section="cloud-h"]'), 'Anycubic Cloud is part of the Connection page, not a page of one switch');
  eq(q('input#c-cloud').checked, false, 'off by default');
  eq(text(byTest('cloud-chip')), 'Off', 'chip');
  assert(text(q('#cloud-h')).includes('Kobra 2') && text(q('[data-test="cloud-more"]')).includes('cloud-universe.anycubic.com'), 'says who gets what');
  eq(byTest('cloud-sign-in'), null, 'no sign-in while off');
  eq(cmds('cloud_state'), [], 'nothing asked while off');
  await click(q('input#c-cloud'));
  const m = last('save_settings');
  eq(m.settings, {cloud_enabled: true}, 'the switch saves at once');
  await post(CLOUD_ON());
  await reply(m, {});
  await until(() => sent().filter(x => x.type === 'hello').length === 2, 'the printer is reached another way now: connect again');
  await until(() => last('cmd', 'cloud_state'), 'state asked once on');
  const LOGIN = 'https://uc.makeronline.com/login/oauth/authorize?client_id=b269a3136d26ac6488bb&response_type=code&redirect_uri=https%3A%2F%2Flogin&scope=read&state=abc';
  await reply(last('cmd', 'cloud_state'), {enabled: true, signed_in: false, email: '', slicer_log: false, login_url: LOGIN, expires: 0});
  await until(() => byTest('cloud-sign-in'), 'sign-in shown');
  eq(text(byTest('cloud-chip')), 'Not signed in', 'chip');
  eq(byTest('cloud-browser').tagName, 'BUTTON', 'not a link: OrcaSlicer would load it inside this page');
  await click(byTest('cloud-browser'));
  await until(() => last('cmd', 'cloud_open_sign_in'), 'the plugin opens the system browser');
  await reply(last('cmd', 'cloud_open_sign_in'), {opened: true, url: LOGIN});
  eq(q('[data-test="cloud-link"]').open, false, 'opened: the address to copy stays folded');
  assert(text(byTest('cloud-link')).includes(LOGIN), 'the address can still be copied');
  await click(byTest('cloud-browser'));
  await until(() => cmds('cloud_open_sign_in').length === 2, 'asked again');
  await reply(last('cmd', 'cloud_open_sign_in'), {opened: false, url: LOGIN});
  await until(() => q('[data-test="cloud-link"]').open, 'refused: the address is shown to copy');
  assert(text(byTest('cloud-link')).includes("didn’t open"), 'says why: ' + text(byTest('cloud-link')));
  assert(text(byTest('cloud-sign-in')).includes('https://login/?code='), 'says which address to copy back');
  eq(byTest('cloud-token').placeholder, 'https://login/?code=…', 'the paste field asks for that address');
  eq(byTest('cloud-other'), null, 'no Anycubic Slicer Next here: no other way offered');
  eq(byTest('cloud-find'), null, 'no Slicer Next button');
`);
test('anycubic cloud: standalone browser sign-in uses no vendor log import', CLOUD_JS + `
  await ready(VIEW());
  await post(CLOUD_ON());
  await tab('settings');
  await until(() => last('cmd', 'cloud_state'), 'state asked');
  const LOGIN = 'https://uc.makeronline.com/login/oauth/authorize?state=browser';
  await reply(last('cmd', 'cloud_state'), {enabled: true, signed_in: false, can_import: true, email: '', login_url: LOGIN});
  await until(() => byTest('cloud-browser'), 'browser is the primary path');
  assert(text(q('#cloud-h')).includes('No Anycubic Slicer Next') && text(q('#cloud-h')).includes('Cloud heating is unavailable'), 'explains standalone access and limits');
  await click(byTest('cloud-browser'));
  await reply(last('cmd', 'cloud_open_sign_in'), {opened: true, url: LOGIN});
  const address = 'https://login/?code=ExampleOnlyCode&state=browser';
  await type(byTest('cloud-token'), address);
  await click(byTest('cloud-token-sign-in'));
  eq(last('cmd', 'cloud_sign_in').args, {token: address}, 'only the entered address');
  eq(byTest('cloud-token').value, '', 'cleared immediately');
  await reply(last('cmd', 'cloud_sign_in'), {email: 'signed@example.org'});
  await until(() => last('cmd', 'cloud_printers'), 'read account printers');
  eq(cmds('cloud_find'), [], 'no implicit import');
  assert(!text(document.body).includes('ExampleOnlyCode'), 'no sign-in code on screen');
`);
test('anycubic cloud: standalone account changes clear stale printers and reload on open', CLOUD_JS + `
  await ready(VIEW());
  await post(CLOUD_ON());
  await tab('settings');
  await until(() => last('cmd', 'cloud_state'), 'state asked');
  await reply(last('cmd', 'cloud_state'), {enabled: true, signed_in: true, email: 'first@example.org'});
  await until(() => last('cmd', 'cloud_printers'), 'first list');
  await reply(last('cmd', 'cloud_printers'), CLOUD_PRINTERS);
  await until(() => last('config'), 'saved list');
  await reply(last('config'), {});
  await until(() => byTest('cloud-printers'), 'first printers shown');
  const asked = cmds('cloud_state').length;
  await tab('dash');
  await tab('settings');
  await until(() => cmds('cloud_state').length > asked, 'refreshed account');
  await reply(last('cmd', 'cloud_state'), {enabled: true, signed_in: true, email: 'other@example.org'});
  eq(byTest('cloud-printers'), null, 'first account printers cleared');
  await until(() => cmds('cloud_printers').length === 2, 'new list requested');
  await reply(last('cmd', 'cloud_printers'), [{id: '80', name: 'New Printer', model: 'K2', online: true}]);
  await until(() => byTest('cloud-printers'), 'second list');
  assert(text(byTest('cloud-printers')).includes('New Printer') && !text(byTest('cloud-printers')).includes('Garage K2'), 'second account only');
`);
test('anycubic cloud: standalone sign-out ignores an earlier state reply', CLOUD_JS + `
  await ready(VIEW());
  await post(CLOUD_ON());
  await tab('settings');
  await until(() => last('cmd', 'cloud_state'), 'initial state');
  const state = {enabled: true, signed_in: true, email: 'first@example.org'};
  await reply(last('cmd', 'cloud_state'), state);
  await until(() => byTest('cloud-sign-out'), 'signed in');
  const asked = cmds('cloud_state').length;
  await tab('dash');
  await tab('settings');
  await until(() => cmds('cloud_state').length > asked, 'refreshed account');
  const stale = last('cmd', 'cloud_state');
  await click(byTest('cloud-sign-out')); await yes();
  await reply(last('cmd', 'cloud_sign_out'), {});
  await until(() => byTest('cloud-sign-in'), 'signed out');
  await reply(stale, state);
  eq(byTest('cloud-email'), null, 'a stale refresh must not sign the UI back in');
`);
test('anycubic cloud: a sign-in page that is not Anycubic is never linked', CLOUD_JS + `
  await ready(VIEW());
  await post(CLOUD_ON());
  await tab('settings');
  await until(() => last('cmd', 'cloud_state'), 'state asked');
  await reply(last('cmd', 'cloud_state'), {enabled: true, signed_in: false, email: '', slicer_log: false, login_url: 'https://evil.example/login', expires: 0});
  await until(() => byTest('cloud-browser'), 'sign-in shown');
  eq(byTest('cloud-link'), null, 'no address to copy');
`);
test('anycubic cloud: a sign-in that ends soon asks for a new one', CLOUD_JS + `
  await ready(VIEW());
  await post(CLOUD_ON());
  await tab('settings');
  await until(() => last('cmd', 'cloud_state'), 'state asked');
  const soon = Math.floor(Date.now() / 1000) + 3 * 86400;
  await reply(last('cmd', 'cloud_state'), {enabled: true, signed_in: true, email: 'me@example.org', slicer_log: false,
    login_url: 'https://uc.makeronline.com/login/oauth/authorize?state=x', expires: soon});
  await until(() => byTest('cloud-expires'), 'end shown');
  assert(text(byTest('cloud-expires')).includes('Sign in again before then'), 'warns: ' + text(byTest('cloud-expires')));
  assert(byTest('cloud-browser') && byTest('cloud-token'), 'the sign-in is offered again while still signed in');
  eq(text(byTest('cloud-chip')), 'Signed in', 'still signed in');
`);
test('anycubic cloud: a sign-in already past its end says it ended', CLOUD_JS + `
  await ready(VIEW());
  await post(CLOUD_ON());
  await tab('settings');
  await until(() => last('cmd', 'cloud_state'), 'state asked');
  await reply(last('cmd', 'cloud_state'), {enabled: true, signed_in: true, email: 'me@example.org', slicer_log: false,
    login_url: 'https://uc.makeronline.com/login/oauth/authorize?state=x', expires: 1000});
  await until(() => byTest('cloud-expires'), 'end shown');
  assert(text(byTest('cloud-expires')).startsWith('This sign-in ended'), text(byTest('cloud-expires')));
  eq(text(byTest('cloud-chip')), 'Sign in again', 'the date warns about renewal without declaring a rejected session');
  assert(text(byTest('cloud-email')).includes('Current session') && text(byTest('cloud-expires')).includes('can’t renew'), 'the existing session is distinct');
  assert(byTest('cloud-browser'), 'sign-in offered');
`);
test('anycubic cloud: a sign-in far from its end shows when it ends, no sign-in form', CLOUD_JS + `
  await ready(VIEW());
  await post(CLOUD_ON());
  await tab('settings');
  await until(() => last('cmd', 'cloud_state'), 'state asked');
  await reply(last('cmd', 'cloud_state'), {enabled: true, signed_in: true, email: 'me@example.org', slicer_log: false,
    login_url: 'https://uc.makeronline.com/login/oauth/authorize?state=x', expires: 4102444800});
  await until(() => byTest('cloud-expires'), 'end shown');
  assert(text(byTest('cloud-expires')).startsWith('Signed in until'), text(byTest('cloud-expires')));
  eq(byTest('cloud-sign-in'), null, 'no sign-in form');
`);
test('anycubic cloud: Anycubic Slicer Next sign-in shows the email; a pasted token is sent once and cleared', CLOUD_JS + `
  await ready(VIEW());
  await post(CLOUD_ON({dashboard: {v: 1, active: 0, layouts: [{name: 'Log', items: [{id: 'job', x: 0, y: 0, w: 12, h: 2}, {id: 'console', x: 0, y: 2, w: 12, h: 6}]}]}}));
  await tab('settings');
  await until(() => last('cmd', 'cloud_state'), 'state asked');
  await reply(last('cmd', 'cloud_state'), {enabled: true, signed_in: false, email: '', slicer_log: true,
    login_url: 'https://uc.makeronline.com/login/oauth/authorize?state=x', expires: 0});
  await until(() => byTest('cloud-other'), 'Anycubic Slicer Next here: offered as another way');
  await click(q('[data-test="cloud-other"] summary'));
  await until(() => byTest('cloud-find') && !byTest('cloud-find').disabled, 'find offered');
  await click(byTest('cloud-find'));
  await fail(last('cmd', 'cloud_find'), 'No Anycubic sign-in was found');
  assert(alerts().includes('No Anycubic sign-in was found'), 'error said: ' + alerts());
  eq(byTest('cloud-token').type, 'password', 'what is pasted is hidden');
  await type(byTest('cloud-token'), 'eyJsecret');
  await click(byTest('cloud-token-sign-in'));
  eq(last('cmd', 'cloud_sign_in').args, {token: 'eyJsecret'}, 'token sent');
  eq(byTest('cloud-token').value, '', 'cleared at once');
  await fail(last('cmd', 'cloud_sign_in'), 'token expired');
  await click(byTest('cloud-find'));
  await reply(last('cmd', 'cloud_find'), {email: 'me@example.org'});
  await until(() => byTest('cloud-email'), 'signed in');
  eq(text(byTest('cloud-email')), 'Signed in as me@example.org', 'email');
  eq(text(byTest('cloud-chip')), 'Signed in', 'chip');
  assert(!document.body.innerText.includes('eyJsecret') && !qa('input').some(i => i.value.includes('eyJsecret')), 'the token is not on the page');
  await until(() => last('cmd', 'cloud_printers'), 'printers asked');
  await click(byTest('cloud-sign-out'));
  assert(dialogOpen() && dialogText().includes('Sign out of Anycubic Cloud?'), 'sign-out asks first (KBR-029): ' + dialogText());
  await no();
  eq(cmds('cloud_sign_out'), [], 'cancel keeps the sign-in');
  await click(byTest('cloud-sign-out')); await yes();
  await reply(last('cmd', 'cloud_sign_out'), {});
  await until(() => byTest('cloud-sign-in'), 'signed out');
  await tab('dash');
  await until(() => byTest('console-log'), 'the activity log');
  const log = text(byTest('console-log'));
  assert(log.includes('> Anycubic Cloud sign-in') && !log.includes('eyJsecret') && !log.includes('token=') && !log.includes('cloud_sign_in'), 'the log names the action, never its arguments: ' + log);
`);
test('anycubic cloud: the account printers are saved printers; Use and Add pick them like the LAN ones', CLOUD_JS + `
  const SAVED = [{id: 'lan1', name: 'Bench Kobra', host: '192.168.1.50', cloud: ''}, {id: 'c42', name: 'Garage K2', host: '', cloud: '42'}];
  await ready(VIEW());
  await post(CLOUD_ON({printers: SAVED, active_printer: 'lan1'}));
  await until(() => byTest('printer-pick'), 'two saved printers: the header select');
  await tab('settings');
  await until(() => last('cmd', 'cloud_state'), 'state asked');
  await reply(last('cmd', 'cloud_state'), {enabled: true, signed_in: true, email: 'me@example.org', slicer_log: true});
  await until(() => last('cmd', 'cloud_printers'), 'printers asked');
  await reply(last('cmd', 'cloud_printers'), CLOUD_PRINTERS);
  await until(() => last('config'), 'the saved printers are read again after the plugin listed the account');
  await reply(last('config'), {});
  await until(() => byTest('cloud-printers'), 'list shown');
  const rows = text(byTest('cloud-printers'));
  assert(rows.includes('Garage K2') && rows.includes('Kobra 2 Pro') && rows.includes('Online') && rows.includes('Offline'), 'rows: ' + rows);
  eq(qa('[data-test="cloud-printers"] input[type="radio"]').length, 0, 'no separate choice of a cloud printer');
  eq(byTest('cloud-use-lan'), null, 'no separate way back to the LAN printer');
  await click(q('[data-printer="42"] [data-test="cloud-use"]'));
  const m = last('fleet');
  eq([m.printer, m.use, m.settings], ['c42', true, undefined], 'Use picks the saved printer by ID');
  await reply(m, {});
  await post(CLOUD_ON({printers: SAVED, active_printer: 'c42'}));
  await until(() => q('[data-printer="42"] [data-test="cloud-in-use"]'), 'in use');
  await click(q('[data-printer="77"] [data-test="cloud-add"]'));
  const a = last('save_settings');
  eq(a.settings.printers.map(p => [p.name, p.cloud]), [['Bench Kobra', ''], ['Garage K2', '42'], ['Office K2', '77']], 'a removed account printer comes back with Add');
  eq(a.settings.active_printer, a.settings.printers[2].id, 'and is in use');
  await reply(a, {});
  const configs = sent().filter(m => m.type === 'config').length;
  await post({type: 'printers_changed'});
  await until(() => sent().filter(m => m.type === 'config').length === configs + 1, 'printers saved by the plugin: the list is read again before any save');
  await reply(last('config'), {});
  await tab('dash');
  const pick = byTest('printer-pick');
  assert(text(pick).includes('Garage K2') || text(pick).includes('Bench Kobra'), 'the header select: ' + text(pick));
`);
test('anycubic cloud: Add is off at the printer limit (review r4 A25)', CLOUD_JS + `
  const SAVED = Array.from({length: 16}, (_, i) => ({id: 'p' + i, name: 'Printer ' + i, host: '192.168.1.' + (10 + i), cloud: ''}));
  await ready(VIEW());
  await post(CLOUD_ON({printers: SAVED, active_printer: 'p0'}));
  await tab('settings');
  await until(() => last('cmd', 'cloud_state'), 'state asked');
  await reply(last('cmd', 'cloud_state'), {enabled: true, signed_in: true, email: 'me@example.org', slicer_log: false});
  await until(() => last('cmd', 'cloud_printers'), 'printers asked');
  await reply(last('cmd', 'cloud_printers'), CLOUD_PRINTERS);
  await until(() => last('config'), 'saved printers read again');
  await reply(last('config'), {});
  await until(() => q('[data-printer="77"] [data-test="cloud-add"]'), 'Add shown');
  assert(q('[data-printer="77"] [data-test="cloud-add"]').disabled, 'sixteen saved: Add is off');
`);
test('anycubic cloud: Settings read the sign-in again when opened, so an ended one is never shown as signed in (review r4 A1)', CLOUD_JS + `
  await ready(VIEW());
  await post(CLOUD_ON());
  await tab('settings');
  await until(() => last('cmd', 'cloud_state'), 'state asked');
  await reply(last('cmd', 'cloud_state'), {enabled: true, signed_in: true, email: 'me@example.org', slicer_log: false,
    login_url: 'https://uc.makeronline.com/login/oauth/authorize?state=x', expires: 4102444800});
  await until(() => last('cmd', 'cloud_printers'), 'printers asked');
  await reply(last('cmd', 'cloud_printers'), []);
  await until(() => text(byTest('cloud-chip')) === 'Signed in', 'signed in');
  const asked = cmds('cloud_state').length;
  await tab('dash');
  await post({type: 'offline', error: 'Anycubic Cloud ended this session', quiet: false});   // the session ended meanwhile
  await tab('settings');
  await until(() => cmds('cloud_state').length > asked, 'read again on opening Settings');
  await reply(last('cmd', 'cloud_state'), {enabled: true, signed_in: false, expired: true, email: '', slicer_log: false,
    login_url: 'https://uc.makeronline.com/login/oauth/authorize?state=y', expires: 4102444800});
  await until(() => byTest('cloud-browser'), 'the sign-in is offered');
  assert(text(byTest('cloud-chip')) !== 'Signed in', 'not shown as signed in: ' + text(byTest('cloud-chip')));
`);
test('printers: none saved is one printer as before; the first add keeps it; header select switches and is remembered', `
  await ready(VIEW());
  eq(byTest('printer-pick'), null, 'no saved printers: no select in the header');
  await tab('settings');
  await click(q('[data-section="printers-h"], #oui-settings-nav [data-id="printers-h"]') || [...qa('nav button, nav a')].find(b => text(b) === 'Printers' && !b.closest('[data-tab]')));
  await until(() => byTest('printer-add'), 'Printers page');
  assert(text(q('#printers-h')).includes('No saved printers'), 'empty state: ' + text(q('#printers-h')));
  await type(q('[data-test="printer-add"] input'), 'Desk');
  await type(byTest('printer-address'), ' http://192.168.1.60/ ');
  await click(byTest('printer-add-btn'));
  const m = last('save_settings');
  eq(m.settings.printers.map(p => [p.name, p.host, p.cloud]), [['Bench Kobra', '192.168.1.50', ''], ['Desk', '192.168.1.60', '']], 'the printer used until now is kept first');
  eq(m.settings.active_printer, m.settings.printers[0].id, 'and stays in use');
  await reply(m, {saved: true});
  const list = m.settings.printers;
  await post(CONFIG({settings: {...SETTINGS, printers: list, active_printer: list[0].id}}));
  await until(() => qa('[data-test="printers"] li').length === 2, 'two rows');
  eq(text(byTest('printer-active')), 'In use', 'the one in use is marked');
  assert(!text(q('#printers-h')).match(/\\b[a-z0-9]{6}\\b.*id/i), 'no ids on screen');
  const helloes = sent().filter(x => x.type === 'hello').length;
  await pick(q('[data-test="printer-pick"]'), 'Desk');
  const sw = last('fleet');
  eq([sw.printer, sw.use, sw.settings], [list[1].id, true, undefined], 'the header select switches by ID');
  eq(last('save_settings').id, m.id, 'does not resubmit a stale printer list');
  await reply(sw, {id: list[1].id});
  await post({type: 'selection_changed'});
  await until(() => sent().filter(x => x.type === 'hello').length > helloes, 'the tab says hello again for the new printer');
`);
test('printers tab: every saved printer with state, file, temperatures and picture; actions ask as the Dashboard; Open switches; only with two', `
  await ready(VIEW());
  assert(!q('[data-tab="fleet"]'), 'no Printers tab with one printer');
  const L = [{id: 'aa1', name: 'Bench Kobra', host: '192.168.1.50', cloud: ''}, {id: 'bb2', name: 'Desk', host: '192.168.1.60', cloud: ''},
    {id: 'c42', name: 'Garage K2', host: '', cloud: '42'}];
  await post(CONFIG({settings: {...SETTINGS, printers: L, active_printer: 'aa1'}}));
  await until(() => q('[data-tab="fleet"]'), 'the Printers tab with two or more');
  eq(sent().filter(m => m.type === 'fleet').length, 0, 'nothing asked before the tab is looked at');
  await tab('fleet');
  await until(() => last('fleet'), 'the tab asks the plugin');
  assert(last('fleet').camera === true, 'with pictures');
  const PIC = 'data:image/gif;base64,R0lGODlhAQABAAAAACw=';
  const card = (o) => ({host: '', active: false, cloud: false, online: true, error: '', state: 'idle', job_id: 'run-fleet', filename: '', progress: null, left: null,
    nozzle: {temp: 25, target: 0}, bed: {temp: 24, target: 0}, image: null, ...o});
  await reply(last('fleet'), {printers: [
    card({id: 'aa1', name: 'Bench Kobra', host: '192.168.1.50', active: true, state: 'printing', filename: 'benchy.gcode', progress: 42, left: 4320,
      nozzle: {temp: 219.6, target: 220}, bed: {temp: 60, target: 60}, image: PIC, image_rev: 4}),
    card({id: 'bb2', name: 'Desk', host: '192.168.1.60', online: false, error: 'timed out', state: 'offline', nozzle: null, bed: null}),
    card({id: 'c42', name: 'Garage K2', cloud: true, state: 'paused', filename: 'cube.gcode', progress: 10, left: 600})]});
  await until(() => qa('[data-test="fleet"] li').length === 3, 'one card per printer');
  const a = q('[data-printer="aa1"]'), b = q('[data-printer="bb2"]'), c = q('[data-printer="c42"]');
  eq(text(q('[data-test="fleet-state"]', a)), 'Printing', 'its state');
  assert(text(a).includes('benchy.gcode') && text(a).includes('42') && text(a).includes('220 / 220 °C') && text(a).includes('60 / 60 °C'), 'file, progress, temperatures: ' + text(a));
  assert(text(a).includes('left') && text(a).includes('192.168.1.50'), 'time left and address: ' + text(a));
  eq(q('img', a)?.alt, 'Camera picture of Bench Kobra', 'the picture, named');
  assert(q('[data-test="fleet-active"]', a) && !q('[data-test="fleet-active"]', b), 'In use on the printer in use');
  eq(text(q('[data-test="fleet-state"]', b)), 'Offline', 'an offline printer says so');
  assert(text(b).includes('timed out'), 'and why: ' + text(b));
  assert(!text(a).includes('Error'), 'no error on a printer that is fine');
  assert(text(b).includes('No camera picture') && !q('img', b), 'no picture said in its place');
  assert(text(c).includes('Anycubic Cloud') && q('[data-test="fleet-live"]', c) && !q('[data-test="fleet-live"]', a), 'a cloud card: its address and Live');
  const asked = sent().filter(m => m.type === 'fleet').length;
  await until(() => sent().filter(m => m.type === 'fleet').length > asked, 'asked again a few seconds later');
  eq(last('fleet').have?.aa1, 4, 'the page says which picture it has');
  const {image: _drop, ...noPic} = card({id: 'aa1', name: 'Bench Kobra', host: '192.168.1.50', active: true, state: 'printing', filename: 'benchy.gcode',
    progress: 43, left: 4200, nozzle: {temp: 219.6, target: 220}, bed: {temp: 60, target: 60}, image_rev: 4});
  await reply(last('fleet'), {printers: [noPic, card({id: 'bb2', name: 'Desk', host: '192.168.1.60', online: false, state: 'offline', nozzle: null, bed: null}),
    card({id: 'c42', name: 'Garage K2', cloud: true, state: 'paused', filename: 'cube.gcode', progress: 10, left: 600})]});
  await until(() => text(q('[data-printer="aa1"]')).includes('43'), 'the new answer shown');
  eq(q('[data-printer="aa1"] img')?.getAttribute('src'), PIC, 'a picture left out stays as it was');
  eq(qa('[data-test="fleet-summary"] li').map(text).sort(), ['1 Offline', '1 Paused', '1 Printing'], 'a count per state over the grid');
  assert(!q('[data-test="fleet-pause"]', b) && !q('[data-test="fleet-stop"]', b), 'no print, no print actions');
  assert(q('[data-test="fleet-resume"]', c) && !q('[data-test="fleet-pause"]', c), 'a paused print resumes');
  await click(q('[data-test="fleet-pause"]', a));
  eq([last('fleet').printer, last('fleet').action], ['aa1', 'pause'], 'Pause on a LAN printer, no question');
  await reply(last('fleet'), {id: 'aa1', action: 'pause'});
  const before = sent().filter(m => m.type === 'fleet' && m.action).length;
  await click(q('[data-test="fleet-resume"]', c));
  await until(dialogOpen, 'Resume over the cloud asks first');
  assert(dialogText().includes('Garage K2'), 'the question names the printer: ' + dialogText());
  eq(sent().filter(m => m.type === 'fleet' && m.action).length, before, 'nothing sent before the answer');
  await no();
  await click(q('[data-test="fleet-stop"]', a));
  assert(dialogText().includes('Bench Kobra'), 'Stop asks first: ' + dialogText());
  await yes();
  eq([last('fleet').printer, last('fleet').action, last('fleet').job_id, last('fleet').host],
    ['aa1', 'stop', 'run-fleet', '192.168.1.50'], 'stopped this run on the displayed printer after yes');
  await click(q('[data-test="fleet-open"]', b));
  const m = [...sent()].reverse().find(x => x.type === 'fleet' && x.use);
  eq([m?.printer, m?.use, sent().filter(x => x.type === 'save_settings').length], ['bb2', true, 0], 'Open asks the plugin to use that printer, never saves the list');
  await reply(m, {id: 'bb2'});
  const helloes = sent().filter(x => x.type === 'hello').length;
  await post({type: 'selection_changed'});
  await until(() => sent().filter(x => x.type === 'hello').length > helloes, 'the tab says hello again for it');
  await until(() => q('[data-tab="dash"][aria-selected="true"]'), 'and shows its Dashboard');
  await until(() => last('fleet')?.hidden === true, 'leaving the tab lets go of its printers');
  await post(CONFIG({settings: {...SETTINGS, printers: L.slice(0, 1), active_printer: 'aa1'}}));
  await until(() => !q('[data-tab="fleet"]'), 'the tab goes with the second printer');
`);
test('printers tab: a job still preparing (busy) can be stopped; labels name the printer through the catalogue', `
  await ready(VIEW());
  await post(CONFIG({settings: {...SETTINGS, printers: [{id: 'aa1', name: 'Bench Kobra', host: '192.168.1.50', cloud: ''}, {id: 'c42', name: 'Garage K2', host: '', cloud: '42'}], active_printer: 'aa1'}}));
  await until(() => q('[data-tab="fleet"]'), 'the Printers tab');
  await tab('fleet');
  await until(() => last('fleet'), 'asked');
  const card = (o) => ({host: '', active: false, cloud: false, online: true, error: '', state: 'idle', filename: '', progress: null, left: null, nozzle: null, bed: null, image: null, ...o});
  await reply(last('fleet'), {printers: [card({id: 'aa1', name: 'Bench Kobra', active: true}), card({id: 'c42', name: 'Garage K2', host: 'cloud:42', cloud: true, state: 'busy', job_id: '274', filename: 'cube.gcode'})]});
  await until(() => q('[data-printer="c42"]'), 'cards');
  const c = q('[data-printer="c42"]');
  assert(q('[data-test="fleet-stop"]', c), 'Stop for a cloud job that is still preparing, as on the Dashboard');
  assert(!q('[data-test="fleet-pause"]', c), 'Pause waits until it prints');
  eq(q('[data-test="fleet-stop"]', c).getAttribute('aria-label'), 'Stop print on Garage K2', 'Stop names its printer');
  eq(q('[data-test="fleet-live"]', c).getAttribute('aria-label'), 'Live view of Garage K2', 'Live names its printer');
  await click(q('[data-test="fleet-stop"]', c)); await yes();
  eq([last('fleet').printer, last('fleet').action, last('fleet').job_id], ['c42', 'stop', '274'], 'stopped the displayed project');
  await reply(last('fleet'), {id: 'c42', action: 'stop'});
  await until(() => toasts().includes('Garage K2: Stop sent.'), 'said, naming the printer: ' + toasts());
`);
test('printers: edit name and address (errors inline), a cloud printer keeps its cloud id, remove with a confirm, quick adds skip saved ones', `
  const L = [{id: 'aa1', name: 'Bench Kobra', host: '192.168.1.50', cloud: ''}, {id: 'bb2', name: 'Desk', host: '192.168.1.60', cloud: ''},
    {id: 'cc3', name: 'Garage', host: '', cloud: '42'}];
  await ready(VIEW());
  await post(CONFIG({settings: {...SETTINGS, printers: L, active_printer: 'aa1'}}));
  await tab('settings');
  await click([...qa('nav button, nav a')].find(b => text(b) === 'Printers' && !b.closest('[data-tab]')));
  await until(() => qa('[data-test="printers"] li').length === 3, 'three rows');
  const saves = () => sent().filter(x => x.type === 'save_settings').length;
  await click(qa('[data-test="printer-edit"]')[1]);
  await until(() => byTest('printer-edit-form'), 'edit in place');
  eq(byTest('printer-edit-address').value, '192.168.1.60', 'the address is editable, not only the name');
  await type(byTest('printer-name'), 'bench kobra');
  const before = saves();
  await click(byTest('printer-edit-save'));
  assert(text(byTest('printer-edit-form')).includes('Another printer has this name.'), 'duplicate name said inline: ' + text(byTest('printer-edit-form')));
  await type(byTest('printer-name'), 'Office');
  await type(byTest('printer-edit-address'), 'http://192.168.1.50/');
  await click(byTest('printer-edit-save'));
  assert(text(byTest('printer-edit-form')).includes('Another printer has this address.'), 'duplicate address said inline');
  await type(byTest('printer-edit-address'), '');
  await click(byTest('printer-edit-save'));
  assert(text(byTest('printer-edit-form')).includes('Type the printer'), 'empty address said inline');
  eq(saves(), before, 'nothing saved while the form has a problem');
  await type(byTest('printer-edit-address'), ' http://192.168.1.61/ ');
  await click(byTest('printer-edit-save'));
  const r = last('save_settings');
  eq(r.settings.printers[1], {id: 'bb2', name: 'Office', host: '192.168.1.61', cloud: ''}, 'name and address saved, the id kept');
  eq(r.settings.active_printer, 'aa1', 'the printer in use stays');
  eq(saves(), before + 1, 'saved once (no second save for the rename)');
  await reply(r, {saved: true});
  await post(CONFIG({settings: {...SETTINGS, printers: r.settings.printers, active_printer: 'aa1'}}));
  await until(() => !byTest('printer-edit-form'), 'edit form closed');
  await click(qa('[data-test="printer-edit"]')[0]);
  await until(() => byTest('printer-edit-form'), 'edit the printer in use');
  await type(byTest('printer-edit-address'), '192.168.1.55');
  await click(byTest('printer-edit-save'));
  const u = last('save_settings');
  eq([u.settings.printers[0].host, u.settings.active_printer], ['192.168.1.55', 'aa1'], 'the printer in use moves to its new address');
  await reply(u, {saved: true});
  await post(CONFIG({settings: {...SETTINGS, printers: u.settings.printers, active_printer: 'aa1'}}));
  await until(() => !byTest('printer-edit-form'), 'closed');
  await click(qa('[data-test="printer-edit"]')[2]);
  await until(() => byTest('printer-edit-form'), 'edit the cloud printer');
  await type(byTest('printer-name'), 'Shed');
  await click(byTest('printer-edit-save'));
  const c3 = last('save_settings');
  eq(c3.settings.printers[2], {id: 'cc3', name: 'Shed', host: '', cloud: '42'}, 'a cloud printer keeps its cloud id and gets no address');
  await reply(c3, {saved: true});
  await post(CONFIG({settings: {...SETTINGS, printers: c3.settings.printers, active_printer: 'aa1'}}));
  await until(() => !byTest('printer-edit-form'), 'closed');
  await click(qa('[data-test="printer-remove"]')[0]);
  await until(() => q('.oui-dialog'), 'remove asks first');
  assert(text(q('.oui-dialog')).includes('Remove Bench Kobra?'), 'confirm: ' + text(q('.oui-dialog')));
  await click(q('.oui-dialog [data-dlg="confirm"]'));
  const d = last('save_settings');
  eq([d.settings.printers.map(p => p.id), d.settings.active_printer], [['bb2', 'cc3'], 'bb2'], 'removed; the next one is in use now');
  await reply(d, {saved: true});
  await click(byTest('printer-search'));
  await reply(last('cmd', 'printers_found'), [{host: '192.168.1.61', name: '', cloud: ''}, {host: '192.168.1.77', name: '', cloud: ''}, {host: '', name: 'Garage K2', cloud: '42'}]);
  await until(() => byTest('printer-offers'), 'offers');
  const offers = text(byTest('printer-offers'));
  assert(!offers.includes('192.168.1.61') && offers.includes('192.168.1.77') && !offers.includes('Garage K2'), 'offers skip saved printers: ' + offers);
  await click(qa('[data-test="printer-offer-add"]')[0]);
  const c = last('save_settings');
  eq(c.settings.printers.at(-1).host, '192.168.1.77', 'a found printer is added');
`);
test('anycubic cloud: the dashboard says what the cloud gives; controls during a print once confirmed, no moves or LAN-only actions; Pause and Resume ask first', `
  await ready(PRINTING({transport: 'cloud', can: {pause: true, resume: false, stop: true, move: false, heat: true, feed: false, dry: true, print: false},
    profile: {known: true, verified: false, name: 'Anycubic Kobra S1', mode_id: '20025', single_client: true}}));
  eq(text(byTest('cloud-tag')), 'Anycubic Cloud', 'tag in the page header');
  const banner = text(byTest('cloud-banner'));
  assert(banner.includes('Status, loading and unloading filament, slot editing, printing, the files on the printer and its USB stick, and the light (experimental)')
    && banner.includes('Temperatures, the fan, the speed and ACE drying are off over the cloud until they are confirmed on a real printer')
    && banner.includes('moves and heating') && !banner.includes('camera') && banner.includes('LAN mode'),
    'one banner says what the cloud gives and how to get the rest: ' + banner);
  const model = text(byTest('model-banner'));
  assert(model.includes('Anycubic Kobra S1 looks wrong') && model.includes('Save diagnostics') && !model.includes('LAN protocol'), 'experimental text fits the cloud: ' + model);
  eq(q('input#light'), null, 'no light switch claiming a state');
  // the same dashboard as a LAN printer: what the cloud has no order for stays, off, saying why
  assert(q('[data-move="x+"]').disabled && q('[data-move="x+"]').title === 'Not available over Anycubic Cloud', 'moves shown, off: ' + q('[data-move="x+"]').title);
  assert(byTest('rename').disabled && byTest('rename').title === 'Not available over Anycubic Cloud', 'Rename shown, off');
  assert(text(byTest('assist')).includes('Not available over Anycubic Cloud') && !q('[data-assist]'), 'Print Assist says why, no switches');
  assert(q('[data-set="nozzle"]') && !q('input#fan').disabled, 'heaters and the fan during a print (order 6), once the plugin turns them on');
  eq(text(q('[data-test="light-cloud"]')).includes('The cloud does not report whether it is on'), true, 'the light state is unknown, said plainly');
  eq(text(byTest('light-experimental')), 'Experimental over Anycubic Cloud: if the light doesn’t change, it isn’t supported on your printer yet.', 'the light is marked experimental');
  await click(q('[data-light="on"]'));
  await until(() => cmds('set_light').length, 'light on sent');
  await reply(last('cmd', 'set_light'), true);
  await click(q('[data-light="off"]'));
  await until(() => cmds('set_light').length === 2, 'light off sent');
  eq(cmds('set_light').map(m => m.args), [{on: true}, {on: false}], 'two buttons, one order each');
  assert(q('input#auto-0') && q('[data-dry-start="0"]') && !q('[data-dry-start="0"]').disabled, 'auto-feed and drying go through the cloud, drying while it prints too');
  assert(byTest('camera') && text(q('.cam-card')).includes('through Anycubic Cloud'), 'the cloud camera can be turned on: ' + text(q('.cam-card')));
  eq(cmds('cloud_camera'), [], 'nothing asked before Turn on');
  eq(last('lease').camera, false, 'no plugin camera lease for the cloud');
  assert(byTest('temps') && byTest('device') && !byTest('temps-card'), 'the controls and the printer facts beside the camera');
  assert(!q('[data-feed]'), 'no Feed or Retract while it prints');
  assert(!text(byTest('busy-why')).includes('change only during a print') && text(byTest('busy-why')).includes('Not available over Anycubic Cloud')
    && text(byTest('busy-why')).includes('Feeding and retracting are not available right now'),
    'feeding waits for the print; heating works during it: ' + text(byTest('busy-why')));
  await click(byTest('pause'));
  assert(dialogOpen() && dialogText().includes('Pause the print on Bench Kobra? The order goes through Anycubic Cloud.'), 'asks: ' + dialogText());
  await no();
  eq(cmds('pause'), [], 'cancel sends nothing');
  await click(byTest('pause'));
  await yes();
  eq(cmds('pause').length, 1, 'confirmed pause sent');
  await reply(last('cmd', 'pause'), true);
  await post({type: 'status', data: PRINTING({transport: 'cloud', state: 'paused', can: {pause: false, resume: true, stop: true, move: false, heat: false, feed: false, print: false}})});
  await click(byTest('resume'));
  assert(dialogText().includes('Resume the print on Bench Kobra?'), 'resume asks: ' + dialogText());
  await yes();
  eq(cmds('resume').length, 1, 'confirmed resume sent');
`);
// A stand-in for the Agora Web SDK, sent by the scripted plugin as the SDK's text: records what the page asks of it and
// publishes a canvas stream as the printer's video. Nothing reaches Agora.
const FAKE_AGORA = `window.AgoraRTC = (() => {
  const log = window.__agora = { calls: [], client: null };
  return {
    setLogLevel(l) { log.calls.push(['setLogLevel', l]); }, disableLogUpload() { log.calls.push(['disableLogUpload']); },
    createClient(cfg) {
      const handlers = {};
      const c = log.client = { cfg, handlers,
        on(ev, fn) { handlers[ev] = fn; }, removeAllListeners() { log.calls.push(['removeAllListeners']); for (const k in handlers) delete handlers[k]; },
        setEncryptionConfig(mode, key, salt) { log.calls.push(['encryption', mode, key, Array.from(salt)]); },
        async join(appid, channel, token, uid) { log.calls.push(['join', appid, channel, token, uid]); return uid; },
        async subscribe(user, kind) { log.calls.push(['subscribe', user.uid, kind]); },
        async leave() { log.calls.push(['leave']); },
        publishPrinter(uid) {
          const canvas = document.createElement('canvas'); canvas.width = 320; canvas.height = 180;
          const g = canvas.getContext('2d'); const tick = () => { g.fillStyle = '#' + Math.floor(Math.random() * 0xffffff).toString(16).padStart(6, '0'); g.fillRect(0, 0, 320, 180); };
          tick(); setInterval(tick, 50);
          const track = canvas.captureStream(20).getVideoTracks()[0];
          handlers['user-published']({ uid, videoTrack: { getMediaStreamTrack: () => track } }, 'video');
        } };
      return c;
    } };
})();`;
const TICKET = {kind: 'agora', appid: 'app1', channel: 'ch1', token: 'tok', uid: 4242, printer_uid: 9, encryption: {mode: 'aes-256-gcm2', key: 'k3y', salt: 'c2FsdA=='}};
test('camera: a Settings stream URL plays from the plugin over the cloud and while the printer is offline (KBR-014)', `
  await ready(VIEW({transport: 'cloud', camera_custom: true}));
  await click(byTest('camera'));
  assert(last('lease').camera === true, 'the plugin camera, leased as on the LAN');
  eq(cmds('cloud_camera_sdk'), [], 'not the Anycubic camera');
  await post({type: 'frame', image: PNG});
  await until(() => q('.cam-view img'), 'frame shown');
  await post({type: 'status', data: VIEW({connected: false, state: 'offline', camera_custom: true})});
  await post({type: 'frame', image: PNG});
  await until(() => q('.cam-view img'), 'still playing while the printer is offline');
  await click(byTest('camera'));
  assert(q('.cam-card .oui-camera[data-state="off"]') && byTest('camera'), 'offline, it can be turned on again: ' + text(q('.cam-card')));
`);
test('anycubic cloud camera: Turn on loads the SDK in parts, joins with the ticket, plays the printer; Turn off only leaves', `
  await ready(VIEW({transport: 'cloud'}));
  Object.defineProperty(navigator, 'userAgent', {get: () => 'Mozilla/5.0 (Macintosh)'});   // the Linux CI runner: as on macOS
  const sdk = ${JSON.stringify(FAKE_AGORA)};
  await click(byTest('camera'));
  await until(() => last('cmd', 'cloud_camera_sdk'), 'SDK asked for');
  assert(text(q('.cam-empty')).includes('Connecting to the camera'), 'connecting: ' + text(q('.cam-card')));
  const half = Math.ceil(sdk.length / 2);
  await reply(last('cmd', 'cloud_camera_sdk'), {text: sdk.slice(0, half), parts: 2});
  await until(() => cmds('cloud_camera_sdk').length === 2, 'second part asked for');
  eq(cmds('cloud_camera_sdk').map(m => m.args), [{part: 0}, {part: 1}], 'parts in order');
  await reply(last('cmd', 'cloud_camera_sdk'), {text: sdk.slice(half), parts: 2});
  await until(() => last('cmd', 'cloud_camera'), 'ticket asked for');
  await reply(last('cmd', 'cloud_camera'), ${JSON.stringify(TICKET)});
  await until(() => __agora.calls.some(c => c[0] === 'join'), 'joined');
  eq(__agora.client.cfg, {mode: 'live', codec: 'h264', role: 'host'}, 'client as Anycubic makes it');
  eq(__agora.calls.filter(c => c[0] === 'encryption' || c[0] === 'join'), [['encryption', 'aes-256-gcm2', 'k3y', [115, 97, 108, 116]], ['join', 'app1', 'ch1', 'tok', 4242]],
    'encryption set before the join, salt decoded');
  __agora.client.publishPrinter(5);
  await sleep(300);
  eq(__agora.calls.filter(c => c[0] === 'subscribe'), [], 'another publisher than the printer is not subscribed');
  __agora.client.publishPrinter(9);
  const v = q('[data-test="cam-video"]');
  await until(() => v.videoWidth === 320 && !q('.cam-empty') && !v.classList.contains('cam-hidden'), 'the printer plays');
  assert(text(q('.cam-view .oui-camera-overlay')).includes('Live'), 'marked live');
  await post({type: 'status', data: VIEW({transport: 'cloud', cloud_video: {n: 1, action: 'stopCapture', state: 'pushStopped', code: 200}})});
  assert(!q('.cam-empty'), 'another client stopping it (code 200) is not this page leaving');
  await post({type: 'status', data: VIEW({transport: 'cloud', cloud_video: {n: 2, action: 'stopCapture', state: 'pushStopped', code: null}})});
  await sleep(200);
  assert(!q('.cam-empty'), 'no code is unknown, not the printer stopping');
  await post({type: 'status', data: VIEW({transport: 'cloud', cloud_video: {n: 4, action: 'stopCapture', state: 'pushStopped', code: 11404}})});
  await until(() => q('.cam-empty') && text(q('.cam-empty')).includes('stopped sending video'), 'the printer stopped');
  assert(byTest('cam-retry') && __agora.calls.some(c => c[0] === 'leave'), 'left; Turn on offered');
  await click(byTest('cam-retry'));
  await until(() => cmds('cloud_camera').length === 2, 'a new ticket for a new start');
  eq(cmds('cloud_camera_sdk').length, 2, 'the SDK is loaded once');
  await reply(last('cmd', 'cloud_camera'), ${JSON.stringify(TICKET)});
  await until(() => __agora.calls.filter(c => c[0] === 'join').length === 2, 'joined again');
  await post({type: 'status', data: VIEW({transport: 'cloud', cloud_video: {n: 5, action: 'stopCapture', state: 'pushStopped', code: 11404}})});
  await sleep(200);
  assert(!q('.cam-empty[data-reason="left"]'), 'a report left from the session before this start does not end it');
  __agora.client.handlers['connection-state-change']('DISCONNECTED', 'CONNECTED', 'TOKEN_EXPIRE');
  await until(() => text(q('.cam-empty')).includes('session expired'), 'token expiry says start again: ' + text(q('.cam-card')));
  await click(byTest('cam-retry'));
  await reply(last('cmd', 'cloud_camera'), ${JSON.stringify(TICKET)});
  await until(() => __agora.calls.filter(c => c[0] === 'join').length === 3, 'joined a third time');
  const hiddenAt = __agora.calls.filter(c => c[0] === 'leave').length;
  Object.defineProperty(document, 'hidden', {configurable: true, get: () => true});
  document.dispatchEvent(new Event('visibilitychange'));
  await until(() => __agora.calls.filter(c => c[0] === 'leave').length === hiddenAt + 1, 'a hidden page leaves the channel, like the LAN lease');
  Object.defineProperty(document, 'hidden', {configurable: true, get: () => false});
  document.dispatchEvent(new Event('visibilitychange'));
  await until(() => cmds('cloud_camera').length === 4, 'shown again: a new ticket');
  await reply(last('cmd', 'cloud_camera'), ${JSON.stringify(TICKET)});
  await until(() => __agora.calls.filter(c => c[0] === 'join').length === 4, 'and joined again');
  const leaves = __agora.calls.filter(c => c[0] === 'leave').length;
  await click(byTest('camera'));
  await until(() => q('.cam-card .oui-camera[data-state="off"]'), 'off again');
  eq(__agora.calls.filter(c => c[0] === 'leave').length, leaves + 1, 'Turn off leaves the channel');
  eq(sent().filter(m => m.type === 'cmd' && /stop|video/i.test(m.cmd)), [], 'no stop command to the printer');
  eq(__t.violations, [], 'no CSP violation');
`);
test('anycubic cloud camera: why it cannot play, plainly (no camera, camera type not supported, the cloud refused)', `
  await ready(VIEW({transport: 'cloud'}));
  Object.defineProperty(navigator, 'userAgent', {get: () => 'Mozilla/5.0 (Macintosh)'});   // the Linux CI runner: as on macOS
  window.AgoraRTC = { setLogLevel() {}, disableLogUpload() {}, createClient() { throw new Error('not expected'); } };
  await click(byTest('camera'));
  await reply(last('cmd', 'cloud_camera'), {kind: 'kvs'});
  await until(() => q('.cam-empty[data-reason="kvs"]'), 'kvs');
  assert(text(q('.cam-empty')).includes('camera type isn’t supported') && !byTest('cam-retry'), 'kvs said, no retry: ' + text(q('.cam-empty')));
  await click(byTest('camera'));
  await click(byTest('camera'));
  await reply(last('cmd', 'cloud_camera'), {kind: 'none'});
  await until(() => q('.cam-empty[data-reason="none"]'), 'no camera');
  await click(byTest('camera'));
  await click(byTest('camera'));
  await fail(last('cmd', 'cloud_camera'), 'Bench Kobra is offline on Anycubic Cloud');
  await until(() => q('.cam-empty[data-reason="ticket"]'), 'ticket refused');
  assert(text(q('.cam-empty')).includes('Bench Kobra is offline on Anycubic Cloud') && byTest('cam-retry'), 'the reason and Turn on: ' + text(q('.cam-empty')));
  eq(cmds('cloud_camera_sdk'), [], 'an SDK already there is not asked for again');
`);
test('anycubic cloud camera: on Linux it starts when the web view offers WebRTC, else it says to use LAN mode (GitHub #243)', `
  await ready(VIEW({transport: 'cloud'}));
  let ua = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/605.1.15 (KHTML, like Gecko)';
  Object.defineProperty(navigator, 'userAgent', {get: () => ua});
  window.AgoraRTC = { setLogLevel() {}, disableLogUpload() {}, createClient() { throw new Error('not expected'); } };
  assert(typeof RTCPeerConnection === 'function' && isSecureContext && crypto.subtle, 'this web view offers all three');
  await click(byTest('camera'));
  await until(() => last('cmd', 'cloud_camera'), 'Linux with WebRTC asks for the ticket');
  await reply(last('cmd', 'cloud_camera'), {kind: 'kvs'});
  await until(() => q('.cam-empty[data-reason="kvs"]'), 'the ticket decides, as on macOS');
  await click(byTest('camera'));
  const rtc = window.RTCPeerConnection;
  window.RTCPeerConnection = undefined;
  await click(byTest('camera'));
  await until(() => q('.cam-empty[data-reason="linux"]'), 'no WebRTC on Linux');
  const why = text(q('.cam-empty'));
  assert(why.includes('on Linux') && why.includes('no WebRTC') && why.includes('LAN mode') && !byTest('cam-retry'), 'says why and what works, no retry: ' + why);
  eq(cmds('cloud_camera').length, 1, 'no ticket asked without WebRTC');
  await click(byTest('camera'));
  ua = 'Mozilla/5.0 (Macintosh)';
  await click(byTest('camera'));
  await until(() => q('.cam-empty[data-reason="unsupported"]'), 'elsewhere the general reason stays');
  eq(cmds('cloud_camera').length, 1, 'still no ticket');
  eq(cmds('cloud_camera_sdk'), [], 'and no SDK');
  window.RTCPeerConnection = rtc;
`);
// tdue21 on Orca Cloud: Windows' Kobra Control tab (WebView2, NavigateToString) has WebRTC but is no secure context,
// so no crypto.subtle for the SDK's encrypted join (ui/tests/page/secure-context.mjs). It said "no WebRTC". The same
// reason covers a secure context without crypto.subtle, so the text names neither: it says what to do.
const INSECURE_TAB = `
  const why = text(q('.cam-empty'));
  assert(why.includes('browser features it needs are unavailable') && why.includes('LAN mode'), 'says what is missing, plainly: ' + why);
  assert(why.includes('Settings > Upload bridge') && why.includes('Device tab') && why.includes('printer agents off'), 'and the Device tab route with its setup: ' + why);
  assert(!/no WebRTC|secure context|Web Crypto/.test(why), 'no other reason and no jargon: ' + why);
  assert(!byTest('cam-retry'), 'no Turn on again: it would fail the same way');
  eq(cmds('cloud_camera'), [], 'no ticket asked (it would make the printer stream)');
  eq(cmds('cloud_camera_sdk'), [], 'and no SDK');
`;
const WINDOWS = `Object.defineProperty(navigator, 'userAgent', {get: () => 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Edg/131.0.0.0'});`;
test('anycubic cloud camera: WebRTC outside a secure context says the browser features are missing and how to get the camera, asking for nothing', `
  await ready(VIEW({transport: 'cloud'}));
  ${WINDOWS}
  assert(typeof RTCPeerConnection === 'function', 'WebRTC is there');
  Object.defineProperty(window, 'isSecureContext', {get: () => false, configurable: true});
  await click(byTest('camera'));
  await until(() => q('.cam-empty[data-reason="insecure"]'), 'the reason is the missing browser features');
  ${INSECURE_TAB}
`);
test('anycubic cloud camera: a secure context without crypto.subtle gets the same reason, not one about the context', `
  await ready(VIEW({transport: 'cloud'}));
  ${WINDOWS}
  assert(isSecureContext && typeof RTCPeerConnection === 'function', 'WebRTC and a secure context are there');
  Object.defineProperty(crypto, 'subtle', {get: () => undefined, configurable: true});
  await click(byTest('camera'));
  await until(() => q('.cam-empty[data-reason="insecure"]'), 'the reason is the missing browser features');
  ${INSECURE_TAB}
`);
test('anycubic cloud camera: Stop then Start during the SDK download waits for it; a channel without its key fails plainly', `
  await ready(VIEW({transport: 'cloud'}));
  Object.defineProperty(navigator, 'userAgent', {get: () => 'Mozilla/5.0 (Macintosh)'});
  const sdk = ${JSON.stringify(FAKE_AGORA)};
  await click(byTest('camera'));
  await until(() => last('cmd', 'cloud_camera_sdk'), 'SDK asked for');
  await click(byTest('camera'));   // Turn off while the SDK is on its way
  await until(() => q('.cam-card .oui-camera[data-state="off"]'), 'off');
  await click(byTest('camera'));   // and on again
  await sleep(200);
  eq(cmds('cloud_camera_sdk').length, 1, 'the download on its way is waited for, never asked twice (busy)');
  await reply(last('cmd', 'cloud_camera_sdk'), {text: sdk, parts: 1});
  await until(() => last('cmd', 'cloud_camera'), 'ticket asked for');
  eq(cmds('cloud_camera').length, 1, 'one ticket, for the start that is current');
  await reply(last('cmd', 'cloud_camera'), ${JSON.stringify({...TICKET, encryption: {mode: 'aes-256-gcm2', key: 'k3y', salt: ''}})});
  await until(() => q('.cam-empty[data-reason="nokey"]'), 'no salt: fails at once, not after the 30 s wait');
  assert(text(q('.cam-empty')).includes('encryption key missing'), 'says why: ' + text(q('.cam-empty')));
  eq(__agora.calls.filter(c => c[0] === 'join'), [], 'never joined without encryption');
`);
const AGORA_SDK = await readFile(new URL('../../../src/kobracontrol/ui/agora-rtc.min.js', import.meta.url), 'utf8');
test('anycubic cloud camera: the shipped Agora SDK runs in the page from its parts, under the CSP, without reaching the network', `
  await ready(VIEW({transport: 'cloud'}));
  Object.defineProperty(navigator, 'userAgent', {get: () => 'Mozilla/5.0 (Macintosh)'});
  const sdk = ${JSON.stringify(AGORA_SDK)};
  const PART = 256 * 1024, parts = Math.ceil(sdk.length / PART);
  await click(byTest('camera'));
  for (let i = 0; i < parts; i++) {
    await until(() => cmds('cloud_camera_sdk').length === i + 1, 'part ' + i);
    await reply(last('cmd', 'cloud_camera_sdk'), {text: sdk.slice(i * PART, (i + 1) * PART), parts});
  }
  await until(() => last('cmd', 'cloud_camera'), 'ticket asked for once the SDK ran');
  eq(window.AgoraRTC.VERSION, '4.25.0', 'the SDK defined AgoraRTC');
  assert(typeof window.AgoraRTC.createClient === 'function', 'createClient');
  await reply(last('cmd', 'cloud_camera'), {kind: 'kvs'});
  await sleep(500);
  eq(__t.violations, [], 'no CSP violation (nothing fetched on load)');
  eq(__t.errors, [], 'no page error');
`);
test('diagnostics: says what the web view offers the cloud camera', `
  await ready(VIEW());
  await tab('settings');
  const line = text(byTest('diag-webrtc'));
  assert(/RTCPeerConnection (yes|no) · isSecureContext (yes|no) · crypto\.subtle (yes|no)/.test(line), line);
`);
test('anycubic cloud: the ACE loads, unloads, edits slots, auto-feeds and dries; no reported amount is unknown, never Low or 0%', `
  const slots = SLOTS().map(s => ({...s, activity: '', percent: null, weight: null}));
  await ready(VIEW({transport: 'cloud', slots, loaded_slot: -1, can: {pause: false, resume: false, stop: false, move: false, heat: false, feed: true, dry: true, print: true},
    profile: {known: true, verified: false, name: 'Anycubic Kobra S1', mode_id: '20025', single_client: true}}));
  const states = qa('.kc-slot [data-test="slot-state"]').map(text);
  assert(!states.includes('Low'), 'no Low on a slot the cloud gives no amount for: ' + states);
  const amounts = qa('.kc-slot .oui-slot-amount').map(text);
  assert(amounts.length && amounts.every(a => !a.includes('0%')), 'no 0% on any slot card: ' + amounts);
  eq(text(q('[data-slot="4"] .oui-slot-amount')), 'weight unknown', 'the amount is unknown');
  const spool = q('[data-slot="4"] .oui-spool');
  eq([spool.dataset.level, spool.hasAttribute('data-unknown')], ['1', true], 'the full reel in the slot colour with the unknown badge');
  await click(q('[data-feed="4"]')); await yes();
  await until(() => cmds('slot_feed').length, 'feed sent');
  eq(cmds('slot_feed').map(m => m.args), [{slot: 4}], 'Feed goes to the plugin');
  await click(q('input#auto-0'));
  await until(() => cmds('auto_feed').length, 'auto feed sent');
  eq(cmds('auto_feed').map(m => m.args), [{ace: 0, on: true}], 'auto-feed over the cloud');
  assert(!q('[data-dry-start="0"]').disabled, 'drying can start');
  await click(q('[data-dry-start="0"]')); await yes();
  eq(cmds('dry_start').length, 1, 'drying over the cloud');
  assert(q('[data-move="x+"]').disabled, 'moves shown, off');
  assert(q('[data-set="nozzle"]').disabled && q('input#fan').disabled, 'no heating or fan while idle');
  assert(text(byTest('busy-why')).includes('Over Anycubic Cloud, temperatures and the fan change only during a print'), 'says why: ' + text(byTest('busy-why')));
  eq(text(byTest('light-experimental')), 'Experimental over Anycubic Cloud: if the light doesn’t change, it isn’t supported on your printer yet.', 'the light is marked experimental while idle too');
  assert(!q('[data-light="on"]').disabled, 'the light works while idle');
`);
test('anycubic cloud: temperatures, fan, speed and drying off until confirmed, each saying why; the light stays, marked experimental', `
  await ready(PRINTING({transport: 'cloud', unconfirmed: ['heat', 'dry'], can: {pause: true, resume: false, stop: true, move: false, heat: false, feed: false, dry: false, print: false},
    profile: {known: true, verified: false, name: 'Anycubic Kobra S1', mode_id: '20025', single_client: true}}));
  const heatWhy = 'Over Anycubic Cloud, temperature, fan and speed changes are off until they are confirmed on a real printer';
  const dryWhy = 'Over Anycubic Cloud, ACE drying is off until it is confirmed on a real printer';
  assert(q('[data-set="nozzle"]').disabled && q('input#fan').disabled, 'heaters and fan off');
  eq([q('[data-set="nozzle"]').title, q('[data-focus-key="fan"]').title, q('[data-focus-key="speed"]').title], [heatWhy, heatWhy, heatWhy], 'each says why in its tooltip');
  eq(q('[data-focus-key="speed"]').disabled, true, 'the speed (order 6) is off too');
  eq([q('[data-dry-start="0"]').disabled, q('[data-dry-start="0"]').title], [true, dryWhy], 'drying off, saying why');
  const why = text(byTest('busy-why'));
  assert(why.includes(heatWhy) && why.includes(dryWhy), 'the page says both: ' + why);
  assert(!q('[data-light="on"]').disabled && byTest('light-experimental'), 'the light stays, marked experimental');
`);
test('status: the printer picture is the printer\'s own model, LAN or cloud; an unknown model gets a neutral one', `
  const prof = (name, mode_id) => ({known: !!mode_id, verified: false, name, mode_id, single_client: true});
  await ready(VIEW());
  assert(byTest('printer-figure') && !byTest('printer-sketch'), 'the Kobra X: its photo, with the spools');
  const cases = [
    [{profile: prof('Anycubic Kobra 3 Max', '20026'), transport: 'cloud'}, 'bed', 'Kobra 3 Max'],
    [{profile: prof('Anycubic Kobra 3', '20024')}, 'bed', 'Kobra 3'],
    [{profile: prof('Anycubic Kobra 3 V2', '20027')}, 'bed', 'Kobra 3 V2'],
    [{profile: prof('Anycubic Kobra S1', '20025')}, 'box', 'Kobra S1'],
    [{profile: prof('Anycubic Kobra S1 Max', '20029'), transport: 'cloud'}, 'box', 'Kobra S1 Max'],
    [{profile: prof('Anycubic Kobra 2 Max', '20023'), transport: 'cloud'}, 'bed', 'Kobra 2 Max'],
    [{profile: prof('Anycubic Kobra X', '20030'), transport: 'cloud'}, null, ''],
    [{profile: prof('Photon Mono', ''), model: 'Photon Mono'}, 'generic', 'Photon Mono'],
    [{profile: undefined, model: ''}, 'generic', ''],
    [{profile: prof('', ''), model: 'Kobra X'}, null, ''],
  ];
  for (const [extra, kind, name] of cases) {
    await post({type: 'status', data: VIEW(extra)});
    await settle();
    const sketch = byTest('printer-sketch');
    if (kind === null) { assert(byTest('printer-figure') && !sketch, 'the Kobra X photo over the cloud too'); continue; }
    assert(sketch && !byTest('printer-figure'), name + ': a drawing, not the Kobra X photo');
    eq(sketch.getAttribute('data-kind'), kind, name + ' shape');
    eq(sketch.getAttribute('role'), 'img', 'an image');
    assert(sketch.getAttribute('aria-label').startsWith(name || 'The printer'), 'labelled with its model: ' + sketch.getAttribute('aria-label'));
    eq(text(byTest('printer-sketch-name')), name, 'its name under it');
    const box = sketch.closest('.oui-job-thumb').getBoundingClientRect(), pic = sketch.getBoundingClientRect();
    assert(pic.height <= box.height + 0.5 && pic.width <= box.width + 0.5, name + ' fits the picture box: ' + pic.width + 'x' + pic.height);
  }
  await post({type: 'status', data: VIEW({profile: prof('Anycubic Kobra S1', '20025')})});
  await settle();
  const dots = qa('[data-test="printer-sketch"] [data-figure-slot]');
  eq(dots.length, 4, 'the four print head slots, as on the Kobra X photo');
  eq(dots[0].getAttribute('data-colors'), '#3e63dd', 'coloured like the slot card');
  assert(dots[1].hasAttribute('data-empty'), 'an empty slot is drawn empty');
`);
test('anycubic cloud with rinkhals: moves, the fan and the camera through Rinkhals at the LAN address, said in the tag and banner', `
  await ready(VIEW({transport: 'cloud', rinkhals_host: '192.168.1.50', unconfirmed: ['heat', 'dry'],
    can: {pause: false, resume: false, stop: false, move: true, heat: false, feed: true, dry: false, print: true},
    profile: {known: true, verified: false, name: 'Anycubic Kobra S1', mode_id: '20025', single_client: true}}));
  eq(text(byTest('cloud-tag')), 'Anycubic Cloud + Rinkhals', 'tag in the page header');
  const banner = text(byTest('cloud-banner'));
  assert(banner.includes('Prints, files, the ACE and the light go through Anycubic Cloud') && banner.includes('Moves, the fan and the camera go through Rinkhals at 192.168.1.50')
    && !banner.includes('LAN mode'), 'the banner says which path does what: ' + banner);
  assert(!q('[data-move="x+"]').disabled && !q('input#fan').disabled, 'moves and the fan while idle');
  assert(q('[data-set="nozzle"]').disabled, 'heating stays off');
  assert(byTest('camera') && !text(q('.cam-card')).includes('through Anycubic Cloud'), 'the LAN camera, not the cloud one: ' + text(q('.cam-card')));
  await click(byTest('camera'));
  await until(() => last('lease') && last('lease').camera === true, 'the plugin streams the camera');
  eq(cmds('cloud_camera'), [], 'no cloud camera asked');
`);
test('anycubic cloud: on the LAN there is no tag and Pause asks nothing', `
  await ready(PRINTING());
  eq([byTest('cloud-tag'), byTest('cloud-banner')], [null, null], 'no tag, no cloud banner');
  assert(q('[data-move="x+"]') && q('[data-set="nozzle"]') && byTest('camera'), 'the LAN controls are there');
  await click(byTest('pause'));
  eq(cmds('pause').length, 1, 'sent at once');
`);

test('rinkhals: a tag in the header, a LAN-mode note while print start is refused, the controls stay', `
  await ready(VIEW({transport: 'rinkhals', lan_mode: false, can: {pause: false, resume: false, stop: false, move: true, heat: true, feed: true, dry: true, print: false},
    profile: {known: true, verified: false, name: 'Anycubic Kobra S1', mode_id: '20025', single_client: true}}));
  eq(text(byTest('rinkhals-tag')), 'Rinkhals', 'tag in the page header');
  eq(byTest('cloud-tag'), null, 'not the cloud tag');
  const note = text(byTest('rinkhals-lan'));
  assert(note.includes('Print start needs LAN mode') && note.includes('Settings > Network > LAN mode'), 'the LAN-mode note: ' + note);
  assert(q('[data-move="x+"]') && q('[data-set="nozzle"]') && byTest('camera'), 'moves, heating and the camera are there');
  eq([byTest('rename'), byTest('assist')], [null, null], 'no LAN-only rename or Print Assist');
  await tab('files');
  await until(() => last('cmd', 'files'), 'files asked');
  assert(byTest('rinkhals-lan'), 'the note on Files too');
  eq(byTest('busy-banner'), null, 'no second banner saying the printer is busy');
  await tab('dash');
  await post({type: 'status', data: VIEW({transport: 'rinkhals', lan_mode: true})});
  await until(() => !byTest('rinkhals-lan'), 'note gone in LAN mode');
  eq(text(byTest('rinkhals-tag')), 'Rinkhals', 'the tag stays');
`);
test('rinkhals: heating and drying off until confirmed, saying why once; moves, the fan and the light stay', `
  await ready(VIEW({transport: 'rinkhals', lan_mode: true, unconfirmed: ['heat', 'dry'], can: {pause: false, resume: false, stop: false, move: true, heat: false, feed: true, dry: false, print: true},
    profile: {known: true, verified: false, name: 'Anycubic Kobra S1', mode_id: '20025', single_client: true}}));
  const off = 'Through Rinkhals, nozzle and bed heating and ACE drying are off until they are confirmed on a real printer';
  eq([q('[data-set="nozzle"]').disabled, q('[data-set="nozzle"]').title, q('[data-set="bed"]').title], [true, off, off], 'heaters off, saying why');
  eq([q('[data-dry-start="0"]').disabled, q('[data-dry-start="0"]').title], [true, off], 'drying off, saying why');
  eq(text(byTest('busy-why')).split(off).length, 2, 'said once on the page: ' + text(byTest('busy-why')));
  assert(!q('[data-move="x+"]').disabled && !q('input#fan').disabled && !q('input#light').disabled && !byTest('light-experimental'), 'moves, the fan and the light stay; no cloud note');
`);

test('anycubic cloud: Files lists the cloud storage, prints without options, no time-lapses', `
  await ready(VIEW({transport: 'cloud', can: {pause: false, resume: false, stop: false, move: false, heat: false, feed: false, print: true}}));
  await tab('files');
  await until(() => last('cmd', 'files'), 'files asked');
  eq(qa('[data-test="files-lists"] [data-list]').map(b => text(b)), ['Anycubic Cloud', 'Printer', 'USB stick'], 'cloud storage, the printer and its USB stick; no time-lapses');
  eq(last('cmd', 'files').args, {}, 'the cloud storage first');
  eq(text(byTest('disk')), 'Anycubic Cloud', 'says which storage');
  await reply(last('cmd', 'files'), {files: [{name: 'cover.gcode', size: 2048, timestamp: 1764600000}]});
  await click(fileRow('cover.gcode'));
  await reply(last('cmd', 'file_details'), {name: 'cover.gcode', thumbnail: null});
  await until(() => byTest('print-start'), 'print button');
  assert(byTest('print-options').disabled && text(byTest('options-cloud')) === 'Not available over Anycubic Cloud', 'print options off: the cloud order takes none');
  eq(qa('[data-test="print-options"] input[data-opt]').filter(i => i.checked).map(i => i.dataset.opt), [], 'the switches show off: none applies');
  await click(byTest('print-start')); await yes();
  eq(cmds('file_print').map(m => m.args.name), ['cover.gcode'], 'printed by name');
  const opts = ${JSON.stringify(CLOUD_OPTIONS)};
  eq(Object.fromEntries(Object.keys(opts).map(k => [k, last('cmd', 'file_print').args[k]])), opts, 'every option off, as the print window has them over the cloud (print_features)');
  await reply(last('cmd', 'file_print'), {started: 'cover.gcode'});
  await click(q('[data-test="files-lists"] [data-list="usb"]'));
  await until(() => cmds('files').length === 2, 'the USB stick asked');
  eq(last('cmd', 'files').args, {place: 'usb'}, 'the USB list names its place');
  eq(text(byTest('disk')), 'USB stick', 'says which storage');
  await reply(last('cmd', 'files'), {files: [{name: 'stick.gcode', size: 10, timestamp: 1764600000}]});
  await click(fileRow('stick.gcode'));
  await reply(last('cmd', 'file_details'), {name: 'stick.gcode', thumbnail: null});
  await until(() => byTest('print-start'), 'print button for a USB file');
  await click(byTest('print-start')); await yes();
  eq(last('cmd', 'file_print').args.place, 'usb', 'printed from the stick');
  eq(last('cmd', 'file_print').args.revision, [10, 1764600000], 'USB keeps its two-field revision');
  await reply(last('cmd', 'file_print'), {started: 'stick.gcode'});
  await click(q('[data-test="files-lists"] [data-list="printer"]'));
  await until(() => cmds('files').length === 3, 'the printer asked');
  eq(last('cmd', 'files').args, {place: 'printer'}, 'the printer list names its place');
`);
test('anycubic cloud: the print options the cloud lists for the model are offered and sent; the others stay off (#235)', `
  await connect(); await post(CONFIG({settings: {...SETTINGS, auto_leveling: true, vibration_compensation: false, flow_calibration: true, timelapse: true}}));
  const cloudView = features => VIEW({transport: 'cloud', features, can: {pause: false, resume: false, stop: false, move: false, heat: false, feed: false, print: true}});
  const none = {auto_leveling_support: false, vibration_compensation_support: false, flow_calibration_support: false, camera_timelapse_support: false};
  await post({type: 'status', data: cloudView(none)});
  await tab('files');
  await until(() => last('cmd', 'files'), 'files asked');
  await reply(last('cmd', 'files'), {files: [{name: 'cover.gcode', size: 2048, timestamp: 1764600000}]});
  await click(fileRow('cover.gcode'));
  await reply(last('cmd', 'file_details'), {name: 'cover.gcode', thumbnail: null});
  await until(() => byTest('print-start'), 'print button');
  assert(byTest('print-options').disabled && byTest('options-cloud'), 'none listed yet: off, with the reason');
  // getPrintOption answers after the file was chosen: leveling and time-lapse for this model, not vibration or flow
  await post({type: 'status', data: cloudView({...none, auto_leveling_support: true, camera_timelapse_support: true})});
  await until(() => !byTest('print-options').disabled, 'the options turn on');
  eq(byTest('options-cloud'), null, 'no "not available" note any more');
  eq(qa('[data-test="print-options"] input[data-opt]').map(i => i.dataset.opt), ['auto_leveling', 'timelapse'], 'only the listed options');
  eq([q('input#opt-level').checked, q('input#opt-tl').checked], [true, true], 'each starts from its setting');
  await click(q('input#opt-tl'));
  await post({type: 'status', data: cloudView({...none, auto_leveling_support: true, camera_timelapse_support: true, flow_calibration_support: 'yes'})});
  await settle();
  eq([q('input#opt-tl').checked, q('input#opt-flow')], [false, null], 'a status update keeps what the user set; only true counts as listed');
  await click(byTest('print-start')); await yes();
  eq(Object.fromEntries(['auto_leveling', 'vibration_compensation', 'flow_calibration', 'timelapse'].map(k => [k, last('cmd', 'file_print').args[k]])),
    {auto_leveling: true, vibration_compensation: false, flow_calibration: false, timelapse: false}, 'the listed options as set, the others off');
  await reply(last('cmd', 'file_print'), {started: 'cover.gcode'});
  await until(() => !byTest('print-panel'), 'panel closes when printing');
  // all four listed (a Kobra S1): every switch, and each sent as set
  await post({type: 'status', data: cloudView({auto_leveling_support: true, vibration_compensation_support: true, flow_calibration_support: true, camera_timelapse_support: true})});
  await click(fileRow('cover.gcode'));
  await reply(last('cmd', 'file_details'), {name: 'cover.gcode', thumbnail: null});
  await until(() => byTest('print-start') && q('input#opt-vib'), 'all four switches');
  eq(qa('[data-test="print-options"] input[data-opt]').map(i => [i.dataset.opt, i.checked]),
    [['auto_leveling', true], ['vibration_compensation', false], ['flow_calibration', true], ['timelapse', true]], 'every switch from the settings');
  await click(q('input#opt-vib'));
  await click(byTest('print-start')); await yes();
  eq(Object.fromEntries(['auto_leveling', 'vibration_compensation', 'flow_calibration', 'timelapse'].map(k => [k, last('cmd', 'file_print').args[k]])),
    {auto_leveling: true, vibration_compensation: true, flow_calibration: true, timelapse: true}, 'every option as set');
`);
test('settings: Setup guide opens the start wizard; already open is said plainly', `
  await ready();
  await tab('settings');
  await click(q('.oui-settings-link[data-section="needs-h"]'));
  const btn = byTest('open-wizard');
  assert(btn && text(q('#guide-h')).includes('Setup guide'), 'a Setup guide section: ' + (q('#guide-h') && text(q('#guide-h'))));
  await click(btn);
  await reply(last('open_wizard'), {opened: true});
  eq(sent().filter(m => m.type === 'open_wizard').length, 1, 'asked once');
  await click(btn);
  await reply(last('open_wizard'), {opened: false});
  assert(toasts().includes('already open'), 'says it is already open: ' + toasts());
`);
test('settings: Save diagnostics shows where the report is and opens its folder', `
  await ready();
  await tab('settings');
  await click(q('.oui-settings-link[data-section="needs-h"]'));
  assert(text(q('#diag-h')).includes('Passwords, tokens, serial numbers and addresses are hidden'), 'says what is in it');
  eq(byTest('diag-open'), null, 'no folder before a report');
  await click(byTest('diag-save'));
  await reply(last('cmd', 'diagnostics'), {path: '/tmp/kc/diagnostics/kobracontrol-diagnostics-1.txt', folder: '/tmp/kc/diagnostics', text: 'x'});
  await until(() => byTest('diag-path'), 'path shown');
  assert(text(byTest('diag-path')).includes('/tmp/kc/diagnostics/kobracontrol-diagnostics-1.txt'), 'path: ' + text(byTest('diag-path')));
  await click(byTest('diag-open'));
  eq(cmds('open_diagnostics').length, 1, 'opens the folder');
`);

test('upload bridge: a print from OrcaSlicer waits for Start; refused while the printer is busy', `
  await ready(VIEW({bridge_pending: {id: 'p1', name: 'cube.gcode', at: 1700000000}}));
  assert(text(byTest('bridge-pending')).includes('cube.gcode'), 'shown: ' + text(byTest('bridge-pending')));
  await click(byTest('bridge-start'));
  const m = last('cmd', 'bridge_start');
  eq(m.args, {id: 'p1'}, 'start carries the request id');
  await reply(m, {started: 'cube.gcode'});
  await post({type: 'status', data: PRINTING({bridge_pending: {id: 'p2', name: 'next.gcode', at: 1700000000}})});
  eq(byTest('bridge-start').disabled, true, 'no Start while printing');
  assert(text(byTest('bridge-pending')).includes('idle'), 'says why');
  await click(byTest('bridge-cancel'));
  eq(last('cmd', 'bridge_cancel').args, {id: 'p2'}, 'cancel');
  await reply(last('cmd', 'bridge_cancel'), {cancelled: true});
  await post({type: 'status', data: PRINTING()});
  eq(byTest('bridge-pending'), null, 'gone when none waits');
`);

test('settings: the language choice is posted; the version shows; the Spooler hint is there', `
  await ready(VIEW());
  await tab('settings');
  assert(text(byTest('version')).includes('Kobra Control 0.1.0'), 'version: ' + text(byTest('version')));
  await post(REQS());   // the plugin sends it with every config
  assert(text(q('.sv')).includes('Spooler detected'), 'Spooler hint');
  await pick(byTest('lang'), 'Português (Brasil)');
  eq(last('ui_language').value, 'pt-BR', 'choice posted');
  assert(text(q('[data-tab="dash"]')) === 'Painel', 'page switched to Portuguese: ' + text(q('[data-tab="dash"]')));
`);

// ------------------------------------------------------------------ language, theme, general
test('pt-BR: the page follows the host language and has no leftover English in the main surfaces', `
  await ready(VIEW());
  eq(qa('[data-tab]').map(text), ['Painel', 'Estoque', 'Arquivos', 'Ajustes'], 'tabs');
  eq(statusText(), 'Pronta', 'state');
  assert(text(byTest('link')) === 'Conectada', 'pill');
  eq(qa('.ace-g').map(text), ['ACE 1', 'Suporte de carretel'], 'groups');
  assert(text(q('[data-slot="3"]')).includes('Carregado') && q('[data-slot="3"] [data-test="slot-state"]').title === 'Carregado na cabeça de impressão', 'slot state: ' + text(q('[data-slot="3"]')));
  assert(text(byTest('job-card')).includes('Envie um trabalho pelo OrcaSlicer') && text(byTest('job-files')) === 'Abrir Arquivos', 'what to do next: ' + text(byTest('job-card')));
  await post({type: 'status', data: PRINTING()});
  assert(text(q('[data-test="pause"]')) === 'Pausar', 'buttons');
  eq(q('[data-move="x+"]').title, 'Movimentos ficam disponíveis com a impressora parada ou pausada', 'why a control is off: ' + q('[data-move="x+"]').title);
  await click(q('[data-test="stop"]'));
  assert(dialogText().includes('Parar a impressão'), 'dialog in Portuguese: ' + dialogText()); await no();
`, { lang: 'pt-BR' });

test('pt-BR: the first-run states are translated', `
  await until(() => last('hello'));
  await fail(last('hello'), 'x', {no_certificate: true});
  assert(text(byTest('first-run-cert')).includes('Certificado necessário') && text(byTest('find-cert')).includes('Procurar certificado'), 'cert: ' + text(byTest('first-run-cert')));
`, { lang: 'pt-BR' });

test('the page never shows U1 wording', `
  await ready(PRINTING());
  const bad = /\\bU1\\b|toolhead|Snapmaker|Moonraker|Klipper|extended firmware|purifier/i;   // the U1 terms; the G-code console (Rinkhals, opt-in in Settings) may be named
  for (const name of ['dash', 'stock', 'files', 'settings']) {
    await tab(name);
    const shown = qa('[role=tabpanel]').filter(m => m.offsetParent).map(text).join(' ');
    assert(!bad.test(shown), name + ': ' + (shown.match(bad) || [''])[0]);
  }
  assert(!q('[data-tab="console"]'), 'no Console tab');
  assert(!bad.test(text(q('.oui-appbar'))), 'header');
`);

test('the boot block is the one the code reads; icons are compiled in, not injected', `
  assert(document.getElementById('kobra-boot'), 'kobra-boot exists');
  assert(!document.getElementById('kobra-icons'), 'no injected icon map');
  assert(!document.getElementById('u1-boot') && !document.getElementById('u1-icons'), 'no u1 ids');
  assert(qa('svg.oui-icon').length > 3, 'icons are drawn from the shared set');
`);

test('theme follows the host colour while the page runs', `
  const root = document.documentElement;
  root.style.setProperty('--orca-bg', '#f4f4f4');
  await until(() => !root.classList.contains('orca-dark'), 'light', 15000);
  root.style.setProperty('--orca-bg', '#151515');
  await until(() => root.classList.contains('orca-dark'), 'dark after the host changed', 15000);
  eq(getComputedStyle(document.body).backgroundColor, 'rgb(36, 36, 40)', 'OrcaSlicer’s own dark grey: the page is not tinted with the plugin colour');
  root.style.setProperty('--orca-bg', '#f4f4f4');
  await until(() => !root.classList.contains('orca-dark'), 'light again', 15000);
  eq(getComputedStyle(document.body).backgroundColor, 'rgb(240, 240, 240)', 'and its light grey');
`);

test('keyboard focus and typed values survive status refreshes', `
  await ready(PRINTING());
  q('#temp-nozzle').focus();
  await type(q('#temp-nozzle'), '215');
  for (let i = 0; i < 3; i++) await post({type: 'status', data: PRINTING({nozzle_temp: 200 + i})});
  assert(document.activeElement === q('#temp-nozzle'), 'focus stays in the field');
  eq(q('#temp-nozzle').value, '215', 'typed value stays');
  q('[data-test="pause"]').focus();
  await post({type: 'status', data: PRINTING({elapsed_s: 5000})});
  assert(document.activeElement === q('[data-test="pause"]'), 'focus stays on the button');
`);

test('the tabs switch panels and the lease follows the visible tab', `
  await ready(VIEW());
  await tab('stock'); assert(byTest('stock-head').offsetParent && !byTest('job-card').offsetParent, 'stock panel');
  await until(() => last('lease').stock !== undefined && last('lease').camera === false, 'no camera lease off the dashboard');
  await tab('files'); assert(byTest('files-head').offsetParent, 'files panel');
  await tab('settings'); assert(q('#conn-h'), 'settings panel');
  await tab('dash'); assert(byTest('job-card') && byTest('job-card').offsetParent, 'dashboard panel');
  assert(last('lease').stock !== undefined, 'lease has the stock flag');
`);

for (const width of [1040, 720, 420]) {
  test(`no tab scrolls sideways at ${width} px, the hidden (i) bubbles included`, `
  await ready(PRINTING({assist: ASSIST, storage: {total: 8000, used: 2000}}));
  await reply(last('cmd', 'stock'), STOCK());
  await reply(last('cmd', 'spools'), {spools: ROWS, bindings: {}});
  for (const view of ['dash', 'stock', 'files', 'settings']) {
    await tab(view);
    if (view === 'files') { await reply(last('cmd', 'files'), {files: [{name: 'benchy.gcode', size: 4200000, timestamp: 1700000000}]}); await click(fileRow('benchy.gcode')); }
    const wide = qa('body *').filter(e => { const r = e.getBoundingClientRect(); return r.width && r.right > innerWidth + 1 && getComputedStyle(e).position !== 'fixed' && !e.closest('.sc-wrap, .oui-files-scroll, .oui-table-wrap, .oui-truncate'); })   // not what scrolls or is cut with an ellipsis inside its own box
      .slice(0, 4).map(e => e.tagName + '.' + String(e.className).slice(0, 40));
    eq([document.documentElement.scrollWidth <= innerWidth, wide], [true, []], view + ' at ' + innerWidth + ' px');
  }
`, { size: [width, 900] });
}

test('one main landmark holds the four tab panels, each with its page header first', `
  await ready(VIEW());
  eq(qa('main').length, 1, 'one main');
  eq(qa('main [role=tabpanel]:not(.oui-settings-body)').map(p => p.getAttribute('aria-labelledby')), ['oui-tab-dash', 'oui-tab-stock', 'oui-tab-files', 'oui-tab-settings'], 'the tab panels are inside it');
  assert(!q('[data-view="files"]').firstElementChild, 'Files is not there, and asks the printer nothing, until its tab is opened');
  eq(cmds('files'), [], 'no file list asked on the Dashboard');
  for (const view of ['dash', 'stock', 'files']) { await tab(view); assert(q('[data-view="' + view + '"]').firstElementChild.classList.contains('oui-pagehead'), view + ': page header first'); }
  // the page's messages sit under the header of the tab that is open
  await post({type: 'offline', error: 'mqtt lost'});
  for (const view of ['dash', 'stock', 'files', 'settings']) {
    await tab(view);
    assert(q('#kc-why').offsetParent && q('[data-view="' + view + '"]').contains(q('#kc-why')), view + ': the banner is on this tab');
    eq(qa('#kc-why').length, 1, view + ': once');
  }
`);

test('Stop is offered whenever the printer allows it; Skip objects only for a running print', `
  await ready(VIEW({can: {pause: false, resume: false, stop: true, move: true, heat: true, feed: true, print: false}}));
  assert(!q('[data-test="stop"]').disabled && !byTest('skip-open') && !byTest('pause'), 'stop on, nothing to skip or pause');
  await post({type: 'status', data: PRINTING()});
  assert(!byTest('skip-open').disabled, 'there while printing');
`);

test('filament use: recently checked entries show beside what is still to check, without opening Review', `
  await ready(VIEW());
  await until(() => last('cmd', 'usage'));
  await reply(last('cmd', 'usage'), USAGE({unconfirmed: [{...ENTRY, id: 'next', file: 'gcodes/cube.gcode'}],
    acknowledged: [{...ENTRY, acknowledged_at: 1794300000}], acknowledged_total: 1}));
  assert(!q('[data-ack]'), 'Review is closed');
  assert(text(byTest('usage-recent')).includes('Recently checked (1 in total)'), 'history shown: ' + text(byTest('usage-card')));
  await click(q('[data-test="usage-recent"] summary'));
  assert(text(byTest('usage-recent')).includes('benchy.gcode') && text(byTest('usage-recent')).includes('ACE 1 · Slot 2'), 'entry listed: ' + text(byTest('usage-recent')));
`);

// Spanish, German, Simplified Chinese, Polish and Russian: the page follows OrcaSlicer's code (es_ES, de_DE, zh_CN, zh_TW, pl_PL, ru_RU), the main
// surfaces and a confirmation read in that language, and Settings can switch to another one by its native name.
for (const [lang, host, D] of [['es', 'es_ES', es], ['de', 'de_DE', de], ['zh-CN', 'zh_CN', zhCN], ['zh-CN', 'zh_TW', zhCN], ['pl', 'pl_PL', pl], ['ru', 'ru_RU', ru]]) {
  const T = JSON.stringify(D);
  test(`${lang} (host ${host}): the page follows the host language; tabs, state, slots, buttons and the stop dialog are translated`, `
const D = ${T};
await ready(VIEW());
eq(document.documentElement.lang, '${lang}', 'html lang');
eq(qa('[data-tab]').map(text), [D['nav.dash'], D['nav.stock'], D['nav.files'], D['nav.settings']], 'tabs');
eq(statusText(), D['status.state.idle'], 'state');
eq(text(byTest('link')), D['link.connected'], 'pill');
eq(qa('.ace-g').map(text), ['ACE 1', D['ace.head']], 'groups');
assert(text(q('[data-slot="3"]')).includes(D['slot.loadedHere']), 'slot state: ' + text(q('[data-slot="3"]')));
await post({type: 'status', data: PRINTING()});
eq(text(q('[data-test="pause"]')), D['act.pause'], 'pause button');
await click(q('[data-test="stop"]'));
assert(dialogText().includes(D['confirm.stop.title']) && dialogText().includes('Bench Kobra'), 'stop dialog: ' + dialogText()); await no();
`, { lang: host });
}
for (const [lang, D, name] of [['es', es, 'Español'], ['de', de, 'Deutsch'], ['zh-CN', zhCN, '简体中文'], ['pl', pl, 'Polski'], ['ru', ru, 'Русский']]) {
  test(`${lang}: chosen in Settings over an English OrcaSlicer, posted and applied`, `
const D = ${JSON.stringify({ dash: D['nav.dash'], fr: D['fr.cert.title'] })};
await ready(VIEW());
await tab('settings');
await pick(byTest('lang'), '${name}');
eq(last('ui_language').value, '${lang}', 'choice posted');
eq(text(q('[data-tab="dash"]')), D.dash, 'page switched');
eq(document.documentElement.lang, '${lang}', 'html lang');
`);
  test(`${lang}: kept as the plugin's saved choice; first-run certificate state translated`, `
const D = ${JSON.stringify({ fr: D['fr.cert.title'], find: D['cert.find'] })};
await until(() => last('hello'));
await fail(last('hello'), 'x', {no_certificate: true});
assert(text(byTest('first-run-cert')).includes(D.fr) && text(byTest('find-cert')).includes(D.find), 'cert: ' + text(byTest('first-run-cert')));
`, { lang: 'en', pref: lang });
}
for (const lang of ['en', 'pt-BR', 'es', 'de', 'zh_CN', 'pl_PL', 'ru_RU']) {
  test(`files (${lang}): the selection bar and the print options fit inside the browser`, `
await ready(VIEW());
await tab('files');
await reply(last('cmd', 'files'), {files: [{name: 'benchy.gcode', size: 4200000, timestamp: 1700000000}]});
await until(() => fileRow('benchy.gcode'), 'listed');
await click(fileRow('benchy.gcode'));
await reply(last('cmd', 'file_details'), DETAILS());
await until(() => byTest('mat-warn'), 'details');
const inside = (el, box, what) => { const r = el.getBoundingClientRect(), c = box.getBoundingClientRect();
  assert(r.width > 0 && r.left >= c.left - 0.5 && r.right <= c.right + 0.5, what + ' clipped: ' + JSON.stringify([r.left, r.right, c.left, c.right])); };
for (const b of qa('button', filesBar())) inside(b, filesBar(), 'bar button ' + text(b));
const detail = q('[data-view="files"] .oui-files-detail');
for (const el of [byTest('print-start'), ...qa('.fv-opt', detail), ...qa('[data-mat]', detail)]) inside(el, detail, text(el).slice(0, 30));
// the picture is above the name and the facts, never over them (the detail scrolls when it is taller than the browser)
const pic = q('.oui-files-preview', detail).getBoundingClientRect(), name = q('.oui-files-detailname', detail).getBoundingClientRect();
assert(pic.bottom <= name.top + 0.5, 'the picture ends before the name: ' + pic.bottom + ' / ' + name.top);
assert(document.documentElement.scrollWidth <= innerWidth, 'no sideways scroll');
`, { lang });
}
// The foundation's InputNumber reads only the locale's decimal sign: in de/es/pt-BR a typed or pasted "100.4" became
// 1004 (over the limit, or a different temperature). Typed and pasted, it must read as 100.4 and heat to 100 °C.
for (const lang of ['en', 'pt_BR', 'es_ES', 'de_DE', 'zh_CN', 'pl_PL', 'ru_RU']) {
  test(`decimal input (${lang}): "100.4" typed or pasted into a target heats to 100 °C, never 1004`, `
await ready(VIEW());
const field = q('#temp-nozzle');
await type(field, '100.4');
await click(q('[data-set="nozzle"]'));
assert(dialogOpen() && text(q('[data-dlg="yes"]')).includes('100') && !dialogText().includes('1004'), 'typed: ' + field.value + ' / ' + dialogText());
await yes();
eq(cmds('set_temp').map(m => m.args), [{nozzle: 100}], 'typed value sent');
await reply(last('cmd', 'set_temp'), true);
await type(field, '');
field.focus();
const data = new DataTransfer();
data.setData('text/plain', '100.4');
field.dispatchEvent(new ClipboardEvent('paste', {clipboardData: data, bubbles: true, cancelable: true}));
await settle();
await click(q('[data-set="nozzle"]'));
assert(dialogOpen() && !dialogText().includes('1004'), 'pasted: ' + field.value + ' / ' + dialogText());
await yes();
eq(cmds('set_temp').map(m => m.args), [{nozzle: 100}, {nozzle: 100}], 'pasted value sent');
for (const id of ['#temp-bed', '#fan', '#dry-t-0', '#dry-h-0']) {   // every number field shares the fix
  await type(q(id), '6.5');
  assert(!/^65/.test(q(id).value), id + ': ' + q(id).value);
}
`, { lang });
}
test('zh-CN: Chinese punctuation comes from a Chinese system font, Latin text stays Manrope', `
await ready(VIEW());
const font = getComputedStyle(document.body).fontFamily;
assert(/^"?OuiCJKPunct"?, "?Manrope/.test(font), 'font: ' + font);
`, { lang: 'zh_CN' });
test('en: no Chinese punctuation font outside Chinese', `
await ready(VIEW());
assert(!getComputedStyle(document.body).fontFamily.includes('OuiCJKPunct'), 'font: ' + getComputedStyle(document.body).fontFamily);
`);

// ------------------------------------------------------------------ print dialog (boot mode "print", plugin.ask_print)
const PD = {mode: 'print', data: PRINT_DATA};
const PD_HELP = `
const chip = f => q('[data-test="slot-' + f + '"]');
const submits = () => __t.submits;
async function openPicker(f) { chip(f).click(); await until(() => q('[data-oui-overlay=popover] [role=radio]') && settled(q('[data-oui-overlay=popover]')), 'picker open');
  await until(() => q('[data-oui-overlay=popover]').contains(document.activeElement), 'focus in the picker'); await settle(); }
async function choose(f, tray) { await openPicker(f); q('[data-oui-overlay=popover] [data-tray="' + tray + '"]').click(); await until(() => !q('[data-oui-overlay=popover]'), 'picker closed'); await settle(); }
`;
test('print setup: Rinkhals explains why options and slot choices are unavailable', PD_HELP + `
  await until(() => sent().some(m => m.ready), 'ready posted');
  assert(text(q('.pd')).includes('Rinkhals'), 'transport named');
  assert(qa('[data-option] input').length === 4 && qa('[data-option] input').every(el => el.disabled && !el.checked), 'options off and locked');
  assert(!byTest('remember') && !q('[data-option="auto_feed"]'), 'no unsupported choices');
  assert(chip(0).disabled, 'cannot pick a slot the printer will ignore');
`, { boot: { mode: 'print', data: {...PRINT_DATA, printer: {...PRINT_DATA.printer, rinkhals: true},
  auto_feed: null, options: PRINT_DATA.options.map(o => ({...o, on: false, lock: 'unsupported'}))} } });
test('print setup: task, plate, chips, printer slots and options; Start print sends exactly them', PD_HELP + `
  await until(() => sent().some(m => m.ready), 'ready posted');
  eq(byTest('name').value, 'Benchy dual colour', 'task name');
  assert(visible(q('label[for="pd-name"] .oui-label')) && text(q('label[for="pd-name"] .oui-label')) === 'Job name', 'with a label that can be seen');
  const pic = q('.pd-thumb').getBoundingClientRect(), facts = q('.pd-facts').getBoundingClientRect();
  assert(pic.height <= 160 && facts.left >= pic.right, 'a small picture with the time and filament beside it, not over it: ' + [pic.height, pic.right, facts.left]);
  assert(byTest('refresh').title === 'Refresh slots' || byTest('refresh').title.length > 3, 'the icon-only refresh says what it does: ' + byTest('refresh').title);
  assert(text(q('.pd-plate')).includes('for Anycubic Kobra X') && text(q('.pd-facts')).includes('2 h 3 min') && text(q('.pd-facts')).includes('43 g / 14.18 m'), 'plate: ' + text(q('.pd-plate')));
  assert(text(q('.pd-printer')).includes('Bench Kobra · 192.168.1.50') && text(byTest('state')) === 'Ready', 'printer: ' + text(q('.pd-printer')));
  eq(qa('.pd-sq').length, 4, 'four slot squares');
  assert(chip(0).getAttribute('aria-label').includes('ACE 1 · Slot 1: PLA · Elegoo Red PLA'), 'chip label: ' + chip(0).getAttribute('aria-label'));
  eq(text(chip(2)), 'PETG→ACE 1 · Slot 2', 'the second filament reads which slot prints it, by name');
  eq(qa('.pd-opts [data-option]').map(e => e.dataset.option), ['auto_leveling', 'vibration_compensation', 'timelapse', 'flow_calibration', 'auto_feed'], 'the options, in order');
  assert(qa('.pd-opts .oui-switch').length === 5 && !q('.pd-opts .oui-checkbox'), 'as switches, like the same options in Files and Settings');
  const foot = q('.pd-bar').getBoundingClientRect();
  assert(qa('.pd-opts [data-option]').every(o => o.getBoundingClientRect().bottom <= foot.top + 1), 'none of them under the buttons');
  assert(q('#pd-o-flow_calibration').disabled && text(q('[data-option="flow_calibration"]')).includes('Settings'), 'flow locked by the setting');
  assert(q('#pd-o-timelapse').disabled && text(q('[data-option="timelapse"]')).includes('support'), 'time-lapse unsupported');
  await click(q('#pd-o-auto_leveling'));
  const field = byTest('name'); await type(field, 'Desk tidy');
  await choose(0, 7);
  assert(qa('[data-kind="variant"]').length === 1 && byTest('print').disabled, 'PLA in a PLA Silk slot needs use anyway');
  await click(q('#pd-ack'));
  await click(byTest('print'));
  const s = submits()[0];
  eq([s.name, s.trays, s.acknowledged], ['Desk tidy', {'0': 7, '2': 5}, ['variant:0:7']], 'name, trays, ack');
  eq(s.options, {auto_leveling: false, vibration_compensation: true, flow_calibration: false, timelapse: false}, 'options');
  eq([s.remember, s.auto_feed], [true, true], 'remember, auto feed');
  assert(byTest('print').disabled && byTest('cancel').disabled, 'sent once');
`, { boot: PD });

test('print setup: the slot picker allows only the same material, by keyboard too', PD_HELP + `
  await until(() => sent().some(m => m.ready), 'ready posted');
  await openPicker(2);
  const discs = qa('[data-oui-overlay=popover] [role=radio]');
  eq(discs.map(d => d.getAttribute('aria-disabled')), ['true', null, 'true', 'true'], 'PETG: only the PETG slot');
  eq(discs[1].getAttribute('aria-checked'), 'true', 'current one checked');
  assert(text(q('[data-oui-overlay=popover]')).includes('Only the same material can be selected'), 'rule said');
  eq(document.activeElement, discs[1], 'focus on the chosen disc');
  await press('Escape'); await until(() => !q('[data-oui-overlay=popover]'), 'closed'); await settle();
  eq(document.activeElement, chip(2), 'focus back on the chip');
  eq(submits().length, 0, 'Escape on the picker only closes it');
  await openPicker(0);
  const pla = qa('[data-oui-overlay=popover] [role=radio]');
  eq(pla.map(d => d.getAttribute('aria-disabled')), [null, 'true', 'true', null], 'PLA: PLA and PLA Silk');
  eq(pla.map(d => d.querySelector('.oui-spool').dataset.level), ['4', '6', '8', '1'], 'each spool drawn as full as the filament left; a slot that cannot be chosen is the bare reel, an unknown amount the full reel');
  eq(pla.map(d => d.querySelector('.oui-spool-unknown')?.textContent ?? ''), ['', '', '', '?'], 'only the unknown amount has the unknown badge');
  assert(pla[0].getAttribute('aria-label').includes('62'), 'the amount left is said: ' + pla[0].getAttribute('aria-label'));
  await press('ArrowRight'); await settle();
  eq(document.activeElement, pla[3], 'arrow skips the slots that cannot be chosen');
  await press('Enter'); await until(() => !q('[data-oui-overlay=popover]'), 'chosen'); await settle();
  eq(text(chip(0)), 'PLA→ACE 1 · Slot 4', 'slot 4 chosen');
`, { boot: PD });

test('print setup: busy printer locks the settings; refresh and live change; Escape cancels', PD_HELP + `
  await until(() => sent().some(m => m.ready), 'ready posted');
  const slots = JSON.parse(JSON.stringify(${JSON.stringify(PRINT_DATA.slots)}));
  await post({slots, state: 'printing', can_print: false});
  assert(text(byTest('busy')).includes('can’t change during a print'), 'busy said: ' + text(byTest('busy')));
  assert(byTest('print').disabled && chip(0).disabled && q('#pd-o-auto_leveling').disabled, 'locked');
  await click(byTest('refresh'));
  assert(sent().some(m => m.refresh), 'refresh asked');
  slots[0] = {...slots[0], usable: false, type: '', family: '', material: ''};
  await post({slots, state: 'idle', can_print: true});
  assert(!byTest('busy'), 'ready again');
  assert(text(q('.pd-issues')).includes('empty or can’t be used'), 'live: slot became unusable');
  assert(byTest('print').disabled && text(q('#pd-why')).includes('usable slot'), 'blocked');
  assert(q('#pd-why').classList.contains('oui-sr') && qa('.pd-note').filter(visible).length === 1, 'said once: the specific line under the filaments, not a second general one in the footer');
  await click(byTest('settings'));
  assert(sent().some(m => m.open_settings) && text(q('.pd-bar')).includes('Settings are open'), 'settings link');
  await press('Escape'); await settle();
  eq(submits(), [{cancelled: true}], 'cancelled');
`, { boot: PD });

test('print setup before OrcaSlicer\'s upload, printer busy: Upload only stores the file, never prints', PD_HELP + `
  await until(() => sent().some(m => m.ready), 'ready posted');
  assert(byTest('upload-only') && visible(byTest('upload-only')), 'offered while busy');
  assert(text(byTest('busy')).includes('start it from Files'), 'busy says what Upload only does: ' + text(byTest('busy')));
  assert(byTest('print').disabled, 'Start print stays off');
  const slots = JSON.parse(JSON.stringify(${JSON.stringify(PRINT_DATA.slots)}));
  await post({slots, state: 'idle', can_print: true});
  assert(!byTest('upload-only') && !byTest('print').disabled, 'idle again: a normal print, no Upload only');
  await post({slots, state: 'printing', can_print: false});
  await click(byTest('upload-only'));
  eq(submits(), [{upload_only: true, printer: ''}], 'upload only, nothing else');
  assert(!byTest('upload-only') && byTest('cancel').disabled, 'sent once');
`, { boot: {mode: 'print', data: {...PRINT_DATA, printer: {...PRINT_DATA.printer, state: 'printing', can_print: false, upload_only: true}}} });
test('print setup for a Print (no upload_only): busy offers no Upload only', PD_HELP + `
  await until(() => sent().some(m => m.ready), 'ready posted');
  assert(!byTest('upload-only') && byTest('print').disabled, 'only Cancel');
  assert(text(byTest('busy')).includes('can’t change during a print'), 'the usual busy text');
`, { boot: {mode: 'print', data: {...PRINT_DATA, printer: {...PRINT_DATA.printer, state: 'printing', can_print: false}}} });
test('print setup: the printer card\'s select switches the job to another saved printer', PD_HELP + `
  await until(() => sent().some(m => m.ready), 'ready posted');
  const pickEl = byTest('printer-pick');
  assert(pickEl && pickEl.closest('.pd-printer') && !q('.pd-actions [data-test="printer-pick"]'), 'in the Printer card, not the footer');
  await pick(pickEl, 'Desk');
  eq(sent().filter(m => m.printer).map(m => m.printer), ['b'], 'the pick is sent');
  assert(byTest('print').disabled, 'Start print waits for the other printer');
  const B = JSON.parse(q('#kobra-boot').textContent).data;
  const slots = B.slots.map(s => ({...s, spool: ''}));
  await post({page: {...B, printer: {...B.printer, name: 'Desk', host: '192.168.1.60', id: 'b'}, slots, trays: {'0': 4, '2': 5},
    options: B.options.map(o => ({...o, on: false, lock: o.lock}))}});
  await until(() => !byTest('print').disabled, 'Start print on again');
  assert(text(q('.pd-printer')).includes('Desk') && text(q('.pd-printer')).includes('192.168.1.60'), 'printer: ' + text(q('.pd-printer')));
  eq(q('#pd-o-auto_leveling').checked, false, 'the new printer\\'s options');
  await click(byTest('print'));
  eq(submits()[0].options.auto_leveling, false, 'sent with them');
`, { boot: {mode: 'print', data: {...PRINT_DATA, printer: {...PRINT_DATA.printer, id: 'a', choices: [{id: 'a', name: 'Bench Kobra'}, {id: 'b', name: 'Desk'}]}}} });
test('print setup: Refresh, then another printer: the new printer\'s page stops the spinner (KBR-026)', PD_HELP + `
  await until(() => sent().some(m => m.ready), 'ready posted');
  await click(byTest('refresh'));
  assert(sent().some(m => m.refresh), 'Refresh asked');
  await until(() => byTest('refresh').querySelector('.oui-glyph[data-glyph=spinner], [class*="spin"]') || byTest('refresh').classList.contains('oui-btn-loading'), 'spinning');
  await pick(byTest('printer-pick'), 'Desk');
  await post({slots: [], state: 'idle'});   // the old printer's slots answer while switching: not this page's
  const B = JSON.parse(q('#kobra-boot').textContent).data;
  await post({page: {...B, printer: {...B.printer, name: 'Desk', host: '192.168.1.60', id: 'b'}}});
  assert(!byTest('refresh').classList.contains('oui-btn-loading') && !byTest('refresh').disabled, 'no spinner left on: ' + byTest('refresh').className);
`, { boot: {mode: 'print', data: {...PRINT_DATA, printer: {...PRINT_DATA.printer, id: 'a', choices: [{id: 'a', name: 'Bench Kobra'}, {id: 'b', name: 'Desk'}]}}} });
test('print setup: no printer select with one printer', PD_HELP + `
  await until(() => sent().some(m => m.ready), 'ready posted');
  eq(byTest('printer-pick'), null, 'none');
`, { boot: PD });
test('print setup: Portuguese, narrow window, no auto feed without an ACE', PD_HELP + `
  await until(() => sent().some(m => m.ready), 'ready posted');
  eq(text(byTest('print')), 'Iniciar impressão', 'pt-BR');
  assert(!q('[data-option="auto_feed"]'), 'no auto feed');
  assert(document.documentElement.scrollWidth <= innerWidth, 'no horizontal scroll at ' + innerWidth + ': ' + document.documentElement.scrollWidth);
  const a = q('[data-option="auto_leveling"]').getBoundingClientRect(), b = q('[data-option="vibration_compensation"]').getBoundingClientRect();
  assert(b.top >= a.bottom - 1, 'one column of options');
`, { boot: {...PD, data: {...PRINT_DATA, auto_feed: null}}, lang: 'pt-BR', pref: 'pt-BR', size: [380, 800] });
// GitHub #239: a Kobra X G-code's changes timed from its ";;;" commands (gcode_check.swap_estimate).
const KX = {changes: 385, orca_changes: 385, swap_s: 13090, fixed_s: 38, orca_s: 24949, seconds: 23409, purge_counted: false, purge_g: 51.6, grams: 89.3};
test('print setup: Kobra X changes replace OrcaSlicer\'s fixed time and add the uncounted purge', PD_HELP + `
  await until(() => sent().some(m => m.ready), 'ready posted');
  const facts = text(q('.pd-facts'));
  assert(facts.includes('6 h 30 min') && !facts.includes('2 h 3 min'), 'the timed print time: ' + facts);
  eq(text(byTest('kx-time')), 'Kobra X: 385 filament changes timed from the G-code, 34.0 s each, in place of OrcaSlicer’s fixed 38 s (OrcaSlicer: 6 h 55 min)', 'time note');
  assert(facts.includes('89 g / 14.18 m'), 'grams with the purge: ' + facts);
  eq(text(byTest('kx-purge')), 'Includes 51.6 g purged at the filament changes, which OrcaSlicer does not count', 'purge note');
  assert(document.documentElement.scrollWidth <= innerWidth, 'no horizontal scroll');
`, { boot: {...PD, data: {...PRINT_DATA, job: {...PRINT_DATA.job, kobra_x: KX}}} });
test('print setup: Kobra X purge OrcaSlicer counts already is not added; no change time in OrcaSlicer', PD_HELP + `
  await until(() => sent().some(m => m.ready), 'ready posted');
  assert(text(q('.pd-facts')).includes('43 g / 14.18 m'), 'OrcaSlicer grams: ' + text(q('.pd-facts')));
  eq(text(byTest('kx-purge')), 'The purge at the filament changes is already in OrcaSlicer’s estimate', 'purge note');
  assert(text(byTest('kx-time')).includes('which OrcaSlicer does not count'), 'time note: ' + text(byTest('kx-time')));
`, { boot: {...PD, data: {...PRINT_DATA, job: {...PRINT_DATA.job, kobra_x: {...KX, fixed_s: 0, purge_counted: true, purge_g: 0, grams: 42.5}}}} });
const KX_DETAIL = {...KX, source: 'commands', metres: 31.48, cost: 2.12, bookable: true,
  purge: [{ tool: 0, grams: 31.5, metres: 10.55 }, { tool: 2, grams: 20.1, metres: 6.75 }]};
const PD_KX = {...PD, data: {...PRINT_DATA, job: {...PRINT_DATA.job, kobra_x: KX_DETAIL}}};
test('print setup: Kobra X per-filament waste, cost and one-print opt-in', PD_HELP + `
  await until(() => sent().some(m => m.ready), 'ready posted');
  assert(text(q('.pd-facts')).includes('89 g / 31.48 m'), 'metres include purge');
  await click(q('.pd-kx-details summary'));
  const detail = text(q('.pd-kx-details'));
  assert(detail.includes('Filament 1') && detail.includes('Filament 3') && detail.includes('6.750 m') && detail.includes('2.12'), detail);
  assert(document.documentElement.scrollWidth <= innerWidth, 'no horizontal scroll with details');
  assert(!q('#pd-book-purge').checked, 'off by default');
  await click(q('#pd-book-purge'));
  await click(byTest('print'));
  eq(submits()[0].book_purge, true, 'consent for this print');
  assert(!('weights' in submits()[0]), 'weights never sent by page');
`, { boot: PD_KX, size: [380, 800] });
test('print setup: a printer change clears purge consent', PD_HELP + `
  await until(() => sent().some(m => m.ready), 'ready posted');
  await click(q('#pd-book-purge'));
  assert(q('#pd-book-purge').checked, 'chosen');
  const B = JSON.parse(q('#kobra-boot').textContent).data;
  await post({page: {...B, printer: {...B.printer, id: 'b'}}});
  await until(() => !q('#pd-book-purge').checked, 'choice cleared');
  await click(byTest('print'));
  assert(!('book_purge' in submits()[0]), 'no consent on another printer');
`, { boot: PD_KX });
test('print setup: a matrix estimate keeps slice time, with no booking option', PD_HELP + `
  await until(() => sent().some(m => m.ready), 'ready posted');
  assert(!byTest('kx-time') && !q('#pd-book-purge'), 'no timed changes or booking');
  assert(text(byTest('kx-purge')).includes('matrix'), 'label the approximation');
  assert(text(q('.pd-facts')).includes('2 h 3 min'), 'slice time');
`, { boot: {...PD, data: {...PRINT_DATA, job: {...PRINT_DATA.job, kobra_x: {...KX_DETAIL, source: 'matrix', bookable: false}}}} });
test('print setup: no Kobra X change estimate, no notes', PD_HELP + `
  await until(() => sent().some(m => m.ready), 'ready posted');
  assert(!byTest('kx-time') && !byTest('kx-purge'), 'nothing added');
`, { boot: PD });
// ------------------------------------------------------------------ settings pages (seven, each about one thing)
const PAGES = ['conn-h', 'printers-h', 'print-h', 'sm-s-h', 'bridge-h', 'web-h', 'needs-h'];
const PAGES_JS = `
const PAGES = ${JSON.stringify(PAGES)};
const link = id => q('.oui-settings-link[data-section="' + id + '"]');
const shown = () => PAGES.filter(id => q('#' + id) && !q('#' + id).hidden);
const onHeading = id => document.activeElement === q('#' + id + ' .oui-panel-title');
const listShown = () => getComputedStyle(q('.oui-settings-nav')).display !== 'none';
const pageShown = () => getComputedStyle(q('.oui-settings-body')).display !== 'none';
`;
test('settings pages: list beside one page; a page opens with focus on its heading and is remembered', PAGES_JS + `
  await ready(VIEW());
  await tab('settings');
  eq(qa('.oui-settings-link').map(e => e.dataset.section), PAGES, 'seven pages');
  eq(qa('.oui-settings-link').map(text), ['Connection', 'Printers', 'Printing', 'Spoolman', 'Upload bridge', 'Web access', 'General'], 'named by what they are about');
  eq(shown(), ['conn-h'], 'only the first page');
  assert(visible(q('#cert-h')) && visible(q('#cloud-h')) && !visible(q('#cam-s-h')), 'Connection holds the certificate and Anycubic Cloud, not a page each');
  assert(!text(q('#conn-h')).includes('never uses the cloud'), 'and does not say it never uses the cloud, two sections above Anycubic Cloud');
  assert(listShown() && pageShown() && !byTest('settings-back').getClientRects().length, 'wide: list and page side by side, no Back');
  await click(link('sm-s-h'));
  eq(shown(), ['sm-s-h'], 'only Spoolman');
  assert(onHeading('sm-s-h'), 'focus on the page heading');
  assert(Object.entries(localStorage).some(([k, v]) => k.startsWith('oui-settings:') && v === 'sm-s-h'), 'last page stored');
  link('sm-s-h').focus(); await press('ArrowDown'); await settle();
  eq([shown(), document.activeElement.dataset.section], [['bridge-h'], 'bridge-h'], 'arrow keys move along the list');
  assert(byTest('save'), 'one save bar');
`);
test('settings pages: narrow shows the list, then one page with Back', PAGES_JS + `
  await ready(VIEW());
  await tab('settings');
  assert(listShown() && !pageShown(), 'narrow: the list first');
  await click(link('print-h'));
  assert(!listShown() && pageShown(), 'then the page alone');
  eq(shown(), ['print-h'], 'Printing only');
  assert(visible(q('#cam-s-h')) && visible(q('#c-level')), 'print defaults and the camera together');
  assert(onHeading('print-h'), 'focus on its heading');
  assert(byTest('settings-back').getClientRects().length, 'Back shown');
  await click(byTest('settings-back'));
  assert(listShown() && !pageShown(), 'Back returns to the list');
  eq(document.activeElement, link('print-h'), 'focus back on the page it came from');
`, { size: [600, 900] });
test('settings pages: the last page opens again; a link opens its own page instead', PAGES_JS + `
  await ready(VIEW());
  await tab('settings');
  eq(shown(), ['needs-h'], 'remembered page');
  assert(visible(byTest('lang')) && visible(byTest('version')) && visible(byTest('requirements')), 'General: requirements, language and the version');
  assert(!text(q('#needs-h')).includes('Interface kit'), 'no version of the page’s own parts');
  await tab('dash');
  await post({type: 'show_tab', tab: 'settings'});
  await until(() => shown()[0] === 'print-h', 'the print dialog link opens Print defaults');
  assert(onHeading('print-h'), 'heading focused');
  eq(text(q('[data-tab="settings"][aria-selected="true"]')) !== '', true, 'Settings tab selected');
`, { lastPage: 'needs-h' });
test('settings pages: Open Settings links open the page they are about', PAGES_JS + `
  await connect();
  await post(CONFIG({settings: {...SETTINGS, spoolman_url: ''}}));
  await post({type: 'status', data: VIEW()});
  await until(() => last('cmd', 'spools'), 'spools asked');
  await fail(last('cmd', 'spools'), 'Spoolman: no address set');
  await tab('stock');
  assert(visible(btn('Open Settings', byTest('spoolman-card'))), 'the link is on the Stock tab');
  await click(btn('Open Settings', byTest('spoolman-card')));
  eq(shown(), ['sm-s-h'], 'Spoolman page');
  assert(onHeading('sm-s-h'), 'heading focused');
`, { lastPage: 'needs-h' });
test('settings pages: a page that needs attention is marked in the list', PAGES_JS + `
  await connect();
  await post(CONFIG({certificate: {found: false}}));
  await post({type: 'status', data: VIEW()});
  await tab('settings');
  await click(link('sm-s-h'));
  eq(shown(), ['sm-s-h'], 'on another page');
  eq(link('conn-h').dataset.state, 'warn', 'the page with the certificate is flagged');
  assert(link('conn-h').querySelector('.oui-settings-flag'), 'with the flag icon');
`);
// Kobra: what the shared dashboard scenarios need to know about this page.
const DASH_PLUGIN = `
const STORE = dash => post(CONFIG({settings: {...SETTINGS, dashboard: dash}}));
async function READY(dash) { await connect(); await (dash === undefined ? post(CONFIG()) : STORE(dash)); await post({type: 'status', data: VIEW()}); }
const DEFAULT_IDS = ['job', 'ace', 'camera', 'controls', 'motion', 'printer'];
const DEFAULT_ORDER = ['job', 'camera', 'ace', 'controls', 'motion', 'printer'];
// A layout the user arranged with the two widgets the default leaves in the catalogue: temperatures and the activity log.
const WITH_LOG = {v: 1, active: 0, layouts: [{name: 'Default', items: [{id: 'job', x: 0, y: 0, w: 7, h: 2}, {id: 'ace', x: 0, y: 2, w: 7, h: 8}, {id: 'camera', x: 7, y: 0, w: 5, h: 9},
  {id: 'controls', x: 7, y: 9, w: 5, h: 4}, {id: 'motion', x: 7, y: 13, w: 5, h: 4}, {id: 'printer', x: 7, y: 17, w: 5, h: 8}, {id: 'temps', x: 0, y: 25, w: 3, h: 4}, {id: 'console', x: 3, y: 25, w: 9, h: 6}]}]};
const SOLO_CAMERA = {v: 1, active: 0, layouts: [{name: 'Camera', items: [{id: 'camera', x: 0, y: 0, w: 3, h: 9}]}]};
const ALL_IDS = ['job', 'ace', 'temps', 'controls', 'camera', 'motion', 'printer', 'console', 'files'];
const MOVER = 'camera', MOVER_FROM = '8 / span 5 | 1 / span 9', MOVE_COLS = 3, MOVER_TO = '5 / span 5 | 1 / span 9';
const CAM_W = 3, CAM_H = 9, TEMPS = 'temps', CONSOLE_LEAST = 'span 3 | span 4';
const OLD_DEFAULT = [{id: 'job', x: 0, y: 0, w: 12, h: 3}, {id: 'ace', x: 0, y: 3, w: 12, h: 16}, {id: 'controls', x: 0, y: 19, w: 8, h: 6},
  {id: 'camera', x: 8, y: 19, w: 4, h: 6}, {id: 'console', x: 0, y: 25, w: 8, h: 12}, {id: 'motion', x: 8, y: 25, w: 4, h: 6}, {id: 'printer', x: 8, y: 31, w: 4, h: 12}];
const MINE_CAMERA = '9 / span 4 | 20 / span 8';
const TEMPS_COMPACT = () => { const subs = qa('.oui-readout-sub', cell('temps')); return subs.length > 0 && subs.every(e => getComputedStyle(e).display === 'none'); };
`;
const CONSOLE_CHECK = `
  await click(q('input#light'));
  await until(() => text(byTest('console-log')).includes('> Light'), 'what was asked is in the log, by its name: ' + text(byTest('console-log')));
  assert(!/set_light|on=true|spools|stock|usage|device|preset/.test(text(byTest('console-log'))), 'no command names, arguments or background reads: ' + text(byTest('console-log')));
  await fail(last('cmd', 'set_light'), 'printer said no');
  await until(() => text(byTest('console-log')).includes('printer said no'), 'and its answer');
  assert(q('.kc-log-line.err', byTest('console-log')), 'a failure is marked');
  await post({type: 'status', data: VIEW({state: 'printing'})});
  assert(text(byTest('console-log')).includes('Printer: '), 'what the printer does is logged: ' + text(byTest('console-log')));
`;
const SETTINGS_CHECK = `
  await click(q('[data-settings="temps"]'));
  await click(q('input', q('[data-setting="bed"]', byTest('dash-settings'))));
`;
const SETTINGS_AFTER = `
  assert(q('[data-temp="nozzle"]', cell('temps')) && !q('[data-temp="bed"]', cell('temps')), 'the temperatures widget leaves the bed out');
  eq(itemOf(saved(), 'temps').cfg, {bed: false}, 'its setting is saved');
`;
// ------------------------------------------------------------------ the dashboard as a layout the user arranges (OuiDashboard)
// Real pointer input (Input.dispatchMouseEvent): HTML5 drag and drop never reaches a page in OrcaSlicer on macOS.
const DASH_JS = DASH_PLUGIN + `
const cell = id => q('.oui-dash-cell[data-widget="' + id + '"]');
const frame = id => q('[data-frame="' + id + '"]');
const handle = (id, h) => q('[data-frame="' + id + '"] [data-handle="' + h + '"]');
const col = id => { const c = cell(id); return c ? c.style.gridColumn : null; };
const place = id => { const c = cell(id); return c ? c.style.gridColumn + ' | ' + c.style.gridRow : null; };
const step = () => (q('.oui-dash-grid').getBoundingClientRect().width + 12) / 12;
const ROW = 44;
const mouseAt = (type, x, y) => cdp({op: 'mouse', type, x, y});
async function grab(el, at) { el.scrollIntoView({block: 'center'}); await settle(); const r = el.getBoundingClientRect(); const p = at ? at(r) : [r.left + r.width / 2, r.top + r.height / 2]; await mouseAt('mousePressed', ...p); return p; }
async function dragBy(el, dx, dy, opts = {}) {
  const [x, y] = await grab(el, opts.at);
  for (let i = 1; i <= 5; i++) await mouseAt('mouseMoved', x + dx * i / 5, y + dy * i / 5);
  if (opts.during) await opts.during();
  await mouseAt('mouseReleased', x + dx, y + dy);
}
const saved = () => last('dashboard') && last('dashboard').value;
const itemOf = (st, id) => st.layouts[st.active].items.find(i => i.id === id);
const shown = () => qa('.oui-dash-cell').filter(c => c.getClientRects().length).map(c => c.dataset.widget);
async function edit() { await click(byTest('dash-edit')); assert(q('.oui-dash-board[data-editing]'), 'edit mode on'); }
`;

test('dashboard: the default layout has the camera at the top right and no log; Activity is a widget to add, never a tab', DASH_JS + `
  await READY();
  assert(!q('[data-tab="console"]'), 'no Console tab');
  eq(shown(), DEFAULT_IDS, 'the default layout: no temperatures (the controls show them) and no log');
  eq(col('camera'), '8 / span 5', 'the camera first on the right, so its picture is above the fold');
  assert(cell('camera').getBoundingClientRect().top < 200 && q('.oui-camera', cell('camera')).getBoundingClientRect().top - cell('camera').getBoundingClientRect().top < 60, 'and at the top of its card');
  assert(!q('.oui-dash-frame') && !q('.oui-dash-handle'), 'no frames or handles outside edit mode');
  await STORE(WITH_LOG);
  assert(cell('console') && cell('console').contains(byTest('console')), 'added, the log sits in a dashboard cell');
  eq(text(q('#console-h')), 'Activity', 'and is called what it is');
` + CONSOLE_CHECK);

test('G-code console: off by default; on, it sends through Rinkhals while idle and logs the answer', DASH_JS + `
  await READY(WITH_LOG);
  assert(byTest('console-log') && !byTest('gconsole'), 'no console input while the setting is off');
  await post(CONFIG({settings: {...SETTINGS, dashboard: WITH_LOG, console_enabled: true}}));
  await until(() => byTest('gconsole-why'), 'turned on over the LAN mode, it says it needs Rinkhals');
  assert(!byTest('gconsole-input'), 'and offers no input');
  await post({type: 'status', data: VIEW({transport: 'rinkhals', can: {...VIEW().can, console: true}})});
  await until(() => byTest('gconsole-input'), 'through Rinkhals: the input');
  await type(byTest('gconsole-input'), 'M114');
  await click(byTest('gconsole-send'));
  await until(() => last('cmd', 'console'), 'sent');
  eq(last('cmd', 'console').args, {script: 'M114'}, 'the typed line');
  await reply(last('cmd', 'console'), {lines: ['X:0.000 Y:0.000'], error: ''});
  await until(() => text(byTest('console-log')).includes('X:0.000 Y:0.000'), 'the answer in the log: ' + text(byTest('console-log')));
  assert(text(byTest('console-log')).includes('$ M114'), 'and what was typed');
  eq(byTest('gconsole-input').value, '', 'the input is cleared');
  await type(byTest('gconsole-input'), 'M104 S200');
  await click(byTest('gconsole-send'));
  await until(() => last('cmd', 'console') && last('cmd', 'console').args.script === 'M104 S200', 'the second line sent');
  await fail(last('cmd', 'console'), 'line 1 heats the printer');
  await until(() => text(byTest('console-log')).includes('heats the printer'), 'a refusal stays in the log');
  assert(q('.kc-log-line.err', byTest('console-log')), 'marked as an error');
  eq(byTest('gconsole-input').value, 'M104 S200', 'a refused line stays to be fixed');
  await post({type: 'status', data: VIEW({transport: 'rinkhals', state: 'printing', can: {...VIEW().can, console: false}})});
  await until(() => byTest('gconsole-input').disabled && byTest('gconsole-send').disabled, 'off while printing');
  assert(text(byTest('gconsole-why')).includes('idle'), 'and says why');
`);

test('dashboard: drag a widget with the pointer; the others make room; Escape puts it back', DASH_JS + `
  await READY();
  await edit();
  eq(place(MOVER), MOVER_FROM, 'starts at its default place');
  const before = JSON.stringify(qa('.oui-dash-cell').map(c => [c.dataset.widget, c.style.gridColumn, c.style.gridRow]));
  const beforeCols = JSON.stringify(qa('.oui-dash-cell').map(c => [c.dataset.widget, c.style.gridColumn]));
  await dragBy(frame(MOVER), -MOVE_COLS * step(), 0, { during: async () => { await settle();
    assert(q('.oui-dash-slot'), 'the place it would land is marked');
    assert(cell(MOVER).dataset.dragged !== undefined && cell(MOVER).style.transform.includes('translate'), 'the widget follows the pointer'); } });
  await settle();
  eq(place(MOVER), MOVER_TO, 'dropped where the pointer left it');
  assert(!q('.oui-dash-slot'), 'no marker after the release');
  const cells = qa('.oui-dash-cell').map(c => c.getBoundingClientRect());
  assert(cells.every((a, i) => cells.every((b, j) => i === j || a.right <= b.left + 1 || b.right <= a.left + 1 || a.bottom <= b.top + 1 || b.bottom <= a.top + 1)), 'no widgets overlap');
  // a drag cancelled with Escape changes nothing
  const now = place(MOVER);
  const [x, y] = await grab(frame(MOVER));
  for (let i = 1; i <= 4; i++) await mouseAt('mouseMoved', x + i * step(), y + i * ROW);
  await cdp({op: 'key', key: 'Escape'});
  await mouseAt('mouseReleased', x + 4 * step(), y + 4 * ROW);
  eq(place(MOVER), now, 'Escape cancels the drag');
  eq(last('dashboard'), undefined, 'nothing stored before Save');
  await click(byTest('dash-cancel'));
  eq(JSON.stringify(qa('.oui-dash-cell').map(c => [c.dataset.widget, c.style.gridColumn])), beforeCols, 'Cancel drops the edit');
`);

test('dashboard: resize from a corner and from an edge snaps to the grid, keeps a least size and is saved', DASH_JS + `
  await READY(SOLO_CAMERA);
  await edit();
  await dragBy(handle('camera', 'se'), 2 * step(), 2 * ROW);
  eq(place('camera').replace(/\\d+ \\/ /g, ''), 'span ' + (CAM_W + 2) + ' | span ' + (CAM_H + 2), 'the corner grows width and height by whole cells');
  await dragBy(handle('camera', 's'), 0, -1 * ROW);
  // Rows grow to fit their content, so a row's height in pixels depends on its neighbours: lower, not by exactly one.
  const [cols, rows] = place('camera').replace(/\\d+ \\/ /g, '').split(' | ');
  assert(cols === 'span ' + (CAM_W + 2) && Number(rows.slice(5)) < CAM_H + 2, 'the bottom edge changes the height only: ' + place('camera'));
  await dragBy(handle('camera', 'w'), 2 * step(), 0);
  eq(place('camera').split(' | ')[0].replace(/\\d+ \\/ /, ''), 'span ' + CAM_W, 'the left edge changes the width and the column');
  await dragBy(handle('camera', 'se'), -12 * step(), -12 * ROW);
  eq(place('camera').replace(/\\d+ \\/ /g, ''), 'span 3 | span 4', 'not smaller than the least size of the camera');
  await click(byTest('dash-save'));
  const cam = itemOf(saved(), 'camera');
  eq([cam.w, cam.h], [3, 4], 'the size is saved');
  assert(!q('.oui-dash-board[data-editing]'), 'Save ends edit mode');
  eq([itemOf(saved(), 'camera').w, itemOf(saved(), 'camera').h], [3, 4], 'and stays after it');
`);

// Filament at 4 columns (Orca Cloud, a Kobra X user): its least width is 4, as wide as the job's. The Kobra X spool holder
// as that user's printer reports it (four positions, long names, one loaded), then the ACE beside the holder, in a few
// window widths and a long language. Every slot keeps its card, status, amount, preset and buttons inside the widget.
const HOLDER4 = `const HOLDER4 = long => [0, 1, 2, 3].map(i => slot(i, -1, i, {brand: 'anycubic', percent: 100, weight: 1000,
  material_name: (long ? ['PLA Silk Dual Colour Rainbow Gradient', 'PLA Matte Extra Long Charcoal Black', 'PLA+ High Speed', 'PLA+'] : ['PLA Silk', 'PLA', 'PLA+', 'PLA+'])[i]}));
// Each slot's preset line with Change, as in that user's picture (a long preset name in the long cases).
async function PRESETS(n, long) {
  await until(() => last('preset_matches'), 'the cards ask for the presets');
  const name = long ? 'Polymaker PolyTerra PLA Matte Charcoal Black @Anycubic Kobra X 0.4 nozzle' : 'Generic PLA @Anycubic Kobra X', c = [{name: 'Generic PLA', score: 25, reasons: []}];
  await reply(last('preset_matches'), {matches: Array.from({length: n}, (_, i) => ({slot: i, name, source: 'generic', score: 25, reasons: [], confident: false, candidates: c, remembered_key: ''}))});
  await until(() => qa('.sl-match').length === (n === 4 ? 4 : 5), 'every slot with filament shows its preset (the ACE view has two empty slots)');
}
const MINE5 = {v: 1, active: 0, layouts: [{name: 'Mine', items: [{id: 'job', x: 0, y: 0, w: 5, h: 2}, {id: 'ace', x: 0, y: 2, w: 5, h: 4}, {id: 'camera', x: 5, y: 0, w: 5, h: 9}]}]};
function FITS(id) {
  const c = cell(id), box = c.getBoundingClientRect(), body = q('.oui-panel-body', c);
  assert(body.scrollWidth <= body.clientWidth + 1 && body.scrollHeight <= body.clientHeight + 1, id + ' does not scroll inside: ' + body.scrollWidth + 'x' + body.scrollHeight + ' / ' + body.clientWidth + 'x' + body.clientHeight);
  const out = qa('.oui-slot, .oui-slot button, .oui-slot [data-test], .oui-slot .oui-status', c).filter(el => el.getClientRects().length).filter(el => {
    const r = el.getBoundingClientRect(); return r.left < box.left - 1 || r.right > box.right + 1; }).map(el => el.className || el.tagName);
  eq(out, [], id + ': every slot and its controls are inside the widget');
  const cards = qa('.oui-slot', c);
  const lost = cards.filter(card => { const r = card.getBoundingClientRect(); return qa('button', card).some(b => { const br = b.getBoundingClientRect(); return br.right > r.right + 1 || br.left < r.left - 1; }); });
  eq(lost.length, 0, id + ': no button sticks out of its slot card');
  return cards.length;
}
`;
// Near the edge where the grid stops being edited (narrow-at 1000), where 4 columns are about 322 px: the window is the
// grid wanted plus the page's 32 px of padding and the root scrollbar, overlay (0 px, as on macOS) or classic (15 px, as
// on Linux, where a 1040 px window left a 993 px grid). The scrollbar is drawn so on any system, and both widths are
// measured. The wide windows keep the system's own scrollbar.
const BAR = px => `document.addEventListener('DOMContentLoaded', () => { const s = document.createElement('style');
  s.textContent = '::-webkit-scrollbar { width: ${px}px; height: ${px}px; } ::-webkit-scrollbar-thumb { background: #888; }'; document.head.append(s); });`;
for (const [lang, grid, bar, holderOnly, long] of [['en', 1008, 0, true, false], ['en', 1008, 15, true, false], ['en', 1000, 0, true, false], ['en', 1000, 15, true, false],
  ['en', [1280, 900], null, true, false], ['en', [1920, 1080], null, true, false], ['en', 1000, 0, false, false], ['en', 1000, 15, false, false],
  ['de', 1000, 0, true, true], ['de', 1000, 15, true, true]]) {
  const size = bar === null ? grid : [grid + 32 + bar, 900];
  const where = bar === null ? size.join('x') : `grid ${grid} px, ${bar ? 'classic' : 'overlay'} scrollbar, ${size.join('x')}`;
  test(`dashboard: Filament resizes to 4 columns and keeps it after a reload (${holderOnly ? 'holder, 4 slots' : 'holder and ACE'}, ${lang}${long ? ', long names' : ''}, ${where})`, DASH_JS + HOLDER4 + `
  const STATUS = () => post({type: 'status', data: ${holderOnly} ? VIEW({mode: 'toolhead', slots: HOLDER4(${long}), ace_units: [], loaded_slot: 2}) : VIEW()});
  await connect(); await STORE(MINE5); await STATUS(); await PRESETS(${holderOnly} ? 4 : 7, ${long});
  const width = q('.oui-dash-grid').getBoundingClientRect().width, bar = innerWidth - document.documentElement.clientWidth;
  if (${bar !== null}) eq([bar, width], [${bar}, ${grid}], 'the scrollbar and the grid as sized');
  assert(!q('.oui-dash-grid[data-narrow]'), 'a grid that is edited: ' + width + ' px, scrollbar ' + bar + ' px');
  const slots = FITS('ace');
  eq(slots, ${holderOnly} ? 4 : 7, 'every slot is shown');
  await edit();
  await dragBy(handle('ace', 'e'), -1 * step(), 0);
  eq(col('ace'), '1 / span 4', 'the right edge makes Filament 4 columns wide');
  await dragBy(handle('ace', 'e'), -3 * step(), 0);
  eq(col('ace'), '1 / span 4', 'and no narrower');
  frame('ace').focus();
  await cdp({op: 'key', key: 'ArrowLeft', shift: true});
  eq(col('ace'), '1 / span 4', 'Shift and an arrow stop at 4 columns too');
  await dragBy(handle('ace', 's'), 0, -12 * ROW);
  await click(byTest('dash-save'));
  eq([itemOf(saved(), 'ace').w, itemOf(saved(), 'ace').h], [4, 4], 'saved as 4 by 4');
  eq(FITS('ace'), slots, 'at 4 columns every slot and its controls still fit');
  return { carry: saved() };
`, { lang, size, after: DASH_JS + HOLDER4 + `
  await connect(); await STORE(CARRY); await post({type: 'status', data: ${holderOnly} ? VIEW({mode: 'toolhead', slots: HOLDER4(${long}), ace_units: [], loaded_slot: 2}) : VIEW()});
  await PRESETS(${holderOnly} ? 4 : 7, ${long});
  eq(col('ace'), '1 / span 4', 'still 4 columns after a reload');
  eq(FITS('ace'), ${holderOnly} ? 4 : 7, 'and every slot fits');
  assert(qa('.oui-slot button', cell('ace')).every(b => b.getAttribute('aria-label') || text(b)), 'every slot button has a name');
`, ...(bar === null ? {} : { init: BAR(bar) }) });
}

test('dashboard: widget content follows its size: the camera keeps its shape, the log shows more lines, temperatures go compact', DASH_JS + `
  await READY(WITH_LOG);
  const ratio = () => { const r = q('.oui-camera', cell('camera')).getBoundingClientRect(); return r.width / r.height; };
  assert(Math.abs(ratio() - 16 / 9) < 0.05, 'camera 16:9: ' + ratio());
  const logH = () => byTest('console-log').getBoundingClientRect().height;
  const small = logH();
  await edit();
  await dragBy(handle('camera', 'w'), -2 * step(), 0);
  await dragBy(handle('console', 's'), 0, 4 * ROW);
  if (!cell(TEMPS)) { await click(byTest('dash-add')); await click(q('[data-add="' + TEMPS + '"]')); }
  await dragBy(handle(TEMPS, 'e'), -12 * step(), 0);
  await dragBy(handle(TEMPS, 's'), 0, -12 * ROW);
  await click(byTest('dash-save'));
  assert(Math.abs(ratio() - 16 / 9) < 0.05, 'camera still 16:9 when wider: ' + ratio());
  assert(logH() > small + 3 * ROW, 'a taller console has a taller log: ' + small + ' -> ' + logH());
  assert(TEMPS_COMPACT(), 'a small temperatures widget is compact');
  await edit();
  await click(q('[data-settings="camera"]'));
  await pick(q('[data-setting="aspect"]', byTest('dash-settings')), '4:3');
  await click(byTest('dash-save'));
  eq(itemOf(saved(), 'camera').cfg, {aspect: '4/3'}, 'the setting is saved');
  assert(Math.abs(ratio() - 4 / 3) < 0.05, 'camera 4:3: ' + ratio());
`);

test('dashboard: keyboard moves, resizes and removes; the catalogue adds; settings apply', DASH_JS + `
  await READY(WITH_LOG);
  await edit();
  await click(byTest('dash-add'));
  const cat = byTest('dash-catalogue');
  eq(qa('[data-widget]', cat).map(e => e.dataset.widget), ALL_IDS, 'every widget is in the catalogue');
  assert(!q('[data-add="console"]', cat) && q('[data-add="files"]', cat), 'widgets on the layout are marked, the others can be added');
  await click(q('[data-add="files"]', cat));
  assert(cell('files') && frame('files'), 'added');
  frame('files').focus();
  const at = () => cell('files').style.gridColumn;
  const was = at();
  await cdp({op: 'key', key: 'ArrowRight'}); await cdp({op: 'key', key: 'ArrowRight'});
  assert(at() !== was, 'arrows move it: ' + was + ' -> ' + at());
  eq(document.activeElement, frame('files'), 'focus stays on the widget');
  const w = () => Number(/span (\\d+)/.exec(cell('files').style.gridColumn)[1]);
  const w0 = w();
  await cdp({op: 'key', key: 'ArrowLeft', shift: true});
  eq(w(), w0 - 1, 'Shift and an arrow resize');
  assert(text(q('.oui-dash-board > .oui-sr')).includes('column'), 'the new place is said');
  await cdp({op: 'key', key: 'Delete'});
  assert(!cell('files'), 'Delete removes it');
  await click(q('[data-remove="console"]'));
  assert(!cell('console'), 'Remove takes a widget off');
  assert(byTest('dash-catalogue'), 'the catalogue stays open');
  await click(q('[data-add="console"]'));
  await click(q('[data-settings="console"]'));
  await pick(q('[data-setting="lines"]', byTest('dash-settings')), '100');
` + SETTINGS_CHECK + `
  await click(byTest('dash-save'));
  eq(itemOf(saved(), 'console').cfg.lines, 100, 'console keeps 100 lines');
  assert(!itemOf(saved(), 'files'), 'the removed widget is not saved');
` + SETTINGS_AFTER);

test('dashboard: named layouts are created, switched, renamed, reset and deleted, and come back after a reload', DASH_JS + `
  await READY();
  await edit();
  await click(byTest('dash-menu')); await click(q('[data-menu="dash-new"]'));
  await type(q('[data-test="dash-name"]'), 'default');
  await click(byTest('dash-name-ok'));
  assert(text(byTest('dash-strip')).includes('Another layout has this name'), 'a name in use is refused');
  await type(q('[data-test="dash-name"]'), 'Watch');
  await click(byTest('dash-name-ok'));
  eq(saved().layouts.map(l => l.name), ['Default', 'Watch'], 'created');
  eq(saved().active, 1, 'and opened');
  await click(q('[data-remove="motion"]'));
  await click(q('[data-remove="' + MOVER + '"]'));
  await click(byTest('dash-save'));
  eq(shown().includes('motion'), false, 'Watch has no moves');
  await pick(byTest('dash-layout'), 'Default');
  eq(saved().active, 0, 'switching is stored');
  assert(cell('motion'), 'Default still has its moves');
  await pick(byTest('dash-layout'), 'Watch');
  await edit();
  await click(byTest('dash-menu')); await click(q('[data-menu="dash-rename"]'));
  await type(q('[data-test="dash-name"]'), 'Camera view');
  await press('Enter');
  eq(saved().layouts.map(l => l.name), ['Default', 'Camera view'], 'renamed');
  await click(byTest('dash-reset'));
  eq(shown(), DEFAULT_IDS, 'reset brings the default widgets back');
  await click(byTest('dash-cancel'));
  eq(shown().includes('motion'), false, 'a reset is kept only by Save');
  await edit();
  await click(byTest('dash-menu')); await click(q('[data-menu="dash-delete"]'));
  await click(byTest('dash-delete-ok'));
  eq(saved().layouts.map(l => l.name), ['Default'], 'deleted');
  await click(byTest('dash-menu'));
  assert(q('[data-menu="dash-delete"]').disabled, 'the last layout cannot be deleted');
  await cdp({op: 'key', key: 'Escape'});
  await click(byTest('dash-cancel'));
  // a second layout to bring back after the reload
  await edit();
  await click(byTest('dash-menu')); await click(q('[data-menu="dash-new"]'));
  await type(q('[data-test="dash-name"]'), 'Night');
  await press('Enter');
  await click(q('[data-remove="camera"]'));
  await click(byTest('dash-save'));
  return { carry: saved() };
`, { after: DASH_JS + `
  await READY(CARRY);
  eq(q('.oui-dash-pick .oui-select-label') && text(q('.oui-dash-pick .oui-select-label')), 'Night', 'the open layout is the one saved');
  assert(!cell('camera') && cell('motion'), 'its widgets as saved');
  await pick(byTest('dash-layout'), 'Default');
  assert(cell('camera'), 'the other layout is there too');
` });

test('dashboard: a stored layout is checked: unknown widgets dropped, sizes brought within limits, broken data gives the default', DASH_JS + `
  await READY({v: 1, active: 0, layouts: [{name: 'Mine', items: [{id: 'ghost', x: 0, y: 0, w: 4, h: 4}, {id: 'camera', x: 9, y: 3, w: 99, h: 1}, {id: 'console', x: 0, y: 0, w: 2, h: 2, cfg: {lines: 7}}]}]});
  eq(shown().sort(), ['camera', 'console'], 'the unknown widget is dropped');
  eq(col('camera').replace(/\\d+ \\/ /g, ''), 'span 12', 'too wide: brought within limits');
  eq(col('console').replace(/\\d+ \\/ /g, ''), CONSOLE_LEAST.split(' | ')[0], 'the least width of the console');
  await STORE('not a dashboard');
  eq(shown(), DEFAULT_IDS, 'broken data: the default layout');
`);

test('dashboard: a widget is maximised and restored', DASH_JS + `
  await READY(WITH_LOG);
  await click(q('[data-test="widget-max"]', cell('console')));
  eq(shown(), ['console'], 'only the log');
  assert(cell('console').getBoundingClientRect().height > 400, 'as tall as the window allows');
  await cdp({op: 'key', key: 'Escape'});
  eq(shown().length, 8, 'Escape restores the dashboard');
`);

test('dashboard: a narrow window shows one column in reading order and is not edited', DASH_JS + `
  await READY();
  assert(q('.oui-dash-grid[data-narrow]'), 'one column');
  const tops = DEFAULT_ORDER.map(id => cell(id).getBoundingClientRect().top);
  assert(tops.every((t, i) => !i || t > tops[i - 1]), 'in reading order: ' + tops.join());
  assert(byTest('dash-edit').disabled, 'Edit layout is off');
`, { size: [480, 900] });


test('dashboard: a layout still as the first default gets the new one; an arranged one stays; Reset gives the new one', DASH_JS + `
  await READY({v: 1, active: 0, layouts: [{name: 'Default', items: OLD_DEFAULT}, {name: 'Mine', items: OLD_DEFAULT.map(i => i.id === 'camera' ? {...i, h: i.h + 2} : i)}]});
  eq(shown(), DEFAULT_IDS, 'the untouched default shows the new default');
  eq(col(MOVER), MOVER_FROM.split(' | ')[0], 'at its new place');
  await pick(byTest('dash-layout'), 'Mine');
  eq(col('camera'), MINE_CAMERA.split(' | ')[0], 'the arranged layout is as it was saved');
  await edit();
  await click(byTest('dash-reset'));
  await click(byTest('dash-save'));
  eq(saved().layouts[1].items.map(i => i.id), DEFAULT_IDS, 'Reset to default gives the new default');
  eq(col(MOVER), MOVER_FROM.split(' | ')[0], 'with its places');
`);
for (const size of [[1280, 800], [1920, 1080]]) test(`dashboard: at ${size.join('x')} no widget of the default layout clips or scrolls inside`, DASH_JS + `
  await READY();
  const bad = qa('.oui-dash-cell').map(c => [c.dataset.widget, q('.oui-panel-body', c)]).filter(([, b]) => b && (b.scrollHeight > b.clientHeight + 1 || b.scrollWidth > b.clientWidth + 1))
    .map(([id, b]) => id + ' ' + b.scrollHeight + '/' + b.clientHeight);
  eq(bad, [], 'every widget fits');
`, { size });


test('dashboard: a stored size too small for its content shows all of it and is kept as stored', DASH_JS + `
  await READY({v: 1, active: 0, layouts: [{name: 'Tiny', items: [{id: 'job', x: 0, y: 0, w: 6, h: 2}, {id: 'console', x: 0, y: 2, w: 12, h: 6}]}]});
  const body = q('.oui-panel-body', cell('job'));
  assert(body.scrollHeight <= body.clientHeight + 1 && cell('job').getBoundingClientRect().height > 76, 'its rows grew to the content: ' + cell('job').getBoundingClientRect().height);
  eq(col('job'), '1 / span 6', 'its stored width is not changed');
  eq(last('dashboard'), undefined, 'nothing is saved');
`);


// ------------------------------------------------------------------ interface review, 2026-11: what each state says and where
test('slots keep their rows in a narrow window: four ACE slots across, three holder positions', `
  await ready(VIEW());
  assert(q('.oui-dash-grid[data-narrow]'), 'one column');
  const across = box => new Set(qa('.kc-group[data-box="' + box + '"] .oui-slot').map(el => Math.round(el.getBoundingClientRect().top))).size;
  eq([across('0'), across('-1')], [1, 1], 'each feeder’s slots on one row, no hole: the card is as wide as the page');
  eq(getComputedStyle(q('.kc-group')).containerName, 'kc-group', 'the group is the container at any width');
  assert(document.documentElement.scrollWidth <= innerWidth, 'no sideways scroll');
`, { size: [900, 1000] });

test('files: a long file name stays inside the print question', `
  const NAME = 'cable_clips_x12_with_a_very_long_file_name_that_goes_on_and_on_and_on_until_it_is_wider_than_any_dialog_v7_final.gcode';
  await ready(VIEW());
  await tab('files');
  await reply(last('cmd', 'files'), {files: [{name: NAME, size: 1, timestamp: 1700000000}]});
  await click(fileRow(NAME));
  await reply(last('cmd', 'file_details'), DETAILS({name: NAME}));
  await until(() => !byTest('print-start').disabled, 'ready to print');
  await click(byTest('print-start'));
  await until(dialogOpen, 'asks');
  const box = dialogEl().getBoundingClientRect(), p = q('.dlg-text', dialogEl());
  assert(p.scrollWidth <= p.clientWidth + 1 && p.getBoundingClientRect().right <= box.right, 'the name wraps: ' + p.scrollWidth + ' / ' + p.clientWidth);
  assert(dialogText().includes(NAME), 'and is all there');
  eq(text(q('[data-dlg="no"]')), 'Cancel', 'the way back is called what it is');
  assert(document.activeElement === q('[data-dlg="no"]'), 'and has the focus: a held Enter must not start a print');
  await no();
`);

test('status card: an error is the headline; an idle printer says what to do next; a fresh last-known value has no age', `
  await ready(VIEW({state: 'error', kobra_state: 'error', filename: 'benchy.gcode', last_error: {code: 10110, msg: 'Nozzle temperature abnormal (10110)'}}));
  eq(text(byTest('state')), 'Error', 'chip');
  eq(text(byTest('job-name')), 'Nozzle temperature abnormal (10110)', 'what went wrong is the headline');
  eq(text(byTest('job-file')), 'benchy.gcode', 'the file under it');
  assert(!text(byTest('job-card')).includes('No print is running') && !byTest('state-detail'), 'not small print over “No print is running”: ' + text(byTest('job-card')));
  await post({type: 'status', data: VIEW()});
  eq(text(byTest('job-name')), 'No print is running', 'idle');
  assert(text(byTest('job-next')).includes('Send a job from OrcaSlicer or pick one in Files.'), 'what to do next, not the model and firmware again: ' + text(byTest('job-next')));
  assert(!text(byTest('job-card')).includes('firmware'), 'the firmware is the Printer card’s');
  await post({type: 'offline', error: 'mqtt lost'});
  eq(text(byTest('state-detail')), 'Last known', 'just lost: no “0 s ago”');
  await post({type: 'status', data: VIEW()});
  await click(byTest('job-files'));
  eq(q('[data-tab="files"]').getAttribute('aria-selected'), 'true', 'Open Files opens Files');
`);

test('slot cards: what the printer reports reads as grams left; a nearly empty unlinked slot says Low', `
  await ready(VIEW({loaded_slot: -1, slots: SLOTS().map(s => (s.global_index === 4 ? {...s, percent: 8, weight: 1000} : s.global_index === 2 ? {...s, percent: 60} : s))}));
  eq(text(q('[data-slot="4"] [data-test="slot-left"]')), '≈ 80 g left (8%)', 'not two unrelated numbers');
  eq(text(q('[data-slot="4"] [data-test="slot-state"]')), 'Low', 'low without Spoolman saying so');
  assert(text(q('[data-slot="2"] .oui-slot-amount')).includes('60%') && !q('[data-slot="2"] [data-test="slot-state"]'), 'no weight reported: the percentage alone, and no chip');
  // with spools to link, an unlinked slot says so once; its name is not repeated under itself
  await reply(last('cmd', 'spools'), {spools: ROWS, bindings: {}});
  eq(text(q('[data-slot="4"] .oui-slot-id')), 'ABSNo spool linked', 'material, then that no spool is linked: ' + text(q('[data-slot="4"] .oui-slot-id')));
  await click(q('[data-edit="4"]'));
  assert(q('#e4-c') && !q('.sl-form .oui-swatch'), 'the colour field shows the colour: no second swatch beside it');
`);

test('the Spooler suggestion has a button, not a bare address', `
  await connect();
  await post(CONFIG({spooler: {installed: false, url: 'https://example.org/spooler', dismissed: false}}));
  await post({type: 'status', data: VIEW()});
  const hint = qa('[data-view="dash"] .oui-banner').find(b => text(b).includes('Spooler'));
  assert(hint && !text(hint).includes('https://'), 'no address as text: ' + text(hint));
  eq(text(byTest('spooler-get')), 'Get Spooler', 'a button that goes there');
  // opened in the system browser by the plugin: OrcaSlicer 2.5.3 would load a link inside this page (review r1)
  assert(!qa('a[target="_blank"]').length, 'no link that opens inside OrcaSlicer');
  await click(byTest('spooler-get'));
  await until(() => last('cmd', 'open_link'), 'the plugin opens the system browser');
  eq(last('cmd', 'open_link').args, {url: 'https://example.org/spooler'}, 'with the Spooler address');
  await reply(last('cmd', 'open_link'), {opened: false, url: 'https://example.org/spooler'});
  await until(() => text(document.body).includes('example.org/spooler'), 'the address to copy when the browser does not start');
  await tab('stock');
  await click(byTest('stock-get-spooler'));
  await until(() => cmds('open_link').length === 2, 'the Stock tab’s way forward without Spooler');
  assert(!byTest('spool-source'), 'and no count of nothing over it');
`);

test('notifications: what the plugin says is not prefixed with the plugin’s own name', `
  await ready(VIEW());
  await post({type: 'reply', id: 'nobody', error: 'the printer closed the connection'});
  await until(() => alerts().includes('the printer closed the connection'), 'said');
  assert(!alerts().includes('Kobra Control:'), 'the user is inside Kobra Control: ' + alerts());
`);

test('dashboard: Edit layout sits in the page header, not in a row over the cards; editing brings the bar back over them', `
  await ready(VIEW());
  await until(() => q('[data-test="printer-head"] [data-test="dash-edit"]'), 'Edit layout in the page header');
  assert(!q('.oui-dash-board > .oui-dash-bar'), 'no bar of its own over the cards');
  await click(byTest('dash-edit'));
  assert(q('.oui-dash-board > .oui-dash-bar [data-test="dash-save"]'), 'while editing, the bar is over the cards');
  await click(byTest('dash-cancel'));
  assert(q('[data-test="printer-head"] [data-test="dash-edit"]'), 'and back in the header after');
`);

test('a hidden page lets go of its lease at once and takes it again when shown', `
  await ready(VIEW());
  await until(() => last('lease'), 'lease held');
  Object.defineProperty(document, 'hidden', {configurable: true, get: () => true});
  document.dispatchEvent(new Event('visibilitychange'));
  await settle();
  eq(last('lease').hidden, true, 'hidden: the page says so, and the plugin stops at once');
  const n = sent().filter(m => m.type === 'lease').length;
  await sleep(2600);
  eq(sent().filter(m => m.type === 'lease').length, n, 'no heartbeat while nobody looks: the plugin stops sending statuses and the camera');
  Object.defineProperty(document, 'hidden', {configurable: true, get: () => false});
  document.dispatchEvent(new Event('visibilitychange'));
  await settle();
  eq(sent().filter(m => m.type === 'lease').length, n + 1, 'shown again: taken at once');
`);

// ------------------------------------------------------------------ web access: the remote role (KBR-005, KBR-006, KBR-033)
// { remote: true }: the boot data and config a web access browser gets (webaccess.role, webaccess.outbound); the runner
// fails a scenario whose page sent anything webaccess.allowed() refuses.
test('web access: the Stock tab links spools when Spoolman is set, and its address never reaches the page', `
  await connect();
  await post(RCONFIG());
  await post({type: 'status', data: VIEW()});
  assert(RCONFIG().spoolman_set === true && !JSON.stringify(RCONFIG()).includes('box:7912'), 'whether, never where');
  await reply(last('cmd', 'stock'), STOCK());
  await reply(last('cmd', 'spools'), {spools: ROWS, bindings: {}});
  await tab('stock');
  await until(() => q('[data-stock="7"]'), 'the stock list');
  assert(!q('[data-stock="7"]').disabled, 'Link is on');
  assert(!text(q('[data-view="stock"]')).includes('No Spoolman address'), 'and nothing says Spoolman is missing: ' + text(q('[data-view="stock"]')));
  await click(q('[data-stock="7"]'));
  eq(cmds('stock_assign').map(m => m.args.spool_id), [7], 'linked');
  await reply(last('cmd', 'stock_assign'), {});
`, { remote: true });

test('web access: without a Spoolman address the Stock tab says so', `
  await connect();
  await post(RCONFIG({spoolman_set: false}));
  await post({type: 'status', data: VIEW()});
  await reply(last('cmd', 'stock'), STOCK());
  await tab('stock');
  await until(() => q('[data-stock="7"]'), 'the stock list');
  assert(q('[data-stock="7"]').disabled, 'Link is off');
  assert(text(q('[data-view="stock"]')).includes('No Spoolman address'), 'and says why');
  assert(!qa('[data-view="stock"] button').some(b => text(b) === 'Open settings'), 'with no way to a Settings tab this page has not got');
`, { remote: true });

test('web access: what stays in OrcaSlicer is hidden, or off with one reason', `
  const WHY = 'Open Kobra Control in OrcaSlicer for this.';
  await connect();
  await post(RCONFIG());
  await post({type: 'status', data: VIEW({assist: ASSIST})});
  assert(!q('[data-tab="settings"]'), 'no Settings tab');
  assert(!byTest('rename'), 'no Rename');
  const sw = qa('[data-assist]');
  assert(sw.length && sw.every(e => e.disabled && e.title === WHY), 'Print Assist shows the printer’s values, off, saying why: ' + sw.map(e => e.title).join('|'));
  assert(!visible(byTest('dash-edit')) && !qa('.oui-dash-bar').some(visible), 'no Edit layout: the layout is OrcaSlicer’s');
  eq(byTest('sync-project').title, WHY, 'Sync to project says why it is off');
  assert(byTest('sync-project').disabled, 'and is off');
  await until(() => last('preset_matches'), 'the slot presets are read');
  const c = [{name: 'Generic PLA', score: 25, reasons: [['material', 'PLA']]}, {name: 'Polymaker PLA', score: 20, reasons: [['material', 'PLA']]}];
  await reply(last('preset_matches'), {matches: [{slot: 2, name: 'Generic PLA', source: 'generic', score: 25, reasons: c[0].reasons, confident: true, candidates: c, remembered_key: ''}]});
  await until(() => q('[data-match="2"] .oui-match-trigger'), 'slot 3 shows its preset');
  assert(q('[data-match="2"] .oui-match-trigger').disabled, 'with no Change: preset_pick stays in OrcaSlicer');
  Object.defineProperty(navigator, 'userAgent', {get: () => 'Mozilla/5.0 (X11; Linux x86_64)'});   // GitHub #243: Linux with WebRTC too
  await post({type: 'status', data: VIEW({transport: 'cloud'})});
  await until(() => byTest('cam-remote'), 'the cloud camera says it is OrcaSlicer’s');
  assert(text(byTest('cam-remote')).includes(WHY) && !q('[data-test="camera"]', q('.cam-card')), 'instead of a Turn on the server refuses');
  for (const name of ['stock', 'files', 'dash']) await tab(name);
`, { remote: true });

test('web access: the first-run cards leave choosing the printer and the certificate to OrcaSlicer', `
  await until(() => last('hello'), 'hello sent');
  await post(RCONFIG());
  await fail(last('hello'), 'Found a printer at 10.0.0.41.', {no_target: true, candidates: [{ip: '10.0.0.41', name: 'Kobra', model: 'Kobra X'}]});
  await until(() => byTest('first-run-target'), 'the printer offered');
  assert(!q('[data-pick-ip]') && !byTest('search-again'), 'no Use and no Search again');
  assert(text(byTest('web-in-orca')).includes('Open Kobra Control in OrcaSlicer'), 'says where instead');
  assert(!qa('button').some(b => text(b) === 'Connection settings'), 'and no way to Settings');
  await post({type: 'selection_changed'});
  await fail(last('hello'), 'No certificate', {no_certificate: true});
  await until(() => byTest('first-run-cert'), 'the certificate card');
  assert(!q('input', byTest('first-run-cert')) && text(byTest('web-in-orca')).includes('OrcaSlicer'), 'no certificate search here');
`, { remote: true });

test('web access: every control on every tab sends only what web access allows', `
  await connect();
  await post(RCONFIG());
  await post({type: 'status', data: PRINTING({assist: ASSIST})});
  await reply(last('cmd', 'stock'), STOCK());
  await reply(last('cmd', 'spools'), {spools: ROWS, bindings: {}});
  const skip = b => b.dataset.test === 'web-sign-out' || !visible(b) || b.disabled;
  for (const name of ['dash', 'stock', 'files']) {
    await tab(name);
    if (name === 'files') await reply(last('cmd', 'files'), {files: [{name: 'benchy.gcode', size: 1, timestamp: 1700000000}]});
    for (const b of qa('[data-view="' + name + '"] button')) {
      if (!b.isConnected || skip(b)) continue;
      b.click(); await settle();
      if (dialogOpen()) await no();
      document.activeElement?.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true})); await settle();
    }
  }
  assert(sent().filter(m => m.type === 'cmd').length > 3, 'the controls were used: ' + sent().filter(m => m.type === 'cmd').map(m => m.cmd).join(','));
`, { remote: true });

// ------------------------------------------------------------------ runner
const workers = poolSize();   // WORKERS, default 2, 1..4: pages of one browser
const filter = process.argv[2];
const chosen = scenarios.filter(s => !filter || s.name.includes(filter));
const page = await pageWithIcons();
const dir = await mkdtemp(join(tmpdir(), 'kobra-page-'));
const browser = await launch();
let failed = 0;
const results = [];
try {
  await Promise.all(Array.from({ length: Math.min(workers, chosen.length) }, async (_, worker) => {
    for (let k = worker; k < chosen.length; k += workers) {
      const sc = chosen[k];
      const boot = { version: 'test', lang: sc.lang ?? 'en', pref: sc.pref ?? 'auto', ...(sc.remote ? { remote: true, role: REMOTE.role } : {}), ...(sc.boot ?? {}) };
      const file = join(dir, `p${k}.html`);
      await writeFile(file, preparePage(page, boot));
      const p = await browser.newPage();
      const started = Date.now();
      try {
        await p.size(...(sc.size ?? [1280, 900]));
        // seed: the settings page remembered from an earlier visit (OuiSettings' own key: page path and its page ids)
        const seed = sc.lastPage ? `localStorage.setItem('oui-settings:' + location.pathname + ':' + ${JSON.stringify(PAGES.join(','))}, ${JSON.stringify(sc.lastPage)});` : '';
        // sc.init runs in the page before its scripts (a host quirk to reproduce, such as storage that is denied).
        await p.init(MOCK_HOST + `try { localStorage.clear(); ${seed} } catch {}` + (sc.init ?? ''));
        await p.goto(pathToFileURL(file).href);
        // A scenario may return { carry }; its `after` runs on the same page loaded again (what the plugin stored, CARRY).
        const body = (code, carry) => `(async () => { ${HELPERS} ${PRELUDE}
          const CARRY = ${JSON.stringify(carry ?? null)};
          const RCONFIG = extra => ({...${JSON.stringify(REMOTE.config)}, ...extra});
          await until(() => document.querySelector('#app > *'), 'app mounted');
          const __r = await (async () => { ${code} })();
          await settle();
          return { carry: __r && __r.carry, violations: __t.violations, rejections: __t.rejections, errors: __t.errors, sent: __t.sent };
        })()`;
        let probe = await p.evaluate(body(sc.body));
        const { sent: _sent, ...problems } = probe;
        if (probe.violations.length || probe.rejections.length || probe.errors.length) throw new Error('page problems: ' + JSON.stringify(problems));
        const refused = sc.remote ? refusedByServer(probe.sent) : [];
        if (refused.length) throw new Error('sent what web access refuses: ' + JSON.stringify(refused));
        if (sc.after) {
          await p.goto(pathToFileURL(file).href);
          probe = await p.evaluate(body(sc.after, probe.carry));
          if (probe.violations.length || probe.rejections.length || probe.errors.length) throw new Error('page problems after reload: ' + JSON.stringify({ ...probe, sent: undefined }));
        }
        results.push({ name: sc.name, ok: true, ms: Date.now() - started });
        console.log(`ok   ${sc.name}`);
      } catch (e) {
        failed++;
        results.push({ name: sc.name, ok: false, error: String(e.message || e) });
        console.log(`FAIL ${sc.name}\n     ${String(e.message || e).split('\n')[0]}`);
      } finally {
        await p.close();
      }
    }
  }));
} finally {
  await browser.close();
  await rm(dir, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 });
}
if (process.env.RESULTS) await writeFile(process.env.RESULTS, JSON.stringify(results, null, 2));
console.log(`${chosen.length - failed}/${chosen.length} page scenarios passed`);
if (failed || !chosen.length) process.exit(1);
console.log('PASS');
