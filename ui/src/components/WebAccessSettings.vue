<script setup lang="ts">
import { deviceTab } from '../core/host';
import { computed, onBeforeUnmount, ref } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import InputNumber from '@orca-plugins/ui-foundation/src/ui/InputNumber.vue';
import InputText from '@orca-plugins/ui-foundation/src/ui/InputText.vue';
import Select from '@orca-plugins/ui-foundation/src/ui/Select.vue';
import ToggleSwitch from '@orca-plugins/ui-foundation/src/ui/ToggleSwitch.vue';
import { OuiFormRow, OuiFormSection, OuiIcon, OuiStatus } from '@orca-plugins/ui-foundation/src/components';
import { copy, lock, refresh } from '@orca-plugins/ui-foundation/src/icons';
import * as bridge from '../core/bridge';
import { ask } from '../core/dialog';
import { message } from '../core/tracker';
import { tracker } from '../app/store';
import { bad, config, form } from '../app/settings';
import { t } from '../core/i18n';

// Web access (src/kobracontrol/webaccess.py): this page in a browser on this computer, the LAN or a VPN, while OrcaSlicer
// runs. Off by default and on 127.0.0.1; another address is a choice made here, with its warning. The access token is
// made here and shown once (the plugin keeps only its digest); a new one signs every browser out.
const state = computed(() => config.value?.web ?? null);
const chip = computed(() => (!state.value?.enabled ? 'off' : state.value.running ? 'on' : 'error'));
const LOOPBACK = '127.0.0.1', ANY = '0.0.0.0';
const bindMode = computed({
  get: () => (form.webBind === LOOPBACK ? 'local' : form.webBind === ANY ? 'all' : 'one'),
  set: (mode: string) => { form.webBind = mode === 'local' ? LOOPBACK : mode === 'all' ? ANY : ''; },
});
const bindOptions = computed(() => [
  { value: 'local', label: t('web.bind.local') }, { value: 'all', label: t('web.bind.all') }, { value: 'one', label: t('web.bind.one') }]);
const exposed = computed(() => form.webBind.trim() !== LOOPBACK);
const address = computed(() => (state.value?.bind === ANY ? t('web.anyAddress', { port: state.value.port })
  : `http://${state.value?.bind ?? LOOPBACK}:${state.value?.port ?? form.webPort}`));
const token = ref('');
const tokenInput = ref<{ $el: HTMLInputElement } | null>(null);
const making = ref(false);
// Shown once, and not left on screen (a shared screen): gone after Copy, or after a minute, with a note saying so.
const TOKEN_SHOWN_MS = 60_000;
const gone = ref<'' | 'copied' | 'hidden'>('');
let hideTimer: ReturnType<typeof setTimeout> | undefined;
function hideToken(why: 'copied' | 'hidden'): void { clearTimeout(hideTimer); token.value = ''; gone.value = why; }
onBeforeUnmount(() => clearTimeout(hideTimer));

async function newToken(): Promise<void> {
  if (state.value?.has_token && !(await ask({ title: t('web.newToken.title'), text: t('web.newToken.text'), yes: t('web.newToken.yes'), no: t('common.cancel'), danger: true })))
    return;
  making.value = true;
  try {
    const r = await bridge.request({ type: 'web_new_token' });
    token.value = String(r?.token ?? '');
    gone.value = '';
    clearTimeout(hideTimer);
    if (token.value) hideTimer = setTimeout(() => hideToken('hidden'), TOKEN_SHOWN_MS);
  } catch (e) {
    tracker.notify('error', t('web.tokenFailed', { error: message(e) }));
  } finally {
    making.value = false;
  }
}

/** Copies the token; OrcaSlicer's web view may refuse the clipboard API, then the selected field still copies. */
async function copyToken(): Promise<void> {
  try {
    await navigator.clipboard.writeText(token.value);
  } catch {
    const input = tokenInput.value?.$el;
    input?.select();
    if (!input || !document.execCommand('copy')) { tracker.notify('error', t('bridge.copyFailed')); return; }
  }
  tracker.notify('success', t('web.tokenCopied'));
  hideToken('copied');
}
</script>

<template>
  <OuiFormSection id="web-h" :icon="lock" tone="cobalt" :title="t('web.title')" :description="t('web.help')">
    <template #status>
      <OuiStatus :state="chip === 'on' ? 'ok' : chip === 'error' ? 'warn' : 'idle'" data-test="web-chip">
        {{ chip === 'on' ? t('bridge.chip.on') : chip === 'error' ? t('bridge.chip.error') : t('bridge.chip.off') }}</OuiStatus>
    </template>
    <OuiFormRow :label="t('web.enable')" for="c-web" :hint="t('web.enableHint')">
      <ToggleSwitch v-model="form.web" input-id="c-web" :disabled="deviceTab" data-test="web-enable" />
    </OuiFormRow>
    <OuiFormRow :label="t('web.bind')" for="c-web-bind" :hint="t('web.bindHint')">
      <Select v-model="bindMode" input-id="c-web-bind" :options="bindOptions" option-label="label" option-value="value" size="small" :disabled="deviceTab" data-test="web-bind" />
    </OuiFormRow>
    <OuiFormRow v-if="bindMode === 'one'" :label="t('web.bindAddress')" for="c-web-addr" :hint="t('web.bindAddressHint')">
      <InputText id="c-web-addr" v-model="form.webBind" :invalid="bad('web_bind')" class="oui-mono" placeholder="100.64.0.1" autocomplete="off" :spellcheck="false" :disabled="deviceTab" data-test="web-bind-address" />
    </OuiFormRow>
    <p v-if="exposed" class="oui-meta kc-pad web-warn" role="note" data-test="web-warning">{{ t('web.warning') }}</p>
    <OuiFormRow :label="t('bridge.port')" for="c-web-port" :hint="t('bridge.portHint')">
      <InputNumber v-model="form.webPort" :invalid="bad('web_port')" input-id="c-web-port" :min="1024" :max="65535" :use-grouping="false" :allow-empty="false" size="small" :disabled="deviceTab" data-test="web-port" />
    </OuiFormRow>
    <OuiFormRow :label="t('web.hosts')" for="c-web-hosts" :hint="t('web.hostsHint')">
      <InputText id="c-web-hosts" v-model="form.webHosts" :invalid="bad('web_hosts')" class="oui-mono" placeholder="my-pc.tail1234.ts.net" autocomplete="off" :spellcheck="false" :disabled="deviceTab" data-test="web-hosts" />
    </OuiFormRow>
    <p v-if="deviceTab" class="oui-meta kc-pad">{{ t('devicetab.tabOnly') }}</p>
    <OuiFormRow :label="t('bridge.state')">
      <span role="status" data-test="web-state">{{ !state?.enabled ? t('bridge.off') : state.running ? t('web.running', { address })
        : t('bridge.error', { error: state.error }) }}</span>
    </OuiFormRow>
    <OuiFormRow :label="t('web.token')" for="c-web-token" :hint="token ? t('web.tokenOnce') : gone ? t(gone === 'copied' ? 'web.tokenGoneCopied' : 'web.tokenGone') : state?.has_token ? t('web.tokenSet') : t('web.tokenNone')">
      <div class="bs-key">
        <InputText v-if="token" id="c-web-token" ref="tokenInput" :model-value="token" readonly class="oui-mono" data-test="web-token" />
        <Button v-if="token" size="small" severity="secondary" :label="t('bridge.copy')" data-test="web-token-copy" @click="copyToken">
          <template #icon><OuiIcon :icon="copy" :size="14" /></template></Button>
        <Button size="small" severity="secondary" :text="!!state?.has_token" :label="state?.has_token ? t('web.newToken.button') : t('web.createToken')"
                :loading="making" :disabled="deviceTab" data-test="web-new-token" @click="newToken">
          <template #icon><OuiIcon :icon="refresh" :size="14" /></template></Button>
      </div>
    </OuiFormRow>
  </OuiFormSection>
</template>

<style>
.web-warn { color: var(--oui-warn, inherit); }
</style>
