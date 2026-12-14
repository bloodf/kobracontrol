import { computed } from 'vue';
import * as bridge from '../core/bridge';
import { t } from '../core/i18n';
import type { SavedPrinter } from '../core/printers';
import { message } from '../core/tracker';
import { config } from './settings';
import { hello, onPrintersChanged, s, tracker } from './store';

// The saved printers (Settings > Printers) and the one in use. Every change is saved at once; the tab then says hello
// again, so the dashboard, the camera, the slots and the controls are the new printer's.
export const printers = computed<SavedPrinter[]>(() => (Array.isArray(config.value?.settings.printers) ? config.value!.settings.printers : []));
/** The header select's rows: the address under each name (and after it when two share a name). */
export const printerChoices = computed(() => printers.value.map(p => ({ ...p, address: p.host || (p.cloud ? t('cloud.title') : '') })));
export const activeId = computed<string>(() => String(config.value?.settings.active_printer ?? ''));
/** The printer used until now, kept as the first saved one when a second is added. */
export const current = computed(() => {
  const st = config.value?.settings ?? {}, address = String(s.info?.address ?? '');
  const cloud = st.cloud_enabled && st.cloud_printer ? String(st.cloud_printer) : '';
  return { name: String(st.printer_name || t('app.printer')), host: cloud ? '' : String(st.host || (address.startsWith('cloud:') ? '' : address)), cloud,
    camera_url: String(st.camera_url || '') };
});

export async function savePrinters(list: SavedPrinter[], active: string, okText?: string, account_revision?: string): Promise<boolean> {
  try {
    await bridge.request({ type: 'save_settings', printer_guard: config.value?.printers_guard, account_revision, settings: { printers: list, active_printer: active } });
    if (okText) tracker.notify('success', okText);
    void hello();
    return true;
  } catch (e) {
    tracker.notify('error', t('settings.notSaved', { error: message(e) }));
    return false;
  }
}

/** The plugin saved printers by itself (the signed-in Anycubic account's, settings.adopt_cloud): read the list again,
 *  and say hello again when the printer in use changed with it. */
export async function reloadPrinters(): Promise<void> {
  const was = activeId.value;
  try {
    await bridge.request({ type: 'config' });
  } catch {
    return;   // the list on screen stays; the next config brings it
  }
  if (activeId.value !== was) void hello();
}

onPrintersChanged(() => void reloadPrinters());

/** The header's and Settings' "Use": this printer from now on (remembered). */
export async function usePrinter(id: string, account_revision?: string): Promise<boolean> {
  if (!id || id === activeId.value) return false;
  try {
    // The same ID-only switch as Fleet. The plugin publishes selection_changed after switching.
    await bridge.request({ type: 'fleet', printer: id, use: true, account_revision });
    return true;
  } catch (e) {
    tracker.notify('error', t('settings.notSaved', { error: message(e) }));
    void reloadPrinters();
    return false;
  }
}

