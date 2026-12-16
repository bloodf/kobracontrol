<script setup lang="ts">
import { deviceTab, remoteOff } from '../core/host';
import { computed, ref } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import ToggleSwitch from '@orca-plugins/ui-foundation/src/ui/ToggleSwitch.vue';
import { OuiEmpty, OuiPanel, OuiStatus } from '@orca-plugins/ui-foundation/src/components';
import { ace } from '@orca-plugins/ui-foundation/src/icons';
import SlotTile from './SlotTile.vue';
import AceUnitControls from './AceUnitControls.vue';
import { s, run, tracker, controlsOff, link, busy, whyId, whyText } from '../app/store';
import * as bridge from '../core/bridge';
import { t } from '../core/i18n';
import { groupSlots } from '../core/logic';

// Filament: one group per feeder (each ACE, then the spool holder), its auto-feed and drying strip, then one card per slot
// with a strip of its filament colour, the spool, the amount, the Spoolman spool it books on and its actions.
const groups = computed(() => groupSlots(s.status?.slots ?? []));
const unitOf = (boxId: number) => s.status?.ace_units.find(u => u.id === boxId) ?? null;
const groupName = (boxId: number) => (boxId < 0 ? t('ace.head') : t('ace.unit', { n: boxId + 1 }));
const slotName = (index: number) => t('slot.name', { n: index + 1 });
const modeText = computed(() => (s.status ? t(`ace.mode.${s.status.mode}` as 'ace.mode.toolhead') : ''));
// Sync to project: the loaded slots into the project's filament list, in the no-mapping print order (the plugin does
// it through OrcaSlicer's preset API, without its printer agents). Its summary is a success or a note, never an error's
// tone, unless a slot failed.
const syncing = ref(false);
const TONE = { ok: 'success', warn: 'info', error: 'error' } as const;
async function syncProject(): Promise<void> {
  syncing.value = true;
  try {
    const r = await bridge.request({ type: 'sync_project' });
    tracker.notify(TONE[r?.severity as keyof typeof TONE] ?? 'info', String(r?.text ?? ''));
  } catch (e) {
    tracker.notify('error', t('msg.failed', { action: t('ace.sync'), error: String((e as Error)?.message ?? e) }));
  } finally {
    syncing.value = false;
  }
}
const setAuto = (id: number, on: boolean) => run({ key: `auto:${id}`, label: t('act.autoFeed', { ace: groupName(id) }), cmd: 'auto_feed', args: { ace: id, on } });
</script>

<template>
  <OuiPanel :title="t('ace.title')" :icon="ace" tone="magenta" :flush="!groups.length" data-test="ace-card">
    <template #meta><span data-test="ace-mode">{{ modeText }}</span>
      <span v-if="s.status?.box_set_failed" role="alert"> · <OuiStatus state="error">{{ t('ace.setFailed') }}</OuiStatus></span></template>
    <template v-if="groups.length" #actions>
      <Button size="small" severity="secondary" :label="t('ace.sync')" :title="remoteOff('sync_project') || t(deviceTab ? 'devicetab.tabOnly' : 'ace.syncHelp')" :loading="syncing"
              :disabled="link !== 'connected' || deviceTab" data-test="sync-project" @click="syncProject" /></template>
    <OuiEmpty v-if="!s.status" compact :state="link === 'offline' ? 'offline' : 'loading'" :title="t('ace.noStatus')" />
    <OuiEmpty v-else-if="!groups.length" compact :icon="ace" :title="t('ace.noSlots')" />
    <div v-else class="oui-stack">
      <section v-for="g in groups" :key="g.boxId" class="kc-group" :data-box="g.boxId" :aria-labelledby="`ace-g-${g.boxId}`">
        <div class="kc-group-head">
          <h3 :id="`ace-g-${g.boxId}`" class="ace-g oui-label">{{ groupName(g.boxId) }}</h3>
          <label v-if="unitOf(g.boxId)" class="kc-inline" :for="`auto-${g.boxId}`">{{ t('ace.autoFeed') }}
            <ToggleSwitch :input-id="`auto-${g.boxId}`" :model-value="unitOf(g.boxId)!.auto_feed" :disabled="!!controlsOff || busy.feed || tracker.isBusy(`auto:${g.boxId}`)"
                          :aria-describedby="whyId(busy.feed)" :title="whyText('feed')" :data-auto="g.boxId" @update:model-value="(on: boolean) => setAuto(g.boxId, on)" /></label>
        </div>
        <AceUnitControls v-if="unitOf(g.boxId)" :unit="unitOf(g.boxId)!" :label="groupName(g.boxId)" />
        <div class="oui-cards">
          <SlotTile v-for="sl in g.slots" :key="sl.global_index" :slot="sl" :label="`${groupName(g.boxId)} · ${slotName(sl.index)}`" />
        </div>
      </section>
    </div>
  </OuiPanel>
</template>

<style>
/* A feeder's slots, every row full: the print head's three side by side from 560 px, an ACE's four from 780 px (two by
   two below). The group is the container, at any dashboard width (narrow too). */
.kc-group { container: kc-group / inline-size; display: grid; gap: var(--oui-s2); }
.kc-group-head { display: flex; align-items: center; justify-content: space-between; gap: var(--oui-s2); min-height: 26px; }
.kc-group + .kc-group { padding-top: var(--oui-s3); border-top: 1px solid var(--oui-border); }
@container kc-group (min-width: 560px) { .kc-group[data-box='-1'] > .oui-cards { grid-template-columns: repeat(3, minmax(0, 1fr)); } }
@container kc-group (min-width: 360px) { .kc-group:not([data-box='-1']) > .oui-cards { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@container kc-group (min-width: 780px) { .kc-group:not([data-box='-1']) > .oui-cards { grid-template-columns: repeat(4, minmax(0, 1fr)); } }
</style>
