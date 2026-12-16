<script setup lang="ts">
import { computed, onBeforeUnmount, watch } from 'vue';
import { OuiAppBar, OuiPrinterSelect, OuiStatus, OuiToastHost, type OuiState } from '@orca-plugins/ui-foundation/src/components';
import { dashboard, files, printer, settings, spool } from '@orca-plugins/ui-foundation/src/icons';
import ConfirmDialog from './components/ConfirmDialog.vue';
import PageMessages from './components/PageMessages.vue';
import Dashboard from './components/Dashboard.vue';
import StockView from './components/StockView.vue';
import FilesView from './components/FilesView.vue';
import FleetView from './components/FleetView.vue';
import SettingsView from './components/SettingsView.vue';
import { s, start, link, stockVisible, type Link } from './app/store';
import { installSettings } from './app/settings';
import { activeId, printerChoices, printers, usePrinter } from './app/printers';
import { t } from './core/i18n';
import { remote } from './core/host';
import { signOut } from './core/remote';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';

const stop = start();
const stopSettings = installSettings();
onBeforeUnmount(stopSettings);
onBeforeUnmount(stop);

// The page's one connection state (store.link): the same word the banner, the job and the controls go by.
const STATE: Record<Link, OuiState> = { connecting: 'connecting', connected: 'ok', offline: 'offline', noCertificate: 'warn', noTarget: 'idle' };
const tabs = computed(() => [
  { value: 'dash', icon: dashboard, label: t('nav.dash') },
  // The Printers tab, a print-farm view of every saved printer (LAN and cloud alike): only with two or more.
  ...(printers.value.length > 1 ? [{ value: 'fleet', icon: printer, label: t('nav.fleet') }] : []),
  { value: 'stock', icon: spool, label: t('nav.stock'), count: stockVisible.value ? s.stock!.stock.rows.length : undefined },
  { value: 'files', icon: files, label: t('nav.files') },
  // Web access (core/host.ts remote): Settings stay in OrcaSlicer.
  ...(remote ? [] : [{ value: 'settings', icon: settings, label: t('nav.settings') }]),
]);
// A link to a settings page (openSettings) lands on the Dashboard in a web browser.
watch(() => s.tab, tab => { if (remote && tab === 'settings') s.tab = 'dash'; }, { immediate: true });
watch(() => printers.value.length, n => { if (n < 2 && s.tab === 'fleet') s.tab = 'dash'; });
</script>

<template>

  <OuiAppBar v-model="s.tab" :name="t('app.brand')" :tabs="tabs" :tabs-label="t('nav.label')">
    <template #mark>
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M10 6H7L4 9V15L7 18H10M14 6H17L20 9V15L17 18H14M4 12H20" /></svg>
    </template>
    <template #status><OuiStatus :state="STATE[link]" data-test="link">{{ t(`link.${link}`) }}</OuiStatus></template>
    <!-- Two or more saved printers (Settings > Printers): the one the whole tab drives, remembered. -->
    <!-- Web access: which printer this computer uses is chosen in OrcaSlicer; the browser can sign out. -->
    <template v-if="remote" #actions>
      <Button size="small" severity="secondary" text :label="t('web.signOut')" data-test="web-sign-out" @click="signOut()" />
    </template>
    <template v-else-if="printerChoices.length > 1" #actions>
      <OuiPrinterSelect :model-value="activeId" :printers="printerChoices" size="small" :label="t('pd.printerLabel')" data-test="printer-pick" @update:model-value="usePrinter(String($event))" />
    </template>
  </OuiAppBar>

  <!-- One main landmark; each view inside it is the tab panel of its tab: page header, the page's messages, content. -->
  <main class="kc-main">
    <div v-show="s.tab === 'dash'" class="oui-page" role="tabpanel" aria-labelledby="oui-tab-dash" data-view="dash"><Dashboard /></div>
    <!-- The Printers tab asks the plugin only while it is open. -->
    <div v-if="printers.length > 1" v-show="s.tab === 'fleet'" class="oui-page" role="tabpanel" aria-labelledby="oui-tab-fleet" data-view="fleet"><FleetView /></div>
    <div v-show="s.tab === 'stock'" class="oui-page" role="tabpanel" aria-labelledby="oui-tab-stock" data-view="stock"><StockView /></div>
    <!-- Files is there while its tab is open: the printer is asked for its files when the tab is opened. -->
    <div v-show="s.tab === 'files'" class="oui-page kc-files" role="tabpanel" aria-labelledby="oui-tab-files" data-view="files"><FilesView v-if="s.tab === 'files'" /></div>
    <div v-if="!remote" v-show="s.tab === 'settings'" role="tabpanel" aria-labelledby="oui-tab-settings" data-view="settings">
      <div class="kc-msgs kc-msgs-settings" data-msgs="settings" />
      <SettingsView />
    </div>
  </main>

  <!-- What the whole page has to say, once: it sits under the page header of the tab that is open (its .kc-msgs). -->
  <Teleport defer :to="`[data-msgs='${s.tab}']`"><PageMessages /></Teleport>

  <ConfirmDialog />

  <!-- What commands answered, bottom-left; on Settings it sits above the save bar. -->
  <OuiToastHost :close-label="t('common.close')" :label="t('msg.toasts')" />

</template>
