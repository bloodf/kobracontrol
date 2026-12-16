<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import Button from '@orca-plugins/ui-foundation/src/ui/Button.vue';
import ToggleSwitch from '@orca-plugins/ui-foundation/src/ui/ToggleSwitch.vue';
import { OuiEmpty, OuiIcon, OuiKeyValue, OuiPanel, OuiStatus } from '@orca-plugins/ui-foundation/src/components';
import { edit, printer } from '@orca-plugins/ui-foundation/src/icons';
import { s, run, tracker, busy, controlsOff, link, loadDevice, whyId as pageWhy, whyText } from '../app/store';
import { prompt } from '../core/dialog';
import { t, fmt } from '../core/i18n';
import type { MessageKey } from '../core/messages';
import { allowed, remoteOff } from '../core/host';

// The printer itself: firmware, MAC address and lifetime counters, Rename, then the Print Assist switches. Every value is
// the printer's own report; a counter or switch the firmware does not report is left out, never shown as 0 or off.
// A switch flips at once (it is flipped back the same way, so it asks nothing) and needs an idle printer
// (status.can.print); while it works each greyed switch says so in its tooltip. What each switch does is under its name.
// The details and the switches come from messages read in Anycubic Slicer Next's Workbench; they are not yet tried
// on a Kobra X, so a firmware that ignores them just shows less.
const st = computed(() => s.status);
// Over Anycubic Cloud the printer has no order for Rename or Print Assist: both stay, off, saying so (Rinkhals: facts only).
const onCloud = computed(() => st.value?.transport === 'cloud');
const lanOrCloud = computed(() => !st.value?.transport || onCloud.value);

// Only Anycubic LAN supports the details and Print Assist queries. Cloud and Rinkhals use reported facts.
// Retry a failed read when the LAN printer becomes idle again.
const canReadDevice = computed(() => !!st.value?.connected && !st.value.transport && st.value.can.print && !controlsOff.value);
watch([canReadDevice, () => s.epoch], () => { if (canReadDevice.value && s.device === '') void loadDevice(); }, { immediate: true });

const facts = computed(() => {
  const v = st.value, stats = v?.stats ?? {};
  const rows: { label: string; value: string; mono?: boolean; key: string }[] = [];
  if (v?.firmware) rows.push({ key: 'firmware', label: t('device.firmware'), value: v.firmware });
  if (v?.mac) rows.push({ key: 'mac', label: t('device.mac'), value: v.mac, mono: true });
  if (stats.print_minutes != null) rows.push({ key: 'time', label: t('device.printTime'), value: fmt.duration(stats.print_minutes * 60) });
  if (stats.print_count != null) rows.push({ key: 'count', label: t('device.prints'), value: fmt.number(stats.print_count) });
  if (stats.filament_g != null) rows.push({ key: 'filament', label: t('device.filament'),
    value: stats.filament_g >= 1000 ? `${fmt.number(stats.filament_g / 1000, 2)} kg` : fmt.grams(stats.filament_g) });
  return rows;
});

// Idle only: the printer is not asked to change how it prints while it prints.
const changeOff = computed(() => !!controlsOff.value || busy.value.print);
const whyId = computed(() => pageWhy(busy.value.print));

interface Switch { key: string; option: number | null; on: boolean }
// The order of Anycubic Slicer Next's Print Assist dialog. option null: auto-feed, which is each ACE's own setting.
const ORDER: [string, number | null][] = [['breakAlert', 3], ['jamAlert', 4], ['autoFeed', null], ['remain', 5], ['belt', 0], ['lostStep', 1]];
const switches = computed<Switch[]>(() => {
  if (onCloud.value) return [];
  const assist = st.value?.assist ?? null, units = st.value?.ace_units ?? [];
  return ORDER.flatMap(([key, option]): Switch[] => {
    if (option == null) return units.length ? [{ key, option, on: units.every(u => u.auto_feed) }] : [];
    const value = assist?.[String(option)];
    return typeof value === 'boolean' ? [{ key, option, on: value }] : [];
  });
});
// The printer's own switches (all but auto-feed) are missing: still being asked, or the firmware did not answer.
const assistNote = computed(() => (onCloud.value ? t('reason.cloud') : st.value?.assist != null ? '' : s.device === 'done' ? t('assist.none') : s.device === 'asking' ? t('assist.asking')
  : st.value && !controlsOff.value ? t('assist.whenIdle') : ''));
// A switch shows the printer's value, never the click: it is drawn again from that value when asked.
const rev = ref(0);
// Each switch's name and help, spelled out (no keys built at run time: the messages test checks every key is used).
const TEXT: Record<string, [MessageKey, MessageKey]> = {
  breakAlert: ['assist.breakAlert', 'assist.breakAlert.help'], jamAlert: ['assist.jamAlert', 'assist.jamAlert.help'],
  autoFeed: ['assist.autoFeed', 'assist.autoFeed.help'], remain: ['assist.remain', 'assist.remain.help'],
  belt: ['assist.belt', 'assist.belt.help'], lostStep: ['assist.lostStep', 'assist.lostStep.help'] };
const name = (key: string) => t(TEXT[key][0]);

// Rename asks for the name first and needs an idle printer (status.can.print), like every change to the printer itself.
// service.cmd_rename's rule: 1-32 UTF-8 bytes, no control characters, quotes, backslashes or angle brackets.
const NAME_MAX = 32;
const validName = (v: string) => { const n = v.trim().replace(/\s+/g, ' ');
  return n && new TextEncoder().encode(n).length <= NAME_MAX && !/["<>\\\u0000-\u001f]/.test(n) ? n : ''; };
const renameOff = computed(() => changeOff.value || onCloud.value || !st.value?.printer_name);
async function rename() {
  const typed = await prompt({ title: t('confirm.rename.title'), text: t('confirm.rename.text', { max: NAME_MAX }),
    input: { label: t('device.name'), value: st.value?.printer_name ?? '' }, yes: t('confirm.rename.yes'), no: t('common.cancel') });
  if (typed == null) return;
  const next = validName(typed);
  if (!next) { tracker.notify('error', t('device.nameInvalid', { max: NAME_MAX })); return; }
  if (next === st.value?.printer_name) return;
  await run({ key: 'rename', label: t('act.rename'), cmd: 'rename', args: { name: next }, okText: t('ok.rename', { name: next }),
    sentText: t('sent.rename'), timeoutMs: 20000 });
}
const help = (key: string) => t(TEXT[key][1]);
// Over web access renaming the printer and its Print Assist switches stay in OrcaSlicer: no Rename, the switches show
// the printer's values, off, with the one reason.
const canRename = allowed('cmd', 'rename');
const assistOff = remoteOff('cmd', 'assist');

async function toggle(sw: Switch, on: boolean) {
  const what = name(sw.key);
  rev.value++;   // the switch keeps showing the printer's value until the printer reports the new one
  await run({ key: `assist:${sw.key}`, label: t('act.assist', { what }), cmd: 'assist', args: { option: sw.key, on },
    okText: t(on ? 'ok.assistOn' : 'ok.assistOff', { what }), sentText: t('sent.assist', { what }) });
}

</script>

<template>
  <OuiPanel :title="t('device.panel')" :icon="printer" :flush="!st" data-test="device">
    <template v-if="st && lanOrCloud && canRename" #actions>
      <Button severity="secondary" text size="small" :label="t('device.rename')" :disabled="renameOff" :aria-describedby="whyId" :title="onCloud ? t('reason.cloud') : whyText('print')"
              :loading="tracker.isBusy('rename')" data-focus-key="rename" data-test="rename" @click="rename">
        <template #icon><OuiIcon :icon="edit" :size="14" /></template></Button>
    </template>
    <OuiEmpty v-if="!st" compact :state="link === 'offline' ? 'offline' : 'loading'" :title="t('status.noStatus')" />
    <div v-else class="oui-controls kc-device">
      <OuiKeyValue v-if="facts.length" :items="facts" data-test="device-facts" />
      <!-- Rename and Print Assist are LAN commands: off over Anycubic Cloud, left out over Rinkhals. -->
      <div v-if="lanOrCloud" :key="rev" class="oui-controls-group" data-test="assist">
        <p class="oui-label">{{ t('assist.title') }}</p>
        <!-- its own line under the heading: beside it, it read as a caption of the heading -->
        <OuiStatus v-if="assistNote" :state="s.device === 'asking' ? 'connecting' : 'idle'" variant="plain" class="kc-assist-note" data-test="assist-none" role="status">{{ assistNote }}</OuiStatus>
        <div v-for="sw in switches" :key="sw.key" class="kc-assist-row">
          <label :for="`assist-${sw.key}`"><span class="oui-strong">{{ name(sw.key) }}</span><span :id="`assist-${sw.key}-help`" class="oui-meta">{{ help(sw.key) }}</span></label>
          <ToggleSwitch :input-id="`assist-${sw.key}`" :model-value="sw.on" :disabled="!!assistOff || changeOff || tracker.isBusy(`assist:${sw.key}`)" :title="assistOff || whyText('print')"
                        :pt="{ input: { 'aria-describedby': [`assist-${sw.key}-help`, whyId].filter(Boolean).join(' ') } }"
                        :data-assist="sw.key" :data-focus-key="`assist-${sw.key}`" @update:model-value="v => toggle(sw, v)" />
        </div>
      </div>
    </div>
  </OuiPanel>
</template>

<style>
.kc-device { grid-template-columns: minmax(0, 1fr); }
/* A switch with what it does under its name: the name on the left, the switch on the right. */
.kc-assist-row { display: flex; align-items: center; justify-content: space-between; gap: var(--oui-s3); min-height: 40px; padding-block: var(--oui-s1); }
.kc-assist-row + .kc-assist-row { border-top: 1px solid var(--oui-border); }
.kc-assist-row > label { display: grid; gap: 1px; min-width: 0; cursor: pointer; }
.kc-assist-note { justify-self: start; }
</style>
