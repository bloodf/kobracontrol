<script setup lang="ts">
// The Printers tab (two or more saved printers, LAN and Anycubic Cloud alike): every printer at once, its state, the
// file it prints, temperatures and a picture renewed every few seconds while the tab shows (a LAN printer's camera; a
// cloud printer's job picture when the cloud has one, and Live opens its camera card: no Agora channel is joined here).
// Open makes a printer the one in use and shows its Dashboard. A print farm: a count per state over the grid, what
// needs a look first, smaller cards from five printers on, and Pause, Resume and Stop on each card with the Dashboard's
// questions (Stop always, Pause and Resume over the cloud). Nothing here moves or heats.
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import { OuiEmpty, OuiFleet, OuiIcon, OuiPageHeader, OuiPanel, type OuiFleetPrinter, type OuiState } from '@orca-plugins/ui-foundation/src/components';
import { camera, pause as pauseIcon, play, stop as stopIcon } from '@orca-plugins/ui-foundation/src/icons';
import * as bridge from '../core/bridge';
import { message, Tracker } from '../core/tracker';
import { ask } from '../core/dialog';
import { s, toast } from '../app/store';
import { activeId } from '../app/printers';
import { remote } from '../core/host';
import { fmt, t, tMaybe } from '../core/i18n';

interface Heater { temp?: number | null; target?: number | null }
interface Card { id: string; name: string; host: string; active: boolean; cloud: boolean; online: boolean; error: string; state: string;
  filename: string; job_id: string; progress: number | null; left: number | null; nozzle: Heater | null; bed: Heater | null;
  /** Left out when the page has that revision already (it sent it in `have`). */ image?: string | null; image_rev: number }

const EVERY_MS = 5000;
const DENSE_FROM = 5;
const ANSWER_MS = 20000;
const cards = ref<Card[] | null>(null);
const pictures = new Map<string, { rev: number; image: string | null }>();   // printer id -> the picture shown
const failed = ref('');
const shown = computed(() => s.tab === 'fleet' && !s.hidden);

function ask20(message: Record<string, unknown>): Promise<any> {
  let timer: number | undefined;
  const late = new Promise((_, reject) => { timer = window.setTimeout(() => reject(new Error(t('fleet.noAnswer'))), ANSWER_MS); });
  return Promise.race([bridge.request(message), late]).finally(() => window.clearTimeout(timer));
}
let timer: number | undefined;
let asking = false;
async function load(): Promise<void> {
  if (asking || !shown.value) return;   // one question at a time: a slow printer never piles them up
  asking = true;
  try {
    const got: Card[] = (await ask20({ type: 'fleet', camera: true, have: Object.fromEntries([...pictures].map(([id, p]) => [id, p.rev])) }))?.printers ?? [];
    // A picture comes only when it changed: the one the page has stays otherwise (the plugin sent its revision).
    for (const c of got) if ('image' in c) pictures.set(c.id, { rev: c.image_rev, image: c.image ?? null });
    for (const id of [...pictures.keys()]) if (!got.some(c => c.id === id)) pictures.delete(id);
    cards.value = got.map(c => ({ ...c, image: pictures.get(c.id)?.image ?? null }));
    failed.value = '';
  } catch (e) {
    failed.value = String((e as Error)?.message ?? e);
  } finally {
    asking = false;
  }
}
// Hidden (another tab, or the window): the plugin lets go of the printers it held open for this tab at once.
watch(shown, (on, was) => {
  window.clearInterval(timer);
  timer = on ? window.setInterval(load, EVERY_MS) : undefined;
  if (on) void load();
  else if (was) bridge.request({ type: 'fleet', hidden: true }).catch(() => {});
}, { immediate: true });
onBeforeUnmount(() => {
  window.clearInterval(timer);
  if (shown.value) bridge.request({ type: 'fleet', hidden: true }).catch(() => {});   // unmounted while shown (a printer removed)
});

const CHIP: Record<string, OuiState> = { printing: 'busy', busy: 'busy', paused: 'pending', error: 'error', finished: 'idle', cancelled: 'idle' };
const degrees = (h: Heater | null) => (h?.temp == null ? null
  : h.target ? `${Math.round(h.temp)} / ${Math.round(h.target)} °C` : `${Math.round(h.temp)} °C`);
const byId = computed(() => new Map((cards.value ?? []).map(c => [c.id, c])));
const printers = computed<OuiFleetPrinter[]>(() => (cards.value ?? []).map(c => ({
  id: c.id, name: c.name, address: c.cloud ? t('cloud.title') : c.host, active: c.id === activeId.value || (!activeId.value && c.active),
  state: c.online ? CHIP[c.state] ?? 'ok' : 'offline', stateLabel: c.online ? tMaybe(`status.state.${c.state}`, c.state) : t('status.state.offline'),
  image: c.image, file: c.filename || null, progress: c.progress,
  left: c.left ? t('fleet.left', { time: fmt.duration(c.left) }) : null,
  // offline: why (the plugin's own words: an unreachable address, a cloud printer gone from the account, the cloud off)
  facts: c.online ? [{ label: t('temps.nozzle'), value: degrees(c.nozzle) }, { label: t('temps.bed'), value: degrees(c.bed) }]
    : c.error ? [{ label: t('status.state.error'), value: c.error }] : [],
})));
const labels = computed(() => ({ open: t('fleet.open'), inUse: t('fleet.inUse'), noPicture: t('fleet.noPicture'),
  picture: t('fleet.picture'), label: t('nav.fleet'), summary: t('fleet.summary'),
  states: { ok: t('status.state.idle'), busy: t('status.state.printing'), pending: t('status.state.paused'), error: t('status.state.error'),
    idle: t('status.state.finished'), offline: t('status.state.offline') } }));

// Pause, Resume and Stop on any saved printer: the Dashboard's tracker rules (one at a time per printer and action, an
// unanswered one is said, never retried); the plugin refuses a printer that is not saved and checks the state itself.
type Act = 'pause' | 'resume' | 'stop';
// bridge.request as is: the Tracker owns the wait and says a late answer (ask20 inside it turned its own timeout into a late error)
const actions = new Tracker((action, args) => bridge.request({ type: 'fleet', printer: args.id, action, job_id: args.job_id, host: args.host }, 0), (key, params) => t(key, params), toast);
/** The printer's own state ("printing", "paused"): the card's chip is coarser. */
const raw = (p: OuiFleetPrinter) => { const c = byId.value.get(p.id); return c?.online ? c.state : 'offline'; };
const busy = (p: OuiFleetPrinter, a: Act) => actions.isBusy(a + ' ' + p.id);
const QUESTION = { pause: 'confirm.pause', resume: 'confirm.resume', stop: 'confirm.stop' } as const;
async function act(p: OuiFleetPrinter, action: Act): Promise<void> {
  const q = QUESTION[action];
  const card = byId.value.get(p.id);
  if (!card?.online) return;
  const current = () => {
    const now = byId.value.get(p.id);
    return !!now?.online && now.host === card.host && now.job_id === card.job_id && now.state === card.state;
  };
  if ((action === 'stop' || card.cloud) && !await ask({ title: t(`${q}.title`), text: t(`${q}.text`, { printer: p.name }),
    yes: t(`${q}.yes`), no: t(`${q}.no`), danger: action === 'stop' }, current)) return;
  if (!current()) return;
  const done = await actions.run({ key: action + ' ' + p.id, label: t('fleet.on', { name: p.name, text: t(`act.${action}`) }), cmd: action, args: { id: p.id, job_id: card.job_id, host: card.host },
    okText: t('fleet.on', { name: p.name, text: t(`ok.${action}`) }), timeoutMs: 15000 });
  if (done.ok) void load();
}

// Only the printer in use changes (the plugin's use_printer): the page's copy of the list is never sent back. The
// plugin then tells the page (selection_changed), which says hello again for that printer.
async function open(id: string): Promise<void> {
  // Web access: which printer this computer uses stays OrcaSlicer's choice (webaccess.allowed refuses it).
  if (remote && id !== activeId.value) { toast('info', t('web.note')); return; }
  s.tab = 'dash';
  if (id === activeId.value) return;
  try {
    await ask20({ type: 'fleet', printer: id, use: true });
  } catch (e) {
    toast('error', t('settings.notSaved', { error: message(e) }));
  }
}
</script>
<template>
  <OuiPageHeader :title="t('nav.fleet')" data-test="fleet-head" />
  <div class="kc-msgs" data-msgs="fleet" />
  <OuiFleet v-if="printers.length" :printers="printers" :labels="labels" summary sort :dense="printers.length >= DENSE_FROM" @open="open">
    <template #actions="{ printer: p }">
      <Button v-if="byId.get(p.id)?.cloud && p.state !== 'offline' && !remote" size="small" severity="secondary" text :label="t('fleet.live')"
              :aria-label="t('fleet.liveOn', { name: p.name })" data-test="fleet-live" @click="void open(p.id)"><template #icon><OuiIcon :icon="camera" :size="14" /></template></Button>
      <Button v-if="raw(p) === 'printing'" size="small" severity="secondary" text :label="t('act.pause')" :aria-label="t('fleet.pauseOn', { name: p.name })"
              :disabled="busy(p, 'pause')" data-test="fleet-pause" @click="act(p, 'pause')"><template #icon><OuiIcon :icon="pauseIcon" :size="14" /></template></Button>
      <Button v-if="raw(p) === 'paused'" size="small" severity="secondary" text :label="t('act.resume')" :aria-label="t('fleet.resumeOn', { name: p.name })"
              :disabled="busy(p, 'resume')" data-test="fleet-resume" @click="act(p, 'resume')"><template #icon><OuiIcon :icon="play" :size="14" /></template></Button>
      <!-- busy: a cloud job that does not print yet (fleet.py); Stop works on it as on the Dashboard, Pause waits -->
      <Button v-if="raw(p) === 'printing' || raw(p) === 'paused' || raw(p) === 'busy'" size="small" severity="danger" text :aria-label="t('fleet.stopOn', { name: p.name })"
              :title="t('act.stop')" :disabled="busy(p, 'stop')" data-test="fleet-stop" @click="act(p, 'stop')"><template #icon><OuiIcon :icon="stopIcon" :size="14" /></template></Button>
    </template>
  </OuiFleet>
  <OuiPanel v-else flush>
    <OuiEmpty compact :state="failed ? 'error' : 'loading'" :title="failed || t('fleet.loading')" data-test="fleet-empty" />
  </OuiPanel>
</template>
