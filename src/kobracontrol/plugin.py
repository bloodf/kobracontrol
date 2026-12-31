"""OrcaSlicer glue: the Anycubic Kobra X printer agent, the Kobra Control tab and two scripts. The only module
that imports `orca`. Printer work runs in service.py on the plugin's own threads; everything here that runs
on OrcaSlicer's UI thread only queues work and returns."""

import hmac
import json
import os
import pkgutil
import re
import secrets
import sys
import threading
import time

import orca

import ace
import bambu
import bridge
import webaccess
import carryover
import certs
import cloud
import connection
import diagnostics
import fleet
import gcode_check
import guide
import i18n
import locate
import mesh
import modelid
import kobra
import peers
import printsetup
import profiles
import pagehost
import projectsync


import requirements
import settings
import spooler_bridge
import wizard
from i18n import lazy, tr
from service import (LIMITS, OPENERS, NOTHING_LOADED, Service, Target, camera_url_for, can_flags,
                     find_and_save_certificate, status_data)

VERSION = "0.0.0-dev"
AGENT_ID = "kobracontrol"
AGENT_NAME = "Anycubic (kobracontrol)"   # the id stays "kobracontrol": existing printer presets keep working
MODEL = "Anycubic Kobra X"                # the model shown before a printer answers (the first supported one)
TLS_DIR = "tls"          # never "cert(s)": the plugin sandbox refuses such path components
LEDGER_FILE = "usage_ledger.json"
SPOOLS_FILE = "spools.json"   # the last Spoolman list, shown at once while the live one is read
HOLDER_FILE = "holder.json"         # the spool holder material on a printer that keeps none (holder.py)
ADDRESSES_FILE = "addresses.json"   # printer preset -> the Kobra X found for it (locate.Addresses)
CHECK_SECONDS = 20.0                # Check Kobra X connection: locating and connecting together
_granted = set()   # printer addresses declared at load or allowed since: the search probes only these by itself
_refused = set()   # addresses refused in OrcaSlicer's dialog this session: asked again only on a user action
_queue_on_main = None   # OrcaSlicer's queue_on_main, once it hands it to the printer agent
_last_hints = ("", "", "")   # preset_hints() as last read on the UI thread, for the script's worker thread
_last_setup = {}             # preset_setup() as last read on the UI thread, for the page's config message
_last_spooler = None         # spooler_state() as last read on the UI thread, for the page in the Device tab
_host_lang = None            # OrcaSlicer's language as last read on the UI thread
_page_cap = None             # the loaded KobraControlPage: the page in the Device tab uses it too
STOP_WAIT = 10.0   # s a restart worker waits for the previous bridge to let go of its port (an upload may be finishing)
UI_WAIT = 5.0      # s a worker thread waits for the UI thread to read the presets
# OrcaSlicer status codes (src/slic3r/Utils/bambu_networking.hpp, v2.5.0)
OK, ERR_INVALID_HANDLE, ERR_CANCELED, ERR_INVALID_RESULT = 0, -1, -18, -19
ERR_LP_UPLOAD, ERR_LP_PUBLISH, ERR_SG_UPLOAD, ERR_CONNECT = -4020, -4030, -5010, -6010
STAGE_CREATE, STAGE_UPLOAD, STAGE_SENDING, STAGE_FINISHED, STAGE_ERROR = 0, 1, 3, 6, 7
CONNECT_OK = 0
PUSH_EVERY = 0.5         # s between Device tab status pushes at most
CATALOG_EVERY = 30.0     # s between re-reads of Spooler's presets, profiles.json and the Spoolman links for tray ids

_service = None
_service_lock = threading.Lock()
_link = None
_store = None
_store_lock = threading.Lock()
_storage_dir = None
_bridge = None            # the running upload bridge (bridge.Bridge), None while off
_bridge_error = ""       # why it is not running although on (shown in Settings)
_bridge_lock = threading.RLock()   # starting, stopping and the retry worker's bind: one at a time
_bridge_key = ""         # the key when there is no storage folder to keep it in (this session only)
_live_agents = set()      # KobraAgent instances attached to a printer (follow_selection)
_agent_seen = False   # our printer agent is in use: OrcaSlicer made one, or its selected printer names it
_preset_notices = set()   # orca_filament_preset names already reported as not usable this session
_match_file_ids = {}      # (preset file, mtime, size) -> (filament_id, filament_type), for the slot cards' preset match
_user_presets_failed = False
# Preset.is_compatible is bound in OrcaSlicer 2.5 (PluginHostPresets.cpp); a host without it reads as compatible
# (True), as OrcaSlicer itself treats a preset with no compatibility condition.
COMPATIBLE_DEFAULT = True


_log_tail = diagnostics.LogTail()   # the newest lines, for Save diagnostics


def log(msg):
    """To sys.stderr: OrcaSlicer 2.5 copies only stderr into <data folder>/log/python_*.log (stdout is lost on
    Windows and when OrcaSlicer is not started from a terminal), and to the tail Save diagnostics reports."""
    line = "[kobracontrol] " + str(msg)
    _log_tail.add(line)
    try:
        print(line, file=sys.stderr)
    except UnicodeEncodeError:
        enc = getattr(sys.stderr, "encoding", None) or "ascii"
        print(line.encode(enc, "replace").decode(enc), file=sys.stderr)


def clean(value):
    return value.strip().strip('"') if isinstance(value, str) else ""


def host_of(address):
    """'http://192.168.1.5:18910/x' -> '192.168.1.5' (scheme, port and path stripped). An Anycubic Cloud printer
    ("cloud:<id>", what agent_host_plan writes into a preset) stays as it is."""
    if clean(address).startswith(cloud.HOST_PREFIX):
        return clean(address)
    text = clean(address).split("://", 1)[-1].split("/", 1)[0]
    if text.startswith("["):
        return text[1:].split("]", 1)[0]
    return text.rsplit(":", 1)[0] if text.count(":") == 1 else text


def is_kobra(*values):
    """A printer preset for an Anycubic model Kobra Control reaches over the LAN (profiles.py)."""
    return profiles.is_anycubic_lan(*(clean(v) for v in values if v))


def model_of(view, fallback=""):
    """The printer's model name for OrcaSlicer: its profile's, else what it reports, else `fallback` (the preset's
    printer_model before the printer answers), else MODEL."""
    profile = profiles.get((view or {}).get("mode_id"))
    return profile["name"] if profile else (view or {}).get("model") or fallback or MODEL


def model_id_of(view, fallback=""):
    """OrcaSlicer's model_id for the printer's model (modelid.py): what the Device tab matches, never the name on 2.6."""
    return orca_model_id(model_of(view, fallback))


_model_ids = {}         # model name -> model_id, once a profile or OrcaSlicer's version settled it
_orca_app_version = ""  # orca.host.app_info()["version"], read once on the UI thread
_app_version_tried = False


def data_dir():
    """OrcaSlicer's data folder, from the installed package (<data>/orca_plugins/...); "" when unknown."""
    for path in (__file__, _storage_dir):
        base = peers.data_root(path)
        if base:
            return base
    return ""


def resources_dir():
    """OrcaSlicer's bundled resources, where it finds them from its own binary: <app>/Contents/Resources on macOS,
    <exe folder>/resources on Windows, <bin>/../resources elsewhere; "" when not found."""
    here = os.path.dirname(os.path.realpath(sys.executable or ""))
    for folder in (os.path.join(os.path.dirname(here), "Resources"), os.path.join(here, "resources"),
                   os.path.join(os.path.dirname(here), "resources")):
        if os.path.isdir(os.path.join(folder, "profiles")):
            return folder
    return ""


def model_profile_dirs():
    """Where the Anycubic machine profiles are: the vendor profiles OrcaSlicer loaded (<data>/system), the bundled ones."""
    data, res = data_dir(), resources_dir()
    dirs = (os.path.join(data, "system") if data else "", os.path.join(res, "profiles") if res else "")
    return [d for d in dirs if d and os.path.isdir(os.path.join(d, modelid.VENDOR))]


def model_profile_grants():
    """fs_read grants for the machine profiles model_id reads (already readable on 2.5.3: no prompt)."""
    return [os.path.join(d, modelid.profile_path(name)) for d in model_profile_dirs() for name in modelid.WITH_PROFILE]


def note_app_version():
    """UI thread only (app_info): OrcaSlicer's version, for a model with no readable profile."""
    global _orca_app_version, _app_version_tried
    if _app_version_tried or threading.current_thread() is not threading.main_thread():
        return
    _app_version_tried = True
    try:
        _orca_app_version = str((orca.host.app_info() or {}).get("version") or "")
    except Exception as e:   # no app_info on this OrcaSlicer
        log("OrcaSlicer version not read (%r)" % (e,))


def orca_model_id(name):
    """modelid.model_id for `name`, worked out once a profile or OrcaSlicer's version settles it; until then (a worker
    thread before the UI thread read the version) the name, as Kobra Control always sent."""
    if name in _model_ids:
        return _model_ids[name]
    note_app_version()
    from_profile = modelid.from_profiles(name, model_profile_dirs())
    found = modelid.model_id(name, (), _orca_app_version) if not from_profile else from_profile
    if from_profile or _orca_app_version:
        _model_ids[name] = found
        log("%s model id: %s (%s)" % (name, found, "profile" if from_profile else "version %s" % _orca_app_version))
    return found


def nozzle_diameter_of(value):
    """The first nozzle diameter (mm) of a preset's nozzle_diameter value ("0.4", "0.4,0.4", 0.4 or [0.4]); 0.0
    when it is missing or not a sane diameter."""
    if isinstance(value, (list, tuple)):
        value = value[0] if value else ""
    try:
        diameter = float(str(value if value is not None else "").strip().strip('"').split(",")[0])
    except ValueError:
        return 0.0
    return diameter if 0 < diameter < 5 else 0.0   # also rejects nan


def preset_printer():
    """UI thread: (printer_model, nozzle diameter) of the selected printer preset; ("", 0.0) when unreadable."""
    try:
        bundle = orca.host.preset_bundle()
        preset = bundle.current_printer_preset()
        model = clean(preset.config_value("printer_model")) or clean(bundle.full_config_value("printer_model"))
        nozzle = preset.config_value("nozzle_diameter")
        if nozzle in (None, ""):
            nozzle = bundle.full_config_value("nozzle_diameter")
        return model, nozzle_diameter_of(nozzle)
    except Exception as e:   # no preset bundle yet
        log("printer preset not readable (%s)" % e)
        return "", 0.0


def json_for_html(data):
    """JSON safe inside a <script> block: no literal <, > or & can end it or open a tag."""
    return json.dumps(data).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


# ---------------------------------------------------------------------- storage, settings, assets

def _storage():
    """The plugin's storage folder ("" when unknown). OrcaSlicer 2.5 answers plugin.storage() only inside a
    plugin callback, so the first answer is kept for the worker threads."""
    global _storage_dir
    if _storage_dir:
        return _storage_dir
    try:
        _storage_dir = orca.host.plugin.storage() or None
    except Exception as e:
        found = storage_from_package()   # register_capabilities: not kept, the first callback's answer is
        if found:
            return found
        log("no storage folder (%s)" % e)
    return _storage_dir or ""


def storage_from_package(path=None):
    """The storage folder OrcaSlicer gives this plugin, found from where the package is: for register_capabilities,
    which OrcaSlicer 2.5.3 runs with no plugin context ("plugin.storage() must be called from a plugin callback").
    PluginManager::get_storage_dir: <data>/orca_plugins/plugin_data/<key> for a local install (folder <data>/
    orca_plugins/<file name>, key: its stem), plugin_data/_subscribed/<user>/<key> for Orca Cloud's (folder
    orca_plugins/_subscribed/<user>/<key>); the wheel runs from <folder>/__whl_extracted__. "" when not found."""
    parts = os.path.abspath(path or __file__).split(os.sep)
    if "__whl_extracted__" not in parts:
        return ""
    root = parts[:parts.index("__whl_extracted__")]
    if "orca_plugins" not in root:
        return ""
    top = len(root) - 1 - root[::-1].index("orca_plugins")
    rel = root[top + 1:]
    if len(rel) == 3 and rel[0] == "_subscribed":
        key = rel
    elif len(rel) == 1:
        key = [os.path.splitext(rel[0])[0]]
    else:
        return ""
    # Not required to exist: OrcaSlicer makes it on the first storage() answer, after register_capabilities on a new
    # install. Nothing is written into it before the permissions are asked for.
    return os.sep.join(root[:top + 1] + ["plugin_data"] + key)


def _storage_or_raise():
    folder = _storage()
    if not folder:
        raise RuntimeError("no storage folder")
    return folder


def cert_dir():
    folder = _storage()
    return os.path.join(folder, TLS_DIR) if folder else ""


def get_store(cap=None):
    """The shared settings store: a file in the storage folder, else the capability's own config."""
    global _store
    with _store_lock:
        if _store is None:
            try:
                _store = settings.Store(os.path.join(_storage_or_raise(), "settings.json"))
            except Exception as e:
                log("settings: no storage folder (%s); using the plugin config" % e)
                if cap is None:
                    return settings.Store()
                _store = settings.Store(load=lambda: json.dumps(_cap_config(cap).get("kobra_settings") or {}),
                                        save=lambda text: cap.save_config(
                                            json.dumps({**_cap_config(cap), "kobra_settings": json.loads(text)})))
        return _store


def _cap_config(cap):
    try:
        data = json.loads(cap.get_config())
    except (ValueError, TypeError, AttributeError):   # AttributeError: orca.base in 2.5.3 has no get_config
        return {}
    return data if isinstance(data, dict) else {}


if __package__:   # the built wheel
    # Imported with the package, not on first use: OrcaSlicer imports the package outside the plugin's audit scope,
    # but a module first imported later (from get_icon) writes its bytecode cache inside it, and that write is an
    # audited "open" on a descriptor, with no path, shown to the user as a permission prompt without a target.
    from . import _assets  # noqa: E402


def _asset(name):
    """Packaged: the icon from _assets, the page from app.html next to the modules (pkgutil reads it from a folder
    or a zip alike). During development: from src/kobracontrol/ui."""
    if __package__:
        if name == "icon.png":
            return _assets.ICON_PNG
        data = pkgutil.get_data(__package__, name)
        if data is None:
            raise FileNotFoundError("%s is missing from the kobracontrol package" % name)
        return data.decode("utf-8")
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui", name)
    if name.endswith(".png"):
        with open(path, "rb") as f:
            return f.read()
    with open(path, encoding="utf-8") as f:
        return f.read()


def _host_language(ui=True):
    """OrcaSlicer's language. ui=False (a bridge thread): the one last read, the host is not asked."""
    global _host_lang
    if not ui:
        return _host_lang
    try:   # OrcaSlicer 2.5: app_info()["language"] (ORG-001); app_language only in pre-release builds
        lang = (orca.host.app_info() or {}).get("language")
    except Exception:
        lang = None
    if not (isinstance(lang, str) and lang):
        try:
            attr = orca.host.app_language
            lang = attr() if callable(attr) else attr
        except Exception:
            return None
    _host_lang = lang if isinstance(lang, str) and lang else None
    return _host_lang


def sync_language(ui=True):
    """The plugin's own texts (i18n.py) follow the page: the language chosen in Settings, else OrcaSlicer's. Called
    from plugin callbacks, where OrcaSlicer answers; while its language can't be read, the last one stays."""
    try:
        # "auto" with OrcaSlicer's language not read now: the one read last (none yet: English), never a choice the
        # user has just turned off
        choice, host = get_store().effective()["ui_language"], _host_language(ui) or _host_lang
        i18n.set_language(i18n.resolve(choice, host))
    except Exception as e:
        log("language not read (%s)" % e)


WEBVIEW_PAGE_LIMIT = 1_572_864   # bytes of UTF-8 HTML: WebView2 (Windows) takes at most 2 MiB of base64 and draws a bigger page blank


def page_html(language="auto", mode="app", data=None, ui=True, remote=False):
    """The Kobra Control tab ("app"), or the print dialog ("print", with its data). A print dialog page that would be
    too big for WebView2 leaves out the plate image. ui=False: served by the bridge (OrcaSlicer's Device tab)."""
    boot = {"version": VERSION, "lang": _host_language(ui),
            "pref": language if language in settings.UI_LANGUAGES else "auto", "mode": mode, "data": data}
    if remote:   # web access (webaccess.py): the page hides Settings and the printer switch
        boot["remote"], boot["role"] = True, webaccess.role()
    html = _asset("app.html").replace("__BOOT__", json_for_html(boot), 1)
    size = len(html.encode("utf-8"))
    if mode == "print" and size > WEBVIEW_PAGE_LIMIT and data.get("job", {}).get("thumbnail"):
        log("print setup page is %d bytes, over WebView2's %d; the plate image is left out" % (size, WEBVIEW_PAGE_LIMIT))
        return page_html(language, mode, {**data, "job": {**data["job"], "thumbnail": ""}})
    return html


# ---------------------------------------------------------------------- service and Spooler link

def note_agent():
    """Whether "Use printer agents instead of print hosts" is on, as far as a plugin can tell (OrcaSlicer.conf is
    not readable): OrcaSlicer created a KobraAgent this session, or orca.host.selected_printer() reports our agent.
    UI thread only (a host call); a host without that call, or one that fails, leaves the answer "not detected"."""
    global _agent_seen
    if not _agent_seen:
        try:
            selected = orca.host.selected_printer()
            agent = selected.get("agent") if hasattr(selected, "get") else getattr(selected, "agent", "")
            _agent_seen = clean(agent) == AGENT_ID
        except Exception:
            pass
    return _agent_seen


_service_options = {}   # extra Service keyword arguments (tests only: ports and fakes of a loopback printer)
_users = set()          # loaded capabilities that use the service: closed once none is left


def _use(name):
    with _service_lock:
        _users.add(name)


def _unuse(name):
    """`name` unloaded; the last one out closes the service (and the Spooler link with the page)."""
    global _service
    with _service_lock:
        _users.discard(name)
        svc = _service if not _users else None
        if svc is not None:
            _service = None
    if svc is not None:
        svc.close()


def set_raw_reports(svc, on):
    """Settings > Diagnostics "Add raw printer reports": kept only while on, forgotten when turned off. Turned on,
    each open connection adds what it read only once per session (CloudConnection.replay_raw_reports)."""
    was = svc.raw_reports.enabled
    svc.raw_reports.enabled = bool(on)
    if not on:
        svc.raw_reports.clear()
    elif not was:
        lock, conns = getattr(svc, "lock", None), getattr(svc, "connections", None)
        if conns is not None:
            if lock is not None:
                with lock:
                    snapshot = list(conns.values())
            else:
                snapshot = list(conns.values())
            for conn in snapshot:
                replay = getattr(conn, "replay_raw_reports", None)
                if callable(replay):
                    replay()


def service(publish=None):
    global _service
    with _service_lock:
        if _service is None:
            folder = _storage()
            _service = Service(publish or (lambda m: None), log, cert_dir=cert_dir(),
                               ledger_path=os.path.join(folder, LEDGER_FILE) if folder else None,
                               spools_path=os.path.join(folder, SPOOLS_FILE) if folder else None,
                               addresses_path=os.path.join(folder, ADDRESSES_FILE) if folder else None, granted=_granted,
                               holder_path=os.path.join(folder, HOLDER_FILE) if folder else None,
                               refused=_refused, **_service_options)
            _service.log_tail, _service.about = _log_tail, {"version": VERSION, "orca": _orca_version()}
            _service.on_cloud_printers = adopt_cloud_printers
        elif publish is not None:
            _service.publish = publish
        if not _service.diag_dir and _storage():
            _service.diag_dir = os.path.join(_storage(), diagnostics.FOLDER)
        set_raw_reports(_service, get_store().effective()["raw_reports"])
        _service.peers = _link
        if _link is not None:
            _link.presence.printers = _service.shared_printers
        if _service.cloud is None:
            sync_cloud(_service)
        return _service


# ---------------------------------------------------------------------- upload bridge (opt-in)

def bridge_key(renew=False, create=True):
    """The bridge's API key: kept in the storage folder (mode 0600), else for this session only. create=False only
    reads it ("" when there is none yet): the bridge's requests and Settings while the bridge is off."""
    global _bridge_key
    folder = _storage()
    if folder:
        if renew:
            return bridge.write_key(folder, bridge.new_key())
        return bridge.key_for(folder) if create else bridge.read_key(folder)
    if not create and not renew:
        return _bridge_key
    if renew or not _bridge_key:
        _bridge_key = bridge.new_key()
    return _bridge_key


def resolve_bridge_key(given):
    """Whose key `given` is (bridge.Bridge's resolve_key). Every key is compared, in constant time, whichever matches."""
    master = bridge_key(create=False)
    if not master:
        return "unavailable", None
    if not given:
        return "invalid", None
    given = given.encode()
    found = ("master" if hmac.compare_digest(given, master.encode()) else "invalid"), None
    for p in get_store().effective()["printers"]:
        if hmac.compare_digest(given, bridge.printer_key(master, p["id"]).encode()):
            found = "printer", {"id": p["id"], "name": p["name"]}
    return found


def saved_printer(printer_id):
    """The saved printer (Settings > Printers) with this id, else None."""
    return next((p for p in get_store().effective()["printers"] if p["id"] == printer_id), None)


def printer_by_api_key(key):
    """The saved printer whose own upload bridge key a printer preset holds, else None."""
    found = resolve_bridge_key(key)[1]
    return saved_printer(found["id"]) if found else None


def grant_from_worker(svc, host):
    """Worker thread: OrcaSlicer asks about a saved printer's address on the UI thread, unless it is allowed already."""
    if host not in _granted:
        on_main("grant-printer", lambda: grant_on_ui_thread(svc, host, user=True), None)


def _routed_host(svc, printer_id):
    """The bridge's thread: where the saved printer whose key the upload brought is reached; None for the bridge's own
    key. A printer removed meanwhile is refused: the file never goes to another one."""
    if printer_id is None:
        return None
    entry = saved_printer(printer_id)
    host = printer_host(entry, get_store().effective()) if entry is not None else ""
    if not host:
        raise bridge.Refused(403, tr("that printer is no longer in Settings > Printers"))
    grant_from_worker(svc, host)
    return host


def _bridge_upload(path, filename, plate_index, start, printer_id=None):
    """The bridge's thread: the file to the printer chosen in Kobra print setup, else the saved printer printer_id (the
    upload brought its key), else the one Kobra Control has selected (located now if the tab never was open)."""
    svc = service()
    if svc.target is None:   # never read the presets here: the UI thread does (preset_hints_from_worker)
        svc.set_target(_target(preset_hints_from_worker(svc)))
    if printer_id is None:
        try:
            svc.wait_located(CHECK_SECONDS)
        except Exception as e:
            raise bridge.Refused(503, str(e)) from None
    setup = take_setup(printsetup.read_setup(path))   # an Upload (no print) drops the choice too
    host = setup.get("host") if setup is not None else _routed_host(svc, printer_id)
    if setup is not None and setup.get("upload_only"):   # chosen while the printer printed: stored, never started
        return svc.bridge_upload(path, filename, plate_index, False, get_store().effective(), host=host)
    if setup is not None and start:   # Kobra print setup chose the slots: print with them now, no Start in the tab
        return _print_setup_job(svc, path, filename, setup)
    return svc.bridge_upload(path, filename, plate_index, start, get_store().effective(), host=host)


# ---------------------------------------------------------------------- Print and Send without printer agents
# OrcaSlicer's print-host mode (no "Use printer agents"): the printer preset uploads to the bridge as OctoPrint, and
# the "Kobra print setup" slicing pipeline step opens Kobra Control's print setup window before that upload. The choice
# stays here, under a one-time id written into the G-code (printsetup.setup_line); the bridge prints with it.

PIPELINE_NAME = "Kobra print setup"
SETUP_TTL = 15 * 60   # s a print setup choice waits for OrcaSlicer's upload
_setups = {}          # id -> the print setup choice (ask_print's answer + "weights", "at")
_setups_lock = threading.Lock()
SETUPS_DIR = "print_setups"   # in the storage folder: a choice made in another OrcaSlicer window, for this one's bridge
_SETUP_KEY = re.compile(r"[0-9a-f]{16}")


def keep_setup(choice):
    """The id a print setup choice is kept under until the bridge takes it (or SETUP_TTL passes). Also written to the
    storage folder: with two OrcaSlicer windows only one binds the bridge's port, and OrcaSlicer's upload from the
    other window reaches that one."""
    key = secrets.token_hex(8)
    now = time.time()
    with _setups_lock:
        for old in [k for k, v in _setups.items() if now - v["at"] > SETUP_TTL]:
            del _setups[old]
        _setups[key] = {**choice, "at": now}
    folder = _storage()
    if folder:
        _prune_setups(os.path.join(folder, SETUPS_DIR), now)
        try:
            os.makedirs(os.path.join(folder, SETUPS_DIR), exist_ok=True)
            data = {**{k: v for k, v in choice.items() if k != "remember"}, "at": now}
            with open(os.path.join(folder, SETUPS_DIR, key + ".json"), "w", encoding="utf-8") as f:
                json.dump(data, f)
        except (OSError, TypeError, ValueError) as e:   # this window's own bridge still has it in memory
            log("print setup not shared with other windows (%s)" % e)
    return key


def _prune_setups(folder, now):
    """Remove the choices nobody took (an upload cancelled, another window closed) once older than SETUP_TTL."""
    try:
        names = os.listdir(folder)
    except OSError:
        return
    for name in names:
        path = os.path.join(folder, name)
        try:
            if name.endswith(".json") and now - os.path.getmtime(path) > SETUP_TTL:
                os.remove(path)
        except OSError:
            pass


def _setup_from_file(key):
    """The choice another window kept (keep_setup), once, and removed; None when there is none or it is old."""
    folder = _storage()
    if not folder:
        return None
    path = os.path.join(folder, SETUPS_DIR, key + ".json")
    try:
        with open(path, encoding="utf-8") as f:
            setup = json.load(f)
    except (OSError, ValueError):
        return None
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    at = setup.get("at") if isinstance(setup, dict) else None
    if not isinstance(at, (int, float)) or isinstance(at, bool) or time.time() - at > SETUP_TTL:
        return None
    args = setup.get("remember_args")
    weights = setup.get("weights") or {}
    return {**setup, "at": at, "weights": {int(k): v for k, v in weights.items() if str(k).isdigit()},
            "remember": (lambda: remember_choice(*args)) if isinstance(args, list) and len(args) == 3 else (lambda: None)}


def take_setup(marker):
    """The choice a G-code's marker names, once: None for no marker, an unknown or an old one. Kept in this
    process, else by another OrcaSlicer window in the storage folder."""
    key = marker.get("id") if isinstance(marker, dict) else None
    if not isinstance(key, str) or not _SETUP_KEY.fullmatch(key):
        return None
    with _setups_lock:
        setup = _setups.pop(key, None)
    if setup is None:
        setup = _setup_from_file(key)
    else:   # taken here: the copy for other windows goes too
        try:
            os.remove(os.path.join(_storage(), SETUPS_DIR, key + ".json"))
        except OSError:
            pass
    return setup if setup is not None and time.time() - setup["at"] <= SETUP_TTL else None


def _print_setup_job(svc, path, filename, setup):
    """The bridge's thread: print the upload with the print setup's slots and options (the idle and material checks
    again, the start, the Spoolman booking). Returns OrcaSlicer's answer. The task name edited in the window names the
    print; else OrcaSlicer's upload name (review r5)."""
    sliced = setup.get("sliced_name")   # none in a choice an older version kept: not known as edited
    edited = setup["name"] if sliced is not None and setup["name"] != printsetup.task_name(sliced, sliced) else ""
    try:
        name = svc.print_job(setup["host"], path, 1, edited or filename or setup["name"], setup["trays"], setup["filaments"],
                             setup["task"], auto_feed=setup["auto_feed"], weights=setup["weights"],
                             notice=lambda text: svc._notice(text))
    except kobra.KobraError as e:
        raise bridge.Refused(502, str(e)) from None
    try:
        setup["remember"]()
    except Exception as e:   # the print runs; only the remembered options are lost
        log("print setup: options not remembered (%s)" % e)
    return {"name": name}


def is_bridge_host(print_host):
    """A preset's print_host is the bridge: 127.0.0.1 (or localhost) on the bridge's port."""
    text = clean(print_host).split("://", 1)[-1].split("/", 1)[0].lower()
    port = get_store().effective()["bridge_port"]
    return text in ("%s:%d" % (bridge.HOST, port), "localhost:%d" % port)


def _cancel_check(ctx):
    """ctx.cancelled as a function that never raises (an attribute or a method, depending on OrcaSlicer)."""
    def cancelled():   # read each time: an attribute changes after this check is made
        try:
            flag = getattr(ctx, "cancelled", None) or getattr(ctx, "canceled", None)
            return bool(flag() if callable(flag) else flag)
        except Exception:
            return False
    return cancelled


def _preset_printer(ctx):
    """The saved printer whose key the sliced printer preset holds, else None."""
    try:
        return printer_by_api_key(clean(ctx.config_value("printhost_apikey")))
    except Exception as e:   # not readable here: the printer in use, as without a printer's own key
        log("print setup: the preset's API key was not read (%s)" % type(e).__name__)
        return None


def print_setup(ctx):
    """The slicing thread, after post-processing: Kobra Control's print setup for a print going to the bridge. Writes
    the choice's id into the G-code and returns the line OrcaSlicer shows; None when this print is not ours (Export,
    another print host). Raises printsetup.Cancelled when the user cancels."""
    if clean(getattr(ctx, "host", "")) in ("", "File") or not is_bridge_host(ctx.config_value("print_host")) \
            or clean(ctx.config_value("printer_agent")) == AGENT_ID:   # the agent's Print opens the window itself
        return None
    sync_language()
    svc, cfg = service(), get_store().effective()
    if svc.target is None:
        svc.set_target(_target(preset_hints_from_worker(svc)))
    routed = _preset_printer(ctx)
    host = printer_host(routed, cfg) if routed else ""
    if host:
        grant_from_worker(svc, host)
    else:
        routed, host = None, svc.wait_located(CHECK_SECONDS).host
    path = ctx.gcode_path
    plate = printsetup.gcode_summary(path)
    trays = [-1] * (max(plate["filaments"], default=-1) + 1)
    name = re.sub(r"(\.(gcode|3mf))+$", "", os.path.basename(clean(getattr(ctx, "output_name", "")) or path), flags=re.I)
    task = {k: bool(cfg[k]) for k in printsetup.OPTIONS}
    if cfg["print_dialog"]:   # while the printer prints, the window offers Upload only (OrcaSlicer's upload, no print)
        choice = ask_print(name, 1, plate, host, trays, [], task, _cancel_check(ctx), upload_only=True,
                           printer_id=routed["id"] if routed else None)
    else:   # the loaded slots in order (the no-mapping print), still checked again before the start
        choice = {"host": host, "trays": trays, "filaments": [], "task": task, "auto_feed": None, "name": name,
                  "remember": lambda: None}
    warn(svc.check_gcode(path))
    weights = {i: f["grams"] for i, f in plate["filaments"].items()}
    if choice.pop("book_purge", False):   # only this print, only the extra grams measured in the sliced file
        for row in plate["kobra_x"]["purge"]:
            weights[row["tool"]] += row["grams"]
    key = keep_setup({**choice, "sliced_name": name, "weights": weights})
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        f.write("\n" + printsetup.setup_line({"id": key}))
    if choice.get("upload_only"):
        return tr(UPLOAD_ONLY_DONE)
    return tr("Kobra print setup done: the print starts once OrcaSlicer has uploaded it.")


UPLOAD_ONLY_DONE = lazy("Kobra print setup: the file is stored on the printer and not printed. Start it from Files in "
                        "Kobra Control when the current print ends.")


class KobraPrintSetup(orca.slicing.SlicingPipelineCapabilityBase):
    """Process > Others > Slicing Pipeline Plugin > "Kobra print setup" (Automagic adds it)."""

    def get_name(self):
        return PIPELINE_NAME

    def get_default_config(self):
        return {}

    def execute(self, ctx):
        if ctx.step != orca.slicing.Step.psGCodePostProcess:
            return orca.ExecutionResult.skipped()
        try:
            text = print_setup(ctx)
        except printsetup.Cancelled:
            return orca.ExecutionResult.failure(orca.PluginResult.FatalError, tr("Kobra print setup: cancelled, nothing was sent."))
        except Exception as e:
            log("print setup failed: %r" % e)
            return orca.ExecutionResult.failure(orca.PluginResult.FatalError, tr("Kobra print setup: %s") % e)
        return orca.ExecutionResult.skipped() if text is None else orca.ExecutionResult.success(text)


# Automagic: a Kobra printer preset with no print host (or the bridge's) is pointed at the bridge, and its process preset
# runs Kobra print setup. Both stay unsaved, like a hand edit; a preset with another host or agent is left alone.
BRIDGE_PRESET_SET = lazy("Kobra Control set the printer preset %s to send through Kobra Control, so OrcaSlicer's Print "
                         "and Send open Kobra print setup. Save the preset to keep it.")
PIPELINE_ADDED = lazy("Kobra print setup added to the process preset %s. Save the preset to keep it.")
_bridge_done = set()     # printer presets bridge_plan filled (or tried) this session
_pipeline_done = set()   # process presets the same


def bridge_plan():
    """UI thread: (printer (preset name, {key: value}) or None, process (preset name, slicing_pipeline_plugin) or None)
    for the selected Kobra printer preset, else None. Turns the bridge on (binding needs the UI thread) when the
    preset is, or is about to be, sent to it. Once per preset per session."""
    bundle = orca.host.preset_bundle()
    preset = bundle.current_printer_preset()
    value = lambda key: clean(preset.config_value(key)) or clean(bundle.full_config_value(key))   # noqa: E731
    if not is_kobra(preset.config_value("printer_model"), preset.name, preset.config_value("inherits")):
        return None
    bridged = is_bridge_host(value("print_host"))
    if value("printer_agent") and not bridged:
        return None   # a printer agent of its own (kobracontrol, Kobralink's moonraker): not ours to change
    if value("print_host") and not bridged:
        return None   # another print host (Kobralink's, say): not ours to change
    store, printer = get_store(), None
    if bridged and not store.effective()["bridge_enabled"]:
        _bridge_done.add(preset.name)
        sync_bridge()
        return None   # bridge turned off in Settings: stop it if needed and leave the preset and Printer Agent alone
    if preset.name not in _bridge_done:   # once per preset per session: a bridge turned off in Settings stays off
        _bridge_done.add(preset.name)
        if not store.effective()["bridge_enabled"] and not bridged:   # a preset already on the bridge: the user's
            store.update({"bridge_enabled": True})                    # switch decides (it may have been turned off)
        sync_bridge()
        # The Printer Agent is cleared: OrcaSlicer runs the preset's agent with printer agents off too
        # (GUI_App::switch_printer_agent), and a Moonraker one polls the print host, this bridge, without a key.
        own = value("printhost_apikey") if bridged else ""   # a saved printer's own key stays: it names the printer
        want = {"host_type": "octoprint", "print_host": "%s:%d" % (bridge.HOST, store.effective()["bridge_port"]),
                "printhost_apikey": own if printer_by_api_key(own) else bridge_key(), "printer_agent": ""}
        changes = {k: v for k, v in want.items() if value(k) != v}
        printer = (preset.name, changes) if changes else None
    process = bundle.current_process_preset().name
    pipeline = settings.with_pipeline(bundle.full_config_value("slicing_pipeline_plugin"), PIPELINE_NAME)
    steps = (process, pipeline) if pipeline is not None and process not in _pipeline_done else None
    _pipeline_done.add(process)
    return (printer, steps) if printer or steps else None


def apply_bridge_plan(plan):
    """Plugin thread (begin_update blocks until the UI thread applied it): write a bridge_plan, unsaved, and say so."""
    printer, steps = plan
    notes = []
    if printer:
        name, values = printer
        try:
            tx = orca.host.preset.printer.begin_update("")
            if tx.target_name != name:   # another preset was selected meanwhile: leave it alone
                _bridge_done.discard(name)
            else:
                for k, v in values.items():
                    tx.set(k, v)
                tx.commit()
                notes.append(tr(BRIDGE_PRESET_SET) % name)
        except Exception as e:
            _bridge_done.discard(name)
            log("printer preset not pointed at the bridge: %r" % e)
    if steps:
        try:
            tx = orca.host.preset.process.begin_update("")
            if getattr(tx, "target_name", steps[0]) != steps[0]:   # another process preset meanwhile: not its list
                _pipeline_done.discard(steps[0])
            else:
                tx.set("slicing_pipeline_plugin", steps[1])
                tx.commit()
                notes.append(tr(PIPELINE_ADDED) % steps[0])
        except Exception as e:
            _pipeline_done.discard(steps[0])
            log("Kobra print setup not added: %r" % e)
    for text in notes:
        log(text)
        try:
            ui = orca.host.ui
            ui.push_notification(ui.NotificationLevel.RegularNotificationLevel, "Kobra Control: " + text)
        except Exception as e:
            log("notification failed: %r" % e)


def automagic():
    """UI thread (the tab's hello, a printer or process preset selected): bridge_plan, written on a plugin thread."""
    try:
        plan = bridge_plan()
    except Exception as e:   # no preset bundle yet
        log("print host setup not checked: %r" % e)
        return
    if plan:
        threading.Thread(target=apply_bridge_plan, args=(plan,), name="kobracontrol-presets", daemon=True).start()


# ---------------------------------------------------------------------- project filament sync

def read_on_ui(fn):
    """fn() on OrcaSlicer's UI thread from a worker (a script): through queue_on_main when OrcaSlicer gave one (a
    printer agent exists), else here, as u1control does (after start-up the presets are loaded)."""
    if _queue_on_main is None:
        return fn()
    box = on_main("sync-reads", lambda: {"value": fn()}, None)
    if box is None:
        raise kobra.KobraError(tr("OrcaSlicer did not answer in time; try again"))
    return box["value"]


def sync_reads():
    """UI thread: what a project sync needs from OrcaSlicer: the Spooler presets and printer label, user presets,
    the slot selector's names and the project's filaments (slot 1 first)."""
    presets, label = filament_catalog()
    bundle = orca.host.preset_bundle()
    collection = bundle.filaments
    available = [p.name for p in (collection.preset(i) for i in range(collection.size())) if getattr(p, "is_compatible", True)]
    colours = spooler_bridge.as_list(bundle.full_config_value("filament_colour"))
    project = [{"preset": n, "colour": colours[i] if i < len(colours) else ""}
               for i, n in enumerate(bundle.current_filament_preset_names())]
    return {"presets": presets, "label": label, "users": _user_presets_safe(), "own": _own_ofd_presets(),
            "available": available, "project": project,
            "virtual": printsetup.virtual_slots(clean(bundle.full_config_value("filament_is_mixed")))}


def plan_physical(printer, project, available, virtual):
    """projectsync.plan over the project's physical slots only: a virtual (mixed) slot is no printer slot's, so its preset
    and colour stay. Steps use the project's slot numbers. filament_add (Sidebar::add_custom_filament) puts a new physical
    slot right after the last physical one and moves the mixed ones, kept last, to the end: so the slots to add are P+1.. (P
    physical now) and `count` is P, never past a slot that was not added. Mixed slots not last would be moved with the
    physical ones after them: nothing is added then, `short` is how many loaded slots have no project slot."""
    virtual = {v for v in virtual if 0 <= v < len(project)}
    own = [n for n in range(1, len(project) + 1) if n - 1 not in virtual]
    planned = projectsync.plan(printer, [project[n - 1] for n in own], available)
    tail = sorted(virtual) == list(range(len(own), len(project)))
    steps = [{**s, "slot": own[s["slot"] - 1] if s["slot"] <= len(own) else s["slot"]}
             for s in planned["steps"] if tail or s["slot"] <= len(own)]
    if tail:
        return {**planned, "steps": steps, "count": len(own)}
    return {"steps": steps, "count": len(project), "add": 0, "short": planned["add"]}


def apply_physical(planned, orca_module, log=print):
    """projectsync.apply, with the loaded slots plan_physical left without a project slot reported as one to add."""
    done, problems = projectsync.apply(planned, orca_module, log=log)
    if planned.get("short"):
        problems.append(["add_slots", planned["short"]])
    return done, problems


def sync_to_project(svc, reads):
    """Worker thread: the printer's loaded slots (every ACE and the spool holder, empty ones skipped, in the order of
    the no-mapping print) into the project's filaments, through projectsync. Returns projectsync.summary()."""
    storage = _storage()
    profiles_ = spooler_bridge.read_json(spooler_bridge.data_dir(storage), spooler_bridge.PROFILES_FILE) or {}
    paths, _ = spooler_bridge.match_paths(storage)
    ctx = spooler_bridge.match_context(reads["presets"], reads["label"], reads["users"], profiles_,
                                       spooler_bridge.load_stores(paths), _match_file_ids, log, reads["own"])
    with svc.lock:
        host = svc.target.host if svc.target else ""
        spools, bindings = {sp["id"]: sp for sp in svc.spools}, dict(svc.bindings)
    view = svc.view_for(host) if host else None
    if not view or not view.get("connected"):
        raise kobra.KobraError(tr("the printer is not connected"))
    data = status_data(view, bindings=bindings)[0]
    loaded, _ = ace.select_loaded_slots_for_print(data["slots"], data["mode"])
    printer = []
    for slot in loaded:
        spool = spools.get(slot.get("spool_id"))
        held = as_loaded(slot, spool)
        printer.append({"type": held["type"], "colour": spooler_bridge._slot_colour(held), "loaded": True,
                        "preset": spooler_bridge.slot_match(ctx, held, spool)["name"]})
    planned = plan_physical(printer, reads["project"], reads["available"], reads.get("virtual", ()))
    done, problems = apply_physical(planned, orca, log=log)
    return projectsync.summary(done, problems, i18n.language())


def notify_sync(result):
    try:
        ui = orca.host.ui
        level = ui.NotificationLevel.RegularNotificationLevel if result["severity"] != "error" else \
            getattr(ui.NotificationLevel, "WarningNotificationLevel", ui.NotificationLevel.RegularNotificationLevel)
        ui.push_notification(level, "Kobra Control: " + result["text"])
    except Exception as e:
        log("notification failed: %r" % e)


class SyncSlotsToProject(orca.script.ScriptPluginCapabilityBase):
    """Plugins > Run: the printer's slots into the project's filaments (the tab's Sync to project)."""

    def get_name(self):
        return "Sync Kobra slots to project filaments"

    def execute(self):
        sync_language()
        try:
            svc = service()
            if svc.target is None:
                svc.set_target(_target(preset_hints_from_worker(svc)))
            svc.ready(svc.wait_located(CHECK_SECONDS).host)
            result = sync_to_project(svc, read_on_ui(sync_reads))
        except Exception as e:
            return orca.ExecutionResult.skipped(tr("Couldn't reach the printer: %s") % e)
        if result["severity"] == "error":
            return orca.ExecutionResult.skipped(result["text"])
        return orca.ExecutionResult.success(result["text"])


def sync_bridge(on_change=None):
    """Start, restart or stop the bridge as Settings say. Binds on the caller's thread: OrcaSlicer asks for the
    127.0.0.1 network permission there when it was not granted at load. Never waits: when the previous bridge on
    the port is still stopping, a worker waits for it and binds again, then calls on_change() (the page's config)."""
    with _bridge_lock:
        _sync_bridge(on_change)


def _sync_bridge(on_change):
    global _bridge, _bridge_error
    cfg = get_store().effective()
    want, folder = cfg["bridge_enabled"], _storage()   # an upload is written to the storage folder first
    if _bridge is not None and (not want or _bridge.port != cfg["bridge_port"]):
        stop_bridge()
    _bridge_error = ""
    if want and _bridge is None and not folder:
        _bridge_error = tr("no storage folder for the uploads")
    elif want and _bridge is None:
        try:
            bridge_key()   # made once here; requests only read it
        except OSError as e:
            _bridge_error = tr("the API key could not be saved (%s)") % (e.strerror or e)
            log("upload bridge not started: %s" % _bridge_error)
            return
        try:
            _bridge = _make_bridge(cfg["bridge_port"], folder)
        except OSError as e:
            stopping = _stopping
            if stopping is not None and stopping.is_alive() and stopping.port == cfg["bridge_port"]:   # off and on quickly
                _bridge_error = tr("waiting for the previous bridge to close")
                threading.Thread(target=_retry_bridge, args=(stopping, cfg["bridge_port"], folder, on_change),
                                 name="kobracontrol-bridge-retry", daemon=True).start()
            else:
                _bridge_error = tr("port %d could not be opened (%s)") % (cfg["bridge_port"], e.strerror or e)
                log("upload bridge not started: %s" % _bridge_error)


_stopping = None   # the thread stopping the previous bridge, while it runs


def _make_bridge(port, folder):
    return bridge.Bridge(port, lambda: bridge_key(create=False), _bridge_upload, folder, log,
                         page=device_page, on_message=device_message, resolve_key=resolve_bridge_key).start()


# ---------------------------------------------------------------------- the page in OrcaSlicer's Device tab

class TabOnly(Exception):
    """A page message that needs OrcaSlicer's UI thread, sent by the page in the Device tab while OrcaSlicer gave no
    way there (printer agents off)."""

    def __init__(self):
        super().__init__(tr("This works in the Kobra Control tab."))


# Settings the page in the Device tab can't change: the bridge it goes through itself, and the program the camera runs
# (the bridge's key, which the page uses, is in the printer preset; it should not reach more than the dashboard), the
# camera stream URL (OrcaSlicer asks about its host on the UI thread, which only the tab's messages run on), and the
# G-code console, which sends typed G-code.
BROWSER_LOCKED = ("bridge_enabled", "bridge_port", "ffmpeg_path", "camera_url", "console_enabled", "web_enabled", "web_bind",
                  "web_port", "web_hosts")
_device_html = {}   # (language, OrcaSlicer's language) -> the page: built once, not on every GET


def device_page():
    """Bridge thread: the Kobra Control page for OrcaSlicer's Device tab (GET / on the bridge)."""
    key = (get_store().effective()["ui_language"], _host_lang)
    html = _device_html.get(key)
    if html is None:
        _device_html.clear()
        html = _device_html[key] = page_html(key[0], ui=False)
    return html


def page_name(browser, data=None):
    """The service lease of a page: the Kobra Control tab, the page in the Device tab, or web access pages; with the
    message (data), each web access page its own (its page session, KBR-003)."""
    if browser == "web":
        return "web:" + str(data.get("page_session") or "") if isinstance(data, dict) else "web"
    return "device" if browser else "tab"


def device_message(data):
    """Bridge thread: a message of the page in the Device tab, handled as the tab's own (KobraControlPage.handle)."""
    cap = _page_cap
    if cap is not None:
        cap.handle(data, browser=True)
    elif isinstance(data, dict) and data.get("id") is not None:   # unloading: the page is not left waiting
        to_pages({"type": "reply", "id": data["id"], "error": str(TabOnly())})


NO_KEYS = {"key": "", "printer_keys": []}   # the bridge's state as the page in the Device tab gets it


def to_pages(message, tab=None):
    """A message for the pages: a reply to the page in the Device tab reaches only that page; anything else goes to it
    and to the tab (tab: its post_message)."""
    web = _web
    if web is not None and web.push(message):   # a reply to a web access page (webaccess.outbound filters the rest)
        return
    running = _bridge
    pages = running.pages if running is not None else None
    bridge_ = message.get("bridge") if message.get("type") == "config" else None
    out = {**message, "bridge": {**bridge_, **NO_KEYS}} if isinstance(bridge_, dict) else message   # never a key there
    out = browser_config(out)
    if pages is not None and pages.channel.push(out):
        return
    rid = message.get("id") if message.get("type") == "reply" else None
    if isinstance(rid, str) and rid.startswith((pagehost.REPLY_PREFIX, webaccess.REPLY_PREFIX)):   # its server stopped
        return
    if tab is not None:
        tab(message)


def ui_call(browser, key, fn):
    """fn() where OrcaSlicer's UI thread is: here for the tab; for the page in the Device tab through queue_on_main
    when OrcaSlicer gave it (printer agents on), else TabOnly."""
    if not browser:
        return fn()
    box = on_main(key, lambda: {"value": fn()}, None)
    if box is None:
        raise TabOnly()
    return box["value"]


def _retry_bridge(stopping, port, folder, on_change):
    """Worker: wait for the old bridge to let go of the port, bind once more if Settings still want this one."""
    global _bridge, _bridge_error
    stopping.join(STOP_WAIT)
    with _bridge_lock:   # Settings turned off meanwhile wait for this bind, then stop what it made
        cfg = get_store().effective()
        if _bridge is None and cfg["bridge_enabled"] and cfg["bridge_port"] == port:
            try:
                _bridge, _bridge_error = _make_bridge(port, folder), ""
            except OSError as e:
                _bridge_error = tr("port %d could not be opened (%s)") % (port, e.strerror or e)
                log("upload bridge not started: %s" % _bridge_error)
    if on_change is not None:
        try:
            on_change()
        except Exception as e:
            log("bridge state not shown: %r" % e)


def stop_bridge():
    with _bridge_lock:
        _stop_bridge()


def _stop_bridge():
    global _bridge, _stopping
    running, _bridge = _bridge, None
    if running is not None:   # shutdown waits for a request in progress: never on the UI thread
        _stopping = threading.Thread(target=running.stop, name="kobracontrol-bridge-stop", daemon=True)
        _stopping.port = running.port
        _stopping.start()


def bridge_state():
    cfg, running = get_store().effective(), _bridge   # one read: stop_bridge() may clear it meanwhile
    key = bridge_key(create=cfg["bridge_enabled"])
    return {"enabled": cfg["bridge_enabled"], "running": running is not None, "port": running.port if running else cfg["bridge_port"],
            "host": bridge.HOST, "key": key, "error": _bridge_error,
            "printer_keys": [{"id": p["id"], "name": p["name"], "key": bridge.printer_key(key, p["id"])}
                             for p in cfg["printers"]] if key else []}


# ---------------------------------------------------------------------- web access (webaccess.py)

_web = None          # the running web access server (webaccess.WebAccess), None while off
_web_error = ""      # why it is not running although on (shown in Settings)
_web_lock = threading.RLock()
_web_html = {}       # (language, OrcaSlicer's language) -> the page with the remote flag
NOT_REMOTE = lazy("This is not available in a web browser; use Kobra Control in OrcaSlicer.")


def sync_web():
    """Start, restart or stop web access as Settings say. Binds on the caller's thread: the tab's load, hello and Save
    run on the UI thread, where OrcaSlicer asks about the address (socket.bind is audited) when it was not granted at
    load. A stop is quick (the long polls are told to answer), so it runs here too."""
    global _web, _web_error
    with _web_lock:
        cfg, folder = get_store().effective(), _storage()
        running, want = _web, cfg["web_enabled"]
        if running is not None and (not want or (running.bind, running.port) != (cfg["web_bind"], cfg["web_port"])):
            _web = None
            running.stop()
        _web_error = ""
        if not want or _web is not None:
            return
        if not folder:
            _web_error = tr("no storage folder for the access token")
            return
        try:
            _web = webaccess.WebAccess(cfg["web_bind"], cfg["web_port"], folder, web_page, web_message, web_refused,
                                       hosts=lambda: get_store().effective()["web_hosts"], log=log).start()
        except OSError as e:   # the port is taken, the address is not this computer's, or OrcaSlicer said no
            _web_error = tr("port %d could not be opened (%s)") % (cfg["web_port"], e.strerror or e)
            log("web access not started: %s" % _web_error)


def stop_web():
    global _web
    with _web_lock:
        running, _web = _web, None
        if running is not None:
            running.stop()


def web_state():
    """Settings > Web access: never the token, only whether there is one."""
    cfg, running, folder = get_store().effective(), _web, _storage()
    return {"enabled": cfg["web_enabled"], "running": running is not None, "bind": cfg["web_bind"],
            "port": running.port if running else cfg["web_port"], "error": _web_error,
            "has_token": bool(folder) and webaccess.has_token(folder)}


def new_web_token():
    """A new access token (its digest saved), every browser signed out; the token itself is returned once."""
    folder = _storage()
    if not folder:
        raise ValueError(tr("no storage folder for the access token"))
    token = webaccess.new_token(folder)
    running = _web
    if running is not None:
        running.sign_out()
    log("web access: a new access token was made")
    return token


def web_page():
    """Web access thread: the Kobra Control page with the remote flag (no Settings, no printer switch)."""
    key = (get_store().effective()["ui_language"], _host_lang)
    html = _web_html.get(key)
    if html is None:
        _web_html.clear()
        html = _web_html[key] = page_html(key[0], ui=False, remote=True)
    return html


def web_message(data):
    """Web access thread: a remote page's message that webaccess.allowed() passed, handled as the Device tab's."""
    cap = _page_cap
    if cap is not None:
        cap.handle(data, browser="web")
    elif isinstance(data, dict) and data.get("id") is not None:
        to_pages({"type": "reply", "id": data["id"], "error": str(TabOnly())})


def web_refused(data):
    """A remote page's message outside its role: answered, never run."""
    if isinstance(data, dict) and data.get("id") is not None:
        to_pages({"type": "reply", "id": data["id"], "error": tr(NOT_REMOTE)})


def start_link():
    global _link
    with _service_lock:
        if _link is not None:
            return _link
        root = peers.data_root(_storage())
        if not root:
            log("no OrcaSlicer data folder found; Spooler's stock can't be shown here")
            return None
        _link = peers.SpoolerLink(root, VERSION, log)
        _link.presence.locations = presence_locations
        _link.presence.mesh = _mesh
        _link.presence.on_beat = _mesh_beat
        _link.presence.start()
        if _service is not None:
            _service.peers = _link
            _link.presence.printers = _service.shared_printers
        return _link


def stop_link():
    global _link
    with _service_lock:
        link, _link = _link, None
        if _service is not None:
            _service.peers = None
    if link is not None:
        link.presence.stop()


def spooler_state(ui=True):
    """ui=False (a bridge thread): as last read on the UI thread; the presets are not read."""
    global _last_spooler
    if not ui and _last_spooler is not None:
        return dict(_last_spooler)
    if not ui:
        return {**spooler_bridge.detect([], [], False), "url": spooler_bridge.URL}
    _last_spooler = _spooler_state()
    return dict(_last_spooler)


def _spooler_state():
    try:
        ids = list(orca.host.preset.bundles.list_ids())
    except Exception:
        ids = []
    try:
        collection = orca.host.preset_bundle().filaments
        meta = [{"name": collection.preset(i).name, "bundle_id": getattr(collection.preset(i), "bundle_id", "") or ""}
                for i in range(collection.size())]
    except Exception:
        meta = []
    try:
        has_file = os.path.exists(os.path.join(spooler_bridge.data_dir(_storage_or_raise()), spooler_bridge.SETTINGS_FILE))
    except Exception:
        has_file = False
    return {**spooler_bridge.detect(ids, meta, has_file), "url": spooler_bridge.URL}


def _connected_model():
    """The connected Kobra's model name ("Anycubic Kobra X"), "" before it answers. UI thread, no I/O."""
    svc = _service
    if svc is None:
        return ""
    with svc.lock:
        host = svc.target.host if svc.target else ""
    view = svc.view_for(host) if host else None
    profile = profiles.get((view or {}).get("mode_id"))
    return profile["name"] if profile else ((view or {}).get("model") or "")


def filament_catalog():
    """(Spooler presets, printer label) for the Device tab's tray ids and the slot cards; UI thread, no I/O.
    The label is the connected Kobra's model, else the selected printer's. OrcaSlicer's selected printer may be
    another one (a U1 while the Kobra Control tab is open), so its is_compatible is trusted only when it is the same
    model, else (or on a host without it) a preset must be made for the label's printer (spooler_bridge.made_for). As
    spooler_bridge.tray_filament_id meta."""
    bundle = orca.host.preset_bundle()
    printer = bundle.current_printer_preset()
    selected = clean(printer.config_value("printer_model")) or printer.name
    label = _connected_model() or selected
    trust = profiles.key(label) == profiles.key(selected)
    collection = bundle.filaments
    presets = []
    for i in range(collection.size()):
        preset = collection.preset(i)
        if (getattr(preset, "bundle_id", "") or "") != spooler_bridge.BUNDLE_ID:
            continue
        if trust and hasattr(preset, "is_compatible"):
            usable = preset.is_compatible
        else:
            usable = spooler_bridge.made_for(preset.name, preset.config_value("compatible_printers"), label)
        if not usable:
            continue
        first = lambda key: (spooler_bridge.as_list(preset.config_value(key)) or [""])[0]   # noqa: E731
        presets.append({"name": preset.name, "bundle_id": spooler_bridge.BUNDLE_ID, "vendor": first("filament_vendor"),
                        "colour": first("default_filament_colour") or first("filament_colour"), "type": first("filament_type")})
    return presets, label


def _own_ofd_presets():
    """UI thread, no I/O: the presets an earlier version installed into Kobra Control's own Open Filament Database
    bundle, compatible with the selected printer, as {"name", "file"} (their filament_id is read from the file later),
    so a slot remembered on one keeps reporting it; [] when they can't be read. Nothing installs into it any more."""
    try:
        collection = orca.host.preset_bundle().filaments
        return [{"name": p.name, "file": p.file or ""} for p in (collection.preset(i) for i in range(collection.size()))
                if (getattr(p, "bundle_id", "") or "") == spooler_bridge.OFD_BUNDLE and getattr(p, "is_compatible", COMPATIBLE_DEFAULT)]
    except Exception as e:
        log("own OFD presets not readable (%r)" % e)
        return []


def user_presets():
    """The user's own filament presets, for a spool's orca_filament_preset (spooler_bridge.find_user_preset); UI
    thread, no I/O. Not system or default presets, and not a plugin bundle's (named "_local/...")."""
    collection = orca.host.preset_bundle().filaments
    out = []
    for i in range(collection.size()):
        preset = collection.preset(i)
        if preset.is_user() and not preset.name.startswith("_local/"):
            out.append({"name": preset.name, "compatible": bool(getattr(preset, "is_compatible", COMPATIBLE_DEFAULT)), "file": preset.file or "",
                        "inherits": clean(preset.config_value("inherits"))})
    return out


def _user_presets_safe():
    """user_presets(), or [] when they can't be read (logged once a session): the rest of the catalog still works."""
    global _user_presets_failed
    try:
        return user_presets()
    except Exception as e:
        if not _user_presets_failed:
            _user_presets_failed = True
            log("own filament presets not readable (%s); orca_filament_preset is ignored" % e)
        return []


def certificate_state():
    try:   # as connection.tls_from: a saved pair counts only when it loads
        certs.context(*certs.paths(cert_dir()))
        return {"found": True, "source": "saved"}
    except certs.CertError:
        if certs.bundled():
            return {"found": True, "source": "bundled"}
        return {"found": False}


def preset_hints():
    """(address, preset name, printer agent) of the selected printer preset, or ("", name, agent) when it is not a
    Kobra X: its print_host stripped of scheme, port and path. The address is only a hint (locate.py): a preset
    made for another agent (Kobralink's Moonraker bridge, say) often points to that bridge, not the printer."""
    bundle = orca.host.preset_bundle()
    preset = bundle.current_printer_preset()
    agent = clean(preset.config_value("printer_agent")) or clean(bundle.full_config_value("printer_agent"))
    if agent != AGENT_ID and not is_kobra(preset.config_value("printer_model"), preset.name,
                                            preset.config_value("inherits")):
        return "", preset.name, agent
    host = host_of(preset.config_value("print_host")) or host_of(bundle.full_config_value("print_host"))
    return ("" if cloud.printer_id(host) else host), preset.name, agent   # a cloud printer is no LAN address hint


def preset_setup():
    """How the selected printer preset reaches the printer, for the page's setup hints: {"kobra": a Kobra X preset,
    "agent": its printer agent, "host_type": its print host type (OctoPrint, PrusaLink...), "host": its print host's
    address}. A Kobra X has no OctoPrint server: Print and Send work through the kobracontrol printer agent only."""
    bundle = orca.host.preset_bundle()
    preset = bundle.current_printer_preset()

    def value(key):
        return clean(preset.config_value(key)) or clean(bundle.full_config_value(key))
    return {"kobra": value("printer_agent") == AGENT_ID or is_kobra(preset.config_value("printer_model"), preset.name,
                                                                         preset.config_value("inherits")),
            "agent": value("printer_agent"), "host_type": value("host_type"), "host": host_of(value("print_host")),
            "bridged": is_bridge_host(value("print_host"))}


def dev_id_from_address(host, port):
    """OrcaSlicer's MachineObject::dev_id_from_address: the preset's print host without scheme and path, with
    printhost_port in place of its own port when one is set. select_machine() looks the printer up by this id."""
    text = clean(host)
    for scheme in ("http://", "https://"):
        if text.startswith(scheme):
            text = text[len(scheme):]
    text = text.split("/", 1)[0]
    port = clean(port)
    return "%s:%s" % (text.split(":", 1)[0], port) if port else text


def agent_address(connected=("", "")):
    """UI thread: (dev_id, host) of the printer the agent stands for: the selected preset's print host (under the
    dev_id select_machine() looks for), else `connected` (the agent's printer), else the printer the tab found;
    ("", "") with none. The preset comes first: after a switch to another preset its printer is the one to announce."""
    try:
        bundle = orca.host.preset_bundle()
        preset = bundle.current_printer_preset()
        value = lambda key: clean(preset.config_value(key)) or clean(bundle.full_config_value(key))   # noqa: E731
        print_host, port = value("print_host"), value("printhost_port")
    except Exception as e:   # no preset bundle yet
        log("printer preset not readable (%s)" % e)
        print_host = port = ""
    if print_host and host_of(print_host):
        return dev_id_from_address(print_host, port), host_of(print_host)
    if connected[1]:
        return connected
    target = _service.target if _service is not None else None
    host = target.host if target is not None else ""
    return host, host


def ui_preset_hints():
    """UI thread only: preset_hints(), kept for worker threads; ("", "", "") when no preset can be read yet.
    preset_setup() is kept with them, for the page's config message."""
    global _last_hints, _last_setup
    try:
        _last_hints = preset_hints()
        _last_setup = preset_setup()
    except Exception as e:   # no preset bundle yet: the network search still runs
        log("printer preset not readable (%s)" % e)
        return "", "", ""
    return _last_hints


def on_main(key, fn, default):
    """Worker thread: fn() run on the UI thread through queue_on_main, waited for at most UI_WAIT s; default without
    queue_on_main, when fn raises, or when the UI thread has not started fn in time (fn then never runs). Once fn has
    started (a dialog of its own may be up) its answer is waited for."""
    queue, box, done, lock = _queue_on_main, {}, threading.Event(), threading.Lock()
    if queue is None:
        return default

    def task():
        with lock:   # the worker gave up waiting: it has moved on, so no read and no dialog any more
            if box.get("cancelled"):
                return
            box["started"] = True
        try:
            box["value"] = fn()
        finally:
            done.set()
    try:
        queue(lambda: call_safely(key, task))
    except Exception as e:
        log("queue_on_main failed: %r" % e)
        return default
    if not done.wait(UI_WAIT):
        with lock:
            if not box.get("started"):
                box["cancelled"] = True
                return default
        done.wait()
    return box.get("value", default)


def preset_hints_from_worker(svc):
    """Worker thread: preset_hints() read on the UI thread (and the preset's address asked about there, a script
    being a user action). Presets are never read off the UI thread: without an answer, the hints the tab last read."""
    def read():
        hints = ui_preset_hints()
        grant_on_ui_thread(svc, hints[0], user=True)
        return hints
    return on_main("check_connection", read, _last_hints)


def ui_preset_gcode_problems():
    """UI thread only: gcode_check.preset_problems() of the selected printer preset when it is a Kobra X (or uses
    this agent); [] for another printer or when it can't be read."""
    try:
        bundle = orca.host.preset_bundle()
        preset = bundle.current_printer_preset()
        agent = clean(preset.config_value("printer_agent")) or clean(bundle.full_config_value("printer_agent"))
        if agent != AGENT_ID and not is_kobra(preset.config_value("printer_model"), preset.name,
                                                preset.config_value("inherits")):
            return []
        return gcode_check.preset_problems(preset.config_value("gcode_skip_config_block"),
                                           preset.config_value("thumbnails"))
    except Exception as e:
        log("printer preset not checked (%s)" % e)
        return []


def preset_gcode_warnings():
    """Worker thread: translated warnings about the selected Kobra X preset's G-code settings, read on the UI thread;
    [] (the check skipped) when OrcaSlicer does not answer in time."""
    try:
        return [tr(text) % values if values else tr(text)
                for text, values in on_main("check_gcode", ui_preset_gcode_problems, [])]
    except Exception as e:
        log("printer preset not checked (%s)" % e)
        return []


AGENT_HOST_SET = lazy("Kobra Control filled in the printer address of the printer preset %s, so that OrcaSlicer's Print "
                      "and Send list the printer. Save the preset to keep it.")
_agent_host_done = set()   # printer presets agent_host_plan filled (or tried) this session


def agent_host_plan(host):
    """UI thread: (preset name, address) when the selected printer preset uses the kobracontrol agent but has no
    printer address, else None. Without one OrcaSlicer makes no printer for the agent with the access it asks for
    (GUI_App::select_machine needs print_host; a discovered printer has no access code: DevManager
    get_my_machine_list), so Print and Send say "No available printers" (an S1 tester over Anycubic Cloud). `host`:
    the printer in use, a LAN address or "cloud:<id>"; connect_printer drives the printer in use whatever the preset
    says. Once per preset per session."""
    if not host:
        return None
    bundle = orca.host.preset_bundle()
    preset = bundle.current_printer_preset()
    value = lambda key: clean(preset.config_value(key)) or clean(bundle.full_config_value(key))   # noqa: E731
    if value("printer_agent") != AGENT_ID or value("print_host") or preset.name in _agent_host_done:
        return None
    _agent_host_done.add(preset.name)
    return preset.name, host


def apply_agent_host(plan):
    """Plugin thread (begin_update blocks until the UI thread applied it): write the address into the selected
    printer preset, unsaved like a hand edit, and say so. u1control's apply_host does the same."""
    name, host = plan
    try:
        tx = orca.host.preset.printer.begin_update("")
        if tx.target_name != name:   # another preset was selected meanwhile: leave it alone
            _agent_host_done.discard(name)
            return
        tx.set("print_host", host)
        tx.commit()
    except Exception as e:
        log("printer preset address not set: %r" % e)
        return
    log("printer preset %s: printer address filled in for the Print dialog" % name)
    try:   # news, not a warning: the regular level (this thread may wait on the UI thread)
        ui = orca.host.ui
        ui.push_notification(ui.NotificationLevel.RegularNotificationLevel, "Kobra Control: " + tr(AGENT_HOST_SET) % name)
    except Exception as e:
        log("notification failed: %r" % e)


def warn(warnings):
    """OrcaSlicer's warning notification for each text, from a short thread of its own: push_notification hands the
    call to the UI thread itself and waits for it (PluginHostUi.cpp v2.5.1:672, run_on_ui_blocking), and a print job
    should not wait on the UI thread. A failed notification is only logged."""
    def push():
        try:
            ui = orca.host.ui
            level = getattr(ui.NotificationLevel, "WarningNotificationLevel", None) or ui.NotificationLevel.RegularNotificationLevel
            for text in warnings:
                ui.push_notification(level, "Kobra Control: " + text)
        except Exception as e:
            log("notification failed: %r" % e)
    if warnings:
        threading.Thread(target=push, name="kobracontrol-notify", daemon=True).start()


def finished_line(text, warnings):
    """The Print dialog's last line: short, the full warnings are in the notification."""
    return text + " " + tr("G-code warning: see the notification.") if warnings else text


def _orca_version():
    try:
        return str(getattr(orca.host, "version", lambda: "?")())
    except Exception:
        return "?"


def cloud_host():
    """"cloud:<id>" when Settings turn Anycubic Cloud on and choose a cloud printer, else "": the tab and the printer
    agent then drive that printer through the cloud, whatever the printer preset's address."""
    cfg = get_store().effective()
    return cloud.HOST_PREFIX + cfg["cloud_printer"] if cfg["cloud_enabled"] and cfg["cloud_printer"] else ""


def selected_host():
    """The printer Print, Send and the Device tab drive while a saved printer is in use (Settings > Printers): its
    cloud printer or its address. Otherwise Anycubic Cloud's printer, else "" (the printer preset's own, as before)."""
    cfg = get_store().effective()
    chosen = settings.active(cfg)
    if chosen is None:
        return cloud_host()
    # a saved cloud printer while the cloud is off: the connection says to turn it on, never another printer; one with
    # an address too is reached over the LAN then
    return printer_host(chosen, cfg)


def follow_selection():
    """UI thread, after the printer in use changed: the printer agents move to it (the Device tab follows). An agent
    that can't attach (the cloud is off) stays where it was; the others still move."""
    host = selected_host()
    for agent in list(_live_agents):
        if host and agent.host and agent.host != host:
            try:
                agent.attach(host)
            except Exception as e:
                log("Device tab not moved to %s (%s)" % (host, e))


def printer_host(entry, cfg):
    """What a saved printer is reached at, as selected_host() says for the one in use: "cloud:<id>" while the cloud is
    on (or it has no address), else its address."""
    use_cloud = entry["cloud"] and (cfg["cloud_enabled"] or not entry["host"])
    return cloud.HOST_PREFIX + entry["cloud"] if use_cloud else host_of(entry["host"])


def printer_summaries():
    """Each saved printer (Settings > Printers) with what is known of it now, LAN or cloud alike: [{id, name, host,
    active, connected, state, progress, filename}]. Only what a connection already open reports: nothing is reached
    here (a printer not connected says connected False and no state)."""
    cfg, svc = get_store().effective(), _service
    out = []
    for p in cfg["printers"]:
        host = printer_host(p, cfg)
        view = (svc.view_for(host) if svc is not None else None) or {}
        out.append({"id": p["id"], "name": p["name"], "host": host, "active": p["id"] == cfg["active_printer"],
                    "connected": bool(view.get("connected")), "state": view.get("state") or "",
                    "progress": view.get("progress"), "filename": view.get("filename") or ""})
    return out


_fleet = None   # fleet.Fleet of the running service: the Printers tab


def printers_fleet(svc):
    """The Printers tab's fleet.Fleet, made for this service (a new service gets a new one)."""
    global _fleet
    if _fleet is None or _fleet.svc is not svc:
        _fleet = fleet.Fleet(svc, log)
    return _fleet


def presence_locations():
    """Spooler's map of address -> Spoolman link name (presence "locations"): every saved LAN printer, else the one
    printer in use when it has an address."""
    cfg = get_store().effective()
    if cfg["printers"]:
        return [{"host": p["host"], "name": p["name"]} for p in cfg["printers"] if p["host"]]
    svc = _service
    target = svc.target if svc is not None else None
    host = cfg["host"] or (target.host if target is not None and not cloud.printer_id(target.host) else "")
    return [{"host": host, "name": settings.printer_label(cfg["printer_name"])}] if host else []


def known_lan_host(svc=None, hints=None):
    """The address the user set for the printer used until now, for settings.adopt_cloud (which reads Settings' own
    host itself): the printer preset's print host (hints: preset_hints(); the tab's target keeps the last read). An
    address only found on the network (the search, the addresses remembered) is never saved as a fixed one: a DHCP
    lease moves, and the one printer is found again each time. "" when the user set none: the printer in use is then
    left as it is."""
    svc = svc if svc is not None else _service
    target = svc.target if svc is not None else None
    preset_host = (target.preset_host if target is not None else "") or (hints or _last_hints)[0]
    return host_of(preset_host) if preset_host else ""


def in_use():
    """The address the tab drives now as Settings choose it (_target): the saved printer's, else Settings' own."""
    return selected_host() or host_of(get_store().effective().get("host"))


def printers_changed(svc, moved):
    """The saved printers changed off the page (adopt_cloud_printers, the setup guide): the open pages read their
    config again, so a later save never sends the old list back; when the printer in use moved, the tab and the
    printer agents follow it (on the UI thread)."""
    if svc is None:
        return
    if moved:
        svc.set_target(_target(_last_hints), retry=True)
        on_main("follow-selection", follow_selection, None)
    try:
        svc.publish({"type": "printers_changed"})
    except Exception as e:
        log("printer list not sent to the page (%s)" % e)


def adopt_cloud_printers(found):
    """Any thread (a cloud command): the signed-in account's printers join Settings > Printers, each once (settings.
    adopt_cloud), so the printer select switches between LAN and cloud printers alike. With none saved yet, the printer
    used until now is kept first and stays in use. True when the list changed."""
    store, svc = get_store(), _service
    lan = known_lan_host(svc)
    with store.lock:
        before, was = store.effective(), in_use()
        changes = settings.adopt_cloud(before, found, lan)
        if not changes:
            return False
        after = store.update(changes)
    log("kobracontrol: %d Anycubic Cloud printer(s) added to Settings > Printers" % (
        len(after["printers"]) - len(before["printers"])))
    printers_changed(svc, in_use() != was)
    return True


def migrate_cloud_printer(hints=None):
    """Before 0.28 Settings > Anycubic Cloud chose one cloud printer (cloud_printer) apart from Settings > Printers.
    While the cloud is on and nothing is saved yet, that choice becomes the one saved printer, with the name it had and
    the LAN address of the printer used until now (known_lan_host), so turning the cloud off still reaches that one over
    the LAN. Without a known address the old choice stays as it is (settings.adopt_cloud)."""
    store = get_store()
    cfg = store.effective()
    if cfg["cloud_enabled"] and cfg["cloud_printer"] and not cfg["printers"]:
        changes = settings.adopt_cloud(cfg, [], known_lan_host(hints=hints))
        if changes:
            store.update(changes)


def cloud_hosts():
    return (cloud.API_HOST, cloud.MQTT_HOST) + cloud.UPLOAD_HOSTS + cloud.IMAGE_HOSTS


def sync_cloud(svc, ask=False):
    """Give the service the Anycubic account while Settings have the cloud on, take it away when off. ask (UI thread,
    the user just turned it on): let OrcaSlicer ask about the cloud hosts now through the audited urllib.Request event
    for https://<host> (what OrcaSlicer judges, no network I/O: a name lookup here would wait on DNS on the UI thread),
    the same grant as the load-time request."""
    cfg, folder = get_store().effective(), _storage()
    if not (cfg["cloud_enabled"] and folder):
        was_on, svc.cloud = getattr(svc, "cloud", None) is not None, None
        if was_on:   # its printers' sessions end too
            svc.stop_cloud()
        return
    if svc.cloud is None:
        svc.cloud = cloud.Account(os.path.join(folder, cloud.TOKEN_FILE), log)
    # Asked whenever the user turns it on, also when service() made the account a moment before without asking
    for host in cloud_hosts() if ask else ():
        try:
            sys.audit("urllib.Request", "https://" + host, None, {}, "GET")
        except PermissionError as e:   # refused; the first request says so again
            log("network access to %s: %s" % (host, e))


def _target(hints=None):
    """The tab's target. hints: preset_hints() already read on the UI thread; None reads them here (UI thread)."""
    cfg = get_store().effective()
    preset_host, preset_name, agent = ui_preset_hints() if hints is None else hints
    return Target(selected_host() or host_of(cfg.get("host")), settings.printer_label(cfg.get("printer_name")),
                  clean(cfg.get("spoolman_url")), bool(cfg["spoolman_auto"]), bool(cfg["spoolman_report_usage"]),
                  clean(cfg.get("ffmpeg_path")), bool(cfg["camera_enabled"]), preset_host=preset_host,
                  preset_key=preset_name, preset_agent=agent, saved=cfg["printers"],
                  spoolman_tag_field=cfg["spoolman_tag_field"], console_enabled=bool(cfg["console_enabled"]),
                  camera_url=cfg.get("camera_url") or "")


def tray_pick(ctx, slot, spool, linked_id=lambda spool: ""):
    """{"id", "type"} the Device tab reports for a loaded slot: the slot card's preset (spooler_bridge.slot_match) for the
    slot's material, which is the linked Spoolman spool's material when it has one. linked_id(spool): the filament_id of
    the user preset the spool names in Spoolman, which wins (its notice is said once there). "preset_type": the
    filament_type of the preset carrying that id (spooler_bridge.match_context "types"), what a slice with it says."""
    loaded = as_loaded(slot, spool)
    match = spooler_bridge.slot_match(ctx, loaded, spool)
    fid = linked_id(spool) or match.get("id") or ""
    return {"id": fid, "type": loaded["type"], "preset_type": (ctx.get("types") or {}).get(fid, "") if fid else ""}


def as_loaded(slot, spool):
    """The slot with the material of the Spoolman spool linked to it, when that spool names one (printsetup.spool_type:
    its variant from the spool's name or preset, an RFID tag of the same family first)."""
    typ = printsetup.spool_type(slot, spool)
    return slot if typ == slot.get("type") else {**slot, "type": typ}


def slicer_temp_root():
    """OrcaSlicer's per-user temp folder, where the sliced .3mf for Print/Send is written: OrcaSlicer.cpp:1335
    per_user_temp_dir(wxFileName::GetTempDir(), per_user_temp_id()) -> utils.cpp:1559-1575: "<temp>/orcaslicer_
    <uid>" on macOS and Linux, "<temp>" itself on Windows (empty id). wxFileName::GetTempDir and Python's
    tempfile.gettempdir both follow TMPDIR/TMP/TEMP, so they name the same folder in practice.

    Read from the environment, never tempfile.gettempdir(): its first call in a process writes a probe file into each
    candidate folder, and this runs in register_capabilities, before request_permissions, where OrcaSlicer refuses
    every write: gettempdir then raises "No usable temporary directory found" and the plugin fails to activate."""
    return temp_base() if os.name == "nt" else os.path.join(temp_base(), "orcaslicer_%d" % os.getuid())


def temp_base(environ=None, nt=None):
    """tempfile.gettempdir's candidates without its write test: TMPDIR, TEMP, TMP (Windows: TMP, TEMP,
    USERPROFILE), else /tmp (Windows: C:\\Windows\\Temp). wxFileName::GetTempDir reads the same variables."""
    env = os.environ if environ is None else environ
    nt = os.name == "nt" if nt is None else nt
    names, fallback = (("TMP", "TEMP", "USERPROFILE"), "C:\\Windows\\Temp") if nt else (("TMPDIR", "TEMP", "TMP"), "/tmp")
    base = next((env[n] for n in names if env.get(n)), fallback)
    return base.rstrip("/\\") or base[:1] or os.sep


def job_read_grants():
    """Tree read grants for slicer_temp_root(): its realpath form first (e.g. /private/var/folders/... on macOS),
    then the given form when it differs."""
    out = []
    root = slicer_temp_root()
    for form in (os.path.realpath(root), root):
        target = form.rstrip("/\\") + "/*"
        if target not in out:
            out.append(target)
    return out


def permission_origin(url):
    """scheme://host of a Spoolman address, the form OrcaSlicer's load-time network grant covers every port and path
    of (a runtime approval covers only the exact URL it saw); "" for none."""
    origin = peers.normalize_origin(url)
    if not origin:
        return ""
    scheme, _, rest = origin.partition("://")
    host = rest.split("/", 1)[0]
    return "%s://%s" % (scheme, host[:host.index("]") + 1] if host.startswith("[") else host.split(":", 1)[0])


def remember_spoolman(url):
    """Keep the Spoolman origin in use (Settings, or Spooler's), so the next load asks OrcaSlicer for it once: Kobra
    Control's Spoolman reads run on worker threads, where an address not granted is only refused."""
    origin = permission_origin(url)
    try:
        known = get_store().effective()["spoolman_origins"]
        if origin and origin not in known:
            get_store().update({"spoolman_origins": known + [origin]})
    except Exception as e:   # never fails the page's config
        log("Spoolman address not remembered (%s)" % e)


def spoolman_grants():
    """The Spoolman origins for the load-time network request: Settings' and the ones used before."""
    try:
        cfg = get_store().effective()
        found = [permission_origin(cfg.get("spoolman_url"))] + cfg["spoolman_origins"]
    except Exception as e:
        log("settings not readable at load (%s)" % e)
        return []
    return [o for o in dict.fromkeys(found) if o]


def camera_urls(cfg):
    """Every user-set camera stream: the printer in use, and each saved printer's."""
    found = [cfg.get("camera_url") or ""]
    found += [p.get("camera_url") or "" for p in cfg.get("printers") or ()]
    return [u for u in dict.fromkeys(found) if u]


def camera_origins(cfg):
    """scheme://host of each user-set camera stream, for OrcaSlicer's network grant (every port and path).
    An rtsp URL has none: ffmpeg is matched by its command line, not by a host grant."""
    return [o for o in dict.fromkeys(permission_origin(u) for u in camera_urls(cfg)) if o]


def browser_camera_urls(changes, before):
    """The Device tab's save with the stored camera and Spoolman URLs back in: each saved printer keeps its own, and
    the URL it was shown (connection.public_url) stands for the stored one. Any other camera_url is left for
    BROWSER_LOCKED; a Spoolman URL still holding "[hidden]" is not a valid address."""
    out = dict(changes)
    for key in ("camera_url", "spoolman_url"):
        if key in out and out[key] == connection.public_url(before[key]):
            out[key] = before[key]
    if isinstance(out.get("printers"), list):
        stored = {p["id"]: p.get("camera_url", "") for p in before["printers"]}
        out["printers"] = [{**p, "camera_url": stored.get(p.get("id"), "")} if isinstance(p, dict) else p
                           for p in out["printers"]]
    return out


def browser_config(message):
    """A config message for the Device tab: camera stream and Spoolman URLs without a user name or password."""
    cfg = message.get("settings")
    if message.get("type") != "config" or not isinstance(cfg, dict):
        return message
    cfg = {**cfg, "camera_url": connection.public_url(cfg.get("camera_url", "")),
           "spoolman_url": connection.public_url(cfg.get("spoolman_url", ""))}
    if isinstance(cfg.get("printers"), list):
        cfg["printers"] = [{**p, "camera_url": connection.public_url(p["camera_url"])}
                           if isinstance(p, dict) and p.get("camera_url") else p for p in cfg["printers"]]
    return {**message, "settings": cfg}


def grant_camera(url):
    """UI thread: let OrcaSlicer ask about a camera stream's host (no network I/O). A Yes is saved host-wide."""
    origin = permission_origin(url)
    if not origin:
        return
    try:
        sys.audit("urllib.Request", origin, None, {}, "GET")
    except PermissionError as e:
        log("network access to %s: %s" % (origin, e))


def known_hosts():
    """Printer addresses known at load, for the network permission request: the Settings address and the addresses
    found for presets before. Only the plugin's own files: plugins load on a thread of their own while OrcaSlicer's
    UI thread is still loading presets, so reading the printer preset here races it (and can crash OrcaSlicer).
    The preset's address is granted later, on the UI thread (grant_on_ui_thread)."""
    hosts = set()
    try:
        cfg = get_store().effective()
        hosts.add(host_of(cfg.get("host")))
        hosts.update(host_of(p["host"]) for p in cfg["printers"])
    except Exception as e:
        log("settings not readable at load (%s)" % e)
    folder = _storage()
    if folder:
        hosts.update(locate.Addresses(os.path.join(folder, ADDRESSES_FILE)).hosts())
    return sorted(h for h in hosts if h and not h.startswith(cloud.HOST_PREFIX))   # a cloud printer is no LAN host


def http_origin(host):
    """http://<host> for a network grant; an IPv6 address in brackets."""
    return "http://[%s]" % host if ":" in host else "http://" + host


def grant_on_ui_thread(svc, host, user=False):
    """UI thread only: let OrcaSlicer ask about a printer address not granted at load (the preset's print_host, the
    Device tab's printer). The audited event (svc._ask_orcaslicer: getaddrinfo of a numeric LAN address, no network
    I/O) shows its dialog inline and saves a Yes; an address allowed in an earlier session passes silently. Off the
    UI thread each refused attempt would queue another dialog instead. An address refused this session is asked
    about again only on a user action (user: Save, connecting the Device tab, the Check script), never on the tab's
    own hello or a selection change. Retry asks again too (the tab's hello with retry). Until then the address's
    connection does not try it (connection.Connection.refused): each try off the UI thread would queue a dialog.
    True when OrcaSlicer allowed the address just now (asked here, not granted before)."""
    if not host or host in _granted or not locate.lan_address(host) or (host in _refused and not user):
        return False
    try:
        svc._ask_orcaslicer(host)
    except PermissionError:
        _refused.add(host)
        log("network access to %s not allowed" % host)
        return False
    except OSError:
        pass
    _refused.discard(host)
    _granted.add(host)
    return True


def located_refused(target):
    """The printer found or remembered for the tab's target (set_target filled in host), refused this session: Retry
    asks about it too, as about the preset's and the typed address, which were just asked about."""
    return bool(target.host) and target.host in _refused and target.host not in (target.preset_host, target.override)


def allow_now(svc, what):
    """UI thread only: Check everything's Allow button. Raises the audited event OrcaSlicer judges, without any
    network I/O, so its permission dialog shows inline and a Yes is saved: for the printer getaddrinfo of its numeric
    LAN address (as grant_on_ui_thread, but asked even when declared at load: that grant may have been refused); for
    Spoolman a urllib.Request event for its bare scheme://host, which OrcaSlicer saves host-wide (every port and path),
    like the load-time grant. True when allowed; False when refused or there is nothing to allow."""
    target = svc.target
    if what == "printer":
        host = target.host if target is not None else ""
        if not locate.lan_address(host):
            return False
        try:
            svc._ask_orcaslicer(host)
        except PermissionError:
            _refused.add(host)
            _granted.discard(host)   # declared at load but refused now: Retry and Save ask about it again
            log("network access to %s not allowed" % host)
            return False
        except OSError:
            pass
        _refused.discard(host)
        _granted.add(host)
        conn = svc.connections.get(host)
        if conn is not None:
            conn.retry()   # the next attempt uses the new grant now, not after the backoff
        return True
    if what == "spoolman":
        url = target.spoolman_url if target is not None else ""
        origin = permission_origin(url)
        if not origin:
            return False
        remember_spoolman(url)   # asked for at load from now on too
        try:
            sys.audit("urllib.Request", origin, None, {}, "GET")
        except PermissionError:
            log("network access to %s not allowed" % origin)
            return False
        return True
    return False


def other_agent(target, browser=False):
    """The other printer agent the page warns about (Kobralink's "moonraker", say), else "": only for a Kobra printer
    preset, and only while OrcaSlicer's printer agents are on. With them off OrcaSlicer ignores the preset's
    printer_agent (Print and Send use the print host, set up by Automagic), and another vendor's preset is none of
    Kobra Control's business."""
    agent = target.preset_agent
    if not agent or agent == AGENT_ID or not _last_setup.get("kobra"):
        return ""
    return agent if (_agent_seen if browser else note_agent()) else ""


# ====================================================================== plugin mesh and start wizard

FOUNDATION = "6.1.1"   # the ui-foundation tag mesh.py and wizard.py come from
_mesh = None
_guide = None
_fresh = False   # nothing of Kobra Control's in its storage folder when it was activated: a new install
GUIDE_AFTER_INSTALL = True
GUIDE_THEME = "auto"   # the system's light or dark (the page follows OrcaSlicer's own; Python has no host call for it)   # tests turn it off: the guide's own thread would outlive the test that activated it


def _fresh_install(folder):
    """No file Kobra Control writes in use yet (settings, addresses found, print ledger, bridge key): a new install,
    read before anything is written. People who already used Kobra Control never see the guide by itself."""
    if not folder:
        return False
    return not any(os.path.exists(os.path.join(folder, name))
                   for name in ("settings.json", ADDRESSES_FILE, LEDGER_FILE, bridge.KEY_FILE, TLS_DIR, "wizard.json"))


def needs_setup():
    """The guide opens by itself after install only on a new install with no printer chosen yet."""
    if not _fresh:
        return False
    cfg = get_store().effective()
    return not (cfg.get("host") or cfg.get("printers") or cfg.get("cloud_printer"))


def guide_spec():
    return guide.spec()


def _check_rows(host):
    """(label, ok, detail) rows for the guide's Connection step: the printer answers, and its login works."""
    svc = service()
    svc.set_target(_target(_last_hints))
    label = tr("Anycubic Cloud printer") if cloud.printer_id(host) else tr("Printer at %s") % host
    try:
        svc.ready(svc.wait_located(CHECK_SECONDS).host, timeout=CHECK_SECONDS)
    except Exception as e:
        return [(label, False, str(e)), (tr("Login"), False, "")]
    view = svc.view_for(host) or {}
    return [(label, True, view.get("printer_name") or model_of(view)),
            (tr("Login"), bool(view.get("connected")), tr("Connected") if view.get("connected") else "")]


def _guide_host():
    """The printer the guide checks: the saved printer in use (its address or "cloud:<id>"), else Settings' address."""
    return selected_host() or host_of(get_store().effective().get("host") or "")


class _LazyService:
    """service() looked up when the guide uses it: making the guide (at load, before the permissions are asked for)
    starts no service, and a service closed and made again since is the one used."""

    def __getattr__(self, name):
        return getattr(service(), name)


def guide_actions():
    return guide.actions(get_store(), check=_check_rows, account=_LazyService(), current=_guide_host,
                         on_saved=lambda: printers_changed(service(), True),
                         on_cloud=lambda: sync_cloud(service()))


class _HostUi:
    """orca.host.ui read when the guide opens, not at activation (the host is not touched while plugins load)."""

    def __getattr__(self, name):
        return getattr(orca.host.ui, name)


def guide_before():
    """The guide's actions run on a thread of their own, where OrcaSlicer can't show its permission dialog: these run
    first on the UI thread (the window's message) and ask for the printer address the action is about to use."""
    def ask(host):
        grant_on_ui_thread(service(), host, user=True)

    chosen = {}   # the connection step's choice: LAN opens no sign-in page (KBR-010)

    def cloud_on(args):   # OrcaSlicer asks about Anycubic's hosts here, as when Settings turn the cloud on
        values = args.get("values") if isinstance(args.get("values"), dict) else {}
        chosen["how"] = values.get("how")
        if values.get("how") == guide.CLOUD:
            get_store().update({"cloud_enabled": True})
            sync_cloud(service(), ask=True)
    def sign_in_page(args):   # review r5: the browser only starts from the UI thread
        args.pop("sign_in_page", None)   # only ever this hook's answer, never the page's
        values = args.get("values") if isinstance(args.get("values"), dict) else {}
        if str(values.get("token") or "").strip() or not get_store().effective()["cloud_enabled"] \
                or chosen.get("how") == guide.LAN:
            return
        try:
            svc = service()
            state = svc.cmd_cloud_state()
            if not state["signed_in"]:
                args["sign_in_page"] = svc.cmd_cloud_open_sign_in()
        except Exception as e:   # the action still offers the address to open by hand
            args["sign_in_page"] = {"opened": False}
            log("guide: Anycubic's sign-in page not opened (%s)" % e.__class__.__name__)
    def open_page(args):   # the Open button: one browser start per click, only from here, never an address from the page
        args.pop("sign_in_page", None)
        if not get_store().effective()["cloud_enabled"] or chosen.get("how") == guide.LAN:
            return
        try:
            svc = service()
            state = svc.cmd_cloud_state()
            url = state.get("login_url")
            if not state["signed_in"] and isinstance(url, str) and url.startswith(guide.SIGN_IN):
                args["sign_in_page"] = {"opened": svc.cmd_cloud_open_sign_in().get("opened") is True}
        except Exception as e:   # the action says so and keeps the link to copy; the address is never logged
            args["sign_in_page"] = {"opened": False}
            log("guide: Anycubic's sign-in page not opened (%s)" % e.__class__.__name__)
    return {"use_printer": lambda args: ask(guide.chosen_host(args)), "check_printer": lambda args: ask(_guide_host()),
            "save_connection": cloud_on, "sign_in": sign_in_page, "open_sign_in": open_page}


def make_guide():
    return wizard.Wizard(guide_spec(), _HostUi(), os.path.join(_storage(), "wizard.json"), actions=guide_actions(),
                         mesh=_mesh, lang=i18n.language(), theme=GUIDE_THEME, log=log, before=guide_before())


_guide_lock = threading.Lock()


def open_guide():
    """Plugins > Run, Settings, another plugin's mesh request: the guide in the plugin's language now. False when it
    is already open, or there is no storage folder for its state. (create_window queues the window on OrcaSlicer's
    UI thread, so any thread may call this.)"""
    global _guide
    if not _storage():
        return False
    sync_language(False)
    with _guide_lock:
        if _guide is not None and _guide.window is not None and wizard._is_open(_guide.window):
            return False
        _guide = make_guide()
        _guide.ready()
        return _guide.open()


def publish_printers(printers):
    """The LAN printers Kobra Control holds, for the other plugins (cloud printers are not on this network)."""
    if _mesh is None:
        return
    m = _mesh
    if m is None:
        return
    lan = [{"host": p["host"], "name": str(p.get("name") or ""), "family": "kobra-lan", "connected": bool(p.get("connected")),
            **{key: p[key] for key in ("boxes", "boxes_reported", "holder") if key in p}}
           for p in printers if p.get("host") and not cloud.printer_id(p["host"])]
    try:
        m.update(printers=lan)
    except (RuntimeError, TypeError, ValueError, AttributeError) as e:
        log("mesh: printers not published (%s)" % e)


def on_mesh_request(request):
    """Another plugin asked (mesh mailbox): "wizard" opens the guide; the tab can't be brought forward from here."""
    if request.get("action") == "wizard":
        open_guide()


def _mesh_beat():
    """The presence thread, every few seconds: other plugins' requests, and the printers this window holds."""
    m = _mesh
    if m is None:
        return
    for request in m.drain_inbox():
        on_mesh_request(request)
    svc, cfg = _service, get_store().effective()
    names = {host_of(p.get("host")): p.get("name") for p in cfg["printers"] if p.get("host")}
    held = svc.shared_printers() if svc is not None else []
    publish_printers([{**p,
                       "name": names.get(p.get("host")) or settings.printer_label(cfg.get("printer_name"))} for p in held])


def leave_mesh():
    global _mesh
    m, _mesh = _mesh, None
    if m is not None:
        m.leave()
    if _guide is not None:   # unloaded: no guide window left behind
        _guide.close()


class SetUpKobraControl(orca.script.ScriptPluginCapabilityBase):
    def get_name(self):
        return "Set up Kobra Control"

    def execute(self):
        sync_language()   # Plugins > Run: OrcaSlicer's language can be read here, also before the tab was ever opened
        opened = open_guide()
        return orca.ExecutionResult.success(tr("The setup guide is open.") if opened else tr("The setup guide is already open."))


# ====================================================================== Kobra Control tab

def check_cloud_selection(svc, data):
    """Only the account list carries this guard. Saved printers, including LAN entries, stay independently usable."""
    if "account_revision" in data:
        state = svc.cmd_cloud_state(with_revision=True)
        if not state["signed_in"] or not data["account_revision"] or state.get("account_revision") != data["account_revision"]:
            raise ValueError(tr(guide.CLOUD_CHANGED))


class KobraControlPage(orca.pages.PagesPluginCapabilityBase):
    def get_name(self):
        return "Kobra Control"

    def get_icon(self):
        """The icon file in the plugin storage folder (data_dir(), writable for the plugin); none without it."""
        png = _asset("icon.png")
        # A different base name from the old kobracontrol.svg: OrcaSlicer strips the extension and tries <name>.svg
        # before <name>.png, so a leftover SVG of the same name would win.
        for folder in [f for f in [_storage()] if f]:
            path = os.path.join(folder, "kobracontrol-icon.png")
            try:
                try:
                    with open(path, "rb") as f:
                        same = f.read() == png
                except OSError:
                    same = False
                if not same:
                    with open(path, "wb") as f:
                        f.write(png)
                return path
            except OSError as e:
                log("icon: can't write %s (%s)" % (path, e))
        return ""

    def get_default_config(self):
        return {}

    def get_ui(self):
        sync_language()
        ui_preset_hints()   # UI thread: kept for the page in the Device tab, which can't read them
        spooler_state()
        return page_html(get_store(self).effective()["ui_language"])

    def _post(self, message):
        to_pages(message, self.post_message)

    def on_message(self, data):
        self.handle(data)

    def handle(self, data, browser=False):
        """A page message: the tab's (UI thread), or with browser=True the page's in the Device tab (a bridge thread:
        no host calls here, they go through ui_call)."""
        if not isinstance(data, dict):
            return
        kind = data.get("type")
        svc = service(self._post)
        try:
            if kind == "hello" and browser:
                target = _target(on_main("page-hints", ui_preset_hints, _last_hints))
                if data.get("retry") is True:   # the user's Retry: asked on the UI thread, where the dialog shows inline
                    for host in filter(None, {target.preset_host, target.override}):
                        grant_from_worker(svc, host)
                svc.set_target(target)
                if data.get("retry") is True and located_refused(target):
                    grant_from_worker(svc, target.host)
                svc.touch(camera=False, page=page_name(browser, data))
                svc.submit(data.get("id"), "connect", {"retry": data.get("retry") is True})
                self._requirements(svc, self._post_config(browser), browser=browser)
            elif kind == "hello":
                sync_language()
                hints = ui_preset_hints()
                migrate_cloud_printer(hints)
                target = _target(hints)
                retry = data.get("retry") is True   # the user's Retry asks again about a refused address
                grant_on_ui_thread(svc, target.preset_host, user=retry)
                grant_on_ui_thread(svc, target.override, user=retry)   # the address typed in Settings
                try:
                    plan = agent_host_plan(target.host)   # the printer chosen in Settings, never a guess
                except Exception as e:   # no preset bundle yet
                    log("printer preset address not checked: %r" % e)
                    plan = None
                if plan:
                    threading.Thread(target=apply_agent_host, args=(plan,), name="kobracontrol-preset", daemon=True).start()
                automagic()   # Print and Send without printer agents: the bridge and Kobra print setup
                if get_store(self).effective()["bridge_enabled"] != (_bridge is not None):   # set in the setup guide
                    sync_bridge(lambda: self._post(self._config_message()))
                if get_store(self).effective()["web_enabled"] != (_web is not None):
                    sync_web()
                svc.set_target(target)   # locates the printer and starts its connection on their own threads
                if retry and located_refused(target):
                    grant_on_ui_thread(svc, target.host, user=True)
                svc.touch(camera=False)
                svc.submit(data.get("id"), "connect", {"retry": data.get("retry") is True})   # only Retry skips the backoff
                self._requirements(svc, self._post_config())
            elif kind == "config":   # the saved printers changed on a plugin thread (adopt_cloud_printers)
                self._post_config(browser)
                self._post({"type": "reply", "id": data.get("id"), "result": {}})
            elif kind == "check_requirements":   # Settings > Requirements > Check again: all of them, now
                self._requirements(svc, self._post_config(browser), force=True, browser=browser)
            elif kind == "lease":
                svc.touch(camera=data.get("camera"), stock=data.get("stock") is True, mse=data.get("mse") is True,
                          page=page_name(browser, data),
                          hidden=data.get("hidden") is True)
            elif kind == "fleet":   # the Printers tab: every saved printer at once, asked while it shows
                self._fleet(svc, data, browser)
            elif kind == "frame_ack":
                svc.ack_frame()
            elif kind == "video_ack":   # the page took one fragment of the built-in player's stream
                svc.video_ack()
            elif kind == "video_reset":   # the page's player needs the stream's init segment again
                svc.video_reset()
            elif kind == "video_error":   # the page's player cannot play this stream: fall back to ffmpeg
                svc.video_error(stuck=data.get("stuck") is True)
            elif kind == "cmd" and data.get("cmd") in OPENERS:   # the browser or file manager: from the UI thread
                svc.touch(page=page_name(browser, data))
                try:
                    ui_call(browser, "open", lambda: svc.run_here(data.get("id"), data.get("cmd"), data.get("args") or {}))
                except TabOnly:   # no way to the UI thread from the Device tab: OrcaSlicer may still allow it
                    svc.submit(data.get("id"), data.get("cmd"), data.get("args") or {})
            elif kind == "cmd":
                svc.touch(page=page_name(browser, data))
                gen = data.get("gen")
                cmd, args = data.get("cmd"), data.get("args") or {}
                if cmd in ("pause", "resume", "stop", "objects", "skip_objects"):
                    if type(gen) is not int or not isinstance(args, dict) or not args.get("job_id"):
                        raise ValueError(tr(kobra.JOB_CHANGED))
                svc.submit(data.get("id"), cmd, args, gen if type(gen) is int else None)
            elif kind == "allow_hosts":   # UI thread: OrcaSlicer's dialog for a printer the search found
                if browser:   # OrcaSlicer's permission dialogs answer the user in OrcaSlicer's own tab
                    raise TabOnly()
                result = svc.allow(data.get("hosts"), user=data.get("user") is True)
                self._post({"type": "reply", "id": data.get("id"), "result": result})
            elif kind == "allow_now":   # UI thread: Check everything's Allow (printer or Spoolman)
                if browser:
                    raise TabOnly()
                allowed = allow_now(svc, data.get("what"))
                self._post({"type": "reply", "id": data.get("id"), "result": {"allowed": allowed}})
            elif kind == "bridge_new_key":   # the old key stops working at once
                if browser:   # the Device tab's page sends the old key until OrcaSlicer loads the preset's new one
                    raise TabOnly()
                bridge_key(renew=True)
                self._post(self._config_message())
                self._post({"type": "reply", "id": data.get("id"), "result": {"renewed": True}})
            elif kind == "web_new_token":   # Settings > Web access: a new access token, shown once in this reply
                if browser:
                    raise TabOnly()
                token = new_web_token()
                self._post(self._config_message())
                self._post({"type": "reply", "id": data.get("id"), "result": {"token": token}})
            elif kind == "open_wizard":   # Settings > General: the setup guide again (a window of OrcaSlicer's)
                if browser:
                    raise TabOnly()
                self._post({"type": "reply", "id": data.get("id"), "result": {"opened": open_guide()}})
            elif kind == "ui_language":
                get_store(self).update({"ui_language": data.get("value")})
                sync_language(not browser)
            elif kind == "dashboard":   # the Dashboard's layouts, saved by the page; an invalid value keeps the stored one
                get_store(self).update({"dashboard": data.get("value")})
            elif kind in ("preset_matches", "preset_pick"):   # slot cards: the preset each slot is reported as, and Change
                presets, label, users, own = ui_call(browser, "matches", lambda: (
                    *filament_catalog(), _user_presets_safe(), _own_ofd_presets()))
                threading.Thread(target=self._slot_matches, args=(svc, kind, data, presets, label, users, own),
                                 name="kobracontrol-matches", daemon=True).start()
            elif kind == "sync_project":   # Sync to project: the reads here, the writes on a plugin thread
                reads = ui_call(browser, "sync-reads", sync_reads)
                threading.Thread(target=self._sync_project, args=(svc, reads, data.get("id")),
                                 name="kobracontrol-sync", daemon=True).start()
            elif kind == "spoolman_refresh":   # Settings: how often the page re-reads Spoolman; invalid keeps the stored one
                get_store(self).update({"spoolman_refresh_s": data.get("value")})
                self._post_config(browser)
            elif kind == "save_settings":
                changes = dict(data.get("settings") or {})
                before = get_store(self).effective()
                if browser:   # the Device tab is shown camera and Spoolman URLs without their password (to_pages)
                    changes = browser_camera_urls(changes, before)
                bad = settings.invalid(changes)
                if bad:
                    raise settings.InvalidSettings(bad)
                if browser and any(k in changes and changes[k] != before[k] for k in BROWSER_LOCKED):
                    raise TabOnly()
                if browser and changes.get("cloud_enabled") and not before["cloud_enabled"]:   # OrcaSlicer asks about
                    raise TabOnly()   # Anycubic's hosts on its UI thread, which only the tab's messages run on
                guard = None
                if settings.PER_PRINTER.keys() & changes.keys() or "printers" in changes:
                    # A single-printer caller can predate revision-bearing pages. Bind it to this read.
                    guard = data.get("printer_guard") or ({} if before["printers"] else
                                                         settings.printer_guard(before, full="printers" in changes))
                check_cloud_selection(svc, data)
                after = get_store(self).update(changes, guard=guard)
                set_raw_reports(svc, after["raw_reports"])
                renames = settings.renames(before, after)
                if not browser:
                    sync_bridge(lambda: self._post(self._config_message()))
                    sync_web()   # UI thread: OrcaSlicer asks about the address it binds to here
                sync_cloud(svc, ask=bool(changes.get("cloud_enabled")) and not before["cloud_enabled"] and not browser)
                target = _target(_last_hints if browser else None)
                # Settings > Printers, a printer select, or the address of the saved printer in use
                picked = bool({"active_printer", "printers"} & set(changes)) or (
                    settings.active(get_store(self).effective()) is not None and bool({"host", "cloud_printer"} & set(changes)))
                if not browser:
                    grant_on_ui_thread(svc, target.preset_host, user=True)
                    saved = [host_of(p["host"]) for p in get_store(self).effective()["printers"]] if picked else []
                    if target.override not in saved:   # the address typed in Settings (a saved one is asked below)
                        grant_on_ui_thread(svc, target.override, user=True)
                    for host in saved:   # each asked about once, while the user is here
                        grant_on_ui_thread(svc, host, user=True)
                    before_urls = set(camera_urls(before))
                    for url in camera_urls(after):   # a new stream host, asked now (the load-time request has it next)
                        if url not in before_urls:
                            grant_camera(url)
                svc.set_target(target, retry=True)   # a new address connects at once; the same one now
                if renames:   # a renamed printer keeps its spools; Spoolman may be slow: off the UI thread
                    threading.Thread(target=svc.relink_renamed, args=(target.spoolman_url, renames),
                                     name="kobracontrol-relink", daemon=True).start()
                if picked and browser:
                    on_main("follow-selection", follow_selection, None)
                elif picked:
                    follow_selection()
                result = {"saved": True}
                self._requirements(svc, self._post_config(browser), force=True, browser=browser)   # a Settings save checks again too
                self._post({"type": "reply", "id": data.get("id"), "result": result})
        except Exception as e:
            extra = {"invalid": e.keys} if isinstance(e, settings.InvalidSettings) else {}
            self._post({"type": "reply", "id": data.get("id"), "error": str(e), **extra})
            if isinstance(e, settings.PrinterChanged):
                self._post_config(browser)

    def _fleet(self, svc, data, browser):
        """The Printers tab's ask: hidden lets go of the LAN printers held for it; use makes the saved printer `printer`
        the one in use (the tab then says hello again on selection_changed); action (pause, resume, stop) runs on it;
        otherwise the cards of every saved printer. Answered from a thread of its own."""
        tab, page = printers_fleet(svc), page_name(browser)
        rows = printer_summaries()
        if not browser:
            for r in rows:   # saved printers were asked about when saved; one refused since is not asked again here
                grant_on_ui_thread(svc, r["host"])

        def job():
            try:
                if data.get("hidden") is True:
                    tab.let_go(page)
                    result = {}
                elif data.get("use") is True:   # Open: only the printer in use changes (use_printer), never the list
                    check_cloud_selection(svc, data)
                    if not use_printer(str(data.get("printer") or "")):
                        raise ValueError(tr(fleet.NOT_LISTED))
                    result = {"id": data.get("printer")}
                elif data.get("action") is not None:
                    log("fleet: %s on %s" % (data.get("action"), data.get("printer")))
                    result = tab.act(rows, str(data.get("printer") or ""), data.get("action"),
                                     data.get("job_id") or "", data.get("host") or "")
                else:
                    result = {"printers": tab.summary(rows, data.get("camera") is not False, page, data.get("have"))}
                self._post({"type": "reply", "id": data.get("id"), "result": result})
            except Exception as e:
                log("fleet failed: %r" % (e,))
                self._post({"type": "reply", "id": data.get("id"), "error": str(e)})
        threading.Thread(target=job, name="kobracontrol-fleet-ask", daemon=True).start()

    def _slot_matches(self, svc, kind, data, presets, label, users, own=()):
        """Worker thread (reads files): answer the page with every ready slot's preset match, after a Change."""
        try:
            storage = _storage()
            profiles = spooler_bridge.read_json(spooler_bridge.data_dir(storage), spooler_bridge.PROFILES_FILE) or {}
            paths, write = spooler_bridge.match_paths(storage)
            ctx = spooler_bridge.match_context(presets, label, users, profiles, spooler_bridge.load_stores(paths), _match_file_ids, log, own)
            with svc.lock:
                host = svc.target.host if svc.target else ""
                spools, bindings = {sp["id"]: sp for sp in svc.spools}, dict(svc.bindings)
            view = svc.view_for(host) if host else None
            slots = [as_loaded(sl, spools.get(sl.get("spool_id"))) for sl in (status_data(view, bindings=bindings)[0]["slots"] if view else [])
                     if sl.get("status") == 5]
            if kind == "preset_pick":
                slot = next((sl for sl in slots if sl["global_index"] == data.get("slot")), None)
                name = data.get("name")
                try:
                    if slot is None:
                        raise ValueError(name)
                    spooler_bridge.remember_slot(ctx, slot, spools.get(slot.get("spool_id")), name if name is None else str(name), paths, write)
                except ValueError:
                    raise ValueError(tr("That preset can't be used for this slot.")) from None
                ctx["stores"] = spooler_bridge.load_stores(paths)
            matches = [{k: v for k, v in spooler_bridge.slot_match(ctx, sl, spools.get(sl.get("spool_id"))).items() if k not in ("keys", "id")}
                       for sl in slots]
            self._post({"type": "reply", "id": data.get("id"), "result": {"matches": matches}})
        except Exception as e:
            self._post({"type": "reply", "id": data.get("id"), "error": str(e)})

    def _sync_project(self, svc, reads, msg_id):
        try:
            result = sync_to_project(svc, reads)
        except Exception as e:
            self._post({"type": "reply", "id": msg_id, "error": str(e)})
            return
        notify_sync(result)
        self._post({"type": "reply", "id": msg_id, "result": result})

    def _post_config(self, browser=False):
        config = self._config_message(browser)
        if browser:   # the tab gets it too, with the key its Settings show (KBR-002); host values as last read
            to_pages(config, lambda _: self.post_message({**config, "bridge": bridge_state()}))
        else:
            self._post(config)
        return config

    def _requirements(self, svc, config, force=False, browser=False):
        """Publish the requirements: the certificate and Spooler as the config just read them, the printer agent as
        seen now (UI thread), ffmpeg and Anycubic Slicer Next from the cached check (started on its own thread)."""
        cert, spooler = config["certificate"], config["spooler"]
        svc.host_requirements = (
            requirements.item("certificate", requirements.OK if cert.get("found") else requirements.MISSING,
                              cert.get("source", "") if cert.get("found") else ""),
            requirements.item("spooler", requirements.OK if spooler.get("installed") else requirements.MISSING))
        if not browser:   # a host call: the Device tab's page keeps what the tab saw
            svc.agent_seen = note_agent()
        svc.check_requirements(clean(get_store(self).effective().get("ffmpeg_path")), force)

    def _config_message(self, browser=False):
        cfg = get_store(self).effective()
        spooler = spooler_state(not browser)
        spooler["dismissed"] = bool(cfg["spooler_hint_dismissed"])
        target = _service.target if _service is not None else None
        if target is not None and target.spoolman_url:
            remember_spoolman(target.spoolman_url)
        located = {"address": target.host, "source": target.source, "preset_host": target.preset_host,
                   "preset_agent": target.preset_agent, "other_agent": other_agent(target, browser),
                   "spoolman_url": connection.public_url(target.spoolman_url),   # shown only: never its password
                   "spoolman_source": target.spoolman_source} if target else None
        return {"type": "config", "settings": cfg, "certificate": certificate_state(), "spooler": spooler, "setup": dict(_last_setup),
                "printer_guard": settings.printer_guard(cfg), "printers_guard": settings.printer_guard(cfg, full=True),
                "version": VERSION, "limits": dict(LIMITS), "located": located, "agent_id": AGENT_ID,
                "bridge": {**bridge_state(), **(NO_KEYS if browser else {})},   # the Device tab never holds a key
                "web": web_state()}

    def on_lifecycle_event(self, event, ctx):
        if event == getattr(orca.LifecycleEvent, "PresetSelected", None) and getattr(ctx, "msg", "") == "printer":
            follow_preset_key(self._post)   # before the page is told to say hello again
        if event == getattr(orca.LifecycleEvent, "DeviceSelected", None) or (
                event == getattr(orca.LifecycleEvent, "PresetSelected", None) and getattr(ctx, "msg", "") == "printer"):
            self._post({"type": "selection_changed"})
            ui_preset_hints()   # UI thread: kept for the page in the Device tab, which can't read them
            _host_language()
            spooler_state()
        if event == getattr(orca.LifecycleEvent, "PresetSelected", None) and getattr(ctx, "msg", "") in ("printer", "print", "process"):
            automagic()

    def on_load(self):
        global _page_cap
        _page_cap = self
        note_app_version()   # UI thread: known before a worker thread announces the printer
        _storage()
        sync_language()
        _use("page")
        try:
            start_link()
        except Exception as e:
            log("Spooler discovery not started: %r" % e)
        try:
            sync_bridge(lambda: self._post(self._config_message()))
        except Exception as e:
            log("upload bridge not started: %r" % e)
        try:
            sync_web()
        except Exception as e:
            log("web access not started: %r" % e)

    def on_unload(self):
        global _page_cap
        _page_cap = None
        stop_bridge()
        stop_web()
        stop_link()
        leave_mesh()
        _unuse("page")


# ====================================================================== printer agent

pa = orca.printer_agent


def _parse_json(text, default):
    try:
        value = json.loads(text) if text else default
    except (TypeError, ValueError):
        return default
    return value if isinstance(value, type(default)) else default


def job_filaments(params):
    """(tray ids, [{"colour", "type"}]) from PrintParams.ams_mapping / ams_mapping_info (SelectMachine.cpp
    get_ams_mapping_result: one entry per project filament). A filament on the external spool is -1 in ams_mapping
    and {"ams_id": 255} in ams_mapping2: it comes back as bambu.VIRTUAL_TRAY (KobraAgent._external_trays). Several
    filaments on it are no choice (-1 each): OrcaSlicer's dialog offers only "Ext" when it can't map the printer's
    slots, and one spool can't print them all (Kobra print setup then starts from its own colour match)."""
    trays = [int(t) if isinstance(t, (int, float)) and not isinstance(t, bool) else -1
             for t in _parse_json(getattr(params, "ams_mapping", ""), [])]
    v1 = _parse_json(getattr(params, "ams_mapping2", ""), [])
    info = _parse_json(getattr(params, "ams_mapping_info", ""), [])
    for i, t in enumerate(trays):
        item = v1[i] if i < len(v1) and isinstance(v1[i], dict) else {}
        note = info[i] if i < len(info) and isinstance(info[i], dict) else {}
        # an index the plate doesn't use (a virtual one too) is also -1 / 255 there (SelectMachine.cpp get_ams_mapping_result),
        # but with no type, colour or id in ams_mapping_info: not the external spool
        unused = bool(note) and not any(note.get(k) for k in ("filamentType", "sourceColor", "filamentId"))
        if t < 0 and item.get("ams_id") == bambu.VIRTUAL_TRAY and not unused:
            trays[i] = bambu.VIRTUAL_TRAY
    if trays.count(bambu.VIRTUAL_TRAY) > 1:   # one external spool can't print several filaments: no choice made
        trays = [-1 if t == bambu.VIRTUAL_TRAY else t for t in trays]
    filaments = []
    for i in range(len(trays)):
        item = info[i] if i < len(info) and isinstance(info[i], dict) else {}
        filaments.append({"colour": str(item.get("sourceColor") or "#FFFFFF"), "type": str(item.get("filamentType") or "")})
    return trays, filaments


def job_task(params, defaults):
    """The print options of an OrcaSlicer job. Its Print dialog never offers vibration compensation (SelectMachine.cpp
    sends task_vibration_cali false), so the Kobra Control setting is the default.

    Auto-leveling is sent when the dialog's Bed Leveling AND the Kobra Control setting (on by default) are on: the
    dialog starts it "on" for a printer it has no saved choice for (support_bed_leveling 1, on/off), so the setting
    is how auto-leveling stays off for OrcaSlicer prints.

    Flow calibration and time-lapse are UNTESTED on the printer, so they are opt-in: sent only when the dialog's
    choice AND the Kobra Control setting (Print defaults, off by default) are both on. The dialog alone is not
    enough: its Flow Dynamics Calibration and Timelapse start "on" for a printer it has no saved choice for
    (SelectMachine.cpp load_option_vals falls back to "on" for on/off options)."""
    def opt(name):
        return bool(getattr(params, name, False))
    return {"auto_leveling": opt("task_bed_leveling") and defaults.get("auto_leveling") is not False,
            "vibration_compensation": opt("task_vibration_cali") or bool(defaults.get("vibration_compensation")),
            "flow_calibration": opt("task_flow_cali") and defaults.get("flow_calibration") is True,
            "timelapse": opt("task_record_timelapse") and defaults.get("timelapse") is True}


DIALOG_TIMEOUT = 15 * 60   # s the print dialog may stay open before the print is abandoned
DIALOG_READY = 20          # s for the dialog's page to report it is showing
DIALOG_REFRESH = 2.0       # s between slot updates sent to the open dialog
_open_dialogs = set()   # one Event per open print setup window; the agent's on_unload sets them: it closes, nothing is sent
_open_dialogs_lock = threading.Lock()


def print_features(host, data):
    """Rinkhals forwards none of the print setup switches. Anycubic Cloud only those its print options list for the
    printer's model (cloud.CloudConnection.view: True there, anything else off); the LAN what info/report says."""
    if data.get("transport") == "rinkhals":
        return {feature: False for feature in printsetup.FEATURES.values()}
    if cloud.printer_id(host or ""):
        features = data.get("features") or {}
        return {feature: features.get(feature) is True for feature in printsetup.FEATURES.values()}
    return data.get("features")


def ask_print(name, plate_index, plate, host, trays, filaments, task, cancel_fn, upload_only=False, printer_id=None):
    """Kobra Control's print dialog, on the print job's or the slicing thread (never OrcaSlicer's UI thread:
    create_window queues the window there and returns). Starts from OrcaSlicer's dialog's choice (none from a print
    host upload), the printer's slots and the Spoolman links; plate: printsetup.plate_summary / gcode_summary.
    printer_id: the saved printer at `host` when it need not be the one in use (the preset holds its key). Returns
    (tray ids, filaments, task) as print_job takes them, exactly as the user left them.
    Raises printsetup.Cancelled, or KobraError when the printer is busy or the answer can't be used."""
    svc = service()
    described = [{"colour": f["colour"], "type": f["type"]} for f in filaments]
    fils = printsetup.job_filaments(trays, described, plate)
    job = {"name": name, "plate": plate_index,
           "seconds": plate["seconds"], "grams": plate["grams"], "metres": round(plate["metres"], 2),
           "thumbnail": plate["thumbnail"]}
    kx = plate.get("kobra_x")
    ctx = {}

    def can_book(at, data):
        """Kobra Control owns usage here, and every destination has a physical filament to map."""
        if not kx or not kx.get("bookable") or not data["can"]["print"] or data.get("transport") == "rinkhals":
            return False
        model = (profiles.get(data.get("mode_id")) or {}).get("name") or data.get("model")
        if profiles.key(model) != "kobra x" or not all(
                plate["filaments"].get(r["tool"], {}).get("grams", 0) > 0 for r in kx["purge"]):
            return False
        opts = svc.job_options(at)
        return opts["spoolman_report_usage"] is True and bool(clean(opts["spoolman_url"]))

    def build(at, pid=None):
        """The dialog's page for the printer at `at` (again when the user picks another printer in it: the one in use
        then). pid: the saved printer at `at`, when it need not be the one in use."""
        cfg = get_store().effective()
        entry = next((p for p in cfg["printers"] if p["id"] == pid), None) or settings.active(cfg)
        shown_id = entry["id"] if entry else cfg["active_printer"]
        data, names = svc.print_snapshot(at)   # a busy printer: the dialog says so and keeps Print off
        start = printsetup.initial_trays(trays, fils, data["slots"], data["mode"])
        remembered = printsetup.remembered_for(cfg["print_memory"], at) if cfg["remember_print_options"] else {}
        options = printsetup.offered_options(cfg, print_features(at, data), task, remembered)
        units = data.get("ace_units") or []
        auto_feed = all(u.get("auto_feed") for u in units) if units and data.get("transport") != "rinkhals" else None
        ctx.update(host=at, id=shown_id, start=start, options=options, auto_feed=auto_feed)
        # upload_only: Kobra print setup before OrcaSlicer's upload offers storing the file while the printer is busy
        ctx["upload_only"] = upload_only and not data["can"]["print"]
        printer = {"name": entry["name"] if entry else settings.printer_label(cfg.get("printer_name")), "host": at,
                   "state": data["state"],
                   "can_print": data["can"]["print"], "upload_only": ctx["upload_only"], "model": model_of(data),
                   "id": shown_id, "rinkhals": data.get("transport") == "rinkhals",
                   "choices": [{"id": p["id"], "name": p["name"], "address": p["host"] or ("Anycubic Cloud" if p["cloud"] else "")}
                               for p in cfg["printers"]] if entry else []}
        ctx["bookable"] = can_book(at, data)
        shown_job = {**job, "kobra_x": {**kx, "bookable": ctx["bookable"]}} if kx else job
        return printsetup.page_data(printer, shown_job, fils, data, names, start, options, auto_feed,
                                    cfg["remember_print_options"]), data

    page, data = build(host, printer_id)
    answer, data = _show_print_dialog(page, host, cancel_fn, data, build)
    host, start, options, auto_feed = ctx["host"], ctx["start"], ctx["options"], ctx["auto_feed"]
    if isinstance(answer, dict) and not answer.get("cancelled") and answer.get("printer", ctx["id"]) != ctx["id"]:
        raise kobra.KobraError(tr("the printer changed while the print setup was open; nothing was sent"))
    if isinstance(answer, dict) and answer.get("upload_only") and not answer.get("cancelled"):
        if not ctx["upload_only"]:   # offered only while the printer was busy, and never for the agent's Print
            raise printsetup.Cancelled()
        return {"host": host, "upload_only": True, "trays": [], "filaments": [], "task": {}, "auto_feed": None,
                "name": job["name"], "remember": lambda: None, "remember_args": None}
    choice = printsetup.read_answer(answer, fils, data["slots"], data["mode"], start, options, auto_feed)
    ids, described = printsetup.tray_list(choice["trays"], fils, len(trays))
    feed = choice["auto_feed"] if auto_feed is not None and choice["auto_feed"] != auto_feed else None
    args = None if data.get("transport") == "rinkhals" else [
        host, choice["remember"], {o["key"]: choice["task"][o["key"]] for o in options if not o["lock"]}]
    return {"host": host, "trays": ids, "filaments": described, "task": choice["task"], "auto_feed": feed,
            "name": printsetup.task_name(choice["name"], job["name"]),
            "book_purge": ctx["bookable"] and answer.get("book_purge") is True and can_book(host, data),
            "remember": (lambda: remember_choice(*args)) if args is not None else (lambda: None),
            # the same, as data: a choice another OrcaSlicer window takes (keep_setup)
            "remember_args": args}


def remember_choice(host, remember_on, task):
    """After the print started: the "Remember these options" choice, and this printer's options when it is on. task
    holds only the options the user could change: a locked one stays unremembered, so turning its setting on later
    starts it from OrcaSlicer's choice."""
    store = get_store()
    if remember_on is not None:
        store.update({"remember_print_options": remember_on})
    if store.effective()["remember_print_options"]:
        store.update({"print_memory": printsetup.remember(store.effective()["print_memory"], host, task)})


def use_printer(printer_id):
    """Any thread: make the saved printer printer_id the one in use (the tab and the printer agents follow).
    False when there is no such printer."""
    store = get_store()
    try:
        store.update({"active_printer": printer_id}, select=True)
    except settings.PrinterChanged:
        return False
    svc = service()

    def on_ui():   # the presets, OrcaSlicer's permission dialog and the agents belong to the UI thread
        target = _target()
        grant_on_ui_thread(svc, target.override, user=True)
        svc.set_target(target)
        follow_selection()
        return True
    if not on_main("use-printer", on_ui, False):   # the UI thread is busy: the tab follows now, the agents once it is free
        svc.set_target(_target(_last_hints))
        try:
            if _queue_on_main is not None:
                _queue_on_main(lambda: call_safely("follow-selection", follow_selection))
        except Exception as e:
            log("queue_on_main failed: %r" % e)
    svc.publish({"type": "selection_changed"})   # an open tab says hello again: its header and Settings show the pick
    return True


def follow_preset_key(publish):
    """UI thread, a printer preset was just selected: when it goes to the bridge with a saved printer's own key, that
    printer becomes the one in use. Only then: a printer picked in Kobra Control stays until the next selection."""
    try:
        bundle = orca.host.preset_bundle()
        preset = bundle.current_printer_preset()
        value = lambda key: clean(preset.config_value(key)) or clean(bundle.full_config_value(key))   # noqa: E731
        routed = printer_by_api_key(value("printhost_apikey")) if is_bridge_host(value("print_host")) else None
        store = get_store()
        if routed is None or routed["id"] == store.effective()["active_printer"]:
            return
        store.update({"active_printer": routed["id"]}, select=True)
        svc, target = service(publish), _target()   # not use_printer: it waits for the UI thread, which this is
        grant_on_ui_thread(svc, target.override)
        svc.set_target(target)
        follow_selection()
        log("printer preset %s: now using %s" % (preset.name, routed["name"]))
    except Exception as e:   # no preset bundle yet, the printer was just removed, settings not writable
        log("the preset's printer was not selected (%s)" % e)


def _show_print_dialog(page, host, cancel_fn, data, rebuild=None):
    """Open the dialog and wait for its answer on this (job) thread. Returns (answer, the printer's status data the
    window showed last): the answer is checked against the slots the user saw. rebuild(host) -> (page, data): the
    page for another saved printer, when the user picks one in the dialog; the answer then goes to that printer."""
    ui = orca.host.ui
    done, ready, stop = threading.Event(), threading.Event(), threading.Event()
    box, shown = {}, [data]   # shown: one item, the printer data the window shows now
    offline = [False]         # the window shows the printer offline (a read failed)
    at, switch = [host], [None]   # the printer the window is for; the saved printer the user just picked
    made = [None]                 # the pick already made the printer in use: only its page is built again
    current = [page]              # the page the window shows now: sent again when a pick can't be used

    wanted = threading.Event()

    def on_message(msg):
        if not isinstance(msg, dict):
            return
        if msg.get("ready"):
            ready.set()
        if msg.get("refresh"):
            wanted.set()
        if isinstance(msg.get("printer"), str) and rebuild is not None:
            switch[0] = msg["printer"]
            wanted.set()
        if msg.get("open_settings"):   # the Kobra Control tab, when open, switches to Settings
            try:
                service().publish({"type": "show_tab", "tab": "settings"})
            except Exception as e:   # UI thread: nothing may escape
                log("print dialog: Settings not shown (%r)" % e)

    def on_submit(msg):
        box["answer"] = msg
        done.set()

    closing = threading.Event()
    with _open_dialogs_lock:
        _open_dialogs.add(closing)
    html = page_html(get_store().effective()["ui_language"], "print", page)
    window = ui.create_window(html, title=tr("Kobra Control — print setup"), width=560, height=780, on_message=on_message,
                              on_close=done.set, on_submit=on_submit, style=ui.WINDOW_MODAL)

    def refresher():   # slots or state changed on the printer (touchscreen, ACE) show up in the open dialog
        while not stop.is_set():
            asked = wanted.wait(DIALOG_REFRESH)
            if asked:   # cleared only after a wait that saw it: a refresh asked right after a timeout is kept
                wanted.clear()
            if stop.is_set():
                return
            picked = switch[0]
            if picked is not None:
                try:
                    if made[0] == picked or use_printer(picked):
                        made[0] = picked
                        page_now, fresh = rebuild(selected_host())
                        at[0], shown[0], offline[0], current[0] = page_now["printer"]["host"], fresh, False, page_now
                    window.post({"page": current[0]})   # the new printer's, or the same one again (no such printer)
                    switch[0] = None if switch[0] == picked else switch[0]
                except Exception as e:   # not reachable yet: tried again at the next tick, Start print stays off
                    log("print dialog: printer not switched yet (%s)" % e)
                continue
            try:
                fresh, names = service().print_snapshot(at[0])
                last = shown[0]
                slots = printsetup.page_slots(fresh, names)   # stock can change without an ACE change
                if (asked or offline[0] or slots != current[0].get("slots", []) or
                        fresh["slots"] != last["slots"] or fresh["state"] != last["state"] or
                        fresh["can"]["print"] != last["can"]["print"]):
                    update = {"slots": slots, "state": fresh["state"], "can_print": fresh["can"]["print"],
                              "colour_far": printsetup.colour_far(current[0].get("filaments") or [], fresh["slots"])}
                    shown[0] = fresh
                    offline[0] = False
                    current[0] = {**current[0], **update}
                    window.post(update)
            except Exception as e:   # unreachable meanwhile: the window locks Start print until it answers again
                log("print dialog: slots not refreshed (%s)" % e)
                try:
                    offline[0] = True   # the next good read is posted even when nothing else changed
                    window.post({"slots": printsetup.page_slots(shown[0], {}), "state": "offline", "can_print": False})
                except Exception as e2:
                    log("print dialog: not updated (%s)" % e2)

    threading.Thread(target=refresher, name="kobracontrol-print-dialog", daemon=True).start()
    started = time.monotonic()
    try:
        while not done.wait(0.25):
            waited = time.monotonic() - started
            if (cancel_fn and cancel_fn()) or closing.is_set():
                window.close()
                raise printsetup.Cancelled()
            if waited > DIALOG_TIMEOUT:
                window.close()
                raise kobra.KobraError(tr("the print dialog timed out; nothing was sent"))
            if not window.is_open():
                break
            if not ready.is_set() and waited > DIALOG_READY:
                window.close()
                raise kobra.KobraError(tr("the print dialog didn't open (OrcaSlicer was busy); nothing was sent"))
    finally:
        stop.set()
        with _open_dialogs_lock:
            _open_dialogs.discard(closing)
    return box.get("answer"), shown[0]


def call_safely(key, fn, *args):
    """Run a host callback queued to OrcaSlicer's UI thread. Nothing may escape: an exception leaving a queued call
    ends OrcaSlicer (GUI_App::OnExceptionInMainLoop returns false)."""
    try:
        fn(*args)
    except Exception as e:   # pybind's error_already_set arrives as an Exception too; never re-raised
        try:
            log("host callback %s failed: %r" % (key, e))
        except Exception:
            pass


class KobraAgent(pa.PrinterAgentBase):
    """Printer agent `kobracontrol`: Print / Send and the Device tab over the shared service connection."""

    def __init__(self):
        global _agent_seen
        super().__init__()
        _agent_seen = True   # OrcaSlicer makes printer agents only with "Use printer agents instead of print hosts" on
        self._cb = {}
        self._lock = threading.Lock()
        self.selected = ""
        self.dev_id, self.host, self.access_code = "", "", ""
        self._catalog = ([], "")             # (Spooler presets, printer label) for tray ids; the UI thread owns it
        self._profiles = {}                  # Spooler's profiles.json; the push thread owns it
        self._ofd_presets = []               # presets an earlier version installed into its own OFD bundle, for tray ids
        self._catalog_at = 0.0
        self._links = ([], {})               # (spools, {slot: spool id}) the agent read from Spoolman itself
        self._links_busy = threading.Lock()
        self._links_gen, self._links_want = 0, None   # attach() count; (gen, target) of the latest read asked for
        self._user_presets = None            # user_presets(), once read on the UI thread
        self._file_ids = {}                  # (preset file, mtime) -> spooler_bridge.standalone_preset
        self._was_connected = False
        self._preset_model, self._nozzle = "", 0.0   # preset_printer(), read on the UI thread
        self._dirty = threading.Event()
        self._stop = threading.Event()
        self._pusher = None
        self._camera_key = None
        self._camera_refused = set()
        self._job_checks = {}

    def get_name(self):
        return AGENT_NAME

    def get_agent_info(self):
        return pa.AgentInfo(AGENT_ID, AGENT_NAME, VERSION, tr("Anycubic Kobra X, Kobra 3 and Kobra S1 printers over the LAN (MQTT), by kobracontrol"))

    # host callbacks: stored, may be None ------------------------------------------------------------
    def _store(self, key, fn):
        with self._lock:
            self._cb[key] = fn
        return OK

    def set_on_ssdp_msg_fn(self, fn): return self._store("ssdp", fn)
    def set_on_local_connect_fn(self, fn): return self._store("local_connect", fn)
    def set_on_local_message_fn(self, fn): return self._store("local_message", fn)
    def set_on_message_fn(self, fn): return self._store("message", fn)
    def set_on_user_message_fn(self, fn): return self._store("user_message", fn)
    def set_on_printer_connected_fn(self, fn): return self._store("printer_connected", fn)
    def set_on_subscribe_failure_fn(self, fn): return self._store("subscribe_failure", fn)
    def set_server_callback(self, fn): return self._store("server_error", fn)
    def set_queue_on_main_fn(self, fn):
        global _queue_on_main
        _queue_on_main = fn   # also for the Check script's preset read (preset_hints_from_worker)
        return self._store("queue_on_main", fn)

    def _emit(self, key, *args):
        """Call a host callback the way MoonrakerPrinterAgent dispatches: through queue_on_main when set."""
        with self._lock:
            fn, queue = self._cb.get(key), self._cb.get("queue_on_main")
        if fn is None:
            return
        try:
            if queue is not None:
                queue(lambda: call_safely(key, fn, *args))
            else:
                fn(*args)
        except Exception as e:
            log("host callback %s failed: %r" % (key, e))

    def _message(self, payload):
        self._emit("local_message", self.dev_id, json.dumps(payload))

    # discovery and selection --------------------------------------------------------------------------
    def start_discovery(self, start, sending):
        """UI thread. Announces the printer before any connect_printer, as MoonrakerPrinterAgent does, and at once (not
        queued): OrcaSlicer 2.5's select_machine(), which runs right after this, looks the preset's print host up only
        among this agent's machines. An entry saved for that address under another agent (an OctoPrint physical
        printer, a Moonraker preset) stays hidden from it, and a preset with no print host has no entry at all: the
        Device tab shows no printer and Print can't find one. Discovery with that dev_id gives the entry to this agent
        or creates it (DeviceManager::on_machine_alive)."""
        if start:
            self._preset_model, self._nozzle = preset_printer()
            dev_id, host = agent_address((self.dev_id, self.host))
            if host:
                self._announce(dev_id, host)
        return True

    def _announce(self, dev_id, host):
        """MoonrakerPrinterAgent announce_printhost_device: the configured printer, never a network scan. Before the
        printer answers, its type is the preset's model, as MoonrakerPrinterAgent's, never MODEL."""
        view = (_service.view_for(host) if _service is not None else None) or {}
        model = model_of(view, self._preset_model)
        with self._lock:
            fn = self._cb.get("ssdp")
        if fn is not None:
            call_safely("ssdp", fn, json.dumps({
                "dev_name": view.get("printer_name") or model, "dev_id": dev_id or host, "dev_ip": host, "dev_type": orca_model_id(model),
                "dev_signal": "0", "connect_type": "lan", "bind_state": "free", "sec_link": "secure", "ssdp_version": "v1"}))

    def get_user_selected_machine(self):
        return self.selected

    def set_user_selected_machine(self, dev_id):
        self.selected = dev_id or ""
        return OK

    def bind_detect(self, dev_ip, sec_link, detect):
        view = service().view_for(host_of(dev_ip)) or {}
        detect.dev_id = self.dev_id if self.host and self.host == host_of(dev_ip) else dev_ip
        detect.dev_name = view.get("printer_name") or model_of(view, self._preset_model)
        detect.model_id = model_id_of(view, self._preset_model)
        detect.version = view.get("firmware") or ""
        detect.connect_type = "lan"
        detect.bind_state = "free"
        return OK

    # connection -----------------------------------------------------------------------------------------
    def connect_printer(self, params):
        """UI thread: remember the printer, attach to its shared connection (whose own thread does the I/O)."""
        host = selected_host() or host_of(getattr(params, "host", ""))
        if not host or not getattr(params, "dev_id", ""):
            return ERR_INVALID_HANDLE
        sync_language()
        self.dev_id, self.access_code = params.dev_id, getattr(params, "password", "") or ""
        return self.attach(host)

    def attach(self, host):
        """Attach to the shared connection of host (whose own thread does the I/O), leaving the previous one. On the UI
        thread connecting is the user's (the Device tab, a printer picked) and asks again about a refused address;
        OrcaSlicer's printer pool also calls connect_printer on a worker thread on its own, where a refused address is
        not asked about again: OrcaSlicer would only queue another dialog each time."""
        ui = threading.current_thread() is threading.main_thread()
        allowed = grant_on_ui_thread(service(), host, user=ui)
        conn = service().connection(host)   # raises (the cloud is off) before this agent lets go of its printer
        # The user's Yes just now on the UI thread: a connection held since OrcaSlicer refused it (a No in this
        # session, or its own attempt off the UI thread) connects without Try now. Never from the pool's worker
        # thread, nor for an address granted before (no fresh answer), nor for a connection not held by a refusal.
        if ui and allowed and conn.held and conn.denied:
            conn.retry()
        self._preset_model, self._nozzle = preset_printer()   # the push thread can't read presets
        previous = self._detach()
        self.host = host
        _live_agents.add(self)
        self._catalog_at = 0.0   # the first push re-reads Spooler's profiles.json
        self._links = ([], {})   # another printer's links never reach this one's trays
        self._links_gen += 1     # nor a read still running for the previous one (_load_links)
        _storage()               # plugin.storage() answers only inside a callback: cache it for the push thread
        self._refresh_catalog()
        self._was_connected = False
        self._stop = threading.Event()
        self._pusher = threading.Thread(target=self._push_loop, args=(self._stop,), name="kobracontrol-agent",
                                        daemon=True)
        self._pusher.start()
        _use("agent")
        conn.add_listener(self._on_change)
        if previous != host:
            self._release(previous)
        self._dirty.set()
        return OK

    def disconnect_printer(self):
        host = self._detach()
        self.dev_id = self.host = ""
        _live_agents.discard(self)
        self._release(host)
        return OK

    @staticmethod
    def _release(host):
        svc = _service   # only the running service: never start a new one while the plugin unloads
        if host and svc is not None:
            threading.Thread(target=svc.release, args=(host,), name="kobracontrol-release", daemon=True).start()

    def on_load(self):
        note_app_version()   # UI thread: known before the agent's threads announce the printer
        _use("agent")

    def on_unload(self):
        with _open_dialogs_lock:
            for closing in _open_dialogs:
                closing.set()
        self.disconnect_printer()
        _unuse("agent")

    def _detach(self):
        host = self.host
        self._stop.set()
        self._dirty.set()
        if host and _service is not None:
            conn = _service.connections.get(host)
            if conn:
                conn.remove_listener(self._on_change)
        return host

    def _refresh_catalog(self):
        """UI thread, no I/O: re-read Spooler's presets (it adds its own at any time), then the slots' links from
        Spoolman on a thread of their own, so sync from AMS knows them without the tab ever opening."""
        try:
            presets, label = filament_catalog()
            users = _user_presets_safe()
            target = _target()
        except Exception as e:
            log("filament presets not readable (%s); trays show generic presets" % e)
            return
        self._catalog = (presets, label)
        self._ofd_presets = _own_ofd_presets()
        self._user_presets = users
        threading.Thread(target=self._load_links, args=(target, self._links_gen), name="kobracontrol-links",
                         daemon=True).start()

    def _load_links(self, target, gen=None):
        """One read at a time; a read asked for while one runs is done right after it. A read started before the
        agent attached to another printer is dropped (review r4: it filled the new printer's trays)."""
        if gen is not None and gen != self._links_gen:
            return   # asked before the agent attached to another printer: that one's own read is asked for
        self._links_want = (self._links_gen, target)
        while self._links_busy.acquire(blocking=False):
            try:
                want = self._links_want
                # Only the running service, for an attached agent: a read let go after unload (a late thread, a
                # queued catalog re-read) never starts a new service nor asks Spoolman.
                svc = _service if self.host else None
                try:
                    links = svc.links_for(want[1]) if svc is not None else None
                except Exception as e:   # Spoolman down: keep the last links
                    log("Spoolman links for the Device tab not read (%s)" % e)
                    links = None
                if links is not None and want[0] == self._links_gen:
                    self._links = links
            finally:
                self._links_busy.release()
            if self._links_want is want:
                return

    def _bound_spools(self):
        """{slot global_index: Spoolman spool} for this printer's slots linked to spools: the tab's (up to date
        with every link made there) when it shows this printer, else the agent's own read."""
        svc = _service
        spools, bindings = self._links
        if svc is not None:
            with svc.lock:
                if svc.target and svc.target.host == self.host and svc.spools:
                    spools, bindings = list(svc.spools), dict(svc.bindings)
        by_id = {s["id"]: s for s in spools}
        return {g: by_id[sid] for g, sid in bindings.items() if sid in by_id}

    def _preferred(self):
        """preferred(slot) for bambu.push_status: {"id", "type"}: the preset the slot card shows (slot_match: the
        spool's own preset, one picked by hand, Spooler's, else the Generic one) and the material it is matched on,
        the linked Spoolman spool's when it names one (the ACE says "PLA" for any spool without a tag)."""
        now = time.time()
        if not 0 <= now - self._catalog_at < CATALOG_EVERY:   # this thread may read files, not presets; also a clock set back
            self._catalog_at = now
            # profiles.json is plain file I/O owned by this thread: it never waits for the UI queue. _storage() is
            # cached by connect_printer (plugin.storage() answers only inside a callback).
            self._profiles = spooler_bridge.read_json(spooler_bridge.data_dir(_storage()), spooler_bridge.PROFILES_FILE) or {}
            with self._lock:
                queue = self._cb.get("queue_on_main")
            if queue is not None:
                queue(lambda: call_safely("filament catalog", self._refresh_catalog))
        bound = self._bound_spools()
        presets, label = self._catalog
        profiles = self._profiles
        # A preset picked by hand on a slot card (matches.json) comes after the spool's own link, before Spooler's.
        stores = spooler_bridge.load_stores(spooler_bridge.match_paths(_storage())[0])
        ctx = spooler_bridge.match_context(presets, label, self._user_presets, profiles, stores, self._file_ids, log, self._ofd_presets)
        return lambda slot: tray_pick(ctx, slot, bound.get(slot["global_index"]), self._linked_id)

    def _linked_id(self, spool):
        """The filament_id of the user preset a spool names in Spoolman (orca_filament_preset), or "" to keep the
        usual id. A name that isn't a compatible user preset is reported once a session."""
        name, users = (spool or {}).get("orca_preset"), self._user_presets
        if not name or users is None:
            return ""
        preset, problem = spooler_bridge.find_user_preset(name, users)
        if preset is None:
            self._preset_notice(name, problem)
            return ""
        _preset_notices.discard(name)   # usable again: a later break warns again
        return spooler_bridge.cached_standalone_id(preset, self._file_ids, log)   # read once per file version

    @staticmethod
    def _preset_notice(name, problem):
        if name in _preset_notices:
            return
        _preset_notices.add(name)
        if problem == "ambiguous":
            text = tr('Spoolman names the filament preset "%s", which matches several of your presets in OrcaSlicer '
                      'when upper and lower case are ignored. Its slot keeps the usual preset.') % name
        else:
            text = tr('Spoolman names the filament preset "%s", which isn\'t one of your own presets for this printer '
                      'in OrcaSlicer. Its slot keeps the usual preset.') % name
        log(text)
        if _service is not None:
            _service.publish({"type": "notice", "text": text})

    def _on_change(self, conn):   # the connection's threads: no I/O, no host calls here
        self._dirty.set()

    def _push_loop(self, stop):
        while not stop.is_set():
            self._dirty.wait(5.0)
            self._dirty.clear()
            if stop.is_set():
                return
            try:
                self._push()
            except Exception as e:   # one bad sample must not end the Device tab's status for the session
                log("Device tab status push failed: %r" % e)
            stop.wait(PUSH_EVERY)

    def _external_trays(self, host, trays):
        """trays with the external spool (bambu.VIRTUAL_TRAY) as the spool holder slot it stands for (the one the
        status push shows there, bambu.external_slot), -1 when there is none any more."""
        if bambu.VIRTUAL_TRAY not in trays:
            return trays
        view = service().view_for(host)
        slot = bambu.external_slot(status_data(view)[0]["slots"], self._preferred()) if view else None
        tray = ace.tray_id(slot) if slot else -1
        return [tray if t == bambu.VIRTUAL_TRAY else t for t in trays]

    def _push(self):
        svc = _service   # only the running service: a push let go after unload never starts a new one
        view = svc.view_for(self.host) if svc is not None else None
        if view is None:
            return
        if view["connected"] and not self._was_connected:
            # MoonrakerPrinterAgent perform_connection_async: ConnectStatusOk, then printer_connected. Like it,
            # failures are not reported (the host would drop the machine object); the status shows offline.
            self._emit("local_connect", CONNECT_OK, self.dev_id, "0")
            self._emit("printer_connected", self.dev_id)
        self._was_connected = view["connected"]
        if not view["connected"]:
            return
        data, _ = status_data(view)
        # Before the printer's first box report its feeders are unknown: no "ams" at all, not the one-spool
        # fallback a printer without an ACE gets (that showed one tray of an ACE holding four).
        unknown = not view.get("boxes_reported") and view.get("transport") != "cloud"
        self._message(bambu.push_status(view, None if unknown else data["slots"], data["mode"], data["limits"]["nozzle_max"],
                                          data["limits"]["bed_max"], self._preferred(),
                                          model_id_of(view, self._preset_model), self._nozzle))

    # commands -------------------------------------------------------------------------------------------
    def send_message(self, dev_id, json_str, qos, flag):
        return self.send_message_to_printer(dev_id, json_str, qos, flag)

    def send_message_to_printer(self, dev_id, json_str, qos, flag):
        command = bambu.parse_command(json_str)
        kind = command["kind"]
        if kind == "invalid":
            return ERR_INVALID_RESULT
        if kind == "unsupported":
            return bambu.UNSUPPORTED
        view = service().view_for(self.host) if self.host else None
        if kind == "get_version":
            self._message(bambu.version_reply((view or {}).get("firmware"), model_of(view)))
            return OK
        if kind == "get_access_code":
            self._message(bambu.access_code_reply(self.access_code))
            return OK
        if kind == "pushall":
            self._dirty.set()
            return OK
        if kind == "noop":
            if command.get("gcode"):
                self._message(bambu.gcode_reply(command, "G90 \n", True))
            return OK
        if not view or not view["connected"]:
            return ERR_CONNECT
        flag_for = {"pause": "pause", "resume": "resume", "stop": "stop", "home": "move", "move": "move",
                    "set_temp": "heat", "slot_feed": "feed", "slot_retract": "feed", "slot_set": "feed"}
        if kind in flag_for and not can_flags(view)[flag_for[kind]]:
            log("Device tab %s refused: the printer is %s" % (kind, view["state"]))
            return ERR_INVALID_HANDLE
        if kind == "slot_retract" and "tray" not in command and status_data(view)[0]["loaded_slot"] < 0:
            log("Device tab unload refused: %s" % NOTHING_LOADED)
            return ERR_INVALID_HANDLE
        threading.Thread(target=self._run_command, args=(self.host, command, json_str), name="kobracontrol-device",
                         daemon=True).start()
        return OK

    def _run_command(self, host, command, json_str):
        kind, args = command["kind"], {k: v for k, v in command.items() if k not in ("kind", "seq", "gcode")}
        svc, ok = service(), False
        try:
            if "tray" in args:
                data, _ = status_data(svc.view_for(host))
                slot = ace.slot_for_tray(args.pop("tray"), data["slots"])
                if slot is None:
                    raise ValueError("no such tray")
                args["slot"] = slot["global_index"]
            svc.call(host, kind, **args)
            ok = True
        except Exception as e:
            log("Device tab %s failed: %s" % (kind, e))
        if command.get("gcode"):
            param = _parse_json(json_str, {}).get("print", {}).get("param", "")
            self._message(bambu.gcode_reply(command, param, ok))
        self._dirty.set()

    # jobs (job threads: blocking is fine) ------------------------------------------------------------------
    def _job_host(self, params):
        """The saved printer in use (Settings > Printers, also chosen in the print setup), else the printer the job
        names (PrintParams.dev_ip, as OrcaSlicer's Multi-device tab sends it), else the connected one: never the
        connected printer for a job that names another."""
        return selected_host() or host_of(getattr(params, "dev_ip", "")) or self.host

    def _job_check(self, params, verified=None):
        """PrintJob and SendJob call twice on the same native worker with different filenames.
        Consume its check once, without applying a check-only request to another machine."""
        worker = threading.get_ident()
        address = getattr(params, "dev_id", ""), getattr(params, "dev_ip", "")
        with self._lock:
            if verified is not None:
                self._job_checks[worker] = address, verified
                return None
            prior = self._job_checks.pop(worker, None)
        return prior[1] if prior and prior[0] == address else None

    @staticmethod
    def _progress(update_fn):
        last = [-1]

        def progress(sent, total):
            pct = int(sent * 100 / total) if total else 100
            if update_fn and pct != last[0]:
                last[0] = pct
                update_fn(STAGE_UPLOAD, pct, tr("Uploading G-code..."))
        return progress

    @staticmethod
    def _fail(update_fn, code, error):
        log("job failed (%d): %s" % (code, error))
        if update_fn:
            update_fn(STAGE_ERROR, code, str(error))
        return code

    def start_send_gcode_to_sdcard(self, params, update_fn, cancel_fn, wait_fn):
        sync_language()
        host = self._job_host(params)
        checked = self._job_check(params)
        if getattr(params, "project_name", "") == "verify_job":   # PrintJob.cpp: a connectivity check only
            try:
                if cancel_fn and cancel_fn():
                    return ERR_CANCELED
                service().ready(host)
                if cancel_fn and cancel_fn():
                    return ERR_CANCELED
                self._job_check(params, host)
                return OK
            except kobra.Cancelled:
                return ERR_CANCELED
            except Exception as e:
                log("verify: %s" % e)
                return ERR_CONNECT
        if checked is not None and checked != host:
            return self._fail(update_fn, ERR_SG_UPLOAD, tr("the selected printer changed; nothing was sent to it"))
        if update_fn:
            update_fn(STAGE_CREATE, 0, tr("Preparing..."))
        # A .3mf member is deflated: reaching its tail decompresses all of it once (about 0.1 s for 72 MB on a laptop).
        warnings = service().check_gcode(params.filename, getattr(params, "plate_index", 1))
        if cancel_fn and cancel_fn():
            return ERR_CANCELED
        warn(warnings)
        try:
            service().send_file(host, params.filename, clean(params.project_name) or clean(params.task_name),
                                getattr(params, "plate_index", 1), self._progress(update_fn), cancel_fn)
        except kobra.Cancelled:
            return ERR_CANCELED
        except Exception as e:
            return self._fail(update_fn, ERR_SG_UPLOAD, e)
        if update_fn:
            update_fn(STAGE_FINISHED, 100, finished_line(tr("File uploaded"), warnings))
        return OK

    def start_local_print(self, params, update_fn, cancel_fn):
        sync_language()
        checked = self._job_check(params)
        if update_fn:
            update_fn(STAGE_CREATE, 0, tr("Preparing..."))
        if cancel_fn and cancel_fn():
            return ERR_CANCELED
        host = self._job_host(params)
        options = get_store().effective()
        if checked is not None and checked != host and not options["print_dialog"]:
            return self._fail(update_fn, ERR_LP_PUBLISH, tr("the selected printer changed; nothing was sent to it"))
        path = params.dst_file if getattr(params, "dst_file", "") and os.path.exists(params.dst_file) else params.filename
        trays, filaments = job_filaments(params)
        plate_index = getattr(params, "plate_index", 1)
        plate = printsetup.plate_summary(path, plate_index)
        try:   # a mixed project's virtual slots have no tray, and with no dialog every physical one the slice used needs one
            trays = printsetup.physical_trays(trays, plate, not options["print_dialog"])
        except kobra.KobraError as e:
            return self._fail(update_fn, ERR_LP_PUBLISH, e)
        trays = self._external_trays(host, trays)
        name = clean(params.project_name) or clean(params.task_name)
        task = job_task(params, options)
        if options["print_dialog"]:
            try:
                if update_fn:
                    update_fn(STAGE_CREATE, 0, tr("Choose the slots and options in the Kobra Control window..."))
                choice = ask_print(name, plate_index, plate, host, trays, filaments, task, cancel_fn)
            except printsetup.Cancelled:
                return ERR_CANCELED
            except Exception as e:
                return self._fail(update_fn, ERR_LP_PUBLISH, e)
            trays, filaments, task, name = choice["trays"], choice["filaments"], choice["task"], choice["name"]
            host = choice["host"]   # the printer picked in the dialog, when another than the one it opened for
        else:
            choice = None   # OrcaSlicer's choice as is: print_job still refuses another material and a busy printer
        warnings = service().check_gcode(path, getattr(params, "plate_index", 1))   # see start_send_gcode_to_sdcard
        if cancel_fn and cancel_fn():
            return ERR_CANCELED
        warn(warnings)
        stage = ["prepare"]

        def on_stage(name):
            stage[0] = name
            if update_fn:
                update_fn(STAGE_UPLOAD if name == "upload" else STAGE_SENDING, 0,
                          tr("Uploading G-code...") if name == "upload" else tr("Starting print..."))
        try:
            service().print_job(host, path, getattr(params, "plate_index", 1),
                                name, trays, filaments, task,
                                self._progress(update_fn), cancel_fn, on_stage,
                                auto_feed=choice["auto_feed"] if choice else None,
                                notice=lambda text: update_fn and update_fn(STAGE_SENDING, 0, text))
        except kobra.Cancelled:
            return ERR_CANCELED
        except Exception as e:
            code = {"upload": ERR_LP_UPLOAD, "start": ERR_LP_PUBLISH}.get(stage[0], ERR_LP_PUBLISH)
            return self._fail(update_fn, code, e)
        if choice:
            try:
                choice["remember"]()
            except Exception as e:   # the print runs; only the remembered options are lost
                log("print setup: options not remembered (%s)" % e)
        if update_fn:
            update_fn(STAGE_FINISHED, 100, finished_line(tr("Print started"), warnings))
        return OK

    def start_local_print_with_record(self, params, update_fn, cancel_fn, wait_fn):
        return self.start_local_print(params, update_fn, cancel_fn)

    def start_print(self, params, update_fn, cancel_fn, wait_fn):
        return bambu.UNSUPPORTED   # Both LAN and Anycubic Cloud use OrcaSlicer's local-print callback.

    def start_sdcard_print(self, params, update_fn, cancel_fn):
        """A file already on the printer (OrcaSlicer's file manager). With "Show print setup before sending" on, Kobra
        print setup asks which slot each filament prints from, as for Print; else the loaded slots, as before."""
        sync_language()
        if cancel_fn and cancel_fn():
            return ERR_CANCELED
        name = os.path.basename(clean(getattr(params, "dst_file", "")) or clean(params.filename))
        host = self._job_host(params)
        svc = service()
        original, generation = host, svc.generation
        on_cloud = bool(cloud.printer_id(host))

        def cancelled():
            if cancel_fn and cancel_fn():
                return True
            if on_cloud and (svc.generation != generation or self._job_host(params) != original):
                raise kobra.KobraError(tr("the selected printer changed; nothing was sent to it"))
            return False

        trays, filaments = job_filaments(params)
        trays = self._external_trays(host, trays)
        task = job_task(params, get_store().effective())
        choice = None
        try:
            # OrcaSlicer gives us a name only. Bind the account, printer and unique file before asking.
            revision = svc.ready(host).printer.file_reference(name) if on_cloud else None
            if cancelled():
                return ERR_CANCELED
            if get_store().effective()["print_dialog"]:
                if update_fn:
                    update_fn(STAGE_CREATE, 0, tr("Choose the slots and options in the Kobra Control window..."))
                choice = ask_print(name, getattr(params, "plate_index", 1), self._file_plate(host, name), host, trays,
                                   filaments, task, cancel_fn)
                trays, filaments, task, host = choice["trays"], choice["filaments"], choice["task"], choice["host"]
            if cancelled():
                return ERR_CANCELED
            if host != original and (on_cloud or cloud.printer_id(host)):
                raise kobra.KobraError(tr("the selected printer changed; nothing was sent to it"))
            chosen = {"trays": trays, "filaments": filaments} if choice else {}   # without it, the loaded slots as before
            svc.call(host, "file_print", name=name, revision=revision, cancelled=cancelled, **chosen, **task)
        except (printsetup.Cancelled, kobra.Cancelled):
            return ERR_CANCELED
        except Exception as e:
            return self._fail(update_fn, ERR_LP_PUBLISH, e)
        if choice:
            try:
                choice["remember"]()
            except Exception as e:   # the print runs; only the remembered options are lost
                log("print setup: options not remembered (%s)" % e)
        if update_fn:
            update_fn(STAGE_FINISHED, 100, tr("Print started"))
        return OK

    @staticmethod
    def _file_plate(host, name):
        """printsetup.printer_file_plate for a file on the printer: its file details when the printer has them."""
        try:
            details = service().call(host, "file_details", name=name)
        except Exception as e:   # no details (a file only listed, a refused read): the slots' tools are offered
            log("file details of %s not read (%s)" % (name, e))
            details = {}
        data, _ = service().print_snapshot(host)
        return printsetup.printer_file_plate(details, data["slots"], data["mode"])

    # no binding or certificates on this printer -------------------------------------------------------------
    def check_cert(self): return OK
    def install_device_cert(self, dev_id, lan_only): return None
    def ping_bind(self, ping_code): return OK
    def bind(self, dev_ip, dev_id, dev_model, sec_link, timezone, improved, update_fn): return OK
    def unbind(self, dev_id): return OK
    def request_bind_ticket(self): return (OK, "")

    # filaments and camera ------------------------------------------------------------------------------------
    def get_filament_sync_mode(self):
        return pa.FilamentSyncMode.Subscription

    def fetch_filament_info(self, dev_id, sync_mode=None):
        self._dirty.set()
        return True

    def _camera_url(self):
        view = service().view_for(self.host) if self.host else None
        # only a stream on the printer itself: a cloud printer's is Rinkhals' at its LAN address (cloud.CloudConnection)
        host = (view or {}).get("rinkhals_host") or self.host
        return camera_url_for(view, host, log, self._camera_refused, connection.camera_override(service().target, self.host),
                              resolve=lambda name: connection.resolve_host(name, timeout=0))   # maybe the UI thread: no DNS wait

    def get_camera_stream_mode(self):
        """By the URL's scheme: the Kobra X (firmware 2.0.2.8) reports http://<ip>:18088/live/<token>. OrcaSlicer
        plays http, https and rtsp alike through its ffmpeg backend (MediaPlayCtrl.cpp:402, wxMediaCtrl3.cpp:358-383)."""
        scheme = self._camera_url().split("://", 1)[0].lower()
        return {"http": pa.CameraStreamMode.HTTP, "https": pa.CameraStreamMode.HTTPS,
                "rtsp": pa.CameraStreamMode.RTSP}.get(scheme, pa.CameraStreamMode.None_)

    def get_camera_url(self):
        return self._camera_url()   # a getter never sends anything; the stream starts in command_start_camera

    def command_start_camera(self, dev_id):
        """video/startCapture (Kobralink starts the stream before reading it), once per stream URL."""
        conn = service().connections.get(self.host) if self.host else None
        printer = conn.printer if conn else None   # read once: the loop may replace the session meanwhile
        if printer is None or not conn.connected:
            return ERR_CONNECT
        key = (self.host, conn.view()["camera_url_rev"], id(printer))
        if key != self._camera_key:
            self._camera_key = key
            threading.Thread(target=printer.start_camera, name="kobracontrol-capture", daemon=True).start()
        return OK


# ====================================================================== scripts

class CheckConnection(orca.script.ScriptPluginCapabilityBase):
    def get_name(self):
        return "Check printer connection"

    def execute(self):
        # Scripts run on a worker thread of their own (OrcaSlicer docs/HLSD/python-plugin-async-bridge.md, "Per-
        # invocation worker and loop"), never on the UI thread; still, the whole check is bounded to 20 s.
        sync_language()
        try:
            svc = service()
            if svc.target is None:
                svc.set_target(_target(preset_hints_from_worker(svc)))
            deadline = time.monotonic() + CHECK_SECONDS
            host = svc.wait_located(CHECK_SECONDS).host
            conn = svc.ready(host, timeout=max(1.0, deadline - time.monotonic()))
        except locate.NotFound as e:
            text = tr("Couldn't reach the printer: %s") % e
            if e.pending or e.candidates:   # only the tab can ask OrcaSlicer about them or let the user choose
                text += " " + tr("Open the Kobra Control tab to allow or choose the printer.")
            return orca.ExecutionResult.skipped(text)
        except Exception as e:
            return orca.ExecutionResult.skipped(" ".join([tr("Couldn't reach the printer: %s") % e] + preset_gcode_warnings()))
        view = conn.view()
        data, _ = status_data(view)
        loaded = ", ".join("S%d %s" % (s["global_index"] + 1, s["type"] or "?") for s in data["slots"] if s["status"] == 5)
        return orca.ExecutionResult.success(" ".join([tr("%s at %s (firmware %s), %s. %s") % (
            view["printer_name"] or model_of(view), host, view["firmware"] or "?", tr(view["state"]), loaded or tr("No filament loaded."))]
            + preset_gcode_warnings()))


class FindCertificate(orca.script.ScriptPluginCapabilityBase):
    def get_name(self):
        return "Find Anycubic certificate"

    def execute(self):
        sync_language()
        folder = cert_dir()
        if not folder:
            return orca.ExecutionResult.skipped(tr("No storage folder to keep the certificate in."))
        try:
            found = find_and_save_certificate(folder)
        except (certs.CertError, OSError) as e:
            return orca.ExecutionResult.skipped(tr("No Anycubic Slicer certificate: %s") % e)
        if _service is not None:
            for conn in list(_service.connections.values()):
                conn.retry()
        return orca.ExecutionResult.success(tr("Anycubic Slicer certificate saved (found in %s).") % found.source)


@orca.plugin
class KobraControl(orca.base):
    def register_capabilities(self):
        settings.WRITES_ALLOWED = False   # nothing is written before the permissions are asked for
        try:
            self._register()
        finally:
            settings.WRITES_ALLOWED = True

    def _register(self):
        global _mesh, _guide, _fresh
        folder = _storage()
        _fresh = _fresh_install(folder)   # read before anything is written
        sync_language(False)
        root = peers.data_root(folder)   # not mesh.data_root: a checkout in an orca_plugins folder is no data folder
        _mesh = mesh.Mesh("kobracontrol", "Kobra Control", VERSION, root, foundation=FOUNDATION, log=log)
        try:   # the guide is a help: never in the way of the plugin itself
            _guide = make_guide() if folder else None
        except Exception as e:
            log("setup guide not available (%r)" % (e,))
            _guide = None
        hosts = known_hosts()
        _granted.update(hosts)
        try:   # the upload bridge listens on 127.0.0.1: asked for at load only when it is on
            local = ["http://" + bridge.HOST] if get_store().effective()["bridge_enabled"] else []
        except Exception:
            local = []
        # Network I/O runs on the plugin's own threads. fs_read: OrcaSlicer's per-user temp folder, where Print and
        # Send hand over the sliced .3mf (the certificate is read from the plugin's own package, which needs no
        # grant; Anycubic Slicer Next's folders are read only when the user asks, and asked for then). network:
        # every printer address known now and the SSDP multicast group the network search sends to (a canonical
        # http://host grant also covers raw sockets to that host); a printer found later is asked for on first
        # contact.
        try:   # web access binds to its address (OrcaSlicer audits socket.bind): asked for at load only when it is on
            cfg = get_store().effective()
            local += ["http://" + cfg["web_bind"]] if cfg["web_enabled"] else []
        except Exception:
            pass
        network = [http_origin(h) for h in hosts] + ["http://" + locate.SSDP_GROUP] + local + spoolman_grants()
        try:   # a user-set camera stream on another host (go2rtc, a proxy); the printer's own host is already here
            network += camera_origins(get_store().effective())
        except Exception as e:
            log("camera stream not asked for at load (%s)" % e)
        try:   # Anycubic Cloud's hosts only while it is on (opt-in)
            network += ["https://" + h for h in cloud_hosts()] if get_store().effective()["cloud_enabled"] else []
        except Exception:
            pass
        grants = {"threading": True, "fs_read": job_read_grants() + model_profile_grants(), "network": list(dict.fromkeys(network))}
        try:   # tools: project filament colours and slot count, on an OrcaSlicer that has orca.host.tools
            orca.request_permissions(**grants, tools=True)
        except TypeError:   # OrcaSlicer 2.5: no such permission; Sync to project sets the presets only
            orca.request_permissions(**grants)
        # From here on the mesh and the guide may write: joined with this window's LAN printers, the guide opened once
        # after a new install (needs_setup). A new storage folder first takes an earlier install's saved printers
        # (written only now; their addresses were not in the load-time request, so OrcaSlicer asks on first contact).
        if _fresh:
            try:
                _fresh = not carryover.recover(folder, log)
            except OSError as e:
                log("settings of an earlier install not carried over (%s)" % e)
        _mesh.ready()
        _mesh.join(caps={"printers": {"v": 1, "family": "kobra-lan"}}, page={"kind": "tab"},
                   wizard={"done": bool(_guide and _guide.state().get("done")), "version": guide.VERSION})
        if _guide is not None:
            if _fresh and GUIDE_AFTER_INSTALL:   # only a new install can need it: no waiting thread for anyone else
                _guide.activate(needs_setup)
            _guide.ready()
        orca.register_capability(KobraAgent)
        orca.register_capability(KobraControlPage)
        orca.register_capability(KobraPrintSetup)
        orca.register_capability(CheckConnection)
        orca.register_capability(SyncSlotsToProject)
        orca.register_capability(FindCertificate)
        orca.register_capability(SetUpKobraControl)

