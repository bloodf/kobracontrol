"""Pure helpers for the printer's local file list (the `files` and `file_details` of `kobra.State.view()`):
page rows, name checks for print and delete, the print/start payload. Free of the `orca` module.

There are no downloads: neither Kobralink nor KX-Bridge has a way to fetch a file back from the printer
(the printer only lists, details, deletes and prints; a file's thumbnail comes inline in file_details).
The time-lapse videos are listed and deleted too; no way to fetch a video or its cover picture over the LAN
is known yet."""

import math
import re
import threading

import ace
import jobs
import kobra
import printsetup
import profiles
from cloud import FILE_CHANGED, CloudFile, CloudPrinter
from i18n import tr

MAX_PATH = 1024   # characters of a Moonraker path (valid_path)
MAX_NAME = 255
MAX_DELETE = 200
VIDEO_EXT = ".mp4"
THUMB_MAX = 1024 * 1024                      # characters of base64 kept per thumbnail
_B64 = re.compile(r"^[A-Za-z0-9+/=\s]+$")
_DATA_PNG = re.compile(r"^data:image/png;base64,[A-Za-z0-9+/=]+$")


def valid_name(name):
    """The file name unchanged, or ValueError: no path separators, no control characters, not "." or ".."."""
    if not isinstance(name, str) or not name.strip() or len(name) > MAX_NAME or name in (".", ".."):
        raise ValueError(tr("not a valid file name"))
    if "/" in name or "\\" in name or any(ord(c) < 32 or ord(c) == 127 for c in name):
        raise ValueError(tr("a file name has no path separators or control characters"))
    return name


def valid_path(name):
    """A file under Moonraker's G-code root (Rinkhals), unchanged, or ValueError: a relative path ("parts/a.gcode")
    whose every segment is a valid_name. No absolute path, no "." or ".." segment, no empty segment, no backslash."""
    if not isinstance(name, str) or not name or len(name) > MAX_PATH or name.startswith("/") or "\\" in name:
        raise ValueError(tr("not a valid file name"))
    *folders, last = name.split("/")
    for part in folders + [last]:   # "" (a leading, doubled or trailing /), ".", ".." and control characters refused
        valid_name(part)
    if any(part.startswith(".") for part in folders):   # hidden folders (.thumbs) are not listed (MoonrakerPrinter)
        raise ValueError(tr("not a valid file name"))
    return name


def checker(printer):
    """valid_path for a printer whose files may sit in folders (MoonrakerPrinter.nested_files), else valid_name: the
    Anycubic LAN rules are unchanged."""
    return valid_path if getattr(printer, "nested_files", False) is True else valid_name


def valid_names(names, check=valid_name):
    """Checked, de-duplicated names (order kept) for a delete; ValueError for none, too many or a bad one."""
    if not isinstance(names, (list, tuple)) or not names:
        raise ValueError(tr("no files chosen"))
    if len(names) > MAX_DELETE:
        raise ValueError(tr("too many files at once (at most %d)") % MAX_DELETE)
    return list(dict.fromkeys(check(n) for n in names))


def valid_video_name(name):
    """A time-lapse video's file name unchanged, or ValueError: a plain file name (valid_name) ending in .mp4."""
    valid_name(name)
    if len(name) <= len(VIDEO_EXT) or not name.lower().endswith(VIDEO_EXT):
        raise ValueError(tr("a time-lapse video's name ends in %s") % VIDEO_EXT)
    return name


def video_rows(videos):
    """Rows for the page from kobra.Printer.list_videos(), order kept (newest first): {"filename", "name" (the
    print, else the file name without .mp4), "created" (unix s), "duration" (s), "size" (bytes), "empty"}.
    empty: nothing was recorded (duration 0: the print ended before the first frame). A video whose name could not
    be sent back for a delete is left out."""
    out = []
    for v in videos if isinstance(videos, list) else []:
        filename = v.get("filename") if isinstance(v, dict) else None
        try:
            valid_video_name(filename)
        except ValueError:
            continue
        name = v.get("name") if isinstance(v.get("name"), str) and v.get("name").strip() else filename[:-len(VIDEO_EXT)]
        duration = _number(v.get("duration"))
        out.append({"filename": filename, "name": name, "created": _number(v.get("created")), "duration": duration,
                    "size": _number(v.get("size")), "empty": duration <= 0})
    return out


def _thumbnail(details):
    raw = details.get("thumbnail") if isinstance(details, dict) else None
    if not isinstance(raw, str) or not raw or len(raw) > THUMB_MAX:
        return None
    if raw.startswith("data:"):
        return raw if _DATA_PNG.match(raw) else None
    return "data:image/png;base64," + "".join(raw.split()) if _B64.match(raw) else None


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else 0


def _revision(f):
    rev = (_number(f.get("size")), _number(f.get("timestamp")))
    ref = f.get("cloud_file")
    return (*rev, ref.revision) if isinstance(ref, CloudFile) else rev


def rows(files, details=None, check=valid_name):
    """Rows for the page, in the printer's order (newest first): {"name", "size", "timestamp", "thumbnail"}.
    Anycubic account storage also supplies an opaque cloud_ref for print and delete confirmations.
    details: {file name: file_details dict} for the files whose details were requested; thumbnail is a PNG
    data URL, or None while unknown."""
    details = details if isinstance(details, dict) else {}
    out = []
    for f in files if isinstance(files, list) else []:
        name = f.get("filename") if isinstance(f, dict) else None
        try:
            check(name)
        except ValueError:
            continue
        rev = _revision(f)
        row = {"name": name, "size": rev[0], "timestamp": rev[1], "thumbnail": _thumbnail(details.get(name))}
        if len(rev) == 3:
            row["cloud_ref"] = rev[2]
        out.append(row)
    return out


def print_payload(files, name, mapping, auto_leveling=False, vibration_compensation=False, skip_parts=None,
                  flow_calibration=False, timelapse=False, check=valid_name):
    """print/start data for a file that is on the printer (ValueError when it is not in `files`)."""
    check(name)
    found = next((f for f in files or [] if isinstance(f, dict) and f.get("filename") == name), None)
    if found is None:
        raise ValueError(tr("%s is not on the printer") % name)
    task = {"auto_leveling": bool(auto_leveling), "vibration_compensation": bool(vibration_compensation),
            "flow_calibration": bool(flow_calibration), "timelapse": bool(timelapse),
            "skip_parts": [str(p) for p in skip_parts or []]}
    return kobra.print_file_payload(name, _number(found.get("size")), mapping, task)


def _finite(value, digits=2):
    """A finite, non-negative number rounded to `digits`, else None."""
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value) or value < 0:
        return None
    return round(value, digits) if digits else int(value)


def _hex(rgb):
    if not isinstance(rgb, (list, tuple)) or len(rgb) < 3:
        return ""
    try:
        return "#%02X%02X%02X" % tuple(max(0, min(255, int(c))) for c in rgb[:3])
    except (TypeError, ValueError, OverflowError):
        return ""


def _material(value):
    return " ".join(value.split()).upper() if isinstance(value, str) else ""


def plan(details, slots, mode, model="", mode_id="20030"):
    """What a printer file needs, next to the slots a print of it from the Files page would use.

    details: the printer's file_details; slots, mode: status.data. Returns {"info": {estimated_s, layers,
    filament_g, layer_height, nozzle_temp, bed_temp, nozzle (None when unknown), printer_model, model_ok},
    "materials": [{paint_index, material, colour, grams, slot (global index, None when the print maps no slot),
    slot_type, slot_colour, check: "ok" | "differs" | "missing"}]}. Read-only: nothing is sent to the printer.
    The slot of each filament follows ace.build_auto_ams_box_mapping, the mapping cmd_file_print sends: tool N
    prints from the usable slot N, else from the highest usable slot; a tool above it has no entry."""
    d = details if isinstance(details, dict) else {}
    params = d.get("print_parameters") if isinstance(d.get("print_parameters"), dict) else {}
    basic = params.get("basic_info") if isinstance(params.get("basic_info"), dict) else {}
    temps = params.get("temperatures") if isinstance(params.get("temperatures"), dict) else {}
    printer_model = d.get("printer_model") if isinstance(d.get("printer_model"), str) else ""
    info = {"estimated_s": _finite(d.get("estimated_time_s"), 0), "layers": _finite(d.get("layer_count"), 0),
            "filament_g": _finite(d.get("total_filament_used")), "layer_height": _finite(basic.get("layer_height")),
            "nozzle_temp": _finite(temps.get("nozzle_temp"), 0), "bed_temp": _finite(temps.get("bed_temp"), 0),
            "nozzle": _finite(d.get("nozzle_diameter")), "printer_model": printer_model,
            "model_ok": profiles.same_model(printer_model, mode_id, model)}
    usable = {s["global_index"]: s for s in ace.select_loaded_slots_for_print(slots, mode)[0]}
    top = max(usable) if usable else None
    materials = []
    for p in d.get("paint_infos") if isinstance(d.get("paint_infos"), list) else []:
        index = p.get("paint_index") if isinstance(p, dict) else None
        if not isinstance(index, int) or isinstance(index, bool) or index < 0:
            continue
        slot = usable.get(index, usable.get(top)) if top is not None and index <= top else None
        material = _material(p.get("material_type"))
        check = "missing" if slot is None else ("differs" if material and _material(slot["type"]) != material else "ok")
        materials.append({"paint_index": index, "material": material, "colour": _hex(p.get("paint_color")),
                          "grams": _finite(p.get("filament_used")) or 0, "slot": slot["global_index"] if slot else None,
                          "slot_type": slot["type"] if slot else "", "slot_colour": _hex(slot["color"]) if slot else "",
                          "check": check})
    return {"info": info, "materials": materials}


def slot_choice(planned, data):
    """What the Files tab's slot picker offers, the print setup's rows: {"filaments", "slots", "trays" ({filament: tray},
    starting where print/start maps them without a choice), "colour_far"}. Over Anycubic Cloud (no file details) one
    filament per tool the loaded slots print, as printsetup.printer_file_plate gives the print setup. None through
    Rinkhals: its print start takes the file name only (rinkhals.MoonrakerPrinter.start_print)."""
    if data.get("transport") == "rinkhals":
        return None
    slots, mode = data["slots"], data["mode"]
    filaments = printsetup.job_filaments([], [], printsetup.printer_file_plate(planned, slots, mode))
    start = {m["paint_index"]: m["slot"] for m in planned["materials"]} \
        or ace.auto_mapping_slots(ace.select_loaded_slots_for_print(slots, mode)[0])
    by_index = {s["global_index"]: s for s in slots}
    trays = {f["index"]: ace.tray_id(by_index[start[f["index"]]]) if start.get(f["index"]) in by_index else -1
             for f in filaments}
    page = printsetup.page_data("", {}, filaments, data, {}, trays, [], None, False)
    return {k: page[k] for k in ("filaments", "slots", "trays", "colour_far")}


class FilesMixin:
    """For service.Service: needs _printer() (a connected kobra.Printer), _view() (slots and mode) and _require_idle()."""

    _details_lock = threading.Lock()

    def _dcache(self, printer, place=""):
        """The last known revision and its thumbnail, by printer, storage and filename."""
        creds = getattr(printer, "creds", None)
        key = (getattr(creds, "ip", ""), getattr(creds, "device_id", ""),
               getattr(getattr(printer, "conn", None), "printer_id", ""), place)
        with self._details_lock:
            return self.__dict__.setdefault("_details", {}).setdefault(key, {})

    def _where(self, printer, place):
        """{} for the printer's one list, {"place": place} for one of a printer's `places` (over Anycubic Cloud: its
        cloud storage, the printer's own files, its USB stick); ValueError for anything else."""
        if not place:
            return {}
        if place not in getattr(printer, "places", ()):
            raise ValueError(tr("not a file place on this printer: %r") % (place,))
        return {"place": place}

    def cmd_files(self, place=""):
        """Fresh list of the printer's files, as page rows (thumbnails known so far included)."""
        printer = self._printer()
        listing = printer.list_files(**self._where(printer, place))
        cache = self._dcache(printer, place)
        with self._details_lock:
            revisions = {f["filename"]: _revision(f)
                         for f in listing if isinstance(f, dict) and isinstance(f.get("filename"), str)}
            for old in list(cache):
                if old not in revisions or cache[old].get("revision", revisions[old]) != revisions[old]:
                    del cache[old]
            for name, rev in revisions.items():
                cache.setdefault(name, {})["revision"] = rev
            details = dict(cache)
        return {"files": rows(listing, details, checker(printer))}

    def cmd_file_details(self, name, place=""):
        printer = self._printer()
        self._where(printer, place)
        name = checker(printer)(name)
        cache = self._dcache(printer, place)
        with self._details_lock:
            entry = cache.setdefault(name, {})
        details = printer.file_details(name)
        with self._details_lock:   # cmd_files prunes the same dict
            if cache.get(name) is not entry:
                raise ValueError(tr("The file changed. Select it again and check the details."))
            entry["thumbnail"] = _thumbnail(details)
        view = self._view()
        planned = plan(details, view["slots"], view["mode"], view.get("model") or "", view.get("mode_id") or "20030")
        return {"name": name, "thumbnail": _thumbnail(details), **planned, "pick": slot_choice(planned, view)}

    def cmd_file_print(self, name, auto_leveling=False, vibration_compensation=False, flow_calibration=False,
                       timelapse=False, place="", pending=False, trays=None, filaments=None, revision=None, guard=None):
        """pending: the bridge's pending print (cmd_bridge_start), whose Anycubic Cloud upload is temporary; any other
        print starts the file listed under that name, never a temporary upload left from a cancelled print."""
        self._require_idle()
        printer = self._printer()
        where = self._where(printer, place)
        view = self._view()
        loaded, _ = ace.select_loaded_slots_for_print(view["slots"], view["mode"])
        mapping = ace.build_auto_ams_box_mapping(loaded, view["mode"])   # as Kobralink and KX-Bridge do
        # Kobra print setup's choice (start_sdcard_print), when one was made; anything but a tray id is no choice
        chosen = [t if isinstance(t, int) and not isinstance(t, bool) else -1 for t in trays or []]
        if any(t >= 0 for t in chosen):
            mapping, _ = printsetup.chosen_mapping(chosen, list(filaments or []), view["slots"], view["mode"])
        via_cloud = getattr(printer, "uploaded", None) is not None
        if via_cloud:   # Anycubic Cloud: only the options its print options list for the model (jobs.supported_task)
            task = jobs.supported_task({**view, "transport": "cloud"}, {
                "auto_leveling": auto_leveling, "vibration_compensation": vibration_compensation,
                "flow_calibration": flow_calibration, "timelapse": timelapse})
            auto_leveling, vibration_compensation, flow_calibration, timelapse = (
                task[k] for k in ("auto_leveling", "vibration_compensation", "flow_calibration", "timelapse"))
        cloud = via_cloud and where.get("place", "cloud") == "cloud"
        if pending and cloud:   # the temporary upload is not in the storage list
            listed = [{"filename": name, "size": pending["size"], "cloud_file": pending["cloud_file"]}]
        elif cloud and isinstance(revision, CloudFile):  # native file manager: the name must still be unambiguous
            listed = [printer.unique_files([name])[name]]
            revision = [revision.size, revision.timestamp, revision.revision]
        else:
            listed = printer.list_files(**where)
        current = next((f for f in listed if isinstance(f, dict) and f.get("filename") == name), {})
        if pending and not cloud:
            self._check_pending_size(pending, current)
        if (revision is not None or cloud and not pending) and (not current or revision != list(_revision(current))):
            raise ValueError(tr(FILE_CHANGED))
        payload = print_payload(listed, name, mapping, auto_leveling, vibration_compensation,
                                flow_calibration=flow_calibration, timelapse=timelapse, check=checker(printer))
        if cloud:   # CloudPrinter only. A pending upload and a same-named listed file cannot substitute for each other.
            payload = {**payload, kobra.LISTED: not pending}
            where["cloud_file"] = current["cloud_file"]
        if guard:
            guard()
            if via_cloud:
                where["guard"] = guard
        printer.start_print(payload, **where)
        return {"started": name}

    def cmd_file_delete(self, names, place="", cloud_refs=None):
        """Cloud storage needs one confirmed opaque reference per exact filename, all from the same selection."""
        printer = self._printer()
        requested = names
        names = valid_names(requested, checker(printer))
        where = self._where(printer, place)
        view = self._view()
        source = place or ("cloud" if view.get("transport") == "cloud" else "printer")
        active = (view.get("filename") or "").lstrip("/")
        # Check the entire batch before the transport can delete even one item. Moonraker paths include folders.
        if (view.get("state") in ("printing", "paused") and active in names
                and (not view.get("job_place") or view["job_place"] == source)):
            raise ValueError(tr("The current print uses %s. Remove it from the selection before deleting.") % active)
        if isinstance(printer, CloudPrinter):
            generation = self.generation

            def check():
                if not self._current(generation) or self._conn() is not printer.conn:
                    raise kobra.KobraError(tr("the selected printer changed; nothing was sent to it"))

            where["guard"] = check
            if source == "cloud":
                if len(names) != len(requested):
                    raise ValueError(tr(FILE_CHANGED))
                where["cloud_refs"] = cloud_refs
        if cloud_refs is not None and "cloud_refs" not in where:
            raise ValueError(tr(FILE_CHANGED))
        printer.delete_files(names, **where)
        cache = self._dcache(printer, place)
        with self._details_lock:   # cmd_files iterates the same dict on another command thread
            for n in names:
                cache.pop(n, None)
        try:
            if isinstance(printer, CloudPrinter):
                check()
            return self.cmd_files(place)
        except (kobra.KobraError, OSError, ValueError):
            # The delete was acknowledged. A failed read cannot establish which names remain.
            return {"unverified": True, "acknowledged": names}

    # Time-lapse videos. Neither command moves the printer, so both run while it prints too: like the file
    # commands they need only a connected printer.

    def cmd_videos(self):
        """Fresh list of the printer's time-lapse videos, as page rows."""
        return {"videos": video_rows(self._printer().list_videos())}

    def cmd_video_delete(self, name):
        """Delete one video. The page asks for the list again afterwards, so a delete that worked is never
        reported as failed because of the list."""
        self._printer().delete_video(valid_video_name(name))
        return {"deleted": name}
