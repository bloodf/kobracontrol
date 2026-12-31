import { computed, reactive, ref, watch } from 'vue';
import * as bridge from '../core/bridge';
import { Tracker, message, type NoticeKind, type RunOptions } from '../core/tracker';
import { showToast, type OuiToastAction } from '@orca-plugins/ui-foundation/src/components/toast';
import { t, tMaybe } from '../core/i18n';
import { cancelDialog } from '../core/dialog';
import { autoRefresh, cleanEvery, userBusy, REFRESH_DEFAULT_S } from '../core/autorefresh';
import { boundSlots, cloudOnly, withPendingLinks } from '../core/logic';
import { playable } from '../core/player';
import { isMjpegUrl, streamNeedsFfmpeg } from '../core/stream';
import { browserHostState, onBrowserHostState } from '@orca-plugins/ui-foundation/src/browserHost';
import type { Certificate, Config, Info, Limits, Located, OtherCopy, PresetMatch, Requirement, RequirementId, Spool, Status, StockView, UsageView } from './types';

export type Phase = 'connecting' | 'connected' | 'noTarget' | 'noCertificate' | 'unreachable';
export const LIMITS: Limits = { nozzle_max: 300, bed_max: 100 };
export const STALE_STATUS_S = 10;

/** Open Settings at one page (conn-h, print-h, ...): a "Settings" link elsewhere on the page. */
export function openSettings(page: string): void { s.settingsPage = page; s.tab = 'settings'; }

export const s = reactive({
  phase: 'connecting' as Phase,
  epoch: 0,
  info: null as Info | null,
  error: '',
  offline: '',
  /** The printer is just off, asleep or out of reach (the plugin keeps trying quietly): a state, not an error. */
  quiet: false,
  lastSeen: 0,                       // unix s the printer last answered, 0 = not in this session
  status: null as Status | null,
  statusAt: 0,
  now: Date.now(),
  limits: { ...LIMITS },
  certificate: null as Certificate | null,
  spools: [] as Spool[],
  /** Each ready slot's preset as the Device tab reports it, by global slot index (preset_matches). */
  matches: {} as Record<string, PresetMatch>,
  matchBusy: false,
  /** Seconds between Spoolman re-reads (settings spoolman_refresh_s; 0 = off), and whether the last ones failed. */
  refreshS: REFRESH_DEFAULT_S,
  spoolsRetrying: false,
  spoolsError: '',
  spoolsLoaded: false,
  config: null as Config | null,
  tab: 'dash',
  settingsPage: '',                 // the settings page a link asked for, opened once Settings shows
  hidden: document.hidden,
  camOn: false,
  frame: '',
  video: false,                      // the page's own player shows the stream (no ffmpeg)
  camError: '',
  camReason: '',
  stock: null as StockView | null,
  stockError: '',
  stockLoading: false,
  usage: null as UsageView | null,
  usageError: '',
  retryAt: 0,                        // unix s of the plugin's next automatic attempt, 0 = none planned
  candidates: [] as bridge.Candidate[],   // printers found when there was more than one
  located: null as Located | null,   // the address in use and where it came from (config)
  history: {} as Record<string, (number | null)[]>,   // recent nozzle/bed/chamber readings, oldest first (drawn, not used)
  historyAt: 0,
  /** The printer's details and Print Assist were asked for (cmd device): '' not yet, 'asking', 'done'. */
  device: '' as '' | 'asking' | 'done',
  /** Settings > Requirements, as the plugin last checked them; `checking` while its file checks run. */
  requirements: [] as Requirement[],
  checking: false,
  /** Other installed Kobra Control copies (OrcaSlicer runs only one of them), from the same message. */
  copies: [] as OtherCopy[],
  /** The widgets on the Dashboard's open layout: the camera streams only while its widget is there. */
  widgets: [] as string[],
});

// What commands answered goes to the page's toasts (bottom-left): "Pause failed: timeout" is a title and its detail.
// An unknown outcome stays until closed, like an error: the user has to look at the printer.
const TOAST_TONE = { error: 'error', unknown: 'warn', success: 'success', info: 'info' } as const;
export function toast(kind: NoticeKind, text: string, key?: string, action?: OuiToastAction): void {
  note(text, kind === 'error' || kind === 'unknown' ? 'err' : 'out');
  const i = text.indexOf(': ');
  showToast({ tone: TOAST_TONE[kind], title: i < 0 ? text : text.slice(0, i + 1), body: i < 0 ? undefined : text.slice(i + 2), key, action,
    ...(kind === 'unknown' ? { timeout: 0 } : {}) });
}
// The Activity widget's log: what the user asked of the printer (by the action's name, never the command's), what came
// back and what the printer did. Reads the page makes on its own are left out.
export interface LogLine { id: number; text: string; kind: 'in' | 'out' | 'err' }
export const activity = ref<LogLine[]>([]);
export const LOG_MAX = 1000;
let logId = 0;
const QUIET = new Set(['spools', 'spools_cache', 'device', 'connect', 'cloud_state']);
export function note(text: string, kind: LogLine['kind'] = 'out'): void {
  const at = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  activity.value = [...activity.value, { id: ++logId, text: `${at}  ${text}`, kind }].slice(-LOG_MAX);
}
export const tracker = new Tracker(
  (cmd, args, generation) => bridge.command(cmd, args, generation ?? s.info?.generation, 0),   // the Tracker owns the wait
  (key, params) => t(key, params),
  toast,
);
export const run = (o: RunOptions) => {
  if (!QUIET.has(o.cmd) && (o.allowRepeat || !tracker.isBusy(o.key))) note(`> ${o.label}`, 'in');
  return tracker.run(o);
};
/** An outside page in the system browser (open_link, the plugin's fixed list): OrcaSlicer 2.5.3 loads a link inside
 * this page, navigating Kobra Control away. When the browser can't start, the address is shown to copy. */
export async function openLink(url: string): Promise<void> {
  const r = await run({ key: `link:${url}`, label: url, cmd: 'open_link', args: { url }, timeoutMs: 15000, quiet: true });
  if (!r.ok || r.result?.opened !== true) tracker.notify('error', `${t('cloud.noBrowser')}: ${url}`, `link:${url}`);
}
export const requirement = (id: RequirementId) => s.requirements.find(r => r.id === id);
/** ffmpeg was looked for and is not there: the camera is off (the plugin does not start it either). */
// ffmpeg only matters when the camera can't play without it: no H.264 here, RTSP, HTTPS, or a stream with a login.
// Plain HTTP MJPEG (mjpg-streamer, go2rtc) comes from the plugin as pictures. connection.py has the same rules.
export const pagePlays = computed(() => {
  const url = String(s.status?.camera_url ?? '');
  return isMjpegUrl(url) || (playable() && !streamNeedsFfmpeg(url));
});
export const noFfmpeg = computed(() => requirement('ffmpeg')?.state === 'missing' && !pagePlays.value);
/** Anycubic Slicer Next is not in its usual folder: Find certificate searches only a path typed in. */
export const noSlicer = computed(() => requirement('anycubic_slicer')?.state === 'missing');
/** Settings > Requirements > Check again: the plugin looks for ffmpeg and Anycubic Slicer Next again. */
export function checkRequirements(): void {
  s.checking = true;
  bridge.post({ type: 'check_requirements' });
}
bridge.setErrorSink(e => tracker.notify('error', t('msg.plugin', { error: message(e) })));
bridge.setNoReplyText(() => t('msg.noReply'));

export const printerName = computed(() => s.info?.printer || t('app.printer'));
export const targetKnown = computed(() => s.phase === 'connected' || s.phase === 'unreachable');
/** The one connection state every part of the page shows (badge, banner, Status card, camera, controls). */
export type Link = 'connecting' | 'connected' | 'offline' | 'noCertificate' | 'noTarget';
/** The selected preset uses another printer agent (Kobralink's "moonraker", say): its name, else ''. */
// The plugin decides (located.other_agent): a Kobra preset only, and only while OrcaSlicer's printer agents are on.
export const otherAgent = computed(() => s.located?.other_agent ?? '');
let agentNoted = false;
export const link = computed<Link>(() => {
  if (s.phase === 'connected') return s.offline ? 'offline' : 'connected';
  return s.phase === 'unreachable' ? 'offline' : s.phase;
});
export const statusAge = computed(() => (s.statusAt ? (s.now - s.statusAt) / 1000 : Infinity));
/** The values on screen are the last known ones, not live: drawn grey with their age. */
export const stale = computed(() => !!s.status && (link.value === 'offline' || statusAge.value > STALE_STATUS_S));
export const printing = computed(() => s.status?.state === 'printing' || s.status?.state === 'paused');
/** Why printer commands are off, or '' when they can be used. */
export const controlsOff = computed(() => {
  if (link.value === 'noCertificate') return t('reason.noCertificate');
  if (link.value === 'noTarget') return t('reason.noTarget');
  if (link.value === 'offline') return t('reason.offline');
  if (link.value === 'connecting') return t('reason.connecting');
  if (!s.status?.connected) return t('reason.waiting');
  return '';
});
/** What a connected printer refuses right now (it prints, prepares, dries...). The controls it turns off say why in
 *  their tooltip (whyText) and point at the page's hidden sentence (#kc-busy). All false while `controlsOff` says more. */
export const busy = computed(() => {
  const can = controlsOff.value ? null : s.status?.can;
  // drying an ACE: its own flag (also over Anycubic Cloud, which never heats the printer); a plugin without it says heat
  return { feed: !!can && !can.feed, move: !!can && !can.move, heat: !!can && !can.heat, dry: !!can && !(can.dry ?? can.heat), print: !!can && !can.print };
});
/** The id of the text that says why a control is off: the page's (#kc-why), the busy one (#kc-busy), or none. */
export const whyId = (off: boolean) => (controlsOff.value ? 'kc-why' : off ? 'kc-busy' : undefined);
/** The same reason in words, for the control's own tooltip: a greyed control says why without a banner. `kind` is what
 *  the control does (feed, move, heat, or change the printer itself, which needs it idle). */
const BUSY_WHY = { feed: 'reason.noFeed', move: 'reason.noMove', heat: 'reason.noHeat', dry: 'reason.noHeat', print: 'reason.noDeviceChange' } as const;
/** Why heating (or ACE drying) is off over this connection whatever the printer does: not confirmed on a real printer
 *  yet (status.unconfirmed). '' when it is not. */
export const unconfirmedWhy = (kind: 'heat' | 'dry'): string => (!s.status?.unconfirmed?.includes(kind) ? ''
  : t(s.status.transport === 'rinkhals' ? 'reason.rinkhalsHeatOff' : kind === 'heat' ? 'reason.cloudSettingsOff' : 'reason.cloudDryOff'));
export const whyText = (kind?: keyof typeof BUSY_WHY): string | undefined => controlsOff.value
  || (kind && busy.value[kind] ? ((kind === 'heat' || kind === 'dry') && unconfirmedWhy(kind)) || t(s.status?.transport !== 'cloud' ? BUSY_WHY[kind] : kind === 'move' ? (cloudOnly(s.status) ? 'reason.cloud' : BUSY_WHY.move) : kind === 'heat' ? 'reason.cloudHeat' : BUSY_WHY[kind]) : undefined) || undefined;
/** Numbers in the status are real only after the printer has reported once (blank is never 0). */
export const reported = computed(() => !!s.status?.updated_at);
/** Spool id bound to each slot (global index). */
export const bindings = computed(() => boundSlots(
  Object.fromEntries((s.status?.slots ?? []).map(sl => [sl.global_index, sl.spool_id])), s.stock?.bindings ?? {}));

function reset(): void {
  s.epoch++;
  pendingLinks.clear();
  // The Spoolman spools stay: they are the last ones read, and hello() clears them only for another printer. An
  // OrcaSlicer device or preset event (selection_changed) says hello again for the same printer, and must not blank them.
  Object.assign(s, { info: null, error: '', offline: '', quiet: false, lastSeen: 0, status: null, statusAt: 0,
    frame: '', video: false, camError: '', camReason: '', usageError: '', retryAt: 0, history: {}, historyAt: 0, device: '' });   // candidates stay until an answer replaces them
  if (s.stock) s.stock = { ...s.stock, bindings: {}, same_spoolman: null, usage: 'unknown' };
  cancelDialog();
}

let helloInFlight = false;
/** When the last hello was sent: a status of another generation soon after it is one still on its way (dropped). */
let helloAt = 0;
/** A status of another generation this long after the last hello means the page missed a switch (the plugin restarted
 *  or was updated, or another page chose the printer): it says hello again instead of showing old data until a reload
 *  (GitHub #214, OrcaSlicer's Device tab needed Ctrl + R). */
const RESYNC_MS = 5000;
/** The printer the spools in `s.spools` were read for. */
let spoolsFor = '';
let lastNote = '';
/** Ask the plugin for the printer. `retry`: the user pressed Retry, so a failed connection tries again now
 *  instead of after its growing delay; otherwise its last error comes back at once. */
export async function hello(retry = false): Promise<void> {
  const offered = s.phase === 'noTarget' && s.candidates.length > 0;
  const was = s.info?.address ?? spoolsFor;
  reset();
  // A printer offered for a choice stays on screen while the plugin is asked again: no flicker to "Connecting".
  if (!offered) s.phase = 'connecting';
  const epoch = s.epoch;
  helloInFlight = true;
  helloAt = Date.now();
  try {
    const r: Info = await bridge.request({ type: 'hello', retry });
    if (epoch !== s.epoch) return;
    if (was && r.address !== was) {   // another printer: its slots never show a link made on the last one
      Object.assign(s, { spools: [], spoolsError: '', spoolsLoaded: false });
    }
    spoolsFor = r.address;
    s.info = r;
    s.phase = 'connected';
    s.candidates = [];
    if (r.note && r.note !== lastNote) { lastNote = r.note; tracker.notify('info', r.note); }   // once: how it was found
    if (otherAgent.value && !agentNoted) { agentNoted = true; tracker.notify('info', t('agent.other', { agent: otherAgent.value })); }
    void loadCachedSpools();   // the last list at once; the live read below replaces it
    void loadSpools(true);
  } catch (e) {
    if (epoch !== s.epoch) return;
    s.phase = e instanceof bridge.ReplyError && e.noCertificate ? 'noCertificate'
      : e instanceof bridge.ReplyError && e.noTarget ? 'noTarget' : 'unreachable';
    s.error = message(e);
    s.quiet = e instanceof bridge.ReplyError && e.offline;
    s.lastSeen = e instanceof bridge.ReplyError ? e.lastSeen : 0;
    s.candidates = e instanceof bridge.ReplyError ? e.candidates : [];
    s.offline = '';   // the answer is newer than any 'offline' message that came while it was awaited
  } finally {
    helloInFlight = false;
    if (epoch === s.epoch) { void loadStock(false); void loadUsage(); }
  }
}

/** Ask the printer for its network address, counters and Print Assist switches (read only; the answers come in the
 *  status). Once per connection, and only while the printer is idle (the Printer panel calls it): these messages are
 *  not tried on a Kobra X yet, so none is sent during a print. A firmware that does not answer just leaves them out. */
export async function loadDevice(): Promise<void> {
  const epoch = s.epoch;
  s.device = 'asking';
  let ok = true;
  try { await bridge.command('device', {}, s.info?.generation); } catch { ok = false; }
  // A refused or failed ask (the printer started a print meanwhile, the connection dropped) is asked again the next
  // time the printer is idle; the panel shows only what was reported.
  if (epoch === s.epoch) s.device = ok ? 'done' : '';
}

/** The user clicked "Allow and use" on a printer the search found that OrcaSlicer does not let the plugin reach yet:
 *  the plugin has OrcaSlicer show its dialog now (on its UI thread, so a Yes is saved at once), then connects. Never
 *  asked without that click: a printer found on the network is not used until the user chooses it. */
async function allowFound(hosts: string[]): Promise<void> {
  const fresh = hosts.slice(0, 1);
  if (!fresh.length) return;
  try {
    const r = await bridge.request({ type: 'allow_hosts', hosts: fresh, user: true }, 0);   // OrcaSlicer's dialog: as long as the user takes
    if (r?.allowed?.length) { void hello(); return; }
    // Not allowed (refused, or no dialog came): say what to do instead of waiting for ever.
    s.error = t('fr.allow.fallback', { ip: fresh[0] });
  } catch (e) {
    tracker.notify('error', t('msg.plugin', { error: message(e) }));
  }
}

/** Settings > Search again, and the first-run card: look for the printer on the network again. */
export async function searchAgain(): Promise<void> {
  const r = await run({ key: 'search', label: t('act.search'), cmd: 'search_printer', timeoutMs: 30000, quiet: true });
  if (r.ok || s.phase !== 'connected') void hello();   // a failed search: hello shows its message
}

/** The user picked one of the printers offered: one OrcaSlicer may not reach yet is allowed first (its dialog). */
export async function choosePrinter(c: bridge.Candidate): Promise<void> {
  if (c.needs_allow) { await allowFound([c.ip]); return; }
  const r = await run({ key: 'choose', label: t('act.choose'), cmd: 'choose_printer', args: { host: c.ip } });
  if (r.ok) { s.candidates = []; void hello(); }   // chosen: the offer is answered
}

/** The last spool list the plugin read (memory, else its file), without Spoolman: the picker is usable at once and
 *  the live read in loadSpools replaces it. Nothing is shown over a list that is already there. */
async function loadCachedSpools(): Promise<void> {
  if (!targetKnown.value || s.spools.length) return;
  const { current } = linkContext();
  const r = await run({ key: 'spools:cache', label: t('act.spools'), cmd: 'spools_cache', quiet: true });
  if (!current() || !r.ok || s.spoolsLoaded || s.spools.length) return;
  s.spools = r.result.spools ?? [];
}

// Links being written to Spoolman: slot -> spool id (null: unlinked). The slot shows them at once, over the plugin's statuses
// that predate the write, until the write is answered.
const pendingLinks = new Map<number, number | null>();
let serverEpoch = 0;
/** Capture before the write. The same address can serve another printer after a switch or reconnect. */
export function linkContext() {
  const epoch = s.epoch, generation = s.info?.generation, server = serverEpoch;
  return { generation, current: () => generation != null && generation === s.info?.generation && epoch === s.epoch && server === serverEpoch };
}
const linkedSlot = (slot: number) => s.status?.slots.find(sl => sl.global_index === slot);
const expiredLink = () => tracker.notify('info', t('link.expired'));
/** A spool as the page names it: vendor and name, never its Spoolman number. */
const spoolName = (id: number | null) => { const sp = s.spools.find(x => x.id === id); return sp ? `${sp.vendor} ${sp.name}`.trim() : t('pick.unknown'); };
export function linkDone(slot: number, slotName: string, spoolId: number | null, was: number | null, token?: string): void {
  const { current } = linkContext();
  // Stock also links through the service. Reflect its acknowledgement while waiting for the next status.
  if (s.status && linkedSlot(slot)?.spool_id === was) s.status = withPendingLinks(s.status, new Map([[slot, spoolId]]));
  toast('success', spoolId ? t('ok.bind', { slot: slotName, name: spoolName(spoolId) }) : t('ok.unbind', { slot: slotName }), `bind:${slot}`,
    was === spoolId ? undefined : { label: t('common.undo'), run: () => {
      if (!token || !current() || linkedSlot(slot)?.spool_id !== spoolId) return expiredLink();
      void linkSpool(slot, was, slotName, token);
    } });
}
/** After a spool is linked by hand to a slot whose RFID tag (#155) no spool carries yet: offer to write the tag into the
 *  spool's tag field in Spoolman, so the next time the tag is read the slot links to this spool by itself. */
function offerTag(slot: number, spoolId: number, token?: string): void {
  const { current, generation } = linkContext();
  const field = String(s.config?.settings.spoolman_tag_field || ''), tag = linkedSlot(slot)?.tag?.trim() ?? '';
  const known = (v?: string) => !!v && v.trim().toLowerCase() === tag.toLowerCase();
  if (!field || !tag || s.spools.some(sp => known(sp.extra?.[field]) || (sp.id === spoolId && sp.extra?.[field]?.trim()))) return;
  const name = spoolName(spoolId);
  toast('info', t('tag.offer', { tag, name }), `tag:${slot}`, { label: t('tag.remember'), run: async () => {
    const live = linkedSlot(slot);
    if (!token || !current() || s.config?.settings.spoolman_tag_field !== field || live?.spool_id !== spoolId || live.tag?.trim() !== tag) return expiredLink();
    const r = await run({ key: `tag:${slot}`, label: t('act.tag', { name }), cmd: 'remember_tag', generation,
      args: { slot, spool_id: spoolId, tag, link_token: token }, timeoutMs: 60000 });
    if (r.ok && current()) toast('success', t('ok.tag', { tag, name }), `tag:${slot}`);
  } });
}
/** Link a spool to a slot (null: unlink) and show it now; the slot goes back when Spoolman refuses. */
export async function linkSpool(slot: number, spoolId: number | null, slotName: string, token?: string) {
  const { current, generation } = linkContext();
  if (!current() || pendingLinks.has(slot)) return;
  const was = linkedSlot(slot)?.spool_id ?? null;
  pendingLinks.set(slot, spoolId);
  if (s.status) s.status = withPendingLinks(s.status, pendingLinks);
  const r = await run({ key: `bind:${slot}`, label: t(spoolId ? 'act.bind' : 'act.unbind', { slot: slotName }), cmd: spoolId ? 'bind' : 'unbind',
    generation, args: { slot, ...(spoolId ? { spool_id: spoolId } : {}), ...(token ? { link_token: token } : {}) }, timeoutMs: 60000 });
  if (!current()) return r;
  pendingLinks.delete(slot);
  if (r.ok) { linkDone(slot, slotName, spoolId, was, r.result?.link_token); if (spoolId) offerTag(slot, spoolId, r.result?.link_token); }
  else {
    if (s.status) s.status = { ...s.status, slots: s.status.slots.map(sl => (sl.global_index === slot ? { ...sl, spool_id: was } : sl)) };
    void loadSpools(true);
  }
  return r;
}

/** Spools and slot links from Spoolman; false when the read failed. */
export async function loadSpools(quiet: boolean): Promise<boolean> {
  if (!targetKnown.value) return true;
  const epoch = s.epoch, address = s.info?.address, server = serverEpoch;
  const r = await run({ key: 'spools', label: t('act.spools'), cmd: 'spools', quiet: true });
  if (server !== serverEpoch) { if (spoolmanWas) void loadSpools(true); return false; }
  // A hello for the same printer while this read was out keeps its answer: the read hello() asks for is refused as
  // 'busy' meanwhile, so dropping this one would leave the list empty until the next refresh.
  if (epoch !== s.epoch && (!s.info || s.info.address !== address)) return true;
  if (r.ok) {
    s.spools = r.result.spools ?? [];
    s.spoolsError = '';
    s.spoolsLoaded = true;
  } else if (r.reason !== 'busy') {
    s.spoolsError = r.error ?? t('common.unknown');
    if (!quiet) tracker.notify('error', t('msg.failed', { action: t('act.spools'), error: s.spoolsError }));
  }
  return r.ok || r.reason === 'busy';
}

let stockSeq = 0;
export async function loadStock(refresh: boolean): Promise<void> {
  const mine = ++stockSeq, epoch = s.epoch;
  s.stockLoading = true;
  try {
    const r: StockView = await bridge.command('stock', { refresh }, s.info?.generation);
    if (mine === stockSeq && epoch === s.epoch) { s.stock = r; s.stockError = ''; }
  } catch (e) {
    if (mine === stockSeq && epoch === s.epoch) s.stockError = message(e);
  } finally {
    if (mine === stockSeq) s.stockLoading = false;
  }
}

let usageSeq = 0;
export async function loadUsage(): Promise<void> {
  const epoch = s.epoch, mine = ++usageSeq;
  try {
    const r: UsageView = await bridge.command('usage', {}, s.info?.generation);
    if (epoch === s.epoch && mine === usageSeq) { s.usage = r; s.usageError = ''; }
  } catch (e) {
    if (epoch === s.epoch && mine === usageSeq) s.usageError = message(e);
  }
}
/** An answer of Try again or "I checked it": newer than any poll still out, which is dropped when it comes. */
export function takeUsage(r: UsageView): void { usageSeq++; s.usage = r; }

/** The Stock tab lists spools only when the plugin says the list is usable (`available`); otherwise it says why not. */
export const stockVisible = computed(() => !s.stockError && s.stock?.available === true);

function onMessage(m: any): void {
  switch (m.type) {
    case 'status':
      if (s.info && typeof m.gen === 'number' && m.gen !== s.info.generation) {   // the printer before a switch, or a missed one
        if (!helloInFlight && Date.now() - helloAt > RESYNC_MS) void hello();
        break;
      }
      s.status = withPendingLinks(m.data, pendingLinks); s.statusAt = Date.now();
      if (m.data?.limits) s.limits = { ...LIMITS, ...m.data.limits };   // per model: a Kobra 3 bed stops at 110
      if (m.data?.connected === true) keepHistory(m.data);
      if (m.data?.connected === true) Object.assign(s, { offline: '', quiet: false });   // a disconnected status is followed by its 'offline' message
      // Statuses come every second, connected or not: only one that says connected means it answers again.
      if (m.data?.connected === true && (s.phase === 'unreachable' || s.phase === 'noCertificate') && !helloInFlight) void hello();
      break;
    // s.now too: the countdown is retry_at minus now, and the 1 s clock can lag behind in a throttled tab.
    case 'offline': s.offline = String(m.error ?? ''); s.quiet = m.quiet === true; s.lastSeen = Number(m.last_seen) || 0;
      s.retryAt = Number(m.retry_at) || 0; s.now = Date.now(); break;
    // The picture on screen again (ffmpeg repeats a slow camera's frames, a still scene): its <img> loads nothing new, so
    // no load acknowledges it there, and the plugin would hold the next one ACK_TIMEOUT s (#249).
    case 'frame': if (m.image === s.frame && !s.video) bridge.post({ type: 'frame_ack' });
      s.frame = m.image; s.video = false; s.camError = ''; s.camReason = ''; break;
    case 'camera_error': if (s.camOn) { s.camError = String(m.error ?? ''); s.camReason = String(m.reason ?? 'failed'); s.frame = ''; s.video = false; } break;
    case 'requirements': s.requirements = Array.isArray(m.items) ? m.items : []; s.checking = m.checking === true;
      s.copies = Array.isArray(m.copies) ? m.copies.filter((c: any) => typeof c?.path === 'string').map((c: any) => ({ path: c.path, version: String(c.version ?? '') })) : []; break;
    case 'notice': tracker.notify('info', String(m.text ?? '')); break;
    case 'config': spoolmanMoved(m); s.config = m; s.certificate = m.certificate ?? null; s.located = m.located ?? null; s.limits = { ...LIMITS, ...(m.limits ?? {}) }; configHandlers.forEach(h => h(m)); break;
    case 'selection_changed': void hello(); break;
    case 'printers_changed': printersHandlers.forEach(h => h()); break;   // saved by the plugin (cloud printers, the guide)
    case 'show_tab': if (m.tab === 'settings') openSettings('print-h'); else if (['dash', 'stock', 'files'].includes(m.tab)) s.tab = m.tab; break;   // the print setup's "Plugin settings"
    case 'reply': if (m.error) tracker.notify('error', t('msg.plugin', { error: String(m.error) })); break;
  }
}
/** The Spoolman address in Settings (or Spooler's) changed: the spools held are another server's. */
let spoolmanWas: string | null = null;
function spoolmanMoved(m: Config): void {
  const now = String(m?.settings?.spoolman_url || m?.located?.spoolman_url || '');
  const was = spoolmanWas;
  spoolmanWas = now;
  if (was === null || was === now) return;
  serverEpoch++;
  pendingLinks.clear();
  Object.assign(s, { spools: [], spoolsError: '', spoolsLoaded: false });
  if (now) void loadSpools(true);
}
const HISTORY_EVERY_MS = 30000, HISTORY_MAX = 20;   // ten minutes of readings, one every 30 s
function keepHistory(d: Status): void {
  if (!d.updated_at || s.statusAt - s.historyAt < HISTORY_EVERY_MS) return;
  const add = (key: string, v: number | undefined) => [key, [...(s.history[key] ?? []), v ?? null].slice(-HISTORY_MAX)] as const;
  s.history = Object.fromEntries([add('nozzle', d.nozzle_temp), add('bed', d.bed_temp), add('chamber', d.chamber_temp ?? undefined)]);
  s.historyAt = s.statusAt;
}
const configHandlers = new Set<(m: Config) => void>();
const printersHandlers = new Set<() => void>();
/** The plugin changed the saved printers by itself: read them again before anything saves the old list. */
export const onPrintersChanged = (h: () => void) => { printersHandlers.add(h); return () => printersHandlers.delete(h); };
export const onConfig = (h: (m: Config) => void) => { configHandlers.add(h); return () => configHandlers.delete(h); };

const stockTab = () => s.tab === 'dash' || s.tab === 'stock';
const LEASE_EVERY_MS = 10_000;   // the plugin's LEASE_SECONDS (25) covers two missed beats
// What the page holds the plugin to: statuses (any lease), the camera, the stock list. The stock is read for its own tab
// and for the dashboard, whose slot cards and drawing show the linked spools. Hidden, the page lets go of all of it.
const leaseWants = computed(() => {
  const vis = !s.hidden && s.tab === 'dash';
  return { camera: s.camOn && vis && s.widgets.includes('camera'), stock: !s.hidden && stockTab() && stockVisible.value, mse: playable(), ...(s.hidden ? { hidden: true } : {}) };
});
export function lease(): void { bridge.post({ type: 'lease', ...leaseWants.value }); }

// ------------------------------------------------------------------ slot presets (filmatch)
// Read again whenever what a slot holds changes (material, colour, linked spool); Change remembers another preset.
const takeMatches = (r: any) => { s.matches = Object.fromEntries(((r?.matches ?? []) as PresetMatch[]).map(m => [String(m.slot), m])); };
export async function loadMatches(): Promise<void> {
  try { takeMatches(await bridge.request({ type: 'preset_matches' })); } catch { /* the cards just show no preset line */ }
}
export async function pickPreset(slot: number, name: string | null): Promise<void> {
  if (s.matchBusy) return;
  s.matchBusy = true;
  try {
    takeMatches(await bridge.request({ type: 'preset_pick', slot, name }));
  }
  catch (e) { tracker.notify('error', t('msg.failed', { action: t('match.change'), error: message(e) })); }
  finally { s.matchBusy = false; }
}
const holds = () => JSON.stringify((s.status?.slots ?? []).map(sl => [sl.global_index, sl.status, sl.type, sl.color, sl.sku, sl.rfid, sl.brand, sl.spool_id]));

export function start(): () => void {
  bridge.attach();
  const off = bridge.onMessage(onMessage);
  const onVis = () => { s.hidden = document.hidden; };   // offLease says it: hidden, the plugin stops at once; shown, it starts
  document.addEventListener('visibilitychange', onVis);
  const timers = [
    // The plugin's lease lasts 25 s: renewed every 10 s while the page shows, and at once when what it wants changes
    // or the page is hidden or shown again (offLease). Hidden, the page says so and the plugin stops statuses and the camera.
    window.setInterval(() => { if (!s.hidden) lease(); }, LEASE_EVERY_MS),
    window.setInterval(() => { s.now = Date.now(); }, 1000),
    window.setInterval(() => { if (stockTab() && !s.hidden) void loadStock(false); }, 5000),
    window.setInterval(() => { if (s.tab === 'dash' && !s.hidden) void loadUsage(); }, 10000),
  ];
  // Spoolman can change from elsewhere (Spooler, Spoolman's own page): re-read the links while the page shows.
  const auto = autoRefresh({ load: () => loadSpools(true), every: () => s.refreshS, held: userBusy, onFailing: f => { s.spoolsRetrying = f; } });
  const offCfg = onConfig(m => { const v = cleanEvery(m.settings?.spoolman_refresh_s); if (v !== s.refreshS) { s.refreshS = v; auto.restart(); } });
  // Spooler says right away when it linked or unlinked a spool (its presence's "links"): re-read without waiting.
  const offLinks = watch(() => s.stock?.spooler?.links, (now, was) => { if (was !== undefined && now !== was) void loadSpools(true); });
  // What the printer does goes in the Activity log too.
  const offState = watch(() => s.status?.state, (now, was) => { if (now && was && now !== was) note(t('console.state', { state: tMaybe(`status.state.${now}`, now) })); });
  const offHolds = watch(holds, (now, was) => { if (now !== was && s.status) void loadMatches(); });
  const offLease = watch(() => JSON.stringify(leaseWants.value), lease, { immediate: true });
  // The Device tab's channel back after it was offline (the plugin restarted, was updated or OrcaSlicer slept): the
  // plugin may have no printer selected any more, so the page says hello again (GitHub #214). Never in the plugin tab.
  let hostWas = browserHostState();
  const offHost = onBrowserHostState(now => { const back = hostWas === 'offline' && now === 'connected'; hostWas = now; if (back && !helloInFlight) void hello(); });
  void hello();
  return () => { offHost(); off(); offCfg(); offLinks(); offState(); offHolds(); offLease(); auto.stop(); document.removeEventListener('visibilitychange', onVis); timers.forEach(clearInterval); };
}
