"""Printer-side work for the printer agent and the Kobra Control tab, kept free of the `orca` module.

One `connection.Connection` (MQTT session + `kobra.State`) per printer address, shared by the agent and the
tab. (The printer does not require this: two MQTT sessions were observed side by side on firmware 2.0.2.8. One
connection keeps one state and one stream of reports. Reports are shared by every client of the printer, so a
report caused by another client's command can reach us; nothing here takes one as the answer to our command.)
Threads, all the plugin's own: each connection's loop; one command worker (page commands run in order);
one monitor (status and camera for the page, only while it holds a lease); one tracker (filament use and
Spoolman follow-up for every connected printer). Pause and stop run at once on their own short-lived thread.

Every page request is tied to the printer that was selected when it arrived (generation). A queued request
whose printer is no longer selected is dropped before it does anything; pause and stop are pinned to the
printer they were pressed for. Every command checks the printer's current state itself (`can_flags`), so a
command the state does not allow is refused whatever the page shows.
"""

import base64
import contextlib
import math
import os
import queue
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.parse
import traceback
import types

import ace
import camera
import checkup
import cloud
import rinkhals
import spooler_bridge
import diagnostics
import gconsole
import gcode_check
import holder
import certs
import connection
from connection import camera_url_for, find_and_save_certificate  # noqa: F401  (plugin.py imports them here)
import kobra
import locate
import peers
import printsetup
import profiles
import requirements
import settings
import spoolman as sm
import usage
from locating import ORIGIN_TEXT, RELOCATE_EVERY, LocatingMixin  # noqa: F401  (tests read RELOCATE_EVERY here)
from jobs import CONNECT_WAIT, PRINT_OPTIONS, JobsMixin, plate_source, remote_name, supported_task  # noqa: F401  (re-exported for callers)
from cloud_camera import CloudCameraMixin
from files import FilesMixin
from stockview import StockMixin
from usage import UsageMixin
from i18n import lazy, tr

LEASE_SECONDS = 25.0   # the page renews it every 10 s while shown, and lets go at once when hidden
RELAY, COPY, MJPEG = "the built-in player", "ffmpeg's H.264 copy", "the MJPEG reader"   # readers a stream may refuse
UNTIL_OFF_S = 1e9   # a refusal that lasts until the camera is turned off (touch drops all but the infinite ones)
RELAY_RETRY_S = (60.0, 3600.0)   # a stream the built-in player refused goes to ffmpeg 60 s, then 5x longer each
                                # time it is refused again (5 min, 25 min, 1 h at most), then is tried again; one it
                                # took but never played stays with a working ffmpeg for the camera session (#248)
STATUS_EVERY = 1.0
TAG_SYNC_RETRY = 60.0   # s: the connect-time tag sync (#189) after Spoolman failed
AMBIGUOUS_TAGS_MAX = 64   # per printer: tags two ready slots reported at once, kept out of automatic tag linking
URGENT = ("pause", "stop")      # never wait behind the command worker
# Own thread, at most one of each in flight. home: up to 90 s; device: three read-only queries, up to 5 s unanswered.
BOUNDED = ("stock", "usage", "usage_ack", "usage_retry", "find_certificate", "home", "search_printer", "device",
           "cloud_state", "cloud_find", "cloud_sign_in", "cloud_open_sign_in", "cloud_sign_out", "cloud_printers",
           "printers_found", "diagnostics", "open_diagnostics", "console")   # console: a G28 runs up to 90 s
# Spoolman commands never wait behind the command worker (a feed, or a slow Spoolman read, would stall a bind): the
# list read is one at a time, the cached list and the links are each on a thread of their own.
BOUNDED += ("spools",)
BOUNDED += ("cloud_camera", "cloud_camera_sdk")   # cloud_camera.py: REST calls and the SDK read, never behind the worker
DEDICATED = URGENT + BOUNDED + ("spools_cache", "bind", "unbind", "remember_tag")   # own short-lived thread
OPENERS = ("open_link", "cloud_open_sign_in", "open_diagnostics")   # start a program: run_here on the UI thread
BUSY = lazy("%s is already running; try again when it ends")
STALE = lazy("the selected printer changed; nothing was sent to it")
LINK_CHANGED = lazy("The spool link changed. Check the printer, slot and Spoolman server and try again.")
NO_PRINTER = lazy("no printer selected: choose an Anycubic printer preset (Kobra X, Kobra 3 or Kobra S1 family) with its IP address")
CONSOLE_OFF = lazy("the G-code console is off: turn it on under Settings > General > G-code console")
CONSOLE_RINKHALS = lazy("the G-code console works only with a printer reached through Rinkhals on your network: "
                        "Anycubic's LAN mode and Anycubic Cloud take no G-code; nothing was sent")
CONSOLE_BUSY = rinkhals.CONSOLE_BUSY
UNKNOWN_MODEL = lazy("Kobra Control does not know this printer model yet (model code %s), so it only shows its status and "
                     "files: %s is turned off. Please report the model code so it can be added.")
NOTHING_LOADED = lazy("no filament is loaded in the print head, so there is nothing to unload")
# Temperature maxima are per model (profiles.py); the page's defaults before a printer answers:
LIMITS = dict(profiles.FAMILY_LIMITS)
IDLE = ("idle", "finished", "cancelled")
# A queued move older than the page's timeout (ui/src/core/tracker.ts DEFAULT_TIMEOUT_MS): the page already told the
# user the outcome is unknown and let them jog again, so running it late would move the head twice.
LATE_DROPPED, LATE_AFTER_S = ("move",), 20.0
LATE = lazy("the move waited too long behind another command and was dropped; nothing was sent")
MOVE_MAX = 50.0                 # mm per jog: the largest step the page offers; anything larger is clamped
AXIS = {"x": 1, "y": 2, "z": 3}
# Jog as Kobralink and KX-Bridge's client: axis 1/2/3, move_type 1 = +, 0 = -, distance > 0.
# Home is move_type 2 with axis 5 = X, Y and Z, 4 = X and Y, 3 = Z: KX-Bridge fixed "Home All" to 5 after a
# report from a real printer (its CHANGELOG 0.9.1-beta14, Issue #4). Kobralink sends 4 for "all", which by that
# report homes X and Y only. Still to be watched once on our own printer.
HOME = {"xyz": 5, "xy": 4, "z": 3}
STOCK_UNSUPPORTED_S = 30.0      # Spooler active but no stock list for us this long: "unsupported"
# Print Assist switches by the names Anycubic Slicer Next's page uses -> assistant_settings option numbers.
ASSIST = {"belt": 0, "lostStep": 1, "breakAlert": 3, "jamAlert": 4, "remain": 5}
NAME_MAX = 32                   # printer name, UTF-8 bytes: an assumption (Anycubic's own limit is not known)
NAME_FORBIDDEN = '\\"<>'          # backslash, quote, angle brackets: the same rule as the page (PrinterPanel.vue)
FEED_ACK_DELAY = 2.0            # Kobralink: feedFilament type 3 two seconds after feed_status 10/11
DRY_TEMP, DRY_MINUTES = (30, 80), (10, 24 * 60)   # ace.sanitize_ace_dry_presets bounds




class Target:
    """The tab's printer as the plugin sees it on the UI thread. host: the address in Settings (used as given), else
    "" until the service has located the printer from preset_host, the address remembered for preset_key and a
    network search (locate.py). preset_agent: the printer agent of the selected preset."""

    def __init__(self, host, name=settings.DEFAULT_PRINTER_NAME, spoolman_url="", spoolman_auto=True,
                 spoolman_report_usage=True, ffmpeg_path="", camera_enabled=True, preset_host="", preset_key="",
                 preset_agent="", saved=(), spoolman_tag_field="", console_enabled=False, camera_url=""):
        self.host, self.override, self.name = host, host, name or settings.DEFAULT_PRINTER_NAME
        self.console_enabled = console_enabled   # the G-code console (gconsole.py): Settings, off by default
        self.camera_url = camera_url or ""       # Settings > Camera: "" = the stream the printer announces
        self.spoolman_tag_field = spoolman_tag_field   # a spool extra field holding a slot's tag; "" = off
        self.own_spoolman_url, self.spoolman_auto = spoolman_url, spoolman_auto
        self.own_report_usage, self.ffmpeg_path, self.camera_enabled = spoolman_report_usage, ffmpeg_path, camera_enabled
        self.preset_host, self.preset_key, self.preset_agent = preset_host, preset_key, preset_agent
        self.saved = list(saved)           # Settings > Printers ([{id, name, host, cloud}]) when the target was made
        self.source = "override" if host else ""
        self.identity = ""                 # the located printer's /info identity
        self.spooler_origin = lambda: ""   # the service links this to Spooler's Spoolman address
        self.spooler_books = lambda: False  # ... and to whether Spooler books Anycubic prints itself

    @property
    def spoolman_url(self):
        """The Spoolman address set in Kobra Control, else the one Spooler uses."""
        return self.own_spoolman_url or self.spooler_origin() or ""

    @property
    def spoolman_source(self):
        return "settings" if self.own_spoolman_url else "spooler" if self.spooler_origin() else ""

    @property
    def spoolman_report_usage(self):
        """Book filament use: the setting, except when Spooler books this printer's prints in the same Spoolman
        (it would count every print twice)."""
        if not self.own_report_usage:
            return False
        url = self.spoolman_url
        same = bool(url) and peers_origin(url) == peers_origin(self.spooler_origin())
        return not (same and self.spooler_books())

    @property
    def others(self):
        """The other saved printers' names: Spoolman links under them are theirs, never this printer's."""
        return [p["name"] for p in self.saved if p["name"].lower() != self.name.lower()]

    def key(self):
        """What selects the printer. Name, Spoolman and camera options are not part of it: changing them applies
        to the live target without touching the connection."""
        return (self.override, self.preset_host, self.preset_key)

    @property
    def ident(self):
        return usage.printer_ident(self.host)


def _own_url(target):
    """The Spoolman address typed in Settings for target (no I/O: never the Spooler's, which reads a file)."""
    return getattr(target, "own_spoolman_url", None)


def peers_origin(url):
    return peers.normalize_origin(url) if url else ""


def read_only(view):
    """A printer whose model code has no LAN profile (profiles.py): status and files only. A view without a code
    (no login yet) is not judged."""
    mode_id = view.get("mode_id")
    if not mode_id:
        return False
    profile = profiles.get(mode_id)
    return not profile or not (profile["lan"] or view.get("transport") == "cloud")   # a Kobra 2 only over the cloud


def unconfirmed(view):
    """What stays off over this connection until it is confirmed on a real printer, whatever the printer's state
    (cloud.PRINT_SETTINGS_ENABLED and cloud.DRYING_ENABLED, rinkhals.HEAT_ENABLED): status.data `unconfirmed`."""
    transport = view.get("transport")
    if transport == "cloud":
        return [f for f, on in (("heat", cloud.PRINT_SETTINGS_ENABLED), ("dry", cloud.DRYING_ENABLED)) if not on]
    return ["heat", "dry"] if transport == "rinkhals" and not rinkhals.HEAT_ENABLED else []


def can_flags(view):
    """What the printer state allows now (status.data `can`). An unknown model never heats, moves, feeds or prints;
    pause, resume and stop stay available for a print someone else started."""
    st, on = view.get("state"), bool(view.get("connected"))
    idle, running, paused = on and st in IDLE, on and st == "printing", on and st == "paused"
    running_print = running and not view.get("preparing")   # heating/levelling: the printer has no print to pause yet
    # over the cloud: no moves, and heating only during a job (order 6, print settings; cloud.py)
    # (moves do go through Rinkhals at a cloud printer's LAN address: rinkhals_host, cloud.CloudConnection.side)
    ro, remote, off = read_only(view), view.get("transport") == "cloud", unconfirmed(view)
    moves = idle and not ro and not (remote and not view.get("rinkhals_host"))
    return {"pause": running_print, "resume": paused, "stop": running or paused, "move": moves,
            "heat": (idle and not remote or running or paused) and not ro and "heat" not in off,
            "feed": (idle or paused) and not ro, "dry": (idle or running or paused) and not ro and "dry" not in off,
            "print": idle and not ro and not rinkhals.needs_lan(view),
            "console": idle and not ro and view.get("transport") == "rinkhals",   # gconsole.py: Rinkhals only
            # skip/start is Anycubic's LAN MQTT; neither the cloud orders nor Moonraker (Rinkhals) carry it here
            "skip": (running or paused) and bool(view.get("mode_id")) and not ro
                    and view.get("transport") in (None, "", "lan")}


def offline_message(conn, host):
    """The page's "offline" message for a connection that is down. quiet: the printer is just off, asleep or out of
    reach (connection.Connection.offline): the page shows it as a state with when it was last seen, not as an error."""
    message = {"type": "offline", "error": conn.error or tr("connecting to %s") % host, "retry_at": conn.next_try,
               "quiet": bool(getattr(conn, "offline", False)), "last_seen": getattr(conn, "last_seen", 0.0)}
    if conn.no_certificate:
        message["no_certificate"] = True
    return message


def status_data(view, units_before=(), bindings=None, pending_load=-1):
    """status.data for the page (architecture.md) -> (data, ace units). The upload URL carries the printer's
    upload token, so it never leaves the plugin: `upload_url` is always "". `file_details` is left out: it holds
    whichever file was asked about last; the running print's objects come from cmd_objects."""
    boxes = view.get("multi_color_box") or []
    mode = ace.detect_filament_mode(boxes, view.get("head_tools_model"))
    slots, loaded = ace.aggregate_slots(boxes, mode)
    if holder.own_holder(boxes, mode):   # the printer keeps no material for it: Kobra Control's (holder.py)
        slots = holder.overlay(slots, view.get("holder"))
    profile = profiles.get(view.get("mode_id"))
    if mode == "toolhead" and profile and profile["feeder"] != "head+ace":
        # Only the Kobra X has a filament hub in its head. Another model without an ACE prints from its spool holder
        # with no hub, whatever slots it reports: mapping one refuses the print with 11503 "filament hub not exist".
        slots = [{**s, "external": True} for s in slots]
    activity = ace.slot_activity_map(boxes, loaded, mode, pending_load)
    units, _ = ace.aggregate_ace_units(boxes, list(units_before))
    bindings = bindings or {}
    slots = [{**s, "activity": activity.get(s["global_index"], ""), "tray": ace.tray_id(s),
              "usable": ace.slot_usable_for_print(s, mode), "spool_id": bindings.get(s["global_index"])} for s in slots]
    view = {k: v for k, v in view.items() if k != "file_details"}   # some file's details, maybe not the running one
    data = {**view, "upload_url": "", "mode": mode, "slots": slots, "loaded_slot": loaded, "ace_units": units,
            "can": can_flags(view), "unconfirmed": unconfirmed(view), "limits": profiles.limits(view.get("mode_id") or "20030"),
            "profile": profiles.describe(view.get("mode_id"), view.get("model") or "", view.get("transport") == "cloud")}
    return data, units




def open_folder(folder):
    """Show folder in the system's file manager. OrcaSlicer may refuse it (its sandbox): the caller says so."""
    if not folder or not os.path.isdir(folder):
        raise ValueError("no such folder")
    _shell_open(folder)


# The page's outside links (Settings > Requirements, the Spooler suggestion), opened in the system browser: these exact
# addresses only, never one the page makes up.
LINKS = frozenset(("https://ffmpeg.org/download.html", "https://www.anycubic.com/pages/anycubic-slicer",
                   "https://github.com/Donkie/Spoolman", spooler_bridge.URL))


def open_url(url):
    """Anycubic's sign-in page or one of LINKS in the system browser: OrcaSlicer's plugin page loads a link in itself
    (PluginPage::on_new_window), navigating the page away (and the sign-in's last address can't be seen or copied
    there). Only https://AUTH_HOST/ addresses and LINKS."""
    if isinstance(url, str) and url in LINKS:
        return _shell_open(url)
    parts = urllib.parse.urlsplit(url) if isinstance(url, str) else None
    if (not parts or parts.scheme != "https" or parts.netloc != cloud.AUTH_HOST or not url.startswith("https://%s/" % cloud.AUTH_HOST)
            or any(ord(c) <= 32 or c in "\"'\\<>`" for c in url)):
        raise ValueError("not Anycubic's sign-in page")
    _shell_open(url)


def _shell_open(target):
    """The system's handler for a folder the plugin made or a checked URL (never other user text)."""
    if sys.platform.startswith("win"):
        os.startfile(target)   # noqa: S606
    else:   # OrcaSlicer's AppImage libraries break xdg-open's helpers (as wizard.open_in_browser)
        env = {k: v for k, v in os.environ.items() if k not in ("LD_LIBRARY_PATH", "LD_PRELOAD")} if "APPIMAGE" in os.environ else None
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", target], env=env,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _background(fn, name):
    """Teardown that joins threads or closes sockets never runs on the caller (UI thread, agent callback)."""
    threading.Thread(target=fn, name="kobracontrol-" + name, daemon=True).start()



def _finite(value):
    """float(value), refusing NaN and infinities (min(hi, nan) is hi: "nan" would clamp to the maximum)."""
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(tr("not a number"))
    return number

def _undo_bind(now, was, slot, spool_id):
    """The links after a refused bind of spool_id to slot: its own change put back, any link made meanwhile kept."""
    out = dict(now)
    if out.get(slot) == spool_id:
        del out[slot]
        if slot in was and was[slot] not in out.values():
            out[slot] = was[slot]
    for g, s in was.items():   # the slot the spool was moved off, unless something else took it meanwhile
        if s == spool_id and g != slot and g not in out and spool_id not in out.values():
            out[g] = s
    return out


class Service(LocatingMixin, FilesMixin, JobsMixin, StockMixin, UsageMixin, CloudCameraMixin):
    def __init__(self, publish, log=print, cert_dir="", tls=None, http_port=18910, mqtt_port=9883,
                 fetch=kobra.fetch_credentials, ledger_path=None, spools_path=None, camera_factory=camera.Camera, relay_factory=camera.Relay,
                 ffmpeg_relay_factory=camera.FfmpegRelay, mjpeg_factory=camera.MjpegRelay,
                 spoolman_factory=sm.Spoolman, addresses_path=None, search=locate.search, probe=None, granted=None,
                 holder_path=None, refused=None):
        self.publish, self.log = publish, log
        self.refused = refused   # addresses refused in OrcaSlicer's dialog this session: connection.Connection.refused
        self.holders = holder.Holders(holder_path, log)
        self.cert_dir = cert_dir
        self.tls = tls or connection.tls_from(cert_dir)
        self.pins = certs.Pins(os.path.join(cert_dir, certs.PINS_FILE)) if cert_dir else None
        self.http_port, self.mqtt_port, self.fetch = http_port, mqtt_port, fetch
        self.spoolman_factory = spoolman_factory
        self.spools_path = spools_path   # the last Spoolman list on disk (stale-while-revalidate across restarts)
        self._spool_cache, self._spool_cache_read = None, False   # {"url", "spools"}: the last list read, any printer
        self._smc, self._binds = {}, 0   # the connected Spoolman client by address; binds in flight
        self._last_links = {}   # one opaque receipt per slot, for Undo and Remember
        self.lock = threading.RLock()
        self._op = threading.local()
        self.connections = {}
        self.target, self.generation = None, 0
        self.closed = False
        self._init_locating(addresses_path, search, probe, granted)
        self._closing = threading.Event()
        self._changed = threading.Event()
        self.lease_until, self.camera_on = 0.0, False
        self.last_frame = None       # the tab's camera's latest JPEG while it sends those: the Printers tab reuses it
        self.camera_mse = False      # the page plays H.264 itself (lease `mse`): Relay or FfmpegRelay
        self._leases = {}            # page ("tab", "device", "web:<page session>") -> [until, camera, mse]: lease_until & co are their union
        self._relay_refused = {}   # (reader, stream URL) -> (times refused, until): it or the page could not play it
        self._told_no_ffmpeg = False   # the ffmpeg path is needed but ffmpeg is missing: told the page once
        self._stuck_url = ""   # the page's player stayed still on this stream: ffmpeg's first picture of it keeps it (#248)
        self.ledger = usage.Ledger(usage.LedgerStore(ledger_path, log) if ledger_path else None)
        if self.ledger.restore_notice:
            self.log("kobracontrol: " + self.ledger.restore_notice)
        self._units, self._feed_acks, self._capture, self._busy = {}, {}, None, set()
        self._camera_refused = set()
        self._shared = None   # the printers last published for Spooler (_share_printers)
        self._release_after = set()   # released while a print there was still tracked: closed once it is settled
        self._ambiguous_tags = {}  # host -> {tag key: None}, oldest first: tags two ready slots shared this session
        self._tag_sync_at = {}   # host -> when to sync its loaded tags with Spoolman (#189); inf once done; kept on a switch
        self._reset_printer_state()
        self.cloud = None   # cloud.Account when Settings turn Anycubic Cloud on (plugin.py); None = LAN only
        # plugin.py: on_cloud_printers(printers) puts the account's printers into Settings > Printers (any thread)
        self.on_cloud_printers = None
        # Save diagnostics: plugin.py sets the folder (under its storage), the plugin and OrcaSlicer versions and the
        # log tail; the folder opener is replaceable for tests.
        self.diag_dir, self.about, self.log_tail = "", {}, diagnostics.LogTail()
        self.raw_reports = diagnostics.RawReports()   # plugin.py turns it on from Settings (raw_reports)
        self.open_folder, self.open_url = open_folder, open_url
        self.camera = camera_factory(self._camera_url, self._on_frame, "", self._on_camera_error, log=log)
        self.relay = relay_factory(self._camera_url, self._on_video, self._on_relay_error, log=log)
        self.ffmpeg_relay = ffmpeg_relay_factory(self._camera_url, self._on_video, "", self._on_ffmpeg_relay_error, log=log)
        self.mjpeg = mjpeg_factory(self._camera_url, self._on_frame, self._on_mjpeg_error, log=log)
        # ffmpeg and Anycubic Slicer Next: checked once on a thread of their own when the page first asks
        # (check_requirements), never here. agent_seen: plugin.py's answer to "is our printer agent in use".
        self.requirements, self.agent_seen = requirements.Checker(self._publish_requirements, log), False
        self.host_requirements = ()   # certificate and Spooler, set by plugin.py from its config message
        self._requirements_lock = threading.Lock()
        self.jobs = queue.Queue()
        self.worker = self._thread(self._work, "worker")
        self.monitor = self._thread(self._watch, "monitor")
        self.tracker = self._thread(self._track_loop, "tracker")

    def _thread(self, fn, name):
        t = threading.Thread(target=fn, name="kobracontrol-" + name, daemon=True)
        t.start()
        return t

    def _reset_printer_state(self):   # caller holds self.lock (or is __init__): a printer switch
        self.spools, self.bindings, self._last_slots = [], {}, {}
        self._hub_tags = {}   # host -> {head hub slot: its tag when last seen loaded, or first seen} (_changed_slots)
        self._stock_missing_since = None
        self._units, self._feed_acks, self._capture = {}, {}, None
        if hasattr(self, "_details"):   # FilesMixin's per-printer file details
            self._details = {}

    # ------------------------------------------------------------------ connections

    def connection(self, host, origin=None, expect_fp=None, identity=None):
        """The shared Connection for a printer address, started on first use (its thread does the I/O). KobraError
        once the service is closed: nothing may start a connection after close(). origin, expect_fp and identity
        (when given) are set before the connection's thread starts, so its first attempt already names where the
        address came from and already checks the certificate pin."""
        with self.lock:
            if self.closed:
                raise kobra.KobraError(tr("Kobra Control is shutting down"))
            conn = self.connections.get(host)
            fresh = conn is None
            if fresh and cloud.printer_id(host):
                if self.cloud is None:
                    raise kobra.KobraError(tr("Anycubic Cloud is off: turn it on under Settings > Anycubic Cloud"))
                conn = self.cloud_connection(host)
                conn.lan_for = lambda: self.cloud_lan_host(host)
                conn.holders, conn.raw_reports = self.holders, self.raw_reports
                conn.add_listener(self._on_change)
                self.connections[host] = conn
            elif fresh:
                conn = connection.Connection(host, self.tls, self.log, self.http_port, self.mqtt_port, self.fetch,
                                             pins=self.pins, refused=self.refused)
                conn.holders, conn.raw_reports = self.holders, self.raw_reports
                if identity is None and self.addresses is not None:
                    # Any path (the printer agent's too): an address known in the address book has its printer's
                    # pin checked under that identity. Warn-only there, as for every address the user gave.
                    known = next((r for r in self.addresses.records() if r["ip"] == host and r["id"]), None)
                    identity = known["id"] if known else None
                conn.add_listener(self._on_change)
                self.connections[host] = conn
            for name, value in (("origin", origin), ("expect_fp", expect_fp), ("identity", identity)):
                if value is not None:
                    setattr(conn, name, value)
            impostor = ""
            if not fresh and expect_fp and conn.connected:
                # A session already open (say by the printer agent, warn-only) and now a pin to enforce: the session
                # must have presented that certificate, or it is closed now, not at its next reconnect.
                seen = (conn.server_cert or {}).get("fingerprint", "")
                if seen != expect_fp:
                    impostor = seen or "none"
                    del self.connections[host]   # whoever else listens: this session is not used any more
            if fresh:
                conn.start()
        if impostor:
            conn.mismatch = impostor
            conn._stop.set()
            conn._fail(tr("A different Anycubic printer answered at %s: its certificate is not the one of the printer Kobra Control "
                       "knows. It was not used.") % host, False)
            _background(conn.stop, "impostor-stop")
            _background(lambda: self._refuse_impostor(conn), "impostor")
        return conn

    def release(self, host):
        """Close the connection to `host` unless the tab or a listener still uses it. While a print sent there is
        still tracked, it stays open (its finish is booked, ACE feeds acknowledged) and the tracker closes it after."""
        with self.lock:
            conn = self.connections.get(host)
            if conn is None or (self.target and self.target.host == host) or conn.listeners != [self._on_change]:
                self._release_after.discard(host)   # in use again: whoever lets go of it next releases it
                return
            if self._tracking(host):
                self._release_after.add(host)
                return
            self._release_after.discard(host)
            del self.connections[host]
        _background(conn.stop, "release")

    def _tracking(self, host):
        """A print sent to host is still awaited: younger than JOB_TTL (one whose printer stayed offline never ends)."""
        ident, now = usage.printer_ident(host), time.time()
        return any(j.host == ident and j.retry_at is None and now - j.created <= usage.JOB_TTL for j in self.ledger.pending())

    def _on_change(self, conn):   # a connection's reader or loop thread: no I/O here
        self._changed.set()
        self._note_connection(conn)
        self._share_printers()

    def shared_printers(self):
        """The LAN printers this service holds a connection to, for Spooler's presence check (peers.Presence): a
        Kobra 3/S1 takes one MQTT client, so Spooler reads their slots from here instead of logging in itself.
        A connection stopped for a certificate mismatch is not this printer and is left out."""
        out = []
        for host, conn in list(self.connections.items()):
            if cloud.printer_id(host) or getattr(conn, "mismatch", ""):
                continue
            creds = getattr(getattr(conn, "printer", None), "creds", None)
            connected = bool(conn.connected)
            device = str(getattr(creds, "device_id", "") or "")
            out.append({"host": host, "device": device if re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", device) else "",
                        "connected": connected, **peers.feeders(conn.view() if connected else {})})
        return out

    def _share_printers(self):
        """Publish the presence now when what Spooler reads of the printers changed (a slot report, a login)."""
        presence = getattr(self.peers, "presence", None)
        if presence is None:
            return
        now = self.shared_printers()
        if now != self._shared:
            self._shared = now
            presence.poke()

    def view_for(self, host):
        conn = self.connections.get(host)
        return conn.view() if conn else None

    # ------------------------------------------------------------------ page plumbing

    def set_target(self, target, retry=False):
        """Select the tab's printer (UI thread: no I/O). Without an address in Settings the printer is located on
        a thread of its own; cmd_connect waits for it. The same target again keeps the address found for it;
        retry (Save) tries a failed connection or search again at once, with a fresh retry delay."""
        target.spooler_origin, target.spooler_books = self._spooler_origin, self._spooler_books
        with self.lock:
            if self.closed:
                return
            changed = self.target is None or self.target.key() != target.key()
            previous = self.target.host if self.target else None
            if not changed and not target.host:
                target.host, target.source, target.identity = self.target.host, self.target.source, self.target.identity
            if changed:
                self.generation += 1
                self._reset_printer_state()
                self.locate_error = None
            elif _own_url(self.target) != _own_url(target):   # another Spoolman: its spool ids are not these
                self.spools, self.bindings = [], {}
            self.target, gen = target, self.generation
        if target.host:
            try:
                conn = self.connection(target.host, origin=ORIGIN_TEXT.get(target.source, ""))
            except kobra.KobraError as e:   # a cloud printer while the cloud is off: the tab's connect says so
                self.log("kobracontrol: %s: %s" % (target.host, e))
                conn = None
            # Save, also onto another printer whose connection waits since OrcaSlicer refused it (Save just asked again)
            if retry and conn is not None and not conn.connected and (not changed or (conn.held and conn.denied)):
                conn.retry()
        elif changed or retry:
            self._start_locate(gen)
        if previous and previous != target.host:
            _background(self.stop_cameras, "camera-stop")   # the next camera tick starts the new printer's stream
            self.release(previous)

    def _spooler_books(self):
        peers = self.peers
        try:
            return bool(peers.spooler().get("books_anycubic")) if peers is not None and hasattr(peers, "spooler") else False
        except Exception:
            return False

    def _spooler_origin(self):
        peers = self.peers
        try:
            return peers.spooler()["origin"] if peers is not None and hasattr(peers, "spooler") else ""
        except Exception:   # an unreadable presence file is "no Spooler", never a failed command
            return ""

    def clear_target(self):
        with self.lock:
            if self.target is None:
                return
            previous, self.target = self.target.host, None
            self.generation += 1
            self._reset_printer_state()
        _background(self.stop_cameras, "camera-stop")
        self.release(previous)

    def touch(self, camera=None, stock=None, mse=None, hidden=False, page="tab"):
        """A page's lease: statuses (and the camera, the stock list when asked) for LEASE_SECONDS. A hidden page
        lets go at once: no statuses or camera for a tab nobody looks at. Each page (the Kobra Control tab, the page in
        OrcaSlicer's Device tab) holds its own; the service serves while any of them does, the camera while any of
        them wants it (Relay only when all of those play it themselves)."""
        if stock:
            self.want_stock()
        with self.lock:
            now = time.monotonic()
            self._leases = {k: v for k, v in self._leases.items()   # browsers that went away (KBR-003)
                            if k == page or not k.startswith("web:") or v[0] > now}
            lease = self._leases.setdefault(page, [0.0, False, False])
            lease[0] = 0.0 if hidden else now + LEASE_SECONDS
            if camera is not None:
                lease[1] = bool(camera)
            if mse is not None:
                lease[2] = bool(mse)
            watching = [v for v in self._leases.values() if v[1] and v[0] > now]
            self.lease_until = max(v[0] for v in self._leases.values())
            self.camera_on = bool(watching)
            self.camera_mse = bool(watching) and all(v[2] for v in watching)
            camera_off = camera is False and not watching
        if camera_off:
            # turned off by the user: the next Turn on tries the built-in player again (a Settings stream: not)
            self._relay_refused = {k: v for k, v in self._relay_refused.items() if v[1] == math.inf}
            self._stuck_url = ""
            _background(self.stop_cameras, "camera-stop")

    def ack_frame(self):
        self.camera.ack()
        self.mjpeg.ack()

    def submit(self, request_id, command, args, gen=None):
        args = args if isinstance(args, dict) else {}
        with self.lock:
            current, target = self.generation, self.target
        targeted = ("video_delete", "file_delete", "file_print", "bind", "unbind", "stock_assign", "remember_tag")
        if (gen is not None and gen != current) or (command in targeted and type(gen) is not int):
            self.publish({"type": "reply", "id": request_id, "error": tr(STALE)})
            return
        conn = self.connections.get(target.host) if target else None
        job = (request_id, command, args, (current, conn, target, command in URGENT))
        if command in BOUNDED:
            with self.lock:
                busy = command in self._busy
                self._busy.add(command)
            if busy:
                self.publish({"type": "reply", "id": request_id, "error": tr(BUSY) % command})
                return
            threading.Thread(target=self._run_bounded, args=job, name="kobracontrol-" + command, daemon=True).start()
        elif command in DEDICATED:
            threading.Thread(target=self._guard, args=(command, lambda: self._run(*job)),
                             name="kobracontrol-" + str(command), daemon=True).start()
        else:
            self.jobs.put(job + (time.monotonic(),))

    def run_here(self, request_id, command, args):
        """A command on the caller's thread (OPENERS, on OrcaSlicer's UI thread: off it, OrcaSlicer refuses to start
        the browser or file manager without asking). Replies as submit does."""
        with self.lock:
            current, target = self.generation, self.target
        self._run(request_id, command, args if isinstance(args, dict) else {}, (current, None, target, True))

    def _run_bounded(self, request_id, command, args, ctx):
        try:
            self._guard(command, lambda: self._run(request_id, command, args, ctx))
        finally:
            with self.lock:
                self._busy.discard(command)

    def close(self):
        """Stop everything; safe to call more than once. A locate thread still running finds the service closed
        and starts nothing (connection() refuses), so no connection outlives close()."""
        with self.lock:
            if self.closed:
                return
            self.closed = True
        self._closing.set()
        self.jobs.put(None)
        self._changed.set()
        for reader in self._readers():
            reader.close()
        for t in (self.worker, self.monitor, self.tracker):
            if t is not threading.current_thread():
                t.join(1.0)
        self._join_locators()
        with self.lock:
            conns, self.connections = list(self.connections.values()), {}
        for conn in conns:
            conn.stop()

    def _work(self):
        while not self.closed:
            job = self.jobs.get()
            if job is None:
                return
            *job, queued = job
            if job[1] in LATE_DROPPED and time.monotonic() - queued > LATE_AFTER_S:
                self.log("kobracontrol: %s dropped after %.0f s in the queue" % (job[1], time.monotonic() - queued))
                self.publish({"type": "reply", "id": job[0], "error": tr(LATE)})
                continue
            self._guard("command worker", lambda: self._run(*job))

    def _run(self, request_id, command, args, ctx):
        handler = getattr(self, "cmd_" + str(command), None) if re.fullmatch(r"\w+", str(command)) else None
        if handler is None:
            self.publish({"type": "reply", "id": request_id, "error": tr("unknown command %s") % command})
            return
        gen, _, _, pinned = ctx
        if not pinned and not self._current(gen):
            self.publish({"type": "reply", "id": request_id, "error": tr(STALE)})
            return
        try:
            with self._bound(ctx):
                result = handler(**args)
            self.publish({"type": "reply", "id": request_id, "result": result})
        except (kobra.KobraError, certs.CertError, sm.SpoolmanError, ValueError, TypeError) as e:
            reply = {"type": "reply", "id": request_id, "error": str(e)}
            if getattr(e, "no_certificate", False):
                reply["no_certificate"] = True
            if getattr(e, "offline", False):
                reply.update(offline=True, last_seen=getattr(e, "last_seen", 0.0))
            if getattr(e, "no_target", False):
                reply["no_target"] = True
                reply["candidates"] = [{"ip": c.get("ip", ""), "name": c.get("name", ""), "model": c.get("model", ""),
                                        "needs_allow": bool(c.get("needs_allow")), "different": bool(c.get("different"))}
                                       for c in e.candidates]
                reply["pending"] = list(e.pending)
            self.publish(reply)
        except Exception as e:  # never kill the worker; details go to the log only
            self.log("kobracontrol: %s failed: %s\n%s" % (command, e, traceback.format_exc()))
            self.publish({"type": "reply", "id": request_id, "error": tr("%s failed: %s") % (command, e)})

    def call(self, host, command, **args):
        """Run cmd_<command> for printer `host` on this thread (the printer agent's commands)."""
        conn = self.connection(host)
        with self._bound((None, conn, Target(host), True)):
            return getattr(self, "cmd_" + command)(**args)

    @contextlib.contextmanager
    def _bound(self, ctx):
        previous = getattr(self._op, "ctx", None)
        self._op.ctx = ctx
        try:
            yield
        finally:
            self._op.ctx = previous

    def _snapshot(self):
        with self.lock:
            target = self.target
            return self.generation, self.connections.get(target.host) if target else None, target

    def _ctx(self):
        """(generation, connection, target) this thread works for; raises once that printer is not selected."""
        ctx = getattr(self._op, "ctx", None)
        if ctx is None:
            gen, conn, target = self._snapshot()
        else:
            gen, conn, target, pinned = ctx
            if not pinned and not self._current(gen):
                raise kobra.KobraError(tr(STALE))
        if conn is None or target is None:
            raise kobra.KobraError(tr(NO_PRINTER))
        return gen, conn, target

    def _current(self, gen):
        with self.lock:
            return gen == self.generation

    def _notice(self, text, gen=None):
        if gen is None or self._current(gen):
            self.publish({"type": "notice", "text": text})

    def _conn(self):
        return self._ctx()[1]

    def _printer(self):
        conn = self._conn()
        printer = conn.printer
        if not conn.connected or printer is None:
            raise kobra.KobraError(conn.error or tr("the printer is not connected yet"))
        return printer

    def _data(self, conn=None):
        conn = conn or self._conn()
        with self.lock:
            bindings = dict(self.bindings) if self.target and self.target.host == conn.host else {}
            before = self._units.get(conn.host, [])
        data, units = status_data(conn.view(), before, bindings)
        data["tls"] = dict(conn.server_cert) if conn.server_cert else None
        with self.lock:
            self._units[conn.host] = units
        return data

    def _allowed(self, flag, what):
        data = self._data()
        if not data["connected"]:
            raise kobra.KobraError(self._conn().error or tr("the printer is not connected"))
        if not data["can"][flag]:
            if read_only(data):
                raise kobra.KobraError(tr(UNKNOWN_MODEL) % (data["mode_id"], what))
            if flag in data["unconfirmed"]:
                raise kobra.KobraError(tr(rinkhals.HEAT_OFF if data.get("transport") == "rinkhals"
                                          else cloud.SETTINGS_OFF if flag == "heat" else cloud.DRYING_OFF))
            if data.get("transport") == "cloud" and flag in ("move", "heat"):
                raise kobra.KobraError(tr(cloud.NOT_ON_CLOUD if flag == "move" else cloud.ONLY_PRINTING))
            if flag == "print" and rinkhals.needs_lan(data) and data["state"] in IDLE:
                raise kobra.KobraError(tr(rinkhals.NEEDS_LAN))
            raise kobra.KobraError(tr("%s is not possible while the printer is %s") % (what, tr(data["state"])))
        return data

    # ------------------------------------------------------------------ monitor and tracker

    def _watch(self):
        next_status = 0.0
        while not self.closed:
            now = time.monotonic()
            with self.lock:
                target, gen = self.target, self.generation
                active = now < self.lease_until and target is not None
                cam = active and self.camera_on   # without ffmpeg the page's own player still runs (_camera_tick)
            if not active:
                self._guard("camera", self.stop_cameras)
                self._closing.wait(0.25)
                continue
            if now >= next_status:
                next_status = now + STATUS_EVERY
                self._guard("status", lambda: self._push_status(target, gen))
            self._guard("camera", lambda: self._camera_tick(target) if cam else self.stop_cameras())
            self._closing.wait(0.1)

    def _push_status(self, target, gen):
        conn = self.connections.get(target.host)
        if conn is None:
            account = self.cloud
            if cloud.printer_id(target.host or "") and self._current(gen):   # signed out, or the cloud turned off
                if account is not None and account.signed_in:   # on and signed in again: its session starts
                    self._guard("cloud-connect", lambda: self.connection(target.host))
                    return
                self.publish({"type": "offline", "error": tr(cloud.NOT_SIGNED_IN if account is not None
                                                             else "Anycubic Cloud is off: turn it on under Settings > Anycubic Cloud")})
            return
        data = {**self._data(conn), "bridge_pending": self.bridge_pending_for(conn.host)}
        opened = self._camera_url()   # the page decides ffmpeg from the stream that will actually open
        if opened:
            data["camera_url"] = connection.public_url(opened)   # without a user name or password
        data["camera_custom"] = bool(connection.clean_camera_url(getattr(target, "camera_url", "") or ""))
        if self._current(gen):
            self.publish({"type": "status", "data": data, "gen": gen})
            if not data["connected"]:
                self.publish(offline_message(conn, target.host))

    def _camera_url(self):
        with self.lock:
            target = self.target
        conn = self.connections.get(target.host) if target else None
        override = getattr(target, "camera_url", "") if target else ""
        if conn is None:
            return camera_url_for(None, "", override=override)   # a Settings stream plays without the printer (KBR-014)
        view = conn.view()   # a cloud printer's camera is Rinkhals' at its LAN address (cloud.CloudConnection.view)
        return camera_url_for(view, view.get("rinkhals_host") or conn.host, self.log, self._camera_refused, override)

    def _camera_tick(self, target):
        """Ask the printer to start its stream (once per stream URL), then keep the reader running."""
        conn = self.connections.get(target.host)
        printer = conn.printer if conn else None   # read once: the loop may replace the session meanwhile
        # a Settings stream is a camera the printer does not serve: it plays over the cloud and offline too (KBR-014)
        custom = bool(connection.clean_camera_url(getattr(target, "camera_url", "") or ""))
        online = printer is not None and conn.connected
        if not online and not custom:
            return
        view = conn.view() if conn else {}
        if view.get("transport") == "cloud" and not view.get("rinkhals_host"):   # its camera is the page's (Agora)
            if not custom:
                self._capture = None
                self._run_reader(None)
                return
        elif online:
            key = (target.host, view["camera_url_rev"], id(printer))
            if key != self._capture:
                self._capture = key
                threading.Thread(target=printer.start_camera, name="kobracontrol-capture", daemon=True).start()
        url = self._camera_url()
        # The cheapest reader that can play it. MJPEG (mjpg-streamer, go2rtc) over plain HTTP needs neither ffmpeg nor a
        # page that plays H.264; Relay reads HTTP FLV, and "" (it then says no_stream).
        if connection.is_mjpeg_url(url) and not self._refused(url, MJPEG):
            self._run_reader(self.mjpeg)
            return
        if self.camera_mse and connection.relay_candidate(url) and not self._refused(url):
            self._run_reader(self.relay)
            return
        ffmpeg = self.requirements.ffmpeg()
        if ffmpeg == "":   # known missing: not started, said once
            told, self._told_no_ffmpeg = self._told_no_ffmpeg, True
            self._stop_readers()
            if not told:
                self.publish({"type": "camera_error", "reason": "no_ffmpeg", "error": tr("ffmpeg was not found")})
            return
        # H.264 over RTSP, HTTPS or with a login is copied for a page that plays it. The rest is decoded to pictures: an
        # MJPEG URL (nothing to copy, so ffmpeg is not started in vain), another codec, a page without H.264.
        copy = self.camera_mse and url and not connection.mjpeg_shape(url) and not self._refused(url, COPY)
        reader = self.ffmpeg_relay if copy else self.camera
        reader.set_ffmpeg(ffmpeg or target.ffmpeg_path)
        self._run_reader(reader)

    def _readers(self):
        return self.camera, self.relay, self.ffmpeg_relay, self.mjpeg

    def _stop_readers(self, keep=None):
        for reader in self._readers():
            if reader is not keep:
                reader.stop()

    def _run_reader(self, reader):
        """One reader at a time: a printer may serve a single client. None: no reader."""
        self._stop_readers(reader)
        self._told_no_ffmpeg = False
        if reader is not None:
            reader.start()

    def video_reset(self):
        """The page's player (re)attached or lost its init segment: send the current stream's init again."""
        self.relay.resend_init()
        self.ffmpeg_relay.resend_init()

    def video_error(self, stuck=False):
        """The page's player could not play this stream, whoever read it: ffmpeg's pictures (or its no_ffmpeg reason)
        take it from here. stuck: the stream kept coming and the picture never moved. That web view does the same on
        every retry, and each retry blanks a working ffmpeg picture for over 10 s, so once ffmpeg shows this stream
        (_keep_ffmpeg) the page's player is not given it again for the camera session (#248). Until that first picture
        (ffmpeg missing, not checked yet, or failing on this stream) there is nothing to keep: the usual retries."""
        url = self._camera_url()
        readers = [r for r in (RELAY, COPY) if url and not self._refused(url, r)]
        if readers:   # stuck: both, so a route refused a minute earlier does not bring the same player back first
            self._refuse(url, "the page could not play the stream", (RELAY, COPY) if stuck else readers)
        # Only this error counts: a stuck one before it, whose retry then failed another way, keeps nothing
        self._stuck_url = url if stuck else ""

    def _keep_ffmpeg(self):
        """ffmpeg shows the stream the page's player stayed still on: neither the built-in player nor ffmpeg's H.264
        copy (the same player) gets it again for the camera session, until no page shows the camera (Turn off, the
        page hidden or on another tab, another printer: touch drops it), the stream URL changes (the printer rotates
        it on reboot) or the plugin stops. Checked under the lock touch turns the camera off with, so a picture that
        lands after Turn off, or from another stream, keeps nothing."""
        url = self._camera_url()
        with self.lock:
            stuck, self._stuck_url = self._stuck_url, ""
            # Both page routes still refused: this picture stands in for the still player, not for a page without
            # the player that came after its retry
            if not url or url != stuck or not self.camera_on or not (self._refused(url) and self._refused(url, COPY)):
                return
            until, kept = time.monotonic() + UNTIL_OFF_S, dict(self._relay_refused)
            for r in (RELAY, COPY):   # never shorter: a Settings stream's refusal is already for good (KBR-015)
                times, old = kept.get((r, url), (1, 0.0))
                kept[(r, url)] = (times, max(old, until))
            self._relay_refused = kept
        self.log("kobracontrol camera: ffmpeg shows the stream the page could not play; not using %s or %s for this "
                 "camera session" % (RELAY, COPY))

    def video_ack(self):
        self.relay.ack()
        self.ffmpeg_relay.ack()

    def _refused(self, url, reader=RELAY):
        return time.monotonic() < self._relay_refused.get((reader, url), (0, 0.0))[1]

    def _refuse(self, url, why, readers=(RELAY,), until=math.inf):
        """The printer's own stream may still be booting: tried again later. A stream set in Settings is what it is: not
        tried with these readers again for the session (until), until the URL changes (KBR-015)."""
        with self.lock:
            target = self.target
        if url and url == connection.clean_camera_url(getattr(target, "camera_url", "") or ""):
            self._relay_refused = {**self._relay_refused, **{(r, url): (1, until) for r in readers}}
            self.log("kobracontrol camera: %s; not using %s for this stream" % (why, " or ".join(readers)))
            return
        times = max(self._relay_refused.get((r, url), (0, 0.0))[0] for r in readers) + 1
        wait = min(RELAY_RETRY_S[0] * 5 ** (times - 1), RELAY_RETRY_S[1])
        self._relay_refused = {**self._relay_refused, **{(r, url): (times, time.monotonic() + wait) for r in readers}}
        self.log("kobracontrol camera: %s; not using %s for %d s" % (why, " or ".join(readers), wait))

    def stop_cameras(self):
        self.last_frame = None
        self._run_reader(None)

    def check_requirements(self, ffmpeg_setting, force=False):
        """Start the file checks unless they are cached for this ffmpeg setting (force: Check again); their answer
        is published when they finish. Publishes the requirements as they stand now (UI thread: no I/O)."""
        self.requirements.ensure(ffmpeg_setting, force)
        self._publish_requirements()

    def requirements_message(self):
        with self.lock:
            target = self.target
        return requirements.message(self.requirements, self.agent_seen, target.spoolman_url if target else "",
                                    self.host_requirements)

    def _publish_requirements(self):
        with self._requirements_lock:   # built and sent together: a finished check is never followed by an older state
            self.publish(self.requirements_message())

    def _on_frame(self, jpeg):
        self.last_frame = jpeg
        if self._stuck_url:
            self._keep_ffmpeg()
        self.publish({"type": "frame", "image": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()})

    def _on_video(self, part):
        self.last_frame = None   # of a reader that sent pictures before: this one leaves none
        b64 = {k: base64.b64encode(v).decode() if isinstance(v, bytes) else v for k, v in part.items()}
        self.publish({"type": "video", **b64})

    def _on_reader_error(self, reader, reason, text, until=math.inf):
        if reason == "unsupported":   # not a stream for this reader: the next one takes it on the next tick
            self._refuse(self._camera_url(), connection.public_url(text), (reader,), until)
            return
        self._on_camera_error(reason, text)

    def _on_relay_error(self, reason, text):
        self._on_reader_error(RELAY, reason, text)

    def _on_mjpeg_error(self, reason, text):
        self._on_reader_error(MJPEG, reason, text)

    def _on_ffmpeg_relay_error(self, reason, text):
        # Maybe only a camera that was off just now: the next Turn on tries again, but nothing interrupts the fallback.
        self._on_reader_error(COPY, reason, text, time.monotonic() + UNTIL_OFF_S)

    def _on_camera_error(self, reason, text):
        if reason == "no_ffmpeg":   # gone since the check: missing now, so the monitor stops starting the camera
            self.requirements.mark_missing("ffmpeg")
        self.publish({"type": "camera_error", "reason": reason, "error": connection.public_url(text)})   # ffmpeg names the URL

    def _track_loop(self):
        # close() joins for a bounded time. Only this worker knows when an in-flight booking is settled.
        with contextlib.closing(self.ledger):
            self._track_until_closed()

    def _track_until_closed(self):
        retry_at = time.monotonic() + 60
        while not self.closed:
            self._changed.wait(1.0)
            self._changed.clear()
            if self.closed:
                return
            for host, conn in list(self.connections.items()):
                self._guard("tracker", lambda: self._track_one(host, conn))
            self._guard("spoolman", self._follow_slots)
            for host in list(self._release_after):
                if not self._tracking(host):
                    self.release(host)
            if time.monotonic() >= retry_at:
                retry_at = time.monotonic() + 60
                self._guard("usage retry", self.retry_due)

    def _track_one(self, host, conn):
        view = conn.view()
        if view["connected"]:
            self._guard("usage", lambda: self.track(host, view))
            self._guard("feed", lambda: self._feed_ack(conn, view))

    def _guard(self, what, fn):
        try:
            fn()
        except Exception as e:
            self.log("kobracontrol: %s: %r" % (what, e))

    def _feed_ack(self, conn, view):
        """As Kobralink (printer-bridge.ts:820-830) and KX-Bridge (bridge_ams.py:426-440): every box reporting
        feed_status 10/11 (a feed or retract finished, from here, the touchscreen or an automatic refill) gets
        feedFilament type 3 for its slot two seconds later. Sent once per event: a status that lingers in later
        reports is not acknowledged again; it is re-armed once the box reports anything else."""
        if view.get("transport") == "cloud":   # feed type 3 over the cloud is unconfirmed: never sent by itself
            return
        now = time.monotonic()
        due = []
        with self.lock:
            events = self._feed_acks.setdefault(conn.host, {})
            for box in view.get("multi_color_box") or []:
                status = box.get("feed_status") if isinstance(box.get("feed_status"), dict) else {}
                bid, key = box.get("id", -1), (status.get("current_status"), status.get("slot_index"))
                if key[0] not in (10, 11) or not isinstance(key[1], int):   # no slot named: nothing to acknowledge
                    events.pop(bid, None)
                    continue
                entry = events.get(bid)
                if entry is None or entry["key"] != key:
                    entry = events[bid] = {"key": key, "seen": now, "sent": False}
                if not entry["sent"] and now - entry["seen"] >= FEED_ACK_DELAY:
                    entry["sent"] = True
                    due.append((bid, key[1]))
        printer = conn.printer
        for bid, slot in due:
            if printer:
                printer.feed_filament(bid, slot, 3)

    def _follow_slots(self):
        """spoolman_auto: when a slot's filament changes on a connected printer, bind the closest Spoolman spool
        (location only; the printer is never written). Every open connection, not only the selected printer's: one
        kept for a tracked print is followed under its own saved name."""
        gen, current, target = self._snapshot()
        if not (target and target.spoolman_url and target.spoolman_auto):
            return
        for conn in list(self.connections.values()):
            if conn.connected:
                self._guard("spoolman", lambda c=conn: self._follow_one(gen, c, target, c is current))

    def _changed_slots(self, conn):
        """(slots, changed global indexes, those of them whose RFID tag changed) of conn since its last sample; nothing
        changed on the first one. Before the printer's first box report its slots are a placeholder: (None, [], set())
        and no sample kept, so the first real report is the first sample."""
        view = conn.view()
        if not view.get("boxes_reported") and view.get("transport") != "cloud":
            return None, [], set()
        slots = {s["global_index"]: s for s in self._data(conn)["slots"]}
        # Kobra X's head hub (box_id < 0) keeps an unloaded slot's sku, so a spool loaded without a tap still reports
        # the last tag: there a tag is new only when it differs from the one the slot had when last seen loaded (or
        # first seen), wherever it changed in between (unload, tap, load). ACE Pro keeps #169's rule.
        hub = {g: s.get("tag") for g, s in slots.items() if s.get("box_id", 0) < 0}
        with self.lock:
            previous = self._last_slots.get(conn.host)
            seen = self._hub_tags.get(conn.host, {})
            self._last_slots = {**self._last_slots, conn.host: slots}
            self._hub_tags = {**self._hub_tags, conn.host: {
                **seen, **{g: t for g, t in hub.items() if g not in seen or slots[g]["status"] == 5}}}
        if previous is None:
            return slots, [], set()
        changed = [g for g, s in slots.items() if s["status"] == 5 and sm.slot_changed(previous.get(g), s)]
        return slots, changed, {
            g for g in changed
            if (slots[g].get("tag") != seen.get(g, hub[g]) if g in hub
                else slots[g].get("tag") != (previous.get(g) or {}).get("tag"))
        }

    def _tag_sync_done(self, host, sync, at):
        if sync:
            with self.lock:
                self._tag_sync_at = {**self._tag_sync_at, host: at}

    @staticmethod
    def _hand_link(slot, spools, sid, field):
        """On connect, a slot's link to an untagged spool that still matches its colour looks made by hand (#189):
        kept. A spool carrying another tag, or no longer matching, was swapped while OrcaSlicer was closed."""
        bound = next((s for s in spools if s["id"] == sid), None)
        if not bound or sm.tag_key((bound.get("extra") or {}).get(field)):
            return False
        score = sm.match_score(slot, bound)
        return score is not None and score < sm.KEEP_LINK

    def _follow_one(self, gen, conn, target, selected):
        slots, changed, new_tags = self._changed_slots(conn)
        if slots is None:
            return
        # A single Spoolman spool cannot belong to two ready physical slots.
        # Use the full normalized snapshot, not just changed slots or spool rows.
        ready_by_tag = {}
        if target.spoolman_tag_field:
            for g, slot in slots.items():
                key = sm.tag_key(slot.get("tag"))
                if slot["status"] == 5 and key:
                    ready_by_tag.setdefault(key, set()).add(g)
        with self.lock:
            # We cannot establish snapshot completeness here. Do not treat a missing or nonready slot as proof that
            # an observed conflict ended. Only the tag link is skipped: a shared factory SKU names no spool, and
            # those slots still get colour matching (best_spool never takes a linked spool).
            # ponytail: newest AMBIGUOUS_TAGS_MAX keys per printer; an older one may link again.
            seen = self._ambiguous_tags.get(conn.host, {})
            shared = [key for key, group in ready_by_tag.items() if len(group) > 1]   # newest last: never the one dropped
            quarantined = dict.fromkeys([*(k for k in seen if k not in shared), *shared][-AMBIGUOUS_TAGS_MAX:])
            self._ambiguous_tags = {**self._ambiguous_tags, conn.host: quarantined}
            ambiguous = {g for key, group in ready_by_tag.items() if key in quarantined for g in group}
        new_tags -= ambiguous
        initial, real = set(), set(changed)
        with self.lock:
            sync = bool(target.spoolman_tag_field) and time.monotonic() >= self._tag_sync_at.get(conn.host, 0)
        if sync:   # #189: once per host, spools tapped and loaded while OrcaSlicer was closed. A tag two loaded
            # slots read names neither; no colour fallback for these. Put off first: any failure retries in a minute.
            self._tag_sync_done(conn.host, sync, time.monotonic() + TAG_SYNC_RETRY)
            # A hub slot's sku on connect may be a cached one (see _changed_slots): never linked from it.
            initial = {g for g, s in slots.items() if g not in new_tags and g not in ambiguous and s.get("box_id", 0) >= 0
                       and s["status"] == 5 and sm.tag_key(s.get("tag"))}
            changed, new_tags = changed + sorted(initial - real), new_tags | initial
        if not changed:
            self._tag_sync_done(conn.host, sync, math.inf)
            return
        if selected:
            name, others, prefix = target.name, target.others, ""
        else:
            opts = self.job_options(conn.host)
            name, others, prefix = opts["printer_name"], opts["others"], opts["printer_name"] + ": "
        try:
            if selected:   # the tab's own spools and links, so the page shows the new link at once
                self._read_spools(strict=True)
                with self.lock:
                    spools, bindings = list(self.spools), dict(self.bindings)

                def bind(g, sid, old):
                    self.cmd_bind(g, sid)
            else:
                smc = self._spoolman(target)
                spools = [sm.spool_view(s) for s in sm.active_by_id(smc.spools(), strict=True).values()]
                bindings = sm.bindings_from_locations(spools, name, others)

                def bind(g, sid, old):
                    smc.set_location(sid, sm.location_for(name, g))
                    if old and old != sid:
                        smc.set_location(old, "")
            for g in changed:
                tagged = sm.spool_for_tag(spools, target.spoolman_tag_field, slots[g].get("tag"))
                if tagged:   # the slot's tag names one spool. Only a newly read tag links it: a link made by hand
                    # while the same tag stays in the slot is the user's choice, kept whatever else is re-read.
                    if g in new_tags and bindings.get(g) != tagged["id"] and not (
                            g in initial and self._hand_link(slots[g], spools, bindings.get(g), target.spoolman_tag_field)):
                        was = sm.slot_location(tagged.get("location"))
                        bind(g, tagged["id"], bindings.get(g))
                        bindings = {**{k: v for k, v in bindings.items() if v != tagged["id"] and k != g}, g: tagged["id"]}
                        text = tr("S%d now uses the Spoolman spool %s %s") % (g + 1, tagged["vendor"], tagged["name"])
                        self._notice(prefix + (tr("%s (moved from %s)") % (text, was) if was else text), gen)
                    if g in new_tags or g in ambiguous or slots[g].get("box_id", 0) >= 0:
                        continue
                    # the hub's cached sku of a spool loaded without a tap: the colour rules below tell (KBR-011)
                if g in initial and g not in real:
                    continue
                bound = next((s for s in spools if s["id"] == bindings.get(g)), None)
                taken = set(bindings.values()) | {s["id"] for s in spools if sm.on_other_printer(s.get("location"), others)}
                score = sm.match_score(slots[g], bound) if bound else None
                if score is not None and score < sm.KEEP_LINK:
                    continue
                pick = sm.best_spool(slots[g], spools, exclude=taken)
                if pick:
                    bind(g, pick["id"], bindings.get(g))
                    bindings = {**{k: v for k, v in bindings.items() if v != pick["id"] and k != g}, g: pick["id"]}
                    self._notice(prefix + tr("S%d now uses the Spoolman spool %s %s") % (g + 1, pick["vendor"],
                                                                                         pick["name"]), gen)
            self._tag_sync_done(conn.host, sync, math.inf)
        except (kobra.KobraError, sm.SpoolmanError, ValueError) as e:
            self.log("kobracontrol: Spoolman auto-link on %s failed: %r" % (conn.host, e))
            if real:   # the connect sync alone tries again quietly
                self._notice(prefix + tr("Spoolman: %s") % (sm.user_reason(e) if isinstance(e, sm.SpoolmanError) else e), gen)

    # ------------------------------------------------------------------ commands

    def cmd_connect(self, retry=False):
        """The tab's hello. Only the user's Retry (retry=True) cuts the connection's backoff short; otherwise a
        connection that already failed answers its error at once and keeps its retry delay. Without an address
        it first waits for the printer to be located (a NotFound names the candidates, if any)."""
        with self.lock:   # check and reset together: a locate thread may set a new error at the same moment
            gen, target = self.generation, self.target
            again = retry is True and target is not None and not target.host and self.locate_error is not None
            if again:
                self.locate_error = None
        if again:
            self._start_locate(gen)
        target = self.wait_located(CONNECT_WAIT + 2 * (locate.SEARCH_SECONDS + locate.SEND_GAP) + 2 * locate.PROBE_TIMEOUT)
        if not self._current(gen):
            raise kobra.KobraError(tr(STALE))
        conn = self.connection(target.host)
        if not conn.connected:
            failures = conn.failures
            if retry is True:
                conn.retry()
            if retry is True or not conn.error:
                conn.wait_attempt(CONNECT_WAIT, failures)
        if not conn.connected:
            with self.lock:
                offer = self.locate_error if gen == self.generation else None
            if getattr(offer, "candidates", None):
                # The known printer is down and another Kobra X answered: the reply carries that offer, so the
                # page keeps showing "Use it?" while the known address keeps being retried. That page has no Try now.
                raise locate.NotFound("%s %s" % (connection.shown_error(conn) or tr("The known printer does not answer."), offer),
                                      offer.candidates, rejected=offer.rejected)
            cls = connection.NoCertificate if conn.no_certificate else kobra.KobraError
            error = cls(conn.error or tr("the printer at %s did not answer yet") % target.host)
            error.offline, error.last_seen = getattr(conn, "offline", False), getattr(conn, "last_seen", 0.0)   # a state, shown calmly
            raise error
        view = conn.view()
        return {"generation": gen, "address": target.host, "printer": target.name, "model": view["model"],
                "firmware": view["firmware"], "limits": profiles.limits(view.get("mode_id") or "20030"), "source": target.source,
                "note": self.locate_note if target.source in ("discovered", "chosen") else ""}

    def cmd_checkup(self):
        """Settings > Requirements > Check everything: every connection and permission, read-only (checkup.py)."""
        return checkup.run(self, log=self.log)

    def _job(self, flag, what, job_id):
        """Use the checked snapshot's task id. A second lookup could name a replacement print."""
        data = self._allowed(flag, what)
        if job_id is not None and (not job_id or job_id != data.get("job_id")):
            raise kobra.KobraError(tr(kobra.JOB_CHANGED))
        return data

    def _answer(self, reply, what, in_progress_ok=False):
        """{"confirmed": True} when the printer reported success; KobraError with its code and msg when it
        reported failure, or when not even the "received" ack came. Received without a result in time is
        {"confirmed": False} when in_progress_ok (pause, stop, homing: the next status shows what happened),
        otherwise kobra.NoResult."""
        try:
            kobra.check_reply(reply, what)
        except kobra.NoResult:
            if in_progress_ok:
                return {"confirmed": False}
            raise
        return {"confirmed": True}

    def cmd_pause(self, job_id=None):
        printer = self._printer()
        data = self._job("pause", tr("pausing"), job_id)
        return self._answer(printer.pause_print(data["task_id"] or "-1"), tr("the pause"), True)

    def cmd_resume(self, job_id=None):
        printer = self._printer()
        data = self._job("resume", tr("resuming"), job_id)
        return self._answer(printer.resume_print(data["task_id"] or "-1"), tr("the resume"), True)

    def cmd_stop(self, job_id=None):
        printer = self._printer()
        data = self._job("stop", tr("stopping"), job_id)
        return self._answer(printer.stop_print(data["task_id"] or "-1"), tr("the stop"), True)

    def cmd_set_temp(self, nozzle=None, bed=None, chamber=None):
        data = self._allowed("heat", tr("heating"))
        limits = profiles.limits(data["mode_id"] or "20030")   # per model: a Kobra 3 bed stops at 110, not 120
        nozzle = None if nozzle is None else max(0, min(_finite(nozzle), limits["nozzle_max"]))
        bed = None if bed is None else max(0, min(_finite(bed), limits["bed_max"]))
        if chamber is not None and not limits["chamber_max"]:
            raise kobra.KobraError(tr("this printer has no chamber heater"))
        if chamber is not None and (nozzle is not None or bed is not None):
            # the idle chamber message carries nozzle 0 and hotbed 0, as Anycubic's app sends it: until a printer
            # confirms they are ignored, it never follows a nozzle or bed message
            raise ValueError(tr("set the chamber temperature on its own"))
        chamber = None if chamber is None else max(0, min(_finite(chamber), limits["chamber_max"]))
        if nozzle is None and bed is None and chamber is None:
            raise ValueError(tr("no temperature given"))
        # only a running print takes print/update; paused uses tempature/set (Kobralink printer-bridge.ts:1162,
        # KX-Bridge handle_api_temperature). Over the cloud a paused job takes order 6 too (it has no idle heating).
        if data["state"] == "printing" or data.get("transport") == "cloud":
            sent = self._printer().set_printing_temperature(data["task_id"] or "-1", nozzle, bed, chamber)
        else:
            sent = self._printer().set_idle_temperature(nozzle, bed, chamber)
        self._sent(sent)
        return {"nozzle": nozzle, "bed": bed, **({"chamber": chamber} if chamber is not None else {})}

    def _not_read_only(self, data, what):
        """A status-only model (read_only) refuses the fan and the light too (KBR-016)."""
        if read_only(data):
            raise kobra.KobraError(tr(UNKNOWN_MODEL) % (data["mode_id"], what))

    def cmd_set_fan(self, pct):
        pct = int(max(0, min(100, _finite(pct))))
        data, printer = self._data(), self._printer()
        self._not_read_only(data, tr("changing the fan speed"))
        sent = self._sent(printer.set_fan(pct))   # fan/setSpeed, verified on the printer: always sent
        if data["state"] == "printing":
            # Anycubic Slicer Next's Workbench also sets the fan through the running print (UNTESTED): a second
            # message, never instead of fan/setSpeed. Best effort: the fan/setSpeed above already went out.
            printer.set_printing_fan(data["task_id"] or "-1", pct)
        return sent

    def cmd_set_light(self, on):
        # Anycubic Slicer Next's camera light (Workbench toggle-light: status 1/0, brightness 100/0)
        printer = self._printer()
        self._not_read_only(self._data(), tr("switching the light"))
        return self._sent(printer.set_light(bool(on), 100 if on else 0))

    # printer details and Print Assist ------------------------------------------------------------------
    # Messages from Anycubic Slicer Next 2.0.0.3's Workbench page. UNTESTED on our printer (firmware 2.0.2.8): no answer
    # to any of them was captured yet; what the printer reports shows up in status.data mac / stats / assist.

    def cmd_device(self):
        """Ask the printer for its network address, its print counters and its Print Assist switches (read only),
        only while it is idle: untested messages are never sent during a print. The answers arrive as reports; a
        firmware that does not answer leaves those fields empty."""
        self._allowed("print", tr("reading the printer's details"))
        printer = self._printer()
        sent = [printer.query_net(), printer.query_statistics()]
        assist = printer.query_properties()
        return {"sent": all(sent), "assist": kobra.succeeded(assist) if assist and not kobra.is_ack_only(assist) else False}

    def cmd_assist(self, option, on, guard=None):
        """Turn one Print Assist switch on or off (idle printer only). option: "autoFeed" (every ACE's auto-feed,
        as Anycubic Slicer Next does) or one of ASSIST, which the printer must have reported as supported."""
        data = self._allowed("print", tr("changing Print Assist"))
        self._not_reading()
        if option == "autoFeed":
            ids = [u["id"] for u in data["ace_units"]]
            if not ids:
                raise kobra.KobraError(tr("no ACE is connected"))
            printer = self._printer()
            extra = {"idle": True, "guard": guard} if isinstance(printer, cloud.CloudPrinter) else {}
            sent = []
            for i in ids:
                if guard:
                    guard()
                sent.append(printer.set_auto_feed(i, bool(on), **extra))
            return self._sent(all(sent))
        number = ASSIST.get(option)
        if number is None:
            raise ValueError(tr("unknown Print Assist option %r") % (option,))
        if number not in (data.get("assist") or {}):
            raise kobra.KobraError(tr("the printer did not report this Print Assist option; nothing was sent"))
        return self._answer(self._printer().set_assist([{"option": number, "value": 1 if on else 0}]),
                            tr("the Print Assist change"), True)

    def _not_reading(self):
        """A write waits until the read-only device queries are done: their answers share the report topics."""
        with self.lock:
            busy = "device" in self._busy
        if busy:
            raise kobra.KobraError(tr("the printer's details are still being read; nothing was sent, try again in a moment"))

    def cmd_rename(self, name):
        """The printer's own name (info/setPrinterName), on an idle printer."""
        name = " ".join(str(name or "").split())
        if not name or len(name.encode("utf-8")) > NAME_MAX or any(ord(c) < 32 or c in NAME_FORBIDDEN for c in name):
            raise ValueError(tr("the name is 1-%d bytes (UTF-8), without quotes, backslashes or angle brackets") % NAME_MAX)
        self._allowed("print", tr("renaming the printer"))
        self._not_reading()
        printer = self._printer()
        result = self._answer(printer.set_printer_name(name), tr("the new name"), True)
        printer.query_info()
        return {**result, "name": name}

    def cmd_set_speed(self, mode):
        mode = int(mode)
        if mode not in (1, 2, 3):   # the Kobra's three modes (Kobralink controls-card.tsx); no reference sends 4
            raise ValueError(tr("speed mode is 1 (quiet) to 3 (sport)"))
        data = self._data()
        if data["state"] not in ("printing", "paused"):
            raise kobra.KobraError(tr("the speed mode applies to a running print"))
        return self._sent(self._printer().set_print_speed_mode(data["task_id"] or "-1", mode))

    def _sent(self, ok):
        if not ok:
            raise kobra.KobraError(tr("the printer connection dropped; nothing was sent"))
        return True

    def cmd_move(self, axis, distance):
        if axis not in AXIS:
            raise ValueError(tr("axis is x, y or z"))
        distance = _finite(distance)   # inf would clamp to a real MOVE_MAX jog
        if abs(distance) < 0.001:   # zero, or below the 0.001 mm a jog is written with
            raise ValueError(tr("no distance given"))
        distance = max(-MOVE_MAX, min(MOVE_MAX, distance))   # one move is never longer than MOVE_MAX
        self._allowed("move", tr("moving"))
        return self._answer(self._printer().move_axis(AXIS[axis], 1 if distance > 0 else 0, abs(distance)), tr("the move"), True)

    def cmd_home(self, axes="xyz"):
        if axes not in HOME:
            raise ValueError(tr("home xyz, xy or z"))
        self._allowed("move", tr("homing"))
        return self._answer(self._printer().move_axis(HOME[axes], 2, 0), tr("homing"), True)   # ~37 s; state "busy"

    def cmd_motors_off(self):
        self._allowed("move", tr("turning the motors off"))
        return self._sent(self._printer().disable_steppers())

    def _console_allowed(self, data):
        """The G-code console's gates past the script's own (gconsole.check): on in Settings, Rinkhals, idle."""
        if not getattr(self._ctx()[2], "console_enabled", False):   # the job's own target: a printer call has none
            raise kobra.KobraError(tr(CONSOLE_OFF))
        if not data["connected"]:
            raise kobra.KobraError(self._conn().error or tr("the printer is not connected"))
        if data.get("transport") != "rinkhals":
            raise kobra.KobraError(tr(CONSOLE_RINKHALS))
        if data["state"] in ("printing", "paused") or data.get("preparing"):
            raise kobra.KobraError(tr(CONSOLE_BUSY))
        if not data["can"]["console"]:
            if read_only(data):
                raise kobra.KobraError(tr(UNKNOWN_MODEL) % (data["mode_id"], tr("the G-code console")))
            raise kobra.KobraError(tr("%s is not possible while the printer is %s") % (tr("the G-code console"), tr(data["state"])))

    def cmd_console(self, script):
        """Settings > General > G-code console: {"lines": the printer's answer, "error": what it refused}."""
        self._console_allowed(self._data())
        lines = gconsole.check(script)
        return self._printer().console("\n".join(lines))

    def _running_objects(self, job_id=None):
        """(view, object names of the running file), asked of the printer now (file/fileDetails, read-only)."""
        data = self._data()
        if data["state"] not in ("printing", "paused") or not data["filename"]:
            raise kobra.KobraError(tr("no print is running"))
        if not can_flags(data)["skip"]:
            raise kobra.KobraError(tr("Skipping objects requires a supported printer in LAN mode."))
        if job_id is not None and (not job_id or job_id != data.get("job_id")):
            raise kobra.KobraError(tr(kobra.JOB_CHANGED))
        raw = self._printer().file_details(data["filename"]).get("objects_skip_parts")
        # The object lookup may take seconds. Never use the previous file's names on a replacement run.
        data = self._job("skip", tr("skipping objects"), data["job_id"])
        names = [o.get("name") if isinstance(o, dict) else o for o in raw] if isinstance(raw, list) else []
        return data, [str(n) for n in names if n not in (None, "")]   # None before str(): "None" may be a name (KBR-044)

    def cmd_objects(self, job_id=None):
        data, names = self._running_objects(job_id)
        known = self.object_shapes.get((self._conn().host, data["filename"]), {})
        return {"filename": data["filename"], "objects": names, "skipped": list(data["skipped_objects"]),
                "shapes": gcode_check.match_shapes(names, known.get("shapes", {})), "bed": known.get("bed", [])}

    def cmd_skip_objects(self, names, job_id=None):
        if not isinstance(names, list) or not names or not all(isinstance(n, str) and n for n in names):
            raise ValueError(tr("no objects chosen"))
        printer = self._printer()
        data, objects = self._running_objects(job_id)
        unknown = [n for n in names if n not in objects]
        if unknown:
            raise ValueError(tr("not in %s: %s; nothing was skipped") % (data["filename"], ", ".join(unknown)))
        names = [n for n in names if n not in data["skipped_objects"]]   # already skipped: not sent again (KBR-044)
        if not names:
            return {"confirmed": True}
        return self._answer(printer.skip_objects(names), tr("the skip"))

    # slots and ACE -----------------------------------------------------------------------------------

    def _slot(self, data, slot):
        if not isinstance(slot, int) or isinstance(slot, bool):
            raise ValueError(tr("no slot chosen"))
        found = next((s for s in data["slots"] if s["global_index"] == slot), None)
        if found is None:
            raise ValueError(tr("slot %d does not exist") % (slot + 1))
        return found

    def cmd_slot_set(self, slot, type, colour):
        data = self._allowed("feed", tr("editing a slot"))
        found = self._slot(data, slot)
        material = str(type or "").strip().upper()
        if not re.fullmatch(r"[A-Z0-9+ _-]{1,20}", material):
            raise ValueError(tr("material is 1-20 letters, digits, '+', '-'"))
        m = re.fullmatch(r"#?([0-9A-Fa-f]{6})", str(colour or ""))
        if not m:
            raise ValueError(tr("colour is #RRGGBB"))
        rgb = [int(m.group(1)[i:i + 2], 16) for i in (0, 2, 4)]
        if found["box_id"] == -1 and holder.own_holder(data.get("multi_color_box"), data["mode"]):
            return self._keep_holder(material, rgb)   # no box -1 on this printer: setInfo would be refused
        return self._sent(self._printer().set_ams_slot_info(found["box_id"], found["index"], material, rgb))

    def _keep_holder(self, material, rgb):
        conn = self._conn()
        serial = getattr(getattr(conn, "printer", None), "creds", None)
        serial = getattr(serial, "device_id", "")
        if not serial:
            raise kobra.KobraError(tr("the printer has not said its serial number yet; try again in a moment"))
        try:
            self.holders.set(serial, material, rgb)
        except OSError as e:
            self.log("spool holder material kept for this session only (%s)" % e)
        self._on_change(conn)
        return True

    def _feed(self, slot, kind):
        data = self._allowed("feed", tr("loading filament") if kind == 1 else tr("unloading filament"))
        if kind == 2 and data["loaded_slot"] >= 0:   # Kobralink: retract unloads what is loaded
            slot = data["loaded_slot"]
        elif kind == 2 and isinstance(slot, int) and slot < 0:   # "unload" without a slot and nothing loaded
            raise kobra.KobraError(tr(NOTHING_LOADED))
        found = self._slot(data, slot)
        if kind == 1 and found["status"] != 5:
            raise kobra.KobraError(tr("slot %d is empty") % (slot + 1))
        return self._sent(self._printer().feed_filament(found["box_id"], found["index"], kind))

    def cmd_slot_feed(self, slot):
        return self._feed(slot, 1)

    def cmd_slot_retract(self, slot=-1):
        return self._feed(slot, 2)

    def _aces(self, data, aces):
        ids = [u["id"] for u in data["ace_units"]]
        aces = aces if isinstance(aces, list) else [aces]
        if not aces or any(a not in ids for a in aces):
            raise ValueError(tr("no such ACE unit"))
        return aces

    def cmd_auto_feed(self, ace, on):
        data = self._allowed("feed", tr("changing auto-feed"))
        return self._sent(self._printer().set_auto_feed(self._aces(data, [ace])[0], bool(on)))

    def cmd_dry_start(self, aces, temp, minutes):
        data = self._allowed("dry", tr("drying"))
        temp = int(max(DRY_TEMP[0], min(DRY_TEMP[1], _finite(temp))))
        minutes = int(max(DRY_MINUTES[0], min(DRY_MINUTES[1], _finite(minutes))))
        payload = ace.set_dry_payload(self._aces(data, aces), temp, minutes)   # minutes, as the printer counts
        return self._sent(self._printer().set_dry([b["id"] for b in payload["multi_color_box"]],
                                                  payload["multi_color_box"][0]["drying_status"]))

    def cmd_dry_stop(self, aces):
        data = self._data()
        return self._sent(self._printer().set_dry(self._aces(data, aces), {"status": 0}))

    # files (files.FilesMixin: cmd_files, cmd_file_details, cmd_file_print, cmd_file_delete, and the time-lapse
    # videos' cmd_videos and cmd_video_delete) -------------------------------------------------------------

    def cmd_file_print(self, name, auto_leveling=False, vibration_compensation=False, flow_calibration=False,
                       timelapse=False, place="", pending=False, trays=None, filaments=None, revision=None, cancelled=None):
        generation, conn, _ = self._ctx()

        def check():
            self._check_cancelled(cancelled)
            if (generation is not None and not self._current(generation)) or self._conn() is not conn:
                raise kobra.KobraError(tr(STALE))
            if pending is not False:
                self._check_pending(conn.host, pending)

        task = supported_task(conn.view(), {"auto_leveling": auto_leveling, "vibration_compensation": vibration_compensation,
                                            "flow_calibration": flow_calibration, "timelapse": timelapse})
        with conn.start_lock:   # the idle check and print/start of one job at a time (agent jobs too)
            check()
            result = super().cmd_file_print(name, *(bool(task[k]) for k in PRINT_OPTIONS), place=place, pending=pending,
                                            trays=trays, filaments=filaments, revision=revision, guard=check)
            if pending:
                self._finish_pending(conn.host, pending)   # another Start may already be waiting for this lock
            return result

    def _view(self):
        """status.data of the printer this thread works for (FilesMixin reads its slots and mode)."""
        return self._data()

    def _require_idle(self):
        return self._allowed("print", tr("starting a print"))

    # stock --------------------------------------------------------------------------------------------------

    def cmd_stock(self, refresh=False):
        """StockMixin's answer plus `available` and `reason`: "absent" (Spooler not running here), "stale",
        "waiting", "unsupported" (Spooler runs but has published no list for kobracontrol for STOCK_UNSUPPORTED_S:
        released Spooler versions only publish for u1control), or the stock state's code; None when available.
        Without Spooler's list, the stock is Kobra Control's own Spoolman list (StockMixin.own_stock) when it has a
        Spoolman address: `available`, with Spooler's reason in `spooler_reason`."""
        out = super().cmd_stock(refresh)
        spooler, stock = out["spooler"]["state"], out["stock"]["state"]
        now = time.monotonic()
        with self.lock:
            if spooler == "active" and stock == "missing":
                self._stock_missing_since = self._stock_missing_since or now
                waited = now - self._stock_missing_since
            else:
                self._stock_missing_since, waited = None, 0.0
        if spooler == "active" and stock == "ok":
            reason = None
        elif spooler != "active":
            reason = "absent" if spooler in ("absent", "stopped") else spooler
        elif stock == "missing":
            reason = "unsupported" if waited >= STOCK_UNSUPPORTED_S else "waiting"
        else:
            reason = stock if stock == "stale" else out["stock"].get("code") or stock
        own = self.own_stock(self._snapshot()[-1], refresh) if reason is not None else None
        if own is not None:   # Spooler shares no list: Kobra Control's own Spoolman read, never an endless wait
            return {**out, "stock": own, "same_spoolman": None, "available": True, "reason": None, "spooler_reason": reason}
        return {**out, "available": reason is None, "reason": reason}

    # Save diagnostics (diagnostics.py) -------------------------------------------------------------------------------

    def _diag_facts(self):
        with self.lock:
            target = self.target
            conn = self.connections.get(target.host) if target and target.host else None
        view = conn.view() if conn else {}
        host = target.host if target else ""
        boxes = [b for b in view.get("multi_color_box") or [] if isinstance(b, dict)]
        ace_text = ", ".join("box %s: model %s, %d slots" % (b.get("id"), b.get("model_id", "?"), len(b.get("slots") or []))
                             for b in boxes) or "none reported"
        account = self.cloud
        return [
            ("Kobra Control", self.about.get("version", "?")), ("OrcaSlicer", self.about.get("orca", "?")),
            ("Printer address", host or "none located"),
            ("Connection", ("Anycubic Cloud" + (" with Rinkhals at %s (moves, fan, camera)" % view["rinkhals_host"]
                                                 if view.get("rinkhals_host") else "")) if cloud.printer_id(host)
             else "LAN" if host else "none"),
            ("Found by", (target.source if target else "") or "-"),
            ("Connected", "yes" if view.get("connected") else "no"),
            ("Last error", (conn.error if conn else "") or self.locate_error or "-"),
            ("Model", "%s (code %s)" % (view.get("model") or "?", view.get("mode_id") or "?")),
            ("Firmware", view.get("firmware") or "?"), ("State", view.get("state") or "?"),
            ("Nozzle / bed", "%s / %s C" % (view.get("nozzle_temp"), view.get("bed_temp"))),
            ("Upload address", "yes" if view.get("upload_url") else "no"),   # what scripts/probe.py also reports
            ("Camera", "yes" if view.get("camera_url") or view.get("camera_urls") else "no"),
            ("ACE", ace_text), ("Head tools model", view.get("head_tools_model")),
            ("Printer preset", "agent %s, address %s" % ((target.preset_agent if target else "") or "-",
                                                         (target.preset_host if target else "") or "-")),
            ("Anycubic Cloud", "off" if account is None else "on, signed in" if account.signed_in else "on, not signed in"),
        ], target

    def cmd_diagnostics(self):
        """Write the diagnostics report (masked) into diag_dir -> {"path", "folder", "text"}. The LAN check asks
        GET /info only of addresses OrcaSlicer already lets the plugin reach (others are named, not probed)."""
        if not self.diag_dir:
            raise kobra.KobraError(tr("OrcaSlicer gave Kobra Control no folder to save the report in"))
        facts, target = self._diag_facts()
        extra = [target.preset_host] if target and target.preset_host else []

        def probe(ip):
            if self.granted is not None and ip not in self.granted:
                raise kobra.KobraError("not asked: OrcaSlicer has not allowed this address yet (Find printers > Allow and use)")
            return self.probe(ip)
        lan = diagnostics.lan_check(self.search, probe, extra)
        text = diagnostics.report(facts, lan, self.log_tail.lines(),
                                  self.raw_reports.lines() if self.raw_reports.enabled else None)
        try:
            path = diagnostics.save(self.diag_dir, text)
        except OSError as e:
            raise kobra.KobraError(tr("the report could not be saved (%s)") % (e.strerror or e)) from None
        self.log("kobracontrol: diagnostics saved to %s" % path)
        with open(path, encoding="utf-8") as f:
            return {"path": path, "folder": self.diag_dir, "text": f.read()}

    def cmd_open_diagnostics(self):
        try:
            self.open_folder(self.diag_dir)
        except (OSError, ValueError) as e:
            self.log("kobracontrol: diagnostics folder not opened (%s)" % e)
            raise kobra.KobraError(tr("the folder could not be opened; its path is shown above")) from None
        return {}

    # Anycubic Cloud (opt-in, cloud.py) -------------------------------------------------------------------------------

    def cloud_connection(self, host):
        return cloud.CloudConnection(host, self.cloud, self.log)

    def cloud_lan_host(self, host):
        """The LAN address of cloud printer `host`, where Rinkhals may answer (cloud.CloudConnection.side): its saved
        printer's address (Settings > Printers), else the printer preset's while it is the printer in use. Only an
        address OrcaSlicer already lets the plugin reach: asking off the UI thread would queue a dialog each time."""
        pid, target = cloud.printer_id(host), self.target
        if not pid or target is None:
            return ""
        saved = [p["host"] for p in target.saved if p.get("cloud") == pid and p.get("host")]
        preset = [target.preset_host] if target.host == host and target.preset_host else []
        for candidate in saved + preset:
            ip = settings.host_key(candidate)
            if locate.lan_address(ip) and (self.granted is None or ip in self.granted):
                return ip
        return ""

    def _account(self):
        if self.cloud is None:
            raise kobra.KobraError(tr("Anycubic Cloud is off: turn it on under Settings > Anycubic Cloud"))
        return self.cloud

    def _cloud_revision(self, account, owner):
        """A page can compare sign-ins without seeing the account's credentials or local identity."""
        if self.cloud is not account or account.identity is not owner:
            raise kobra.KobraError(tr("The Anycubic account or printer list changed. Refresh the list and choose again."))
        with self.lock:
            if getattr(self, "_cloud_ui_owner", None) is not owner:
                self._cloud_ui_owner, self._cloud_ui_revision = owner, secrets.token_hex(16)
            return self._cloud_ui_revision

    def cmd_cloud_state(self, with_revision=False):
        account = self.cloud
        owner = account.identity if with_revision and account else None
        expired = bool(account and getattr(account, "expired", False))   # signed in, but the cloud ended the session for good
        state = {"enabled": account is not None, "signed_in": bool(account and account.signed_in) and not expired, "expired": expired,
                 "email": account.email if account else "", "can_import": account is not None,
                 "login_url": account.login_url() if account else "", "expires": account.expires if account else 0}
        if owner is not None:
            state["account_revision"] = self._cloud_revision(account, owner)
        return state

    def cmd_cloud_find(self):
        """Sign in with the account Anycubic Slicer Next is signed in to, from its logs (read only)."""
        account = self._account()
        try:
            token = cloud.find_slicer_token()
        except PermissionError:
            raise kobra.KobraError(tr("OrcaSlicer did not allow reading Anycubic Slicer Next's logs. Allow it when "
                                      "OrcaSlicer asks, or paste a token instead.")) from None
        if not token:
            raise kobra.KobraError(tr("No Anycubic sign-in was found in Anycubic Slicer Next's logs. Sign in to Anycubic "
                                      "Slicer Next (or open it once while signed in), then try again, or paste a token."))
        return self._signed_in(account.sign_in(token))

    def cmd_cloud_open_sign_in(self):
        """Anycubic's sign-in page in the system browser. -> {"opened", "url"}: when OrcaSlicer refuses to start the
        browser the page offers the address to copy instead."""
        url = self._account().login_url()
        try:
            self.open_url(url)
            return {"opened": True, "url": url}
        except (OSError, ValueError) as e:
            self.log("kobracontrol: browser not opened for the Anycubic sign-in (%s)" % e.__class__.__name__)   # the address carries the login state: never logged
            return {"opened": False, "url": url}

    def cmd_open_link(self, url=""):
        """One of LINKS in the system browser. -> {"opened", "url"}: when OrcaSlicer refuses to start the browser the
        page shows the address to copy instead."""
        if not isinstance(url, str) or url not in LINKS:   # never from the page's own links
            self.log("kobracontrol: not opened: not one of the page's links")
            return {"opened": False, "url": ""}
        try:
            self.open_url(url)
            return {"opened": True, "url": url}
        except (OSError, ValueError) as e:
            self.log("kobracontrol: browser not opened for %s (%s)" % (url, e))
            return {"opened": False, "url": url}

    def cmd_cloud_sign_in(self, token=""):
        return self._signed_in(self._account().sign_in(token))

    def _signed_in(self, email):
        """A fresh sign-in brings the account's printers into Settings > Printers at once (cmd_cloud_printers); a
        list that can't be read now is read again when Settings show the cloud. The cloud printer in use connects
        again now: a sign-out ended its session, an expired sign-in left it waiting out its backoff."""
        try:
            self.cmd_cloud_printers()
        except Exception as e:
            self.log("kobracontrol: cloud printer list failed (%s)" % e)
        with self.lock:
            target = self.target
            waiting = [c for h, c in self.connections.items() if cloud.printer_id(h)]
        if target is not None and cloud.printer_id(target.host or "") and target.host not in self.connections:
            try:
                self.connection(target.host)
            except kobra.KobraError as e:   # the cloud turned off meanwhile
                self.log("kobracontrol: %s: %s" % (target.host, e))
        for conn in waiting:
            if not conn.connected:
                conn.retry()
        return {"email": email}

    def cmd_cloud_sign_out(self):
        self._account().sign_out()
        self.stop_cloud()
        return {}

    def stop_cloud(self):
        """Signed out, or Anycubic Cloud turned off (plugin.sync_cloud): the cloud printers' sessions (MQTT and the REST
        poll) end now instead of running on. Whoever asks for one again starts a new one, or is told the cloud is off."""
        with self.lock:
            gone = [self.connections.pop(h) for h in list(self.connections) if cloud.printer_id(h)]
        for conn in gone:
            _background(conn.stop, "cloud-stop")

    def cmd_cloud_printers(self, with_state=False):
        account = self._account()
        owner = getattr(account, "identity", None)
        out = []
        for p in account.printers():
            profile = profiles.get(p.get("machine_type"))
            out.append({"id": str(p.get("id") or ""), "name": str(p.get("name") or ""),
                        "model": profile["name"] if profile else str(p.get("machine_type") or ""),
                        "online": str(p.get("device_status")) == "1", "printing": str(p.get("is_printing")) == "2"})
        # A peer may have signed in during the request. Never adopt that reply into a different account.
        if self.cloud is not account or getattr(account, "identity", None) is not owner:
            raise kobra.KobraError(tr("The Anycubic account or printer list changed. Refresh the list and choose again."))
        if self.on_cloud_printers is not None:
            try:
                self.on_cloud_printers(out)
            except Exception as e:   # the list still answers; the printers are offered again next time
                self.log("kobracontrol: cloud printers not saved (%s)" % e)
        if with_state:
            state = self.cmd_cloud_state(with_revision=True)
            if not state["signed_in"] or state["account_revision"] != self._cloud_revision(account, owner):
                raise kobra.KobraError(tr("The Anycubic account or printer list changed. Refresh the list and choose again."))
            return {"state": state, "printers": out}
        return out

    def cmd_printers_found(self):
        """Settings > Printers' quick adds: the Anycubic printers this computer knows of, [{host, name, cloud}]: the one
        in use, the addresses found before, an SSDP search of the network and, while signed in, the cloud's printers.
        Nothing is probed: a found address is reached only once the user adds and uses it."""
        with self.lock:
            target = self.target
        out, seen = [], set()

        def add(host, name="", cloud_id=""):
            key = cloud_id or host
            if key and key not in seen:
                seen.add(key)
                out.append({"host": host, "name": name, "cloud": cloud_id})
        if target is not None and target.host and not cloud.printer_id(target.host):
            add(target.host)
        for record in self.addresses.records() if self.addresses is not None else ():
            add(record["ip"])
        try:
            for ip, _ in self.search():
                add(ip)
        except OSError as e:   # no network, or OrcaSlicer refused the multicast search
            self.log("kobracontrol: printer search failed (%s)" % e)
        if self.cloud is not None and self.cloud.signed_in:
            try:
                for p in self.cmd_cloud_printers():
                    add("", p["name"] or p["model"], p["id"])
            except Exception as e:   # the cloud's list is a bonus: the LAN ones still show
                self.log("kobracontrol: cloud printer list failed (%s)" % e)
        return out

    def cmd_find_certificate(self, path=None):
        found = find_and_save_certificate(self.cert_dir, path)
        for conn in list(self.connections.values()):
            conn.retry()
        return {"found": True, "source": found.source}

    # spoolman --------------------------------------------------------------------------------------------

    def _spoolman(self, target):
        """The Spoolman client for target's address; its health check runs once, not before every call."""
        url = target.spoolman_url
        with self.lock:
            smc = self._smc.get(url)
        if smc is None:
            smc = self.spoolman_factory(url)
            smc.connect()
            with self.lock:
                self._smc = {url: smc}
        return smc

    def _remember_spools(self, url, spools):
        """Keep the list just read (memory and spools_path) for cmd_spools_cache. Never raises."""
        with self.lock:
            same = self._spool_cache is not None and self._spool_cache["url"] == url and self._spool_cache["spools"] == spools
            self._spool_cache, self._spool_cache_read = {"url": url, "spools": spools}, True
        if not same and self.spools_path:
            try:
                peers.write_json(self.spools_path, {"v": 1, "url": url, "spools": spools})
            except OSError as e:   # a bind or unbind already reached Spoolman: it must not fail for the cache
                self.log("kobracontrol: Spoolman list not kept for next time (%s)" % e)

    def _cached_spools(self, url):
        """The remembered list for this Spoolman address (the file is read once), or None. Caller holds self.lock."""
        if not self._spool_cache_read:
            self._spool_cache_read = True
            doc, _ = peers.read_json(self.spools_path)
            if doc and doc.get("v") == 1 and isinstance(doc.get("url"), str) and isinstance(doc.get("spools"), list):
                self._spool_cache = {"url": doc["url"], "spools": sm.active_rows(doc["spools"])}
        c = self._spool_cache
        return c["spools"] if c and c["url"] == url else None

    def relink_renamed(self, spoolman_url, renames):
        """A saved printer renamed (Settings > Printers): its Spoolman links "<old> S<n>" become "<new> S<n>", so its slots
        keep their spools. renames: {old name: new name}. Returns the number of spools moved; never raises."""
        renames = {sm._location_key(o): n for o, n in renames.items() if sm._location_key(o) != sm._location_key(n)}
        if not (renames and spoolman_url):
            return 0
        try:
            smc = self._spoolman(types.SimpleNamespace(spoolman_url=spoolman_url))
            moved = {}
            for sp in sm.active_by_id(smc.spools(), strict=True).values():
                found = sm._split(sp.get("location"))
                if found and found[0] in renames and 1 <= found[1] <= sm.MAX_SLOTS:
                    moved[sp["id"]] = sm.location_for(renames[found[0]], found[1] - 1)
                    smc.set_location(sp["id"], moved[sp["id"]])
        except Exception as e:   # Spoolman down: the old links stay; relinking a slot by hand still works
            self.log("kobracontrol: Spoolman links not moved to the new printer name: %s" % e)
            return 0
        with self.lock:
            self._set_locations(moved, spoolman_url)
            if moved and self.target and not self._binds:   # the tab's slots show the moved links at once
                self.bindings = sm.bindings_from_locations(self.spools, self.target.name, self.target.others)
        return len(moved)

    def _set_locations(self, changes, url, here=True):
        """{spool id: location} applied to the list held here (here: it is url's) and the one remembered for url, so what a
        bind wrote is not read back as the old links. Caller holds self.lock."""
        def apply(spools):
            return [{**s, "location": changes[s["id"]]} if s.get("id") in changes else s for s in spools]
        if here:
            self.spools = apply(self.spools)
        if self._spool_cache and self._spool_cache["url"] == url:
            self._spool_cache = {**self._spool_cache, "spools": apply(self._spool_cache["spools"])}

    def print_snapshot(self, host):
        """(status data, {global slot: {"name", "fraction"}}) for the print dialog: the printer's state as last reported and the
        Spoolman links already known. Waits for the session like a print job; never asks Spoolman."""
        conn = self.ready(host)
        data = self._data(conn)
        with self.lock:
            here = bool(self.target and self.target.host == host)
            names = printsetup.spool_links(self.spools, self.bindings) if here else {}
            if here:
                data = {**data, "slots": printsetup.spool_slots(data["slots"], self.spools, self.bindings)}
        return data, names

    def cmd_spools(self):
        return self._read_spools(strict=False)

    def _read_spools(self, *, strict):
        gen, _, target = self._ctx()
        for _ in range(2):
            url = target.spoolman_url
            client = self._spoolman(types.SimpleNamespace(spoolman_url=url))
            rows = [sm.spool_view(s) for s in sm.active_rows(client.spools())]
            spools = list(sm.active_by_id(rows, strict=strict).values())
            if target.spoolman_url != url:   # Spooler's inherited address changed during the read
                continue
            with self.lock:
                if gen is not None and gen != self.generation:
                    raise kobra.KobraError(tr(STALE))
                now = self.target
                if gen is not None and now is not None and _own_url(now) != _own_url(target):   # the tab's read:
                    target = now   # Settings changed its Spoolman address meanwhile; that server's list, never old ids
                    continue
                self.spools = spools
                if not self._binds:   # a bind in flight has already set its links here; this read may predate its writes
                    self.bindings = sm.bindings_from_locations(rows, target.name, target.others)
                out = {"spools": spools, "bindings": {str(k): v for k, v in self.bindings.items()}}
                break
        else:
            raise kobra.KobraError(tr(STALE))
        self._remember_spools(url, rows)   # retain evidence of conflicting locations across a restart
        self.tell_printer(target)
        return out

    def cmd_spools_cache(self):
        """The last spool list at once, from memory or disk, without asking Spoolman: the page shows it while cmd_spools
        reads the live one. Empty when none is known for this Spoolman address."""
        target = self._ctx()[-1]
        with self.lock:
            cached = self._cached_spools(target.spoolman_url) if target.spoolman_url else None
            if cached is None:
                return {"spools": [], "bindings": {}, "cached": False}
            if not self.spools:   # a fresh start or another printer: its links come from the list's locations
                self.spools = list(sm.active_by_id(cached).values())
                self.bindings = sm.bindings_from_locations(cached, target.name, target.others)
            return {"spools": list(self.spools), "bindings": {str(k): v for k, v in self.bindings.items()}, "cached": True}

    def links_for(self, target):
        """(spools, {slot: spool id}) for target from Spoolman, for the printer agent before (or without) the tab;
        the tab's own spools and links are left alone. ([], {}) without a Spoolman address."""
        target.spooler_origin = self._spooler_origin
        if not target.spoolman_url:
            return [], {}
        rows = self._spoolman(target).spools()
        spools = [sm.spool_view(s) for s in sm.active_by_id(rows).values()]
        return spools, sm.bindings_from_locations(rows, target.name, target.others)

    @staticmethod
    def _link_scope(gen, target, url):
        return gen, target.host, target.name, url, target.spoolman_tag_field

    def _link_result(self, scope, slot, previous, linked):
        """Keep the server address inside this process. A later change to this slot supersedes the receipt."""
        with self.lock:
            out = {"bindings": {str(k): v for k, v in self.bindings.items()}}
            if previous is not None or linked is not None:
                out["link_token"] = secrets.token_hex(16)
                self._last_links[slot] = (out["link_token"], scope, previous, linked)
            return out

    def _check_link(self, gen, target, slot, token, restore=None, remember=None, tag=""):
        """A delayed action must still match both the original link and Spoolman's current locations."""
        if type(slot) is not int or not isinstance(token, str):
            raise ValueError(tr(LINK_CHANGED))
        url = target.spoolman_url
        with self.lock:
            receipt = self._last_links.get(slot)
            if not receipt or receipt[:2] != (token, self._link_scope(gen, target, url)):
                raise ValueError(tr(LINK_CHANGED))
            previous, linked = receipt[2:]
            if (remember is not None and remember != linked) or (remember is None and previous != restore):
                raise ValueError(tr(LINK_CHANGED))
        client = self._spoolman(types.SimpleNamespace(spoolman_url=url))
        current = [sm.spool_view(s) for s in sm.active_by_id(client.spools(), strict=True).values()]
        here = [s["id"] for s in current if not s["archived"] and
                sm.location_score(s["location"], target.name, slot, target.others)]
        if here != ([] if linked is None else [linked]):
            raise ValueError(tr(LINK_CHANGED))
        if restore is not None and not any(s["id"] == restore and not s["archived"] and not s["location"] for s in current):
            raise ValueError(tr(LINK_CHANGED))   # do not move a spool someone else has since put away
        if remember is not None:
            field = target.spoolman_tag_field
            live = next((s for s in self._view()["slots"] if s["global_index"] == slot), {})
            if sm.tag_key(live.get("tag")) != sm.tag_key(tag) or any(
                    sm.tag_key(s["extra"].get(field)) == sm.tag_key(tag) or
                    (s["id"] == linked and sm.tag_key(s["extra"].get(field))) for s in current):
                raise ValueError(tr(LINK_CHANGED))
        url = target.spoolman_url
        with self.lock:
            if not self._link_matches(gen, target, slot, url, receipt):
                raise ValueError(tr(LINK_CHANGED))
        return client, current, receipt

    def _link_matches(self, gen, target, slot, url, receipt):
        # Caller holds the lock and has resolved the Spooler address outside it.
        return (self._same_list(gen, target) and not self._binds and self.bindings.get(slot) == receipt[3]
                and self._last_links.get(slot) == receipt and self._link_scope(gen, self.target, url) == receipt[1])

    def cmd_remember_tag(self, spool_id, tag, slot=None, link_token=None):
        """Write a slot's RFID tag (the SKU the printer reports for it) into the spool's tag field in Spoolman, so the
        next time that tag is read the slot links to this spool by itself. Only when a tag field is set in Settings."""
        if not isinstance(spool_id, int) or isinstance(spool_id, bool) or spool_id <= 0:
            raise ValueError(tr("no spool chosen"))
        tag = " ".join(tag.split()) if isinstance(tag, str) else ""
        if not tag or len(tag) > sm.TAG_MAX:
            raise ValueError(tr("the slot has no tag to remember"))
        gen, _, target = self._ctx()
        field = target.spoolman_tag_field if target else ""
        if not field:
            raise ValueError(tr("set a Spoolman tag field under Settings first"))
        client, _, receipt = self._check_link(gen, target, slot, link_token, remember=spool_id, tag=tag)

        def before_write(spool):
            # Field discovery and reading the spool can each outlive the offer shown to the user.
            if spool is not None:
                current = (spool["extra"] or {}).get(field)
                if (spool.get("id") != spool_id or spool.get("archived") or current not in (None, "", '""')
                        or not sm.location_score(spool.get("location"), target.name, slot, target.others)):
                    raise ValueError(tr(LINK_CHANGED))
            live = next((s for s in self._view()["slots"] if s["global_index"] == slot), {})
            url = target.spoolman_url
            with self.lock:
                if (field != target.spoolman_tag_field or sm.tag_key(live.get("tag")) != sm.tag_key(tag)
                        or not self._link_matches(gen, target, slot, url, receipt)):
                    raise ValueError(tr(LINK_CHANGED))

        client.remember_tag(spool_id, field, tag, before_write=before_write)
        url = target.spoolman_url
        with self.lock:   # the page's list knows the tag at once; the next read brings Spoolman's own
            if not self._link_matches(gen, target, slot, url, receipt):
                return {}
            self.spools = [{**sp, "extra": {**(sp.get("extra") or {}), field: tag}} if sp["id"] == spool_id else sp
                           for sp in self.spools]
        return {}

    def _same_list(self, gen, target):
        """The list and links held here are still the ones a bind or unbind for target began on: the same selection and
        Spoolman address (review r5: else its end would write one server's locations into another's list). Caller holds
        self.lock."""
        return (gen is None or gen == self.generation) and self.target is not None and _own_url(self.target) == _own_url(target)

    def cmd_bind(self, slot, spool_id, link_token=None):
        """Link a spool to a slot: its Spoolman location becomes "<printer name> S<n>" (the printer is not written)."""
        if type(slot) is not int or not 0 <= slot < sm.MAX_SLOTS:
            raise ValueError(tr("no slot chosen"))
        if not isinstance(spool_id, int) or isinstance(spool_id, bool) or spool_id <= 0:
            raise ValueError(tr("no spool chosen"))
        gen, _, target = self._ctx()
        with self.lock:
            known = any(s["id"] == spool_id for s in self.spools)
        if not known:   # only a spool the cached list lacks costs a full read
            self.cmd_spools()
            with self.lock:
                known = any(s["id"] == spool_id for s in self.spools)
        if not known:
            raise ValueError(tr("the spool was not found in Spoolman"))
        url = target.spoolman_url
        scope = self._link_scope(gen, target, url)
        if link_token is None:
            smc, fresh = self._spoolman(types.SimpleNamespace(spoolman_url=url)), None
        else:
            smc, fresh, _ = self._check_link(gen, target, slot, link_token, restore=spool_id)
        if target.spoolman_url != url:
            raise ValueError(tr(LINK_CHANGED))
        with self.lock:   # every other spool on this slot, the model-name form Spooler may have written included
            if link_token is not None and (self._binds or self._last_links.get(slot) != (
                    link_token, scope, spool_id, self.bindings.get(slot))):
                raise ValueError(tr(LINK_CHANGED))
            if not self._same_list(gen, target):   # review r6: another server's list and links since; nothing is sent
                raise kobra.KobraError(tr(STALE))
            inventory = self.spools if fresh is None else fresh
            previous = {s["id"] for s in inventory if not s.get("archived") and
                        sm.location_score(s.get("location"), target.name, slot, target.others)}
            previous.add(self.bindings.get(slot))
            was = dict(self.bindings)   # optimistic: the page's next status already shows the link; undone when refused
            self.bindings = {**{g: s for g, s in self.bindings.items() if s != spool_id and g != slot}, slot: spool_id}
            self._binds += 1
        others = sorted(p for p in previous if p and p != spool_id)
        try:
            smc.set_location(spool_id, sm.location_for(target.name, slot))
            for other in others:
                smc.set_location(other, "")
        except BaseException:
            with self.lock:
                if self._same_list(gen, target):
                    self.bindings = _undo_bind(self.bindings, was, slot, spool_id)
            raise
        finally:
            with self.lock:
                self._binds -= 1
        same_server = target.spoolman_url == url
        with self.lock:
            here = same_server and self._same_list(gen, target)
            self._set_locations({spool_id: sm.location_for(target.name, slot), **{o: "" for o in others}}, url, here)
            spools = self.spools if here else None
        if spools:   # empty: the list was dropped meanwhile (Settings), never kept as this server's
            self._remember_spools(url, spools)
        self.links_changed()
        return self._link_result(scope, slot, was.get(slot), spool_id)

    cmd_bind_spool = cmd_bind   # the name stockview.StockMixin calls

    def cmd_unbind(self, slot, link_token=None):
        if type(slot) is not int or not 0 <= slot < sm.MAX_SLOTS:
            raise ValueError(tr("no slot chosen"))
        gen, _, target = self._ctx()
        url = target.spoolman_url
        scope = self._link_scope(gen, target, url)
        client = None if link_token is None else self._check_link(gen, target, slot, link_token)[0]
        with self.lock:
            if link_token is not None and (self._binds or self._last_links.get(slot) != (
                    link_token, scope, None, self.bindings.get(slot))):
                raise ValueError(tr(LINK_CHANGED))
            if not self._same_list(gen, target):   # as in cmd_bind: never another server's spool id
                raise kobra.KobraError(tr(STALE))
            sid = self.bindings.get(slot)
            if sid:   # optimistic, as in cmd_bind
                self.bindings = {g: s for g, s in self.bindings.items() if g != slot}
            self._binds += 1
        try:
            if sid:
                smc = client or self._spoolman(types.SimpleNamespace(spoolman_url=url))
                if target.spoolman_url != url:
                    raise ValueError(tr(LINK_CHANGED))
                smc.set_location(sid, "")
        except BaseException:
            with self.lock:
                if sid and self._same_list(gen, target):
                    self.bindings = {**self.bindings, slot: sid}
            raise
        finally:
            with self.lock:
                self._binds -= 1
        if sid:
            same_server = target.spoolman_url == url
            with self.lock:
                here = same_server and self._same_list(gen, target)
                self._set_locations({sid: ""}, url, here)
                spools = self.spools if here else None
            if spools:
                self._remember_spools(url, spools)
            self.links_changed()
        return self._link_result(scope, slot, sid, None)
