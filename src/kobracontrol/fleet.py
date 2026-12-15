"""The Printers tab: every saved printer (Settings > Printers) at once, LAN and Anycubic Cloud alike. Free of the
`orca` module.

Only saved printers are asked, and only while the page asks (it does every few seconds while the tab shows):
- a LAN printer through its own shared connection (service.connection), held open with a listener of its own while a
  page (the tab, the Device tab's page) asks, and let go HOLD_S after that page's last ask or at once when it hides
  and no other page holds it. Letting go is service.release, so the printer in use, another listener and a print still
  tracked keep it open as before. A Kobra 3 or S1 takes one MQTT client: while the tab shows, the saved LAN printers
  are this plugin's. A saved printer without an address (found on the network) is reached only while it is in use.
  Holding and letting go run one at a time (_op), so a page hiding while another asks never leaves a dead connection.
- the cloud printers all from two account calls (the printer list and the job list), read on a thread of their own at
  most every CLOUD_EVERY s; an ask gets the last answer at once.
Pictures: a LAN printer's camera through one ffmpeg frame per SNAP_EVERY s, at most SNAP_WORKERS at a time (the
printer in use while the Dashboard plays its camera: that stream's last frame, no second client); a cloud
printer has none without a live Agora join (the page offers its camera card instead), only its job's picture when the
cloud gives one on cloud.IMAGE_HOSTS (the job pictures' S3 bucket), fetched once per picture path (the cloud signs the
address anew on every read). Each picture has a revision; the page says which ones it has and only new ones are sent.
Nothing here moves or heats: act() pauses, resumes or stops.
"""

import base64
import threading
import time
import urllib.parse

import camera
import cloud
import kobra
from connection import camera_override, camera_url_for
from i18n import lazy, tr

HOLD_S = 25.0          # as service.LEASE_SECONDS: the page asks every 5 s
SNAP_EVERY = 6.0
SNAP_WORKERS = 2
CLOUD_EVERY = 10.0
THUMB_HOSTS = cloud.IMAGE_HOSTS   # job pictures only from their own bucket (asked for with the other cloud hosts)
THUMB_MAX = 512 * 1024
CLOUD_WAIT = 3.0       # s the first ask waits for the first cloud read; later asks get the last one at once
ACTIONS = ("pause", "resume", "stop")
SHOWN = ("printing", "paused", "busy")   # a file is shown only while it is the job
CLOUD_OFF = lazy("Anycubic Cloud is off: turn it on under Settings > Anycubic Cloud")
NOT_LISTED = lazy("that printer is not in Settings > Printers")
NO_ADDRESS = lazy("no address saved for this printer: Kobra Control finds it on the network while it is the printer in use")


def _heater(temp, target):
    return {"temp": temp, "target": target} if isinstance(temp, (int, float)) else None


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _image(data):
    if data[:2] == b"\xff\xd8":
        return "data:image/jpeg;base64," + base64.b64encode(data).decode()
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "data:image/png;base64," + base64.b64encode(data).decode()
    return None


def lan_card(row, view, error=""):
    """A LAN printer's card from its connection's view."""
    view = view or {}
    online = bool(view.get("connected"))
    state = (view.get("state") or "idle") if online else "offline"
    job = state in SHOWN
    return {**row, "cloud": False, "online": online, "error": "" if online else error, "state": state,
            "job_id": view.get("job_id", "") if job else "",
            "filename": (view.get("filename") or "") if job else "", "progress": _num(view.get("progress")) if job else None,
            "left": _num(view.get("remaining_s")) if job else None,
            "nozzle": _heater(view.get("nozzle_temp"), view.get("nozzle_target")) if online else None,
            "bed": _heater(view.get("bed_temp"), view.get("bed_target")) if online else None, "image": None}


def cloud_card(row, entry, project, error="", read=True):
    """A cloud printer's card from the account's printer list entry and its active job (cloud.info_report's fields;
    remain_time in minutes, checked on a live printer). read False: the account was not read yet (no error to say)."""
    card = {**row, "cloud": True, "online": False, "error": error, "state": "offline", "filename": "", "progress": None,
            "left": None, "nozzle": None, "bed": None, "image": None}
    if not read:
        return card
    if entry is None:
        card["error"] = error or tr(cloud.NOT_ON_ACCOUNT) % cloud.printer_id(row["host"])
        return card
    if cloud._int(entry.get("device_status")) != 1:   # switched off or asleep: the card says Offline, nothing more
        return card
    temps = cloud._obj(entry.get("parameter"))
    card.update(online=True, error="", state="idle", nozzle=_heater(temps.get("curr_nozzle_temp"), temps.get("target_nozzle_temp")),
                bed=_heater(temps.get("curr_hotbed_temp"), temps.get("target_hotbed_temp")))
    if project:
        printing = cloud._int(project.get("print_status")) == cloud.PRINTING
        remain = cloud._int(project.get("remain_time"))
        card.update(state="paused" if cloud._int(project.get("pause")) else "printing" if printing else "busy",
                    job_id=str(project.get("id") or ""),
                    filename=str(project.get("gcode_name") or project.get("name") or ""),
                    progress=cloud._int(project.get("progress")), left=remain * 60 if remain is not None else None)
    elif cloud.busy(entry):   # its job is not among the account's newest: busy all the same
        card["state"] = "busy"
    return card


class Fleet:
    # A page can outlive its Fleet. Allocate revisions across all Fleets, including overlapping ones.
    _rev_lock = threading.Lock()
    _last_rev = 0

    def __init__(self, svc, log=print, snapshot=camera.snapshot, https=cloud.https, clock=time.monotonic):
        self.svc, self.log, self.snapshot, self.https, self.clock = svc, log, snapshot, https, clock
        self.lock = threading.Lock()   # the data below; never held across a call out
        self._op = threading.RLock()   # holding and letting go of connections: one at a time, service calls included
        self._held = {}          # host -> the Connection held open (our listener on it)
        self._pages = {}         # page ("tab", "device") -> monotonic time its hold ends
        self._reaper = None
        self._images = {}        # host -> (when, revision, data URL or None)
        self._grabbing = set()
        self._slots = threading.BoundedSemaphore(SNAP_WORKERS)
        self._capture = {}       # host -> (camera_url_rev, printer object): startCapture answered for it
        self._failed = set()     # camera URLs whose last picture failed (logged once)
        self._refused = set()    # camera URLs not on their printer, logged once
        self._cloud = None       # (when, entries by id, jobs by printer id, error) of the last read; None before any
        self._cloud_gen = 0      # bumped by an action: a read started before it is not kept
        self._cloud_reading = False
        self._cloud_read = threading.Event()
        self._thumbs = {}        # cloud printer id -> {"key": (host, path), "rev", "image", "fetching"}
        self._found = {}         # saved printer id -> the address it was found at while in use (never saved)

    @staticmethod
    def _keep(conn):   # our listener: the connection stays while it is there
        pass

    @staticmethod
    def _next_rev():
        with Fleet._rev_lock:
            rev = max(Fleet._last_rev, int(time.time() * 1000)) + 1
            if rev >= 1 << 53:   # no safe JavaScript integer: zero always sends the image
                return 0
            Fleet._last_rev = rev
            return rev

    # ------------------------------------------------------------------ the page's ask
    def summary(self, rows, camera_on=True, page="tab", have=None):
        """rows: plugin.printer_summaries() ({id, name, host, active}) -> one card each, in that order. have: {printer
        id: image revision} the page already shows; those pictures are left out (no "image" key) and stay as they are."""
        rows = [self._located({k: r[k] for k in ("id", "name", "host", "active")}) for r in rows]
        self._hold([r["host"] for r in rows if r["host"] and not cloud.printer_id(r["host"])], page)
        cloud_state = self._cloud_status() if any(cloud.printer_id(r["host"]) for r in rows) else (0, {}, {}, "")
        have = have if isinstance(have, dict) else {}
        cards = []
        for r in rows:
            pid = cloud.printer_id(r["host"])
            if pid:
                card, picture = self._cloud_card(r, pid, cloud_state, camera_on)
            elif not r["host"]:
                card, picture = lan_card(r, None, tr(NO_ADDRESS)), None
            else:
                with self.lock:
                    conn = self._held.get(r["host"])
                # an asleep printer is a state (Offline on the card), not an error to read out
                why = "" if conn and getattr(conn, "offline", False) else (conn.error if conn else "") or tr("the printer is not connected")
                card = lan_card(r, conn.view() if conn else None, why)
                picture = self._picture(r["host"], conn) if camera_on and card["online"] else None
            rev, image = picture or (0, None)
            card["image_rev"] = rev
            if have.get(r["id"]) == rev and rev:
                del card["image"]
            else:
                card["image"] = image
            cards.append(card)
        return cards

    def _located(self, row):
        """A saved LAN printer without an address is the tab's printer, at the address it was found at, while in use;
        after another is picked it keeps that address until OrcaSlicer closes. ponytail: in memory only (a DHCP lease
        moves between runs); a lease that moves during a run shows whichever printer now answers there."""
        if row["host"]:
            return row
        target = self.svc.target
        with self.lock:
            if row["active"] and target is not None and target.host and not cloud.printer_id(target.host):
                self._found[row["id"]] = target.host
            host = self._found.get(row["id"])
        return {**row, "host": host} if host else row

    def _cloud_card(self, row, pid, state, camera_on):
        if state is None:
            return cloud_card(row, None, None, read=False), None
        _, entries, jobs, error = state
        card = cloud_card(row, entries.get(pid), jobs.get(pid), error)
        return card, self._thumb(pid, jobs.get(pid)) if camera_on and card["online"] else None

    # ------------------------------------------------------------------ LAN connections held for the pages
    def _hold(self, hosts, page):
        with self._op:
            with self.lock:
                self._pages[page] = self.clock() + HOLD_S
                gone = [h for h in self._held if h not in hosts]
            for h in gone:
                self._drop(h)
            for h in hosts:
                held = self._held.get(h)
                live = getattr(self.svc, "connections", {}).get(h)
                if held is not None and held is live:
                    continue
                if held is not None:   # the service dropped or replaced it: forget it (never release the live one)
                    held.remove_listener(self._keep)
                    with self.lock:
                        self._held.pop(h, None)
                        self._capture.pop(h, None)
                try:
                    conn = self.svc.connection(h)
                except kobra.KobraError as e:
                    self.log("kobracontrol fleet: %s not connected (%s)" % (h, e))
                    continue
                conn.add_listener(self._keep)
                with self.lock:
                    self._held[h] = conn
            if self._reaper is None:
                self._reaper = threading.Thread(target=self._reap, name="kobracontrol-fleet", daemon=True)
                self._reaper.start()

    def _reap(self):
        """Pages that stopped asking lose their hold; once no page holds any, the connections are let go and this
        thread ends (all under _op: a hold made meanwhile either keeps it running or starts the next one)."""
        while True:
            time.sleep(1.0)
            with self._op:
                with self.lock:
                    now = self.clock()
                    self._pages = {p: until for p, until in self._pages.items() if until > now}
                    done = not self._pages
                if done:
                    for h in list(self._held):
                        self._drop(h)
                    self._reaper = None
                    return

    def _drop(self, host):   # caller holds _op
        with self.lock:
            conn = self._held.pop(host, None)
            self._images.pop(host, None)
            self._capture.pop(host, None)
        if conn is not None:
            conn.remove_listener(self._keep)
            self.svc.release(host)

    def let_go(self, page="tab"):
        """That page hid: once no page holds them, every LAN connection held is released."""
        with self._op:
            with self.lock:
                self._pages.pop(page, None)
                last = not self._pages
            if last:
                for h in list(self._held):
                    self._drop(h)

    # ------------------------------------------------------------------ pictures
    def _picture(self, host, conn):
        """(revision, data URL or None) of the last picture; a new one is taken on its own thread when due."""
        with self.lock:
            at, rev, image = self._images.get(host, (None, 0, None))
            due = (at is None or self.clock() - at >= SNAP_EVERY) and host not in self._grabbing
            if due:
                self._grabbing.add(host)
        if due:
            threading.Thread(target=self._grab, args=(host, conn), name="kobracontrol-fleet-cam", daemon=True).start()
        return rev, image

    def _grab(self, host, conn):
        image = KEEP
        try:
            image = self._frame(host, conn)
        except Exception as e:   # one printer's camera never stops the others
            self.log("kobracontrol fleet: %s camera picture not taken (%r)" % (host, e))
            image = None
        finally:
            with self.lock:
                if host in self._held:
                    at, rev, old = self._images.get(host, (None, 0, None))
                    if image is KEEP:
                        image = old
                    self._images[host] = (self.clock(), rev if image == old and at is not None else self._next_rev(), image)
                self._grabbing.discard(host)

    def _frame(self, host, conn):
        printer, view = conn.printer, conn.view()
        if printer is None or not view.get("connected"):
            return None
        target = self.svc.target
        if target is not None and target.host == host and getattr(self.svc, "camera_on", False):
            # The tab plays this printer's camera: never a second client on its stream. ffmpeg's last frame when there
            # is one; the page's own player (MSE/Relay) leaves none, and the card keeps what it had.
            frame = getattr(self.svc, "last_frame", None)
            return _image(frame) if frame and not getattr(self.svc, "camera_mse", False) else KEEP
        key = (view.get("camera_url_rev"), id(printer))
        if self._capture.get(host) != key:   # the stream runs once the printer is asked to (as service._camera_tick)
            if printer.start_camera() is None:   # unanswered (kobra.Printer.request): asked again next time
                return None
            self._capture[host] = key            # an exception leaves it unset too
            view = conn.view()
        url = camera_url_for(view, host, self.log, self._refused, camera_override(target, host))
        exe = camera.find_ffmpeg(self.svc.requirements.ffmpeg() or (target.ffmpeg_path if target else ""))
        if not url or exe is None:
            return None
        with self._slots:   # at most SNAP_WORKERS ffmpeg at once
            jpeg = self.snapshot(url, exe)
        if not jpeg:
            if url not in self._failed:
                self._failed.add(url)
                self.log("kobracontrol fleet: no camera picture from %s" % host)
            return None
        self._failed.discard(url)
        return _image(jpeg)

    def _thumb(self, pid, project):
        """(revision, data URL or None) of the cloud job's picture: one per printer, fetched once per (host, path) on
        its own thread (a new signature of the same picture is not fetched again), the old one kept meanwhile."""
        url = str((project or {}).get("img") or "")
        try:
            parts = urllib.parse.urlsplit(url) if url else None
        except ValueError:   # a malformed address ("https://[::1/x.png") from the cloud: no picture, not a failed summary
            parts = None
        if parts is None or parts.scheme != "https" or parts.hostname not in THUMB_HOSTS:
            with self.lock:
                self._thumbs.pop(pid, None)
            return None
        key = (parts.hostname, parts.path)
        with self.lock:
            entry = self._thumbs.get(pid)
            if entry is None:
                entry = self._thumbs[pid] = {"key": None, "rev": 0, "image": None, "fetching": False}
            fetch = entry["key"] != key and not entry["fetching"]
            if fetch:
                entry["fetching"] = True
            picture = (entry["rev"], entry["image"])
        if fetch:
            threading.Thread(target=self._fetch_thumb, args=(pid, key, parts), name="kobracontrol-fleet-thumb", daemon=True).start()
        return picture

    def _fetch_thumb(self, pid, key, parts):
        try:
            status, data = self.https("GET", parts.hostname, parts.path + ("?" + parts.query if parts.query else ""), {}, None, 10,
                                      limit=THUMB_MAX + 1)
            image = _image(data) if status == 200 and len(data) <= THUMB_MAX else None
        except (kobra.KobraError, OSError) as e:
            self.log("kobracontrol fleet: job picture not read (%s)" % e)
            image = None
        except Exception as e:   # never left "fetching" for good: asked again on the next summary
            self.log("kobracontrol fleet: job picture not read (%s)" % e)
            with self.lock:
                entry = self._thumbs.get(pid)
                if entry is not None:
                    entry["fetching"] = False
            return
        with self.lock:
            entry = self._thumbs.get(pid)
            if entry is not None:
                entry.update(key=key, fetching=False, image=image, rev=self._next_rev())

    # ------------------------------------------------------------------ Anycubic Cloud
    def _cloud_status(self):
        """The last cloud read, None before any (the first ask waits CLOUD_WAIT s for it). A stale one starts a read on
        a thread of its own, one at a time."""
        with self.lock:
            last = self._cloud
            start = not self._cloud_reading and (last is None or self.clock() - last[0] >= CLOUD_EVERY)
            if start:
                self._cloud_reading = True
                self._cloud_read.clear()
                gen = self._cloud_gen
        if start:
            threading.Thread(target=self._read_cloud, args=(gen,), name="kobracontrol-fleet-cloud", daemon=True).start()
        if last is None:
            self._cloud_read.wait(CLOUD_WAIT)
            with self.lock:
                last = self._cloud
        return last

    def _read_cloud(self, gen):
        account = self.svc.cloud
        if getattr(self.svc, "closed", False):   # the plugin is unloading: nothing is asked any more
            got = (self.clock(), {}, {}, "")
        elif account is None:
            got = (self.clock(), {}, {}, tr(CLOUD_OFF))
        else:
            try:
                entries = {str(p.get("id")): p for p in account.printers()}
                got = (self.clock(), entries, account.active_projects(), "")
            except Exception as e:   # a refusal, a bad answer: said on the cards, read again later
                self.log("kobracontrol fleet: Anycubic Cloud status not read (%s)" % e)
                got = (self.clock(), {}, {}, str(e))
        with self.lock:
            if gen == self._cloud_gen:   # no action since it started: else the next ask reads again
                self._cloud = got
            self._cloud_reading = False
        self._cloud_read.set()

    # ------------------------------------------------------------------ Pause, Resume, Stop
    def act(self, rows, printer_id, action, job_id=None, host=None):
        """Pause, resume or stop the job of the saved printer `printer_id` (one of rows). -> {"id", "action"}."""
        if action not in ACTIONS:
            raise ValueError(tr("unknown command %s") % action)
        row = next((r for r in rows if r["id"] == printer_id), None)
        if row is None:
            raise ValueError(tr(NOT_LISTED))
        row = self._located({k: row.get(k) for k in ("id", "name", "host", "active")})
        if host is not None and (host != row["host"] or not job_id):
            raise kobra.KobraError(tr(kobra.JOB_CHANGED))
        pid = cloud.printer_id(row["host"])
        if pid:   # the account's order, re-read right before (cloud.Account.control): no MQTT session for it
            if self.svc.cloud is None:
                raise kobra.KobraError(tr(CLOUD_OFF))
            self.svc.cloud.control(pid, action, job_id)
            with self.lock:   # the next ask reads the cloud again; a read under way now is not kept
                self._cloud_gen += 1
                if self._cloud is not None:
                    self._cloud = (self._cloud[0] - CLOUD_EVERY,) + self._cloud[1:]
            return {"id": printer_id, "action": action}
        if not row["host"]:
            raise kobra.KobraError(tr(NO_ADDRESS))
        host = row["host"]
        with self._op:   # a listener of its own for the command: a hold ending meanwhile never closes it under it
            conn = self.svc.connection(host)
            conn.add_listener(self._acting)
        try:   # the Dashboard's command on that printer's connection: its state checked first (service._allowed)
            self.svc.call(host, action, job_id=job_id)
        finally:
            with self._op:
                conn.remove_listener(self._acting)
                if host not in self._held:   # nobody holds it now: let go (the printer in use keeps its own)
                    self.svc.release(host)
        return {"id": printer_id, "action": action}

    @staticmethod
    def _acting(conn):   # act()'s listener while its command runs
        pass


KEEP = object()   # _frame: keep the picture there is
