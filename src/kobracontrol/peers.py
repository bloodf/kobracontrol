"""Finding the Spooler plugin running in this OrcaSlicer, and reading the stock list it publishes.

OrcaSlicer's plugin API has no call that lists the loaded plugins or passes messages between them,
and no way to hide a plugin's tab (see U1 Control's docs/spooler-contract.md, "Detecting Spooler":
https://github.com/bloodf/u1control/blob/main/docs/spooler-contract.md). The one channel the
host documents as shared is its data folder: every plugin may read and write there. So each plugin
writes a small presence file, refreshed every HEARTBEAT seconds while it is loaded:

    <data folder>/<plugin>/presence.json
    {"schema": "orca-plugin-presence", "version": 1, "plugin": "spooler", "plugin_version": "0.20.1",
     "session": "<random per load>", "pid": <process id>, "started": <unix s>, "ts": <unix s>,
     "state": "active" | "stopped", ...plugin fields}

Kobra Control's presence also lists every LAN printer it holds a connection to, while active:

    "printers": [{"host": "<address>", "device": "<device id or "">", "connected": bool,
        "boxes_reported": bool, "boxes": [<merged box IDs and public slot fields>],
        "holder": <optional user-set material and colour when no boxes were reported>}]

Kobra 3/S1 printers take one MQTT client only, so Spooler reads such a printer's slots from here and does not
log in itself while it is listed (connected or still connecting).

It also names, while active, the Spoolman link name of every printer it knows (each saved LAN printer, or with none
saved the one printer in use, when it has an address):

    "locations": [{"host": "<address as typed in Settings>", "name": "<name in its "<name> S<n>" links>"}]

Spooler links a slot of the printer at that address with that name, and never binds another listed name by a
fallback rule.

A peer counts as running only when its file says "active", was refreshed within FRESH seconds and
names this process: a file left on disk by an uninstalled, disabled, crashed or other OrcaSlicer
never does. Spooler also writes <data folder>/spooler/stock.json (parse_stock).

Free of the `orca` module.
"""

import json
import os
import re
import secrets
import stat
import threading
import time
import urllib.parse

import filelock
from filmatch import _replace   # os.replace retried while Windows refuses it to a reader
from i18n import lazy, tr
from spoolman import MAX_SLOTS, active_by_id

SCHEMA = "orca-plugin-presence"
VERSION = 1
STOCK_SCHEMA = "spooler-stock"
STOCK_VERSION = 1
SELF = "kobracontrol"
SPOOLER = "spooler"
PRESENCE_FILE = "presence.json"
STOCK_FILE = "stock.json"
PRINTS_FILE = "prints.json"   # finished prints Kobra Control booked, for Spooler's print history (note_print)
PRINTS_SCHEMA = "kobracontrol-prints"
PRINTS_VERSION = 1
PRINTS_MAX = 200
HEARTBEAT = 5.0       # seconds between presence refreshes
FRESH = 20.0          # a presence older than this is a peer that is gone
FUTURE_SLACK = 5.0    # a timestamp further ahead than this is not trusted
STOCK_STALE = 120.0   # a stock list older than this is shown as out of date
STOCK_WANT = 15.0     # seconds a stock request from the page keeps Spooler refreshing the list
STOCK_MAX = 2000      # rows read from stock.json
TEXT_MAX = 120
COLOUR_RE = re.compile(r"^#?([0-9A-Fa-f]{6})(?:[0-9A-Fa-f]{2})?$")

STATE_TEXT = {
    "active": lazy("Spooler is running in this OrcaSlicer."),
    "absent": lazy("Spooler isn't running in this OrcaSlicer."),
    "stopped": lazy("Spooler was unloaded or disabled."),
    "stale": lazy("Spooler stopped answering."),
    "other_process": lazy("Spooler is running in another OrcaSlicer window, not this one."),
    "incompatible": lazy("This Spooler version can't share its stock with Kobra Control."),
}


def data_root(path):
    """OrcaSlicer's data folder above `path` (storage path or package file): the parent of the nearest orca_plugins
    folder, only when it holds the system/ preset folder OrcaSlicer makes at startup before any plugin loads. A source
    checkout that merely sits in a folder named orca_plugins has none, so it is never taken for one. "" when not found."""
    if not path:
        return ""
    cur = os.path.abspath(path)
    while os.path.dirname(cur) != cur:
        if os.path.basename(cur) == "orca_plugins":
            data = os.path.dirname(cur)
            return data if os.path.isdir(os.path.join(data, "system")) else ""
        cur = os.path.dirname(cur)
    return ""


def peer_file(root, plugin, name=PRESENCE_FILE):
    return os.path.join(root, plugin, name) if root else ""


def _identified_print(record):
    return isinstance(record, dict) and isinstance(record.get("id"), str) and bool(record["id"])


def _confirmed_rows(record):
    """Only new, individually confirmed records support adding a missing slot."""
    rows = record.get("slots")
    if (record.get("confirmed_slots") is not True or not re.fullmatch("[0-9a-f]{32}", record["id"])
            or not 0 < (_num(record.get("finished_at")) or 0) < 1e12
            or any(not isinstance(record.get(k), str) for k in ("file", "printer", "model", "spoolman"))
            or not isinstance(rows, list) or not 0 < len(rows) <= MAX_SLOTS):
        raise ValueError("invalid print confirmation")
    result = {}
    for row in rows:
        slot = row.get("slot") if isinstance(row, dict) else None
        if type(slot) is not int or not 0 <= slot < MAX_SLOTS or slot in result:
            raise ValueError("ambiguous print slot")
        spool, grams = row.get("spool"), _num(row.get("grams"))
        if ("spool" not in row or (spool is not None and (type(spool) is not int or spool <= 0))
                or grams is None or not 0 < grams < 1e12 or round(grams, 2) != grams):
            raise ValueError("invalid confirmed amount")
        result[slot] = row
    if not any(row["spool"] for row in rows):
        raise ValueError("no confirmed spool")
    return result


def _add_print(prints, record):
    """Append a print or extend it in place. Old snapshots and conflicting amounts are immutable."""
    matches = [p for p in prints if p["id"] == record["id"]]
    rows = _confirmed_rows(record) if "confirmed_slots" in record else None
    if not matches:
        prints.append(record)
        return True
    if rows is None:
        return False
    fields = ("spoolman", "finished_at", "file", "printer", "model")
    if len(matches) != 1 or any(matches[0].get(k) != record.get(k) for k in fields):
        raise ValueError("conflicting print identity")
    old = _confirmed_rows(matches[0])
    for slot in rows.keys() & old.keys():
        if any(rows[slot][key] != old[slot][key] for key in ("grams", "spool")):
            raise ValueError("conflicting print slot")
    if rows.keys() <= old.keys():
        return False
    combined = {**rows, **old}
    matches[0]["slots"] = [combined[k] for k in sorted(combined)]
    return True


def _unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON key")
    return obj


def _finite_float(text):
    value = float(text)
    if _num(value) is None:
        raise ValueError("non-finite JSON number")
    return value


def read_json(path, *, raise_io=False):
    """Return (object, problem). Writers can distinguish a temporary I/O failure from invalid JSON."""
    if not path:
        return None, "missing"
    try:
        history = os.path.basename(path) == PRINTS_FILE
        if history and not stat.S_ISREG(os.lstat(path).st_mode):
            return None, "unreadable"
        with open(path, encoding="utf-8") as f:
            if history:   # this document is written back: don't silently discard a key or write Infinity
                data = json.load(f, object_pairs_hook=_unique_object, parse_float=_finite_float, parse_constant=_finite_float)
            else:
                data = json.load(f)
    except FileNotFoundError:
        return None, "missing"
    except OSError:
        if raise_io:
            raise
        return None, "unreadable"
    except ValueError:
        return None, "unreadable"
    return (data, "") if isinstance(data, dict) else (None, "not an object")


def write_json(path, value):
    """Whole-file replace: a reader sees the old file or the new one, never half of one."""
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    tmp = os.path.join(folder, ".%s.%d.%d.tmp" % (os.path.basename(path), os.getpid(), threading.get_ident()))
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(value, f, separators=(",", ":"))
        _replace(tmp, path)   # no fsync: a presence is rewritten every few seconds and only lives that long
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _num(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and value == value \
        and abs(value) != float("inf") else None


def _text(value):
    return value[:TEXT_MAX] if isinstance(value, str) else ""


def _slot(raw):
    """Only the feeder fields Spooler reads. Never publish raw reports, RFID tags, URLs or settings."""
    if not isinstance(raw, dict):
        return {}
    out = {}
    for key in ("index", "status", "consumables_percent"):
        n = _num(raw.get(key))
        if n is not None and 0 <= n <= 255:
            out[key] = n
    if "index" in raw and "index" not in out:
        out["index"] = None   # an invalid index must not become a positional one
    material = _text(raw.get("type"))
    if material and "://" not in material:
        out["type"] = material[:32]
    rgb = raw.get("color")
    if isinstance(rgb, list) and len(rgb) >= 3 and all(type(n) is int and 0 <= n <= 255 for n in rgb[:3]):
        out["color"] = rgb[:3]
    return out


def feeders(view):
    """Waiting, reported empty, or actual feeders. Keep the head's box -1 and each slot's own index."""
    raw = view.get("multi_color_box")
    boxes = []
    for box in raw[:17] if isinstance(raw, list) else ():
        bid = box.get("id") if isinstance(box, dict) else None
        if type(bid) is int and -1 <= bid < 16:
            slots = box.get("slots")
            boxes.append({"id": bid, "slots": [_slot(s) for s in slots[:4]] if isinstance(slots, list) else []})
    reported = view.get("boxes_reported") is True and (bool(boxes) or raw == [])
    out = {"boxes_reported": reported, "boxes": boxes}
    if reported and not boxes:
        held = _slot(view.get("holder"))
        if "type" in held and "color" in held:
            out["holder"] = {"type": held["type"], "color": held["color"]}
    return out


def peer_status(doc, now=None, pid=None, plugin=SPOOLER):
    """(state, detail) of a presence file's content; state is one of STATE_TEXT's keys."""
    now = time.time() if now is None else now
    pid = os.getpid() if pid is None else pid
    if doc is None:
        return "absent", ""
    if doc.get("schema") != SCHEMA or doc.get("plugin") != plugin:
        return "incompatible", "not a presence file"
    if doc.get("version") != VERSION:
        return "incompatible", "presence version %r" % (doc.get("version"),)
    ts, session = _num(doc.get("ts")), doc.get("session")
    if ts is None or not isinstance(session, str) or not session:
        return "incompatible", "presence without ts or session"
    if doc.get("pid") != pid:
        return "other_process", ""
    if doc.get("state") == "stopped":
        return "stopped", ""
    if doc.get("state") != "active":
        return "incompatible", "state %r" % (doc.get("state"),)
    if ts > now + FUTURE_SLACK or now - ts > FRESH:
        return "stale", "last seen %d s ago" % max(0, int(now - ts))
    return "active", ""


def normalize_origin(url):
    """One spelling per Spoolman address, without credentials: 'HTTP://Box:7912/' -> 'http://box:7912'.
    "" for none or an unusable value."""
    text = str(url or "").strip()
    if not text:
        return ""
    if "://" not in text:
        text = "http://" + text
    try:
        parts = urllib.parse.urlsplit(text)
        host, port = parts.hostname, parts.port
    except ValueError:
        return ""
    if not host or parts.scheme.lower() not in ("http", "https"):
        return ""
    scheme = parts.scheme.lower()
    default = {"http": 80, "https": 443}[scheme]
    netloc = ("[%s]" % host if ":" in host else host) + ("" if port in (None, default) else ":%d" % port)
    return "%s://%s%s" % (scheme, netloc, parts.path.rstrip("/"))


def _row(raw):
    """A stock row as kobracontrol shows it, or None when it isn't one."""
    if not isinstance(raw, dict):
        return None
    sid = raw.get("id")
    if not isinstance(sid, int) or isinstance(sid, bool) or sid <= 0:
        return None
    fid = raw.get("filament_id")
    colour = COLOUR_RE.match(raw.get("colour") or "") if isinstance(raw.get("colour"), str) else None
    colours = [m.group(1) for m in (COLOUR_RE.match(c) for c in (raw.get("colours") if isinstance(raw.get("colours"), list) else [])
                                                         if isinstance(c, str)) if m]
    return {
        "id": sid,
        "filament_id": fid if isinstance(fid, int) and not isinstance(fid, bool) else None,
        "name": _text(raw.get("name")), "vendor": _text(raw.get("vendor")) or "Generic",
        "material": _text(raw.get("material")), "location": _text(raw.get("location")),
        "colour": "#" + colour.group(1).upper() if colour else None,
        "colours": ["#" + c.upper() for c in colours[:8]],
        "remaining": _num(raw.get("remaining")), "initial": _num(raw.get("initial")),
        "low": raw.get("low") is True, "use_first": raw.get("use_first") is True,
    }


def parse_stock(doc, presence, now=None):
    """The stock list Spooler published, checked against its running presence.

    {"state": "ok" | "stale" | "missing" | "error" | "mismatch", "code", "text", "rows", "key", "ts", "origin", ...}
    "code" names the reason; "text" says it in the plugin's language.
    "key" names the Spooler run and Spoolman source the rows come from; an assignment made from a list
    with another key is refused. "mismatch": the file is from an earlier Spooler run or source.
    """
    now = time.time() if now is None else now
    out = {"state": "missing", "code": "waiting", "text": tr("Waiting for Spooler's stock list…"), "rows": [], "key": "",
           "ts": None, "origin": "", "source": "", "low_stock_grams": None}
    if doc is None:
        return out
    if doc.get("schema") != STOCK_SCHEMA or doc.get("version") != STOCK_VERSION:
        return {**out, "state": "error", "code": "format", "text": tr("Spooler's stock list has a format Kobra Control doesn't read.")}
    origin = doc.get("origin") if isinstance(doc.get("origin"), dict) else {}
    gen, session = origin.get("gen"), doc.get("session")
    if not isinstance(gen, int) or isinstance(gen, bool) or not isinstance(session, str) or not session:
        return {**out, "state": "error", "code": "no_origin", "text": tr("Spooler's stock list doesn't say where it came from.")}
    out.update(origin=normalize_origin(origin.get("url")), source=_text(origin.get("source")),
               ts=_num(doc.get("ts")), low_stock_grams=_num(doc.get("low_stock_grams")))
    if (presence or {}).get("session") != session:
        return {**out, "state": "mismatch", "code": "earlier_run", "text": tr("Spooler's stock list is from an earlier run; waiting for a new one.")}
    out["key"] = "%s:%d" % (session, gen)
    if out["source"] != "spoolman":
        return {**out, "key": "", "state": "error", "code": "not_spoolman", "text": tr("Spooler's spool source isn't Spoolman, so it has no stock to share.")}
    if doc.get("error"):
        return {**out, "state": "error", "code": "spoolman_error", "detail": _text(doc.get("error")),
                "text": tr("Spooler couldn't read Spoolman: %s") % _text(doc.get("error"))}
    spools = doc.get("spools")
    if not isinstance(spools, list):
        return {**out, "key": "", "state": "error", "code": "no_list", "text": tr("Spooler's stock list holds no spools list.")}
    out["rows"] = [_row(s) for s in active_by_id(spools[:STOCK_MAX]).values()]
    age = None if out["ts"] is None else now - out["ts"]
    if age is None or age > STOCK_STALE or age < -FUTURE_SLACK:
        out.update(state="stale", code="stale", text=tr("Spooler's stock list may be out of date."))
    else:
        out.update(state="ok", code="ok", text="")
    return out


class Presence:
    """This plugin's presence file, refreshed on a daemon thread from start() until stop().
    wants(): the plugin fields to publish, called on every refresh."""

    def __init__(self, root, plugin=SELF, version="", wants=None, log=print, heartbeat=HEARTBEAT, clock=time.time):
        self.root, self.plugin, self.version = root, plugin, version
        self.path = peer_file(root, plugin)
        self.session = secrets.token_hex(8)
        self.wants = wants or (lambda: {})
        self.log, self.heartbeat, self.clock = log, heartbeat, clock
        self.started = clock()
        self._stop = threading.Event()
        self._poke = threading.Event()
        self._thread = None
        self._failed = False
        self.links = 0      # unix ms of this plugin's last spool link change: peers re-read Spoolman when it moves
        self.printer = {}   # {"host", "name"} of the printer the tab shows: Spooler writes and reads links with this name
        self.printers = lambda: []   # the LAN printers Kobra Control holds (Service.shared_printers), for Spooler
        self.locations = lambda: []   # [{"host", "name"}] of every printer it knows (plugin.presence_locations)
        # With the plugin mesh (ui-foundation mesh.py): the file is written through mesh.sync_legacy, by one window
        # only; each refresh is also the mesh's beat (on_beat: its mailbox and the printers it publishes).
        self.mesh = None
        self.on_beat = lambda: None

    def fields(self):
        """What this plugin adds to the presence file (the rest is the file's own: schema, session, pid, ts...)."""
        return {"links": self.links, **({"printer": self.printer} if self.printer else {}),
                "wants": self.wants(), "printers": self._listed(self.printers), "locations": self._listed(self.locations)}

    def doc(self, state="active"):
        return {"schema": SCHEMA, "version": VERSION, "plugin": self.plugin, "plugin_version": self.version,
                "session": self.session, "pid": os.getpid(), "started": int(self.started), "ts": self.clock(),
                "state": state, "links": self.links, **({"printer": self.printer} if self.printer else {}),
                **({"wants": self.wants(), "printers": self._listed(self.printers),
                    "locations": self._listed(self.locations)} if state == "active" else {})}

    def _listed(self, fn):
        try:
            return fn()
        except Exception as e:   # a broken list must not stop the heartbeat: Spooler then connects itself
            self.log("kobracontrol: can't list the printers for Spooler (%r)" % e)
            return []

    def write(self, state="active"):
        if not self.path:
            return False
        if self.mesh is not None:
            try:
                if state != "active":
                    return self.mesh.stop_legacy()
                self.mesh.touch()
                self.mesh.sync_legacy(self.fields())   # False: another window writes the file, nothing wrong
                self._failed = False
            except Exception as e:   # the presence must never stop the plugin; said once
                if not self._failed:
                    self.log("kobracontrol: can't write %s (%r); Spooler won't see Kobra Control" % (self.path, e))
                self._failed = True
                return False
            try:   # the mesh's mailbox and the printers it publishes: never in the way of the file above
                self.on_beat()
            except Exception as e:
                self.log("kobracontrol: mesh beat failed (%r)" % (e,))
            return True
        try:
            write_json(self.path, self.doc(state))
        except OSError as e:
            if not self._failed:
                self.log("kobracontrol: can't write %s (%s); Spooler won't see Kobra Control" % (self.path, e))
            self._failed = True
            return False
        self._failed = False
        return True

    def start(self):
        if self._thread is not None or not self.path:
            return
        self.write()
        self._thread = threading.Thread(target=self._loop, name="kobracontrol-presence", daemon=True)
        self._thread.start()

    def poke(self):
        """Publish now (a new stock request) instead of at the next heartbeat."""
        self._poke.set()

    def _loop(self):
        while not self._stop.is_set():
            self._poke.wait(self.heartbeat)
            self._poke.clear()
            if not self._stop.is_set():
                self.write()

    def stop(self):
        """Say "stopped" so Spooler stops refreshing for us at once, rather than after FRESH seconds."""
        self._stop.set()
        self._poke.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(2.0)
        self._thread = None
        self.write("stopped")


class SpoolerLink:
    """What kobracontrol knows about Spooler: its presence and stock list, and what to ask of it."""

    def __init__(self, root, version="", log=print, clock=time.time):
        self.root, self.clock = root, clock
        self.lock = threading.Lock()
        self.stock_until = 0.0
        self.stock_request = 0
        self._prints_lock = threading.Lock()
        self._pending_prints = {}  # confirmed local receipts only, never requests to Spoolman
        self.presence = Presence(root, SELF, version, wants=self._wants, log=log, clock=clock)

    def _wants(self):
        with self.lock:
            return {"stock_until": self.stock_until, "stock_request": self.stock_request}

    def want_stock(self, refresh=False):
        """Keep Spooler refreshing the stock list for STOCK_WANT seconds. Only a new want (or a refresh) is published at
        once; renewing one already out reaches Spooler with the presence heartbeat, not a file write per page lease."""
        with self.lock:
            now = self.clock()
            new = refresh or self.stock_until <= now
            self.stock_until = now + STOCK_WANT
            if refresh:
                self.stock_request += 1
        if new:
            self.presence.poke()

    def links_changed(self):
        """A spool link changed here: say so in the presence now, so Spooler's open tab re-reads Spoolman."""
        self.presence.links = int(self.clock() * 1000)
        self.presence.poke()

    def set_printer(self, host, name):
        """The printer the tab shows, by address and the name its slot links use."""
        printer = {"host": str(host or ""), "name": str(name or "")} if host else {}
        if printer != self.presence.printer:
            self.presence.printer = printer
            self.presence.poke()

    def note_print(self, record):
        """Share confirmed slots. A busy history file must never cause another inventory request."""
        path = peer_file(self.root, SELF, PRINTS_FILE)
        try:
            if not path or not _identified_print(record):
                raise ValueError("missing history location or print id")
            record = {**record, "spoolman": normalize_origin(record.get("spoolman"))}
            with self._prints_lock:
                pending = self._pending_prints.get(record["id"])
                if pending is not None:
                    if _add_print([pending], record):
                        pending["slots"] = [row.copy() for row in pending["slots"]]
                    return True  # the next tracker tick writes the combined receipt
                try:
                    self._write_print(path, record)
                except OSError as e:
                    if record.get("confirmed_slots") is not True:
                        raise
                    _confirmed_rows(record)
                    if len(self._pending_prints) >= PRINTS_MAX:
                        self._pending_prints.pop(next(iter(self._pending_prints)))
                        self.presence.log("kobracontrol: oldest pending print expired before history could be saved")
                    self._pending_prints[record["id"]] = {**record, "slots": [row.copy() for row in record["slots"]]}
                    self.presence.log("kobracontrol: shared history write deferred (%s)" % e)
                return True
        except (OSError, ValueError, RecursionError) as e:
            self.presence.log("kobracontrol: can't write %s (%s); Spooler's history won't show this print" % (path, e))

    def retry_prints(self):
        """Retry only local history writes. Leave an incompatible or unreadable file untouched."""
        path = peer_file(self.root, SELF, PRINTS_FILE)
        with self._prints_lock:
            for key, record in list(self._pending_prints.items()):
                try:
                    self._write_print(path, record, wait=0)
                except OSError:
                    break  # still locked or unwritable
                except (ValueError, RecursionError) as e:
                    self.presence.log("kobracontrol: incompatible print history, skipped pending receipt (%s)" % e)
                del self._pending_prints[key]

    @staticmethod
    def _write_print(path, record, wait=None):
        with filelock.locked(path, wait=wait):
            doc, problem = read_json(path, raise_io=True)
            if problem == "missing":
                if os.path.lexists(path):
                    raise OSError("print history changed while reading")
                doc = {"schema": PRINTS_SCHEMA, "version": PRINTS_VERSION, "prints": []}
            elif (problem or doc.get("schema") != PRINTS_SCHEMA or type(doc.get("version")) is not int
                  or doc["version"] != PRINTS_VERSION or not isinstance(doc.get("prints"), list)
                  or not all(_identified_print(p) for p in doc["prints"])):
                raise ValueError(problem or "incompatible print history")
            prints = doc["prints"]
            if _add_print(prints, record):
                write_json(path, {**doc, "prints": prints[-PRINTS_MAX:]})

    def spooler(self):
        """{"state", "text", "detail", "version", "session", "origin", "links", ...} of the Spooler plugin. "links" moves
        whenever Spooler linked or unlinked a spool (0 from a Spooler that doesn't say)."""
        doc, _ = read_json(peer_file(self.root, SPOOLER))
        state, detail = peer_status(doc, self.clock())
        spoolman = (doc or {}).get("spoolman") if isinstance((doc or {}).get("spoolman"), dict) else {}
        provides = (doc or {}).get("provides") if isinstance((doc or {}).get("provides"), dict) else {}
        if state == "active" and provides.get("stock") != STOCK_VERSION:
            state, detail = "incompatible", "stock list version %r" % (provides.get("stock"),)
        books = provides.get("books") if state == "active" else None
        return {"state": state, "text": tr(STATE_TEXT[state]), "detail": detail,
                "version": _text((doc or {}).get("plugin_version")),
                # Printer kinds whose filament use Spooler itself books in Spoolman, when its presence says so.
                # Spooler 0.26 never books an Anycubic printer (its Kobra link reads slots only, no print state),
                # and does not say so; a version that does book one must list "anycubic" here.
                "books_anycubic": isinstance(books, list) and "anycubic" in books,
                "session": (doc or {}).get("session") if state == "active" else "",
                "origin": normalize_origin(spoolman.get("origin")) if state == "active" else "",
                "links": _num((doc or {}).get("links")) or 0 if state == "active" else 0}

    def stock(self):
        """(spooler, stock): the peer and, while it runs, its stock list."""
        peer = self.spooler()
        if peer["state"] != "active":
            return peer, {**parse_stock(None, None), "state": "unavailable", "code": "unavailable", "text": peer["text"]}
        doc, problem = read_json(peer_file(self.root, SPOOLER, STOCK_FILE))
        if doc is None and problem != "missing":
            return peer, {**parse_stock(None, None), "state": "error", "code": "unreadable", "text": tr("Spooler's stock list is unreadable.")}
        return peer, parse_stock(doc, peer, self.clock())
