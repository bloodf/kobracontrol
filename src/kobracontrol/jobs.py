"""OrcaSlicer's Print and Send for the printer agent: the plate's G-code out of the sliced .3mf, the upload,
and print/start with the trays the user chose. Mixed into service.Service, which provides connection(),
_data(conn), log, job_options and remember_job (usage.UsageMixin). Free of the `orca` module."""

import contextlib
import math
import os
import re
import secrets
import threading
import time
import types
import xml.etree.ElementTree as ET
import zipfile

import ace
import printsetup
import bridge
import connection
import gcode_check
import kobra
import rinkhals
from i18n import lazy, tr

CONNECT_WAIT = 10.0             # s a print job waits for the session
GCODE_MAX = 1024 ** 3           # BAMBU_NETWORK_ERR_PRINT_LP_FILE_OVER_SIZE: 1 GB
SLICE_INFO_MAX = 8 * 1024 * 1024 # Metadata/slice_info.config read only up to this declared size
PENDING_TTL = 600.0             # s an Upload-and-Print from the bridge waits for Start in the tab
GONE = lazy("that print request is no longer waiting; nothing was started")


def remote_name(name):
    """A printer file name from a job name: safe characters only, ending in .gcode."""
    base = str(name or "")
    base = re.sub(r"(\.(gcode|3mf))+$", "", base, flags=re.I)   # PrintJob sends "<name>.gcode.3mf"
    base = re.sub(r"[^\w .()+-]", "_", base)[:120].strip(" .") or "kobracontrol"   # cut, then strip (KBR-041)
    return base + ".gcode"


DENIED_READ = lazy("OrcaSlicer did not let kobracontrol read the sliced file %s. Allow kobracontrol to read %s in "
               "Plugins > Permissions, then print again.")


def _open_job_file(path):
    try:
        return open(path, "rb")
    except PermissionError:   # OrcaSlicer's audit hook: no read grant for this folder (never "not a zip")
        raise kobra.KobraError(tr(DENIED_READ) % (path, os.path.join(os.path.dirname(path), "*")), code="denied") from None
    except OSError as e:
        raise kobra.KobraError(tr("cannot read the sliced file %s (%s)") % (path, e.strerror or e)) from None


@contextlib.contextmanager
def plate_source(path, plate_index=1):
    """(readable binary file, size, {filament index: grams}) for a sliced .3mf (its Metadata/plate_<n>.gcode
    member, streamed straight from the archive) or a plain .gcode file. No temporary file is written: OrcaSlicer
    denies file creation outside the plugin's storage on a job thread. The member is chosen by its exact name and
    its declared size is checked before anything is read."""
    with _open_job_file(path) as raw:
        if not zipfile.is_zipfile(raw):
            raw.seek(0)
            if raw.read(4) == b"PK\x03\x04" or path.lower().endswith(".3mf"):   # a damaged archive is never G-code
                raise kobra.KobraError(tr("the sliced file is damaged: slice it again"))
            raw.seek(0)
            size = os.fstat(raw.fileno()).st_size
            if size > GCODE_MAX:
                raise kobra.KobraError(tr("the G-code is larger than 1 GB"))
            yield raw, size, {}
            return
        plate = int(plate_index) if str(plate_index).isdecimal() and int(plate_index) > 0 else 1
        with zipfile.ZipFile(raw) as z:
            try:
                info = z.getinfo("Metadata/plate_%d.gcode" % plate)
            except KeyError:
                raise kobra.KobraError(tr("the sliced file has no G-code for plate %d: slice it first") % plate) from None
            if info.file_size > GCODE_MAX:
                raise kobra.KobraError(tr("the G-code is larger than 1 GB"))
            weights = _plate_weights(z, plate)
            with z.open(info) as member:
                yield member, info.file_size, weights


def _plate_weights(z, plate):
    """{0-based project filament index: grams} from Metadata/slice_info.config, {} when absent. A mixed project's virtual
    slots are left out: their share is in their components' grams, and no tray of theirs exists to book it to."""
    try:
        info = z.getinfo("Metadata/slice_info.config")
        if info.file_size > SLICE_INFO_MAX:   # declared size checked before reading; larger counts as absent
            return {}
        root = ET.fromstring(z.read(info))
    except (KeyError, ET.ParseError, zipfile.BadZipFile, ValueError, RecursionError):
        return {}
    for p in root.iter("plate"):
        index = next((m.get("value") for m in p.iter("metadata") if m.get("key") == "index"), None)
        if index == str(plate):
            out, virtual = {}, {*printsetup.zip_virtual(z), *printsetup.mixed_ids(p)}
            for f in p.iter("filament"):
                try:
                    grams = float(f.get("used_g") or 0)
                    n = int(f.get("id")) - 1
                    if math.isfinite(grams) and grams >= 0 and n not in virtual:   # NaN, inf or negative is never booked (KBR-022)
                        out[n] = grams
                except (TypeError, ValueError):
                    continue
            return out
    return {}


PRINT_OPTIONS = ("auto_leveling", "vibration_compensation", "flow_calibration", "timelapse")


def supported_task(view, task):
    """The print options, with the ones the printer does not take turned off. On the LAN those info/report
    `features` marks unsupported (a printer that has not reported its features yet keeps the user's choice); over
    Anycubic Cloud every one its print options do not list (cloud.CloudConnection.view); through Rinkhals all."""
    features = view.get("features") or {}
    transport = view.get("transport")
    task = dict(task or {})
    for option, feature in printsetup.FEATURES.items():
        if transport == "rinkhals" or (features.get(feature) is not True if transport == "cloud"
                                       else features.get(feature) is False):
            task[option] = False
    return task


class JobsMixin:
    @staticmethod
    def _check_cancelled(cancelled):
        if cancelled and cancelled():
            raise kobra.Cancelled(tr("print cancelled; the file stays on the printer"))

    def ready(self, host, timeout=CONNECT_WAIT):
        """The connected Connection for `host`, waiting up to timeout; KobraError when it does not connect."""
        conn = self.connection(host)
        if not conn.connected:
            conn.retry()
            conn.wait_connected(timeout)
        if not conn.connected or conn.printer is None:
            cls = connection.NoCertificate if conn.no_certificate else kobra.KobraError
            raise cls(conn.error or tr("the printer at %s did not answer") % host)
        return conn

    def _upload(self, conn, filename, source, size, progress, cancelled, keep=False, printer=None):
        """keep: the file is stored, not printed now; over Anycubic Cloud it goes into the account's storage (listed
        in Files) instead of a temporary upload only a print right after it can use."""
        printer = printer or conn.printer
        view = conn.view()
        upload_url = view["upload_url"]
        if not upload_url:
            printer.query_info()
            upload_url = conn.view()["upload_url"]
        if not upload_url:
            raise kobra.KobraError(tr("the printer has not announced its upload address yet; try again"))
        cloud = view.get("transport") == "cloud"
        extra = {"keep": True} if keep and cloud else {}
        result = printer.upload(filename, source, upload_url, size=size, progress=progress, cancelled=cancelled, **extra)
        return result["cloud_file"] if cloud else None

    def check_gcode(self, path, plate_index=1):
        """Translated warnings about the job's G-code (gcode_check.inspect), each logged. Read-only and never
        fails: a file that can't be read gives [] here and its error from the upload."""
        try:
            with plate_source(path, plate_index) as (source, size, _):
                found = gcode_check.inspect(source, size)
        except Exception as e:
            self.log("kobracontrol: G-code not checked: %s" % e)
            return []
        warnings = [tr(text) for text in found]
        for text in warnings:
            self.log("kobracontrol: G-code check: " + text)
        return warnings

    # The skip preview's outlines (GitHub #205), per (host, printer file name), read from the G-code as it is sent.
    # ponytail: kept in memory only: after an OrcaSlicer restart a running print's objects are listed without outlines;
    # store them beside the ledger if that matters.
    object_shapes = {}
    SHAPES_KEPT = 50

    def _learn_objects(self, host, path, plate_index, filename, now=False):
        """On its own thread: the config block's bed is at the end, and reaching it inflates a whole .3mf member. Never
        fails a print: a G-code that can't be read just has no outlines. now: on the calling thread, for a caller that
        removes `path` right after (the bridge: Windows can't remove a file another thread holds open, KBR-001)."""
        if now:
            return self._read_objects(host, path, plate_index, filename)
        threading.Thread(target=self._read_objects, args=(host, path, plate_index, filename), daemon=True,
                         name="kobracontrol-objects").start()

    def _read_objects(self, host, path, plate_index, filename):
        try:
            with plate_source(path, plate_index) as (source, size, _):
                found = gcode_check.objects(source, size)
        except Exception as e:
            self.log("kobracontrol: object outlines not read: %s" % e)
            found = {"shapes": {}}
        with self.lock:
            kept = {k: v for k, v in self.object_shapes.items() if k != (host, filename)}
            if found["shapes"]:
                kept[(host, filename)] = found
            self.object_shapes = dict(list(kept.items())[-self.SHAPES_KEPT:])

    def send_file(self, host, path, name, plate_index=1, progress=None, cancelled=None):
        """Upload only (OrcaSlicer's Send): the plate's G-code goes to the printer's storage; returns its name."""
        conn = self.ready(host)
        with conn.start_lock:
            return self._send(conn, path, name, plate_index, progress, cancelled, keep=True)[0]

    def _send(self, conn, path, name, plate_index=1, progress=None, cancelled=None, keep=False, outlines_now=False):
        """With the printer's start lock held, return (name, bytes sent, cloud file or None). keep: stored, not
        printed right after (_upload). outlines_now: read the outlines before returning (_learn_objects)."""
        host, printer = conn.host, conn.printer
        filename = remote_name(name or os.path.basename(path))
        data = self._data(conn)
        if data["state"] in ("printing", "paused") and data.get("filename") == filename:
            raise kobra.KobraError(tr("%s is the file being printed; nothing was sent") % filename)
        self._forget_pending(host, filename)   # a waiting bridge print of that name would start this file instead
        with plate_source(path, plate_index) as (source, size, _):
            ref = self._upload(conn, filename, source, size, progress, cancelled, keep, printer)
        self._learn_objects(host, path, plate_index, filename, outlines_now)
        return filename, size, ref

    def print_job(self, host, path, plate_index=1, name="", tray_ids=(), filaments=(), task=None, progress=None,
                  cancelled=None, stage=None, auto_feed=None, notice=None, weights=None):
        """OrcaSlicer's Print: upload the plate's G-code, then print/start with the chosen trays.
        tray_ids[i]: Bambu tray id for project filament i (-1 unused); filaments[i]: {"colour", "type"};
        task: {"auto_leveling", "vibration_compensation", "flow_calibration", "timelapse"}; stage(name) is told "upload"
        then "start". auto_feed: True/False sets every ACE's auto feed right before print/start, once the printer and
        slots were checked again (the print setup's choice), None leaves it; when that fails the print still starts and
        notice(text) says so. weights: {filament index: grams} to book, for a plain G-code (a .3mf carries its own)."""
        conn = self.ready(host)
        printer = conn.printer
        mapping, used = self._job_mapping(conn, tray_ids, filaments)
        booking = self.job_options(host)   # the printer's name and Spoolman now: a switch during the upload changes neither
        filename = remote_name(name or os.path.basename(path))
        self._forget_pending(host, filename)
        with plate_source(path, plate_index) as (source, size, sliced):
            weights = sliced or weights or {}
            stage and stage("upload")
            ref = self._upload(conn, filename, source, size, progress, cancelled, printer=printer)
        self._learn_objects(host, path, plate_index, filename)

        def check():
            self._check_cancelled(cancelled)
            if ref is None:
                return
            with self.lock:
                if self.connections.get(host) is not conn:
                    raise kobra.KobraError(tr(GONE))
            if not conn.connected or ref.owner is not conn.account.identity or not conn.printer.uploaded(filename, ref):
                raise kobra.KobraError(tr(GONE))

        check()
        stage and stage("start")
        with conn.start_lock:   # the idle check and print/start of one job at a time (tab file prints too)
            check()
            mapping, used = self._job_mapping(conn, tray_ids, filaments)   # the slots may have changed meanwhile
            task = supported_task(conn.view(), task)
            if auto_feed is not None:
                check()
                self._set_auto_feed(host, auto_feed, notice, guard=check)
            # raises when the printer ends the task right after starting it (kobra.start_print watches)
            payload = kobra.print_file_payload(filename, size, mapping, task)
            check()
            extra = {"cloud_file": ref, "guard": check} if ref is not None else {}
            conn.printer.start_print(payload, **extra)
        self._remember(host, filename, used, weights, booking)
        return filename

    def _set_auto_feed(self, host, on, notice=None, guard=None):
        try:
            self.call(host, "assist", option="autoFeed", on=bool(on), **({"guard": guard} if guard else {}))
        except kobra.Cancelled:
            raise
        except Exception as e:
            self.log("kobracontrol: ACE auto feed not changed (%s); the print goes on" % e)
            if notice:
                notice(tr("ACE auto feed was not changed (%s); the print starts anyway") % e)

    def _job_mapping(self, conn, tray_ids, filaments):
        """(ams_box_mapping, {filament index: global slot}); refuses unless the printer is idle and every chosen
        tray is usable and holds the filament's material family (printsetup.refuse_other_material). With no tray chosen at all, the loaded slots are used in order (Kobralink's auto mapping)."""
        data = self._data(conn)
        if not data["connected"]:
            raise kobra.KobraError(conn.error or tr("the printer is not connected"))
        if not data["can"]["print"]:
            if rinkhals.needs_lan(data) and data["state"] in ("idle", "finished", "cancelled"):
                raise kobra.KobraError(tr(rinkhals.NEEDS_LAN))
            raise kobra.KobraError(tr("the printer is %s; nothing was sent") % tr(data["state"]))
        trays = [int(t) for t in tray_ids or []]
        if not any(t >= 0 for t in trays):
            loaded, _ = ace.select_loaded_slots_for_print(data["slots"], data["mode"])
            mapping = ace.build_auto_ams_box_mapping(loaded, data["mode"])
            return mapping, ace.auto_mapping_slots(loaded)
        return printsetup.chosen_mapping(trays, list(filaments or []), data["slots"], data["mode"])

    def _remember(self, host, filename, used, weights, options=None):
        filaments = [{"index": i, "weight": g} for i, g in weights.items() if g]
        if not filaments:
            return
        try:
            self.remember_job(filename, used, filaments, host=host, options=options)
        except Exception as e:   # usage tracking must never fail a print that started
            self.log("kobracontrol: usage not tracked for %s: %r" % (filename, e))

    # Upload-and-Print bridge (bridge.py): the upload is stored on the printer at once; a print waits for Start in
    # the tab, so nothing starts without the user at the plugin. -----------------------------------------------------
    bridge_pending = {}   # one waiting print per printer; the cloud file reference never goes to the page

    def bridge_upload(self, path, filename, plate_index, start, task, host=None):
        """bridge.Bridge's on_upload: the file to the selected printer through Send's own path (host: another printer,
        the one Kobra print setup chose); with `start`, refused unless the printer is idle, then kept as that
        printer's pending print. Returns OrcaSlicer's answer."""
        with self.lock:
            target = self.target
        if host:
            target = types.SimpleNamespace(host=host)
        if target is None or not target.host:
            raise bridge.Refused(503, tr("no Anycubic printer selected in Kobra Control; nothing was sent"))
        name = remote_name(filename)
        try:
            conn = self.ready(target.host)
            with conn.start_lock:   # neither the upload nor its pending item can replace a print during dispatch
                data = self._data(conn)
                if start and not data["can"]["print"]:
                    raise bridge.Refused(409, tr("the printer is %s; nothing was sent") % tr(data["state"]))
                if data["state"] in ("printing", "paused") and data.get("filename") == name:
                    raise bridge.Refused(409, tr("%s is the file being printed; nothing was sent") % name)
                name, size, ref = self._send(conn, path, filename, plate_index, keep=not start, outlines_now=True)
                if not start:
                    return {"name": name}
                pending = {"id": secrets.token_hex(8), "name": name, "size": size, "host": target.host,
                           "task": {k: bool((task or {}).get(k)) for k in PRINT_OPTIONS}, "at": time.time(),
                           "cloud_file": ref}
                with self.lock:
                    self.bridge_pending = {**self.bridge_pending, target.host: pending}
        except kobra.KobraError as e:
            raise bridge.Refused(502, str(e)) from None
        text = tr("%s is on the printer. Start the print in Kobra Control.") % name
        self._notice(text)
        return {"name": name, "pending": True, "message": text}

    def _drop_pending(self, host, keep=lambda p: False):
        """Remove `host`'s pending print unless keep(it); the caller holds self.lock."""
        p = self.bridge_pending.get(host)
        if p is not None and not keep(p):
            self.bridge_pending = {h: v for h, v in self.bridge_pending.items() if h != host}

    def _forget_pending(self, host, name):
        with self.lock:
            self._drop_pending(host, lambda p: p["name"] != name)

    def bridge_pending_for(self, host):
        """The pending print for `host` as the page sees it, None when there is none (or it waited too long)."""
        with self.lock:
            self._drop_pending(host, lambda p: time.time() - p["at"] <= PENDING_TTL)
            p = self.bridge_pending.get(host)
        return {"id": p["id"], "name": p["name"], "at": p["at"]} if p else None

    def _check_pending(self, host, pending):
        """Only the original object from cmd_bridge_start can authorize this print, never a page argument."""
        with self.lock:
            self._drop_pending(host, lambda p: time.time() - p["at"] <= PENDING_TTL)
            if not pending or self.bridge_pending.get(host) is not pending or pending["host"] != host:
                raise kobra.KobraError(tr(GONE))

    def _finish_pending(self, host, pending):
        with self.lock:
            self._drop_pending(host, lambda p: p is not pending)

    def _check_pending_size(self, pending, listed):
        # listLocal "size" is the file's bytes (tests/kobra_captures.py FILE_LISTLOCAL); 0 means not reported
        reported = int(round(listed.get("size") or 0)) if listed else -1
        if not listed or (reported and reported != pending["size"]):   # deleted or replaced meanwhile
            self._finish_pending(pending["host"], pending)
            raise kobra.KobraError(tr("%s on the printer is not the file OrcaSlicer sent; nothing was started") % pending["name"])

    def cmd_bridge_start(self, id):
        """The tab's Start: the pending file through the Files tab's print path (idle check and print/start)."""
        conn = self._conn()
        pending = self.bridge_pending.get(conn.host)
        if not pending or pending["id"] != id:
            raise kobra.KobraError(tr(GONE))
        self._check_pending(conn.host, pending)
        printer = self._printer()
        # Anycubic Cloud: a temporary upload, not in the storage list; the print starts by the upload's own id
        uploaded = getattr(printer, "uploaded", None)
        if uploaded is not None and (not pending.get("cloud_file") or not uploaded(pending["name"], pending["cloud_file"])):
            # A stored cloud file with the same name and size is never the temporary upload the user approved.
            self._finish_pending(conn.host, pending)
            raise kobra.KobraError(tr(GONE))
        if uploaded is None:
            listed = next((f for f in printer.list_files() if f.get("filename") == pending["name"]), None)
            self._check_pending_size(pending, listed)
        result = self.cmd_file_print(pending["name"], **pending["task"], pending=pending)
        self._finish_pending(conn.host, pending)
        return result

    def cmd_bridge_cancel(self, id):
        """The tab's Cancel: forget the pending print; the file stays on the printer."""
        with self.lock:
            for host in [h for h, p in self.bridge_pending.items() if p["id"] == id]:
                self._drop_pending(host)
        return {"cancelled": True}
