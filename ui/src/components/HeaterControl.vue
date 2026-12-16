<script setup lang="ts">
import { computed, ref } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import InputNumber from '@orca-plugins/ui-foundation/src/ui/InputNumber.vue';
import { OuiIcon, OuiSpark, type OuiTone } from '@orca-plugins/ui-foundation/src/components';
import { bed, nozzle, thermometer } from '@orca-plugins/ui-foundation/src/icons';
import { s, run, tracker, printerName, reported, stale, whyText } from '../app/store';
import { ask } from '../core/dialog';
import { t, fmt, locale } from '../core/i18n';
import { acceptDot } from '../core/decimal-input';
import { heaterPhase, parseTarget } from '../core/logic';

// '.' and the locale's own sign both type a decimal (InputNumber alone reads only the locale's; '100.4' became 1004).
const dot = computed(() => acceptDot(locale.value));

// One heater: what it reads, what it is set to, and the field to change it. Safety rules kept here: a blank field
// never sends 0, an out-of-range value is refused with the real limit from config (not clamped), heating always asks
// first, Turn off needs no question and is there whenever the heater may be on (its target is above 0, or not known
// yet), and nothing is sent while the printer doesn't allow heating (`off`).
// This is the plugin's own row, drawn on OuiSetpoint's columns so it lines up with the OuiControlRow lines beside it.
// The shared OuiSetpoint can carry these rules since foundation 5.0.6 (validate, draft, invalid, off-always). The move
// was left out on purpose: the heater scenarios would have had to change with it, and they are the safety tests.
// The chamber (S1 Max) uses the same rules; its limit is the model's chamber_max (Anycubic Slicer Next's 65 °C).
const props = defineProps<{ id: 'nozzle' | 'bed' | 'chamber'; /** Heating is off: the page's reason, or the printer's. */ off: boolean; whyId?: string }>();
const name = computed(() => t(`temps.${props.id}`));
const temp = computed(() => s.status?.[`${props.id}_temp`] ?? undefined);
const target = computed(() => s.status?.[`${props.id}_target`] ?? undefined);
const max = computed(() => s.limits[`${props.id}_max`] ?? 0);
const icon = { nozzle, bed, chamber: thermometer }[props.id];
const key = 'temp:' + props.id;

// InputNumber commits its model on blur; the typed value is tracked on every input so the buttons react at once.
const draft = ref<number | null>(null);
const asNumber = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null);
const parsed = computed(() => parseTarget(draft.value, max.value));
const invalid = computed(() => parsed.value.kind === 'invalid');
const setOff = computed(() => props.off || parsed.value.kind === 'empty' || invalid.value || tracker.isBusy(key));
/** Turn off is offered unless the printer says the heater is already off: with nothing to turn off it read as a status. */
const canTurnOff = computed(() => !(reported.value && target.value === 0));
const describedBy = computed(() => (invalid.value ? 'temp-why-' + props.id : props.whyId));

// Numbers are real only after the printer has reported once: blank is a dash, never 0. Last known values lose their colour.
const phase = computed(() => (stale.value || !reported.value ? null : heaterPhase(temp.value, target.value)));
// Heat is the only colour: orange heating, green at target, blue cooling. Off, stale and unknown are grey.
const tone = computed<OuiTone>(() => (phase.value ? ({ heating: 'orange', target: 'success', cooling: 'sky', off: 'neutral' } as const)[phase.value] : 'neutral'));
const reading = computed(() => (reported.value && temp.value != null ? fmt.number(temp.value, 1) : '—'));
// Whole targets without the ".0" ("Target 220 °C"): the line stays short enough not to wrap beside the field.
const targetText = computed(() => (reported.value && target.value ? t('temps.targetIs', { target: fmt.number(target.value, Number.isInteger(target.value) ? 0 : 1) })
  : reported.value && target.value === 0 ? t('temps.heaterOff') : t('temps.targetIs', { target: '—' })));

async function turnOff() {
  await run({ key, label: t('act.temperature', { heater: name.value }), cmd: 'set_temp', args: { [props.id]: 0 }, okText: t('ok.off', { heater: name.value }) });
}
async function setTemp() {
  const p = parsed.value;
  if (props.off) return;
  if (p.kind === 'off') return turnOff();
  if (p.kind !== 'heat') return;
  const value = p.value;
  if (!await ask({ title: t('confirm.heat.title', { heater: name.value }), text: t('confirm.heat.text', { heater: name.value, printer: printerName.value, value }),
    yes: t('confirm.heat.yes', { value }), no: t('common.cancel') })) return;
  const r = await run({ key, label: t('act.temperature', { heater: name.value }), cmd: 'set_temp', args: { [props.id]: value },
    okText: t('ok.heat', { heater: name.value, value }) });
  if (r.ok) draft.value = null;
}
</script>

<template>
  <div class="oui-setpoint kc-heat" :data-heater-row="id">
    <div class="kc-heat-row">
      <span class="kc-heat-label"><OuiIcon :icon="icon" :size="14" tile :tone="tone" /><span class="oui-strong">{{ name }}</span></span>
      <span class="kc-heat-read oui-num" :data-tone="tone">
        <strong>{{ reading }}<span class="kc-heat-unit">°C</span></strong>
        <span v-if="invalid" :id="'temp-why-' + id" class="kc-err" role="status">{{ t('temps.invalid', { min: 0, max }) }}</span>
        <span v-else class="oui-meta">{{ targetText }}<template v-if="phase && phase !== 'off'"> · <span class="kc-heat-phase">{{ t(`temps.phase.${phase}`) }}</span></template></span>
      </span>
      <OuiSpark v-if="(s.history[id] ?? []).length > 1" class="kc-heat-spark" :values="s.history[id] ?? []" :tone="tone" :target="target || null" :width="88" :height="28" :label="t('temps.history', { heater: name })" />
      <span v-else class="kc-heat-spark" aria-hidden="true" />
      <span class="kc-heat-set">
        <InputNumber v-bind="dot" :locale="locale" :max-fraction-digits="1" :model-value="draft" :input-id="'temp-' + id" :min="0" :max="max" :use-grouping="false" :allow-empty="true" size="small"
                     :input-style="{ width: '72px' }" :placeholder="`0–${max}`" :aria-label="t('temps.target', { heater: name })"
                     :pt="{ pcInputText: { root: { 'aria-describedby': describedBy } } }" :invalid="invalid" :disabled="off"
                     @input="e => (draft = asNumber(e.value))" @update:model-value="v => (draft = v)" @keydown.enter="setTemp" />
        <Button severity="secondary" size="small" :label="t('temps.set')" :aria-label="t('temps.setFor', { heater: name })" :disabled="setOff" :aria-describedby="describedBy" :title="whyText('heat')"
                :loading="tracker.isBusy(key)" :data-focus-key="'set-' + id" :data-set="id" @click="setTemp" />
        <Button v-if="canTurnOff" severity="secondary" text size="small" :label="t('temps.off')" :aria-label="t('temps.offFor', { heater: name })" :aria-describedby="whyId" :title="whyText('heat')"
                :disabled="off || tracker.isBusy(key)" :data-focus-key="'off-' + id" :data-off="id" @click="turnOff" />
      </span>
    </div>
  </div>
</template>

<style>
/* OuiSetpoint's row (its 5.16 columns): label, reading over its target, the small chart, then the field with Set and Off. */
.kc-heat { container: kc-heat / inline-size; }
.kc-heat-row { display: grid; grid-template-columns: minmax(84px, 1fr) minmax(160px, max-content) minmax(0, 1fr) auto; align-items: center; gap: var(--oui-s2) var(--oui-s3); min-height: 44px; }
.kc-heat-label { display: flex; align-items: center; gap: var(--oui-s2); min-width: 0; }
.kc-heat-read { display: grid; }
.kc-heat-read strong { font-size: var(--oui-text-xl); line-height: 1.15; font-weight: 700; letter-spacing: -.01em; color: var(--oui-tone); }
.kc-heat-read[data-tone='neutral'] strong { color: var(--oui-text); }
.kc-heat-unit { margin-inline-start: .2em; font-size: .6em; font-weight: 600; }
.kc-heat-phase { font-weight: 600; color: var(--oui-tone); }
.kc-heat-spark { justify-self: start; }
.kc-heat-set { display: flex; align-items: center; gap: var(--oui-s1); grid-column: -2 / -1; }
@container kc-heat (max-width: 520px) { .kc-heat-spark { display: none; } .kc-heat-row { grid-template-columns: minmax(84px, 2fr) minmax(120px, 3fr) auto; } }
/* Narrow (a Controls group beside another one in a 1100-1280 px window; longer Set / Turn off words): the reading stays beside the label and the field
   goes under them, so "Target 220.0 °C · at target" is never squeezed into three lines. */
@container kc-heat (max-width: 460px) { .kc-heat-row { grid-template-columns: minmax(84px, auto) minmax(0, 1fr); } .kc-heat-set { grid-column: 1 / -1; justify-content: flex-end; } }
</style>
