"""Read-only checks of a sliced G-code before it goes to the Kobra X, and of the printer preset that writes it.
Nothing here changes a file or a preset. Free of the `orca` module.

What the printer takes from a G-code file: its `file/fileDetails` answer on firmware 2.0.2.8 (tests/kobra_captures.py)
carries the picture as a PNG (`thumbnail`, `png_image`), the printer model, each filament's type, colour and weight,
the layer height, temperatures and speeds. OrcaSlicer writes the picture after the header block
(`; thumbnail begin WxH <len>` for PNG; `; thumbnail_JPG begin`, `_QOI`, ... for the other formats) and its settings
between `; CONFIG_BLOCK_START` and `; CONFIG_BLOCK_END` near the end of the file, unless the printer preset's "Skip
G-code config block" (`gcode_skip_config_block`) is on. That the screen needs those two blocks is inferred from that
answer: a file without them has not been tried on a Kobra X, so the warnings say "probably"."""

import math
import mmap
import re

from i18n import lazy

HEAD = 1024 * 1024   # the thumbnail block follows the header block at the top
TAIL = 256 * 1024    # after the config block come only the filament statistics
THUMBNAIL = re.compile(rb"^;[ \t]*(thumbnail(?:_\w+)?) begin ", re.M)
CONFIG_END = b"; CONFIG_BLOCK_END"
TRUE = ("1", "true")

NO_CONFIG = lazy("The G-code has no settings block at its end. The printer's screen probably reads the filament and print "
                 "details from it. Likely cause: Skip G-code config block is on. Turn it off in Printer settings > Basic "
                 "information > Advanced and slice again.")
NO_THUMBNAIL = lazy("The G-code has no preview picture, so the printer's screen probably shows the file without one. Set G-code "
                    "thumbnails in Printer settings > Basic information > Advanced, for example to 300x300/PNG, and slice "
                    "again.")
NOT_PNG = lazy("The G-code's preview picture is not a PNG, and the printer's screen probably shows only PNG pictures. Use "
               "/PNG sizes in Printer settings > Basic information > Advanced > G-code thumbnails, for example "
               "300x300/PNG, and slice again.")
PRESET_SKIPS_CONFIG = lazy("Skip G-code config block is on in this printer preset. The printer's screen probably reads the "
                           "filament and print details from that block. Turn it off in Printer settings > Basic "
                           "information > Advanced.")
PRESET_NO_PNG = lazy("This printer preset writes no PNG preview picture (G-code thumbnails: %s). The printer's screen "
                     "probably shows only PNG pictures. Set G-code thumbnails in Printer settings > Basic information > "
                     "Advanced, for example to 300x300/PNG.")


def inspect(source, size):
    """The problems (lazy texts: tr() them) of a readable, seekable G-code stream of `size` bytes. Reads at most
    HEAD + TAIL bytes and never writes."""
    head = source.read(HEAD)
    if size > HEAD + TAIL:
        source.seek(size - TAIL)
        tail = source.read(TAIL)
    else:
        tail = head + source.read()
    problems = []
    if CONFIG_END not in head and CONFIG_END not in tail:   # BBL-style files carry the block at the top
        problems.append(NO_CONFIG)
    tags = set(THUMBNAIL.findall(head))
    if not tags:
        problems.append(NO_THUMBNAIL)
    elif b"thumbnail" not in tags:
        problems.append(NOT_PNG)
    return problems


def writes_png(thumbnails):
    """Whether OrcaSlicer's `thumbnails` value ("32x32/PNG, 300x300/PNG") has a PNG size. A size without a format
    takes `thumbnails_format`, PNG by default, and counts as PNG."""
    sizes = [s.strip() for s in str(thumbnails).split(",") if s.strip()]
    return any("/" not in s or s.rsplit("/", 1)[1].strip().upper() == "PNG" for s in sizes)


def preset_problems(skip_config_block, thumbnails):
    """[(lazy text, values)] for a printer preset's serialized `gcode_skip_config_block` and `thumbnails`; a value
    OrcaSlicer did not give (None) is not judged."""
    problems = []
    if str(skip_config_block).strip().lower() in TRUE:
        problems.append((PRESET_SKIPS_CONFIG, ()))
    if thumbnails is not None and not writes_png(thumbnails):
        problems.append((PRESET_NO_PNG, (str(thumbnails).strip() or "-",)))
    return problems


# The skip preview (GitHub #205): OrcaSlicer writes one EXCLUDE_OBJECT_DEFINE line per object, right after
# "; EXECUTABLE_BLOCK_START", when Process > Others > Exclude objects is on (Klipper's exclude_object syntax):
#   EXCLUDE_OBJECT_DEFINE NAME=Cube.stl_id_0_copy_0 CENTER=100,110 POLYGON=[[90,100],[110,100],...]
# The printer's own object names (file_details objects_skip_parts) come from the same file.
OBJECTS_READ = 16 * 1024 * 1024   # the definitions follow the header and thumbnails: never past this
OBJECTS_MAX = 256
LINE_MAX = 64 * 1024   # a file without line ends is never read whole
POINTS_MAX = 256
DEFINE = b"EXCLUDE_OBJECT_DEFINE"
_NAME = re.compile(r"NAME=(?:'([^']*)'|\"([^\"]*)\"|(\S*))")
_CENTER = re.compile(r"CENTER=(\S+)")
_POLYGON = re.compile(r"POLYGON=(\[\[.*?\]\])")
_AREA = re.compile(rb"^;[ \t]*printable_area[ \t]*=[ \t]*(.+)$", re.M)


def _point(text, sep=","):
    try:
        x, y = (float(v) for v in text.split(sep))
    except ValueError:
        return None
    return [x, y] if math.isfinite(x) and math.isfinite(y) else None


def _polygon(text):
    points = [_point(p) for p in re.findall(r"\[([^\[\]]*)\]", text)] if text else []
    return points if 3 <= len(points) <= POINTS_MAX and None not in points else []


def _define(line):
    """(name, {"center": [x, y] or None, "polygon": [[x, y], ...] or []}) of one definition, None without a name."""
    text = line.decode("utf-8", "replace")
    m = _NAME.search(text)
    name = next((g for g in m.groups() if g), "") if m else ""
    if not name:
        return None
    center, polygon = _CENTER.search(text), _POLYGON.search(text)
    return name, {"center": _point(center.group(1)) if center else None, "polygon": _polygon(polygon and polygon.group(1))}


def objects(source, size):
    """{"shapes": {name: {"center", "polygon"}}, "bed": [[x, y], ...] or []} of a readable, seekable G-code stream
    `size` bytes long. Only the first run of definitions counts; reads at most OBJECTS_READ + TAIL bytes."""
    shapes, read = {}, 0
    for line in iter(lambda: source.readline(LINE_MAX), b""):
        read += len(line)
        if line.startswith(DEFINE):
            found = _define(line.strip())
            if found and len(shapes) < OBJECTS_MAX:
                shapes[found[0]] = found[1]
        elif shapes or read > OBJECTS_READ:
            break
    source.seek(max(0, size - TAIL))   # the config block is at the end
    area = _AREA.search(source.read())
    bed = [_point(p, "x") for p in area.group(1).decode("ascii", "replace").strip().split(",")] if area else []
    bed = bed if 3 <= len(bed) <= POINTS_MAX and None not in bed else []
    return {"shapes": shapes, "bed": bed}


def match_shapes(names, shapes):
    """{printer object name: shape}: the same name, else the one shape whose name ends that name (Anycubic's firmware
    may prefix it, "obj_1_<name>"); a shape two printer names end in is given to neither."""
    out = {n: shapes[n] for n in names if n in shapes}
    for key, shape in shapes.items():
        if key in out:
            continue
        ends = [n for n in names if n not in out and n.endswith("_" + key)]
        if len(ends) == 1:
            out[ends[0]] = shape
    return out


# The Kobra X filament change (GitHub #239). Anycubic's change_filament_gcode writes the change it times between
# "; FLUSH_START" and "; FLUSH_END" as ";;;" comments (";;; M400 P1350", ";;; G1 E-33 F600", ";;; SET_VELOCITY_LIMIT
# ACCEL=10000") around one real T<n>: the firmware does the change itself on T<n>. Anycubic Slicer Next times those
# lines; OrcaSlicer reads them as comments and adds its fixed machine_load_filament_time (+ unload, + tool change)
# for each change instead, and counts none of the purge unless "; EXTERNAL_PURGE <mm>" is in the template.
FLUSH_START = b"; FLUSH_START"
FLUSH_END = b"; FLUSH_END"
_MARKER_EOL = re.compile(rb"[ \t]*\r?(?:\n|$)")
CONFIG_START = b"; CONFIG_BLOCK_START"
FLUSH_MAX = 256 * 1024     # bytes: a longer "block" is no change template and is left out
POSITION_BACK = 64 * 1024  # bytes before a block where the nozzle's last X, Y and Z are looked for
_AXIS = {a: re.compile(rb"^G[0-3](?=[ \t])[^;\n]*?[ \t]" + a.encode() + rb"(-?\d*\.?\d+)", re.M) for a in "XYZ"}
_TOOL = re.compile(r"^T(\d{1,2})[ \t]*(?:;.*)?$")
DIAMETER, DENSITY = 1.75, 1.24   # mm, g/cm³: a filament whose own values the G-code does not give


def _number(text):
    """A finite float from text, None when it is not one."""
    try:
        number = float(text)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _first(values, key):
    """The first number of a header or settings value ("38", "1.75,1.75"), None when there is none."""
    return _number(re.split("[,;]", values.get(key) or "")[0])


def _list(values, key, fallback):
    """Each filament's number of a settings value; fallback for one that is missing, 0 or not a number."""
    return [n if n and n > 0 else fallback for n in map(_number, re.split("[,;]", values.get(key) or ""))]


def _move_time(distance, speed, accel):
    """Seconds for one move from standstill to standstill: a trapezoid, a triangle when too short to reach speed."""
    if distance <= 0 or speed <= 0:
        return 0.0
    if accel <= 0 or not math.isfinite(accel):
        return distance / speed
    if distance < speed * speed / accel:
        return 2 * math.sqrt(distance / accel)
    return distance / speed + speed / accel


def _words(text):
    """{"X": 10.0, ...} of a G-code command's words; a word that is not a letter and a finite number is left out."""
    words = ((w[:1].upper(), _number(w[1:])) for w in text.split()[1:])
    return {letter: n for letter, n in words if letter.isalpha() and n is not None}


def flush_block(lines, position, limits):
    """{"seconds", "net_e" (mm), "tool" (the real T<n>, None), "external" (an EXTERNAL_PURGE line), "timed" (has ;;;
    commands)} of one block's lines. position: the nozzle's [x, y, z] before it, None for an axis not known (its first
    move then costs nothing). limits: {"speed_e", "accel_e+", "accel_e-"} from the printer preset, None when not given.
    Every move starts and ends at rest; E is relative unless the block says M82."""
    pos = list(position)
    seconds, net_e, feed, speed, accel, relative, e_at = 0.0, 0.0, 0.0, math.inf, math.inf, True, 0.0
    tool, external, timed, selections = None, False, False, 0
    for raw in lines:
        line = raw.strip()
        external = external or line.lstrip("; \t").upper().startswith("EXTERNAL_PURGE")
        if not line.startswith(";;;"):
            found = _TOOL.match(line)
            if found:
                selections += 1
                tool = int(found.group(1)) if selections == 1 else None
            elif re.match(r"^G0?[0-3](?!\d)[^;]*E", line, re.I):
                # A custom profile also extrudes directly. OrcaSlicer counts this motion already.
                external = True
            continue
        command = line[3:].split(";", 1)[0].strip()   # Anycubic Slicer Next rewrites some as ";;; G1 E1;;; G1 E1 F300"
        name = command.split(" ", 1)[0].upper()
        if name == "SET_VELOCITY_LIMIT":
            for word in command.split()[1:]:
                key, _, value = word.partition("=")
                number = _number(value)
                if number and number > 0 and key.upper() == "VELOCITY":
                    speed = number
                elif number and number > 0 and key.upper() == "ACCEL":
                    accel = number
            continue
        words = _words(command)
        if name in ("M400", "G4"):   # Anycubic's M400 P<ms> waits like G4 P<ms>; G4 S<s>
            seconds += max(0.0, words.get("P", 0.0)) / 1000 + max(0.0, words.get("S", 0.0))
            timed = True
        elif name == "M204" and words.get("S", 0) > 0:
            accel = words["S"]
        elif name in ("M82", "M83"):
            relative = name == "M83"
        elif name == "G92" and "E" in words:
            e_at = words["E"]
        elif name in ("G0", "G1"):
            timed = True
            feed = words["F"] / 60 if words.get("F", 0) > 0 else feed
            target = [words.get(a, p) for a, p in zip("XYZ", pos)]
            travel = math.sqrt(sum((t - p) ** 2 for t, p in zip(target, pos) if t is not None and p is not None))
            e = words.get("E", 0.0) if relative else words.get("E", e_at) - e_at
            e_at += 0.0 if relative else e
            net_e += e
            pos = target
            if travel:
                seconds += _move_time(travel, min(feed or speed, speed), accel)
            elif e:
                cap = limits.get("speed_e") or math.inf
                seconds += _move_time(abs(e), min(feed or speed, speed, cap),
                                      min(accel, limits.get("accel_e+" if e > 0 else "accel_e-") or math.inf))
    return {"seconds": seconds, "net_e": net_e, "tool": tool, "external": external, "timed": timed}


def _skipped(at, ranges):
    return any(start <= at < end for start, end in ranges)


def _config_ranges(mm):
    configs, at = [], mm.find(CONFIG_START)
    while at >= 0:
        end = mm.find(CONFIG_END, at)
        configs.append((at, end if end >= 0 else len(mm)))
        at = mm.find(CONFIG_START, end) if end >= 0 else -1
    return configs


def _blocks(mm):
    """(start, lines) of each FLUSH_START .. FLUSH_END block outside the settings block(s): a template there is text."""
    configs = _config_ranges(mm)
    at = mm.find(FLUSH_START)
    while at >= 0:
        line_end = mm.find(b"\n", at)
        line_end = len(mm) if line_end < 0 else line_end
        whole = (at == 0 or mm[at - 1:at] == b"\n") and not mm[at + len(FLUSH_START):line_end].strip()
        end = mm.find(b"\n" + FLUSH_END, at) if whole and not _skipped(at, configs) else -1
        if end >= 0 and end - at <= FLUSH_MAX:
            after = end + 1 + len(FLUSH_END)
            if _MARKER_EOL.match(mm, after):
                yield at, mm[line_end:end].decode("utf-8", "replace").splitlines()
        at = mm.find(FLUSH_START, max(end, line_end))


def _position(mm, at):
    window = mm[max(0, at - POSITION_BACK):at]
    out = []
    for axis in "XYZ":
        found = _AXIS[axis].findall(window)
        out.append(float(found[-1]) if found else None)
    return out


def _has_external(mm):
    """An external purge outside the settings template already contributes to OrcaSlicer's totals."""
    configs = _config_ranges(mm)
    return any(not _skipped(m.start(), configs) for m in re.finditer(rb";[ \t]*EXTERNAL_PURGE\b", mm, re.I))


def _matrix(mm, values, changes):
    """Millimetres per destination for a custom Kobra X profile with no change template to time.
    OrcaSlicer GCode::append_full_config already scales and rounds flush_volumes_matrix. A tool may be
    selected more than once. Fail closed if we cannot reconstruct the whole sequence or a purge is reused."""
    if not changes or b"generated by OrcaSlicer" not in mm[:4096]:
        return None
    if any(str(values.get(k, "")).strip().lower() in TRUE for k in
           ("flush_into_infill", "flush_into_objects", "flush_into_support")):
        return None
    matrix = [_number(v) for v in values.get("flush_volumes_matrix", "").split(",")]
    n = math.isqrt(len(matrix))
    grab = _number(values.get("grab_length", "0"))
    if not (2 <= n <= 32 and n * n == len(matrix) and grab is not None and 0 <= grab <= 1000):
        return None
    if any(v is None or not 0 <= v <= 10000 for v in matrix) or any(matrix[i * n + i] for i in range(n)):
        return None
    diameters = _list(values, "filament_diameter", None)
    if len(diameters) != n or any(not d or not 0.5 <= d <= 4 for d in diameters):
        return None
    lengths, last, count = {}, None, 0
    configs = _config_ranges(mm)
    for match in re.finditer(rb"^T(\d{1,3})[ \t]*(?:;[^\r\n]*)?\r?$", mm, re.M):
        if _skipped(match.start(), configs):
            continue
        tool = int(match[1])
        if tool >= n:
            return None
        if last is not None and last != tool:
            volume = max(0, matrix[last * n + tool] - 2.4 * grab)
            lengths[tool] = lengths.get(tool, 0) + volume / (math.pi * diameters[tool] ** 2 / 4)
            count += 1
        last = tool
    return lengths if count == changes and any(lengths.values()) else None


def _cost(values, extra, virtual):
    """Orca's total plus the uncounted purge, in the profile's currency. No price is different from zero."""
    def numbers(key):
        return [_number(s) for s in re.split("[,;]", values.get(key, ""))]

    weights, prices, costs = numbers("filament used [g]"), numbers("filament_cost"), numbers("filament cost")
    total = _first(values, "total filament cost") if not virtual else None
    if any(w is None or w < 0 for w in weights) or any(i >= len(weights) for i in extra):
        return None
    base = purge = 0.0
    for i, weight in enumerate(weights):
        if i in virtual or not (weight or extra.get(i)):
            continue
        rate = prices[i] / 1000 if i < len(prices) and prices[i] is not None else None
        cost = costs[i] if i < len(costs) else None
        if cost is not None and cost < 0:
            return None
        if rate is None and weight and cost is not None:
            rate = cost / weight
        if rate is None or rate < 0:
            return None
        base += cost if cost is not None else weight * rate
        purge += extra.get(i, 0) * rate
    result = (total if total is not None else base) + purge
    return round(result, 2) if math.isfinite(result) and result >= 0 else None


def swap_estimate(path, values, orca_seconds, orca_grams, orca_metres=0, virtual=()):
    """Replace fixed time only for timed commands. Keep the original slice intact. Purge belongs to the
    destination filament. A matrix estimate affects display only and never changes print time or inventory."""
    limits = {"speed_e": _first(values, "machine_max_speed_e"),
              "accel_e+": _first(values, "machine_max_acceleration_extruding"),
              "accel_e-": _first(values, "machine_max_acceleration_retracting")}
    changes = _first(values, "total filament change")
    changes = int(changes) if changes is not None and 0 <= changes <= 1e7 and changes.is_integer() else None
    model = values.get("printer_model", "").strip().lower()
    kobra_x = model in ("anycubic kobra x", "kobra x")
    if model and not kobra_x:
        return None
    counted = str(values.get("purge_in_prime_tower", "")).strip().lower() in TRUE
    try:
        with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
            has_template = mm.find(FLUSH_START) >= 0
            if not has_template and not kobra_x:
                return None
            timed = [block for at, lines in _blocks(mm)
                     if (block := flush_block(lines, _position(mm, at), limits))["timed"]]
            counted = (counted or any(b["external"] for b in timed) or b"generated by AnycubicSlicerNext" in mm[:4096]
                       or _has_external(mm))
            if not timed:
                if has_template or counted or virtual:
                    return None
                lengths = _matrix(mm, values, changes)
                if not lengths:
                    return None
    except (OSError, OverflowError, ValueError):
        return None
    fixed = sum(max(0.0, _first(values, k) or 0.0) for k in
                ("machine_load_filament_time", "machine_unload_filament_time", "machine_tool_change_time"))
    swap = sum(b["seconds"] for b in timed)
    if not math.isfinite(swap + fixed * max(1, len(timed))) or not math.isfinite(orca_grams + orca_metres):
        return None
    weights = [_number(w) for w in values.get("filament used [g]", "").split(",")]
    bookable = bool(kobra_x and timed and len(timed) == changes and not counted and not virtual
                    and all(w is not None and w >= 0 for w in weights))
    if timed:
        lengths = {}
        for b in timed:
            tool, length = b["tool"], b["net_e"]
            if (counted or tool is None or tool in virtual or not 0 < length <= 10000
                    or ("filament used [g]" in values and tool >= len(weights))):
                bookable = False
                continue
            if tool >= len(weights) or not weights[tool]:
                bookable = False
            lengths[tool] = lengths.get(tool, 0) + length
    diameters, densities = _list(values, "filament_diameter", None), _list(values, "filament_density", None)
    extra, rows = {}, []
    for tool, length in sorted(lengths.items()):
        if not length:
            continue
        d = diameters[tool] if tool < len(diameters) else None
        rho = densities[tool] if tool < len(densities) else None
        if not d or not rho:
            bookable = False
        if (d and not 0.5 <= d <= 4) or (rho and not 0.1 <= rho <= 10):
            return None
        extra[tool] = length * math.pi * (d or DIAMETER) ** 2 / 4 * (rho or DENSITY) / 1000
        rows.append({"tool": tool, "metres": round(length / 1000, 6), "grams": round(extra[tool], 5)})
    purge = sum(extra.values())
    return {"source": "commands" if timed else "matrix", "changes": len(timed) or changes, "orca_changes": changes,
            "swap_s": round(swap, 1), "fixed_s": round(fixed, 1), "orca_s": int(orca_seconds),
            "seconds": max(0, round(orca_seconds - fixed * len(timed) + swap)), "purge_counted": counted,
            "purge_g": round(purge, 2), "grams": round(orca_grams + purge, 2), "purge": rows,
            "metres": round(orca_metres + sum(lengths.values()) / 1000, 6) if orca_metres else None,
            "cost": _cost(values, extra, virtual) if rows else None, "bookable": bookable and purge >= 0.01}
