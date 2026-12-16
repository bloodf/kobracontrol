<script setup lang="ts">
import { computed, ref } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import { OuiFormRow, OuiFormSection, OuiIcon, OuiPrinterList, ouiText, type OuiPrinterEdit } from '@orca-plugins/ui-foundation/src/components';
import { plus, printer, search } from '@orca-plugins/ui-foundation/src/icons';
import { activeId, current, printerChoices, printers, savePrinters, usePrinter } from '../app/printers';
import { run, tracker } from '../app/store';
import { t } from '../core/i18n';
import { MAX_PRINTERS, addPrinter, cleanHost, editPrinter, quickAdds, removePrinter, type FoundPrinter } from '../core/printers';

// Settings > Printers: the printers Kobra Control can switch between. Empty, Kobra Control uses one printer, found by
// itself or set under Connection, as before. The first add keeps that printer too, so nothing is lost.
const found = ref<FoundPrinter[] | null>(null);
const offers = computed(() => quickAdds(found.value ?? [], printers.value));
const full = computed(() => printers.value.length >= MAX_PRINTERS);
// a cloud printer's LAN address (Rinkhals) is shown and editable; the cloud's name only when it has none
const rows = printerChoices;
const shown = (p: { host: string; cloud: string }) => p.host || (p.cloud ? t('cloud.title') : '');

function add(entry: { name: string; host: string; cloud: string }): void {
  const { list, active } = addPrinter(printers.value, entry, current.value);
  if (list.length > printers.value.length) void savePrinters(list, active ?? activeId.value, t('ok.settings'));
  else if (!full.value) tracker.notify('error', ouiText().printers.addressTaken);   // already saved: said, not silently dropped
}
function addTyped(e: { name: string; address: string }): void {
  const host = cleanHost(e.address);
  if (host) add({ name: e.name || t('app.printer'), host, cloud: '' });
}
/** Edit: name and address (the list checks empty and taken ones first). A cloud printer keeps its cloud id; its shown
 *  address left as is changes nothing. */
function edit(e: OuiPrinterEdit): void {
  const r = editPrinter(printers.value, e.id, e, t('cloud.title'));
  const said = { name: 'nameTaken', address: 'addressTaken', empty: 'addressEmpty' } as const;
  if ('list' in r) void savePrinters(r.list, activeId.value, t('ok.settings'));
  else tracker.notify('error', ouiText().printers[said[r.error]]);
}
const remove = (id: string) => { const { list, active } = removePrinter(printers.value, activeId.value, id); void savePrinters(list, active); };
async function look(): Promise<void> {
  const r = await run({ key: 'printers-found', label: t('printers.search'), cmd: 'printers_found', timeoutMs: 30000 });
  found.value = r.ok && Array.isArray(r.result) ? r.result : [];
}
</script>

<template>
  <OuiFormSection id="printers-h" :icon="printer" tone="cobalt" :title="t('printers.title')" :description="t('printers.help')">
    <OuiPrinterList :printers="rows" :active="activeId" :full="full" @use="usePrinter"
      @edit="edit" @remove="remove" @add="addTyped">
      <template #found><OuiFormRow :label="t('printers.found')" stacked>
        <Button size="small" severity="secondary" :label="t('printers.search')" :loading="tracker.isBusy('printers-found')" :disabled="full" data-test="printer-search" @click="look">
          <template #icon><OuiIcon :icon="search" :size="14" /></template></Button>
        <p v-if="found && !offers.length" class="oui-meta" role="status">{{ t('printers.foundNone') }}</p>
        <ul v-else-if="offers.length" class="oui-printers" role="list" data-test="printer-offers">
          <li v-for="f in offers" :key="f.cloud || f.host" class="oui-printer">
            <span class="oui-printer-id"><span class="oui-strong oui-truncate">{{ f.name || t('app.printer') }}</span><span class="oui-meta oui-mono oui-truncate">{{ shown(f) }}</span></span>
            <Button size="small" severity="secondary" :label="t('printers.add')" :disabled="full" data-test="printer-offer-add" @click="add({ name: f.name || t('app.printer'), host: f.host, cloud: f.cloud })">
              <template #icon><OuiIcon :icon="plus" :size="14" /></template></Button>
          </li>
        </ul>
      </OuiFormRow></template>
    </OuiPrinterList>
  </OuiFormSection>
</template>
