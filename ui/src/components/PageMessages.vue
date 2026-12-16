<script setup lang="ts">
import { deviceTab, hostState, remote } from '../core/host';
import { computed } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import { OuiBanner, OuiIcon } from '@orca-plugins/ui-foundation/src/components';
import { dashboard, refresh, settings, play, shieldCheck, upload } from '@orca-plugins/ui-foundation/src/icons';
import { s, openSettings, tracker, hello, link, printerName, run, statusAge, busy, unconfirmedWhy, STALE_STATUS_S } from '../app/store';
import { t, fmt } from '../core/i18n';
import KcAlert from './KcAlert.vue';
import { cloudOnly } from '../core/logic';
import { current } from '../app/printers';
const reload = () => location.reload();   // web access: the server answers with its sign-in page

// What the whole page has to say, once, under the page header of the open tab: why the printer's controls are off.
// Controls that are off for one of these reasons point at it (#kc-why, or #kc-busy for what a connected printer refuses
// while it works) and say it in their own tooltip. What a working printer refuses is no banner on the Dashboard (the
// status card says it prints; a banner for the whole print only pushed the page down): there #kc-busy is hidden text.
// A command under way is its button's spinner and what it answered is a toast: neither moves the page.
// No certificate / no printer: the Dashboard shows the one task
// itself; the other tabs say what is missing here. Each is one line (KcAlert: Details opens the rest) and closes with
// one click; its key names the condition, so it stays closed while that lasts and comes back when it changes
// (another address, another error, another command).
const retryIn = computed(() => (s.retryAt ? Math.max(0, Math.ceil(s.retryAt - s.now / 1000)) : 0));
const where = computed(() => s.info?.address ?? '');
// A way to Settings, where the page has them: not over web access (they stay in OrcaSlicer), not on Settings itself.
const settingsLink = computed(() => !remote && s.tab !== 'settings');
// An Upload and Print from OrcaSlicer (upload bridge) never starts by itself: it waits here for Start.
const waitingPrint = computed(() => s.status?.bridge_pending ?? null);
function startWaiting(): void {
  const id = waitingPrint.value?.id;
  if (id) void run({ key: 'bridge-start', label: t('bridge.start'), cmd: 'bridge_start', args: { id }, okText: t('ok.print'), timeoutMs: 60000 });
}
function cancelWaiting(): void {
  const id = waitingPrint.value?.id;
  if (id) void run({ key: 'bridge-cancel', label: t('act.bridgeCancel'), cmd: 'bridge_cancel', args: { id }, okText: t('ok.bridgeCancel') });
}
// What a connected printer refuses while it works, for the tab that is open: the dashboard's controls (hidden text),
// or starting a print on Files (a banner: it explains the one primary button there). It is not one of the chained
// link banners below: its reasons are empty whenever one of those says more (offline, connecting, no status), and an
// old status must not hide it, as the controls it turns off point at it.
const busyWhy = computed(() => {
  const b = busy.value, st = s.status, cloud = st?.transport === 'cloud';
  // over Anycubic Cloud there are no moves (the moves widget is off, saying so) and heating waits for a print; what is off
  // until it is confirmed on a real printer says so first (Rinkhals gives heating and drying one reason: said once)
  const heat = b.heat && (unconfirmedWhy('heat') || t(cloud ? 'reason.cloudHeat' : 'reason.noHeat'));
  const dry = b.dry && unconfirmedWhy('dry');
  const own = cloud ? [b.feed && t('reason.noFeed'), b.move && t(cloudOnly(st) ? 'reason.cloud' : 'reason.noMove'), heat, dry] : [b.feed && t('reason.noFeed'), b.move && t('reason.noMove'), heat, dry !== heat && dry];
  const list = s.tab === 'dash' ? [...own, b.print && t('reason.noDeviceChange'),
    st?.state === 'printing' && st.preparing && !st.can.pause && fmt.pair(t('act.pause'), t('reason.preparing'))]
    : s.tab === 'files' ? [b.print && !needsLan.value && t('reason.noPrintNow')] : [];
  return list.filter((x): x is string => !!x);
});
/** Which of the chained link banners applies (one at a time). Each banner is bound to its own case with `show`, so closing
 * one holds while that case lasts and is forgotten when it clears: the same problem coming back later shows again. */
// The plugin's reason is a fragment ("printer not reachable at 192.0.2.10"): here it is the banner's sentence.
const offlineWhy = computed(() => { const e = s.offline || s.error; return e ? t('fmt.sentence', { text: e.charAt(0).toLocaleUpperCase() + e.slice(1) }) : ''; });
const busyText = computed(() => busyWhy.value.map(text => t('fmt.sentence', { text })).join(' '));
const top = computed(() => (link.value === 'noCertificate' ? 'cert' : link.value === 'noTarget' ? 'target' : link.value === 'offline' ? 'offline'
  : link.value === 'connecting' ? 'connecting' : link.value === 'connected' && !s.status?.connected ? 'noStatus'
  : s.status && statusAge.value > STALE_STATUS_S ? 'stale' : ''));
const model = computed(() => { const p = s.status?.connected ? s.status.profile : undefined; return p && (!p.known || !p.verified) ? p : null; });
// Over Anycubic Cloud: what this connection does, once, on the Dashboard (which leaves out the controls, moves and camera).
const onCloud = computed(() => s.status?.transport === 'cloud' && !!s.status?.connected);
// Through Rinkhals without LAN mode: everything works but starting a print (rinkhals.py), said on the Dashboard and Files.
const needsLan = computed(() => s.status?.transport === 'rinkhals' && !!s.status?.connected && !s.status?.lan_mode);
</script>

<template>
  <div class="kc-top">
    <div class="kc-live" role="status" aria-live="polite" data-test="target-banner">

      <!-- Keyed on the printer's state, not on its reasons: closed while printing, it stays closed for the session
           (keep) as the reasons change with the print's phases. -->
      <span v-if="s.tab === 'dash' && busyWhy.length" id="kc-busy" class="oui-sr" data-test="busy-why">{{ busyText }}</span>
      <KcAlert :show="s.tab === 'files' && busyWhy.length > 0" id="kc-busy" tone="info" :title="t(s.status?.state === 'printing' ? 'busy.printing' : 'busy.other')" data-test="busy-banner"
               keep :dismiss-key="`busy:${where}:${s.tab}:${s.status?.state}`">
        {{ busyText }}
      </KcAlert>

      <KcAlert :show="onCloud && s.tab === 'dash'" tone="info" :title="t('cloud.title') + (s.status?.rinkhals_host ? ' + Rinkhals' : '')" data-test="cloud-banner" :dismiss-key="`cloud:${where}${s.status?.rinkhals_host ? ':rinkhals' : ''}`">
        {{ s.status?.rinkhals_host ? t('cloud.rinkhals.body', { host: s.status.rinkhals_host }) : t('cloud.banner.body') }}
      </KcAlert>

      <KcAlert :show="needsLan && (s.tab === 'dash' || s.tab === 'files')" tone="info" :title="t('rinkhals.lan.title')" data-test="rinkhals-lan" :dismiss-key="`rinkhals-lan:${where}`">
        {{ t('rinkhals.lan.body') }}
      </KcAlert>

      <!-- A model never tried with Kobra Control (experimental), or one it has no profile for (read-only). -->
      <KcAlert :show="!!model" :tone="model?.known ? 'info' : 'warn'" data-test="model-banner"
                 :title="t(model?.known ? 'model.experimental.title' : 'model.unknown.title', { name: model?.name || '' })"
                 :dismiss-key="`model:${model?.mode_id}:${model?.known}`">
        {{ t(model?.known ? 'model.experimental.body' : 'model.unknown.body', { name: model?.name || '', code: model?.mode_id || '' }) }}
      </KcAlert>

      <!-- The Dashboard shows these tasks itself; hidden there, not cleared, so a closed one stays closed. -->
      <div v-show="s.tab !== 'dash'" style="display: contents">
      <KcAlert :show="top === 'cert'" id="kc-why" tone="warn" :title="t('fr.cert.title')"
                 dismiss-key="no-certificate">
        {{ t('banner.cert') }}
        <template #actions><Button size="small" severity="secondary" :label="t('banner.toDashboard')" @click="s.tab = 'dash'"><template #icon><OuiIcon :icon="dashboard" :size="14" /></template></Button></template>
      </KcAlert>

      <KcAlert :show="top === 'target'" id="kc-why" tone="warn" :title="t('fr.target.title')"
                 dismiss-key="no-target">
        {{ t('banner.target') }}
        <template v-if="settingsLink" #actions>
          <Button size="small" severity="secondary" :label="t('common.openSettings')" @click="openSettings('conn-h')"><template #icon><OuiIcon :icon="settings" :size="14" /></template></Button>
        </template>
      </KcAlert>
      </div>

      <!-- Switched off, asleep or out of reach: a state, said in one calm line (no alert to close, no countdown). The
           plugin keeps trying quietly and the line goes when the printer answers. -->
      <div v-if="top === 'offline' && s.quiet" class="kc-asleep" data-test="asleep">
        <p id="kc-why" class="oui-meta" :title="offlineWhy">
          {{ t('target.asleep', { printer: printerName }) }}
          <template v-if="s.lastSeen"> {{ t('target.lastSeen', { age: fmt.ago(s.lastSeen, s.now / 1000) }) }}</template>
        </p>
        <Button v-if="settingsLink" size="small" severity="secondary" text :label="t('banner.connSettings')" @click="openSettings(current?.cloud ? 'cloud-h' : 'conn-h')" />
        <Button size="small" severity="secondary" text :label="t('target.tryNow')" @click="hello(true)" />
      </div>

      <KcAlert :show="top === 'offline' && !s.quiet" id="kc-why" tone="error" :title="t('target.offline.title', { printer: printerName })"
                 :dismiss-key="`offline:${where}:${s.offline || s.error}`">
        {{ offlineWhy }}
        <span v-if="retryIn" data-test="retry-in">{{ t('target.retryIn', { n: retryIn }) }}</span>
        <template #actions>
          <Button v-if="settingsLink" size="small" severity="secondary" text :label="t('banner.connSettings')" @click="openSettings(current?.cloud ? 'cloud-h' : 'conn-h')" />
          <Button size="small" severity="secondary" :label="t('target.tryNow')" @click="hello(true)"><template #icon><OuiIcon :icon="refresh" :size="14" /></template></Button>
        </template>
      </KcAlert>

      <!-- Connecting is the app bar's chip and the Dashboard's one line: here only the words the controls point at. -->
      <span v-if="top === 'connecting'" id="kc-why" class="oui-sr">{{ t('target.connecting') }}</span>

      <span v-else-if="top === 'noStatus'" id="kc-why" class="oui-sr">{{ t('reason.waiting') }}</span>

      <!-- Keyed on the printer, not the status time: closed, it stays closed while the status stays stale. -->
      <KcAlert :show="top === 'stale'" tone="warn" :title="top === 'stale' ? t('target.stale', { age: fmt.ago(s.statusAt / 1000, s.now / 1000) }) : ''"
                 :dismiss-key="`stale:${where}`" />

      <OuiBanner v-if="waitingPrint" tone="info" :icon="upload" :title="t('bridge.pending.title')" data-test="bridge-pending">
        {{ t('bridge.pending.body', { name: waitingPrint.name }) }}
        <span v-if="!s.status?.can.print" id="kc-bridge-why" class="oui-meta">{{ t('bridge.pending.notIdle') }}</span>
        <template #actions>
          <Button size="small" severity="secondary" text :label="t('bridge.dontPrint')" :loading="tracker.isBusy('bridge-cancel')" data-test="bridge-cancel" @click="cancelWaiting" />
          <Button size="small" :label="t('bridge.start')" :disabled="!s.status?.can.print" :aria-describedby="s.status?.can.print ? undefined : 'kc-bridge-why'"
                  :loading="tracker.isBusy('bridge-start')" data-test="bridge-start" @click="startWaiting"><template #icon><OuiIcon :icon="play" :size="14" /></template></Button>
        </template>
      </OuiBanner>

      <!-- OrcaSlicer's Device tab (core/host.ts): the bridge refused the page (no key) or stopped answering, and once what
           works only in the Kobra Control tab. -->
      <KcAlert :show="deviceTab && !remote && hostState === 'refused'" tone="error" :title="t('devicetab.refused.title')" data-test="devicetab-refused"
               dismiss-key="devicetab-refused">{{ t('devicetab.refused.body') }}</KcAlert>
      <KcAlert :show="deviceTab && hostState === 'offline'" tone="error" :title="t('devicetab.offline')" data-test="devicetab-offline"
               dismiss-key="devicetab-offline" />
      <KcAlert :show="deviceTab && !remote && hostState === 'connected'" tone="info" :title="t('devicetab.note')" data-test="devicetab-note"
               keep dismiss-key="devicetab-note" />
      <!-- Web access (core/host.ts remote): the session ended (signed out elsewhere, a new token, OrcaSlicer restarted). -->
      <KcAlert :show="remote && hostState === 'refused'" tone="error" :title="t('web.signedOut.title')" data-test="web-signed-out"
               dismiss-key="web-signed-out">{{ t('web.signedOut.body') }}
        <template #actions><Button size="small" :label="t('web.signIn')" data-test="web-sign-in" @click="reload" /></template>
      </KcAlert>
      <KcAlert :show="remote && hostState === 'connected'" tone="info" :title="t('web.note')" data-test="web-note"
               keep dismiss-key="web-note" />

      <!-- Not part of the chain above: a changed printer certificate is shown on every tab until closed. -->
      <KcAlert :show="!!s.status?.tls?.changed_from" tone="warn" :icon="shieldCheck" :title="t('tls.changed.title')" data-test="tls-changed"
                 :dismiss-key="`tls-changed:${s.status?.tls?.fingerprint}`">
        {{ t('tls.changed.body', { printer: printerName }) }}
      </KcAlert>

    </div>

  </div>
</template>
