<script setup lang="ts">
import { computed, ref } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import InputNumber from '@orca-plugins/ui-foundation/src/ui/InputNumber.vue';
import Select from '@orca-plugins/ui-foundation/src/ui/Select.vue';
import ToggleSwitch from '@orca-plugins/ui-foundation/src/ui/ToggleSwitch.vue';
import { OuiControlRow, OuiEmpty, OuiPanel } from '@orca-plugins/ui-foundation/src/components';
import { fan, light, speed, thermometer } from '@orca-plugins/ui-foundation/src/icons';
import HeaterControl from './HeaterControl.vue';
import { s, run, tracker, busy, controlsOff, link, printing, reported, unconfirmedWhy, whyId, whyText } from '../app/store';
import { t, tMaybe, fmt, locale } from '../core/i18n';
import { acceptDot } from '../core/decimal-input';
import { parseWhole } from '../core/logic';

// '.' and the locale's own sign both type a decimal (InputNumber alone reads only the locale's; '100.4' became 1004).
const dot = computed(() => acceptDot(locale.value));

// One Controls module, grouped by task: Temperature (the two heaters) and Machine (fan, speed mode, light), every row
// on the same columns. Why a control is off is its tooltip and the page's own words (#kc-why, or #kc-busy when the
// printer doesn't allow heating now); the speed mode's own condition (it needs a running print) is behind the module's (i).
const st = computed(() => s.status);
const heatOff = computed(() => !!controlsOff.value || busy.value.heat);
// Over Anycubic Cloud the fan, like the heaters, changes only during a print (order 6), and the light state is never
// reported: two buttons send on or off instead of a switch that would claim a state.
const onCloud = computed(() => st.value?.transport === 'cloud');
// ... unless Rinkhals answers at the printer's LAN address: the fan goes through it at any time.
const cloudFan = computed(() => onCloud.value && !st.value?.rinkhals_host);
const fanOff = computed(() => !!controlsOff.value || (cloudFan.value && busy.value.heat));
const fanWhyId = computed(() => (cloudFan.value ? whyId(busy.value.heat) : offId.value));
const offId = computed(() => whyId(false));
const asNumber = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null);

const SPEED_MODES = [1, 2, 3];
const speedDraft = ref<number | null>(null);
const speedOptions = computed(() => SPEED_MODES.map(n => ({ value: n, label: t(`speed.mode.${n}` as 'speed.mode.1') })));
const speedNow = computed(() => (st.value?.speed_mode ? tMaybe(`speed.mode.${st.value.speed_mode}`, t('speed.modeN', { n: st.value.speed_mode })) : '—'));
// over Anycubic Cloud the speed is order 6 too: off with the heaters until it is confirmed on a real printer
const speedWhy = computed(() => controlsOff.value || (onCloud.value && unconfirmedWhy('heat')) || (!printing.value ? t('reason.noPrint') : ''));
const fanNow = computed(() => (reported.value && st.value ? fmt.percent(st.value.fan_pct) : '—'));
async function setSpeed() {
  const mode = speedDraft.value;
  if (mode == null) return;
  const r = await run({ key: 'speed', label: t('act.speed'), cmd: 'set_speed', args: { mode }, okText: t('ok.speed') });
  if (r.ok) speedDraft.value = null;
}
const fanDraft = ref<number | null>(null);
const fanValue = computed(() => parseWhole(fanDraft.value, 0, 100));
async function setFan() {
  const value = fanValue.value;
  if (value == null) return;
  const r = await run({ key: 'fan', label: t('act.fan'), cmd: 'set_fan', args: { pct: value }, okText: t('ok.fan', { value }) });
  if (r.ok) fanDraft.value = null;
}
const setLight = (on: boolean) => run({ key: 'light', label: t('act.light'), cmd: 'set_light', args: { on } });
</script>

<template>
  <OuiPanel :title="t('controls.title')" :icon="thermometer" tone="orange" :flush="!st" :hint="t('controls.hint')" data-test="temps">
    <OuiEmpty v-if="!st" compact :state="link === 'offline' ? 'offline' : 'loading'" :title="t('status.noStatus')" />
    <div v-else class="oui-controls">
      <div class="oui-controls-group">
        <p class="oui-label">{{ t('controls.temperature') }}</p>
        <HeaterControl id="nozzle" :off="heatOff" :why-id="whyId(busy.heat)" />
        <HeaterControl id="bed" :off="heatOff" :why-id="whyId(busy.heat)" />
        <!-- The S1 Max's chamber heater, shown once the printer reports a chamber. Experimental: untested on a printer. -->
        <HeaterControl v-if="st.chamber_temp != null && s.limits.chamber_max" id="chamber" :off="heatOff" :why-id="whyId(busy.heat)" />
      </div>

      <div class="oui-controls-group kc-machine">
        <p class="oui-label">{{ t('controls.machine') }}</p>
        <OuiControlRow :label="t('fan.label')" :icon="fan" tone="sky" for="fan">
          <template #value><span v-if="fanDraft != null && fanValue == null" id="fan-why" class="kc-err" role="status">{{ t('fan.invalid') }}</span><template v-else>{{ fanNow }}</template></template>
          <InputNumber v-bind="dot" :locale="locale" :max-fraction-digits="1" :model-value="fanDraft" input-id="fan" :min="0" :max="100" :step="5" :suffix="fmt.percent('')" :use-grouping="false" :allow-empty="true" size="small"
                       placeholder="0–100" :disabled="fanOff" :input-style="{ width: '72px' }"
                       :pt="{ pcInputText: { root: { 'aria-describedby': fanWhyId ?? 'fan-why' } } }"
                       @input="e => (fanDraft = asNumber(e.value))" @update:model-value="v => (fanDraft = v)" @keydown.enter="setFan" />
          <Button severity="secondary" size="small" :label="t('fan.set')" :disabled="fanOff || fanValue == null" :aria-describedby="fanWhyId" :title="whyText(cloudFan ? 'heat' : undefined)" :loading="tracker.isBusy('fan')"
                  data-focus-key="fan" @click="setFan" />
        </OuiControlRow>

        <OuiControlRow :label="t('speed.label')" :icon="speed" tone="cobalt">
          <span v-if="speedWhy && !controlsOff" id="speed-why" class="oui-sr" data-test="speed-why">{{ speedWhy }}</span>
          <Select v-model="speedDraft" :options="speedOptions" option-label="label" option-value="value" :placeholder="speedNow" :aria-label="t('speed.label')" size="small"
                  :disabled="!!speedWhy" class="kc-speed" data-test="speed" />
          <Button severity="secondary" size="small" :label="t('common.apply')" :disabled="!!speedWhy || speedDraft == null" :aria-describedby="speedWhy ? (offId ?? 'speed-why') : undefined" :title="speedWhy || undefined"
                  :loading="tracker.isBusy('speed')" data-focus-key="speed" @click="setSpeed" />
        </OuiControlRow>

        <OuiControlRow v-if="onCloud" :label="t('light.label')" :icon="light" tone="lime" :value="t('light.unknown')" data-test="light-cloud">
          <Button v-for="on in [true, false]" :key="String(on)" severity="secondary" size="small" :label="t(on ? 'light.on' : 'light.off')" :disabled="!!controlsOff || tracker.isBusy('light')"
                  :aria-describedby="offId" :title="whyText()" :data-light="on ? 'on' : 'off'" @click="setLight(on)" />
        </OuiControlRow>
        <!-- order 1233's light type is unverified: a press that changes nothing must not look like a bug -->
        <p v-if="onCloud" class="oui-meta kc-light-note" data-test="light-experimental">{{ t('light.cloudExperimental') }}</p>
        <OuiControlRow v-else :label="t('light.label')" :icon="light" tone="lime" for="light">
          <ToggleSwitch input-id="light" :model-value="!!st.light_on" :disabled="!!controlsOff || tracker.isBusy('light')" :aria-describedby="offId" :title="whyText()" @update:model-value="setLight" />
        </OuiControlRow>
      </div>
    </div>
  </OuiPanel>
</template>

<style>
.kc-speed { min-width: 124px; }
.kc-machine { container: kc-machine / inline-size; }
@container kc-machine (max-width: 360px) {
  .kc-machine .oui-control-row { grid-template-columns: max-content minmax(0, 1fr); padding-block: var(--oui-s2); }
  .kc-machine .oui-control-row-value { white-space: normal; overflow-wrap: anywhere; }
  .kc-machine .oui-control-row-control { grid-column: 1 / -1; min-width: 0; flex-wrap: wrap; }
}
.kc-light-note { margin: 0; }
</style>
