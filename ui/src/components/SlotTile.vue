<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, reactive, ref, watch } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import Select from '@orca-plugins/ui-foundation/src/ui/Select.vue';
import { OuiIcon, OuiLevel, OuiPresetMatch, OuiSlot, OuiSpoolPick, OuiStatus, type OuiSpoolPickLabels, type OuiState } from '@orca-plugins/ui-foundation/src/components';
import { chevronDown, edit as editIcon } from '@orca-plugins/ui-foundation/src/icons';
import { allowed } from '../core/host';
import { s, run, tracker, busy, controlsOff, printerName, linkSpool, stale, whyId as pageWhy, whyText, pickPreset } from '../app/store';
import { presetLabels } from '../core/match';
import { ask } from '../core/dialog';
import { t, fmt } from '../core/i18n';
import { showsMaterial } from '../core/figure';
import { family, hexOf } from '../core/logic';
import { levelTone, slotFraction } from '../core/spool-level';
import type { Slot } from '../app/types';

// One slot as a neutral card: a strip of its filament colour across the top, the drawn spool, the amount left with its
// level (green, amber when low, red when almost empty), then Feed, Retract and Edit. The Spoolman spool it books on is
// written once: a linked slot's name opens the picker; only an unlinked slot has a "Choose a spool"
// button. Feed and retract ask first (they move filament); linking is undone from its toast, so it asks nothing.
const props = defineProps<{ slot: Slot; label: string }>();
const TYPES = ['PLA', 'PLA+', 'PLA-CF', 'PETG', 'PETG-CF', 'ABS', 'ASA', 'TPU', 'PA', 'PA-CF', 'PC', 'PVA', 'HIPS'];
const key = computed(() => props.slot.global_index);
const ready = computed(() => props.slot.status === 5);
const present = computed(() => showsMaterial(props.slot));
const loaded = computed(() => s.status?.loaded_slot === key.value);
const colour = computed(() => hexOf(props.slot.color));
const linked = computed(() => (props.slot.spool_id != null ? s.spools.find(x => x.id === props.slot.spool_id) ?? null : null));
const typeName = computed(() => [props.slot.brand, props.slot.material_name || props.slot.type].filter(Boolean).join(' ') || t('slot.noType'));
// The name is the Spoolman spool when one is linked, else what the printer reports for the slot.
const name = computed(() => (!present.value ? null : linked.value ? `${linked.value.vendor} ${linked.value.name}`.trim() : typeName.value));
// Under it: the linked spool's material (never its Spoolman number) (its name is the picker's trigger). An unlinked slot's name already is
// its material, so its line only says that no spool is linked, and nothing when there are no spools to link.
const meta = computed(() => (!present.value ? null : linked.value ? linked.value.material
  : props.slot.spool_id != null ? t('pick.unknown') : s.spools.length ? t('slot.notLinked') : ''));
/** The slot's name opens the picker: it has a spool, and there is a list to pick another from. */
const metaPicks = computed(() => ready.value && props.slot.spool_id != null && s.spools.length > 0);
// The level comes from the linked Spoolman spool, else from what the printer reports for the slot (percent), else unknown.
const reportedPct = computed(() => (typeof props.slot.percent === 'number' ? Math.max(0, Math.min(100, props.slot.percent)) : null));
const level = computed(() => slotFraction(linked.value, props.slot.percent));
// What the printer reports is a percentage of the spool's weight: written as the grams that are left.
const reportedLeft = computed(() => (reportedPct.value !== null && typeof props.slot.weight === 'number' && props.slot.weight > 0
  ? t('slot.leftAbout', { grams: fmt.grams(props.slot.weight * reportedPct.value / 100), pct: reportedPct.value }) : null));
const state = computed<{ state: OuiState; text: string; title?: string } | null>(() => {
  const a = props.slot.activity;
  if (a === 'loading') return { state: 'busy', text: t('slot.loading') };
  if (a === 'unloading') return { state: 'busy', text: t('slot.unloading') };
  if (loaded.value) return { state: stale.value ? 'stale' : 'ok', text: t('slot.loadedHere'), title: t('slot.loadedHereLong') };
  if (ready.value && levelTone(level.value, linked.value?.low) !== 'normal') return { state: 'warn', text: t('slot.low') };
  return null;
});

// The OrcaSlicer preset this slot is reported as to the Device tab (its sync from AMS loads it), and Change. The card shows
// a clean name only (no score, reasons or source); a close call gets one warning icon. Labels map back to full names.
const match = computed(() => (ready.value ? s.matches[String(key.value)] ?? null : null));
const labels = computed(() => presetLabels([...(match.value?.name ? [match.value.name] : []), ...(match.value?.candidates ?? []).map(c => c.name)]));
const shown = (name: string | null | undefined) => (name ? labels.value.get(name) ?? name : name);
// Over web access Change is OrcaSlicer's (preset_pick is not in the remote role): the preset shows, nothing to pick.
const canPick = allowed('preset_pick');
const candidates = computed(() => (!canPick || !match.value || match.value.source === 'linked' ? []
  : match.value.candidates.map(c => ({ name: shown(c.name)! }))));
const pickShown = (label: string | null) => {
  const full = label === null ? null : [...labels.value].find(([, v]) => v === label)?.[0] ?? label;
  return pickPreset(key.value, full);
};
const matchLabels = computed(() => ({ change: t('match.change'), none: t('match.none'), review: t('match.unsure'), auto: t('match.auto'), autoHint: t('match.autoHint') }));
const editOff = computed(() => !!controlsOff.value || busy.value.feed);
const feedOff = computed(() => editOff.value || !ready.value || tracker.isBusy(`feed:${key.value}`));
// Disabled controls point at the reason: the page's (#kc-why), the printer's (#kc-busy), or this slot's own (it is empty),
// and say it in their tooltip. While the printer refuses feeding (a print), Feed and Retract are not drawn at all: seven
// cards of greyed buttons for hours say nothing. This slot's own feed under way keeps them (its spinner).
const whyId = computed(() => pageWhy(busy.value.feed) ?? (!ready.value ? `slot-why-${key.value}` : undefined));
const slotWhy = computed(() => present.value ? state.value?.text : t('reason.slotEmpty'));
const feedWhy = computed(() => whyText('feed') ?? (!ready.value ? slotWhy.value : undefined));
const showFeed = computed(() => !busy.value.feed || tracker.isBusy(`feed:${key.value}`));
// The printer unloads whatever is loaded, whichever slot is asked: with another slot loaded, Retract is that slot's.
const otherLoaded = computed(() => (s.status?.loaded_slot ?? -1) >= 0 && !loaded.value);
const retractWhy = computed(() => whyId.value ?? (otherLoaded.value ? `slot-other-${key.value}` : undefined));
const retractText = computed(() => feedWhy.value ?? (otherLoaded.value ? t('reason.otherLoaded') : undefined));
async function feed() {
  const n = props.label;
  if (!await ask({ title: t('confirm.feed.title', { slot: n }), text: t('confirm.feed.text', { slot: n, printer: printerName.value }),
    yes: t('confirm.feed.yes', { slot: n }), no: t('common.cancel') })) return;
  await run({ key: `feed:${key.value}`, label: t('act.feed', { slot: n }), cmd: 'slot_feed', args: { slot: key.value }, okText: t('ok.feed', { slot: n }), timeoutMs: 120000 });
}
async function retract() {
  const n = props.label;
  if (!await ask({ title: t('confirm.retract.title', { slot: n }), text: t('confirm.retract.text', { slot: n, printer: printerName.value }),
    yes: t('confirm.retract.yes', { slot: n }), no: t('common.cancel') })) return;
  await run({ key: `feed:${key.value}`, label: t('act.retract', { slot: n }), cmd: 'slot_retract', args: { slot: key.value }, okText: t('ok.retract', { slot: n }), timeoutMs: 120000 });
}

// ---------------------------------------------------------------- edit form (survives status refreshes)
const editing = ref(false);
const form = reactive({ type: 'PLA', colour: '#ffffff' });
const types = computed(() => (form.type && !TYPES.includes(form.type) ? [form.type, ...TYPES] : TYPES));
function startEdit() {
  Object.assign(form, { type: props.slot.type || 'PLA', colour: colour.value || '#ffffff' });
  editing.value = true;
}
async function saveEdit() {
  const r = await run({ key: `edit:${key.value}`, label: t('act.slotSet', { slot: props.label }), cmd: 'slot_set',
    args: { slot: key.value, type: form.type, colour: form.colour }, okText: t('ok.slotSet', { slot: props.label }), timeoutMs: 30000 });
  if (r.ok) editing.value = false;
}

// ---------------------------------------------------------------- the Spoolman spool this slot books on
// The trigger (the linked slot's name, or "Choose a spool" on an unlinked one) opens the shared colour-first picker
// (OuiSpoolPick) over the card, like Change's list. The picker draws one swatch per colour, not a row per spool, and
// only while it is open: a colour with one spool picks it, with several a dialog lists them fullest first. Material
// chips start at the slot's material family; "No spool" unlinks.
// The material family on its own: every status refresh gives the slot a new object.
const fam = computed(() => (ready.value && props.slot.type ? family(props.slot.type) : ''));
const picking = ref(false);
const pickFam = ref('');
const card = ref<{ $el: HTMLElement } | null>(null);
const trigger = () => card.value?.$el.querySelector<HTMLButtonElement>('[data-pick]') ?? null;
const panel = ref<HTMLElement | null>(null);
// Spools as the picker groups them: the material is the family, so the chips read PLA, PETG, ... (read only while open).
const pickSpools = computed(() => s.spools.map(sp => ({ ...sp, material: family(sp.material) })));
const pickLabels = computed<OuiSpoolPickLabels>(() => ({ label: t('pick.label', { slot: props.label }), spools: t('pick.count'), noColour: t('pick.noColour'),
  choose: t('pick.dialog'), unknown: t('slot.weightUnknown'), empty: t('pick.empty'), search: t('pick.filter'), noMatch: t('pick.noMatch'),
  allMaterials: t('pick.allMaterials'), none: t('pick.none') }));
const pickOff = computed(() => !!controlsOff.value || tracker.isBusy(`bind:${key.value}`));
async function openPick() {
  if (picking.value) { closePick(); return; }
  pickFam.value = fam.value;
  picking.value = true;
  await nextTick();
  placePick();
  panel.value?.querySelector<HTMLElement>('.oui-spick-q, [data-colour][tabindex="0"]')?.focus();
}
// Under its trigger when that fits, else over it; measured against the card, which the panel is as wide as. Measured
// again on every scroll or resize while it is open.
function placePick() {
  const box = panel.value, r = trigger()?.getBoundingClientRect(), c = card.value?.$el.getBoundingClientRect();
  if (!box || !r || !c) return;
  const up = innerHeight - r.bottom < box.offsetHeight + GAP && r.top > innerHeight - r.bottom;
  box.toggleAttribute('data-up', up);
  Object.assign(box.style, up ? { top: 'auto', bottom: `${c.bottom - r.top + 2}px` } : { top: `${r.bottom - c.top + 2}px`, bottom: 'auto' });
}
function closePick() {
  picking.value = false;
  void nextTick(() => trigger()?.focus());   // the trigger may be another button now (linked: its name; unlinked: Choose)
}
// A press outside the open picker closes it; its own dialog of one colour's spools is outside the card but belongs to it.
function outside(e: Event) {
  const at = e.target as Element | null;
  if (!at || panel.value?.contains(at) || trigger()?.contains(at) || at.closest?.('[data-oui-overlay="dialog"]')) return;
  picking.value = false;
}
function follow(on: boolean, place: () => void) {
  const how = on ? 'addEventListener' : 'removeEventListener';
  window[how]('resize', place);
  document[how]('scroll', place, true);
}
watch(picking, on => { document[on ? 'addEventListener' : 'removeEventListener']('pointerdown', outside, true); follow(on, placePick); });
onBeforeUnmount(() => { document.removeEventListener('pointerdown', outside, true); follow(false, placePick); follow(false, fitList); });
function picked(id: number | string | null) {
  closePick();
  const next = id == null ? null : Number(id);
  if (next !== (props.slot.spool_id ?? null)) void linkSpool(key.value, next, props.label);
}

// Change's candidate list floats over the card (see .sl-match CSS). Once it opens, give it the room the viewport has: below the
// preset line when that fits, else above it, and never taller than the side it sits on, so no option is cut off at the edge.
// Measured again on every scroll or resize while it is open.
const GAP = 8, MAX = 260;
let listHost: HTMLElement | null = null;
async function placeList(e: MouseEvent) {
  const host = (e.currentTarget as HTMLElement).querySelector<HTMLElement>('.oui-match');
  if (!host || !(e.target as HTMLElement).closest('.oui-match-change')) return;
  await nextTick();
  listHost = host;
  follow(true, fitList);
  fitList();
}
function fitList() {
  const host = listHost, list = host?.querySelector<HTMLElement>('.oui-match-list');
  if (!host || !list) { host?.removeAttribute('data-up'); listHost = null; follow(false, fitList); return; }
  const r = host.getBoundingClientRect(), below = innerHeight - r.bottom - GAP, above = r.top - GAP, want = Math.min(MAX, list.scrollHeight);
  const up = below < want && above > below;
  host.toggleAttribute('data-up', up);
  list.style.maxHeight = `${Math.max(0, Math.min(MAX, up ? above : below))}px`;
}
</script>

<template>
  <OuiSlot ref="card" class="kc-slot" :label="String(slot.index + 1)" :name="name" :material="meta" :color="present ? colour || null : null"
           :colors="present && linked?.colours?.length ? linked.colours : null" :remaining="present ? level : null" :initial="1"
           :active="loaded && !stale" :empty-label="t('slot.empty')"
           :aria-label="label" :data-slot="key">
    <template v-if="state" #state><OuiStatus :state="state.state" :title="state.title ?? state.text" data-test="slot-state">{{ state.text }}</OuiStatus></template>
    <!-- The linked spool's name is the picker's trigger: the spool is written once on the card. -->
    <template v-if="metaPicks" #name="{ text }">
      <button type="button" class="sl-pick-line" :aria-label="t('pick.label', { slot: label })" :aria-expanded="picking" aria-haspopup="true" :title="whyText() ?? t('pick.change')"
              :disabled="pickOff" :aria-describedby="pageWhy(false)" :data-focus-key="`pick:${key}`" :data-pick="key" @click="openPick">
        <span class="oui-truncate">{{ text }}</span><OuiIcon :icon="chevronDown" :size="12" /></button>
    </template>
    <!-- OuiSlot draws its spool from remaining / initial: it gets the chosen fraction (null when unknown: the full reel in
         the slot's colour with the unknown badge) and the amount is written here. -->
    <template #amount>
      <div class="oui-slot-amount">
        <p v-if="typeof linked?.remaining === 'number'" class="oui-num"><strong>{{ fmt.number(Math.round(linked.remaining), 0) }}</strong> g<span
          v-if="typeof linked.initial === 'number'" class="oui-muted"> / {{ fmt.grams(linked.initial) }}</span></p>
        <p v-else-if="reportedLeft" class="oui-num" data-test="slot-left">{{ reportedLeft }}</p>
        <p v-else-if="reportedPct !== null" class="oui-num"><strong>{{ reportedPct }}%</strong></p>
        <p v-else class="oui-muted">{{ t('slot.weightUnknown') }}</p>
        <OuiLevel :fraction="level" :tone="levelTone(level, linked?.low)" />
      </div>
    </template>

    <span class="oui-sr">{{ t('slot.name', { n: slot.index + 1 }) }}</span>
    <span v-if="!ready" :id="`slot-why-${key}`" class="oui-sr">{{ slotWhy }}</span>
    <span v-else-if="otherLoaded" :id="`slot-other-${key}`" class="oui-sr">{{ t('reason.otherLoaded') }}</span>

    <form v-if="editing" class="sl-form" @submit.prevent="saveEdit">
      <p class="oui-label">{{ t('slot.editTitle', { slot: label }) }}</p>
      <div class="sl-grid">
        <label :id="`e${key}-tl`">{{ t('slot.material') }}</label>
        <Select v-model="form.type" :options="types" size="small" :aria-labelledby="`e${key}-tl`" :data-edit-type="key" />
        <label :for="`e${key}-c`">{{ t('slot.colour') }}</label>
        <input :id="`e${key}-c`" v-model="form.colour" type="color" class="sl-colour">
      </div>
      <div class="oui-row">
        <Button type="submit" severity="secondary" size="small" :label="t('common.save')" :loading="tracker.isBusy(`edit:${key}`)" :disabled="editOff" />
        <Button severity="secondary" text size="small" :label="t('common.cancel')" @click="editing = false" />
      </div>
    </form>

    <!-- No spool linked yet: the one place the card asks for one. -->
    <button v-else-if="s.spools.length && !metaPicks" type="button" class="sl-pick-btn" :aria-label="t('pick.label', { slot: label })" :aria-expanded="picking" aria-haspopup="true"
            :disabled="pickOff" :aria-describedby="pageWhy(false)" :title="whyText()" :data-focus-key="`pick:${key}`" :data-pick="key" @click="openPick">
      <span class="oui-truncate">{{ t('pick.choose') }}</span>
      <OuiIcon :icon="chevronDown" :size="14" />
    </button>
    <div v-if="picking" ref="panel" class="sl-pick-panel" :data-pick-panel="key">
      <OuiSpoolPick v-model:material="pickFam" :spools="pickSpools" :labels="pickLabels" :selected="slot.spool_id ?? null" :grams="fmt.grams"
                    @pick="picked" @close="closePick" />
    </div>

    <!-- The OrcaSlicer preset on one line: its label, then the name, which is Change's trigger (OuiPresetMatch inline). -->
    <div v-if="match && !editing" class="sl-match" :data-match="key" @click="placeList">
      <span class="oui-label sl-match-title" :title="shown(match.name) || undefined">{{ t('match.title') }}</span>
      <OuiPresetMatch inline :name="shown(match.name)" :confident="match.confident" :remembered="canPick && match.source === 'remembered' && !!match.remembered_key"
                      :candidates="candidates" :labels="matchLabels" :busy="s.matchBusy" @pick="pickShown" />
    </div>

    <template v-if="showFeed || !linked" #actions>
      <template v-if="showFeed">
        <Button size="small" severity="secondary" :label="t('slot.feed')" :aria-label="t('slot.feedLabel', { slot: label })" :disabled="feedOff" :aria-describedby="whyId" :title="feedWhy"
                :loading="tracker.isBusy(`feed:${key}`)" :data-focus-key="`feed:${key}`" :data-feed="key" @click="feed" />
        <Button size="small" severity="secondary" :label="t('slot.retract')" :aria-label="t('slot.retractLabel', { slot: label })" :disabled="feedOff || otherLoaded" :aria-describedby="retractWhy" :title="retractText"
                :loading="tracker.isBusy(`feed:${key}`)" :data-focus-key="`retract:${key}`" :data-retract="key" @click="retract" />
      </template>
      <span class="oui-spacer" />
      <!-- Material and colour by hand only where no Spoolman spool says them: a linked spool is the truth. -->
      <Button v-if="!linked" size="small" severity="secondary" text :aria-label="t('slot.editLabel', { slot: label })" :title="whyText('feed') ?? t('slot.edit')" :disabled="editOff || editing"
              :aria-describedby="pageWhy(busy.feed)" :data-focus-key="`edit:${key}`" :data-edit="key" @click="startEdit"><template #icon><OuiIcon :icon="editIcon" :size="14" /></template></Button>
    </template>
  </OuiSlot>
</template>

<style>
/* A dense card: tighter spacing, a smaller spool beside the name and material, one-line names and a slimmer amount;
   the actions stay at the foot of a card stretched by its row. */
.oui-slot.kc-slot { gap: 6px; padding: 6px 4px; }
.oui-slot.kc-slot .oui-slot-head { min-height: 20px; }
.oui-slot.kc-slot .oui-slot-main { gap: var(--oui-s2); }
.oui-slot.kc-slot .oui-slot-main .oui-spool { width: 36px !important; height: 36px !important; flex: none; }
.oui-slot.kc-slot .oui-slot-name { -webkit-line-clamp: 1; line-clamp: 1; line-height: 1.3; }
.oui-slot.kc-slot .oui-slot-amount { gap: 3px; line-height: 18px; }
.oui-slot.kc-slot .oui-slot-amount strong { font-size: var(--oui-text-md); }
.oui-slot.kc-slot .oui-slot-extra { gap: 6px; }
.oui-slot.kc-slot .oui-slot-actions { padding-top: 0; }

.kc-slot .oui-slot-state { min-width: 0; }
.kc-slot .oui-slot-state > .oui-status { max-width: 100%; }
.kc-slot .oui-slot-state .oui-status-label { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.orca-ui .sl-pick-btn { display: flex; align-items: center; gap: 6px; width: 100%; min-width: 0; height: 28px; padding: 0 var(--oui-s2); border: 1px solid var(--oui-control-border);
  border-radius: var(--oui-radius-sm); background: var(--oui-control); color: var(--oui-text); font: inherit; font-size: var(--oui-text-sm); text-align: start; cursor: pointer; }
.orca-ui .sl-pick-btn > .oui-truncate { flex: 1; min-width: 0; }
.orca-ui .sl-pick-btn:disabled { opacity: .6; cursor: default; }
.orca-ui .sl-pick-btn:focus-visible { outline: 2px solid var(--oui-primary-mark); outline-offset: 1px; }
/* A linked slot's name is the picker's trigger: text with a chevron, not a second field. */
.orca-ui .sl-pick-line { display: inline-flex; align-items: center; gap: 3px; max-width: 100%; min-width: 0; margin: -1px -3px; padding: 1px 3px; border: 0; border-radius: var(--oui-radius-sm);
  background: none; color: inherit; font: inherit; text-align: start; cursor: pointer; }
.orca-ui .sl-pick-line:hover:not(:disabled) { background: var(--oui-control); color: var(--oui-text); }
.orca-ui .sl-pick-line:disabled { cursor: default; }
.orca-ui .sl-pick-line:focus-visible { outline: 2px solid var(--oui-primary-mark); outline-offset: -2px; }
/* The picker floats over the card under its trigger (placed on open), as wide as the card, like Change's list: opening it
   never grows the slot. */
.oui-slot.kc-slot { position: relative; }
.kc-slot:has(.sl-pick-panel), .kc-group:has(.sl-pick-panel) { z-index: 30; }
.kc-group:has(.sl-pick-panel) { position: relative; }
.kc-slot > .oui-slot-extra > .sl-pick-panel { position: absolute; inset-inline: 0; z-index: 2; padding: var(--oui-s2); border-radius: var(--oui-radius-sm);
  background: var(--oui-surface); box-shadow: 0 0 0 1px var(--oui-border), 0 8px 24px rgb(0 0 0 / .28); }
/* The preset on one line: label, name (cut when long, whole in its tooltip), and Change as a chevron. In a card too
   narrow for all three the label is left to screen readers and the tooltip. */
.sl-match { container: sl-match / inline-size; position: relative; z-index: 1; display: flex; align-items: center; gap: 6px; min-width: 0; padding-top: 6px; border-top: 1px solid var(--oui-border); }
.sl-match-title { flex: none; }
@container sl-match (max-width: 210px) { .sl-match-title { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; } }
.sl-match .oui-match { flex: 1 1 0; min-width: 0; }
.sl-match .oui-match-trigger { font-size: var(--oui-text-sm); }
/* Change's candidate list is a popup over the card, not a block in it: opening it must not grow the slot, its row or the dashboard.
   It hangs under the preset line, as wide as the card, scrolls when there are many, and lifts the open card above its neighbours. */
.kc-slot:has(.oui-match[data-open]), .kc-group:has(.oui-match[data-open]) { position: relative; z-index: 30; }
.sl-match .oui-match-list { position: absolute; inset-inline: 0; top: 100%; z-index: 1; max-height: min(260px, 50vh); overflow-y: auto; overscroll-behavior: contain;
  background: var(--oui-surface); box-shadow: 0 0 0 1px var(--oui-border), 0 8px 24px rgb(0 0 0 / .28); }
.sl-match .oui-match[data-up] .oui-match-list { top: auto; bottom: 100%; }
.sl-form { display: grid; gap: var(--oui-s2); padding: var(--oui-s2); border-radius: var(--oui-radius); background: var(--oui-inset); }
.sl-grid { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: var(--oui-s2); align-items: center; }
.sl-colour { width: 44px; height: 26px; padding: 0; border: 1px solid var(--oui-control-border); border-radius: var(--oui-radius-sm); background: none; }
</style>
