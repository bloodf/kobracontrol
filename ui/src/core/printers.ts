// Settings > Printers as the plugin stores it (settings.py clean_printers): [{id, name, host, cloud}], one in use
// (active_printer). An empty list is one printer, as before: the address and name under Connection. Pure functions only.
export interface SavedPrinter { id: string; name: string; host: string; cloud: string; camera_url?: string }
export interface FoundPrinter { host: string; name: string; cloud: string }
export const MAX_PRINTERS = 16;

/** A short id no saved printer has yet (letters and digits: the plugin refuses anything else). */
export function newId(list: SavedPrinter[], random: () => number = Math.random): string {
  for (;;) {
    const id = Math.floor(random() * 36 ** 6).toString(36).padStart(6, '0');
    if (!list.some(p => p.id === id)) return id;
  }
}

/** The address as stored: no spaces, no scheme or path ("http://10.0.0.5/x" -> "10.0.0.5"). */
export function cleanHost(text: string): string {
  return text.trim().replace(/^[a-z]+:\/\//i, '').split('/')[0].replace(/\s+/g, '');
}

/** One spelling of an address, as the plugin compares them (settings.py host_key): "HTTP://10.0.0.5:80/x" -> "10.0.0.5". */
export function hostKey(host: string): string {
  const text = host.trim().replace(/^"+|"+$/g, '').toLowerCase().split('://').pop()!.split('/')[0];
  if (text.startsWith('[')) return text.slice(1).split(']')[0];
  return text.split(':').length === 2 ? text.split(':')[0] : text;
}

/** Same printer: the same cloud printer, or the same address (the plugin keeps each only once: clean_printers). */
export const samePrinter = (a: { host: string; cloud: string }, b: { host: string; cloud: string }) =>
  (!!a.cloud && a.cloud === b.cloud) || (!!hostKey(a.host) && hostKey(a.host) === hostKey(b.host));

/** The list with entry added. The first add also keeps the printer used until now (current), and it stays in use. */
export function addPrinter(list: SavedPrinter[], entry: Omit<SavedPrinter, 'id'>, current: Omit<SavedPrinter, 'id'> | null)
  : { list: SavedPrinter[]; active: string | null } {
  let out = [...list], active: string | null = null;
  if (!out.length && current && (current.host || current.cloud) && !samePrinter(current, entry)) {
    const first = { ...current, id: newId(out) };
    out = [first];
    active = first.id;
  }
  if (out.some(p => samePrinter(p, entry))) return { list: out, active };
  const added = { ...entry, id: newId(out) };
  return { list: [...out, added], active: active ?? (list.length ? null : added.id) };
}

/** The list without id; the printer in use moves to the first one left ('' when none is left). */
export function removePrinter(list: SavedPrinter[], active: string, id: string): { list: SavedPrinter[]; active: string } {
  const out = list.filter(p => p.id !== id);
  return { list: out, active: active === id || !out.some(p => p.id === active) ? out[0]?.id ?? '' : active };
}

export type EditError = 'name' | 'address' | 'empty';
/** The list with printer id's name and address changed (Settings > Printers > Edit). The id, the cloud printer id and
 *  the printer in use stay. cloudLabel: what the list shows as a cloud printer's address; left as is, it changes nothing.
 *  An error instead when the address is empty (a printer with no cloud id), or another printer has the name or address. */
export function editPrinter(list: SavedPrinter[], id: string, edit: { name: string; address: string }, cloudLabel = '')
  : { list: SavedPrinter[] } | { error: EditError } {
  const me = list.find(p => p.id === id);
  if (!me) return { list };
  const name = edit.name.replace(/\s+/g, ' ').trim() || me.name;
  const typed = edit.address.trim();
  const host = typed === cloudLabel && me.cloud ? me.host : cleanHost(typed);
  if (!host && !me.cloud) return { error: 'empty' };
  const others = list.filter(p => p.id !== id);
  if (others.some(p => p.name.toLowerCase() === name.toLowerCase())) return { error: 'name' };
  if (host && others.some(p => samePrinter(p, { host, cloud: '' }))) return { error: 'address' };
  return { list: list.map(p => (p.id === id ? { ...p, name, host } : p)) };
}

/** What the network and the cloud found that is not saved yet. */
export const quickAdds = (found: FoundPrinter[], list: SavedPrinter[]): FoundPrinter[] =>
  found.filter(f => !list.some(p => samePrinter(p, f)));
