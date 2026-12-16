<script setup lang="ts">
import { computed, ref } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import InputText from '@orca-plugins/ui-foundation/src/ui/InputText.vue';
import { OuiDisclosure, OuiEmpty, OuiIcon, OuiPanel } from '@orca-plugins/ui-foundation/src/components';
import { link as linkIcon, printer, refresh, settings } from '@orca-plugins/ui-foundation/src/icons';
import CertFinder from './CertFinder.vue';
import { s, openSettings, searchAgain, choosePrinter, tracker } from '../app/store';
import { config, form, save, saving } from '../app/settings';
import { t } from '../core/i18n';
import { allowed, remote } from '../core/host';
import art from '../assets/kobra-connect.webp';

// First-run states: each is one clear task with its recovery. A printer found on the network is offered, never used by
// itself, even when it is the only one; the user picks it once. No printer found: the fix is the printer's address, so
// the field is in the card (it saves the Settings' "Printer address" and connects).
const different = computed(() => s.candidates.some(c => c.different));
const title = computed(() => (different.value ? t('fr.pick.different') : s.candidates.length > 1 ? t('fr.pick.title') : s.candidates.length ? t('fr.pick.one') : t('fr.target.title')));
const address = ref('');
// Over web access the printer is chosen in OrcaSlicer: the card says so instead of offering what the server refuses.
const canCert = allowed('cmd', 'find_certificate'), canSave = allowed('save_settings'), canSearch = allowed('cmd', 'search_printer'),
  canChoose = allowed('cmd', 'choose_printer') && allowed('allow_hosts');
async function connect() {
  const host = address.value.trim();
  if (!host || !config.value || saving.value) return;
  form.host = host;
  await save();   // saves, says so and connects (hello)
}
</script>

<template>
  <OuiPanel v-if="s.phase === 'noCertificate'" class="kc-first" flush :aria-label="t('fr.cert.title')" data-test="first-run-cert">
    <!-- wrapped: OuiEmpty fills its parent's height (min-height: 100%), which would push the form out of the panel -->
    <div><OuiEmpty :image="art" :title="t('fr.cert.title')">{{ t('fr.cert.body') }}</OuiEmpty></div>
    <div v-if="canCert" class="kc-first-form"><CertFinder id-prefix="fr" /></div>
    <p v-else class="oui-meta kc-first-form" data-test="web-in-orca">{{ t('web.inOrca') }}</p>
  </OuiPanel>

  <OuiPanel v-else-if="s.phase === 'noTarget'" class="kc-first" flush :aria-label="title" data-test="first-run-target">
    <!-- Printers that answered: the plugin's own sentence says which and asks; pick one once (remembered for the preset). -->
    <template v-if="s.candidates.length">
      <div><OuiEmpty :image="art" :title="title"><span data-test="fr-target-why">{{ s.error }}</span></OuiEmpty></div>
      <ul class="kc-pick" data-test="fr-candidates">
        <li v-for="c in s.candidates" :key="c.ip">
          <OuiIcon :icon="printer" :size="16" tile tone="cobalt" />
          <span class="kc-pick-id"><span class="oui-strong">{{ c.name || t('app.printer') }}</span><span class="oui-meta">{{ [c.model, c.ip].filter(Boolean).join(' · ') }}</span></span>
          <Button v-if="canChoose" size="small" :label="c.needs_allow ? t('fr.pick.allow') : t('fr.pick.use')" :loading="tracker.isBusy('choose')" :data-pick-ip="c.ip" @click="choosePrinter(c)" />
        </li>
      </ul>
      <p v-if="!canChoose" class="oui-meta kc-first-form" data-test="web-in-orca">{{ t('web.inOrca') }}</p>
      <div class="oui-row kc-first-more">
        <Button v-if="canSearch" severity="secondary" text size="small" :label="t('settings.searchAgain')" :loading="tracker.isBusy('search')" data-test="search-again" @click="searchAgain()"><template #icon><OuiIcon :icon="refresh" :size="14" /></template></Button>
        <Button v-if="!remote" severity="secondary" text size="small" :label="t('banner.connSettings')" @click="openSettings('conn-h')"><template #icon><OuiIcon :icon="settings" :size="14" /></template></Button>
      </div>
    </template>
    <template v-else>
      <div><OuiEmpty :image="art" :title="title">{{ t('fr.target.body') }}</OuiEmpty></div>
      <p v-if="!canSave" class="oui-meta kc-first-form" data-test="web-in-orca">{{ t('web.inOrca') }}</p>
      <form v-else class="kc-first-form kc-first-address" @submit.prevent="connect">
        <label class="oui-sr" for="fr-host">{{ t('conn.host') }}</label>
        <InputText id="fr-host" v-model="address" :placeholder="t('conn.host')" autocomplete="off" autocorrect="off" autocapitalize="off" :spellcheck="false" data-test="fr-host" />
        <Button type="submit" :label="t('fr.target.connect')" :disabled="!address.trim() || !config" :loading="saving" data-test="fr-connect"><template #icon><OuiIcon :icon="linkIcon" :size="14" /></template></Button>
        <Button v-if="canSearch" severity="secondary" :label="t('settings.searchAgain')" :loading="tracker.isBusy('search')" data-test="search-again" @click="searchAgain()"><template #icon><OuiIcon :icon="refresh" :size="14" /></template></Button>
      </form>
      <!-- What the search said, word for word: for the odd case (a preset pointing at another device), not for every first run. -->
      <OuiDisclosure v-if="s.error" class="kc-first-why" :title="t('alert.more')"><p class="oui-meta" data-test="fr-target-why">{{ s.error }}</p></OuiDisclosure>
    </template>
  </OuiPanel>
</template>

<style>
.kc-first-form { padding: 0 var(--oui-s5) var(--oui-s5); }
.kc-first-address { display: flex; flex-wrap: wrap; justify-content: center; gap: var(--oui-s2); }
.kc-first-address > .oui-input { flex: 0 1 220px; min-width: 0; }
.kc-first-why { padding: 0 var(--oui-s5) var(--oui-s4); overflow-wrap: anywhere; }
.kc-first-more { justify-content: center; padding: 0 var(--oui-s4) var(--oui-s4); }
.kc-pick { list-style: none; margin: 0; padding: 0 var(--oui-s4) var(--oui-s4); display: grid; gap: var(--oui-s2); }
.kc-pick > li { display: flex; align-items: center; gap: var(--oui-s3); padding: var(--oui-s2) var(--oui-s3); border-radius: var(--oui-radius); background: var(--oui-raised); }
.kc-pick-id { display: grid; flex: 1 1 auto; min-width: 0; }
</style>
