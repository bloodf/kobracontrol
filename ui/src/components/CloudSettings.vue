<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import InputText from '@orca-plugins/ui-foundation/src/ui/InputText.vue';
import ToggleSwitch from '@orca-plugins/ui-foundation/src/ui/ToggleSwitch.vue';
import { OuiDetails, OuiDisclosure, OuiFormRow, OuiFormSection, OuiIcon, OuiStatus } from '@orca-plugins/ui-foundation/src/components';
import { external, plus, refresh, user } from '@orca-plugins/ui-foundation/src/icons';
import { s, run, tracker } from '../app/store';
import { config, form } from '../app/settings';
import { activeId, current, printers as saved, reloadPrinters, savePrinters, usePrinter } from '../app/printers';
import { MAX_PRINTERS, addPrinter } from '../core/printers';
import { fmt, t } from '../core/i18n';
import { deviceTab } from '../core/host';
import { ask } from '../core/dialog';

// Anycubic Cloud (src/kobracontrol/cloud.py): off by default. The switch is saved like every other setting; the
// account (sign-in, printers) is only asked for once the plugin has it on. Sign-in needs no other slicer: the plugin
// opens Anycubic's page in the system browser (cloud_open_sign_in; OrcaSlicer would load a link inside this page, where
// the sign-in's last address can't be seen), and the address it ends on is pasted here. What is pasted (that address or a
// token) is sent once and never kept or shown again.
// The account's printers are saved printers (Settings > Printers): the plugin adds each one once when it lists them,
// and the printer select at the top switches between them and the LAN ones alike.
// expired: the cloud ended the session and the stored sign-in could not renew it (signed_in is then false)
// expires: when the stored sign-in ends (epoch s, 0 unknown); nothing can extend it, the user signs in again
interface CloudState { enabled: boolean; signed_in: boolean; expired?: boolean; email: string; can_import?: boolean; slicer_log?: boolean;
  login_url?: string; expires?: number; account_revision?: string }
interface CloudPrinter { id: string; name: string; model: string; online: boolean; printing: boolean }

const enabled = computed(() => config.value?.settings.cloud_enabled === true);
const state = ref<CloudState | null>(null);
const printers = ref<CloudPrinter[] | null>(null);
const session = ref(0);
const stateKey = computed(() => 'cloud-state-' + session.value);
const listKey = computed(() => 'cloud-printers-' + session.value);
const reading = computed(() => tracker.isBusy(stateKey.value) || tracker.isBusy(listKey.value));
const stateFailed = ref(false);
const browserFailed = ref(false);   // OrcaSlicer did not start the browser: the address is offered to copy
const failed = ref(false);   // the last read of the printers failed (the toast says why): not "Loading" forever
const token = ref('');
const on = computed(() => form.cloud && enabled.value);
const SOON = 14 * 86400;   // s before the sign-in ends when the page asks for a new one
const ended = computed(() => !!state.value?.expires && state.value.expires <= s.now / 1000);
const endsSoon = computed(() => !!state.value?.signed_in && !!state.value.expires && state.value.expires - s.now / 1000 < SOON);
const loginUrl = computed(() => {
  const url = state.value?.login_url;
  return typeof url === 'string' && url.startsWith('https://uc.makeronline.com/login/oauth/authorize?') ? url : '';
});
const chip = computed(() => (!enabled.value || !state.value ? 'idle' : state.value.signed_in && !ended.value ? 'ok' : 'warn'));
const chipText = computed(() => t(!enabled.value ? 'cloud.chip.off' : !state.value ? 'req.state.unknown'
  : state.value.signed_in ? ended.value ? 'cloud.again' : 'cloud.chip.on'
  : state.value?.expired ? 'cloud.chip.expired' : 'cloud.chip.signedOut'));
/** The saved printer of an account printer; none when the user removed it from Settings > Printers. */
const savedOf = (id: string) => saved.value.find(p => p.cloud === id);

function clearAccount(): void {
  session.value++;
  state.value = null;
  printers.value = null;
  stateFailed.value = browserFailed.value = false;
  failed.value = false;
  token.value = '';
}
function displayState(next: CloudState, priorUrl: string | undefined): boolean {
  const prev = state.value;
  const changed = !prev || prev.signed_in !== next.signed_in || prev.email !== next.email
    || (!!prev.account_revision && prev.account_revision !== next.account_revision);
  if (changed) clearAccount();
  else if (prev.login_url !== priorUrl) next.login_url = prev.login_url;   // the opener answered during this read
  else if (prev.login_url !== next.login_url) browserFailed.value = false;
  state.value = next;
  stateFailed.value = false;
  return changed;
}
let stateRead = 0;
async function loadPrinters(): Promise<CloudPrinter[] | null> {
  const current = session.value, priorUrl = state.value?.login_url;
  if (tracker.isBusy(listKey.value)) return null;
  failed.value = false;
  const r = await run({ key: listKey.value, label: t('cloud.act.printers'), cmd: 'cloud_printers', args: { with_state: true }, timeoutMs: 30000 });
  if (current !== session.value || !enabled.value) return null;
  const snapshot = r.ok && r.result;
  // Older hosts returned a plain list. Never accept one in place of an account-bound result.
  const legacy = Array.isArray(snapshot) && !state.value?.account_revision;
  if (!legacy && (!snapshot?.state?.signed_in || !snapshot.state.account_revision || !Array.isArray(snapshot.printers))) {
    printers.value = null;
    failed.value = true;
    void refreshState();   // a session that could not be renewed shows as expired
    return null;
  }
  if (!legacy) {
    stateRead++;   // a state read begun before this snapshot cannot overwrite its account
    displayState(snapshot.state, priorUrl);
  }
  printers.value = legacy ? snapshot : snapshot.printers;
  void reloadPrinters();   // the plugin saved the account's new printers while listing them
  return printers.value;
}
async function refreshState(reload = false, keepResult = false): Promise<void> {
  if (!enabled.value || tracker.isBusy(stateKey.value)) return;
  const current = session.value, read = ++stateRead, priorUrl = state.value?.login_url;
  if (reload) printers.value = null;
  stateFailed.value = false;
  const r = await run({ key: stateKey.value, label: t('cloud.title'), cmd: 'cloud_state', args: { with_revision: true }, quiet: true });
  if (current !== session.value || read !== stateRead || !enabled.value) return;
  if (!r.ok || !r.result?.enabled) {
    if (!keepResult) clearAccount();
    stateFailed.value = true;
    return;
  }
  const changed = displayState(r.result, priorUrl);
  if ((changed || reload) && r.result.signed_in) void loadPrinters();
}
watch(enabled, now => { clearAccount(); if (now) void refreshState(); }, { immediate: true });
// The page stays mounted: the session may have ended (or been renewed) since it was read. Read again when Settings
// open, and when the printer's reason changes (an ended session is said there first).
watch(() => [s.tab === 'settings', s.offline] as const, ([open], before) => {
  if (open && enabled.value && (!before?.[0] || s.offline !== before[1])) void refreshState(!before?.[0]);
});
const full = computed(() => saved.value.length >= MAX_PRINTERS);

function reconcile(current: number): void {
  if (current !== session.value || !enabled.value) return;
  clearAccount();
  void refreshState();
}
async function signIn(importLog = false): Promise<void> {
  const current = session.value;
  const value = token.value.trim();
  token.value = '';   // never shown again, also when the sign-in fails
  if (!importLog && !value) return;
  const r = await run({ key: 'cloud-sign-in', label: t('cloud.act.signIn'), cmd: importLog ? 'cloud_find' : 'cloud_sign_in',
    args: importLog ? {} : { token: value }, timeoutMs: 60000, onLateSuccess: () => reconcile(current) });
  if (current !== session.value) return;
  if (!r.ok) { if (r.reason === 'error') void refreshState(false, true); return; }
  const email = r.result?.email ?? '';
  clearAccount();
  state.value = { enabled: true, signed_in: true, email };
  tracker.notify('success', t('cloud.signedInOk', { email }));
  void refreshState(false, true);   // keep the acknowledged sign-in if this read fails
  void loadPrinters();
}
async function openSignIn(): Promise<void> {
  const current = session.value;
  const r = await run({ key: 'cloud-open', label: t('cloud.browser'), cmd: 'cloud_open_sign_in', timeoutMs: 15000 });
  if (current !== session.value || !state.value) return;
  if (r.ok) state.value.login_url = r.result?.url;
  browserFailed.value = !r.ok || r.result?.opened !== true;
}
async function signOut(): Promise<void> {
  const current = session.value;
  // KBR-029: every cloud printer drops and signing in again needs the browser
  if (!await ask({ title: t('confirm.cloudSignOut.title'), text: t('confirm.cloudSignOut.text'), yes: t('cloud.signOut'), no: t('common.cancel'), danger: true })) return;
  if (current !== session.value) return;
  const r = await run({ key: 'cloud-sign-out', label: t('cloud.act.signOut'), cmd: 'cloud_sign_out', okText: t('cloud.signedOutOk'),
    onLateSuccess: () => reconcile(current) });
  if (current !== session.value) return;
  if (!r.ok) { void refreshState(); return; }
  const can_import = state.value?.can_import;
  clearAccount();
  state.value = { enabled: true, signed_in: false, email: '', can_import };
  void refreshState(false, true);
}
/** Recheck membership before Use or Add. A different account can have the same email or printer ID. */
async function selectPrinter(p: CloudPrinter): Promise<void> {
  const revision = state.value?.account_revision;
  if (revision) {
    const rows = await loadPrinters();
    if (!rows) return;
    const found = rows.find(row => row.id === p.id);
    if (!found || state.value?.account_revision !== revision) {
      tracker.notify('info', t('cloud.changed'));
      return;
    }
    p = found;
  }
  const existing = savedOf(p.id);
  if (existing) {
    if (!await usePrinter(existing.id, revision)) void refreshState(true);
  } else if (!full.value) {
    const { list } = addPrinter(saved.value, { name: p.name || p.model || t('app.printer'), host: '', cloud: p.id }, current.value);
    const added = list.find(x => x.cloud === p.id);
    if (added && !await savePrinters(list, added.id, t('ok.settings'), revision)) void refreshState(true);
  }
}
</script>

<template>
  <OuiFormSection id="cloud-h" :icon="external" tone="teal" :title="t('cloud.title')" :description="t('cloud.help')">
    <template #status><OuiStatus :state="chip" data-test="cloud-chip">{{ chipText }}</OuiStatus></template>
    <OuiDisclosure class="cs-more" :title="t('cloud.more')" data-test="cloud-more">
      <p class="oui-meta">{{ t('cloud.moreText') }}</p>
    </OuiDisclosure>
    <OuiFormRow :label="t('cloud.enable')" for="c-cloud" :hint="t('cloud.enableHint')">
      <!-- the Device tab may turn it off, never on: OrcaSlicer asks about Anycubic's hosts in the Kobra Control tab -->
      <ToggleSwitch v-model="form.cloud" input-id="c-cloud" :disabled="deviceTab && !config?.settings.cloud_enabled"
                    :title="deviceTab && !config?.settings.cloud_enabled ? t('devicetab.tabOnly') : undefined" data-test="cloud-enable" />
    </OuiFormRow>

    <template v-if="on">
      <OuiFormRow v-if="!state || stateFailed" :label="t('cloud.account')">
        <span class="oui-muted" role="status">{{ t(stateFailed ? 'cloud.stateFailed' : 'cloud.checking') }}</span>
        <Button v-if="stateFailed" size="small" severity="secondary" :label="t('common.retry')" data-test="cloud-state-retry"
                @click="refreshState(true)" />
      </OuiFormRow>
      <OuiFormRow v-if="state?.signed_in" :label="t('cloud.account')">
        <span role="status" data-test="cloud-email">{{ t(ended ? 'cloud.session' : 'cloud.signedIn', { email: state.email }) }}</span>
        <Button size="small" severity="secondary" :label="t('cloud.signOut')" :loading="tracker.isBusy('cloud-sign-out')" data-test="cloud-sign-out" @click="signOut" />
        <p v-if="state.expires" class="oui-meta cs-full" :class="{ 'cs-warn': endsSoon }" data-test="cloud-expires">
          {{ t(ended ? 'cloud.ended' : endsSoon ? 'cloud.endsSoon' : 'cloud.until', { date: fmt.date(state.expires) }) }}</p>
      </OuiFormRow>
      <OuiFormRow v-if="state && (!state.signed_in || endsSoon)" :label="state?.signed_in ? t('cloud.again') : t('cloud.account')" stacked>
        <div class="oui-stack cs-grow" data-test="cloud-sign-in">
          <div>
            <Button :label="t('cloud.browser')" :loading="tracker.isBusy('cloud-open')" aria-describedby="c-cloud-browser-hint" data-test="cloud-browser"
                    @click="openSignIn"><template #icon><OuiIcon :icon="external" :size="14" /></template></Button>
            <p id="c-cloud-browser-hint" class="oui-meta cs-hint">{{ t('cloud.browserHint') }}</p>
            <OuiDetails v-if="loginUrl" :key="String(browserFailed)" :open="browserFailed" :label="t(browserFailed ? 'cloud.noBrowser' : 'cloud.copyLink')" :text="loginUrl"
                        :copy-label="t('cloud.copy')" :copied-label="t('cloud.copied')" data-test="cloud-link" />
          </div>
          <form class="cs-row" @submit.prevent="signIn()">
            <InputText v-model="token" type="password" autocomplete="off" spellcheck="false" class="oui-mono cs-grow" :aria-label="t('cloud.address')"
                       placeholder="https://login/?code=…" aria-describedby="c-cloud-browser-hint c-cloud-token-hint" data-test="cloud-token" />
            <Button type="submit" size="small" :label="t('cloud.signIn')" :disabled="!token.trim()" :loading="tracker.isBusy('cloud-sign-in')" data-test="cloud-token-sign-in" />
          </form>
          <p id="c-cloud-token-hint" class="oui-meta">{{ t('cloud.tokenHint') }}</p>
          <OuiDisclosure v-if="state.can_import || state.slicer_log" :title="t('cloud.other')" data-test="cloud-other">
            <Button severity="secondary" size="small" :label="t('cloud.find')" :loading="tracker.isBusy('cloud-sign-in')" aria-describedby="c-cloud-find-hint"
                    data-test="cloud-find" @click="signIn(true)"><template #icon><OuiIcon :icon="user" :size="14" /></template></Button>
            <p id="c-cloud-find-hint" class="oui-meta cs-hint">{{ t('cloud.findHint') }}</p>
          </OuiDisclosure>
        </div>
      </OuiFormRow>

      <OuiFormRow v-if="state?.signed_in" :label="t('cloud.printers')" stacked>
        <div class="oui-stack cs-grow">
          <div class="cs-row">
            <span class="oui-meta cs-grow" role="status">{{ printers === null ? t(failed ? 'cloud.failed' : 'cloud.loading') : !printers.length ? t('cloud.none') : '' }}</span>
            <Button size="small" severity="secondary" text :label="t('cloud.refresh')" :loading="reading" data-test="cloud-refresh" @click="refreshState(true)">
              <template #icon><OuiIcon :icon="refresh" :size="14" /></template></Button>
          </div>
          <ul v-if="printers?.length" class="cs-list" role="list" data-test="cloud-printers">
            <li v-for="p in printers" :key="p.id" class="cs-printer" :data-printer="p.id">
              <span class="cs-grow"><strong>{{ p.name || p.id }}</strong><span class="oui-meta"> · {{ p.model }}</span></span>
              <OuiStatus :state="p.online ? 'ok' : 'offline'" variant="plain">{{ t(p.online ? 'cloud.online' : 'cloud.offline') }}</OuiStatus>
              <OuiStatus v-if="p.printing" state="busy" variant="plain">{{ t('cloud.printing') }}</OuiStatus>
              <OuiStatus v-if="savedOf(p.id)?.id === activeId" state="ok" data-test="cloud-in-use">{{ t('cloud.inUse') }}</OuiStatus>
              <Button v-else-if="savedOf(p.id)" size="small" severity="secondary" :label="t('cloud.use')" :disabled="reading" data-test="cloud-use" @click="selectPrinter(p)" />
              <Button v-else size="small" severity="secondary" :label="t('printers.add')" :disabled="full || reading" data-test="cloud-add" @click="selectPrinter(p)">
                <template #icon><OuiIcon :icon="plus" :size="14" /></template></Button>
            </li>
          </ul>
          <p class="oui-meta">{{ t('cloud.note') }}</p>
        </div>
      </OuiFormRow>
    </template>
  </OuiFormSection>
</template>

<style>
/* Keep long account addresses, printer names and translated actions inside a narrow dock. */
#cloud-h { overflow-wrap: anywhere; }
#cloud-h .oui-btn { max-width: 100%; white-space: normal; }
.cs-more { padding: var(--oui-s2) var(--oui-s4) var(--oui-s3); }
.cs-grow { flex: 1 1 12rem; min-width: 0; }
.cs-row { display: flex; flex-wrap: wrap; gap: var(--oui-s2); align-items: center; }
.cs-hint { margin-top: var(--oui-s1); }
.cs-full { flex-basis: 100%; margin: 0; }
.cs-warn { color: var(--oui-warning); }
.cs-list { display: grid; grid-template-columns: minmax(0, 1fr); margin: 0; padding: 0; list-style: none; border: 1px solid var(--oui-border); border-radius: var(--oui-radius); }
.cs-printer { display: flex; flex-wrap: wrap; align-items: center; gap: var(--oui-s2) var(--oui-s3); padding: var(--oui-s2) var(--oui-s3); min-height: 44px; }
.cs-printer + .cs-printer { border-top: 1px solid var(--oui-border); }
</style>
