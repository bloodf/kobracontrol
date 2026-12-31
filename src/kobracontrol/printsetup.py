"""Kobra Control's own print dialog, opened when OrcaSlicer's Print is pressed for a Kobra X: which slot each
project filament prints from, and the print options. What the page shows is built here and what it answers is
checked here, so nothing the page sends is trusted as is. Free of the `orca` module."""

import base64
import json
import math
import os
import re
import xml.etree.ElementTree as ET
import zipfile

import ace
import gcode_check
import kobra
import spoolman
from filmatch import DELTA_E_FAR, GENERIC_IDS, delta_e, fillers
from i18n import tr
from projectsync import preset_label

OPTIONS = ("auto_leveling", "vibration_compensation", "flow_calibration", "timelapse")
FEATURES = {"auto_leveling": "auto_leveling_support", "vibration_compensation": "vibration_compensation_support",
            "flow_calibration": "flow_calibration_support", "timelapse": "camera_timelapse_support"}
UNTESTED = ("flow_calibration", "timelapse")   # sent only when the Kobra Control setting is on (jobs.job_task)
COLOUR_FAR = DELTA_E_FAR  # delta_e above which a slot's colour "differs" from the filament's (was plain RGB 0.25)
THUMB_MAX = 512 * 1024   # bytes: a larger plate image is left out of the dialog
INFO_MAX = 8 * 1024 * 1024
MEMORY_MAX = 16          # printers whose last choices are remembered


class Cancelled(Exception):
    pass


# ---------------------------------------------------------------------- the sliced plate

def plate_summary(path, plate_index=1):
    """{"thumbnail": base64 PNG or "", "seconds": int, "grams": float, "metres": float, "filaments": {index: {"type", "colour",
    "grams"}}} from a sliced .3mf; empty values for a plain .gcode or anything unreadable. Never raises."""
    out = {"thumbnail": "", "seconds": 0, "grams": 0.0, "metres": 0.0, "filaments": {}, "virtual": []}
    plate = int(plate_index) if str(plate_index).isdigit() and int(plate_index) > 0 else 1
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            png = "Metadata/plate_%d.png" % plate
            if png in names and z.getinfo(png).file_size <= THUMB_MAX:
                out["thumbnail"] = base64.b64encode(z.read(png)).decode("ascii")
            project = _zip_project_settings(z)
            out["virtual"] = virtual_slots(project.get("filament_is_mixed"))
            presets = _split_list(project.get("filament_settings_id"))
            fids = _split_list(project.get("filament_ids") or project.get("filament_id"))
            info = "Metadata/slice_info.config"
            if info in names and z.getinfo(info).file_size <= INFO_MAX:
                _read_slice_info(ET.fromstring(z.read(info)), plate, out, presets, fids)
    except (OSError, zipfile.BadZipFile, ET.ParseError, ValueError, KeyError, RecursionError, AttributeError):
        pass
    return _physical(out)


_GENERIC_BY_ID = {fid: kind for kind, fid in GENERIC_IDS.items()}


def _next_to_pla(word):
    """A variant word that is also a colour name ("Metal Grey", "Galaxy Black", "Wood Brown") counts only right next
    to "PLA" ("PLA Metal", "Marble PLA"), never alone."""
    return re.compile(r"\bpla[\s_-]+%s\b|\b%s[\s_-]+pla\b" % (word, word), re.I)


_PRESET_VARIANTS = {
    "PLA": (
        ("PLA High Speed", re.compile(r"\b(?:high[\s_-]*speed|(?:pla[\s_-]*hs|hs[\s_-]*pla))\b", re.I)),
        ("PLA Matte", re.compile(r"\bmatte\b", re.I)),
        ("PLA Silk", re.compile(r"\bsilk\b", re.I)),
        ("PLA+", re.compile(r"(?<![a-z0-9])pla\s*\+(?![a-z0-9])|\b(?:pla[\s_-]*plus|plus[\s_-]*pla)\b", re.I)),
        ("PLA Marble", _next_to_pla("marble")),
        ("PLA Glow", _next_to_pla("glow")),
        ("PLA Galaxy", _next_to_pla("galaxy")),
        ("PLA Metal", _next_to_pla("metal")),
        ("PLA Wood", _next_to_pla("wood")),
        ("PLA SE", re.compile(r"\bpla[\s_-]+se\b", re.I)),
    ),
    "PETG": (
        ("PETG+", re.compile(r"(?<![a-z0-9])petg\s*\+(?![a-z0-9])|\b(?:petg[\s_-]*plus|plus[\s_-]*petg)\b", re.I)),
    ),
    "ABS": (
        ("ABS+", re.compile(r"(?<![a-z0-9])abs\s*\+(?![a-z0-9])|\b(?:abs[\s_-]*plus|plus[\s_-]*abs)\b", re.I)),
    ),
}
_LIST_FIELD = re.compile(r'(?:\s*"((?:[^"\\]|\\.)*)"\s*|([^;"]*));')
_LIST_ESCAPES = {r'\"': '"', r"\\": "\\", r"\n": "\n", r"\r": "\r"}


def _split_list(value):
    """Items of an OrcaSlicer settings list (JSON list or ';'-joined text, quoted when needed), keeping positions."""
    if isinstance(value, list):
        return [str(v or "").strip() for v in value]
    text = "" if value is None else str(value)
    if not text:
        return []
    if '"' not in text:
        return [item.strip() for item in text.split(";")]
    text += ";"
    out, pos = [], 0
    while pos < len(text):
        m = _LIST_FIELD.match(text, pos)
        if not m:
            return out + [""] * text.count(";", pos)
        quoted, plain = m.groups()
        out.append(plain.strip() if quoted is None else re.sub(r"\\.", lambda e: _LIST_ESCAPES.get(e[0], e[0]), quoted))
        pos = m.end()
    return out


def _bare_family(typ):
    fam = ace.material_family(typ)
    return fam if typ and ace.normalize_material(typ) == fam else ""


def refine_material(base_type, *names, filament_id=""):
    """Refine a bare slicer filament_type ('PLA', 'PETG', 'ABS') from its preset id or preset/spool name when
    OrcaSlicer folds the variant ('PLA Matte', 'PLA High Speed', 'PLA+', 'PLA Silk', ...) into the base polymer.
    Already-specific types ('PLA-CF', 'PLA+', 'PLA Matte') and names carrying CF/GF fillers stay untouched."""
    typ = str(base_type or "").strip()
    fam = _bare_family(typ)
    if not fam:
        return typ
    by_id = _GENERIC_BY_ID.get(str(filament_id or "").strip(), "")
    if by_id and ace.material_family(by_id) == fam and not fillers(by_id) and not _bare_family(by_id):
        return by_id
    for raw in names:
        label = preset_label(raw)
        if not label or fillers(label):
            continue
        for kind, pattern in _PRESET_VARIANTS.get(fam, ()):
            if pattern.search(label):
                return kind
    return typ


def virtual_slots(flags):
    """0-based indexes of the virtual (mixed) filaments in a filament_is_mixed value: '0,0,1' or ['0', '0', '1']."""
    flags = re.split("[,;]", flags) if isinstance(flags, str) else flags if isinstance(flags, list) else []
    return [i for i, f in enumerate(flags) if f is True or str(f).strip() == "1"]


def _zip_project_settings(z):
    try:
        with z.open("Metadata/project_settings.config") as f:
            raw = f.read(INFO_MAX + 1)
        data = json.loads(raw) if len(raw) <= INFO_MAX else None
        return data if isinstance(data, dict) else {}
    except (KeyError, ValueError, AttributeError, RecursionError, OSError, zipfile.BadZipFile):
        return {}


def zip_virtual(z):
    """virtual_slots of a .3mf's project settings: [] when they are absent, over INFO_MAX or not JSON, so an optional,
    damaged file never costs the slice info."""
    return virtual_slots(_zip_project_settings(z).get("filament_is_mixed"))


def _physical(out):
    """A mixed project's summary keeps only the physical filaments the slice used, by index: never a virtual slot (it
    prints through its components, whose grams already hold its share) and, when the slice told the grams, none at 0 g."""
    if out["virtual"]:
        out["filaments"] = {i: f for i, f in out["filaments"].items()
                            if i not in out["virtual"] and (f["grams"] > 0 or not out["grams"])}
    return out


GCODE_HEAD = 1024 * 1024   # the header and the preview pictures (gcode_check.HEAD)
GCODE_TAIL = 256 * 1024    # the statistics and the settings block
_GCODE_VALUE = re.compile(r"^;[ \t]*([^=\n]+?)[ \t]*=[ \t]*(.*?)[ \t]*$", re.M)
_THUMB = re.compile(r"^;[ \t]*thumbnail begin \d+x\d+ \d+[ \t]*\n(.*?)^;[ \t]*thumbnail end", re.M | re.S)
_DURATION = re.compile(r"(\d+)\s*([dhms])")
_USED = re.compile(r"^;[ \t]*filament:[ \t]*(\d[\d, \t]*)", re.M)


def _seconds(text):
    """'1d 2h 3m 4s' -> seconds."""
    unit = {"d": 86400, "h": 3600, "m": 60, "s": 1}
    return sum(int(n) * unit[u] for n, u in _DURATION.findall(text or ""))


def gcode_summary(path):
    """plate_summary's answer from a plain G-code file (OrcaSlicer's print-host upload, before it is sent): the PNG
    preview, the time, the grams and metres, and each used filament's type and colour from the header, the
    statistics and settings block. Kobra X change commands or a custom profile's tool sequence can add an
    optional "kobra_x" estimate. The original slice statistics stay unchanged."""
    out = {"thumbnail": "", "seconds": 0, "grams": 0.0, "metres": 0.0, "filaments": {}, "virtual": []}
    try:
        with open(path, "rb") as f:
            size = os.fstat(f.fileno()).st_size
            head = f.read(GCODE_HEAD)
            if size > GCODE_HEAD + GCODE_TAIL:
                f.seek(size - GCODE_TAIL)
            tail = f.read(GCODE_TAIL)
    except OSError:
        return out
    text = (head + b"\n" + tail).decode("utf-8", "replace")
    values = {}
    for key, value in _GCODE_VALUE.findall(text):
        values.setdefault(key.strip(), value)
    pictures = [m.group(1) for m in _THUMB.finditer(head.decode("utf-8", "replace"))]
    data = max(("".join(line.lstrip("; ").strip() for line in p.splitlines()) for p in pictures), key=len, default="")
    if data and len(data) * 3 // 4 <= THUMB_MAX:
        out["thumbnail"] = data
    out["seconds"] = _seconds(values.get("estimated printing time (normal mode)", ""))
    grams = [max(0.0, _num(g)) for g in values.get("filament used [g]", "").split(",") if g.strip()]
    metres = [max(0.0, _num(m)) / 1000 for m in values.get("filament used [mm]", "").split(",") if m.strip()]
    types = _split_list(values.get("filament_type"))   # a type with a space is quoted: "PLA Flex";PLA
    colours = [c.strip() for c in values.get("filament_colour", "").split(";")]
    presets = _split_list(values.get("filament_settings_id"))
    fids = _split_list(values.get("filament_ids") or values.get("filament_id"))
    out["virtual"] = virtual_slots(values.get("filament_is_mixed"))
    skip = set(out["virtual"])   # a virtual slot's share is in its components' grams: never counted twice
    out["grams"] = round(sum(g for i, g in enumerate(grams) if i not in skip), 2)
    out["metres"] = sum(m for i, m in enumerate(metres) if i not in skip)
    named = _USED.search(text)   # "; filament: 1,3,4" the physical filaments the slice used, 1-based, never a virtual slot
    named = {int(n) - 1 for n in re.findall(r"\d+", named.group(1)) if len(n) < 5 and int(n) > 0} \
        if named and out["virtual"] else set()
    for i, typ in enumerate(types if any(types) else []):
        used = grams[i] if i < len(grams) else 0.0
        if (used > 0) if grams else (not named or i in named):
            out["filaments"][i] = _sliced(typ, colours[i] if i < len(colours) else "", used,
                                          presets[i] if i < len(presets) else "", fids[i] if i < len(fids) else "")
    estimate = gcode_check.swap_estimate(path, values, out["seconds"], out["grams"], out["metres"], skip)
    if estimate:
        out["kobra_x"] = estimate
    return _physical(out)


# ---------------------------------------------------------------------- the choice, handed to the upload bridge
# Print setup runs while OrcaSlicer slices (KobraPrintSetup); the upload comes later, on the bridge's thread. The choice
# travels in the G-code itself as one comment line at its end, so the two share no state.

SETUP_MARK = "; kobracontrol_setup = "
SETUP_TAIL = 64 * 1024     # bytes at the end of an upload where the line is looked for


def setup_line(choice):
    """The comment line carrying a print setup choice (a JSON object)."""
    return SETUP_MARK + json.dumps(choice, separators=(",", ":"), sort_keys=True) + "\n"


def read_setup(path):
    """The choice setup_line wrote at the end of a G-code file, None when there is none or it can't be read."""
    try:
        with open(path, "rb") as f:
            size = os.fstat(f.fileno()).st_size
            f.seek(max(0, size - SETUP_TAIL))
            tail = f.read().decode("utf-8", "replace")
    except OSError:
        return None
    at = tail.rfind(SETUP_MARK)
    if at < 0:
        return None
    try:
        choice = json.loads(tail[at + len(SETUP_MARK):].split("\n", 1)[0])
    except ValueError:
        return None
    return choice if isinstance(choice, dict) else None


def _num(text, kind=float):
    try:
        value = float(text)
        return kind(value) if math.isfinite(value) else kind(0)
    except (TypeError, ValueError, OverflowError):
        return kind(0)


def mixed_ids(p):
    """0-based ids of a slice_info plate's <mixed_filament id="n" components=".."/> nodes (bbs_3mf.cpp: 1-based id, apart
    from the <filament> ones): the slice's own word for a virtual slot, whatever the project settings say. The recipe is not read."""
    return {i for i in (_num(m.get("id"), int) - 1 for m in p.iter("mixed_filament")) if i >= 0}


def _sliced(typ, colour, grams, preset="", filament_id=""):
    """A plate filament: the type OrcaSlicer wrote, and "variant" when its preset names one OrcaSlicer folds into it
    ("Generic PLA Matte" is filament_type "PLA"). Only the variant is matched; the type is what the print is sent with."""
    out = {"type": typ, "colour": colour, "grams": grams}
    variant = refine_material(typ, preset, filament_id=filament_id)
    if variant != typ.strip():
        out["variant"] = variant
    return out


def _read_slice_info(root, plate, out, presets=(), fids=()):
    for p in root.iter("plate"):
        meta = {m.get("key"): m.get("value") for m in p.iter("metadata")}
        if meta.get("index") != str(plate):
            continue
        out["seconds"] = max(0, _num(meta.get("prediction"), int))
        out["grams"] = max(0.0, _num(meta.get("weight")))
        out["virtual"] = sorted({*out["virtual"], *mixed_ids(p)})
        total = 0.0
        for f in p.iter("filament"):
            index = _num(f.get("id"), int) - 1
            if index >= 0:
                grams = max(0.0, _num(f.get("used_g")))
                out["filaments"][index] = _sliced(str(f.get("type") or ""), str(f.get("color") or ""), grams,
                                                  presets[index] if index < len(presets) else "",
                                                  (fids[index] if index < len(fids) else "") or str(f.get("tray_info_idx") or ""))
                if index not in out["virtual"]:   # a virtual slot's share is in its components': never counted twice
                    total += grams
                    out["metres"] += max(0.0, _num(f.get("used_m")))
        if out["virtual"] and total:
            out["grams"] = round(total, 2)
        return


def job_filaments(trays, described, plate):
    """The project filaments this print uses: [{"index", "colour", "type", "family", "grams"}]. OrcaSlicer's dialog chose a
    tray for each one it prints (described: its ams_mapping_info); with no tray chosen at all, the plate's own
    filament list (slice_info) is used."""
    # a mixed project: the slice's physical filaments, whichever OrcaSlicer mapped
    wanted = (plate.get("virtual") and sorted(plate["filaments"])) or [i for i, t in enumerate(trays) if t >= 0] \
        or sorted(plate["filaments"])
    out = []
    for i in wanted:
        sliced = plate["filaments"].get(i, {})
        told = described[i] if i < len(described) else {}
        colour = hex6(told.get("colour")) or hex6(sliced.get("colour")) or "#FFFFFF"
        told_type = str(told.get("type") or "")
        variant = str(sliced.get("variant") or sliced.get("type") or "")
        # OrcaSlicer's dialog tells the plain "PLA" of a PLA Matte preset: the slice's variant of it is matched instead
        refine = told_type and variant and same_family(told_type, variant) and _bare_family(told_type) and not _bare_family(variant)
        typ = variant if refine else told_type or variant
        sent = told_type or str(sliced.get("type") or "")
        out.append({"index": i, "colour": colour, "type": typ, "family": ace.material_family(typ),
                    "material": ace.normalize_material(typ) if typ else "",
                    "grams": round(sliced.get("grams", 0.0), 2),
                    **({"sent": sent, "sent_material": ace.normalize_material(sent) if sent else ""} if sent != typ else {})})
    return out


def physical_trays(trays, plate, strict=False):
    """trays without a mixed project's virtual slots: they print from their components' slots, so none of their own.
    strict (no dialog to ask): raises when a tray is chosen and a physical filament the slice used has none, its
    slot would be lost."""
    virtual = plate.get("virtual", ())
    out = [-1 if i in virtual else t for i, t in enumerate(trays)]
    for i in plate["filaments"] if strict and virtual and max(out, default=-1) >= 0 else ():
        if i >= len(out) or out[i] < 0:
            raise kobra.KobraError(tr("filament %d has no usable slot; nothing was sent") % (i + 1))
    return out


# ---------------------------------------------------------------------- matching

def hex6(text):
    """'#RRGGBB' from '#RRGGBB', 'RRGGBB' or 'RRGGBBAA'; '' when invalid."""
    rgba = ace._parse_hex(text)
    return "#%02X%02X%02X" % tuple(rgba[:3]) if rgba else ""


def _hex(c):
    """'#RRGGBB' for a '#RRGGBB'-ish text or [r, g, b]; white when it is neither (as before)."""
    if isinstance(c, (list, tuple)) and len(c) >= 3:
        try:
            return "#%02X%02X%02X" % tuple(max(0, min(255, int(x))) for x in c[:3])
        except (TypeError, ValueError):
            return "#FFFFFF"
    return hex6(c) or "#FFFFFF"


def colour_distance(a, b):
    """How different two colours look (filmatch.delta_e: 0 the same, 100 black against white) for colours given as
    '#RRGGBB' or [r, g, b]; one that is neither counts as white."""
    return delta_e(_hex(a), _hex(b))


def _cost(f, slot):
    """Lower is better: same material, then same family, then the nearest colour (a tuple: the material always
    outweighs the colour, whatever its scale)."""
    same = ace.normalize_material(f["type"]) == ace.normalize_material(slot["type"])
    family = ace.material_family(f["type"]) == ace.material_family(slot["type"])
    return (0 if same else 1 if family else 2, colour_distance(f["colour"], slot["color"]))


def auto_match(filaments, slots, mode):
    """{filament index: tray}: globally best (filament, slot) pairs first, so an early filament cannot take a later
    one's exact match, and only slots of the same material family pair up; the rest share their best slot. -1 when no slot is
    usable."""
    usable = [s for s in slots if ace.slot_usable_for_print(s, mode)]
    if not usable:
        return {f["index"]: -1 for f in filaments}
    pairs = sorted((_cost(f, s), f["index"], ace.tray_id(s)) for f in filaments for s in usable
                   if same_family(f["type"], s["type"]))   # a slot of another material is never taken for its own
    out, taken = {}, set()
    for _, fi, tray in pairs:
        if fi not in out and tray not in taken:
            out[fi] = tray
            taken.add(tray)
    for f in filaments:
        if f["index"] not in out:
            out[f["index"]] = ace.tray_id(min(usable, key=lambda s: (_cost(f, s), ace.tray_id(s))))
    return out


def initial_trays(orca_trays, filaments, slots, mode):
    """OrcaSlicer's choice where it names a usable slot, the auto match elsewhere."""
    auto = auto_match(filaments, slots, mode)
    out = {}
    for f in filaments:
        i = f["index"]
        tray = orca_trays[i] if i < len(orca_trays) else -1
        slot = ace.slot_for_tray(tray, slots) if tray >= 0 else None
        out[i] = tray if slot and ace.slot_usable_for_print(slot, mode) else auto[i]
    return out


def same_material(a, b):
    """True when two material names are the same filament (PLA+ = PLA PLUS); "" matches anything."""
    return not a or not b or ace.normalize_material(a) == ace.normalize_material(b)


def same_family(a, b):
    return not a or not b or ace.material_family(a) == ace.material_family(b)


def _loose(slot):
    """An untagged slot of a bare type: the ACE says "PLA" for any spool it has no tag for, so it tells no variant."""
    return not slot.get("tag") and bool(_bare_family(str(slot.get("type") or "")))


def _matched(f, slot):
    """The type a filament is matched as in this slot: the variant its preset names (job_filaments), but the type
    OrcaSlicer sent for a loose slot (_loose), so a PLA Matte preset takes an untagged "PLA" slot as before."""
    return f.get("sent", f["type"]) if _loose(slot) else f["type"]


def check(filaments, slots, mode, trays):
    """(blocking, warnings, hints) for a choice, each [{"id", "kind", "f", "tray"}]:
    blocking (no print): "none" (no slot), "empty" (missing, empty or unusable slot), "material" (another material
    family: only the same filament can be chosen);
    warnings (need the user's "use anyway"): "variant" (same family, another kind, e.g. PLA in a PLA Silk slot; _matched);
    hints (shown only): "colour" (a clearly different colour)."""
    blocking, warnings, hints = [], [], []
    for f in filaments:
        i, tray = f["index"], trays.get(f["index"], -1)
        item = lambda kind: {"id": "%s:%d:%d" % (kind, i, tray), "kind": kind, "f": i, "tray": tray}
        slot = ace.slot_for_tray(tray, slots) if tray >= 0 else None
        if tray < 0:
            blocking.append(item("none"))
        elif slot is None or not ace.slot_usable_for_print(slot, mode):
            blocking.append(item("empty"))
        elif not same_family(f["type"], slot["type"]):
            blocking.append(item("material"))
        elif not same_material(_matched(f, slot), slot["type"]):
            warnings.append(item("variant"))
        elif colour_distance(f["colour"], slot["color"]) > COLOUR_FAR:
            hints.append(item("colour"))
    return blocking, warnings, hints


# ---------------------------------------------------------------------- options

def offered_options(defaults, features, orca_task, remembered):
    """[{"key", "on", "lock"}] in OPTIONS order. lock "unsupported": the printer reported no such feature;
    "setting": the Kobra Control setting keeps it off (auto-leveling turned off, or an untested option not opted
    in). A locked option is off and stays off. Otherwise the remembered choice, else OrcaSlicer's dialog's."""
    out = []
    for key in OPTIONS:
        lock = ""
        if (features or {}).get(FEATURES[key]) is False:
            lock = "unsupported"
        elif key == "auto_leveling" and defaults.get(key) is False or key in UNTESTED and defaults.get(key) is not True:
            lock = "setting"
        on = False if lock else bool(remembered[key]) if isinstance(remembered.get(key), bool) else bool(orca_task.get(key))
        out.append({"key": key, "on": on, "lock": lock})
    return out


def remembered_for(memory, printer):
    value = (memory or {}).get(printer)
    return value if isinstance(value, dict) else {}


def remember(memory, printer, options):
    """memory with this printer's options as its newest entry (at most MEMORY_MAX printers)."""
    kept = {k: v for k, v in (memory or {}).items() if k != printer}
    kept[printer] = {k: bool(v) for k, v in options.items() if k in OPTIONS}
    return dict(list(kept.items())[-MEMORY_MAX:])


def clean_memory(value):
    """The stored memory with anything malformed dropped (settings validation)."""
    if not isinstance(value, dict):
        return None
    out = {}
    for printer, opts in list(value.items())[-MEMORY_MAX:]:
        if isinstance(printer, str) and printer and isinstance(opts, dict):
            out[printer[:120]] = {k: v for k, v in opts.items() if k in OPTIONS and isinstance(v, bool)}
    return out


# ---------------------------------------------------------------------- the page

def _fraction(part, whole):
    """part / whole clamped to 0..1; None unless both are numbers and whole is above 0."""
    ok = all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in (part, whole))
    return max(0.0, min(1.0, part / whole)) if ok and whole > 0 else None


def spool_links(spools, bindings):
    """{global slot index: {"name": "Vendor Name", "fraction": remaining / initial or None}} for the slots linked to a
    single active Spoolman spool."""
    by_id = spoolman.active_by_id(spools or [])
    out = {}
    for g, sid in (bindings or {}).items():
        s = by_id.get(_int(sid))
        if s:
            out[g] = {"name": " ".join(x for x in (s.get("vendor"), s.get("name")) if x) or s.get("material") or "Spoolman",
                      "fraction": _fraction(s.get("remaining"), s.get("initial"))}
    return out


def spool_type(slot, spool):
    """The material a slot holds with its linked Spoolman spool (the Device tab's, plugin.as_loaded): the spool's material,
    refined from the spool's own name or preset when Spoolman stores the variant as plain PLA ('Matte PLA Tan' ->
    'PLA Matte'; a colour name such as 'Metal Grey' alone never). A slot's RFID tag of the same family wins, and a slot
    type more specific than the spool's plain one is kept. The slot's type when the spool names no material."""
    own = str(slot.get("type") or "").strip()
    raw = str((spool or {}).get("material") or "").strip()
    if not raw:
        return slot.get("type")
    if own and slot.get("tag") and same_family(raw, own):
        return own
    material = refine_material(raw, (spool or {}).get("name") or "", (spool or {}).get("orca_preset") or "")
    if own and same_family(material, own) and _bare_family(material) and not _bare_family(own):
        return own
    return material


def spool_slots(slots, spools, bindings):
    """slots with any untagged bare-family slot ('PLA' on an ACE with no tag) given its linked Spoolman spool's
    same-family variant (spool_type), never overriding an RFID tag or changing material family."""
    by_id = spoolman.active_by_id(spools or [])
    if not by_id or not bindings:
        return slots
    out = []
    for s in slots:
        sp = by_id.get(_int(bindings.get(s.get("global_index"))))
        own = str(s.get("type") or "").strip()
        if sp and own and not s.get("tag") and _bare_family(own):
            refined = str(spool_type(s, sp) or "")
            if refined != own and same_family(refined, own):
                s = {**s, "type": refined}
        out.append(s)
    return out


def page_slots(data, links):
    """The slots as the dialog shows them. "fraction" (filament left, 0..1) is the linked Spoolman spool's, else the
    percentage the ACE reports, else None (unknown)."""
    out = []
    for s in data["slots"]:
        link = links.get(s["global_index"]) or {}
        fraction = link.get("fraction")
        if fraction is None:
            fraction = _fraction(s.get("percent"), 100)
        out.append({"tray": ace.tray_id(s), "global_index": s["global_index"], "box_id": s["box_id"], "index": s["index"],
                    "type": s["type"], "family": ace.material_family(s["type"]),
                    "material": ace.normalize_material(s["type"]) if s["type"] else "", "loose": _loose(s),
                    "colour": hex6("%02X%02X%02X" % tuple(s["color"][:3])),
                    "usable": bool(s.get("usable")), "spool": link.get("name", ""), "fraction": fraction if s.get("usable") else None})
    return out


def colour_far(filaments, slots):
    """["<filament index>:<tray>", ...]: the pairs whose colours differ (check()'s "colour" hint), so the dialog's page
    shows the plugin's own verdict (filmatch.delta_e) instead of measuring colours itself."""
    return ["%d:%d" % (f["index"], ace.tray_id(s)) for f in filaments for s in slots
            if colour_distance(f["colour"], s["color"]) > COLOUR_FAR]


def page_data(printer, job, filaments, data, links, trays, options, auto_feed, remember_on):
    return {"printer": printer, "job": job, "filaments": filaments, "slots": page_slots(data, links),
            "colour_far": colour_far(filaments, data["slots"]),
            "trays": {str(k): v for k, v in trays.items()}, "options": options, "auto_feed": auto_feed,
            "remember": bool(remember_on)}


def _int(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def refuse(blocking):
    """Raise for the first blocking problem of check()."""
    if not blocking:
        return
    b = blocking[0]
    if b["kind"] == "material":
        raise kobra.KobraError(tr("filament %d is another material than its slot holds; the print was not started") % (b["f"] + 1))
    raise kobra.KobraError(tr("filament %d has no usable slot; nothing was sent") % (b["f"] + 1))


def refuse_other_material(trays, filaments, slots, mode):
    """Raise when a project filament goes to a slot of another material family (trays[i]: its tray, -1 unused;
    filaments[i]: {"colour", "type"}). Checked before the upload and again right before print/start, with the print
    setup and without it."""
    fils = [{"index": i, "colour": (filaments[i] if i < len(filaments) else {}).get("colour") or "#FFFFFF",
             "type": (filaments[i] if i < len(filaments) else {}).get("type") or ""} for i, t in enumerate(trays) if t >= 0]
    blocking, _, _ = check(fils, slots, mode, dict(enumerate(trays)))
    refuse([b for b in blocking if b["kind"] == "material"])


def chosen_mapping(trays, filaments, slots, mode):
    """(ams_box_mapping, {filament index: global slot}) for the trays chosen (trays[i]: project filament i's, -1
    unused); raises KobraError when one goes to a slot of another material family or can't print."""
    refuse_other_material(trays, filaments, slots, mode)
    mapping, problems = ace.mapping_from_trays(trays, filaments, slots, mode)
    if problems:
        raise kobra.KobraError("; ".join(problems) + tr("; nothing was sent"))
    return mapping, {i: ace.slot_for_tray(t, slots)["global_index"] for i, t in enumerate(trays) if t >= 0}


def printer_file_plate(details, slots, mode):
    """plate_summary's shape for a file already on the printer: its filaments from the printer's file details
    (files.plan), else (Anycubic Cloud has none) one per tool the loaded slots print (ace.auto_mapping_slots), each
    with its slot's material and colour, so each starts on its own slot."""
    d = details if isinstance(details, dict) else {}
    info = d.get("info") if isinstance(d.get("info"), dict) else {}
    out = {"thumbnail": "", "seconds": int(info.get("estimated_s") or 0), "grams": float(info.get("filament_g") or 0.0),
           "metres": 0.0, "filaments": {}}
    for m in d.get("materials") if isinstance(d.get("materials"), list) else []:
        if not isinstance(m, dict) or not isinstance(m.get("paint_index"), int):
            continue
        out["filaments"][m["paint_index"]] = {"type": m.get("material") or "", "colour": hex6(m.get("colour")) or "#FFFFFF",
                                              "grams": float(m.get("grams") or 0.0)}
    if not out["filaments"]:
        loaded, _ = ace.select_loaded_slots_for_print(slots, mode)
        by_index = {s["global_index"]: s for s in loaded}
        for tool, g in ace.auto_mapping_slots(loaded).items():
            out["filaments"][tool] = {"type": by_index[g]["type"], "colour": _hex(by_index[g]["color"]), "grams": 0.0}
    return out


def task_name(text, fallback):
    """The print's name from the dialog's field: printable characters, at most 120; the fallback when blank."""
    name = " ".join("".join(c for c in str(text or "") if c.isprintable()).split())[:120]
    return name or fallback


def read_answer(answer, filaments, slots, mode, trays, options, auto_feed):
    """The page's answer, checked against what the printer has now. Returns {"trays": {f: tray}, "task", "auto_feed",
    "remember" (None: not answered)}. Raises Cancelled, or KobraError when a slot is unusable or a material warning was not confirmed
    exactly as shown (another choice, or the slots changed meanwhile)."""
    if not isinstance(answer, dict) or answer.get("cancelled"):
        raise Cancelled()
    chosen = dict(trays)
    picked = answer.get("trays") if isinstance(answer.get("trays"), dict) else {}
    for f, tray in picked.items():
        if str(f).isdigit() and int(f) in chosen and _int(tray) is not None:
            chosen[int(f)] = tray
    blocking, warnings, _ = check(filaments, slots, mode, chosen)
    refuse(blocking)
    acked = answer.get("acknowledged")
    if warnings and (not isinstance(acked, list) or sorted(map(str, acked)) != sorted(w["id"] for w in warnings)):
        raise kobra.KobraError(tr("the material warnings were not confirmed for these slots; nothing was sent"))
    wanted = answer.get("options") if isinstance(answer.get("options"), dict) else {}
    task = {o["key"]: False if o["lock"] else bool(wanted.get(o["key"], o["on"])) for o in options}
    feed = None if auto_feed is None else bool(answer.get("auto_feed", auto_feed))
    return {"trays": chosen, "task": task, "auto_feed": feed, "name": answer.get("name") if isinstance(answer.get("name"), str) else None,
            "remember": answer["remember"] if isinstance(answer.get("remember"), bool) else None}


def tray_list(trays, filaments, size):
    """(tray ids, [{"colour", "type"}]) indexed by project filament, as jobs.print_job takes them: each with the type
    OrcaSlicer sent ("sent"), not the variant it was matched as."""
    ids = [-1] * max([size] + [i + 1 for i in trays])
    fils = [{"colour": "#FFFFFF", "type": ""} for _ in ids]
    for f in filaments:
        ids[f["index"]] = trays.get(f["index"], -1)
        fils[f["index"]] = {"colour": f["colour"], "type": f.get("sent", f["type"])}
    return ids, fils
