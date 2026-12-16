<script setup lang="ts">
// One project filament's row: its material on its own colour, an arrow, and the slot it prints from by name (ACE 1 ·
// Slot 2), with the chevron at the end. The row opens a
// row of spools, one per printer slot, each drawn as full as the filament left on it; slots of another material family (and empty ones) can't be chosen.
// Keyboard: the discs are one radio group (arrows move, Enter/Space choose, Escape closes and returns to the chip).
import { computed, nextTick, ref } from 'vue';
import Popover from '@orca-plugins/ui-foundation/src/ui/Popover.vue';
import { OuiIcon, OuiSpool } from '@orca-plugins/ui-foundation/src/components';
import { check, chevronDown } from '@orca-plugins/ui-foundation/src/icons';
import { fmt, t } from '../core/i18n';
import { sameFamily, type PdFilament, type PdSlot } from '../core/printsetup';
import { inkOn, slotNumber, slotName } from './slots';

const props = defineProps<{ filament: PdFilament; slots: PdSlot[]; tray: number; disabled?: boolean; invalid?: boolean }>();
const emit = defineEmits<{ pick: [tray: number] }>();
const pop = ref<InstanceType<typeof Popover> | null>(null);
const chip = ref<HTMLButtonElement | null>(null);
const group = ref<HTMLElement | null>(null);

const chosen = computed(() => props.slots.find(s => s.tray === props.tray));
const choosable = (s: PdSlot) => s.usable && sameFamily(props.filament, s);
const left = (s: PdSlot) => (s.usable && typeof s.fraction === 'number' ? s.fraction : null);
const discLabel = (s: PdSlot) => [fmt.pair(slotName(s, props.slots), s.usable ? (s.type || t('slot.noType')) : t('slot.empty')), s.spool,
  left(s) !== null ? fmt.percent(Math.round(left(s)! * 100)) : ''].filter(Boolean).join(' · ');
const chipLabel = computed(() => t('pd.slotBtn', { n: props.filament.index + 1, type: props.filament.type || '?',
  slot: chosen.value ? discLabel(chosen.value) : t('pd.noSlot') }));

async function open(e: Event) {
  if (props.disabled) return;
  pop.value?.toggle(e);
  await nextTick();
  setTimeout(() => (group.value?.querySelector<HTMLElement>('[aria-checked="true"]:not([aria-disabled="true"])')
    ?? group.value?.querySelector<HTMLElement>('[role=radio]:not([aria-disabled="true"])'))?.focus(), 60);
}
function choose(s: PdSlot) {
  if (!choosable(s)) return;
  emit('pick', s.tray);
  pop.value?.hide();
  chip.value?.focus();
}
function onKey(e: KeyboardEvent) {
  const discs = [...(group.value?.querySelectorAll<HTMLElement>('[role=radio]:not([aria-disabled="true"])') ?? [])];
  const at = discs.indexOf(document.activeElement as HTMLElement);
  const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
  if (step && discs.length) { e.preventDefault(); discs[(at + step + discs.length) % discs.length].focus(); }
  if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); pop.value?.hide(); chip.value?.focus(); }
}
</script>

<template>
  <div class="sp" :data-f="filament.index" :data-invalid="invalid || undefined">
    <button ref="chip" type="button" class="sp-slot" :disabled="disabled"
            :aria-label="chipLabel" :title="chipLabel" aria-haspopup="dialog" :data-test="`slot-${filament.index}`" @click="open">
      <span class="sp-material" :style="{ background: filament.colour, color: inkOn(filament.colour) }">{{ filament.type || '?' }}</span>
      <span class="sp-to" aria-hidden="true">→</span>
      <span class="sp-where oui-truncate">{{ chosen ? slotName(chosen, slots) : t('pd.noSlot') }}</span>
      <OuiIcon :icon="chevronDown" :size="14" class="sp-open" />
    </button>
    <Popover ref="pop" class="sp-pop" :pt="{ content: { role: 'dialog', 'aria-label': t('pd.pickTitle', { n: filament.index + 1 }) } }">
      <div ref="group" class="sp-discs" role="radiogroup" :aria-label="t('pd.pickTitle', { n: filament.index + 1 })" @keydown="onKey">
        <div v-for="s in slots" :key="s.tray" class="sp-disc" role="radio" :aria-checked="s.tray === tray" :aria-disabled="!choosable(s) || undefined"
             :tabindex="choosable(s) ? 0 : -1" :aria-label="discLabel(s)" :title="discLabel(s)" :data-tray="s.tray"
             @click="choose(s)" @keydown.enter.prevent="choose(s)" @keydown.space.prevent="choose(s)">
          <OuiSpool :color="s.usable ? s.colour : null" :fraction="left(s)" :size="56" />
          <span class="sp-type"><span class="sp-n oui-num">{{ slotNumber(s, slots) }}</span> {{ s.usable ? (s.type || '?') : '–' }}</span>
          <OuiIcon v-if="s.tray === tray" :icon="check" :size="14" class="sp-check" />
          <span class="sp-spool">{{ s.spool }}</span>
        </div>
      </div>
      <p class="sp-only" data-tone="warn">{{ t('pd.sameOnly') }}</p>
    </Popover>
  </div>
</template>

<style>
.sp { display: flex; flex: 1 1 260px; min-width: 0; border-radius: var(--oui-radius); box-shadow: inset 0 0 0 1px var(--oui-border); }
.sp[data-invalid] { box-shadow: 0 0 0 2px var(--oui-danger); }
.orca-ui .sp-slot { display: flex; align-items: center; gap: var(--oui-s2); width: 100%; min-width: 0; min-height: 40px; padding: 4px var(--oui-s2) 4px 4px; border: 0; border-radius: var(--oui-radius);
  background: var(--oui-surface); color: var(--oui-text); font: inherit; font-weight: 600; text-align: start; cursor: pointer; box-shadow: inset 0 0 0 1px var(--oui-border); }
.sp-material { flex: none; min-width: 52px; max-width: 45%; padding: 6px 10px; border-radius: var(--oui-radius-sm); font-weight: 700; text-align: center; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  box-shadow: inset 0 0 0 1px rgb(0 0 0 / .18); }
.sp-to { flex: none; color: var(--oui-muted); }
.sp-where { flex: 1 1 0; min-width: 0; }
.sp-open { flex: none; color: var(--oui-muted); }
.orca-ui .sp-slot:disabled { cursor: default; opacity: .6; }
.orca-ui .sp-slot:focus-visible { outline: 2px solid var(--oui-primary-mark); outline-offset: -2px; }
.sp-discs { display: flex; flex-wrap: wrap; gap: var(--oui-s2); max-width: min(92vw, 460px); }
.sp-disc { position: relative; display: grid; justify-items: center; gap: 4px; width: 84px; padding: 6px; border-radius: var(--oui-radius); cursor: pointer; }
.sp-disc[aria-checked="true"] { background: var(--oui-primary-soft); box-shadow: inset 0 0 0 2px var(--oui-primary-mark); }
.sp-disc[aria-disabled="true"] { cursor: not-allowed; opacity: .45; }
.sp-disc:focus-visible { outline: 2px solid var(--oui-primary-mark); outline-offset: 1px; }
.sp-type { max-width: 72px; font-size: var(--oui-text-xs); font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.sp-n { font-size: var(--oui-text-sm); font-weight: 700; }
.sp-check { position: absolute; inset: 4px 4px auto auto; color: var(--oui-primary-mark); }
.sp-spool { max-width: 80px; font-size: var(--oui-text-xs); color: var(--oui-muted); text-align: center; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.sp-spool:empty { display: none; }
.sp-only { margin: var(--oui-s2) 0 0; font-size: var(--oui-text-sm); font-weight: 600; color: var(--oui-tone); }
</style>
