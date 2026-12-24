<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import InputText from '@orca-plugins/ui-foundation/src/ui/InputText.vue';
import ToggleSwitch from '@orca-plugins/ui-foundation/src/ui/ToggleSwitch.vue';
import { fuzzyFilter, OuiEmpty, OuiFileBrowser, OuiHint, OuiIcon, OuiPageHeader, OuiPanel, OuiSwatch, useFileBackend, type OuiFileBackend, type OuiFileBrowserLabels } from '@orca-plugins/ui-foundation/src/components';
import { printer, refresh } from '@orca-plugins/ui-foundation/src/icons';
import * as bridge from '../core/bridge';
import { s, run, tracker, targetKnown, printerName, controlsOff, busy, whyId } from '../app/store';
import { config } from '../app/settings';
import { ask } from '../core/dialog';
import { t, tn, fmt } from '../core/i18n';
import { message } from '../core/tracker';
import { clipLength, thumbSrc } from '../core/logic';
import { cloudRows, fileRevision, type FileRow } from '../core/fileRows';
import type { FileDetails, FileEntry, FileMaterial, FilesResult, VideoEntry, VideosResult } from '../app/types';
import { checkChoice, trayList } from '../core/printsetup';
import SlotPicker from '../print/SlotPicker.vue';
import { issueText, issueTone } from '../print/slots';

// The Files tab, on the shared file browser: what is on the printer, with multi-select and delete, and one file's
// details and print options beside the list. It is mounted while its tab is open, so the printer is asked for its
// files when the tab is opened, not before.
// What the Kobra X's LAN protocol offers (docs/protocol.md): file/listLocal of the storage's root, file/fileDetails,
// file/deleteBatch (several files in one message), file/listVideo and file/deleteVideo (one video per message). It has
// no folders to work with and no message to move, rename or create one, and no download. So the storage behind the
// browser lists and deletes, and nothing else: the browser then has no folder tree, no "Move to" and no dragging. The
// printer's two lists (print files, time-lapses) are a switch over the table.
type Place = 'local' | 'videos' | 'printer' | 'usb';
const place = ref<Place>('local');
// Over Anycubic Cloud 'local' is the account's cloud files, and the printer's own files and its USB stick are two more
// places (cloud.py CloudPrinter.list_files, orders 101-104): no time-lapses, no file details, and only the print options
// the cloud lists for the printer's model (cloud.py CloudConnection.view).
const onCloud = computed(() => s.status?.transport === 'cloud');
const cloudFiles = computed(() => onCloud.value && place.value === 'local');
const onRinkhals = computed(() => s.status?.transport === 'rinkhals');
// Time-lapses are listed for a connected printer (idle or printing).
const hasVideos = computed(() => s.phase === 'connected' && !onCloud.value && !onRinkhals.value);
const placeOk = (p: Place) => p === 'local' || (p === 'videos' ? hasVideos.value : onCloud.value);
/** The place argument of the file commands: only the cloud's printer and USB lists name one. */
const where = () => (onCloud.value && place.value !== 'local' && place.value !== 'videos' ? { place: place.value } : {});
// What the printer last listed. The rows are drawn from these (below), so they follow the page's language and clock.
const local = ref<FileRow[]>([]);
const ambiguous = computed(() => new Set(local.value.filter(f => f.ambiguous).map(f => f.id)));
const hasAmbiguous = (ids: string[]) => ids.some(id => ambiguous.value.has(id));
const videos = ref<VideoEntry[]>([]);
// Invalidate the rendered browser immediately, even on a round trip before Vue flushes.
// Reading the next list can still wait for the final state of the printer and storage.
const target = ref(0);
watch([() => s.epoch, () => s.info?.generation, () => s.info?.address, () => s.status?.transport, () => s.phase, place],
  () => { target.value++; }, { flush: 'sync' });
const thumbs = ref<Record<string, string>>({});
let listSeq = 0, detailSeq = 0, disposed = false;
onBeforeUnmount(() => { disposed = true; listSeq++; detailSeq++; });

/** The tracker has already told the user (no answer in time, or the same command still running): no second toast. */
class Said extends Error {}
const failed = (r: { reason: string; error?: string }) => (r.reason === 'error' ? new Error(r.error || t('common.unknown')) : new Said());
let deleting: Place = 'local';
function deletionReason(ids: string[]): string {
  if (hasAmbiguous(ids)) return t('files.changed');
  const st = s.status;
  if (!st || !['printing', 'paused'].includes(st.state) || place.value === 'videos') return '';
  // Cloud printer/USB delete orders require an idle printer, even for an unrelated file.
  if (onCloud.value && place.value !== 'local') return t('files.deleteCloudBusy');
  const source = onCloud.value ? 'cloud' : 'printer';
  const active = st.filename?.replace(/^\/+/, '');
  return active && ids.includes(active) && (!st.job_place || st.job_place === source) ? t('files.deleteActive', { name: active }) : '';
}
/** The browser confirms names. Bind the whole selection to the rows it showed, before sending anything. */
function deleteArgs(ids: string[]) {
  if (!cloudFiles.value) return { names: ids, ...where() };
  const refs = new Map<string, string | undefined>();
  for (const f of local.value) refs.set(f.name, !refs.has(f.name) && typeof f.cloud_ref === 'string' ? f.cloud_ref : undefined);
  if (listPending.value || ids.length !== files.selected.length || new Set(ids).size !== ids.length
      || ids.some((name, i) => name !== files.selected[i] || !refs.get(name))) {
    throw new Error(t('files.changed'));
  }
  return { names: ids, cloud_refs: Object.fromEntries(ids.map(name => [name, refs.get(name)])) };
}
const backend: OuiFileBackend = {
  async list() {
    const mine = ++listSeq, source = target.value;
    const current = () => mine === listSeq && source === target.value && !disposed;
    const generation = s.info?.generation;
    if (generation == null || disposed) throw new Error(t('files.waiting'));
    if (place.value === 'videos') {
      const result: VideosResult = await bridge.command('videos', {}, generation);
      if (!current()) return [];
      videos.value = result.videos ?? [];
      return recordings.value.map(v => ({ id: v.filename, name: v.name }));
    }
    const result: FilesResult = await bridge.command('files', where(), generation);
    if (!current()) return [];
    // The plugin caches thumbnails against the listed size and timestamp. Never overlay a stale local copy.
    thumbs.value = {};
    const entries = result.files ?? [];
    const listed: FileRow[] = onCloud.value ? cloudRows(entries, local.value, mine) : entries.map(f => ({ ...f, id: f.name }));
    // Never turn a selection involving namesakes into an armed selection of a different file or a smaller batch.
    if (hasAmbiguous(files.selected) || listed.some(f => f.ambiguous && files.selected.includes(f.name))) files.selected = [];
    local.value = listed;
    return listed;
  },
  // The browser has already asked. A delete that removed only some rejects with how many are left.
  async remove(ids) {
    const source = target.value, generation = s.info?.generation, listed = listSeq;
    if (generation == null || disposed) throw new Error(t('files.waiting'));
    const why = deletionReason(ids);
    if (why) throw new Error(why);
    deleting = place.value;
    if (deleting !== 'videos') {
      const r = await run({ key: 'files-delete', label: t('act.delete'), cmd: 'file_delete', generation, args: deleteArgs(ids), quiet: true });
      if (!r.ok) throw failed(r);
      if (r.result?.unverified || !Array.isArray(r.result?.files)) {
        tracker.notify('unknown', t('files.deleteUnverified'));
        throw new Said();
      }
      // The plugin answers with the list as it is now: a name still in it was not deleted.
      const now: FileEntry[] = (r.result as Partial<FilesResult> | null)?.files ?? [];
      const left = ids.filter(id => now.some(f => f.name === id)).length;
      if (left) throw new Error(t('files.deleteSome', { failed: left, n: ids.length, error: t('common.unknown') }));
      return;
    }
    // The printer deletes one video per message: one after the other, behind the one question.
    let last: { reason: string; error?: string } | null = null, count = 0;
    for (const [i, name] of ids.entries()) {
      if (source !== target.value || listed !== listSeq || disposed || controlsOff.value) {
        tracker.notify('unknown', t('files.deleteInterrupted', { left: ids.length - i + count, n: ids.length }));
        throw new Said();
      }
      const r = await run({ key: `vdel:${name}`, label: t('act.videoDelete'), cmd: 'video_delete', generation, args: { name }, quiet: true });
      if (!r.ok) { count++; last = r; }
    }
    if (last) throw ids.length === 1 ? failed(last) : new Error(t('files.deleteSome', { failed: count, n: ids.length, error: last.error || t('common.unknown') }));
  },
};
const files = useFileBackend(backend, {
  onDone: (_action, ids) => tracker.notify('success', ids.length === 1 ? t(deleting === 'videos' ? 'ok.videoDelete' : 'ok.delete') : t('ok.deleteMany', { n: ids.length })),
  onError: (_action, e) => { if (!(e instanceof Said)) tracker.notify('error', t('msg.failed', { action: t(deleting === 'videos' ? 'act.videoDelete' : 'act.delete'), error: message(e) })); },
});
const cannotDelete = computed(() => deletionReason(files.selected));
// Until there is a current selection, a menu from before a name collision must not reopen its question.
const needsSelection = computed(() => !!ambiguous.value.size && !files.selected.length);
// A refresh is the safe way out when the service lists several files with the same name.
// It also gives keyboard users an enabled action when Delete is unavailable.
function fileMenu(ids: string[]) {
  return hasAmbiguous(ids) ? [{ id: 'refresh', label: t('common.refresh'), icon: refresh, run: () => void files.reload() }] : [];
}
// The browser snapshots Delete's disabled state as it opens the menu, before a change of row
// can update readonly. When switching to or from a namesake, look at the new row first.
function prepareAction(event: MouseEvent | KeyboardEvent) {
  if (!ambiguous.value.size || event.defaultPrevented || !(event.target instanceof Element)) return;
  const direct = event instanceof KeyboardEvent && (event.key === 'Delete' || event.key === 'Backspace');
  if (event instanceof KeyboardEvent && (event.altKey || event.ctrlKey || event.metaKey ||
      !(direct || event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10')))) return;
  const row = event.target.closest<HTMLElement>('[data-file]'), id = row?.dataset.file;
  if (!row || !id) return;
  const same = files.selected.includes(id);
  const changed = !same && ambiguous.value.has(id) !== (needsSelection.value || hasAmbiguous(files.selected));
  if (!changed && !(event instanceof KeyboardEvent && !direct)) return;
  // Delete always acts on checked files. Only a plain preview follows the newly focused row.
  if (direct) {
    if (event.target !== row || (files.selected.length && !row.closest('[role="grid"]')?.querySelector('[data-file][aria-current="true"]'))) return;
    event.preventDefault(); event.stopPropagation();
    row.click();
    nextTick(() => {
      if (document.activeElement === row && files.selected.length === 1 && files.selected[0] === id && row.dataset.file === id && !ambiguous.value.has(id))
        row.dispatchEvent(new KeyboardEvent('keydown', { key: event.key, bubbles: true, cancelable: true }));
    });
    return;
  }
  event.preventDefault(); event.stopPropagation();
  const point = event instanceof MouseEvent ? { clientX: event.clientX, clientY: event.clientY } : {};
  if (!same) row.click();
  nextTick(() => {
    if (row.isConnected && files.selected.includes(id) && row.dataset.file === id)
      row.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, ...point }));
  });
}
const storageButtons = ref<HTMLElement | null>(null);
// No selection, open menu or preview belongs to another printer or storage.
watch(target, async source => {
  const previous = document.activeElement;
  files.selected = []; local.value = []; videos.value = []; thumbs.value = {};
  if (!placeOk(place.value)) { place.value = 'local'; return; }
  void files.reload();
  // The switch and the dialog both disappear with the old browser, including on a host change.
  // Replace lost focus only. Another action may already have moved it elsewhere.
  await nextTick();
  // Focus is lost when it is on <body> or, when the modal Dialog it was in went away, on that dialog itself (foundation 6.0).
  const at = document.activeElement;
  if (disposed || source !== target.value || !previous || previous.isConnected || (at !== document.body && !at?.matches('[role="dialog"], [role="alertdialog"]'))) return;
  const active = storageButtons.value?.querySelector<HTMLElement>('[aria-pressed="true"]');
  (active ?? document.querySelector<HTMLElement>('[data-tab="files"]'))?.focus();
});
function openList(to: Place) {
  if (to !== place.value && placeOk(to)) place.value = to;
}

// Storage comes with the status, in MB.
const disk = computed(() => { const st = s.status?.storage; return st?.total ? t('files.used', { used: fmt.bytes((st.used ?? 0) * 1e6), total: fmt.bytes(st.total * 1e6) }) : ''; });
const seconds = (ts: number) => (ts > 1e12 ? ts / 1000 : ts);

// ---------------------------------------------------------------- one file selected: its details and the print options
const selectedFile = computed(() => place.value !== 'videos' && files.selected.length === 1
  ? local.value.find(f => f.id === files.selected[0] && !f.ambiguous) : undefined);
const one = computed(() => selectedFile.value?.name ?? null);
const details = ref<FileDetails | null>(null);
const detailsError = ref('');
const detailRefresh = ref(0);
const revision = computed(() => selectedFile.value && fileRevision(selectedFile.value));
const fileKey = computed(() => JSON.stringify([target.value, one.value, revision.value]));
const slotKey = computed(() => JSON.stringify([s.status?.mode, s.status?.loaded_slot,
  s.status?.slots.map(sl => [sl.tray, sl.type, sl.color, sl.status, sl.usable])]));
const options = ref({ leveling: true, vibration: true, flow: false, timelapse: false });
type Option = keyof typeof options.value;
const OFF = { leveling: false, vibration: false, flow: false, timelapse: false };
// An option only where the printer takes it: on the LAN unless info/report features say it has not (unknown = offered);
// over Anycubic Cloud only when the cloud lists it for the model (features true; plugin.print_features does the same
// for the print window); through Rinkhals never (it starts the file by name).
const supports = (feature: string) => (onRinkhals.value ? false
  : onCloud.value ? s.status?.features?.[feature] === true : s.status?.features?.[feature] !== false);
const canLevel = computed(() => supports('auto_leveling_support'));
const canVibration = computed(() => supports('vibration_compensation_support'));
const canFlow = computed(() => supports('flow_calibration_support'));
const canTimelapse = computed(() => supports('camera_timelapse_support'));
const can = computed<Record<Option, boolean>>(() => ({ leveling: canLevel.value, vibration: canVibration.value, flow: canFlow.value, timelapse: canTimelapse.value }));
// None applies (reason.cloud, files.optionsRinkhals): the switches show off and the print sends them off, never a
// default the user can't see or change.
const noOptions = computed(() => onRinkhals.value || (onCloud.value && !Object.values(can.value).some(Boolean)));
/** Each option from the settings where the printer takes it, off where it does not. */
function initialOptions(): Record<Option, boolean> {
  const st = config.value?.settings, on = can.value;
  return { leveling: on.leveling && st?.auto_leveling !== false, vibration: on.vibration && st?.vibration_compensation !== false,
    flow: on.flow && st?.flow_calibration === true, timelapse: on.timelapse && st?.timelapse === true };
}
// The print options start from the settings for each file chosen (not again when only the printer answers anew).
watch(fileKey, () => { options.value = noOptions.value ? { ...OFF } : initialOptions(); });
// Over Anycubic Cloud the options can arrive after a file was chosen: one that becomes available starts from its
// setting, one that goes away turns off, and the others keep what the user set.
watch(can, (now, before) => {
  const changed = (Object.keys(now) as Option[]).filter(k => now[k] !== before[k]);
  if (!changed.length) return;
  const start = initialOptions();
  options.value = { ...options.value, ...Object.fromEntries(changed.map(k => [k, start[k]])) };
});
// Another printer with the same file name selected has other slots: its details are read again once it answers
// (a new generation), never from the printer being left.
watch([fileKey, slotKey, detailRefresh], async ([key], [previous]) => {
  const name = one.value, generation = s.info?.generation;
  details.value = null; detailsError.value = '';
  if (key !== previous) { trays.value = {}; picked.value = false; }
  const mine = ++detailSeq;
  if (!name || generation == null || !selectedFile.value) return;
  try {
    const r: FileDetails = (await bridge.command('file_details', { name, ...where() }, generation)) ?? {};
    if (mine !== detailSeq) return;
    details.value = r;
    if (!picked.value) trays.value = { ...(r.pick?.trays ?? {}) };
    const src = thumbSrc(r.thumbnail);
    if (src) thumbs.value = { ...thumbs.value, [name]: src };
  } catch (e) {
    if (mine === detailSeq) detailsError.value = message(e);
  }
});
const info = computed(() => details.value?.info ?? null);
// The slot picker (KBR-038): the print setup's rows, starting where the print maps each filament without a choice.
// Until a slot is picked the print goes as before (the plugin maps the loaded slots); once one is, every filament's
// slot is sent (trays, filaments) and checked like the print setup: another material blocks, a variant warns.
const pick = computed(() => details.value?.pick ?? null);
const trays = ref<Record<string, number>>({});
const picked = ref(false);
const choice = computed(() => (pick.value ? checkChoice(pick.value.filaments, pick.value.slots, trays.value, pick.value.colour_far) : null));
const issues = computed(() => (choice.value ? [...choice.value.blocking, ...choice.value.warnings, ...choice.value.hints] : []));
const issueLine = (i: (typeof issues.value)[number]) => issueText(i, pick.value!.filaments, pick.value!.slots);
const pickBlocked = computed(() => picked.value && !!choice.value?.blocking.length);
function choose(f: number, tray: number) { trays.value = { ...trays.value, [String(f)]: tray }; picked.value = true; }
/** file_print's trays and filaments once a slot is picked; nothing before (the plugin maps the loaded slots). */
const chosen = () => (pick.value && picked.value ? trayList(pick.value.filaments, trays.value) : {});
const materials = computed(() => details.value?.materials ?? []);
function slotLabel(g: number | null): string {
  const sl = g == null ? null : s.status?.slots.find(x => x.global_index === g);
  if (!sl) return t('files.mat.none');
  return `${sl.box_id < 0 ? t('ace.head') : t('ace.unit', { n: sl.box_id + 1 })} · ${t('slot.name', { n: sl.index + 1 })}`;
}
const problem = (m: FileMaterial) => (m.check === 'differs'
  ? t('files.mat.differs', { n: m.paint_index + 1, material: m.material, slot: slotLabel(m.slot), type: m.slot_type || t('slot.noType') })
  : m.check === 'missing' ? t('files.mat.missing', { n: m.paint_index + 1, material: m.material || t('slot.noType') }) : '');
// Read-only check of what the file needs against the slots the print would use (file_details, plugin side).
const mismatch = computed(() => materials.value.map(problem).filter(Boolean).join('; '));
const n0 = (v: number | null | undefined, d = 0) => (v == null ? '—' : fmt.number(v, d));
const facts = computed(() => {
  const i = info.value;
  if (!i) return [];
  return [
    { label: t('files.info.time'), value: i.estimated_s != null ? fmt.duration(i.estimated_s) : '—' },
    { label: t('files.info.layers'), value: n0(i.layers) },
    { label: t('files.info.filament'), value: i.filament_g != null ? fmt.grams(i.filament_g) : '—' },
    { label: t('files.info.layer'), value: i.layer_height != null ? `${n0(i.layer_height, 2)} mm` : '—' },
    { label: t('files.info.temps'), value: t('files.info.tempsValue', { nozzle: n0(i.nozzle_temp), bed: n0(i.bed_temp) }) },
    { label: t('files.info.nozzle'), value: i.nozzle != null ? `${n0(i.nozzle, 1)} mm` : '—' },
  ];
});
const pending = computed(() => !details.value && !detailsError.value);
const printOff = computed(() => !selectedFile.value || pending.value || files.loading || (cloudFiles.value && listPending.value) || !!controlsOff.value
  || busy.value.print || tracker.isBusy('print') || pickBlocked.value || (picked.value && !pick.value));
const printKey = computed(() => JSON.stringify([fileKey.value, slotKey.value, options.value, chosen(), issues.value,
  mismatch.value, info.value?.model_ok, info.value?.printer_model, detailsError.value, can.value]));
async function print() {
  const name = one.value, key = printKey.value, generation = s.info?.generation;
  const current = () => !disposed && !printOff.value && printKey.value === key;
  if (!name || generation == null || !current()) return;
  const o = noOptions.value ? OFF : options.value;
  const slotWarn = pick.value ? [...choice.value!.blocking, ...choice.value!.warnings].map(issueLine).join('\n') : mismatch.value ? t('files.mat.warn', { list: mismatch.value }) : '';
  const warn = [detailsError.value ? t('files.detailsError', { error: detailsError.value }) : '', slotWarn,
    info.value && !info.value.model_ok ? t('files.modelOther', { model: info.value.printer_model }) : ''].filter(Boolean).join('\n');
  // The options are the switches right above the button: the question does not read them back, only what is wrong.
  if (!await ask({ title: t('confirm.print.title'), text: t('confirm.print.text', { name, printer: printerName.value }) + (warn ? '\n' + warn : ''),
    yes: t('confirm.print.yes'), no: t('common.cancel'), danger: !!warn }, current) || !current()) return;
  const r = await run({ key: 'print', label: t('act.print'), cmd: 'file_print', generation, args: { name, revision: revision.value,
    auto_leveling: canLevel.value && o.leveling, vibration_compensation: canVibration.value && o.vibration,
    flow_calibration: canFlow.value && o.flow, timelapse: canTimelapse.value && o.timelapse, ...chosen(), ...where() },
    okText: t('ok.print'), timeoutMs: 60000 });
  if (r.ok && key === printKey.value) files.selected = [];
}
// Enter or a double click on a file: it becomes the one selected, with the keyboard on Start printing.
let focusAfterCheck: { key: string; from: Element | null } | null = null;
function focusStart() {
  const intent = focusAfterCheck;
  if (!intent || pending.value) return;
  focusAfterCheck = null;
  if (disposed || printOff.value || intent.key !== fileKey.value || intent.from !== document.activeElement) return;
  document.querySelector<HTMLElement>('[data-focus-key="print-start"]')?.focus();
}
// The browser restores list focus in its updated hook. Hand off only after that update has finished.
watch([fileKey, pending], ([key]) => {
  if (focusAfterCheck?.key !== key) focusAfterCheck = null;
  else void nextTick(focusStart);
});
async function onOpen(id: string) {
  if (place.value === 'videos') return;
  files.selected = [id];
  focusAfterCheck = selectedFile.value ? { key: fileKey.value, from: document.activeElement } : null;
  await nextTick();
  focusStart();
}

// ---------------------------------------------------------------- what the browser shows
const query = ref('');
// Every print file here is G-code and its name says so: only the odd one out is tagged.
const KIND: Record<string, string> = { '3mf': '3MF' };
const kind = (name: string) => KIND[name.slice(name.lastIndexOf('.') + 1).toLowerCase()];
const places = computed<{ id: Place; name: string }[]>(() => (onCloud.value
  ? [{ id: 'local', name: t('cloud.title') }, { id: 'printer', name: t('files.printer') }, { id: 'usb', name: t('files.usb') }]
  : [{ id: 'local', name: t('files.local') }, { id: 'videos', name: t('videos.title') }]));
const needle = computed(() => query.value.trim().toLowerCase());
const NEWEST = { key: 'modified', down: true } as const;   // a printer's list reads newest first: the file just sent is on top
// The search is fuzzy (case, accents and separators do not matter; the letters in order): best match first, matches marked.
// A time-lapse is listed by the print it recorded (its file name is the printer's own, with a timestamp in it) and is
// found by either; an empty recording says so in place of its size.
const found = <T,>(list: T[], nameOf: (x: T) => string) => (needle.value ? fuzzyFilter(list, query.value, nameOf) : list.map(item => ({ item, match: null })));
// The row, its accessible name and the question must identify the same recording, even
// when a search hides its namesake. Two recordings can share a displayed minute.
const recordings = computed(() => {
  const groups = new Map<string, VideoEntry[]>();
  for (const v of videos.value) {
    const title = v.name || v.filename;
    if (!groups.has(title)) groups.set(title, []);
    groups.get(title)!.push(v);
  }
  const labels = new Map<string, string>();
  for (const [title, group] of groups) {
    if (group.length < 2) continue;
    const times = group.map(v => v.created ? fmt.dateTime(v.created) : '');
    const distinct = times.every(Boolean) && new Set(times).size === group.length;
    group.forEach((v, i) => labels.set(v.filename, `${title} · ${distinct ? times[i] : v.filename}`));
  }
  return videos.value.map(v => ({ ...v, name: labels.get(v.filename) ?? (v.name || v.filename) }));
});
const rows = computed(() => (place.value === 'videos'
  ? found(recordings.value, v => `${v.name} ${v.filename}`).map(({ item: v, match }) => ({ match: match?.hits,
    id: v.filename, name: v.name, size: v.size, sizeText: v.empty ? t('videos.aborted') : fmt.bytes(v.size), modified: v.created || null, modifiedText: v.created ? fmt.when(v.created, s.now / 1000) : undefined,
    kind: v.empty ? undefined : clipLength(v.duration) || undefined,
    facts: [{ label: t('videos.col.length'), value: v.empty ? t('videos.abortedHint') : clipLength(v.duration) || '—' },
      ...(v.created ? [{ label: t('videos.col.recorded'), value: fmt.dateTime(v.created) }] : [])] }))
  : found(local.value, f => f.name).map(({ item: f, match }) => ({ match: match?.hits,
    id: f.id, name: f.name, size: f.size, sizeText: fmt.bytes(f.size), modified: f.timestamp ? seconds(f.timestamp) : null, modifiedText: f.timestamp ? fmt.when(seconds(f.timestamp), s.now / 1000) : undefined,
    kind: kind(f.name), thumb: thumbs.value[f.id] || thumbSrc(f.thumbnail) || null, facts: one.value === f.id ? facts.value : undefined }))));
// Withdraw the whole question on reload or filtering before the browser can drop a missing member.
const listPending = computed(() => {
  if (files.loading || files.error) return true;
  if (!needle.value) return false;
  const visible = new Set(rows.value.map(row => row.id));
  return files.selected.some(name => !visible.has(name));
});
const readOnly = computed(() => !!controlsOff.value || !!cannotDelete.value || needsSelection.value || listPending.value);
const browserEvents = computed(() => {
  // A dialog can still emit from the previous keyed browser until the next render.
  const source = target.value;
  return { ...files.on, delete(ids: string[]) {
    if (disposed || s.tab !== 'files' || source !== target.value || readOnly.value) return;
    if (ids.length !== files.selected.length || ids.some((id, i) => id !== files.selected[i])) return;
    files.on.delete(ids);
  } };
});
const total = computed(() => (place.value === 'videos' ? videos.value.length : local.value.length));
const labels = computed<OuiFileBrowserLabels>(() => {
  const vid = place.value === 'videos';
  const storage = t(cloudFiles.value ? 'cloud.title' : place.value === 'usb' ? 'files.usb' : 'files.printer');
  return {
    folders: t('files.places'), files: vid ? t('videos.title') : t('files.title'), name: t('files.col.name'), size: t('files.col.size'),
    modified: vid ? t('videos.col.recorded') : t('files.col.modified'), selectAll: t('files.selectAll'), select: name => t('files.select', { name }),
    items: n => (needle.value ? t('files.count', { shown: n, total: total.value }) : tn(vid ? 'videos.count' : 'files.items', n)), selected: n => tn('files.selected', n),
    clear: t('common.clear'), moveTo: '', remove: t('files.delete'),
    removeTitle: n => tn(vid ? 'videos.deleteTitle' : 'files.deleteTitle', n), removeText: t('files.deleteText', { storage }), andMore: n => t('files.andMore', { n }), cancel: t('common.cancel'),
    empty: needle.value ? t('files.noMatch', { q: query.value.trim() }) : vid ? t('videos.empty') : t(onCloud.value && place.value === 'local' ? 'files.cloud.empty' : 'files.empty'),
    emptyText: needle.value || onCloud.value ? undefined : vid ? t('videos.emptyHint') : t('files.emptyHint'),
    loading: vid ? t('videos.loading') : t('files.loading'), loadFailed: vid ? t('videos.loadFailed') : t('files.loadFailed'), retry: t('common.retry'),
    nothingSelected: t('files.noneSelected'), nothingSelectedText: vid ? undefined : t('files.selectHint'),
    listView: t('files.view.list'), gridView: t('files.view.grid'), refresh: t('common.refresh'),
  };
});
</script>

<template>
  <OuiPageHeader :title="t('nav.files')" data-test="files-head">
    <template #meta><span data-test="disk">{{ onCloud ? places.find(p => p.id === place)?.name : disk }}</span></template>
    <template #actions>
      <OuiHint v-if="hasVideos" :label="t('videos.title')" :text="t('videos.noDownload')" data-test="videos-note" />
      <Button severity="secondary" :label="t('common.refresh')" :loading="files.loading" :disabled="!targetKnown" data-test="refresh" @click="files.reload()">
        <template #icon><OuiIcon :icon="refresh" :size="14" /></template></Button>
    </template>
  </OuiPageHeader>

  <div class="kc-msgs" data-msgs="files" />
  <p v-if="cannotDelete" id="fv-delete-why" class="fv-warn" data-test="delete-why" role="status">{{ cannotDelete }}</p>

  <OuiPanel v-if="!targetKnown" flush>
    <OuiEmpty state="offline" :title="t(s.phase === 'noCertificate' ? 'files.noCertificate' : s.phase === 'noTarget' ? 'files.noTarget' : 'files.waiting')" data-test="files-why" />
  </OuiPanel>

  <!-- The rows are this page's (search, language, the opened file's picture and facts); the rest is the storage's. -->
  <OuiFileBrowser v-else :key="target" fill v-bind="files.props" :files="rows" :ranked="!!needle" :labels="labels" :sort="NEWEST"
                  :readonly="readOnly" :describedby="cannotDelete ? 'fv-delete-why' : whyId(false)" :data-place="place" view-key="kobracontrol"
                  :file-menu="fileMenu" v-on="browserEvents" @open="onOpen" @focusout="focusAfterCheck = null"
                  @contextmenu.capture="prepareAction" @keydown.capture="prepareAction">
    <template #toolbar>
      <span v-if="hasVideos || onCloud" ref="storageButtons" class="kc-seg" role="group" :aria-label="t('files.places')" data-test="files-lists">
        <Button v-for="p in places" :key="p.id" size="small" :severity="place === p.id ? undefined : 'secondary'" :text="place !== p.id" :aria-pressed="place === p.id"
                :label="p.name" :data-list="p.id" @click="openList(p.id)" />
      </span>
      <span class="oui-spacer" />
      <InputText v-model="query" type="search" size="small" :placeholder="t('files.searchPh')" :aria-label="t('files.search')" class="fv-q" data-test="files-q" autocomplete="off" autocorrect="off" autocapitalize="off" :spellcheck="false" />
    </template>
    <template v-if="place !== 'videos'" #actions="{ file }">
      <div v-if="selectedFile" class="fv-print" role="region" :aria-label="t('files.panel', { name: file.name })" data-test="print-panel">
        <p v-if="detailsError" class="kc-err" role="alert">{{ t('files.detailsError', { error: detailsError }) }}</p>
        <Button v-if="detailsError" :label="t('common.retry')" outlined data-test="retry-details" @click="detailRefresh++" />
        <OuiEmpty v-else-if="pending" compact state="loading" :title="t('files.detailsLoading')" role="status" />
        <p v-if="info && !info.model_ok" class="fv-warn" role="alert" data-test="model-warn">{{ t('files.modelOther', { model: info.printer_model }) }}</p>
        <div v-if="pick && pick.filaments.length" class="fv-mats" data-test="slot-pick">
          <p class="oui-label">{{ t('files.mat.title') }}</p>
          <ul>
            <li v-for="f in pick.filaments" :key="f.index" :data-mat="f.index">
              <span class="fv-mat oui-muted">{{ t('files.mat.name', { n: f.index + 1 }) }}<template v-if="f.grams"> · {{ fmt.grams(f.grams) }}</template></span>
              <SlotPicker :filament="f" :slots="pick.slots" :tray="trays[String(f.index)] ?? -1" :disabled="!!controlsOff"
                          :invalid="!!choice?.blocking.some(i => i.f === f.index)" @pick="v => choose(f.index, v)" />
            </li>
          </ul>
          <ul v-if="issues.length" class="fv-issues" role="list" aria-live="polite" data-test="pick-issues">
            <li v-for="i in issues" :key="i.id" class="fv-note" :data-tone="issueTone(i)" :data-kind="i.kind">{{ issueLine(i) }}</li>
          </ul>
          <p v-if="pickBlocked" class="fv-warn" role="alert" data-test="pick-blocked">{{ t('pd.blocked') }}</p>
        </div>
        <p v-else-if="details && onRinkhals" class="oui-meta" data-test="pick-rinkhals">{{ t('files.pick.rinkhals') }}</p>
        <div v-if="materials.length && !pick" class="fv-mats">
          <p class="oui-label">{{ t('files.mat.title') }}</p>
          <ul>
            <li v-for="m in materials" :key="m.paint_index" :data-mat="m.paint_index" :data-check="m.check">
              <span class="fv-mat"><OuiSwatch :color="m.colour || null" /><span>{{ fmt.pair(t('files.mat.name', { n: m.paint_index + 1 }), m.material || t('slot.noType')) }} · {{ fmt.grams(m.grams) }}</span></span>
              <span class="fv-mat"><span class="oui-muted" aria-hidden="true">→</span><OuiSwatch :color="m.slot_colour || null" /><span>{{ slotLabel(m.slot) }}<template v-if="m.slot_type"> ({{ m.slot_type }})</template></span></span>
            </li>
          </ul>
          <p v-if="mismatch" class="fv-warn" role="alert" data-test="mat-warn">{{ t('files.mat.warn', { list: mismatch }) }}</p>
        </div>
        <!-- When none applies (a cloud model with no print options, Rinkhals): the same switches, off, with the reason. -->
        <fieldset class="fv-opts" :disabled="noOptions" :aria-describedby="noOptions ? 'opt-why' : undefined" data-test="print-options">
          <legend class="oui-label">{{ t('files.options') }}</legend>
          <p v-if="noOptions" id="opt-why" class="oui-meta" :data-test="onCloud ? 'options-cloud' : 'options-rinkhals'">{{ t(onCloud ? 'reason.cloud' : 'files.optionsRinkhals') }}</p>
          <label v-if="noOptions || canLevel" class="fv-opt" for="opt-level"><span>{{ t('files.autoLeveling') }}</span><ToggleSwitch v-model="options.leveling" input-id="opt-level" data-opt="auto_leveling" /></label>
          <label v-if="noOptions || canVibration" class="fv-opt" for="opt-vib"><span>{{ t('files.vibration') }}</span><ToggleSwitch v-model="options.vibration" input-id="opt-vib" data-opt="vibration_compensation" /></label>
          <label v-if="canFlow" class="fv-opt" for="opt-flow"><span>{{ t('files.flow') }}</span><ToggleSwitch v-model="options.flow" input-id="opt-flow" data-opt="flow_calibration" /></label>
          <label v-if="canTimelapse" class="fv-opt" for="opt-tl"><span>{{ t('files.timelapse') }}</span><ToggleSwitch v-model="options.timelapse" input-id="opt-tl" data-opt="timelapse" /></label>
        </fieldset>
        <Button :label="t('files.startPrint')" :disabled="printOff" :aria-describedby="whyId(busy.print)" :title="controlsOff || (busy.print ? t('reason.noPrintNow') : undefined)" :loading="tracker.isBusy('print')" data-test="print-start" data-focus-key="print-start" @click="print">
          <template #icon><OuiIcon :icon="printer" :size="14" /></template></Button>
      </div>
    </template>
  </OuiFileBrowser>
</template>

<style>
.fv-q { width: 220px; max-width: 100%; }
.fv-print { flex: 1 1 100%; display: grid; gap: var(--oui-s3); min-width: 0; }
.fv-print > .oui-btn { justify-self: start; }
.fv-warn { font-size: var(--oui-text-sm); font-weight: 600; color: var(--oui-warning); }
.fv-mats ul { list-style: none; margin: var(--oui-s1) 0 0; padding: 0; display: grid; gap: var(--oui-s1); }
.fv-issues { display: grid; gap: 2px; margin: 0; padding: 0; list-style: none; }
.fv-note { font-size: var(--oui-text-sm); color: var(--oui-tone); }
.fv-note[data-tone="info"] { color: var(--oui-muted); }
.fv-mats li { display: flex; flex-wrap: wrap; align-items: center; gap: 2px var(--oui-s2); }
.fv-mat { display: inline-flex; align-items: center; gap: 6px; min-width: 0; }
.fv-mats li[data-check='differs'], .fv-mats li[data-check='missing'] { color: var(--oui-warning); }
.fv-opts { display: grid; gap: var(--oui-s1); margin: 0; padding: 0; border: 0; }
.fv-opt { display: flex; align-items: center; justify-content: space-between; gap: var(--oui-s3); min-height: 32px; }
</style>
