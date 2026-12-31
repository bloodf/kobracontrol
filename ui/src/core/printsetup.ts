// The print dialog's rules on the page, the same as the plugin's (src/kobracontrol/printsetup.py check): the plugin
// checks the answer again, so these only decide what the page shows and whether Print is enabled.
// family / material: the material family and normalised name as the plugin reckons them (ace.material_family,
// ace.normalize_material), so both sides judge alike.
export interface PdFilament { index: number; colour: string; type: string; family: string; material: string; grams: number;
  /** The normalised type OrcaSlicer sent, when the plugin matches the filament as its preset's variant instead
   *  ("PLA" of a Generic PLA Matte preset matched as "PLA MATTE"). */ sent_material?: string }
export interface PdSlot { tray: number; global_index: number; box_id: number; index: number; type: string; family: string; material: string;
  colour: string; usable: boolean; spool: string; /** Filament left, 0..1 (Spoolman, else the ACE's percentage); null when unknown. */ fraction?: number | null;
  /** An untagged slot of a bare type ("PLA" for any spool the ACE has no tag for): it tells no variant. */ loose?: boolean }
export interface PdIssue { id: string; kind: 'none' | 'empty' | 'material' | 'variant' | 'colour'; f: number; tray: number }

const same = (a: string, b: string) => !a || !b || a === b;
/** The material a filament is matched as in a slot (printsetup._matched): what OrcaSlicer sent for a loose slot. */
const matched = (f: PdFilament, s: PdSlot): string => (s.loose && f.sent_material !== undefined ? f.sent_material : f.material);
/** Only the same filament family can be chosen for a filament (an empty material matches anything). */
export const sameFamily = (f: PdFilament, s: PdSlot): boolean => same(f.family, s.family);

/** blocking (Print off): no usable slot, or another material family; warnings ("use anyway"): same family, another
 *  kind (PLA in a PLA Silk slot); hints: another colour, by the plugin's verdict: colourFar lists the
 *  "<filament index>:<tray>" pairs whose colours differ (printsetup.colour_far, filmatch.delta_e). */
export function checkChoice(filaments: readonly PdFilament[], slots: readonly PdSlot[], trays: Record<string, number>,
  colourFar: readonly string[] = []) {
  const blocking: PdIssue[] = [], warnings: PdIssue[] = [], hints: PdIssue[] = [];
  for (const f of filaments) {
    const tray = trays[String(f.index)] ?? -1;
    const item = (kind: PdIssue['kind']): PdIssue => ({ id: `${kind}:${f.index}:${tray}`, kind, f: f.index, tray });
    const slot = tray >= 0 ? slots.find(s => s.tray === tray) : undefined;
    if (tray < 0) blocking.push(item('none'));
    else if (!slot || !slot.usable) blocking.push(item('empty'));
    else if (!sameFamily(f, slot)) blocking.push(item('material'));
    else if (!same(matched(f, slot), slot.material)) warnings.push(item('variant'));
    else if (colourFar.includes(`${f.index}:${slot.tray}`)) hints.push(item('colour'));
  }
  return { blocking, warnings, hints };
}

/** One key for a set of warnings: a confirmation belongs to exactly that set. */
export const issueKey = (issues: readonly PdIssue[]): string => issues.map(i => i.id).sort().join('|');

/** file_print's trays and filaments, indexed by project filament (printsetup.tray_list's shape); -1 where none is chosen. */
export function trayList(filaments: readonly PdFilament[], trays: Record<string, number>) {
  const size = Math.max(0, ...filaments.map(f => f.index + 1));
  const ids: number[] = Array.from({ length: size }, () => -1);
  const fils = Array.from({ length: size }, () => ({ colour: '#FFFFFF', type: '' }));
  for (const f of filaments) { ids[f.index] = trays[String(f.index)] ?? -1; fils[f.index] = { colour: f.colour, type: f.type }; }
  return { trays: ids, filaments: fils };
}
