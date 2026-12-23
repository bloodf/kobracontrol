"""One flat, validated settings store (page, printer agent, scripts). Free of the `orca` module.
The printer's MQTT credentials live in memory only, the upload bridge's key in its own file (bridge.py). Two fields may
hold a secret: a camera stream URL with a user name and password (camera_url, rtsp://user:password@host/...) and a
Spoolman address with them (spoolman_url, https://user:password@host), kept as typed in settings.json and
settings.json.bak; the Device tab, web access and Save diagnostics hide them (connection.public_url)."""

import contextlib
import hmac
import ipaddress
import json
import os
import re
import threading
import time
import uuid

import connection
import filelock
from filmatch import _replace   # os.replace retried while Windows refuses it to a reader
import i18n
from i18n import tr
import printsetup
import spoolman

DEFAULT_PRINTER_NAME = "Anycubic Kobra X"
UI_LANGUAGES = ("auto",) + i18n.LANGUAGES   # "auto": OrcaSlicer's language, then the system's
DEFAULTS = {
    "host": "",                          # printer address override; "" = the one in the printer preset
    "printer_name": DEFAULT_PRINTER_NAME,  # also the Spoolman location prefix of the slot bindings
    "ui_language": "auto",
    "ffmpeg_path": "",                   # "" = look ffmpeg up on PATH
    "camera_url": "",                    # "" = the stream the printer announces; else that URL (http, https, rtsp)
    "camera_enabled": False,
    "auto_leveling": True,               # print options default
    "vibration_compensation": True,      # also the default of OrcaSlicer prints: its Print dialog has no such option
    "flow_calibration": False,
    "timelapse": False,
    "spoolman_url": "",
    "spoolman_auto": True,               # bind a spool when a slot changes
    "spoolman_report_usage": True,       # deduct each slot's grams when a print finishes
    "spoolman_tag_field": "",            # spool extra field holding a slot's RFID tag (its SKU); "" = tags off
    "spoolman_refresh_s": 30,            # the page re-reads Spoolman this often while it shows (0 = off; 10-300)
    "spooler_hint_dismissed": False,
    "setup_hint_dismissed": False,       # the Dashboard's "Print from OrcaSlicer" steps: "Don't show again"
    "print_dialog": True,                # "Show print setup before sending": Kobra Control's window after OrcaSlicer's Print
    "remember_print_options": True,      # its options start from the last ones chosen for that printer
    "print_memory": {},                  # printer -> {option: bool}, the last options chosen (printsetup.remember)
    "bridge_enabled": False,             # Upload-and-Print bridge (bridge.py): opt-in
    "console_enabled": False,            # the G-code console (gconsole.py, Rinkhals only): opt-in, the Kobra Control tab only
    "raw_reports": False,                # Save diagnostics adds the printer's raw slot/Print Assist reports (opt-in)
    "bridge_port": 8765,
    "web_enabled": False,                # web access (webaccess.py): opt-in; the token's digest lives in web_access.json
    "web_bind": "127.0.0.1",             # 127.0.0.1, 0.0.0.0 or one IPv4 address of this computer
    "web_port": 8780,
    "web_hosts": [],                     # extra host names a browser may use (a Tailscale MagicDNS name)
    "dashboard": {},   # the Dashboard's layouts (clean_dashboard); {} = the page's default
    "cloud_enabled": False,              # Anycubic Cloud (cloud.py): opt-in; its tokens live in cloud.json, not here
    "cloud_printer": "",                 # before 0.28: the cloud printer id in use; now a saved printer (adopt_cloud)
    "cloud_known": [],                   # the account's cloud printer ids already offered to Settings > Printers
    "spoolman_origins": [],              # scheme://host of the Spoolman servers used (Spooler's too), asked for at load
    "printers": [],                      # Settings > Printers: [{id, name, host, cloud}]; [] = one printer, as above
    "active_printer": "",                # the id of the printer in use; its name, address and cloud id stand in for
                                         # printer_name, host and cloud_printer (effective())
}
PER_PRINTER = {"host": "host", "printer_name": "name", "cloud_printer": "cloud",
               "camera_url": "camera_url"}   # setting -> printer entry field
MAX_PRINTERS = 16
MAX_ORIGINS = 4
MAX_KNOWN = 512   # cloud printer ids remembered as offered; an account past this re-offers its oldest removed ones
PORT_RANGE = (1024, 65535)
WEB_HOSTS_MAX = 8
HOST_NAME_RE = re.compile(r"(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*")
REFRESH_RANGE = (10, 300)


DASHBOARD_MAX_BYTES = 32_000   # the page's dashboard layouts (settings "dashboard"), serialized


def clean_dashboard(value):
    """The page's dashboard layouts as stored: {"v": 1, "active": n, "layouts": [{"name", "items": [{"id", "x", "y",
    "w", "h", "cfg"}]}]}. The shape and the size only: the page itself drops widgets it does not know and brings sizes
    within each widget's limits. None when the value is not a dashboard (the stored one is kept)."""
    if not isinstance(value, dict) or value.get("v") != 1:
        return None
    layouts = value.get("layouts")
    if not isinstance(layouts, list) or not 1 <= len(layouts) <= 12:
        return None
    out = []
    for layout in layouts:
        if not isinstance(layout, dict) or not isinstance(layout.get("name"), str) or not isinstance(layout.get("items"), list) \
                or len(layout["items"]) > 40:
            return None
        items = []
        for it in layout["items"]:
            if not isinstance(it, dict) or not isinstance(it.get("id"), str) or not 0 < len(it["id"]) <= 40 \
                    or not all(type(it.get(k)) is int and 0 <= it[k] <= 200 for k in ("x", "y", "w", "h")):
                return None
            item = {k: it[k] for k in ("id", "x", "y", "w", "h")}
            cfg = it.get("cfg")
            if cfg is not None:
                if not isinstance(cfg, dict) or not all(isinstance(k, str) and type(v) in (str, int, float, bool) for k, v in cfg.items()):
                    return None
                item["cfg"] = dict(cfg)
            items.append(item)
        out.append({"name": layout["name"][:40], "items": items})
    active = value.get("active")
    clean = {"v": 1, "active": active if type(active) is int and 0 <= active < len(out) else 0, "layouts": out}
    return clean if len(json.dumps(clean)) <= DASHBOARD_MAX_BYTES else None


def printer_label(name):
    """The printer name as stored: whitespace collapsed, at most 56 characters, never empty."""
    return " ".join(str(name or "").split())[:56] or DEFAULT_PRINTER_NAME


def host_key(host):
    """One spelling of a printer address, as the connection uses it: "HTTP://192.0.2.5:80/x" -> "192.0.2.5"."""
    text = str(host or "").strip().strip('"').lower().split("://", 1)[-1].split("/", 1)[0]
    if text.startswith("["):
        return text[1:].split("]", 1)[0]
    return text.rsplit(":", 1)[0] if text.count(":") == 1 else text


def _unique_name(name, taken):
    """name, else "name 2", "name 3"... (cut to fit the 56 characters) when a name in taken (lower case) has it."""
    out, n = name, 1
    while out.lower() in taken:
        n += 1
        out = name[:56 - len(" %d" % n)].rstrip() + " %d" % n
    return out


def clean_printers(value):
    """Settings > Printers as stored: [{id, name, host, cloud}] and, when set, camera_url. Unique ids, each with an
    address or a cloud printer id. Names are made unique (ignoring case: "Shop", "Shop 2"); an address or a cloud
    printer id already saved on an earlier printer is dropped from a later one, and a printer left with neither is
    dropped. A blank camera URL is left off the entry (the printer's own stream). None when the value is not such a
    list, or a camera URL is not a stream URL."""
    if not isinstance(value, list) or len(value) > MAX_PRINTERS:
        return None
    out, ids, names, hosts, clouds = [], set(), set(), set(), set()
    wanted = {printer_label(p.get("name")).lower() for p in value if isinstance(p, dict) and isinstance(p.get("name", ""), str)}
    fields = ("id", "name", "host", "cloud", "camera_url")
    for p in value:
        if not isinstance(p, dict) or not all(isinstance(p.get(k, ""), str) for k in fields):
            return None
        pid, host, cloud = p.get("id", ""), p.get("host", "").strip(), p.get("cloud", "")
        camera = connection.clean_camera_url(p.get("camera_url", ""))
        if camera is None or not (0 < len(pid) <= 40 and pid.isalnum()) or pid in ids or len(host) > 253 or " " in host \
                or not (cloud == "" or (cloud.isdigit() and len(cloud) <= 20)) or not (host or cloud):
            return None
        ids.add(pid)
        host = "" if host and host_key(host) in hosts else host
        cloud = "" if cloud and cloud in clouds else cloud
        if not (host or cloud):   # the same printer saved twice: the first one stays
            continue
        hosts.add(host_key(host) if host else None)
        clouds.add(cloud or None)
        name = printer_label(p.get("name"))   # a later duplicate takes a name no printer in the list asks for
        name = _unique_name(name, names | wanted) if name.lower() in names else name
        names.add(name.lower())
        entry = {"id": pid, "name": name, "host": host, "cloud": cloud}
        if camera:
            entry["camera_url"] = camera
        out.append(entry)
    return out


def kept_id(raw, printers, pid):
    """The id that stands for raw printer pid after clean_printers dropped it as a duplicate: the kept printer with its
    address or cloud printer id; pid itself when it was kept or isn't known."""
    if any(p["id"] == pid for p in printers):
        return pid
    gone = next((p for p in raw if isinstance(p, dict) and p.get("id") == pid), None)
    if gone is None:
        return pid
    host, cloud = host_key(gone.get("host", "")), gone.get("cloud", "")
    same = next((p for p in printers if (host and p["host"] and host_key(p["host"]) == host) or (cloud and p["cloud"] == cloud)), None)
    return same["id"] if same else pid


def _dropped(wanted, kept):
    """True when clean_printers dropped a printer of wanted, or its address or cloud printer id (a duplicate)."""
    return len(kept) != len(wanted) or any(bool(k["host"]) != bool(w.get("host", "").strip()) or k["cloud"] != w.get("cloud", "")
                                          for k, w in zip(kept, wanted))


def renames(before, after):
    """{old name: new name} for each saved printer whose name changed between two effective() settings; the one
    printer of printer_name (no saved printers) too."""
    old = {p["id"]: p["name"] for p in before.get("printers") or ()}
    out = {old[p["id"]]: p["name"] for p in after.get("printers") or () if old.get(p["id"], p["name"]) != p["name"]}
    if not (before.get("printers") or after.get("printers")) and before.get("printer_name") != after.get("printer_name"):
        out[before["printer_name"]] = after["printer_name"]
    return out


def active(cfg):
    """The saved printer in use (Settings > Printers), or None: then the one printer of host and printer_name."""
    return next((p for p in cfg.get("printers") or () if p["id"] == cfg.get("active_printer")), None)


def new_id(printers):
    """A short id no saved printer has (letters and digits, as clean_printers wants)."""
    taken = {p["id"] for p in printers}
    while True:
        pid = uuid.uuid4().hex[:8]
        if pid not in taken:
            return pid


def _cloud_id(value):
    """A cloud printer id as clean_printers keeps it, else ""."""
    text = str(value or "")
    return text if text.isdigit() and len(text) <= 20 else ""


def adopt_cloud(cfg, found, lan_host=""):
    """The changes that put the signed-in account's printers (found: [{id, name, model}], cmd_cloud_printers) into
    Settings > Printers, each once: one the user removed since is not added again (cloud_known). With no saved printers
    yet and a LAN address known (host, else lan_host: the printer the tab found, the preset's or a remembered one), the
    printer used until now comes first and stays in use, with its name (the Spoolman links), that address and the cloud
    printer chosen before 0.28 (cloud_printer, which moves into it): with the cloud off it is still reached over the LAN.
    Without an address, the printer in use is left as it is (the one printer of host, printer_name and cloud_printer).
    {} when nothing changes, or when the list would not be valid (nothing is ever dropped)."""
    known = list(cfg.get("cloud_known") or ())
    fresh, seen = [], set(known)
    for p in found:
        pid = _cloud_id(p.get("id"))
        if pid and pid not in seen:
            seen.add(pid)
            fresh.append((pid, p))
    saved, active_id = list(cfg.get("printers") or ()), cfg.get("active_printer") or ""
    printers, changes = list(saved), {}
    host = cfg.get("host") or lan_host
    if not printers and host:
        first = {"id": new_id(printers), "name": printer_label(cfg.get("printer_name")), "host": host,
                 "cloud": _cloud_id(cfg.get("cloud_printer"))}
        if cfg.get("camera_url"):   # the one printer's stream stays with it
            first["camera_url"] = cfg["camera_url"]
        printers, active_id, changes["cloud_printer"] = [first], first["id"], ""
    for pid, p in fresh:
        if not any(q["cloud"] == pid for q in printers) and len(printers) < MAX_PRINTERS:
            name = str(p.get("name") or p.get("model") or "").strip() or DEFAULT_PRINTER_NAME
            printers.append({"id": new_id(printers), "name": name, "host": "", "cloud": pid})
    cleaned = clean_printers(printers)
    listed = {p["cloud"] for p in cleaned or ()}   # one left out for want of room is offered again once there is some
    fresh = [(pid, p) for pid, p in fresh if pid in listed]
    if cleaned is None or (not fresh and cleaned == saved):
        return {}
    if active_id and not any(p["id"] == active_id for p in cleaned):
        active_id = cleaned[0]["id"] if cleaned else ""
    changes.update({"printers": cleaned, "active_printer": active_id,
                    "cloud_known": (known + [pid for pid, _ in fresh])[-MAX_KNOWN:]})
    return changes


def _clean(key, value):
    """The value to store for key, or None when it is not valid."""
    default = DEFAULTS[key]
    if key == "ui_language":
        return value if value in UI_LANGUAGES else None
    if key == "spoolman_refresh_s":
        return value if type(value) is int and (value == 0 or REFRESH_RANGE[0] <= value <= REFRESH_RANGE[1]) else None
    if key in ("bridge_port", "web_port"):
        return value if type(value) is int and PORT_RANGE[0] <= value <= PORT_RANGE[1] else None
    if type(value) is not type(default):
        return None
    if key == "spoolman_url":
        return spoolman.clean_url(value, strict=False)
    if key == "spoolman_tag_field":   # a Spoolman extra field key
        value = value.strip().lower()
        ok = value == "" or (re.fullmatch(r"[a-z0-9_]{1,64}", value) and value != spoolman.PRESET_FIELD)
        return value if ok else None   # never the preset field: Remember would overwrite the preset's name
    if key == "printer_name":
        return printer_label(value)
    if key == "print_memory":
        return printsetup.clean_memory(value)
    if key == "dashboard":
        return clean_dashboard(value)
    if key == "spoolman_origins":
        return [o for o in value if isinstance(o, str) and o.startswith(("http://", "https://")) and len(o) <= 200][-MAX_ORIGINS:]
    if key == "printers":
        return clean_printers(value)
    if key == "active_printer":
        return value if len(value) <= 40 else None
    if key == "cloud_printer":
        return value if value == "" or (value.isdigit() and len(value) <= 20) else None
    if key == "cloud_known":
        return [v for v in value if isinstance(v, str) and v.isdigit() and len(v) <= 20][-MAX_KNOWN:]
    if key == "camera_url":
        return connection.clean_camera_url(value)
    if key == "web_bind":
        return clean_bind(value)
    if key == "web_hosts":
        return clean_hosts(value)
    return value.strip() if isinstance(value, str) else value


def clean_bind(value):
    """127.0.0.1, 0.0.0.0 or one IPv4 address of this computer (never a name), or None."""
    try:
        return str(ipaddress.IPv4Address(value.strip()))
    except ValueError:
        return None


def clean_hosts(value):
    """Extra host names a browser may use for web access, lower case, at most WEB_HOSTS_MAX; None when one is not a
    name (an IP address needs no entry)."""
    if len(value) > WEB_HOSTS_MAX:
        return None
    out = []
    for name in value:
        name = name.strip().lower().rstrip(".") if isinstance(name, str) else ""
        if not HOST_NAME_RE.fullmatch(name) or re.fullmatch(r"[0-9.]+", name):
            return None
        if name not in out:
            out.append(name)
    return out


@contextlib.contextmanager
def _nothing():
    yield False


def invalid(changes):
    """The known keys of changes whose value would not be stored, sorted."""
    return sorted(k for k, v in changes.items() if k in DEFAULTS and _clean(k, v) is None)


class InvalidSettings(ValueError):
    """The page marks these fields without including any of their values in the error."""

    def __init__(self, keys):
        super().__init__(tr("not a valid setting: %s; nothing was saved") % ", ".join(keys))
        self.keys = list(keys)


class PrinterChanged(ValueError):
    def __init__(self):
        super().__init__(tr("The saved printer changed. Review the latest settings. Discard restores the saved values."))


_revision_key = uuid.uuid4().bytes


def printer_guard(cfg, full=False):
    """Compare the record the user saw, even in a Device tab where camera credentials are redacted."""
    record = [cfg[k] for k in PER_PRINTER]
    if full:
        record.append(cfg["printers"])
    packed = json.dumps(record, sort_keys=True).encode()
    return {"id": cfg["active_printer"], "revision": hmac.digest(_revision_key, packed, "sha256").hex()}


# False while the plugin registers (before OrcaSlicer was asked for its permissions, when a write is refused): a damaged
# settings file is then read around, and set aside on the first read after.
WRITES_ALLOWED = True

class Store:
    """JSON file at `path`, or load() -> text / save(text) callables when no path is available. Several OrcaSlicer
    windows may share the file: what another one saved is read back before showing or changing anything, a change is
    made on the file as it is now (under filelock), and the last good file is kept as <path>.bak, so a damaged or
    empty settings.json never loses the saved printers."""

    def __init__(self, path=None, load=None, save=None, log=print):
        self.path, self._load, self._save, self.log = path, load, save, log
        self.lock = threading.RLock()
        self._stamp, self._unread = None, None
        self.data = self._read()

    def _stat(self):
        try:
            st = os.stat(self.path)
            return st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size
        except OSError:
            return None

    @staticmethod
    def _parse(path):
        """The object in the file; None when it is missing; raises ValueError when it is damaged or empty."""
        try:
            with open(path, encoding="utf-8") as f:
                data = json.loads(f.read())
        except FileNotFoundError:
            return None
        if not isinstance(data, dict):
            raise ValueError("not an object")
        return data

    def _read(self):
        if not self.path:
            try:
                data = json.loads(self._load()) if self._load else {}
            except (OSError, ValueError, TypeError):
                return {}
            return data if isinstance(data, dict) else {}
        self._stamp, self._unread = self._stat(), None
        try:
            data = self._parse(self.path)
            return {} if data is None else data
        except OSError as e:   # can't be read right now (a lock, a permission): kept as it is, read again next time
            why, damaged = e, False
            self._unread = e   # update() writes nothing over it
        except ValueError as e:
            why, damaged = e, True
        aside = ""
        if damaged and WRITES_ALLOWED:   # kept for a look, never overwritten by the next save
            aside = "%s.bad-%d" % (self.path, int(time.time()))
            try:
                _replace(self.path, aside)
            except OSError:
                aside = ""
        self._stamp = None   # read again: a damaged file set aside once writes are allowed
        try:
            data = self._parse(self.path + ".bak") or {}
        except (OSError, ValueError):
            data = {}
        self.log("kobracontrol: settings.json could not be read (%s)%s; %s" % (
            why, "; kept as %s" % aside if aside else "",
            "the last good copy (settings.json.bak) is used" if data else "the defaults are used"))
        return data

    def _refresh(self, *, saving=False):
        """Readers can cache metadata. Under the write lock compare against the actual file, even when a
        replacement has the same timestamp and size. A missing file can have a recovered .bak in memory."""
        if self.path and ((saving and self._stamp is not None) or self._stat() != self._stamp):
            self.data = self._read()

    def _write(self, data):
        text = json.dumps(data, indent=1, sort_keys=True)
        if self.path:
            for path in (self.path + ".bak", self.path):   # .bak first: it never holds less than the file
                tmp = filelock.tmp_name(path)
                try:
                    with open(tmp, "w", encoding="utf-8") as f:
                        f.write(text)
                    _replace(tmp, path)
                except OSError:
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass
                    if path == self.path:
                        raise
            self._stamp = self._stat()
        elif self._save:
            self._save(text)
        self.data = data

    def effective(self):
        with self.lock:
            self._refresh()
            return self._effective(self.data)

    @staticmethod
    def _effective(data):
        out = dict(DEFAULTS)
        for key in DEFAULTS:
            if key in data:
                clean = _clean(key, data[key])
                if clean is not None:
                    out[key] = clean
        chosen = active(out)
        if chosen is not None:   # a field a printer saved before it existed (camera_url) is the default
            out.update({key: chosen[field] if field in chosen else DEFAULTS[key] for key, field in PER_PRINTER.items()})
        return out

    def raw(self):
        with self.lock:
            self._refresh()
            return dict(self.data)

    def update(self, changes, *, guard=None, select=False):
        """Validate and persist {key: value}; unknown or invalid keys are ignored. Returns effective(). While a saved
        printer is in use, its name, address, cloud printer id and camera URL (PER_PRINTER) are saved on that printer."""
        with self.lock, filelock.locked(self.path) if self.path else _nothing():
            # Older pages repeated the whole list to switch. An unedited cached list is never a list edit.
            if (guard is None and isinstance(changes, dict) and set(changes) == {"printers", "active_printer"}
                    and changes["printers"] and changes["printers"] == self.data.get("printers")
                    and changes["active_printer"] != self.data.get("active_printer")):
                changes, select = {"active_printer": changes["active_printer"]}, True
            self._refresh(saving=True)
            if self._unread is not None:   # a file that can't be read now is never replaced by the defaults or .bak
                raise OSError(tr("settings.json can't be read now (%s); nothing was saved") % self._unread)
            before = self._effective(self.data)
            if select and not any(p["id"] == changes["active_printer"] for p in before["printers"]):
                raise PrinterChanged()
            if guard is not None:
                if guard != printer_guard(before, full="printers" in changes):
                    raise PrinterChanged()
                if (PER_PRINTER.keys() & changes.keys() and
                        changes.get("active_printer", before["active_printer"]) != before["active_printer"]):
                    raise PrinterChanged()
            data = dict(self.data)
            for key, value in (changes if isinstance(changes, dict) else {}).items():
                clean = _clean(key, value) if key in DEFAULTS else None
                if clean is not None:
                    data[key] = clean
            if isinstance(changes, dict) and _clean("printers", changes.get("printers")) is not None \
                    and data.get("active_printer"):   # the printer in use saved twice: the kept one is in use
                data["active_printer"] = kept_id(changes["printers"], data["printers"], data["active_printer"])
            # The one printer's stream, kept when the first saved printer is added and the list did not carry it.
            if isinstance(changes, dict) and data.get("printers") and "printers" in changes \
                    and not (self.data.get("printers") or []) and data.get("camera_url") \
                    and not any(p.get("camera_url") for p in data["printers"]):
                host = host_key(self.data.get("host") or "")
                wanted, placed = [], False
                for p in data["printers"]:
                    if not placed and p.get("host") and (not host or host_key(p["host"]) == host):
                        p, placed = dict(p, camera_url=data["camera_url"]), True
                    wanted.append(p)
                if not placed and wanted:
                    wanted[0] = dict(wanted[0], camera_url=data["camera_url"])
                edited = clean_printers(wanted)
                if edited is not None:
                    data["printers"] = edited
            chosen = active(self._effective(data)) if active(before) is not None else None
            if chosen is not None and isinstance(changes, dict):
                mine = [k for k in PER_PRINTER if k in changes and k in data]
                if mine:
                    own = {PER_PRINTER[k]: data[k] for k in mine}
                    wanted = [dict(p, **own) if p["id"] == chosen["id"] else p for p in data["printers"]]
                    edited = clean_printers(wanted)
                    if edited is None:
                        raise InvalidSettings([k for k in ("host", "cloud_printer") if k in mine] or mine)
                    if _dropped(wanted, edited):   # another saved printer has it: never lost
                        raise ValueError(tr("another saved printer has this address or cloud printer; nothing was saved"))
                    data["printers"] = edited
                for k in mine:   # what was stored for the one printer stays as it was
                    if k in self.data:
                        data[k] = self.data[k]
                    else:
                        del data[k]
            if data != self.data:
                self._write(data)
            return self.effective()


def serialize_strings(values):
    """OrcaSlicer's ";"-separated string list: an entry with a space, ";", quote or backslash is quoted."""
    out = []
    for v in values:
        v = str(v)
        if (len(values) == 1 and not v) or any(c in v for c in ' ;\t\\"\r\n'):
            v = '"' + v.replace("\\", "\\\\").replace('"', '\\"').replace("\r", "\\r").replace("\n", "\\n") + '"'
        out.append(v)
    return ";".join(out)


def parse_strings(value):
    """Inverse of serialize_strings; also takes a list (what OrcaSlicer may hand back)."""
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value]
    text, out, cur, quoted, i = str(value or ""), [], [], False, 0
    if not text.strip():
        return []
    while i < len(text):
        c = text[i]
        if quoted and c == "\\" and i + 1 < len(text):
            i += 1
            cur.append({"n": "\n", "r": "\r"}.get(text[i], text[i]))
        elif c == '"':
            quoted = not quoted
        elif c == ";" and not quoted:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(c)
        i += 1
    out.append("".join(cur))
    return out


def with_pipeline(value, name):
    """A slicing_pipeline_plugin value with `name` added, or None when it is there already."""
    entries = parse_strings(value)
    if name in entries:
        return None
    return serialize_strings([e for e in entries if e] + [name])
