<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import { OuiDisclosure, OuiIcon, OuiPanel } from '@orca-plugins/ui-foundation/src/components';
import KcAlert from './KcAlert.vue';
import { check, eye, refresh, warning } from '@orca-plugins/ui-foundation/src/icons';
import { s, run, takeUsage, tracker } from '../app/store';
import { printers } from '../app/printers';
import { ask } from '../core/dialog';
import { t, tn, fmt } from '../core/i18n';
import type { UsageEntry } from '../app/types';

// Prints whose filament use failed to book in Spoolman (a print still waiting to be booked is normal operation and is
// not announced). Failed ones stay listed with their
// identity until the user marks them checked; marking is local and audited by the plugin (usage_ack); nothing is booked
// again from here. One banner says it; Review opens the list with "I checked it in Spoolman". Closing a banner holds
// for the entries it names: a new unconfirmed print brings it back.
const u = computed(() => s.usage);
const failed = computed(() => u.value?.unconfirmed ?? []);
// The list can be capped. Older plugins omit the total.
const total = computed(() => Math.max(failed.value.length, u.value?.unconfirmed_total ?? 0));
const countText = computed(() => failed.value.length < total.value ? `${failed.value.length}/${total.value}` : total.value);
const show = computed(() => !!(failed.value.length || u.value?.save_error || u.value?.restore_notice || s.usageError));
const fileName = (file: string | undefined) => (file ? file.split('/').pop() : '') || t('common.unknown');
const when = (e: UsageEntry) => (e.at ? fmt.dateTime(e.at) : t('usage.unknownTime'));
const slotName = (g: number | string) => {
  const sl = s.status?.slots.find(x => x.global_index === Number(g));
  const n = sl ? sl.index + 1 : Number(g) + 1;
  return sl && sl.box_id >= 0 ? `${t('ace.unit', { n: sl.box_id + 1 })} · ${t('slot.name', { n })}` : t('slot.name', { n });
};
// The spool by its name when the spool list knows it; a Spoolman number is never shown.
const spoolName = (e: UsageEntry) => {
  if (e.spool == null) return t('usage.noSpool');
  const sp = s.spools.find(x => x.id === e.spool);
  return sp ? `${sp.vendor} ${sp.name}`.trim() : t('usage.spool');
};
const open = ref(false);
watch(() => failed.value.length, n => { if (!n) open.value = false; });
const first = computed(() => {
  const e = failed.value[0];
  if (!e) return '';
  return [printers.value.length > 1 ? e.printer_name : '', fileName(e.file), `${fmt.number(e.grams ?? 0, 1)} g`, spoolName(e), e.error,
    total.value > 1 ? t('usage.more', { n: total.value - 1 }) : ''].filter(Boolean).join(' · ');
});

// Try again (usage.cmd_usage_retry): the plugin checks Spoolman first, so a use that did land is never booked twice.
async function retry(e: UsageEntry) {
  const r = await run({ key: `retry:${e.id}`, label: t('usage.retry'), cmd: 'usage_retry', args: { id: e.id }, timeoutMs: 60000 });   // the cross-window lock waits up to 30 s
  if (!r.ok) return;
  takeUsage(r.result);
  const done = r.result?.acknowledged?.find((x: UsageEntry) => x.id === e.id);
  tracker.notify('success', t(done?.found ? 'usage.found' : 'usage.retried'));
}
/** Try again and "I checked it" on one entry: one at a time. */
const entryBusy = (e: UsageEntry) => tracker.isBusy(`retry:${e.id}`) || tracker.isBusy(`ack:${e.id}`);
// What happened to a checked entry: booked by Try again, found already in Spoolman, or checked by hand.
const doneText = (e: UsageEntry) => t(e.found ? 'usage.foundAt' : e.retried_at ? 'usage.retriedAt' : 'usage.checkedAt',
  { when: e.acknowledged_at ? fmt.dateTime(e.acknowledged_at) : t('usage.unknownTime') });

async function ack(e: UsageEntry) {
  const slot = slotName(e.slot);
  if (!await ask({ title: t('confirm.ack.title'), text: t('confirm.ack.text', { grams: fmt.number(e.grams ?? 0, 1), slot, file: fileName(e.file) }),
    yes: t('confirm.ack.yes'), no: t('common.cancel') })) return;
  const r = await run({ key: `ack:${e.id}`, label: t('act.usageAck'), cmd: 'usage_ack', args: { id: e.id }, timeoutMs: 60000 });   // the same cross-window lock as Try again
  if (r.ok) takeUsage(r.result);
}
</script>

<template>
  <!-- v-show, not v-if: the banners stay mounted so a closed one is forgotten when its condition clears. -->
  <div v-show="show" class="oui-stack" data-test="usage-card">
    <div role="alert" class="kc-live uc-alerts">
      <KcAlert :show="!!s.usageError" tone="error" :title="t('usage.loadError', { error: s.usageError })" :dismiss-key="`usage-load:${s.usageError}`" />
      <KcAlert :show="!!u?.save_error" tone="error" :title="t('usage.saveError', { error: u?.save_error })" :dismiss-key="`usage-save:${u?.save_error}`" />
      <KcAlert :show="!!u?.restore_notice" tone="warn" :title="t('usage.notice', { text: u?.restore_notice })" :dismiss-key="`usage-restore:${u?.restore_notice}`" />
    </div>

    <KcAlert :show="failed.length > 0" tone="warn" :title="tn('usage.banner', total)" data-test="usage-banner"
             :dismiss-key="`unconfirmed:${failed.map(e => e.id).join(',')}`">
      {{ first }}
      <template #actions>
        <Button size="small" severity="secondary" :label="open ? t('usage.hide') : t('usage.review')" :aria-expanded="open" aria-controls="usage-list"
                data-focus-key="usage-review" data-test="usage-review" @click="open = !open"><template #icon><OuiIcon :icon="eye" :size="14" /></template></Button>
      </template>
    </KcAlert>

    <OuiPanel v-if="open && failed.length" id="usage-list" :icon="warning" tone="warn" flush aria-labelledby="usage-h" :hint="t('usage.intro')" :hint-label="t('usage.title')">
      <template #title><span id="usage-h">{{ t('usage.title') }}</span></template>
      <template #meta><span class="oui-chip" data-tone="warn">{{ tn('usage.count', total, { n: countText }) }}</span></template>
      <div class="oui-table-wrap">
        <table class="oui-table kc-table uc-table" data-dense>
          <thead><tr><th scope="col">{{ t('usage.col.file') }}</th><th scope="col">{{ t('usage.col.slot') }}</th><th scope="col" class="oui-num">{{ t('usage.col.grams') }}</th>
            <th scope="col">{{ t('usage.col.spool') }}</th><th scope="col">{{ t('usage.col.when') }}</th><th scope="col">{{ t('usage.col.why') }}</th>
            <th scope="col" class="oui-end"><span class="oui-sr">{{ t('usage.col.action') }}</span></th></tr></thead>
          <tbody>
            <tr v-for="e in failed" :key="e.id">
              <td class="uc-file" data-row><span class="oui-strong">{{ fileName(e.file) }}</span><div class="oui-meta">{{ e.printer_name || e.printer }}</div></td>
              <td>{{ slotName(e.slot) }}</td>
              <td class="oui-num">{{ fmt.number(e.grams ?? 0, 1) }} g</td>
              <td :class="{ 'oui-muted': e.spool == null }">{{ spoolName(e) }}</td>
              <td>{{ when(e) }}</td>
              <td class="oui-meta uc-why" data-row>{{ e.error }}<div v-if="e.no_answer" data-test="usage-no-answer">{{ t('usage.noAnswer') }}</div></td>
              <td class="oui-end uc-actions"><Button v-if="e.retry" size="small" severity="secondary" :label="t('common.retry')" :loading="tracker.isBusy(`retry:${e.id}`)" :disabled="entryBusy(e)"
                          :aria-label="t('usage.retryLabel', { slot: slotName(e.slot), file: fileName(e.file) })" :data-retry="e.id" @click="retry(e)">
                <template #icon><OuiIcon :icon="refresh" :size="14" /></template></Button>
                <Button size="small" severity="secondary" :label="t('usage.ack')" :loading="tracker.isBusy(`ack:${e.id}`)" :disabled="entryBusy(e)"
                          :aria-label="t('usage.ackLabel', { slot: slotName(e.slot), file: fileName(e.file) })" :data-focus-key="`ack:${e.id}`" :data-ack="e.id" @click="ack(e)">
                <template #icon><OuiIcon :icon="check" :size="14" /></template></Button></td>
            </tr>
          </tbody>
        </table>
      </div>
    </OuiPanel>

    <!-- What was marked checked recently, whether or not anything is still unconfirmed. -->
    <OuiDisclosure v-if="u?.acknowledged.length" class="uc-history" :title="t('usage.recent', { total: u.acknowledged_total })" data-test="usage-recent">
      <ul class="oui-meta uc-recent"><li v-for="e in u.acknowledged" :key="e.id">{{ fileName(e.file) }} · {{ slotName(e.slot) }} · {{ fmt.number(e.grams ?? 0, 1) }} g ·
        {{ doneText(e) }}</li></ul></OuiDisclosure>
  </div>
</template>

<style>
.uc-file, .uc-why { overflow-wrap: anywhere; max-width: 260px; }
@media (max-width: 600px) { .uc-table :is(.uc-file, .uc-why) { max-width: none; } }
.uc-alerts:empty { display: none; }   /* no stack gap for an empty live region; it comes back with its first message */
.uc-history { padding-inline: var(--oui-s2); }
.uc-actions { white-space: nowrap; }
.uc-actions > .oui-btn + .oui-btn { margin-inline-start: var(--oui-s2); }
.uc-recent { margin: 0; padding-inline-start: var(--oui-s4); }
</style>
