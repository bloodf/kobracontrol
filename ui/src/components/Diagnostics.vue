<script setup lang="ts">
import { computed, ref } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import ToggleSwitch from '@orca-plugins/ui-foundation/src/ui/ToggleSwitch.vue';
import { OuiFormRow, OuiFormSection, OuiIcon } from '@orca-plugins/ui-foundation/src/components';
import { clipboard, folder, save } from '@orca-plugins/ui-foundation/src/icons';
import { run, tracker } from '../app/store';
import * as bridge from '../core/bridge';
import { config } from '../app/settings';
import { t } from '../core/i18n';
import { webrtcSupport } from '../core/cloudCamera';

// Save diagnostics (service.cmd_diagnostics): one masked text report a tester sends instead of hunting for log files or
// running probe.py. The plugin writes it into its own folder; the page shows where and can open that folder.
const saved = ref('');
async function saveReport(): Promise<void> {
  const r = await run({ key: 'diagnostics', label: t('diag.save'), cmd: 'diagnostics', timeoutMs: 60000 });
  if (r.ok) saved.value = r.result?.path ?? '';
}
// Raw printer reports (settings raw_reports, off by default): the plugin keeps the newest ones while this is on.
const raw = computed(() => !!config.value?.settings.raw_reports);
const setRaw = (on: boolean) => bridge.post({ type: 'save_settings', settings: { raw_reports: on } });
// What this web view offers the cloud camera (core/cloudCamera.ts): technical names, for a tester's report.
const rtc = webrtcSupport();
const webrtc = `RTCPeerConnection ${rtc.rtc ? 'yes' : 'no'} · isSecureContext ${rtc.secure ? 'yes' : 'no'} · crypto.subtle ${rtc.subtle ? 'yes' : 'no'}`;
const openFolder = () => run({ key: 'diag-open', label: t('diag.open'), cmd: 'open_diagnostics' });
</script>

<template>
  <OuiFormSection id="diag-h" :icon="clipboard" tone="neutral" :title="t('diag.title')" :description="t('diag.help')">
    <template #actions>
      <Button severity="secondary" size="small" :label="t('diag.save')" :loading="tracker.isBusy('diagnostics')" data-test="diag-save" @click="saveReport">
        <template #icon><OuiIcon :icon="save" :size="14" /></template></Button>
    </template>
    <OuiFormRow :label="t('diag.raw')" for="c-diag-raw" :hint="t('diag.rawHint')">
      <ToggleSwitch :model-value="raw" input-id="c-diag-raw" data-test="diag-raw" @update:model-value="setRaw" />
    </OuiFormRow>
    <OuiFormRow :label="t('diag.webrtc')">
      <span class="oui-meta oui-mono" data-test="diag-webrtc">{{ webrtc }}</span>
    </OuiFormRow>
    <!-- what the save answered: where the report is, and the folder one click away (the success is this line, no toast) -->
    <div v-if="saved" class="dg-saved" role="status" data-test="diag-path">
      <span class="oui-meta oui-mono dg-path">{{ saved }}</span>
      <Button severity="secondary" text size="small" :label="t('diag.open')" :loading="tracker.isBusy('diag-open')" data-test="diag-open" @click="openFolder">
        <template #icon><OuiIcon :icon="folder" :size="14" /></template></Button>
    </div>
  </OuiFormSection>
</template>

<style>
.dg-saved { display: flex; flex-wrap: wrap; align-items: center; gap: var(--oui-s2); padding: var(--oui-s2) var(--oui-s4) var(--oui-s3); }
.dg-path { min-width: 0; overflow-wrap: anywhere; }
</style>
