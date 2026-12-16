<script setup lang="ts">
import { computed } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import KcAlert from './KcAlert.vue';
import { printer } from '@orca-plugins/ui-foundation/src/icons';
import * as bridge from '../core/bridge';
import { config } from '../app/settings';
import { openSettings } from '../app/store';
import { t } from '../core/i18n';

// Print and Send from OrcaSlicer without its printer agents: Kobra Control points a Kobra printer preset with no print
// host at its upload bridge by itself (plugin.bridge_plan), so the steps only say to save the presets while the preset
// has no host yet. An OctoPrint physical printer at another address is called out: the Kobra X has no OctoPrint
// server, so OrcaSlicer only says "Could not connect to OctoPrint". The agent itself is optional (Requirements).
const setup = computed(() => config.value?.setup ?? null);
const viaAgent = computed(() => setup.value?.agent === 'kobracontrol');
const bridged = computed(() => !!setup.value?.bridged);
const octoprint = computed(() => !!setup.value?.kobra && !viaAgent.value && setup.value?.host_type === 'octoprint' && !!setup.value?.host && !bridged.value);
// Another agent (Kobralink's "moonraker", say) is told by the page's own notice (store.otherAgent).
const steps = computed(() => !!setup.value?.kobra && !setup.value?.agent && !setup.value?.host && !config.value?.settings.setup_hint_dismissed);
const dismiss = () => bridge.post({ type: 'save_settings', settings: { setup_hint_dismissed: true } });
</script>

<template>
  <KcAlert :show="octoprint" :icon="printer" tone="warn" :title="t('setup.octo.title')" data-test="setup-octoprint"
             :dismiss-key="`setup-octoprint:${setup?.host}`">
    {{ t('setup.octo.body', { host: setup?.host ?? '' }) }}
    <p class="kc-steps-alt">{{ t('setup.octo.bridge') }}</p>
    <template #actions><Button size="small" severity="secondary" :label="t('setup.octo.bridgeBtn')" data-test="setup-octo-bridge" @click="openSettings('bridge-h')" /></template>
  </KcAlert>
  <KcAlert :show="steps" :icon="printer" tone="info" :title="t('setup.title')" data-test="setup-steps"
             dismiss-key="setup-steps">
    {{ t('setup.body') }}
    <template #actions><Button size="small" severity="secondary" text :label="t('spooler.dismiss')" data-test="setup-dismiss" @click="dismiss" /></template>
  </KcAlert>
</template>

<style>
.kc-steps-alt { margin: var(--oui-s1) 0 0; }
</style>
