<script setup lang="ts">
import { deviceTab } from '../core/host';
import { computed, ref, watch } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import { OuiIcon, OuiRequirementList, OuiStatus, type OuiState } from '@orca-plugins/ui-foundation/src/components';
import { link as linkIcon, shieldCheck } from '@orca-plugins/ui-foundation/src/icons';
import { s, run, tracker, controlsOff, checkRequirements, loadSpools, openLink, openSettings, pagePlays, requirement } from '../app/store';
import { config, spoolmanSet } from '../app/settings';
import { activeId, current } from '../app/printers';
import * as bridge from '../core/bridge';
import type { MessageKey } from '../core/messages';
import type { RequirementId } from '../app/types';
import { t, tMaybe } from '../core/i18n';

// Settings > Requirements: one list of everything Kobra Control depends on, in one vocabulary (OK, Needs attention,
// Optional), with one Check again for all of it. Two sources feed a row: what the plugin finds on this computer by
// itself (the `requirements` message: src/kobracontrol/requirements.py) and, once Check again was pressed, a read-only
// pass over every connection and permission (src/kobracontrol/checkup.py: the printer over the LAN, its login, the
// certificate, OrcaSlicer's printer agents, Spoolman, Anycubic Cloud). The pass's answer wins where both speak. Each row
// that needs attention says what to do, and where OrcaSlicer can ask for a missing permission, Allow shows its dialog now.
export interface Check { id: string; state: 'pass' | 'fail' | 'off'; reason: string; detail: string; action: '' | 'allow_printer' | 'allow_spoolman' }
defineProps<{ /** What "Certificate" reads when it is there (built in, or copied). */ certText: string }>();

const results = ref<Check[] | null>(null);
const error = ref('');
const allowing = ref('');
const checking = computed(() => tracker.isBusy('checkup'));

// A reconnect can reuse the same address and generation. An offline printer can also recover without a new hello.
// Retire only the manual pass, including any outstanding reply or permission dialog. Local requirements stay.
let revision = 0;
function clearCheck(): void {
  revision++;
  results.value = null;
  error.value = '';
  allowing.value = '';
}
// Config can select another printer before its hello. A name edit alone keeps the same target.
watch([activeId, () => current.value.host, () => current.value.cloud, () => s.epoch, () => s.info?.generation,
  () => s.status?.transport, () => !!s.offline || s.status?.connected === false], clearCheck, { flush: 'sync' });

async function checkAll(): Promise<void> {
  if (checking.value) return;
  clearCheck();
  const mine = revision;
  checkRequirements();   // first: the plugin notes whether OrcaSlicer runs its printer agent, the pass reads it
  if (spoolmanSet.value && !controlsOff.value) void loadSpools(false);
  const r = await run({ key: 'checkup', label: t('req.check'), cmd: 'checkup', timeoutMs: 90_000, quiet: true });
  if (mine !== revision) return;
  if (r.ok) results.value = validChecks(r.result) ? r.result : null;
  else if (r.reason === 'error') error.value = r.error ?? '';
}
async function allow(c: Check): Promise<void> {
  const mine = revision;
  allowing.value = c.id;
  try {
    const r = await bridge.request({ type: 'allow_now', what: c.action === 'allow_printer' ? 'printer' : 'spoolman' }, 0);   // OrcaSlicer's dialog
    if (mine !== revision) return;
    if (r?.allowed) await checkAll();
    else tracker.notify('error', t('check.notAllowed'));
  } catch (e) {
    if (mine === revision) tracker.notify('error', t('msg.plugin', { error: String((e as Error)?.message ?? e) }));
  } finally {
    if (mine === revision) allowing.value = '';
  }
}

type State = 'ok' | 'attention' | 'optional' | 'unknown' | 'checking';
const CHIP: Record<State, OuiState> = { ok: 'ok', attention: 'warn', optional: 'idle', unknown: 'idle', checking: 'busy' };
const LABEL: Record<State, MessageKey> = { ok: 'req.state.ok', attention: 'req.state.attention', optional: 'req.state.optional', unknown: 'req.state.unknown', checking: 'req.checking' };
// What the plugin looks for on this computer: what it is for, how to get it. A name without a dot is a product's.
interface Need { name: string | MessageKey; why: MessageKey; how: MessageKey[]; url?: string; label?: string; fileCheck?: boolean }
const NEEDS: Record<RequirementId, Need> = {
  certificate: { name: 'req.cert.name', why: 'req.cert.why', how: ['req.cert.install'] },
  ffmpeg: { name: 'ffmpeg', why: 'req.ffmpeg.why', fileCheck: true,
    how: ['req.ffmpeg.mac', 'req.ffmpeg.win', 'req.ffmpeg.linux', 'req.ffmpeg.path'], url: 'https://ffmpeg.org/download.html', label: 'ffmpeg.org' },
  anycubic_slicer: { name: 'Anycubic Slicer Next', why: 'req.slicer.why', fileCheck: true,
    how: ['req.slicer.mac', 'req.slicer.win', 'req.slicer.linux'], url: 'https://www.anycubic.com/pages/anycubic-slicer', label: 'anycubic.com' },
  printer_agents: { name: 'req.agents.name', why: 'req.agents.why', how: ['req.agents.step1', 'req.agents.step2', 'req.agents.note'] },
  spoolman: { name: 'Spoolman', why: 'req.spoolman.why', how: ['req.spoolman.how'], url: 'https://github.com/Donkie/Spoolman', label: 'Spoolman' },
  spooler: { name: 'spooler.title', why: 'req.spooler.why', how: ['spooler.suggest'] },
};
// Rows only the pass knows: their names, and the Settings page that fixes each.
const CHECK_NAME: Record<string, string | MessageKey> = { printer: 'check.name.printer', login: 'check.name.login', cloud: 'Anycubic Cloud' };
const PAGE: Record<string, string> = { printer: 'conn-h', login: 'cert-h', certificate: 'cert-h', spoolman: 'sm-s-h', cloud: 'cloud-h' };
const CHECK_IDS = ['printer', 'login', 'certificate', 'printer_agents', 'spoolman', 'cloud'];
const ORDER = [...CHECK_IDS, 'ffmpeg', 'anycubic_slicer', 'spooler'];
// A missing or duplicate id could hide a failure when the list takes the first match for each row.
function validChecks(value: unknown): value is Check[] {
  if (!Array.isArray(value) || !value.length) return false;
  const remaining = new Set(CHECK_IDS);
  for (const c of value) {
    if (!c || !remaining.delete(c.id) || !['pass', 'fail', 'off'].includes(c.state)) return false;
    if (typeof c.reason !== 'string' || typeof c.detail !== 'string' || (c.state === 'pass' && c.reason)) return false;
    if (c.action === '') continue;
    if (c.state !== 'fail' || c.reason !== 'denied' || !['printer', 'spoolman'].includes(c.id) || c.action !== `allow_${c.id}`) return false;
  }
  return true;
}
const key = (k: string) => k as MessageKey;
const text = (k: string | MessageKey) => (k.includes('.') ? t(key(k)) : k);   // a product name is the same in every language
/** Missing, and nothing stops working: ffmpeg only where the page plays the camera itself; the printer agents only add
    OrcaSlicer's own Print dialog and Device tab. */
const optional = (id: RequirementId) => id === 'anycubic_slicer' || id === 'printer_agents' || id === 'spoolman' || id === 'spooler' || (id === 'ffmpeg' && pagePlays.value);
const smDetail = computed(() => [requirement('spoolman')?.details, s.spoolsError || (s.spoolsLoaded ? t('sm.count', { n: s.spools.length }) : '')].filter(Boolean).join(' · '));

interface Row { id: string; name: string; why: string; state: State; detail: string; fix: string; url?: string; urlLabel?: string; check: Check | null }
// Each other installed copy first: OrcaSlicer runs only one, maybe an old one (src/kobracontrol/copies.py).
const copyRows = computed<Row[]>(() => s.copies.map((c, i) => ({ id: `copy-${i}`, name: t('req.copies.name'), why: t('req.copies.why'), state: 'attention',
  detail: '', fix: `${t('req.copies.at', { path: c.path, version: c.version || t('req.copies.unknown') })} ${t('req.copies.how')}`, check: null })));
const rows = computed<Row[]>(() => [...copyRows.value, ...ORDER.flatMap((id): Row[] => {
  const check = results.value?.find(c => c.id === id) ?? null;
  const req = requirement(id as RequirementId), need = req ? NEEDS[req.id] : null;
  if (!check && !req) return [];
  // "unknown" is what the plugin could not look at (not yet, or OrcaSlicer refused the read): no warning, no spinner.
  const state: State = (checking.value && !need?.fileCheck) || (s.checking && !!need?.fileCheck) ? 'checking'
    : id === 'ffmpeg' && s.camReason === 'no_flv' ? 'attention'
      : check ? (check.state === 'pass' ? 'ok' : check.state === 'off' ? 'optional' : 'attention')
    : req!.state === 'ok' ? 'ok' : req!.state === 'unknown' ? 'unknown' : optional(req!.id) ? 'optional' : 'attention';
  const found = !req || req.state !== 'ok' ? '' : req.id === 'certificate' ? '' : req.id === 'spooler' ? [t('spooler.installed'), s.stock?.spooler?.version].filter(Boolean).join(' · ')
    : req.id === 'spoolman' ? smDetail.value : req.details;
  const detail = state !== 'ok' ? '' : id === 'certificate' ? '' : check?.id === 'cloud' ? t('check.cloudPrinters', { n: check.detail }) : found || check?.detail || '';
  const fix = state === 'ok' || state === 'checking' || state === 'unknown' ? '' : id === 'ffmpeg' && s.camReason === 'no_flv' ? t('cam.reason.no_flv')
    : check && check.state !== 'pass' ? tMaybe(`check.fix.${check.id}.${check.reason}`, t(key(`check.fix.${check.id}.error`)))
    : need ? need.how.map(k => t(k)).join(' · ') : '';
  const url = state === 'ok' || state === 'checking' || state === 'unknown' || !need ? undefined : req!.id === 'spooler' ? config.value?.spooler?.url : need.url;
  const why = need ? t(need.why) + (id === 'ffmpeg' ? ' ' + t('req.ffmpeg.scope') : '') : '';
  return [{ id, name: text(need?.name ?? CHECK_NAME[id] ?? id), why, state, detail, fix, url, urlLabel: need?.label, check }];
})]);
const summary = computed(() => {
  if (checking.value || s.checking || !results.value?.some(c => c.state !== 'off')) return '';
  const attention = rows.value.filter(r => r.state === 'attention').length;
  return attention ? t('check.someFail', { n: attention }) : t('check.allPass');
});
</script>

<template>
  <div class="rq" data-test="requirements">
    <p class="oui-meta">{{ t('req.help') }}</p>
    <p v-if="error" class="oui-meta rq-error" role="alert">{{ t('check.failed', { error }) }}</p>
    <!-- always there, filled when a check is in: a live region added already filled is often not read out -->
    <p class="rq-sum" role="status" data-test="check-summary">{{ summary }}</p>
    <!-- One list with one Check again under it (OuiRequirementList); the rows are the plugin's own: they carry Allow and
         Open settings, which an OuiRequirement row has no room for. -->
    <OuiRequirementList :check-label="t('req.check')" :checking="checking || s.checking" class="rq-list" aria-live="polite" @check="checkAll">
      <p v-if="!rows.length && !error" class="oui-meta rq-wait">{{ checking || s.checking ? t('req.checking') : t('req.state.unknown') }}</p>
      <div v-for="r in rows" :key="r.id" class="rq-row" :data-need="r.id" :data-state="r.state">
        <OuiStatus :state="CHIP[r.state]" variant="plain">{{ t(LABEL[r.state]) }}</OuiStatus>
        <div class="rq-body">
          <p><strong>{{ r.name }}</strong><span v-if="r.id === 'certificate' && r.state === 'ok'" class="oui-meta" data-test="req-detail"> · {{ certText }}</span><span
            v-else-if="r.detail" class="oui-meta rq-detail" data-test="req-detail"> · {{ r.detail }}</span></p>
          <p v-if="r.why" class="oui-meta">{{ r.why }}</p>
          <p v-if="r.fix || r.url" class="rq-fix" data-test="check-fix">{{ r.fix }}
            <!-- a button, not a link: a middle click or "Open link" would load the site inside OrcaSlicer's tab -->
            <Button v-if="r.url" text size="small" class="rq-link" :label="r.urlLabel ?? r.name" data-test="check-link" @click="openLink(r.url)">
              <template #icon><OuiIcon :icon="linkIcon" :size="13" /></template></Button></p>
        </div>
        <div class="rq-actions">
          <span v-if="r.check?.action && deviceTab" class="oui-meta" data-test="check-tab-only">{{ t('devicetab.tabOnly') }}</span>
          <Button v-else-if="r.check?.action" size="small" :label="t('check.allow')" :loading="allowing === r.id" data-test="check-allow" @click="allow(r.check)">
            <template #icon><OuiIcon :icon="shieldCheck" :size="14" /></template></Button>
          <Button v-else-if="r.check?.state === 'fail' && PAGE[r.id]" size="small" severity="secondary" text :label="t('common.openSettings')"
                  data-test="check-open" @click="openSettings(PAGE[r.id])" />
        </div>
      </div>
    </OuiRequirementList>
  </div>
</template>

<style>
.rq { padding: var(--oui-s3) var(--oui-s4); }
.rq-sum { margin: var(--oui-s3) 0 var(--oui-s1); font-weight: 600; }
.rq-sum:empty { display: none; }
.rq-error { color: var(--oui-danger); }
.rq-list { margin-top: var(--oui-s2); }
.rq-wait { padding: var(--oui-s2) 0; }
.rq-list .oui-reqs-foot { padding-inline: 0; }
.rq-row { display: grid; grid-template-columns: 9.5em minmax(0, 1fr) auto; align-items: start; gap: var(--oui-s2) var(--oui-s3); padding: var(--oui-s2) 0; }
.rq-body { display: grid; gap: 2px; min-width: 0; }
.rq-detail, .rq-fix { overflow-wrap: anywhere; }
.rq-link { display: inline-flex; align-items: center; gap: 3px; white-space: nowrap; }
@media (max-width: 560px) { .rq-row { grid-template-columns: minmax(0, 1fr) auto; } .rq-row > .oui-status { grid-column: 1 / -1; } }
</style>
