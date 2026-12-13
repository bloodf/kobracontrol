// Pure rules shared by the page and its unit tests (no DOM, no Vue).
export type TargetInput = { kind: 'empty' } | { kind: 'invalid' } | { kind: 'off' } | { kind: 'heat'; value: number };

/** A blank field is never 0; 0 typed explicitly means off; anything outside 0..max is refused. */
export function parseTarget(raw: unknown, max: number): TargetInput {
  if (raw === null || raw === undefined || (typeof raw === 'string' && raw.trim() === '')) return { kind: 'empty' };
  const v = typeof raw === 'number' ? raw : Number(String(raw).replace(',', '.'));
  if (!Number.isFinite(v) || v < 0 || v > max) return { kind: 'invalid' };
  const value = Math.round(v);
  return value === 0 ? { kind: 'off' } : { kind: 'heat', value };
}

/** A whole number inside min..max, or null (blank, text, out of range). */
export function parseWhole(raw: unknown, min: number, max: number): number | null {
  if (raw === null || raw === undefined || (typeof raw === 'string' && raw.trim() === '')) return null;
  const v = typeof raw === 'number' ? raw : Number(String(raw).replace(',', '.'));
  return Number.isFinite(v) && v >= min && v <= max ? Math.round(v) : null;
}

export const family = (t: unknown): string => ((String(t ?? '').match(/[A-Za-z]+/) || [''])[0]).toUpperCase();

/** "#RRGGBB" for a slot colour [r, g, b]; '' when the colour is missing or malformed. */
export function hexOf(color: unknown): string {
  if (!Array.isArray(color) || color.length < 3) return '';
  const parts = color.slice(0, 3).map(c => Math.max(0, Math.min(255, Math.round(Number(c)))));
  return parts.some(Number.isNaN) ? '' : '#' + parts.map(c => c.toString(16).padStart(2, '0')).join('');
}

export interface SlotLike { global_index: number; box_id: number; index: number }
export interface SlotGroup<T extends SlotLike> { boxId: number; slots: T[] }

/** Slots grouped by the box that holds them: ACE units by id, then the spool holder (box -1), as OrcaSlicer numbers its units. */
export function groupSlots<T extends SlotLike>(slots: readonly T[]): SlotGroup<T>[] {
  const groups = new Map<number, T[]>();
  for (const sl of slots) groups.set(sl.box_id, [...(groups.get(sl.box_id) ?? []), sl]);
  const order = (boxId: number) => (boxId < 0 ? Number.MAX_SAFE_INTEGER : boxId);
  return [...groups.entries()].sort((a, b) => order(a[0]) - order(b[0])).map(([boxId, list]) => ({ boxId, slots: [...list].sort((a, b) => a.index - b.index) }));
}

/** Object names a print can skip: the printer's objects minus those already skipped (anything but strings is dropped). */
export function skippable(objects: unknown, skipped: unknown): string[] {
  const names = (v: unknown): string[] => (Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string' && x !== '') : []);
  const done = names(skipped);
  return [...new Set(names(objects))].filter(n => !done.includes(n));
}

export interface PlateItem { name: string; n: number; points: string; x: number; y: number; skipped: boolean }
/** The skip preview: box is the SVG viewBox, bed the plate's outline ('' unknown), label the number's font size, numbers
 *  every object's number (outline or not) for the list beside the picture. */
export interface PlatePreview { box: number[]; bed: string; items: PlateItem[]; label: number; numbers: Record<string, number> }

const xy = (v: unknown): number[] | null => (Array.isArray(v) && v.length === 2 && v.every(n => typeof n === 'number' && Number.isFinite(n)) ? v as number[] : null);
const ring = (v: unknown): number[][] | null => {
  const pts = Array.isArray(v) ? v.map(xy) : [];
  return pts.length >= 3 && pts.every(Boolean) ? pts as number[][] : null;
};

/** The top-down plate picture of the running print's objects (GitHub #205): cmd_objects' printer names, the skipped
 *  ones and the outlines read from the G-code Kobra Control sent. Numbered in the printer's order; the printer's Y
 *  points to the back, so it is flipped for the SVG (front at the bottom). null when no object has an outline. */
export function platePreview(objects: unknown, skipped: unknown, shapes: unknown, bed: unknown): PlatePreview | null {
  const names = skippable(objects, []);
  const done = skippable(skipped, []);
  const numbers = Object.fromEntries(names.map((n, i) => [n, i + 1]));
  const known = (shapes && typeof shapes === 'object' ? shapes : {}) as Record<string, { center?: unknown; polygon?: unknown }>;
  const drawn = names.flatMap(name => { const poly = ring(known[name]?.polygon); return poly ? [{ name, poly, center: xy(known[name]?.center) }] : []; });
  if (!drawn.length) return null;
  const plate = ring(bed);
  const all = [...(plate ?? []), ...drawn.flatMap(o => o.poly)];
  // reduce, not Math.min(...): up to 65k points would pass WebKit's argument limit
  const [minX, maxX, minY, maxY] = all.reduce(([a, b, c, d], [x, y]) => [Math.min(a, x), Math.max(b, x), Math.min(c, y), Math.max(d, y)],
    [Infinity, -Infinity, Infinity, -Infinity]);
  const span = Math.max(maxX - minX, maxY - minY) || 1;
  const pad = span * 0.02;
  const flip = (p: number[]) => [p[0], minY + maxY - p[1]];
  const path = (pts: number[][]) => pts.map(p => flip(p).join(',')).join(' ');
  const items = drawn.map(({ name, poly, center }) => {
    const [x, y] = flip(center ?? [poly.reduce((a, p) => a + p[0], 0) / poly.length, poly.reduce((a, p) => a + p[1], 0) / poly.length]);
    return { name, n: numbers[name], points: path(poly), x, y, skipped: done.includes(name) };
  });
  return { box: [minX - pad, minY - pad, maxX - minX + 2 * pad, maxY - minY + 2 * pad], bed: plate ? path(plate) : '', items, label: span * 0.04, numbers };
}

/** A thumbnail as an image source: a data URL as is, bare base64 as PNG, anything else nothing. */
export function thumbSrc(raw: unknown): string {
  if (typeof raw !== 'string' || !raw) return '';
  if (raw.startsWith('data:image/')) return raw;
  return /^[A-Za-z0-9+/=\s]+$/.test(raw) ? `data:image/png;base64,${raw.replace(/\s+/g, '')}` : '';
}

/** Spool id bound to each slot, preferring the live status over the stock view. */
export function boundSlots(live: Record<number, number | null>, fromStock: Record<string, number>): Record<number, number> {
  const out: Record<number, number> = Object.fromEntries(Object.entries(fromStock).map(([k, v]) => [Number(k), v]));
  for (const [k, v] of Object.entries(live)) { if (v != null) out[Number(k)] = v; else delete out[Number(k)]; }
  return out;
}

/** A status with the links being written (slot -> spool id, null: unlinked) shown on its slots; the same object when none. */
export function withPendingLinks<T extends { slots?: Array<{ global_index: number; spool_id: number | null }> }>(data: T, pending: ReadonlyMap<number, number | null>): T {
  if (!pending.size || !data?.slots) return data;
  return { ...data, slots: data.slots.map(sl => (pending.has(sl.global_index) ? { ...sl, spool_id: pending.get(sl.global_index) ?? null } : sl)) };
}

export type FileSort = 'newest' | 'oldest' | 'name' | 'largest';
/** The printer's files matching `q` (name, case-insensitive), in the chosen order; the input is not changed. */
export function listFiles<T extends { name: string; size: number; timestamp: number }>(files: readonly T[], q: string, sort: FileSort): T[] {
  const needle = q.trim().toLowerCase();
  const out = files.filter(f => !needle || f.name.toLowerCase().includes(needle));
  const by: Record<FileSort, (a: T, b: T) => number> = {
    newest: (a, b) => b.timestamp - a.timestamp,
    oldest: (a, b) => a.timestamp - b.timestamp,
    name: (a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: 'base', numeric: true }),
    largest: (a, b) => b.size - a.size,
  };
  return out.sort(by[sort]);
}

/** A video's length as m:ss (h:mm:ss from an hour on); '' when it has none. */
export function clipLength(seconds: unknown): string {
  if (typeof seconds !== 'number' || !Number.isFinite(seconds) || seconds <= 0) return '';
  const s = Math.max(1, Math.round(seconds)), h = Math.floor(s / 3600), two = (n: number) => String(n).padStart(2, '0');
  return (h ? `${h}:${two(Math.floor((s % 3600) / 60))}` : `${Math.floor(s / 60)}`) + `:${two(s % 60)}`;
}

/** A SHA-256 hex fingerprint as AB:CD:...; anything else unchanged. */
export function fingerprintText(hex: string): string {
  return /^(?:[0-9a-f]{2})+$/i.test(hex) ? hex.toUpperCase().match(/../g)!.join(':') : hex;
}

/** Unix time a running print should end: the printer's remaining time from its last report; null when unknown
 * (not printing, still preparing, no remaining time). */
export function finishAt(st: { state: string; preparing: boolean; remaining_s: number; updated_at: number } | null | undefined,
  now: number): number | null {
  if (!st || st.state !== 'printing' || st.preparing || !(st.remaining_s > 0)) return null;
  return (st.updated_at > 0 ? st.updated_at : now) + st.remaining_s;
}

/** What a heater is doing, from its reading and target: null when it can't be told (no target or no reading). */
export type HeaterPhase = 'heating' | 'target' | 'cooling' | 'off';
export function heaterPhase(temp: number | null | undefined, target: number | null | undefined): HeaterPhase | null {
  if (typeof target !== 'number' || !Number.isFinite(target)) return null;
  if (target <= 0) return 'off';
  if (typeof temp !== 'number' || !Number.isFinite(temp)) return null;
  const d = temp - target;
  return Math.abs(d) <= 2 ? 'target' : d < 0 ? 'heating' : 'cooling';
}

/** Over Anycubic Cloud with no Rinkhals on the LAN: no moves (a Cloud + Rinkhals printer moves over Rinkhals). */
export const cloudOnly = (st: { transport?: string; rinkhals_host?: string } | null | undefined): boolean =>
  st?.transport === 'cloud' && !st.rinkhals_host;

/** A config from the plugin over a form being edited: what the user changed since `before` (the config the form was
 *  filled from) stays, every other field follows `next` (another printer's address and name after a switch). */
export function keepEdits<T extends Record<string, unknown>>(form: T, before: T | null, next: T): T {
  if (!before) return { ...next };
  return Object.fromEntries(Object.keys(next).map(k => [k, form[k] !== before[k] ? form[k] : next[k]])) as T;
}
