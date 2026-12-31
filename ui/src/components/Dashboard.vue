<script setup lang="ts">
import { computed, markRaw, ref, watch } from 'vue';
import { OuiDashboard, OuiEmpty, OuiPageHeader, OuiPanel, OuiStatus, validateLayout, replaceRetired, type OuiWidget } from '@orca-plugins/ui-foundation/src/components';
import { ace, camera, files, move, printer, terminal, thermometer } from '@orca-plugins/ui-foundation/src/icons';
import JobCard from './JobCard.vue';
import ControlsPanel from './ControlsPanel.vue';
import MotionPanel from './MotionPanel.vue';
import PrinterPanel from './PrinterPanel.vue';
import CameraCard from './CameraCard.vue';
import AceCard from './AceCard.vue';
import SpoolerHint from './SpoolerHint.vue';
import SetupHint from './SetupHint.vue';
import UsageCard from './UsageCard.vue';
import FirstRun from './FirstRun.vue';
import ConsoleCard from './ConsoleCard.vue';
import TempsCard from './TempsCard.vue';
import FilesCard from './FilesCard.vue';
import { s, link, printerName, LOG_MAX } from '../app/store';
import { config } from '../app/settings';
import * as bridge from '../core/bridge';
import { t } from '../core/i18n';
import { allowed } from '../core/host';

// The dashboard standard (DESIGN.md): the printer in the page header, the print across the top, what you work on
// (filament, controls) in the main column and what you watch (camera, moves, the printer's facts) beside it.
// Without a certificate or a printer the modules would only be empty: the one task and its recovery come instead.
// The modules are widgets the user arranges (OuiDashboard): sizes in columns of 12 and 32 px rows.
const n = (v: number) => ({ value: v, label: String(v) });
// A widget that is not `fill` is at least as tall as its content: its rows grow to fit it at any window width, so its
// least height only keeps it from being dragged to nothing. The camera keeps its picture's shape (OuiCamera's own box),
// so its card hugs the picture; only the activity log fills what it gets.
// Least widths are what a widget's content needs at the narrowest grid that is edited (1000 px): Filament goes down to
// 4 columns like the print, its slot cards then one per row and the widget taller.
// A LAN and a cloud printer get the same widgets and the same default layout. Over Anycubic Cloud the printer takes
// no moves (cloud.py): the moves widget stays, its buttons off with the reason; the camera says it works in LAN mode only.
const widgets = computed<OuiWidget[]>(() => [
  { id: 'job', title: t('status.title'), icon: printer, component: markRaw(JobCard), w: 6, h: 2, minW: 4, minH: 2 },
  { id: 'ace', title: t('ace.title'), icon: ace, component: markRaw(AceCard), w: 6, h: 16, minW: 4, minH: 4 },
  { id: 'temps', title: t('widget.temps'), icon: thermometer, component: markRaw(TempsCard), w: 3, h: 4, minW: 3, minH: 3,
    settings: [{ key: 'nozzle', label: t('temps.nozzle'), default: true }, { key: 'bed', label: t('temps.bed'), default: true }, { key: 'fan', label: t('fan.label'), default: true }] },
  { id: 'controls', title: t('controls.title'), icon: thermometer, component: markRaw(ControlsPanel), w: 6, h: 4, minW: 4, minH: 3 },
  { id: 'camera', title: t('cam.title'), icon: camera, component: markRaw(CameraCard), w: 5, h: 9, minW: 3, minH: 4,
    settings: [{ key: 'aspect', label: t('widget.aspect'), default: '16/9', options: [{ value: '16/9', label: '16:9' }, { value: '4/3', label: '4:3' }, { value: '1/1', label: '1:1' }] }] },
  { id: 'motion', title: t('motion.title'), icon: move, component: markRaw(MotionPanel), w: 3, h: 5, minW: 3, minH: 3 },
  { id: 'printer', title: t('device.panel'), icon: printer, component: markRaw(PrinterPanel), w: 3, h: 10, minW: 3, minH: 3 },
  { id: 'console', title: t('console.title'), icon: terminal, component: markRaw(ConsoleCard), w: 12, h: 6, minW: 3, minH: 4, fill: true,
    settings: [{ key: 'lines', label: t('widget.lines'), default: 400, options: [100, 400, LOG_MAX].map(n) }] },
  { id: 'files', title: t('nav.files'), icon: files, component: markRaw(FilesCard), w: 4, h: 3, minW: 3, minH: 3 },
]);
// The default: the print over the filament on the left; on the right the camera first, so the picture is above the
// fold, then the controls, the moves and the printer's facts. Rows grow to fit content. Temperatures (the controls
// already show them), the activity log and Files are in the catalogue. A widget a printer does not offer is left out.
const DEFAULT_ITEMS = [
  { id: 'job', x: 0, y: 0, w: 7, h: 2 }, { id: 'ace', x: 0, y: 2, w: 7, h: 8 },
  { id: 'camera', x: 7, y: 0, w: 5, h: 9 }, { id: 'controls', x: 7, y: 9, w: 5, h: 4 },
  { id: 'motion', x: 7, y: 13, w: 5, h: 4 }, { id: 'printer', x: 7, y: 17, w: 5, h: 8 }];
const defaults = computed(() => ({ name: t('layout.default'), items: DEFAULT_ITEMS }));
// Earlier defaults: a layout still exactly as one of them is given today's (the first two: the cloud's before 0.27 and
// before 0.28, when a cloud printer had a layout of its own).
const RETIRED = [[{ id: 'job', x: 0, y: 0, w: 7, h: 2 }, { id: 'ace', x: 0, y: 2, w: 7, h: 8 },
  { id: 'controls', x: 7, y: 0, w: 5, h: 4 }, { id: 'camera', x: 7, y: 4, w: 5, h: 3 }, { id: 'printer', x: 7, y: 7, w: 5, h: 8 }],
[{ id: 'job', x: 0, y: 0, w: 7, h: 2 }, { id: 'ace', x: 0, y: 2, w: 7, h: 8 },
  { id: 'temps', x: 7, y: 0, w: 5, h: 4 }, { id: 'camera', x: 7, y: 4, w: 5, h: 3 }, { id: 'printer', x: 7, y: 7, w: 5, h: 8 }],
[{ id: 'job', x: 0, y: 0, w: 6, h: 2 }, { id: 'ace', x: 0, y: 2, w: 6, h: 8 },
  { id: 'controls', x: 6, y: 0, w: 6, h: 4 }, { id: 'temps', x: 6, y: 4, w: 3, h: 4 }, { id: 'printer', x: 6, y: 8, w: 3, h: 4 },
  { id: 'camera', x: 9, y: 4, w: 3, h: 9 }, { id: 'motion', x: 9, y: 13, w: 3, h: 5 }, { id: 'console', x: 0, y: 10, w: 6, h: 8 }],
[{ id: 'job', x: 0, y: 0, w: 6, h: 2 }, { id: 'ace', x: 0, y: 2, w: 6, h: 16 },
  { id: 'controls', x: 6, y: 0, w: 6, h: 4 }, { id: 'temps', x: 6, y: 4, w: 3, h: 4 }, { id: 'printer', x: 6, y: 8, w: 3, h: 10 },
  { id: 'camera', x: 9, y: 4, w: 3, h: 9 }, { id: 'motion', x: 9, y: 13, w: 3, h: 5 }, { id: 'console', x: 0, y: 18, w: 12, h: 6 }],
[{ id: 'job', x: 0, y: 0, w: 12, h: 3 }, { id: 'ace', x: 0, y: 3, w: 12, h: 16 }, { id: 'controls', x: 0, y: 19, w: 8, h: 6 },
  { id: 'camera', x: 8, y: 19, w: 4, h: 6 }, { id: 'console', x: 0, y: 25, w: 8, h: 12 }, { id: 'motion', x: 8, y: 25, w: 4, h: 6 }, { id: 'printer', x: 8, y: 31, w: 4, h: 12 }],
[{ id: 'job', x: 0, y: 0, w: 12, h: 3 }, { id: 'ace', x: 0, y: 3, w: 12, h: 16 }, { id: 'temps', x: 0, y: 19, w: 6, h: 4 }, { id: 'camera', x: 6, y: 19, w: 6, h: 9 },
  { id: 'motion', x: 0, y: 23, w: 6, h: 5 }, { id: 'controls', x: 0, y: 28, w: 8, h: 6 }, { id: 'printer', x: 8, y: 28, w: 4, h: 12 }, { id: 'console', x: 0, y: 34, w: 8, h: 6 }]];
// The layout bar's texts are the foundation's own, in the page language (5.16).
// Stored with the plugin's settings (settings "dashboard"); what the user saved here wins over a config that is older.
const saved = ref<unknown>(undefined);
// Over web access the layout is OrcaSlicer's: it is shown, never edited (the server keeps no layout from a browser).
const canLayout = allowed('dashboard');
const layout = computed({
  get: () => replaceRetired(saved.value !== undefined ? saved.value : config.value?.settings.dashboard, RETIRED, defaults.value.items),
  set: (v: unknown) => { saved.value = v; if (canLayout) bridge.post({ type: 'dashboard', value: v }); },
});
// The camera streams only while its widget is on the open layout.
watch(() => { const st = validateLayout(layout.value, widgets.value, defaults.value); return st.layouts[st.active].items.map(i => i.id).join(); },
  ids => { s.widgets = ids.split(','); }, { immediate: true });

const firstRun = computed(() => s.phase === 'noCertificate' || s.phase === 'noTarget');
// Nothing to show yet (connecting, or a printer that has never answered): one line says so instead of six empty cards
// each saying it. The arranged dashboard stays mounted behind it, so a reconnect does not rebuild it.
const blank = computed(() => !s.status);
const st = computed(() => s.status);
const name = computed(() => st.value?.printer_name || printerName.value);
// The address and the model: the firmware is among the printer's facts (Printer card), where Rename is too.
const meta = computed(() => [s.info?.address, st.value?.model].filter(Boolean).join(' · '));
// Edit layout (and the layout Select) sit in the page header's actions, not in a row of their own over the cards.
const editAt = ref<HTMLElement | null>(null);
</script>

<template>
  <OuiPageHeader v-if="!firstRun && !blank" :title="name" :meta="meta" data-test="printer-head">
    <template v-if="st?.transport === 'cloud'" #meta>{{ meta }} <OuiStatus state="idle" data-test="cloud-tag">{{ t('cloud.title') }}{{ st.rinkhals_host ? ' + Rinkhals' : '' }}</OuiStatus></template>
    <template v-else-if="st?.transport === 'rinkhals'" #meta>{{ meta }} <OuiStatus state="idle" data-test="rinkhals-tag">Rinkhals</OuiStatus><!-- the firmware's name, the same in every language --></template>
    <template #actions><span ref="editAt" class="kc-dash-edit" :hidden="!canLayout || undefined" data-test="dash-edit-at" /></template>
  </OuiPageHeader>

  <!-- Always here, also on the first run: the page's messages are moved into it (App.vue). -->
  <div class="kc-msgs" data-msgs="dash" />

  <SetupHint />
  <FirstRun v-if="firstRun" />

  <template v-else>
    <OuiPanel v-if="blank" flush :aria-label="t(`link.${link}`)" data-test="blank">
      <OuiEmpty :state="link === 'offline' ? 'offline' : 'loading'" :title="link === 'offline' ? t('status.noStatus') : t('target.connectingTo', { printer: printerName })" role="status" />
    </OuiPanel>
    <div v-show="!blank" style="display: contents">
      <UsageCard />
      <SpoolerHint />
      <OuiDashboard v-model="layout" :widgets="widgets" :defaults="defaults" :narrow-at="1000" :edit-to="editAt" />
    </div>
  </template>
</template>
