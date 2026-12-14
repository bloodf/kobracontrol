import { computed, reactive, ref, watch } from 'vue';
import * as bridge from '../core/bridge';
import { message } from '../core/tracker';
import { keepEdits } from '../core/logic';
import { hostList } from '../core/remote';
import { t, fmt, onLangPref } from '../core/i18n';
import type { MessageKey } from '../core/messages';
import { hello, onConfig, s, tracker } from './store';
import type { Config } from './types';

// Settings form, one rule: a switch saves at once, by itself; what is typed (an address, a path, a port) waits for the
// save bar. A config message from the plugin never wipes values the user is still editing; "Saved" only once the plugin
// answered; on an error the typed values stay and a switch goes back to what is saved.
export const config = ref<Config | null>(null);
const DEFAULT_NAME = 'Anycubic Kobra X';
export const form = reactive({ host: '', name: DEFAULT_NAME, ffmpeg: '', cameraUrl: '', camera: true, leveling: true, vibration: true, flow: false, timelapse: false,
  spoolman: '', spoolmanAuto: true, usage: true, tagField: '', printDialog: true, rememberOptions: true,
  bridge: false, bridgePort: 8765, cloud: false, web: false, webBind: '127.0.0.1', webPort: 8780, webHosts: '' });
export const saving = ref(false);
/** The fields by their plugin names, as the page labels them (the save bar, a refused save). */
const FIELD: Record<string, MessageKey> = { host: 'conn.host', printer_name: 'conn.name', ffmpeg_path: 'camset.ffmpeg', camera_url: 'camset.url', spoolman_url: 'conn.sm',
  spoolman_tag_field: 'sm.tagField', bridge_port: 'bridge.port', web_bind: 'web.bind', web_port: 'web.port', web_hosts: 'web.hosts' };
export const fieldName = (key: string): string => (FIELD[key] ? t(FIELD[key]) : key);
/** The settings the plugin refused in the last save (its reply's `invalid`): their fields are marked until a save goes through. */
export const invalid = ref<string[]>([]);
export const bad = (key: string): boolean => invalid.value.includes(key);
/** A refused save in words: the fields by their labels when the plugin named them, else its own text. */
function notSaved(e: unknown): string {
  invalid.value = e instanceof bridge.ReplyError ? e.invalid : [];
  return t('settings.notSaved', { error: invalid.value.length ? t('settings.invalid', { fields: fmt.list(invalid.value.map(fieldName)) }) : message(e) });
}
/** A Spoolman address is set here or comes from Spooler: linking spools to slots needs one. */
// Over web access the address stays in OrcaSlicer: the config says only whether one is set (webaccess.remote_config).
export const spoolmanSet = computed(() => !!(config.value?.settings.spoolman_url || s.located?.spoolman_url || config.value?.spoolman_set));
let cameraApplied = false;

type Form = typeof form;
const fromSettings = (st: Record<string, any>): Form => ({
  host: st.host || '', name: st.printer_name || DEFAULT_NAME, ffmpeg: st.ffmpeg_path || '', cameraUrl: st.camera_url || '', camera: st.camera_enabled === true,
  leveling: st.auto_leveling !== false, vibration: st.vibration_compensation !== false, flow: st.flow_calibration === true,
  timelapse: st.timelapse === true, spoolman: st.spoolman_url || '',
  spoolmanAuto: st.spoolman_auto !== false, usage: st.spoolman_report_usage !== false, tagField: st.spoolman_tag_field || '',
  printDialog: st.print_dialog !== false, rememberOptions: st.remember_print_options !== false, bridge: st.bridge_enabled === true, bridgePort: Number(st.bridge_port) || 8765,
  cloud: st.cloud_enabled === true, web: st.web_enabled === true, webBind: st.web_bind || '127.0.0.1', webPort: Number(st.web_port) || 8780,
  webHosts: (Array.isArray(st.web_hosts) ? st.web_hosts : []).join(', ') });

const toSettings = (f: Form): Record<string, unknown> => ({
  host: f.host.trim(), printer_name: f.name.trim() || DEFAULT_NAME, ffmpeg_path: f.ffmpeg.trim(), camera_url: f.cameraUrl.trim(), camera_enabled: f.camera,
  auto_leveling: f.leveling, vibration_compensation: f.vibration, flow_calibration: f.flow, timelapse: f.timelapse, spoolman_url: f.spoolman.trim(),
  spoolman_auto: f.spoolmanAuto, spoolman_report_usage: f.usage, spoolman_tag_field: f.tagField.trim().toLowerCase(),
  print_dialog: f.printDialog, remember_print_options: f.rememberOptions, bridge_enabled: f.bridge, bridge_port: f.bridgePort,
  cloud_enabled: f.cloud, web_enabled: f.web, web_bind: f.webBind.trim(), web_port: f.webPort, web_hosts: hostList(f.webHosts) });

/** The switches: form field -> plugin name. Each is saved the moment it is flipped (saveSwitches). */
const SWITCHES: Partial<Record<keyof Form, string>> = { camera: 'camera_enabled', leveling: 'auto_leveling', vibration: 'vibration_compensation',
  flow: 'flow_calibration', timelapse: 'timelapse', spoolmanAuto: 'spoolman_auto', usage: 'spoolman_report_usage', printDialog: 'print_dialog',
  rememberOptions: 'remember_print_options', bridge: 'bridge_enabled', cloud: 'cloud_enabled', web: 'web_enabled' };
const INSTANT = new Set(Object.values(SWITCHES));
const differing = (): string[] => {
  const c = config.value;
  if (!c) return [];
  const saved = toSettings(fromSettings(c.settings)), now = toSettings(form);
  return Object.keys(now).filter(k => JSON.stringify(now[k]) !== JSON.stringify(saved[k]));   // web_hosts is a list
};
/** The settings typed here and not saved yet, by their plugin names (the save bar's; a switch is never among them). */
export const changed = computed(() => differing().filter(k => !INSTANT.has(k)));
export const dirty = computed(() => changed.value.length > 0);
/** Back to the saved values (the save bar's Discard). */
export function discard(): void {
  if (config.value && !saving.value) Object.assign(form, fromSettings(config.value.settings));
}

let flushing = false;
/** Save the switches that differ from what is saved, alone: nothing typed and not saved yet goes with them. */
async function saveSwitches(): Promise<void> {
  const c = config.value;
  if (!c || flushing || saving.value) return;
  const now = toSettings(form), keys = differing().filter(k => INSTANT.has(k));
  if (!keys.length) return;
  flushing = true;
  try {
    await bridge.request({ type: 'save_settings', settings: Object.fromEntries(keys.map(k => [k, now[k]])) });
    if (keys.includes('cloud_enabled')) void hello();   // the printer is reached another way now
  } catch (e) {
    tracker.notify('error', notSaved(e));
    const back = fromSettings((config.value ?? c).settings);
    Object.assign(form, Object.fromEntries((Object.keys(SWITCHES) as (keyof Form)[]).map(k => [k, back[k]])));
  } finally {
    flushing = false;
  }
  void saveSwitches();   // a switch flipped while this one was being saved
}

function fill(m: Config): void {
  const before = config.value && !saving.value ? fromSettings(config.value.settings) : null;
  config.value = m;
  if (!cameraApplied) { cameraApplied = true; s.camOn = m.settings.camera_enabled === true; }
  // Only what is typed and not saved yet stays: after a printer switch its address and name are the new printer's.
  if (!flushing) Object.assign(form, keepEdits({ ...form }, before, fromSettings(m.settings)));
}

export async function save(): Promise<void> {
  const c = config.value;
  if (!c || saving.value) return;
  saving.value = true;
  try {
    // only what differs from what is saved: an untouched field never overwrites the printer in use (review r4)
    const now = toSettings(form), keys = differing();
    const r = await bridge.request({ type: 'save_settings', settings: Object.fromEntries(keys.map(k => [k, now[k]])) });
    invalid.value = [];
    if (r?.connect_error) tracker.notify('error', t('settings.savedBut', { error: r.connect_error }));
    else tracker.notify('success', t('ok.settings'));
    void hello();
  } catch (e) {
    tracker.notify('error', notSaved(e));
  } finally {
    saving.value = false;
    void saveSwitches();   // a switch flipped while the typed fields were being saved
  }
}

export function installSettings(): () => void {
  onLangPref(value => bridge.post({ type: 'ui_language', value }));
  const offSwitches = watch(() => (Object.keys(SWITCHES) as (keyof Form)[]).map(k => form[k]).join(), () => void saveSwitches());
  const offConfig = onConfig(fill);
  return () => { offSwitches(); offConfig(); };
}
