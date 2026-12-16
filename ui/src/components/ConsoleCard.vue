<script setup lang="ts">
import { computed, nextTick, ref, useId, watch } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import InputText from '@orca-plugins/ui-foundation/src/ui/InputText.vue';
import { OuiPanel, OuiWidgetMaximize } from '@orca-plugins/ui-foundation/src/components';
import { terminal } from '@orca-plugins/ui-foundation/src/icons';
import { activity, controlsOff, note, printerName, s, targetKnown, tracker } from '../app/store';
import { config } from '../app/settings';
import { t } from '../core/i18n';

// The Console widget: the page's log (store.activity) of commands sent, what came back and what the printer did. The
// log takes the widget's height, so a taller widget shows more lines; `lines` (its setting) is how many it shows.
const props = withDefaults(defineProps<{ config?: { lines?: number } }>(), { config: () => ({}) });
const lines = computed(() => activity.value.slice(-(props.config.lines ?? 400)));
const box = ref<HTMLElement | null>(null);
watch(() => lines.value.at(-1)?.id, () => nextTick(() => { if (box.value) box.value.scrollTop = box.value.scrollHeight; }));

// The G-code console (Settings > General, off by default; the plugin's gconsole.py decides what goes): a line typed here
// goes to a printer reached through Rinkhals while it is idle, and what it answered joins the log. Errors stay in the log,
// not in a notification.
const consoleOn = computed(() => !!config.value?.settings.console_enabled);
const rinkhals = computed(() => s.status?.transport === 'rinkhals');
const canSend = computed(() => !controlsOff.value && !!s.status?.can.console);
// Why the input is off: the link's reason (offline, connecting), else the printer's state.
const why = computed(() => controlsOff.value || t('gconsole.busy'));
const whyId = useId();
const script = ref('');
async function send(): Promise<void> {
  const text = script.value.trim();
  if (!text || !canSend.value || tracker.isBusy('gconsole')) return;
  note(`$ ${text}`, 'in');
  const r = await tracker.run<{ lines: string[]; error: string }>({ key: 'gconsole', label: t('gconsole.act'), cmd: 'console', args: { script: text }, quiet: true, timeoutMs: 100000 });
  if (!r.ok) {   // past rinkhals.CONSOLE_TIMEOUT (90 s, a G28) the tracker has already said it had no answer
    if (r.reason === 'error') note(r.error || t('gconsole.act'), 'err');
    return;
  }
  for (const line of r.result.lines) note(line, 'out');
  if (r.result.error) note(r.result.error, 'err');
  else if (!r.result.lines.length) note(t('gconsole.noAnswer'), 'out');
  script.value = '';
}
</script>
<template>
  <OuiPanel :icon="terminal" aria-labelledby="console-h" :meta="targetKnown ? printerName : undefined" :hint="t('console.help')" :hint-label="t('console.title')" data-test="console">
    <template #title><span id="console-h">{{ t('console.title') }}</span></template>
    <template #actions>
      <Button severity="secondary" text size="small" :label="t('console.clear')" :disabled="!activity.length" data-test="console-clear" @click="activity = []" />
      <OuiWidgetMaximize />
    </template>
    <div ref="box" class="kc-log oui-well" role="log" aria-live="polite" :aria-label="t('console.log')" tabindex="0" data-test="console-log">
      <p v-if="!lines.length" class="oui-muted">{{ t('console.empty') }}</p>
      <div v-for="l in lines" :key="l.id" :class="['kc-log-line', l.kind]">{{ l.text }}</div>
    </div>
    <form v-if="consoleOn" class="kc-gc" data-test="gconsole" @submit.prevent="send">
      <p v-if="!rinkhals" class="oui-meta" data-test="gconsole-why">{{ t('gconsole.noRinkhals') }}</p>
      <template v-else>
        <InputText v-model="script" class="oui-mono kc-gc-input" :aria-label="t('gconsole.label')" :placeholder="t('gconsole.placeholder')"
                   :disabled="!canSend" :aria-describedby="canSend ? undefined : whyId" maxlength="200"
                   autocomplete="off" autocorrect="off" autocapitalize="off" :spellcheck="false" data-test="gconsole-input" />
        <Button type="submit" size="small" :label="t('gconsole.send')" :disabled="!canSend || !script.trim()" :loading="tracker.isBusy('gconsole')" data-test="gconsole-send" />
        <span v-if="!canSend" :id="whyId" class="oui-meta" data-test="gconsole-why">{{ why }}</span>
      </template>
    </form>
  </OuiPanel>
</template>
<style>
.kc-log { height: 100%; min-height: 96px; overflow: auto; padding: var(--oui-s2) var(--oui-s3); font-family: var(--oui-mono); font-size: var(--oui-text-sm); line-height: 1.5; box-shadow: inset 0 0 0 1px var(--oui-border); box-sizing: border-box; }
.oui-dash-grid[data-narrow] .kc-log { height: 240px; }
.kc-log-line { white-space: pre-wrap; overflow-wrap: anywhere; }
.kc-log-line.in { font-weight: 700; }
.kc-log-line.err { color: var(--oui-danger); }
.kc-gc { display: flex; flex-wrap: wrap; align-items: center; gap: var(--oui-s2); padding-top: var(--oui-s2); }
.kc-gc-input { flex: 1 1 12rem; min-width: 0; }
</style>
