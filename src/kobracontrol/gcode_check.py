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
