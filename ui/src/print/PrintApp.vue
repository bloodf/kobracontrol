<script setup lang="ts">
// Kobra Control — print setup: opened by the plugin after OrcaSlicer's Print (plugin.ask_print), pre-filled from that
// dialog's choice. Top to bottom: the job's name, the plate beside its time and filament, one row per filament with the
// slot it prints from, the printer and its slots, the print options as switches (as in Files and Settings), then
// Cancel / Start print. The plugin checks the answer again; this page only shows the
// choice and keeps Start print off while it can't be printed.
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import Checkbox from '@orca-plugins/ui-foundation/src/ui/Checkbox.vue';
import InputText from '@orca-plugins/ui-foundation/src/ui/InputText.vue';
import ToggleSwitch from '@orca-plugins/ui-foundation/src/ui/ToggleSwitch.vue';
import { OuiAppBar, OuiBanner, OuiHint, OuiIcon, OuiPrinterSelect, OuiStatus } from '@orca-plugins/ui-foundation/src/components';
import { ace as aceIcon, clock, play, plate as plateIcon, refresh, settings as settingsIcon, spool } from '@orca-plugins/ui-foundation/src/icons';
import * as bridge from '../core/bridge';
import { boot } from '../core/boot';
import { fmt, t, tMaybe } from '../core/i18n';
import type { MessageKey } from '../core/messages';
import { checkChoice, issueKey, type PdFilament, type PdIssue, type PdSlot } from '../core/printsetup';
import SlotPicker from './SlotPicker.vue';
import { issueText as issueTextOf, issueTone, slotName } from './slots';

interface Option { key: string; on: boolean; lock: '' | 'setting' | 'unsupported' }
/** Kobra X filament changes timed and weighed from the G-code's ";;;" change commands (gcode_check.swap_estimate). */
interface KobraX { changes: number; swap_s: number; fixed_s: number; orca_s: number; seconds: number; purge_counted: boolean;
  purge_g: number; grams: number; source?: 'commands' | 'matrix'; metres?: number | null; cost?: number | null;
  bookable?: boolean; purge?: { tool: number; grams: number; metres: number }[] }
interface Data {
  printer: { name: string; host: string; state: string; can_print: boolean; model?: string; rinkhals?: boolean;
    /** Kobra print setup before OrcaSlicer's upload, printer busy: the file may be stored without printing. */ upload_only?: boolean;
    /** The saved printer in use and the ones to pick from (Settings > Printers; none: no choice). */ id?: string; choices?: { id: string; name: string; address?: string }[] };
  job: { name?: string; plate?: number; seconds?: number; grams?: number; metres?: number; thumbnail?: string; kobra_x?: KobraX };
  filaments: PdFilament[]; slots: PdSlot[]; trays: Record<string, number>; options: Option[];
  /** "<filament>:<tray>" pairs whose colours differ, judged by the plugin (filmatch.delta_e). */ colour_far?: string[];
  auto_feed: boolean | null; remember: boolean;
}
const D = reactive(boot.data as Data);
const slots = ref<PdSlot[]>(D.slots);
const state = ref(D.printer.state);
const canPrintNow = ref(D.printer.can_print !== false);
const name = ref(D.job.name ?? '');
const trays = reactive<Record<string, number>>({ ...D.trays });
const options = reactive<Record<string, boolean>>(Object.fromEntries(D.options.map(o => [o.key, o.on])));
const autoFeed = ref(D.auto_feed);
const remember = ref(D.remember);
const bookPurge = ref(false);
const sent = ref(false);
const refreshing = ref(false);
const settingsSent = ref(false);
// Another saved printer picked next to Start print: the plugin makes it the one in use and sends this window its
// slots and options ({page}); Start print stays off until they are here.
const printerId = ref(D.printer.id ?? '');
const switching = ref(false);
const choices = computed(() => D.printer.choices ?? []);
function pickPrinter(id: string) {
  if (!id || id === printerId.value) return;
  printerId.value = id;
  switching.value = true;
  bridge.post({ printer: id });
}
function usePage(p: Data) {
  Object.assign(D, p);
  bookPurge.value = false;
  slots.value = p.slots;
  state.value = p.printer.state;
  canPrintNow.value = p.printer.can_print !== false;
  for (const k of Object.keys(trays)) delete trays[k];
  Object.assign(trays, p.trays);
  for (const k of Object.keys(options)) delete options[k];
  Object.assign(options, Object.fromEntries(p.options.map(o => [o.key, o.on])));
  autoFeed.value = p.auto_feed;
  printerId.value = p.printer.id ?? printerId.value;
  switching.value = false;
  refreshing.value = false;   // a Refresh asked of the printer before: its slots are this page's now
}

const OPTION_LABEL: Record<string, MessageKey> = { auto_leveling: 'files.autoLeveling', vibration_compensation: 'files.vibration',
  timelapse: 'files.timelapse', flow_calibration: 'files.flow' };
const ORDER = ['auto_leveling', 'vibration_compensation', 'timelapse', 'flow_calibration'];
const shownOptions = computed(() => [...D.options].sort((a, b) => ORDER.indexOf(a.key) - ORDER.indexOf(b.key)));

const choice = computed(() => checkChoice(D.filaments, slots.value, trays, D.colour_far ?? []));
const issues = computed(() => [...choice.value.blocking, ...choice.value.warnings, ...choice.value.hints]);
const invalid = (f: number) => choice.value.blocking.some(i => i.f === f);

const issueText = (i: PdIssue) => issueTextOf(i, D.filaments, slots.value);
const tone = issueTone;

// "Use anyway" belongs to one exact set of same-family warnings: another choice or a slot change clears it.
const ackFor = ref('');
const ackReset = ref(false);
const acked = computed({
  get: () => !!choice.value.warnings.length && ackFor.value === issueKey(choice.value.warnings),
  set: (v: boolean) => { ackFor.value = v ? issueKey(choice.value.warnings) : ''; ackReset.value = false; },
});
watch(() => issueKey(choice.value.warnings), now => {
  if (ackFor.value && ackFor.value !== now) { ackFor.value = ''; ackReset.value = true; }
  if (!now) ackReset.value = false;
});

const busy = computed(() => !canPrintNow.value || switching.value);
const uploadOnly = computed(() => !!D.printer.upload_only && !canPrintNow.value && !switching.value && !sent.value);
const locked = computed(() => busy.value || sent.value);
const blocked = computed(() => choice.value.blocking.length > 0);
const canPrint = computed(() => !locked.value && !blocked.value && (!choice.value.warnings.length || acked.value));
const why = computed(() => locked.value ? '' : blocked.value ? t('pd.blocked') : !canPrint.value ? t('pd.needAck') : '');
const stateText = computed(() => tMaybe(`status.state.${state.value}`, state.value));
const lockText = (o: Option) => (o.lock ? t(o.lock === 'setting' ? 'pd.lock.setting' : 'pd.lock.unsupported') : '');
// A Kobra X G-code with timed changes: the time with them in place of OrcaSlicer's fixed time per change, and the
// grams with the purge OrcaSlicer does not count (none added when it does).
const kx = computed(() => D.job.kobra_x);
const grams = computed(() => (kx.value && !kx.value.purge_counted ? kx.value.grams : D.job.grams));
const metres = computed(() => kx.value?.metres ?? D.job.metres);
const seconds = computed(() => kx.value && kx.value.source !== 'matrix' ? kx.value.seconds : D.job.seconds);
const kxTime = computed(() => {
  const k = kx.value;
  if (!k || k.source === 'matrix') return '';
  const p = { n: k.changes, each: fmt.number(k.swap_s / Math.max(1, k.changes), 1), orca: fmt.duration(k.orca_s), fixed: fmt.number(k.fixed_s, 0) };
  return t(k.fixed_s > 0 ? 'pd.kx.replaced' : 'pd.kx.added', p);
});
const kxPurge = computed(() => {
  const k = kx.value;
  if (!k) return '';
  if (k.purge_counted) return t('pd.kx.purgeCounted');
  return k.purge_g > 0 ? t(k.source === 'matrix' ? 'pd.kx.matrix' : 'pd.kx.purge', { g: `${fmt.number(k.purge_g, k.purge_g < 1 ? 2 : 1)} g` }) : '';
});
const usage = computed(() => [grams.value ? fmt.grams(grams.value) : '', metres.value ? `${fmt.number(metres.value, 2)} m` : '']
  .filter(Boolean).join(' / '));

function pick(f: number, tray: number) { trays[String(f)] = tray; }
function refreshSlots() { refreshing.value = true; bridge.post({ refresh: true }); }
function openSettings() { settingsSent.value = true; bridge.post({ open_settings: true }); }
function print() {
  if (!canPrint.value) return;
  sent.value = true;
  bridge.submit({ name: name.value, trays: { ...trays }, options: { ...options }, remember: remember.value, printer: printerId.value,
    ...(kx.value?.bookable && bookPurge.value ? { book_purge: true } : {}),
    acknowledged: choice.value.warnings.map(w => w.id), ...(autoFeed.value === null ? {} : { auto_feed: autoFeed.value }) });
}
function upload() {
  if (!uploadOnly.value) return;
  sent.value = true;
  bridge.submit({ upload_only: true, printer: printerId.value });
}
const cancel = () => { if (!sent.value) bridge.submit({ cancelled: true }); };

// Capture phase: an open slot picker closes itself first; Escape on the page cancels.
function onKey(e: KeyboardEvent) {
  if (e.key === 'Escape' && !document.querySelector('[data-oui-overlay="popover"], [data-oui-overlay="select"]')) cancel();
}
onMounted(() => {
  bridge.attach();
  bridge.onMessage(m => {   // slots or state changed on the printer while the window is open, or a Refresh answered
    if (m && m.page) { usePage(m.page as Data); return; }
    if (!m || !Array.isArray(m.slots) || switching.value) return;
    slots.value = m.slots;
    refreshing.value = false;
    if (typeof m.state === 'string') state.value = m.state;
    if (typeof m.can_print === 'boolean') canPrintNow.value = m.can_print;
    if (Array.isArray(m.colour_far)) D.colour_far = m.colour_far;
  });
  document.addEventListener('keydown', onKey, true);
  bridge.post({ ready: true });
});
onBeforeUnmount(() => document.removeEventListener('keydown', onKey, true));
</script>

<template>
  <OuiAppBar :name="t('pd.title')">
    <template #mark>
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M10 6H7L4 9V15L7 18H10M14 6H17L20 9V15L17 18H14M4 12H20" /></svg>
    </template>
  </OuiAppBar>

  <main class="oui-page pd">
    <label class="pd-name" for="pd-name"><span class="oui-label">{{ t('pd.taskName') }}</span>
      <InputText id="pd-name" v-model="name" :disabled="sent" maxlength="120" data-test="name" fluid />
    </label>

    <!-- The plate's picture, small, with what the print takes beside it: the options below stay above the footer. -->
    <section class="pd-plate" :aria-label="t('pd.thumb')">
      <img v-if="D.job.thumbnail" class="pd-thumb" :src="'data:image/png;base64,' + D.job.thumbnail" :alt="t('pd.thumb')" />
      <OuiIcon v-else :icon="plateIcon" :size="56" class="pd-thumb pd-thumb-none" />
      <div class="pd-about">
        <span class="pd-for">{{ t('pd.for', { model: D.printer.model || 'Anycubic' }) }}<template v-if="D.job.plate"> · {{ t('pd.plate', { n: D.job.plate }) }}</template></span>
        <dl class="pd-facts">
          <div v-if="seconds || kxTime"><dt><OuiIcon :icon="clock" :size="15" /><span>{{ t('pd.time') }}</span></dt><dd class="oui-num">{{ fmt.duration(seconds) }}</dd>
            <dd v-if="kxTime" class="pd-kx" data-test="kx-time">{{ kxTime }}</dd></div>
          <div v-if="usage"><dt><OuiIcon :icon="spool" :size="15" /><span>{{ t('pd.use') }}</span></dt><dd class="oui-num">{{ usage }}</dd>
            <dd v-if="kxPurge" class="pd-kx" data-test="kx-purge">{{ kxPurge }}</dd>
            <dd v-if="kx?.purge?.length" class="pd-kx">
              <details class="pd-kx-details">
                <summary>{{ t('pd.kx.details') }}</summary>
                <div v-for="row in kx.purge" :key="row.tool" class="oui-num">{{ t('files.mat.name', { n: row.tool + 1 }) }} · {{ fmt.number(row.grams, 2) }} g / {{ fmt.number(row.metres, 3) }} m</div>
                <div v-if="kx.cost != null">{{ t('pd.kx.cost', { cost: fmt.number(kx.cost, 2) }) }}</div>
              </details>
            </dd></div>
        </dl>
      </div>
    </section>

    <section aria-labelledby="pd-fils" class="pd-section">
      <h2 id="pd-fils" class="oui-sr">{{ t('pd.filaments') }}</h2>
      <label v-if="kx?.bookable && !uploadOnly" class="pd-check" for="pd-book-purge">
        <Checkbox v-model="bookPurge" input-id="pd-book-purge" :disabled="locked" binary />{{ t('pd.kx.book') }}
      </label>
      <p v-if="D.printer.rinkhals" class="pd-note">{{ t('files.pick.rinkhals') }}</p>
      <div class="pd-chips">
        <SlotPicker v-for="f in D.filaments" :key="f.index" :filament="f" :slots="slots" :tray="trays[String(f.index)] ?? -1"
                    :disabled="locked || D.printer.rinkhals" :invalid="invalid(f.index)" @pick="v => pick(f.index, v)" />
      </div>
      <ul v-if="issues.length" class="pd-issues" role="list" aria-live="polite">
        <li v-for="i in issues" :key="i.id" class="pd-note" :data-tone="tone(i)" :data-kind="i.kind">{{ issueText(i) }}</li>
      </ul>
      <template v-if="choice.warnings.length && !locked">
        <p v-if="ackReset" class="pd-note" data-tone="warn" role="status">{{ t('pd.ackReset') }}</p>
        <label class="pd-check" for="pd-ack"><Checkbox v-model="acked" input-id="pd-ack" binary data-test="ack" />{{ t('pd.ack') }}</label>
      </template>
    </section>

    <section class="pd-section" aria-labelledby="pd-p">
      <div class="pd-head">
        <h2 id="pd-p" class="pd-h">{{ t('pd.printerLabel') }}</h2>
        <Button text rounded size="small" :aria-label="t('pd.refresh')" :title="t('pd.refresh')" :loading="refreshing" data-test="refresh" @click="refreshSlots">
          <template #icon><OuiIcon :icon="refresh" :size="15" /></template></Button>
      </div>
      <div class="pd-printer">
        <!-- Several saved printers: the card's name is the choice itself (the plugin makes the picked one the printer in use). -->
        <span class="pd-printer-id"><OuiPrinterSelect v-if="choices.length > 1" :model-value="printerId" :printers="choices" :disabled="sent" :loading="switching"
                                                      :label="t('pd.printerLabel')" data-test="printer-pick" @update:model-value="pickPrinter(String($event))" />
          <span v-if="choices.length > 1" class="oui-meta oui-truncate">{{ D.printer.host }}</span>
          <span v-else class="oui-strong oui-truncate">{{ D.printer.name }} · {{ D.printer.host }}</span>
          <OuiStatus :state="busy ? 'busy' : 'ok'" variant="plain" data-test="state">{{ stateText }}</OuiStatus></span>
        <span class="pd-ace" role="img" :aria-label="t('pd.slotsAria', { list: fmt.list(slots.map(s => t('pd.slotItem', { slot: slotName(s), what: s.usable ? s.type : t('slot.empty') }))) })">
          <OuiIcon :icon="aceIcon" :size="18" />
          <span v-for="s in slots" :key="s.tray" class="pd-sq" :data-empty="!s.usable || undefined" :style="s.usable ? { background: s.colour } : {}" :title="slotName(s) + (s.spool ? ' · ' + s.spool : '')" />
        </span>
      </div>
      <OuiBanner v-if="busy && !switching" tone="warn" :title="t(D.printer.upload_only ? 'pd.busyUpload' : 'pd.busy', { state: stateText })" role="status" data-test="busy" />
    </section>

    <section class="pd-section" aria-labelledby="pd-o">
      <h2 id="pd-o" class="pd-h">{{ t('pd.options') }}</h2>
      <p v-if="D.printer.rinkhals" class="pd-note">{{ t('files.optionsRinkhals') }}</p>
      <div class="pd-opts">
        <div v-for="o in shownOptions" :key="o.key" class="pd-opt" :data-option="o.key" :data-locked="(o.lock || locked) || undefined">
          <label :for="`pd-o-${o.key}`">{{ t(OPTION_LABEL[o.key]) }}</label>
          <OuiHint v-if="o.lock" :id="`pd-o-${o.key}-why`" :label="t(OPTION_LABEL[o.key])" :text="lockText(o)" />
          <ToggleSwitch v-model="options[o.key]" :input-id="`pd-o-${o.key}`" :disabled="!!o.lock || locked"
                        :pt="{ input: { 'aria-describedby': o.lock ? `pd-o-${o.key}-why` : undefined } }" />
        </div>
        <div v-if="autoFeed !== null" class="pd-opt" data-option="auto_feed" :data-locked="locked || undefined">
          <label for="pd-o-feed">{{ t('assist.autoFeed') }}</label>
          <OuiHint id="pd-o-feed-why" :label="t('assist.autoFeed')" :text="t('assist.autoFeed.help')" />
          <ToggleSwitch v-model="autoFeed" input-id="pd-o-feed" :disabled="locked" :pt="{ input: { 'aria-describedby': 'pd-o-feed-why' } }" />
        </div>
      </div>
      <label v-if="!D.printer.rinkhals" class="pd-check" for="pd-remember"><Checkbox v-model="remember" input-id="pd-remember" binary :disabled="sent" data-test="remember" />{{ t('pd.remember') }}</label>
    </section>
  </main>

  <footer class="pd-bar">
    <div class="pd-bar-in">
      <!-- A filament without a usable slot is said in its own words under the rows: here only for the button's description. -->
      <span v-if="why" id="pd-why" :class="blocked ? 'oui-sr' : 'pd-note'" data-tone="warn">{{ why }}</span>
      <span v-if="settingsSent" class="pd-note" role="status">{{ t('pd.settingsSent') }}</span>
      <OuiStatus v-if="sent" state="busy" role="status">{{ t('pd.sending') }}</OuiStatus>
      <Button link size="small" class="pd-settings" :label="t('pd.settings')" data-test="settings" @click="openSettings">
        <template #icon><OuiIcon :icon="settingsIcon" :size="14" /></template></Button>
      <span class="pd-actions">
        <Button severity="secondary" :label="t('pd.cancel')" :disabled="sent" data-test="cancel" @click="cancel" />
        <Button v-if="uploadOnly" :label="t('pd.uploadOnly')" data-test="upload-only" @click="upload" />
        <Button :severity="choice.warnings.length ? 'warn' : undefined" :disabled="!canPrint" :aria-describedby="why ? 'pd-why' : undefined" data-test="print"
                :label="choice.warnings.length ? t('pd.printAnyway') : t('pd.print')" @click="print"><template #icon><OuiIcon :icon="play" :size="14" /></template></Button>
      </span>
    </div>
  </footer>
</template>

<style>
.pd { max-width: 720px; margin: 0 auto; padding-bottom: 112px; }
.pd-name { display: grid; gap: var(--oui-s1); }
.pd-name .oui-input { font-weight: 600; }
/* The plate's picture on a neutral well (5.0: no block is filled with the plugin's colour), 160 px at most, with the
   printer it was sliced for, its time and its filament beside it. */
.pd-plate { display: flex; align-items: center; gap: var(--oui-s4); padding: var(--oui-s3) var(--oui-s4); border-radius: var(--oui-radius-lg);
  background: var(--oui-inset); box-shadow: inset 0 0 0 1px var(--oui-border); }
.pd-thumb { flex: none; width: 160px; height: 160px; object-fit: contain; }
.pd-thumb-none { opacity: .5; }
.pd-about { display: grid; gap: var(--oui-s3); min-width: 0; }
.pd-for { font-size: var(--oui-text-sm); font-weight: 600; color: var(--oui-muted); }
.pd-facts { display: grid; gap: var(--oui-s2); margin: 0; }
.pd-facts > div { display: grid; gap: 1px; }
.pd-facts dt { display: inline-flex; align-items: center; gap: 6px; font-size: var(--oui-text-sm); color: var(--oui-muted); }
.pd-facts dd { margin: 0; font-size: var(--oui-text-lg); font-weight: 700; }
.pd-facts dd.pd-kx { font-size: var(--oui-text-sm); font-weight: 400; color: var(--oui-muted); }
.pd-kx-details { overflow-wrap: anywhere; }
.pd-kx-details summary { cursor: pointer; color: var(--oui-text); font-weight: 600; }
.pd-section { display: grid; gap: var(--oui-s2); }
.pd-chips { display: flex; flex-wrap: wrap; gap: var(--oui-s2); }
.pd-issues { display: grid; gap: 2px; margin: 0; padding: 0; list-style: none; }
.pd-note { font-size: var(--oui-text-sm); }
.pd-note[data-tone] { color: var(--oui-tone); }
.pd-note[data-tone="info"] { color: var(--oui-muted); }
.pd-head { display: flex; align-items: center; gap: var(--oui-s1); }
.pd-h { font-weight: 700; }
.pd-printer { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: var(--oui-s2) var(--oui-s4); padding: var(--oui-s2) var(--oui-s3);
  border-radius: var(--oui-radius); background: var(--oui-surface); box-shadow: inset 0 0 0 1px var(--oui-border); }
.pd-printer-id { display: grid; gap: 2px; min-width: 0; }
.pd-ace { display: inline-flex; flex-wrap: wrap; align-items: center; gap: 4px; color: var(--oui-muted); }
.pd-sq { width: 18px; height: 18px; border-radius: 4px; box-shadow: inset 0 0 0 1px rgb(0 0 0 / .25); }
.pd-sq[data-empty] { background: var(--oui-raised); box-shadow: inset 0 0 0 1px var(--oui-control-border); background-image: linear-gradient(135deg, transparent 45%, var(--oui-control-border) 45% 55%, transparent 55%); }
/* The options as switch rows, two columns while there is room: the name, its (i) when there is something to explain
   (why it is locked, what it does), the switch at the end. */
.pd-opts { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 var(--oui-s5); padding: 0 var(--oui-s3); border-radius: var(--oui-radius);
  background: var(--oui-surface); box-shadow: inset 0 0 0 1px var(--oui-border); }
.pd-opt { display: flex; align-items: center; gap: var(--oui-s2); min-height: 40px; font-weight: 600; }
.pd-opt > label { flex: 1 1 auto; min-width: 0; cursor: pointer; }
.pd-opt[data-locked] > label { cursor: default; color: var(--oui-muted); }
.pd-check { display: inline-flex; align-items: center; gap: var(--oui-s2); font-weight: 600; justify-self: start; }
.pd-bar { position: fixed; inset: auto 0 0 0; z-index: 5; background: var(--oui-surface); border-top: 1px solid var(--oui-border); box-shadow: 0 -6px 16px rgb(0 0 0 / .12); }
.pd-bar-in { display: flex; flex-wrap: wrap; gap: var(--oui-s2); align-items: center; max-width: 720px; margin: 0 auto; padding: var(--oui-s2) var(--oui-s4); }
.pd-bar-in > .pd-note { flex: 1 1 100%; }
.pd-settings.oui-btn { padding-inline: 0; color: var(--oui-primary-text); }   /* the link colour reads on the bar in both themes */
.pd-settings.oui-btn:not(:disabled):is(:hover, :active) { color: var(--oui-primary); }   /* hover and press as 5.x drew them */
.pd-actions { display: flex; gap: var(--oui-s2); margin-inline-start: auto; }
@container oui-page (max-width: 460px) {
  .pd-opts { grid-template-columns: minmax(0, 1fr); }
  .pd-thumb { width: 96px; height: 96px; }
}
</style>
