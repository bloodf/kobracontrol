// What the printer photo shows on its four spools: pure rules, tested in tests/unit/figure.test.ts.
import { hexOf } from './logic.ts';

export interface FigureSlotIn { global_index: number; box_id: number; index: number; status: number; color: number[]; type: string;
  material_name?: string; spool_id: number | null; activity?: string }

/** A moving filament can leave status 5 temporarily. This never grants permission to use the slot. */
export function showsMaterial(sl: Pick<FigureSlotIn, 'status' | 'activity'>): boolean {
  return sl.status === 5 || (sl.status > 0 && (sl.activity === 'loading' || sl.activity === 'unloading'));
}
export interface FigureSpoolIn { id: number; material: string; colour?: string; colours?: string[] }
export interface FigureSpool {
  /** 1..4, left to right as numbered on the holder. */ n: number;
  /** Empty reel: no slot, or no filament in it. */ empty: boolean;
  /** "#rrggbb" bands of the winding; [] when nothing says the colour. */ colors: string[];
  material: string; active: boolean; source: 'spoolman' | 'ace' | 'empty';
}

/** "#rrggbb" from a Spoolman colour ("#AABBCC" or "AABBCC"); '' when it is not one. */
export function hexColour(raw: unknown): string {
  const m = typeof raw === 'string' ? /^#?([0-9a-f]{6})(?:[0-9a-f]{2})?$/i.exec(raw.trim()) : null;
  return m ? '#' + m[1].toLowerCase() : '';
}

/**
 * The four spools on the printer's own holder feed the print head (box -1), slot 1..4. With the head and an ACE
 * together the head reports three slots and the fourth spool is drawn empty; with no head box (ACE straight to the
 * printer) the first ACE unit's four slots stand in. The colour comes from the Spoolman spool bound to the slot, else from what the ACE reports.
 */
export function figureSpools(slots: readonly FigureSlotIn[], spools: readonly FigureSpoolIn[], bound: Record<number, number>, loaded: number): FigureSpool[] {
  const head = slots.filter(sl => sl.box_id < 0);
  const first = Math.min(...slots.map(sl => sl.box_id));
  const four = head.length ? head : slots.filter(sl => sl.box_id === first);
  return [0, 1, 2, 3].map(i => {
    const sl = four.find(slot => slot.index === i);
    if (!sl || !showsMaterial(sl)) return { n: i + 1, empty: true, colors: [], material: '', active: false, source: 'empty' as const };
    const id = bound[sl.global_index] ?? sl.spool_id;
    const sp = id == null ? undefined : spools.find(x => x.id === id);
    const multi = (sp?.colours ?? []).map(hexColour).filter(Boolean);
    const spColors = multi.length > 1 ? multi : [hexColour(sp?.colour)].filter(Boolean);
    const ace = hexOf(sl.color);
    return {
      n: i + 1, empty: false,
      colors: spColors.length ? spColors : ace ? [ace] : [],
      material: sp?.material || sl.material_name || sl.type || '',
      active: sl.global_index === loaded, source: sp ? 'spoolman' as const : 'ace' as const,
    };
  });
}

export type ColourName = 'black' | 'white' | 'grey' | 'red' | 'orange' | 'brown' | 'yellow' | 'green' | 'cyan' | 'blue' | 'purple' | 'pink';

/** A plain colour word for "#rrggbb", for screen readers; '' when it is not a colour. */
export function colourName(hex: string): ColourName | '' {
  const c = hexColour(hex);
  if (!c) return '';
  const [r, g, b] = [1, 3, 5].map(k => parseInt(c.slice(k, k + 2), 16) / 255);
  const max = Math.max(r, g, b), min = Math.min(r, g, b), l = (max + min) / 2, d = max - min;
  const s = d === 0 ? 0 : d / (1 - Math.abs(2 * l - 1));
  if (l < 0.15) return 'black';
  if (s < 0.15 || d < 0.08) return l > 0.85 ? 'white' : l < 0.25 ? 'black' : 'grey';
  const h = (max === r ? ((g - b) / d + 6) % 6 : max === g ? (b - r) / d + 2 : (r - g) / d + 4) * 60;
  if (h < 15 || h >= 345) return l > 0.7 ? 'pink' : 'red';
  if (h < 45) return l < 0.4 ? 'brown' : 'orange';
  if (h < 70) return l < 0.3 ? 'brown' : 'yellow';
  if (h < 165) return 'green';
  if (h < 195) return 'cyan';
  if (h < 255) return 'blue';
  if (h < 290) return 'purple';
  return 'pink';
}

/** Which picture the status card draws for a printer model code (profiles.py): the Kobra X photo with its spools, a
 *  bed slinger (Kobra 3, 3 V2, 3 Max, 3 Max V2, 4, the Kobra 2 series), an enclosed printer (Kobra S1, S1 Max), else a neutral
 *  printer for a model Kobra Control does not know. */
export type PrinterKind = 'kobra-x' | 'bed' | 'box' | 'generic';
const KINDS: Record<string, PrinterKind> = { 20030: 'kobra-x', 20024: 'bed', 20026: 'bed', 20027: 'bed', 20028: 'bed',
  20032: 'bed', 20021: 'bed', 20022: 'bed', 20023: 'bed', 20025: 'box', 20029: 'box' };
// The same models by name, for a printer whose model code is not known yet (before its first login) or not sent.
const BY_NAME: Record<string, string> = { 'kobra x': '20030', 'kobra 3': '20024', 'kobra 3 max': '20026', 'kobra 3 v2': '20027',
  'kobra 3 max v2': '20032', 'kobra 4': '20028', 'kobra s1': '20025', 'kobra s1 max': '20029', 'kobra 2 pro': '20021',
  'kobra 2 plus': '20022', 'kobra 2 max': '20023' };
export function printerKind(modeId: string | null | undefined, model?: string | null): PrinterKind {
  const byName = BY_NAME[modelLabel('', model).toLowerCase().replace(/\s*combo$/, '')];
  return KINDS[String(modeId ?? '')] ?? (byName ? KINDS[byName] : 'generic');
}

/** The model's name for under the picture: the profile's ("Anycubic Kobra 3 Max") without the brand, else the model
 *  the printer reports; '' with neither. */
export function modelLabel(profileName: string | null | undefined, model: string | null | undefined): string {
  const name = (profileName || model || '').replace(/\s+/g, ' ').trim();
  return name.replace(/^anycubic\s+(?=\S)/i, '');
}
