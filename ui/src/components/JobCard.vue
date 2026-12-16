<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import Checkbox from '@orca-plugins/ui-foundation/src/ui/Checkbox.vue';
import { OuiEmpty, OuiHint, OuiIcon, OuiJob, OuiPanel, OuiReadout, OuiStatus, type OuiState } from '@orca-plugins/ui-foundation/src/components';
import { layers, pause as pauseIcon, play, stop as stopIcon, x } from '@orca-plugins/ui-foundation/src/icons';
import PrinterFigure from './PrinterFigure.vue';
import PrinterSketch from './PrinterSketch.vue';
import * as bridge from '../core/bridge';
import { s, run, tracker, controlsOff, link, printing, printerName, stale, bindings, whyId, whyText } from '../app/store';
import { ask } from '../core/dialog';
import { t, tMaybe, fmt } from '../core/i18n';
import { finishAt, platePreview, skippable, type PlateItem, type PlatePreview } from '../core/logic';
import { figureSpools, modelLabel, printerKind } from '../core/figure';
import { message } from '../core/tracker';

// The status block across the top of the dashboard: the printer's small picture, the state, the print (file, layer,
// percentage, times) and what can be done to it. Last known values of a printer the page no longer hears from are drawn
// grey with their age. Only the actions that apply are shown: Pause while it prints, Resume while it is paused, none
// with no print. Stop is the destructive one, outlined red, and it asks first. An error is the headline, not a footnote
// under "No print is running"; an idle printer says what to do next instead of repeating the page header.
const st = computed(() => s.status);
const state = computed(() => st.value?.state ?? '');
const stateName = computed(() => (link.value === 'connecting' ? t('link.connecting') : link.value === 'offline' ? t('status.state.offline')
  : tMaybe(`status.state.${state.value}`, state.value)));
const chip = computed<OuiState>(() => (link.value === 'offline' ? 'offline' : stale.value ? 'stale'
  : (({ printing: 'busy', paused: 'pending', cancelled: 'idle', error: 'error', busy: 'busy' } as Record<string, OuiState>)[state.value] ?? 'ok')));
// While the printer works on one slot (feeding, retracting, purging) it says which one: ACE 1 · Slot 2.
const detail = computed(() => {
  const d = st.value;
  if (!d || link.value === 'offline' || link.value === 'connecting') return '';
  const where = d.preparing && d.phase_unit && d.phase_channel ? ` · ${t('ace.unit', { n: d.phase_unit })} · ${t('slot.name', { n: d.phase_channel })}` : '';
  return d.preparing ? tMaybe(`phase.${d.kobra_state}`, d.kobra_state) + where : d.state === 'paused' ? d.pause_reason?.msg ?? '' : '';
});
// "Last known · 0 s ago" says nothing: the age is written from a minute on.
const lastKnown = computed(() => (!stale.value ? '' : (s.now - s.statusAt) / 1000 < 60 ? t('status.lastKnownShort')
  : t('status.lastKnown', { age: fmt.ago(s.statusAt / 1000, s.now / 1000) })));
const job = computed(() => printing.value || !!st.value?.filename);
/** What went wrong, as the card's headline while the printer reports an error. */
const failure = computed(() => (state.value === 'error' ? st.value?.last_error?.msg ?? '' : ''));
/** Nothing printing and nothing wrong: the card says what to do next. */
const idle = computed(() => !job.value && !failure.value);
// The file name may wrap after "_", "-" or "." before it breaks inside a word (desk_organiser_plate_1.gcode).
const jobName = computed(() => failure.value || st.value?.filename || t('reason.noPrint'));
const nameParts = computed(() => jobName.value.match(/[^_.-]*[_.-]?/g)?.filter(Boolean) ?? []);
const pct = computed(() => (typeof st.value?.progress === 'number' ? Math.max(0, Math.min(100, st.value.progress)) : null));
const layer = computed(() => (st.value?.layer ? t('status.layer', { n: st.value.layer, total: st.value.total_layers || '?' }) : ''));
const eta = computed(() => {
  const at = finishAt(st.value, s.now / 1000);
  if (at == null || stale.value) return null;
  return new Date(at * 1000).toDateString() === new Date(s.now).toDateString() ? fmt.time(at) : fmt.dateTime(at);
});
// The drawing's four spools: the Spoolman spool bound to each slot (listed by Spoolman or by the stock view), else the ACE.
const spools = computed(() => figureSpools(st.value?.slots ?? [], [...s.spools, ...(s.stock?.stock.rows ?? [])], bindings.value, st.value?.loaded_slot ?? -1));
// The Kobra X has its photo; every other model a drawing of its kind with its name, LAN or cloud.
const kind = computed(() => printerKind(st.value?.profile?.mode_id, st.value?.profile?.name || st.value?.model));
const model = computed(() => modelLabel(st.value?.profile?.name, st.value?.model));

// ---------------------------------------------------------------- print controls
type Kind = 'pause' | 'resume' | 'stop';
/** Off: the page's reason (#kc-why), the printer's (it is still preparing: #kc-busy), or its own command under way. */
const off = (kind: Kind) => !!controlsOff.value || tracker.isBusy(kind) || !st.value?.can[kind];
const paused = computed(() => state.value === 'paused');
const show = computed(() => ({ pause: !paused.value && (printing.value || !!st.value?.can.pause), resume: paused.value || !!st.value?.can.resume,
  stop: printing.value || !!st.value?.can.stop, skip: printing.value }));
const describedBy = computed(() => whyId(!!st.value?.preparing));
const describedText = computed(() => whyText() ?? (st.value?.preparing && !st.value.can.pause ? t('reason.preparing') : undefined));
const jobKey = computed(() => JSON.stringify([s.epoch, s.info?.generation, printing.value, st.value?.job_id,
  st.value?.task_id, st.value?.filename]));
// Over Anycubic Cloud, Pause and Resume ask first too: the order goes through Anycubic's servers.
const CONTROL = {
  pause: ['confirm.pause.title', 'confirm.pause.text', 'confirm.pause.yes', 'confirm.pause.no', 'ok.pause', 'sent.pause'],
  resume: ['confirm.resume.title', 'confirm.resume.text', 'confirm.resume.yes', 'confirm.resume.no', 'ok.resume', 'sent.resume'],
  stop: ['confirm.stop.title', 'confirm.stop.text', 'confirm.stop.yes', 'confirm.stop.no', 'ok.stop', 'sent.stop'],
} as const;
async function control(kind: Kind) {
  const key = jobKey.value;
  const current = () => jobKey.value === key && !off(kind);
  const [title, text, yes, no, ok, sent] = CONTROL[kind];
  if (kind === 'stop' || st.value?.transport === 'cloud') {
    if (!await ask({ title: t(title), text: t(text, { printer: printerName.value }),
      yes: t(yes), no: t(no), danger: kind === 'stop' }, current)) return;
  }
  if (!current()) return;
  await run({ key: kind, label: t(`act.${kind}`), cmd: kind, args: { job_id: st.value?.job_id },
    okText: t(ok), sentText: t(sent), timeoutMs: 15000 });
}
const pause = () => control('pause');
const resume = () => control('resume');
const stop = () => control('stop');

// ---------------------------------------------------------------- object skip: the plugin's `objects` command answers for the running print when opened
const open = ref(false);
const sk = reactive({ state: 'idle' as 'idle' | 'loading' | 'ok' | 'error', objects: [] as string[], error: '', plate: null as PlatePreview | null });
// skip/start is Anycubic's LAN MQTT (service.can_flags): over Anycubic Cloud or through Rinkhals the section says why.
const skipOff = computed(() => (st.value?.can.skip !== false ? '' : st.value?.transport === 'rinkhals' ? t('skip.notRinkhals')
  : st.value?.transport === 'cloud' ? t('skip.notCloud') : t('skip.unsupported')));
const chosen = ref<string[]>([]);
let seq = 0;
async function loadObjects() {
  const mine = ++seq;
  sk.state = 'loading';
  try {
    const r = await bridge.command('objects', { job_id: st.value?.job_id }, s.info?.generation);
    if (mine !== seq) return;
    sk.objects = skippable(r?.objects, r?.skipped);
    sk.plate = platePreview(r?.objects, r?.skipped, r?.shapes, r?.bed);
    chosen.value = chosen.value.filter(n => sk.objects.includes(n));
    sk.state = 'ok';
  } catch (e) {
    if (mine !== seq) return;
    sk.error = message(e); sk.state = 'error';
  }
}
function toggle() { open.value = !open.value; if (open.value && !skipOff.value) void loadObjects(); }
// The plate picture (GitHub #205): a click, Space or Enter on an object marks it, again unmarks it; skipped ones are grey.
function pick(o: PlateItem) {
  if (o.skipped || !sk.objects.includes(o.name)) return;
  chosen.value = chosen.value.includes(o.name) ? chosen.value.filter(n => n !== o.name) : [...chosen.value, o.name];
}
const objState = (o: PlateItem) => (o.skipped ? 'skipped' : chosen.value.includes(o.name) ? 'chosen' : undefined);
const objLabel = (o: PlateItem) => `${o.n}. ${o.name}` + (o.skipped ? ` (${t('skip.skipped')})` : '');
// A finished print or another printer closes the section: its list is no longer true.
watch(jobKey, () => {
  open.value = false; seq++; sk.state = 'idle'; sk.objects = []; sk.plate = null; sk.error = ''; chosen.value = [];
}, { flush: 'sync' });
async function skip() {
  const key = jobKey.value;
  const current = () => jobKey.value === key && open.value && !skipOff.value && !controlsOff.value;
  const names = chosen.value.filter(n => sk.objects.includes(n));
  if (!names.length) return;
  if (!await ask({ title: t('confirm.skip.title'), text: t('confirm.skip.text', { printer: printerName.value, names: fmt.list(names) }),
    yes: t('confirm.skip.yes'), no: t('common.cancel'), danger: true }, current) || !current()) return;
  const r = await run({ key: 'skip', label: t('act.skip'), cmd: 'skip_objects', args: { names, job_id: st.value?.job_id }, okText: t('ok.skip') });
  if (!current()) return;
  if (r.ok) chosen.value = [];
  // a skip without an answer may have been applied: the list says what the printer has now
  if (r.ok || r.reason === 'timeout') void loadObjects();
}
</script>

<template>
  <OuiPanel :aria-label="t('status.title')" data-test="job-card">
    <OuiEmpty v-if="!st" compact :state="link === 'offline' ? 'offline' : 'loading'" :title="t('status.noStatus')" />

    <OuiJob v-else class="kc-job" :stale="stale" :name="jobName" :progress="job ? pct : undefined" :progress-label="t('status.progress')" :detail="job ? layer : undefined" :data-idle="!job || undefined">
      <template #thumb><PrinterFigure v-if="kind === 'kobra-x'" :spools="spools" :state="state" :stale="stale" />
        <PrinterSketch v-else :kind="kind" :name="model" :spools="spools" :stale="stale" /></template>
      <template #status>
        <span class="kc-state"><OuiStatus :state="chip" data-test="state">{{ stateName }}</OuiStatus>
          <span v-if="detail || lastKnown" class="kc-state-detail" data-test="state-detail">{{ detail || lastKnown }}</span></span>
        <p class="kc-job-name" :title="jobName" data-test="job-name"><template v-for="(part, i) in nameParts" :key="i"><wbr v-if="i" />{{ part }}</template></p>
        <p v-if="failure && st.filename" class="oui-meta oui-truncate" data-test="job-file">{{ st.filename }}</p>
        <p v-else-if="idle && state === 'idle' && !stale" class="oui-meta" data-test="job-next">{{ t('status.readyHint') }}
          <button type="button" class="kc-link" data-test="job-files" @click="s.tab = 'files'">{{ t('widget.openFiles') }}</button></p>
      </template>
      <template v-if="printing">
        <OuiReadout :label="t('status.elapsed')" :value="fmt.duration(st.elapsed_s)" size="sm" :stale="stale" />
        <OuiReadout :label="t('status.left')" :value="st.remaining_s ? fmt.duration(st.remaining_s) : null" size="sm" :stale="stale" :unknown-label="t('common.unknown')" />
        <OuiReadout :label="t('status.eta')" :value="eta" size="sm" :stale="stale" :unknown-label="t('common.unknown')" :data-test="eta ? 'eta' : undefined" />
      </template>
      <template v-if="show.pause || show.resume || show.stop || show.skip" #actions>
        <div class="kc-job-actions" role="group" :aria-label="t('status.controls')">
          <Button v-if="show.pause" severity="secondary" :label="t('act.pause')" :disabled="off('pause')" :aria-describedby="describedBy" :title="off('pause') ? describedText : undefined" :loading="tracker.isBusy('pause')" data-focus-key="pause" data-test="pause" @click="pause">
            <template #icon><OuiIcon :icon="pauseIcon" :size="14" /></template></Button>
          <Button v-if="show.resume" severity="secondary" :label="t('act.resume')" :disabled="off('resume')" :aria-describedby="describedBy" :title="off('resume') ? describedText : undefined" :loading="tracker.isBusy('resume')" data-focus-key="resume" data-test="resume" @click="resume">
            <template #icon><OuiIcon :icon="play" :size="14" /></template></Button>
          <Button v-if="show.skip" severity="secondary" text :label="open ? t('skip.close') : t('skip.open')" :aria-expanded="open" aria-controls="skip-body" :disabled="!!controlsOff"
                  :aria-describedby="whyId(false)" :title="whyText()" data-test="skip-open" data-focus-key="skip-open" @click="toggle">
            <template #icon><OuiIcon :icon="layers" :size="14" /></template></Button>
          <Button v-if="show.stop" severity="danger" outlined :label="t('act.stop')" :disabled="off('stop')" :aria-describedby="describedBy" :title="off('stop') ? describedText : undefined" :loading="tracker.isBusy('stop')" data-focus-key="stop" data-test="stop" @click="stop">
            <template #icon><OuiIcon :icon="stopIcon" :size="14" /></template></Button>
        </div>
      </template>
    </OuiJob>

    <div v-if="open" id="skip-body" class="kc-skip" data-test="skip-body">
      <!-- the (i) beside the label, not inside it: a label is set in capitals, and its hint would be too -->
      <div class="kc-skip-head"><p class="oui-label">{{ t('skip.title') }}</p><OuiHint :label="t('skip.title')" :text="t('skip.help')" /></div>
      <p v-if="skipOff" role="status" class="oui-meta" data-test="skip-unavailable">{{ skipOff }}</p>
      <OuiEmpty v-else-if="sk.state === 'loading'" compact state="loading" :title="t('skip.loading')" role="status" />
      <div v-else-if="sk.state === 'error'" role="alert" class="oui-row" data-test="skip-error">
        <p class="kc-skip-err">{{ t('skip.error', { error: sk.error }) }}</p>
        <Button size="small" severity="secondary" :label="t('common.retry')" data-test="skip-retry" @click="loadObjects" />
      </div>
      <OuiEmpty v-else-if="!sk.objects.length" compact :title="t('skip.none')" role="status" />
      <template v-else>
        <svg v-if="sk.plate" class="kc-plate" :viewBox="sk.plate.box.join(' ')" role="group" :aria-label="t('skip.preview')" data-test="skip-plate">
          <!-- A marked object is hatched and outlined thick, not only red: colour-blind users and forced colours see it too. -->
          <defs><pattern id="kc-skip-hatch" class="kc-plate-hatch" patternUnits="userSpaceOnUse" :width="sk.plate.label" :height="sk.plate.label" patternTransform="rotate(45)">
            <rect :width="sk.plate.label" :height="sk.plate.label" /><line x1="0" y1="0" x2="0" :y2="sk.plate.label" :stroke-width="sk.plate.label / 3" /></pattern></defs>
          <polygon v-if="sk.plate.bed" class="kc-plate-bed" :points="sk.plate.bed" />
          <g v-for="o in sk.plate.items" :key="o.name" class="kc-plate-obj" :data-state="objState(o)" :data-plate-object="o.name"
             :role="o.skipped ? 'img' : 'checkbox'" :tabindex="o.skipped ? undefined : 0" :aria-checked="o.skipped ? undefined : chosen.includes(o.name)"
             :aria-label="objLabel(o)" @click="pick(o)" @keydown.space.prevent="pick(o)" @keydown.enter.prevent="pick(o)">
            <title>{{ objLabel(o) }}</title>
            <polygon :points="o.points" />
            <text :x="o.x" :y="o.y" :font-size="sk.plate.label" text-anchor="middle" dominant-baseline="central">{{ o.n }}</text>
          </g>
        </svg>
        <p v-else class="oui-meta" data-test="skip-no-outlines">{{ t('skip.noOutlines') }}</p>
        <div class="kc-skip-objects" role="group" :aria-label="t('skip.title')">
          <label v-for="(n, i) in sk.objects" :key="n" class="kc-inline kc-skip-object" :for="`obj-${i}`">
            <Checkbox v-model="chosen" :input-id="`obj-${i}`" :value="n" :data-object="n" />{{ sk.plate ? `${sk.plate.numbers[n]}. ${n}` : n }}</label>
        </div>
        <div class="oui-row">
          <Button severity="danger" outlined size="small" :label="t('skip.go')" :disabled="!chosen.length || !!controlsOff" :aria-describedby="whyId(false)" :title="whyText()" :loading="tracker.isBusy('skip')" data-test="skip" data-focus-key="skip" @click="skip">
            <template #icon><OuiIcon :icon="x" :size="14" /></template></Button>
        </div>
      </template>
    </div>
  </OuiPanel>
</template>

<style>
.kc-state { display: inline-flex; flex-wrap: wrap; align-items: center; gap: var(--oui-s1) var(--oui-s2); min-width: 0; }
.kc-state-detail { font-size: var(--oui-text-sm); font-weight: 600; }
/* The file name is drawn here so it can wrap at _ - . before it breaks inside a word (OuiJob's own name line is hidden);
   two lines at most. */
.kc-job .oui-job-id > .oui-job-name { display: none; }
.kc-job-name { font-size: var(--oui-text-lg); font-weight: 700; line-height: 1.3; overflow: hidden; overflow-wrap: anywhere;
  display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; line-clamp: 2; }
/* No print: the block is the picture, the state and the printer's model; there is no progress to draw. */
.kc-job[data-idle] .oui-job-progress { display: none; }
/* The printer's photo in OuiJob's fixed 72 px box (a percentage would not resolve in its auto row). */
.kc-job .oui-job-thumb > .kx { width: auto; height: 72px; }
/* A text link inside a sentence (Open Files). */
.kc-link { padding: 0; border: 0; background: none; color: var(--oui-link, var(--oui-primary-mark)); font: inherit; cursor: pointer; text-decoration: underline; text-underline-offset: 2px; }
.kc-link:focus-visible { outline: 2px solid var(--oui-primary-mark); outline-offset: 2px; border-radius: 2px; }
.kc-job-actions { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: var(--oui-s2); }
.kc-skip { display: grid; gap: var(--oui-s2); margin-top: var(--oui-s3); padding-top: var(--oui-s3); border-top: 1px solid var(--oui-border); }
.kc-skip-head { display: flex; align-items: center; gap: var(--oui-s1); }
.kc-skip-err { color: var(--oui-danger); }
.kc-skip-objects { display: flex; flex-wrap: wrap; gap: var(--oui-s2) var(--oui-s5); }
.kc-skip-object { color: var(--oui-text); font-size: var(--oui-text-md); }
/* The plate picture: the bed faint, objects in the accent colour, marked ones red, skipped ones grey and dashed. */
.kc-plate { width: 100%; max-width: 360px; max-height: 360px; justify-self: center; }
.kc-plate-bed { fill: var(--oui-raised); stroke: var(--oui-border); stroke-width: 1px; vector-effect: non-scaling-stroke; }
.kc-plate-obj { cursor: pointer; outline: none; }
.kc-plate-obj polygon { fill: color-mix(in srgb, var(--oui-primary-mark) 35%, transparent); stroke: var(--oui-primary-mark); stroke-width: 1.5px; vector-effect: non-scaling-stroke; }
.kc-plate-obj text { fill: var(--oui-text); font-weight: 700; pointer-events: none; }
.kc-plate-obj:hover polygon { fill: color-mix(in srgb, var(--oui-primary-mark) 55%, transparent); }
.kc-plate-obj:focus-visible polygon { stroke: var(--oui-text); stroke-width: 3px; }
.kc-plate-obj[data-state="chosen"] polygon { fill: url(#kc-skip-hatch); stroke: var(--oui-danger); stroke-width: 3.5px; }
.kc-plate-hatch rect { fill: color-mix(in srgb, var(--oui-danger) 35%, transparent); }
.kc-plate-hatch line { stroke: var(--oui-danger); }
@media (forced-colors: active) { .kc-plate-hatch line, .kc-plate-obj[data-state="chosen"] polygon { stroke: Highlight; } .kc-plate-hatch rect { fill: Canvas; } }
.kc-plate-obj[data-state="skipped"] { cursor: default; }
.kc-plate-obj[data-state="skipped"] polygon { fill: color-mix(in srgb, var(--oui-text) 12%, transparent); stroke: var(--oui-border); stroke-dasharray: 4 3; }
.kc-plate-obj[data-state="skipped"] text { fill: var(--oui-muted); opacity: .6; }
</style>
