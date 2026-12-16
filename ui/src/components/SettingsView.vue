<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import InputText from '@orca-plugins/ui-foundation/src/ui/InputText.vue';
import Select from '@orca-plugins/ui-foundation/src/ui/Select.vue';
import ToggleSwitch from '@orca-plugins/ui-foundation/src/ui/ToggleSwitch.vue';
import { OuiDisclosure, OuiEmpty, OuiFormRow, OuiFormSection, OuiIcon, OuiSaveBar, OuiSettingsPages, OuiStatus, type OuiSettingsSection } from '@orca-plugins/ui-foundation/src/components';
import { camera, languages, link as linkIcon, play, printer, refresh, search, spoolman, terminal, upload, wrench, lock } from '@orca-plugins/ui-foundation/src/icons';
import BridgeSettings from './BridgeSettings.vue';
import WebAccessSettings from './WebAccessSettings.vue';
import CloudSettings from './CloudSettings.vue';
import CertFinder from './CertFinder.vue';
import Diagnostics from './Diagnostics.vue';
import PrintersSettings from './PrintersSettings.vue';
import Requirements from './Requirements.vue';
import { s, controlsOff, link, reported, stale, tracker, loadSpools, searchAgain, otherAgent, stockVisible, noFfmpeg, requirement } from '../app/store';
import { config, form, changed, dirty, saving, save, discard, spoolmanSet, fieldName, bad } from '../app/settings';
import type { RequirementId } from '../app/types';
import { t, fmt, langPref, setLangPref, autoLocale } from '../core/i18n';
import { LOCALES } from '../core/i18n-core';
import type { LangPref } from '../core/i18n-core';
import { boot } from '../core/boot';
import { fingerprintText } from '../core/logic';
import * as bridge from '../core/bridge';
import { deviceTab } from '../core/host';

// Settings in six pages, by what they are about: Connection (the printer's name and address, its certificate, Anycubic
// Cloud), Printers (the saved printers to switch between), Printing (print defaults, camera), Spoolman, the upload bridge, and General (requirements, language, version).
// One saving rule (app/settings.ts): a switch or a choice saves at once; what is typed waits for the save bar, which is
// only live while something typed is not saved.
// How often the page re-reads Spoolman (stored by the plugin as spoolman_refresh_s; 0 = off).
// Settings > General > Setup guide: the start wizard again. Opened, or said that it already is (a toast, no error tone).
const consoleOn = computed(() => !!config.value?.settings.console_enabled);
const setConsole = (on: boolean) => bridge.post({ type: 'save_settings', settings: { console_enabled: on } });
const opening = ref(false);
async function openGuide(): Promise<void> {
  opening.value = true;
  try {
    const r = await bridge.request({ type: 'open_wizard' });
    if (!r?.opened) tracker.notify('info', t('guide.alreadyOpen'));
  } catch (e) {
    tracker.notify('error', t('msg.plugin', { error: String((e as Error)?.message ?? e) }));
  } finally {
    opening.value = false;
  }
}
const EVERY = computed(() => [0, 10, 15, 30, 60, 120, 300].map(n => ({ value: n, label: n ? t('sm.everyOption', { n }) : t('sm.everyOff') })));

const cert = computed(() => s.certificate ?? config.value?.certificate ?? null);
const certText = computed(() => (!cert.value ? t('cert.unknown') : !cert.value.found ? t('cert.missing')
  : cert.value.source === 'saved' ? t('cert.saved') : t('cert.builtIn')));
// A successful hello alone says neither how the printer is reached nor whether it is still answering.
const connectedStatus = computed(() => link.value === 'connected' && s.status?.connected === true && reported.value ? s.status : null);
const route = computed(() => {
  const st = connectedStatus.value;
  if (!st || stale.value) return '';
  if (st.transport === 'cloud') return t('cloud.title') + (st.rinkhals_host ? ' + Rinkhals' : '');
  if (st.transport === 'rinkhals') return 'Rinkhals';
  return st.transport === undefined ? t('conn.help') : '';
});
// The address in use and how it was found; a blank "Printer address" means "find it by itself".
const inUse = computed(() => (s.info?.address ? t('conn.inUse', { address: s.info.address, how: t(`conn.source.${s.info.source || 'override'}`) }) : ''));
const smFrom = computed(() => (s.located?.spoolman_source === 'spooler' && !form.spoolman ? t('conn.smFromSpooler', { url: s.located.spoolman_url }) : ''));
const smInfo = computed(() => (!spoolmanSet.value ? t('sm.notConfigured') : s.spoolsError || (s.spoolsLoaded ? t('sm.count', { n: s.spools.length }) : t('sm.notLoaded'))));
const smWhy = computed(() => controlsOff.value || (spoolmanSet.value ? '' : t('sm.notConfigured')));
const spooler = computed(() => config.value?.spooler ?? null);
// What the camera or the connection need is missing (optional ones, the printer agents too, never warn).
const reqWarn = computed(() => s.copies.length > 0 || (!s.checking && (noFfmpeg.value || requirement('certificate')?.state === 'missing')));
const langOptions = computed(() => [
  { value: 'auto', label: t('lang.auto', { current: t(`lang.${autoLocale.value}`) }) },
  ...LOCALES.map(value => ({ value, label: t(`lang.${value}`) }))]);
const warn = (on: unknown) => (on ? { state: 'warn' as const } : {});
const sections = computed<OuiSettingsSection[]>(() => [
  { id: 'conn-h', label: t('conn.title'), icon: linkIcon, ...warn(cert.value && !cert.value.found) },
  { id: 'printers-h', label: t('printers.title'), icon: printer },
  { id: 'print-h', label: t('settings.printing'), icon: play, ...warn(s.camReason === 'no_ffmpeg' || noFfmpeg.value) },
  { id: 'sm-s-h', label: t('sm.title'), icon: spoolman },
  { id: 'bridge-h', label: t('bridge.title'), icon: upload, ...warn(config.value?.bridge?.enabled && !config.value.bridge.running) },
  { id: 'web-h', label: t('web.title'), icon: lock, ...warn(config.value?.web?.enabled && !config.value.web.running) },
  { id: 'needs-h', label: t('settings.general'), icon: wrench, ...warn(reqWarn.value) },
]);
// A "Settings" link elsewhere (openSettings(id)) opens the page its topic is on once Settings shows (some wait for the
// plugin's config), and brings the topic itself into view: a section inside a page keeps its own id.
const pages = ref<InstanceType<typeof OuiSettingsPages>>();
const certOpen = ref(false);
watch(() => [s.settingsPage, s.tab, !!config.value], () => {
  const id = s.settingsPage, at = id ? document.getElementById(id) : null;
  if (!id || s.tab !== 'settings' || !at) return;
  s.settingsPage = '';
  const page = sections.value.find(p => at.closest(`#${CSS.escape(p.id)}`))?.id ?? id;
  if (id === 'cert-h') certOpen.value = true;
  pages.value?.select(page);
  if (page !== id) void nextTick(() => requestAnimationFrame(() => at.scrollIntoView({ block: 'nearest' })));
}, { immediate: true, flush: 'post' });
// A missing certificate is the one thing to do on this page: its part starts open.
watch(() => cert.value?.found === false, missing => { if (missing) certOpen.value = true; }, { immediate: true });
// The save bar names what is not saved yet.
const changedText = computed(() => fmt.list(changed.value.map(fieldName)));
// Enter in a text field saves, as the form's own button did.
function onEnter(e: KeyboardEvent) { if (e.target instanceof HTMLInputElement && e.target.type !== 'checkbox') { e.preventDefault(); void save(); } }
</script>

<template>
  <div class="sv">
    <OuiSettingsPages ref="pages" :sections="sections" :nav-label="t('settings.nav')" :back-label="t('settings.back')" :error-label="t('settings.hasError')">
      <div id="conn-h" class="sv-page">
        <OuiFormSection :icon="linkIcon" tone="cobalt" :title="t('conn.title')" :description="route">
          <template v-if="connectedStatus" #status>
            <OuiStatus :state="stale ? 'stale' : 'ok'">{{ stale ? t('status.lastKnownShort') : t('conn.answering') }}</OuiStatus>
          </template>
          <OuiEmpty v-if="!config" compact state="loading" :title="t('settings.notLoaded')" />
          <form class="oui-formsection-rows" @submit.prevent="save" @keydown.enter="onEnter">
            <OuiFormRow :label="t('conn.name')" for="c-name" :hint="t('conn.nameHelp')"><InputText id="c-name" v-model="form.name" :invalid="bad('printer_name')" /></OuiFormRow>
            <OuiFormRow :label="t('conn.host')" for="c-host" :hint="t('conn.hostHelp')">
              <InputText id="c-host" v-model="form.host" :invalid="bad('host')" class="oui-mono" autocomplete="off" autocorrect="off" autocapitalize="off" :spellcheck="false" :placeholder="t('conn.hostPh')" />
            </OuiFormRow>
            <OuiFormRow :label="t('conn.inUseLabel')">
              <span v-if="inUse" class="oui-meta sv-inuse" data-test="in-use" role="status">{{ inUse }}</span><span v-else class="oui-muted">—</span>
              <Button size="small" severity="secondary" :label="t('settings.searchAgain')" :loading="tracker.isBusy('search')" :disabled="!!form.host"
                      data-test="search-again-settings" @click="searchAgain()"><template #icon><OuiIcon :icon="search" :size="14" /></template></Button>
            </OuiFormRow>
          </form>
          <p v-if="otherAgent" class="oui-meta sv-notes" data-test="other-agent">{{ t('agent.other', { agent: otherAgent }) }}</p>
          <!-- The certificate is built in: its part is closed unless it is missing. Find certificate is the one action
               that reads Anycubic Slicer Next, for a firmware that stops taking the built-in copy. -->
          <OuiDisclosure id="cert-h" v-model:open="certOpen" class="sv-adv" :title="t('cert.section')" data-test="cert-advanced">
            <template #meta><OuiStatus :state="!cert ? 'pending' : cert.found ? 'ok' : 'warn'" variant="plain" class="sv-cert-chip">
              <span data-test="cert-status" role="status">{{ certText }}</span></OuiStatus></template>
            <p class="oui-meta">{{ t('cert.why') }} {{ t('cert.advancedHelp') }}</p>
            <CertFinder id-prefix="set" />
            <template v-if="s.status?.tls">
              <p class="oui-meta oui-mono sv-fp" data-test="tls-fp">{{ t('tls.fingerprint', { fp: fingerprintText(s.status.tls.fingerprint) }) }}
                <template v-if="s.status.tls.changed_from"><br>{{ t('tls.previous', { fp: fingerprintText(s.status.tls.changed_from) }) }}</template></p>
              <p class="oui-meta">{{ t('tls.help') }}</p>
            </template>
          </OuiDisclosure>
        </OuiFormSection>

        <CloudSettings />
      </div>

      <PrintersSettings />

      <div id="print-h" class="sv-page">
        <OuiFormSection :icon="play" :title="t('printdef.title')" :description="t('printdef.help')">
          <OuiFormRow :label="t('files.autoLeveling')" for="c-level" :hint="t('printdef.levelingHint')"><ToggleSwitch v-model="form.leveling" input-id="c-level" data-test="def-leveling" /></OuiFormRow>
          <OuiFormRow :label="t('files.vibration')" for="c-vib" :hint="t('printdef.vibrationHint')"><ToggleSwitch v-model="form.vibration" input-id="c-vib" data-test="def-vibration" /></OuiFormRow>
          <OuiFormRow :label="t('files.flow')" for="c-flow" :hint="t('printdef.untestedHint')"><ToggleSwitch v-model="form.flow" input-id="c-flow" data-test="def-flow" /></OuiFormRow>
          <OuiFormRow :label="t('files.timelapse')" for="c-tl" :hint="t('printdef.untestedHint')"><ToggleSwitch v-model="form.timelapse" input-id="c-tl" data-test="def-timelapse" /></OuiFormRow>
          <OuiFormRow :label="t('printdef.dialog')" for="c-pd" :hint="t('printdef.dialogHint')"><ToggleSwitch v-model="form.printDialog" input-id="c-pd" data-test="def-dialog" /></OuiFormRow>
          <OuiFormRow :label="t('pd.remember')" for="c-pdr"><ToggleSwitch v-model="form.rememberOptions" input-id="c-pdr" data-test="def-remember" /></OuiFormRow>
        </OuiFormSection>

        <OuiFormSection id="cam-s-h" :icon="camera" tone="sky" :title="t('camset.title')">
          <template v-if="s.camReason === 'no_ffmpeg' || noFfmpeg" #status><OuiStatus state="warn">{{ t('camset.noFfmpeg') }}</OuiStatus></template>
          <OuiFormRow :label="t('camset.default')" for="c-cam"><ToggleSwitch v-model="form.camera" input-id="c-cam" data-test="cam-default" /></OuiFormRow>
          <OuiFormRow :label="t('camset.url')" for="c-cam-url" :hint="t('camset.urlHelp')">
            <InputText id="c-cam-url" v-model="form.cameraUrl" :invalid="bad('camera_url')" :disabled="deviceTab" :title="deviceTab ? t('devicetab.tabOnly') : undefined" class="oui-mono" autocomplete="off" autocorrect="off" autocapitalize="off" :spellcheck="false" :placeholder="t('camset.urlPh')" data-test="cam-url" @keydown.enter="onEnter" />
          </OuiFormRow>
          <OuiFormRow :label="t('camset.ffmpeg')" for="c-ffmpeg" :hint="t('camset.ffmpegHelp')">
            <InputText id="c-ffmpeg" v-model="form.ffmpeg" :invalid="bad('ffmpeg_path')" :disabled="deviceTab" :title="deviceTab ? t('devicetab.tabOnly') : undefined" class="oui-mono" autocomplete="off" autocorrect="off" autocapitalize="off" :spellcheck="false" :placeholder="t('camset.ffmpegPh')" @keydown.enter="onEnter" />
          </OuiFormRow>
        </OuiFormSection>
      </div>

      <OuiFormSection id="sm-s-h" :icon="spoolman" tone="magenta" :title="t('sm.title')" :description="t('sm.sectionHelp')">
        <OuiFormRow :label="t('conn.sm')" for="c-sm">
          <InputText id="c-sm" v-model="form.spoolman" :invalid="bad('spoolman_url')" class="oui-mono" autocomplete="off" autocorrect="off" autocapitalize="off" :spellcheck="false" :placeholder="t('conn.smPh')" aria-describedby="c-sm-help" @keydown.enter="onEnter" />
          <p id="c-sm-help" class="oui-meta sv-hint" data-test="sm-from">{{ smFrom || t('conn.smHelp') }}</p>
        </OuiFormRow>
        <OuiFormRow :label="t('sm.auto')" for="c-sm-auto"><ToggleSwitch v-model="form.spoolmanAuto" input-id="c-sm-auto" /></OuiFormRow>
        <OuiFormRow :label="t('sm.usage')" for="c-sm-usage"><ToggleSwitch v-model="form.usage" input-id="c-sm-usage" /></OuiFormRow>
        <OuiFormRow :label="t('sm.tagField')" for="c-sm-tag">
          <InputText id="c-sm-tag" v-model="form.tagField" :invalid="bad('spoolman_tag_field')" class="oui-mono" autocomplete="off" autocorrect="off" autocapitalize="off" :spellcheck="false" placeholder="kobra_tag" aria-describedby="c-sm-tag-help" data-test="sm-tag" @keydown.enter="onEnter" />
          <p id="c-sm-tag-help" class="oui-meta sv-hint">{{ t('sm.tagFieldHelp') }}</p>
        </OuiFormRow>
        <OuiFormRow :label="t('sm.every')" :hint="t('sm.everyHelp')">
          <Select :model-value="s.refreshS" :options="EVERY" option-label="label" option-value="value" :aria-label="t('sm.every')" data-test="sm-every"
                  @update:model-value="bridge.post({ type: 'spoolman_refresh', value: $event })" />
        </OuiFormRow>
        <OuiFormRow :label="t('sm.spools')">
          <span class="oui-muted" role="status">{{ smInfo }}</span>
          <Button severity="secondary" size="small" :label="t('sm.refresh')" :disabled="!!smWhy" :title="smWhy || undefined" :aria-describedby="controlsOff ? 'kc-why' : undefined"
                  :loading="tracker.isBusy('spools')" @click="loadSpools(false)"><template #icon><OuiIcon :icon="refresh" :size="14" /></template></Button>
        </OuiFormRow>
      </OuiFormSection>

      <BridgeSettings />

      <WebAccessSettings />

      <div id="needs-h" class="sv-page">
        <OuiFormSection :icon="wrench" tone="sky" :title="t('req.tab')">
          <Requirements :cert-text="certText" />
          <p v-if="spooler?.installed && !stockVisible" class="oui-meta kc-pad" data-test="spooler-no-stock">{{ t('spooler.noStock') }}</p>
        </OuiFormSection>

        <Diagnostics />

        <!-- The G-code console (gconsole.py): off by default; only the Kobra Control tab may turn it on (BROWSER_LOCKED). -->
        <OuiFormSection id="gconsole-h" :icon="terminal" tone="neutral" :title="t('gconsole.title')" :description="t('gconsole.help')">
          <OuiFormRow :label="t('gconsole.enable')" for="c-console" :hint="deviceTab ? `${t('gconsole.hint')} ${t('devicetab.tabOnly')}` : t('gconsole.hint')">
            <ToggleSwitch :model-value="consoleOn" input-id="c-console" :disabled="deviceTab" :title="deviceTab ? t('devicetab.tabOnly') : undefined" data-test="gconsole-enable" @update:model-value="setConsole" />
          </OuiFormRow>
        </OuiFormSection>

        <!-- The start wizard (ui-foundation wizard.py), in a window of OrcaSlicer's own: not in the Device tab's page. -->
        <OuiFormSection id="guide-h" :icon="play" tone="cobalt" :title="t('guide.title')" :description="t('guide.help')">
          <template #actions>
            <Button size="small" severity="secondary" :label="t('guide.open')" :disabled="deviceTab" :title="deviceTab ? t('devicetab.tabOnly') : undefined"
                    :loading="opening" data-test="open-wizard" @click="openGuide" />
          </template>
        </OuiFormSection>

        <OuiFormSection id="lang-h" :icon="languages" tone="neutral" :title="t('lang.title')">
          <OuiFormRow :label="t('lang.label')" :hint="t('lang.help')">
            <Select :model-value="langPref" :options="langOptions" option-label="label" option-value="value" :aria-label="t('lang.label')" data-test="lang"
                    @update:model-value="setLangPref($event as LangPref)" />
          </OuiFormRow>
          <template #footer><p class="oui-meta" data-test="version">{{ t('about.text', { version: config?.version || boot.version }) }}</p></template>
        </OuiFormSection>
      </div>

      <template #footer>
        <OuiSaveBar :dirty="dirty" :saving="saving" :changed="changedText" :invalid="!config"
                    :labels="{ unsaved: t('settings.unsaved'), discard: t('settings.discard'), save: t('settings.save'), saving: t('settings.saving') }"
                    @save="save" @discard="discard" />
      </template>
    </OuiSettingsPages>
  </div>
</template>

<style>
.sv-hint { flex: 1 0 100%; text-align: end; }
.sv-inuse { margin-inline-end: auto; }
/* A page of Settings: its sections one under the other; the pages' list shows one page at a time (hidden). */
.sv-page { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--oui-s3); }
.sv-page[hidden] { display: none; }
.sv-notes { padding: var(--oui-s2) var(--oui-s4) var(--oui-s3); }
.sv-fp { overflow-wrap: anywhere; }
.sv-adv { padding: var(--oui-s3) var(--oui-s4); border-top: 1px solid var(--oui-border); }
.sv-cert-chip { margin-inline-start: var(--oui-s2); font-weight: 400; }
</style>
