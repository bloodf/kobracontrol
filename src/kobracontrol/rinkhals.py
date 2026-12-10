"""Rinkhals, the community firmware for the Kobra 3, S1 and S1 Max: the printer through its Moonraker (port 7125) when
Anycubic's LAN mode does not answer. Free of the `orca` module.

connection.Connection falls back to it by itself: when the printer's LAN port (/info) refuses or says cloud mode and
:7125/server/info lists Rinkhals' "kobra" component, the session is a MoonrakerPrinter instead of kobra.Printer. It
has kobra.Printer's surface, and its polls hand Connection the same info/report and multiColorBox/report shapes
kobra.State folds, so the page, ace.py and the gates work unchanged; Connection.view adds transport "rinkhals".

HTTP polling only: Rinkhals' moonraker.conf allows 5 websocket connections in all (max_websocket_connections), which
Mainsail and Fluidd need. Moonraker trusts LAN clients there without a login (trusted_clients: RFC 1918 ranges).

Source: the Rinkhals repository (jbatonnet/Rinkhals, now rinkhals-community/Rinkhals), the 4-apps folder,
rinkhals/apps/40-moonraker: moonraker.conf (port, webcam stream_url), kobra.py (the "kobra" component, the LAN mode warning at 234,
print start sent as Anycubic's LAN MQTT print only in LAN mode at 242-245 and 1055-1085, lights 169-201, polled objects
1295-1310) and mmu_ace.py (/server/mmu-ace and the drying endpoints at 1428-1435, their parameters at 2380-2416,
MMU_LOAD / MMU_UNLOAD at 1694-1780). Its answers are parsed defensively: the project moved and keeps changing.
Not sent here: slot material and colour (MMU_GATE_MAP takes a whole gate record) and auto-feed (no Rinkhals command).
"""

import http.client
import urllib.parse

import kobra
import profiles
from i18n import lazy, tr

PORT = 7125
TIMEOUT = 5
PROBE_TIMEOUT = 3
OBJECTS = ("extruder", "heater_bed", "print_stats", "virtual_sdcard", "toolhead", "fan", "gcode_move")
LIGHTS = ("chamber_light", "head_light", "camera_light")   # kobra.py:169-201: KS1/KS1M chamber, K3 head and camera
NOT_LAN = "not in lan mode"                                 # kobra.py:234, the warning /server/info lists
CAMERA = "http://%s/webcam/?action=stream"                  # moonraker.conf [webcam] stream_url, behind lighttpd on :80
# print_stats.state -> the Anycubic state kobra.State knows (Rinkhals already folds GoKlipper's own, kobra.py:682-700)
STATES = {"standby": "free", "printing": "printing", "paused": "paused", "complete": "finished",
          "cancelled": "canceled", "error": "failed"}
GATE_LOADED = 10                                           # mmu_ace.py:258 FILAMENT_POS_LOADED
HOME = {5: "G28", 4: "G28 X Y", 3: "G28 Z"}                # service.HOME's axis codes
AXES = {1: "X", 2: "Y", 3: "Z"}                            # service.AXIS's
OK = {"state": "done", "code": 200}
NEEDS_LAN = lazy("print start needs LAN mode on the printer (Settings > Network > LAN mode)")
NOT_ON_RINKHALS = lazy("this is not available through Rinkhals; nothing was sent")
HEAT_OFF = lazy("through Rinkhals, nozzle and bed heating and ACE drying are off until they are confirmed on a real printer; "
                "nothing was sent")
STORE_COUNT = 100       # G-code store lines read after a console script
CONSOLE_TIMEOUT = 90    # s: a console script may home (G28), which the plugin's own homing allows 90 s
CONSOLE_BUSY = lazy("the G-code console is off while the printer prints or is paused; nothing was sent")
CONSOLE_NO_ANSWER = lazy("the printer didn't answer in time; the command may still be running")
HEAT_ENABLED = False   # M104/M140 and start_drying are not confirmed on a real printer yet: off until they are
# Accepted exception (owner, 2026-12-09): with HEAT_ENABLED off, the ACE Load / Unload (feed_filament: the printer's own
# MMU_LOAD / MMU_UNLOAD macros) may still heat the nozzle, as those macros do by themselves. Nothing else heats while it
# is off (a print start heats as its G-code says, as always): temperatures and drying are refused here, and the G-code
# console never sends heating (gconsole._HEAT).
# tests/test_gconsole.py test_with_heating_off_only_the_printers_load_macro_can_heat holds this.


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _dict(v):
    return v if isinstance(v, dict) else {}


def _bracket(host):
    """An IPv6 address in brackets, as URLs and host:port need it."""
    return "[%s]" % host if ":" in host and not host.startswith("[") else host


def call(host, method, path, query=None, port=PORT, timeout=TIMEOUT, body=None, headers=None):
    """Moonraker's `result` for one request. KobraError: code "unreachable"/"denied" when the printer was not reached
    (kobra._network_error), None for an answer that is not a success."""
    if query:
        path += "?" + urllib.parse.urlencode(query)
    host = _bracket(host)
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request(method, path, body=body, headers={"Connection": "close", **(headers or {})})
        resp = conn.getresponse()
        status, raw = resp.status, kobra._read_capped(resp, path)
    except (OSError, http.client.HTTPException) as e:
        raise kobra._network_error(e, "%s:%d" % (host, port), path) from None
    finally:
        conn.close()
    answer = kobra._loads(raw)
    if status not in (200, 201):
        message = _dict(_dict(answer).get("error")).get("message")
        raise kobra.KobraError(tr("Moonraker answered HTTP %d to %s: %s") % (status, path.split("?")[0], message or ""))
    if not isinstance(answer, dict):
        raise kobra.KobraError(tr("bad answer from %s (not JSON)") % path.split("?")[0])
    return answer.get("result")


def probe(host, port=PORT, timeout=PROBE_TIMEOUT):
    """/server/info when Rinkhals' Moonraker answers at host:port (its "kobra" component), else None."""
    try:
        info = call(host, "GET", "/server/info", port=port, timeout=timeout)
    except kobra.KobraError:
        return None
    components = _dict(info).get("components")
    return info if isinstance(components, list) and "kobra" in components else None


def lan_mode(info):
    """False when /server/info warns that the printer is not in LAN mode (kobra.py:234)."""
    warnings = _dict(info).get("warnings")
    return not (isinstance(warnings, list) and any(NOT_LAN in str(w).lower() for w in warnings))


def needs_lan(view):
    """A printer reached through Rinkhals without LAN mode on: no print start (MoonrakerPrinter.start_print)."""
    return view.get("transport") == "rinkhals" and not view.get("lan_mode")


def model_code(host, port, timeout=PROBE_TIMEOUT):
    """The model code Anycubic's own /info gives (it answers in cloud mode too), "" when it does not."""
    try:
        info = _dict(kobra._http_json(host, port, "/info", timeout, "/info"))
    except kobra.KobraError:
        return ""
    return str(info.get("modelId") or info.get("modeId") or profiles.by_name(str(info.get("modelName") or ""))[0] or "")


def info_report(status, host):
    """Moonraker's printer objects as the info/report kobra.State folds (minutes for times, as the LAN reports)."""
    ps, sd = _dict(status.get("print_stats")), _dict(status.get("virtual_sdcard"))
    state = STATES.get(str(ps.get("state") or "").lower(), "")
    data = {"state": state or "busy", "urls": {"fileUploadurl": "rinkhals", "rtspUrl": CAMERA % _bracket(host)}}
    temp = {}
    for obj, now, target in (("extruder", "curr_nozzle_temp", "target_nozzle_temp"),
                             ("heater_bed", "curr_hotbed_temp", "target_hotbed_temp")):
        heater = _dict(status.get(obj))
        for key, field in (("temperature", now), ("target", target)):
            if _num(heater.get(key)) is not None:
                temp[field] = heater[key]
    if temp:
        data["temp"] = temp
    speed = _num(_dict(status.get("fan")).get("speed"))
    if speed is not None:
        data["fan_speed_pct"] = round(speed * 100)
    if state and state != "free":
        progress = _num(sd.get("progress")) or 0
        elapsed = _num(ps.get("print_duration")) or 0
        info = _dict(ps.get("info"))
        project = {"state": state, "filename": str(ps.get("filename") or ""), "progress": round(progress * 100),
                   "print_time": elapsed / 60,
                   "remain_time": elapsed * (1 - progress) / progress / 60 if 0 < progress <= 1 else 0}
        for key, field in (("current_layer", "curr_layer"), ("total_layer", "total_layers")):
            if _int(info.get(key)) is not None:
                project[field] = info[key]
        data["project"] = project
    return {"type": "info", "action": "report", "state": "done", "code": 200, "data": data}


def _rgb(hex_rgba):
    try:
        return [int(str(hex_rgba)[i:i + 2], 16) for i in (0, 2, 4)]
    except ValueError:
        return None


def box_report(answer):
    """/server/mmu-ace ({"status": {"mmu", "mmu_machine"}}, mmu_ace.py:2433) as the multiColorBox/report kobra.State
    folds: one box per ACE unit, its gates as slots (gate_status 1 or 2 = filament there), None when unreadable."""
    status = answer.get("status", answer) if isinstance(answer, dict) else None
    mmu, machine = _dict(status).get("mmu"), _dict(status).get("mmu_machine")
    if not isinstance(mmu, dict) or not isinstance(machine, dict) or _int(machine.get("num_units")) is None:
        return None

    def gate(key, n, default):
        values = mmu.get(key)
        return values[n] if isinstance(values, list) and 0 <= n < len(values) else default

    loaded = _int(mmu.get("gate")) if mmu.get("filament_pos") == GATE_LOADED else None
    boxes = []
    for u in range(min(machine["num_units"], 4)):
        unit = _dict(machine.get("unit_%d" % u))
        count, first = _int(unit.get("num_gates")) or 0, _int(unit.get("first_gate")) or 0
        if count <= 0:
            continue
        slots = []
        for i in range(min(count, 4)):
            slot = {"index": i, "status": 5 if (_int(gate("gate_status", first + i, 0)) or 0) > 0 else 0,
                    "type": str(gate("gate_material", first + i, "") or "")}
            rgb = _rgb(gate("gate_color", first + i, ""))
            if rgb:
                slot["color"] = rgb
            slots.append(slot)
        remain = _int(unit.get("dryer_remaining")) or 0
        boxes.append({"id": u, "first_gate": first, "slots": slots,
                      "loaded_slot": loaded - first if loaded is not None and first <= loaded < first + count else -1,
                      "drying_status": {"status": 1 if unit.get("dryer_status") == "drying" else 0,
                                        "target_temp": _int(unit.get("dryer_target_temp")) or 0,
                                        "remain_time": remain, "duration": remain},
                      "temp": _num(unit.get("dryer_temp")), "humidity": _num(unit.get("dryer_humidity"))})
    return {"type": "multiColorBox", "action": "getInfo", "state": "done", "code": 200, "data": {"multi_color_box": boxes}}


class MoonrakerPrinter:
    """kobra.Printer's surface over Rinkhals' Moonraker. request()/send() of the read-only polls fetch and report;
    every command is one HTTP call. Anything else raises NOT_ON_RINKHALS."""

    nested_files = True   # files in folders under the G-code root are listed, printed and deleted (files.valid_path)

    tls_fingerprint = ""
    last_rx = 0.0

    def __init__(self, host, port=PORT, on_report=None, on_disconnect=None):
        self.host, self.port, self.on_report, self.on_disconnect = host, port, on_report, on_disconnect
        self.creds = kobra.Credentials(host, "", "", "")
        self.connected, self.lan_mode, self.light, self.first_gate = False, False, "", {}

    def _call(self, method, path, query=None, timeout=TIMEOUT, body=None, headers=None):
        return call(self.host, method, path, query, self.port, timeout, body, headers)

    def _emit(self, suffix, payload):
        if self.on_report:
            self.on_report(suffix, payload)

    def connect(self, wait=True):
        info = self._call("GET", "/server/info")
        if "kobra" not in (_dict(info).get("components") or []):
            raise kobra.KobraError(tr("Moonraker at %s:%d is not Rinkhals") % (self.host, self.port))
        self.lan_mode, self.connected = lan_mode(info), True
        self._lights()
        return True

    def close(self):
        self.connected = False

    def _lights(self):
        try:
            devices = _dict(self._call("GET", "/machine/device_power/devices")).get("devices")
        except kobra.KobraError:
            return   # no power component: no light
        found = {d.get("device"): d.get("status") for d in devices if isinstance(d, dict)} if isinstance(devices, list) else {}
        self.light = next((n for n in LIGHTS if n in found), "")
        if self.light:
            self._emit("light/report", {"type": "light", "action": "report", "state": "done",
                                        "data": {"status": 1 if found[self.light] == "on" else 0}})

    # read-only polls (connection.Connection._poll) --------------------------------------------------------------
    def request(self, type_, action, data=None, timeout=TIMEOUT, **_):
        if not self.connected:
            return None
        try:
            if (type_, action) == ("info", "query"):
                self.lan_mode = lan_mode(self._call("GET", "/server/info", timeout=timeout))
                status = _dict(self._call("GET", "/printer/objects/query", {k: "" for k in OBJECTS}, timeout))
                report = info_report(_dict(status.get("status")), self.host)
            elif (type_, action) == ("multiColorBox", "getInfo"):
                try:
                    report = box_report(self._call("GET", "/server/mmu-ace", timeout=timeout))
                except kobra.KobraError as e:
                    if e.code in ("unreachable", "denied"):
                        raise
                    report = box_report({"mmu": {}, "mmu_machine": {"num_units": 0}})   # no ACE component: no box
                if report is None:
                    return None
                self.first_gate = {b["id"]: b["first_gate"] for b in report["data"]["multi_color_box"]}
            else:
                return None
        except kobra.KobraError as e:
            if e.code in ("unreachable", "denied") and self.connected:
                self.connected = False
                if self.on_disconnect:
                    self.on_disconnect(str(e))
            return None
        self._emit("%s/report" % type_, report)
        return report

    def send(self, type_, action, data=None):
        return self.request(type_, action, data) is not None

    def query_info(self):
        return self.request("info", "query")

    def query_print(self, timeout=3):
        return None   # print_stats comes with every info poll

    def start_camera(self):
        return {}   # the mjpeg stream runs by itself: nothing to ask, and not an unanswered request (fleet._frame)

    stop_camera = start_camera

    # commands ----------------------------------------------------------------------------------------------------
    def _post(self, path, query=None, timeout=TIMEOUT):
        self._call("POST", path, query, timeout)
        return dict(OK)

    def gcode(self, script, timeout=TIMEOUT):
        return self._post("/printer/gcode/script", {"script": script}, timeout)

    def _store(self, count):
        """Klipper's newest G-code lines (Moonraker /server/gcode_store): [{"message", "time", "type"}], None unreadable."""
        try:
            entries = _dict(self._call("GET", "/server/gcode_store", {"count": count})).get("gcode_store")
        except kobra.KobraError as e:
            if e.code in ("unreachable", "denied"):
                raise
            return None
        return [x for x in entries if isinstance(x, dict) and isinstance(x.get("message"), str)
                and _num(x.get("time")) is not None] if isinstance(entries, list) else None

    def console(self, script, timeout=CONSOLE_TIMEOUT):
        """The G-code console (gconsole.py checked script): {"lines": the response lines Klipper logged after it was sent,
        "error": what went wrong after the send}. The printer's own print state is asked first, so a print started on
        its screen since the last poll gets nothing. The printer's clock dates the lines, so the newest line before the
        send is the mark, not this computer's time; with no mark, no line can be told to be this script's."""
        state = _dict(_dict(_dict(self._call("GET", "/printer/objects/query", {"print_stats": "state"})).get("status"))
                      .get("print_stats")).get("state")
        if state in ("printing", "paused"):
            raise kobra.KobraError(tr(CONSOLE_BUSY))
        mark = self._store(1)
        before = max((_num(x["time"]) for x in mark or ()), default=float("-inf"))
        error = ""
        try:
            self.gcode(script, timeout)
        except kobra.KobraError as e:   # sent, or maybe sent: said in the log, never as an offline printer
            error = tr(CONSOLE_NO_ANSWER) if e.code == "unreachable" else str(e)
        try:
            after = self._store(STORE_COUNT) if mark is not None else None
        except kobra.KobraError:
            after = None
        lines = [line for x in after or () if x.get("type") == "response" and _num(x["time"]) > before
                 for line in x["message"].splitlines() if line.strip()]
        if error:   # Klipper logs its error as a "!! ..." response too: said once
            lines = [line for line in lines if not line.startswith("!!")]
        return {"lines": lines[-STORE_COUNT:], "error": error}

    def pause_print(self, taskid="-1"):
        return self._post("/printer/print/pause")

    def resume_print(self, taskid="-1"):
        return self._post("/printer/print/resume")

    def stop_print(self, taskid="-1"):
        return self._post("/printer/print/cancel")

    def start_print(self, payload, timeout=15):
        """Rinkhals passes a Moonraker print start on as Anycubic's LAN print only in LAN mode (kobra.py:1055-1085);
        without it the print would skip the printer's own screen and checks, so it is refused here."""
        if not self.lan_mode:
            raise kobra.KobraError(tr(NEEDS_LAN))
        return {**self._post("/printer/print/start", {"filename": str(payload.get("filename") or "")}, timeout),
                "action": "start"}

    def set_idle_temperature(self, nozzle=None, bed=None, chamber=None):
        if not HEAT_ENABLED:
            raise kobra.KobraError(tr(HEAT_OFF))
        if chamber is not None:   # no chamber G-code is known for Rinkhals: never guessed
            raise kobra.KobraError(tr(NOT_ON_RINKHALS))
        for code, value in (("M104", nozzle), ("M140", bed)):
            if value is not None:
                self.gcode("%s S%d" % (code, round(value)))
        return nozzle is not None or bed is not None

    def set_printing_temperature(self, taskid, nozzle=None, bed=None, chamber=None):
        return self.set_idle_temperature(nozzle, bed, chamber)

    def set_fan(self, pct):
        self.gcode("M106 S%d" % round(pct * 255 / 100))
        return True

    def set_printing_fan(self, taskid, pct):
        return True   # set_fan's M106 already set it

    def set_light(self, on, brightness=100):
        if not self.light:
            raise kobra.KobraError(tr(NOT_ON_RINKHALS))
        self._post("/machine/device_power/device", {"device": self.light, "action": "on" if on else "off"})
        self._emit("light/report", {"type": "light", "action": "report", "state": "done", "data": {"status": 1 if on else 0}})
        return True

    def move_axis(self, axis, move_type, distance=0):
        if move_type == 2:
            return self.gcode(HOME[axis], timeout=120)   # Moonraker answers once homing is done
        letter = AXES[axis]
        step = abs(distance) if move_type == 1 else -abs(distance)
        try:   # Klipper aborts a script at its first error: G90 in the same script would never run after a refused G1
            return self.gcode("G91\nG1 %s%.3f F%d" % (letter, step, 600 if letter == "Z" else 3000), timeout=60)
        finally:
            self.gcode("G90")

    def disable_steppers(self):
        return bool(self.gcode("M84"))

    def feed_filament(self, box_id, local_slot, type_):
        """MMU_LOAD / MMU_UNLOAD GATE=n (mmu_ace.py:1694-1780): they heat the nozzle as needed and answer when done."""
        if type_ not in (1, 2):
            raise kobra.KobraError(tr(NOT_ON_RINKHALS))
        number = self.first_gate.get(box_id, box_id * 4) + local_slot
        self.gcode("%s GATE=%d" % ("MMU_LOAD" if type_ == 1 else "MMU_UNLOAD", number), timeout=300)
        return True

    def set_dry(self, ace_ids, drying):
        """mmu_ace.py:2380-2416: start takes id, duration (minutes), temp and fan_speed; stop takes id."""
        if drying.get("status") and not HEAT_ENABLED:
            raise kobra.KobraError(tr(HEAT_OFF))
        for i in ace_ids:
            if drying.get("status"):
                self._post("/server/filament_hub/start_drying", {"id": i, "duration": int(drying.get("duration") or 0),
                                                                 "temp": int(drying.get("target_temp") or 0), "fan_speed": 0})
            else:
                self._post("/server/filament_hub/stop_drying", {"id": i})
        return True

    # files -------------------------------------------------------------------------------------------------------
    def list_files(self, timeout=15):
        listing = self._call("GET", "/server/files/list", {"root": "gcodes"}, timeout)
        rows = [{"filename": f["path"], "size": _int(f.get("size")) or 0, "timestamp": int(_num(f.get("modified")) or 0)}
                for f in (listing if isinstance(listing, list) else []) if isinstance(f, dict) and isinstance(f.get("path"), str)
                and not any(part.startswith(".") for part in f["path"].split("/")[:-1])]   # .thumbs/ and other hidden folders
        return sorted(rows, key=lambda f: -f["timestamp"])

    def file_details(self, filename, timeout=8):
        return {}   # no slicing details or thumbnail read here: the print uses the loaded slots in order

    def list_videos(self, timeout=15):
        return []

    def delete_files(self, filenames, timeout=8):
        filenames = list(filenames)
        if not filenames:
            raise kobra.KobraError(tr("no file to delete"))
        for name in filenames:
            self._call("DELETE", "/server/files/gcodes/" + urllib.parse.quote(name), timeout=timeout)
        return dict(OK)

    def upload(self, filename, source, upload_url, size=None, progress=None, cancelled=None):
        """Moonraker's multipart upload into the gcodes root, streamed as kobra.Printer streams its own."""
        if not filename or any(ch in filename for ch in '"\r\n'):
            raise kobra.KobraError(tr("unsupported file name for the printer"))
        if isinstance(source, str):
            with open(source, "rb") as f:
                f.seek(0, 2)
                total = f.tell()
                f.seek(0)
                return self._upload(filename, f, total, progress, cancelled)
        if size is None:
            raise kobra.KobraError("upload from a file object needs its size")
        return self._upload(filename, source, int(size), progress, cancelled)

    def _upload(self, filename, source, total, progress, cancelled):
        b = kobra.BOUNDARY
        head = ('--{b}\r\nContent-Disposition: form-data; name="root"\r\n\r\ngcodes\r\n--{b}\r\nContent-Disposition: '
                'form-data; name="file"; filename="{f}"\r\nContent-Type: application/octet-stream\r\n\r\n').format(b=b, f=filename).encode()
        tail = ("\r\n--%s--\r\n" % b).encode()
        conn = http.client.HTTPConnection(_bracket(self.host), self.port, timeout=30)
        try:
            conn.putrequest("POST", "/server/files/upload")
            conn.putheader("Content-Type", "multipart/form-data; boundary=" + b)
            conn.putheader("Content-Length", str(len(head) + total + len(tail)))
            conn.putheader("Connection", "close")
            conn.endheaders()
            conn.send(head)
            kobra.Printer._stream(conn, source, total, progress, cancelled)
            conn.send(tail)
            conn.sock.settimeout(180)   # Moonraker answers once the file is written
            resp = conn.getresponse()
            status = resp.status
            kobra._read_capped(resp, tr("the upload"))
        except (OSError, http.client.HTTPException) as e:
            raise kobra.KobraError(tr("upload to the printer failed (%s)") % e) from None
        finally:
            conn.close()
        if status not in (200, 201):
            raise kobra.KobraError(tr("the printer refused the upload: HTTP %d") % status)
        return dict(OK)

    def __getattr__(self, name):
        if name.startswith("_") or not callable(getattr(kobra.Printer, name, None)):
            raise AttributeError(name)   # only kobra.Printer's commands are refused; getattr(p, "places", ()) works

        def refused(*args, **kwargs):
            raise kobra.KobraError(tr(NOT_ON_RINKHALS))
        return refused
