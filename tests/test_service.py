"""Service end to end against FakeKobra on 127.0.0.1. Run: python3 -m unittest tests/test_service.py -v"""

import glob
import hashlib
import json
import os
import shutil
import socket
import ssl
import sys
import tempfile
import types
import threading
import time
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

from unittest import mock  # noqa: E402

import ace  # noqa: E402
import certs  # noqa: E402
import connection  # noqa: E402
import jobs  # noqa: E402
import kobra  # noqa: E402
import locate  # noqa: E402
import service  # noqa: E402
import usage  # noqa: E402
from fake_kobra import HOLDER_BOX, FakeKobra, make_tls_files  # noqa: E402

ACE0 = {"id": 0, "loaded_slot": -1, "auto_feed": 1, "slots": [
    {"index": 0, "status": 5, "type": "PLA", "color": [255, 0, 0]},
    {"index": 1, "status": 5, "type": "PETG", "color": [0, 0, 255]},
    {"index": 2, "status": 0, "type": "", "color": [0, 0, 0]},
    {"index": 3, "status": 5, "type": "PLA", "color": [0, 255, 0]}]}
READ_ONLY = {("info", "query"), ("print", "query"), ("multiColorBox", "getInfo")}


def wait(pred, timeout=8.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = pred()
        if value:
            return value
        time.sleep(0.02)
    raise AssertionError("timed out")


class FakeCamera:
    def __init__(self, get_url, on_frame, ffmpeg_path="", on_error=None, log=print):
        self.get_url, self.on_frame, self.on_error = get_url, on_frame, on_error
        self.calls = []

    def set_ffmpeg(self, path):
        self.calls.append(("ffmpeg", path))

    def start(self):
        self.calls.append("start")

    def stop(self):
        self.calls.append("stop")

    def ack(self):
        self.calls.append("ack")

    def resend_init(self):
        self.calls.append("resend")

    def close(self):
        self.calls.append("close")


# The two readers Service makes itself besides camera_factory and relay_factory's
MORE_READERS = {"ffmpeg_relay_factory": FakeCamera, "mjpeg_factory": FakeCamera}


class FakeSpoolman:
    spools_data = [{"id": 7, "location": "", "filament": {"id": 1, "name": "Red", "material": "PLA",
                                                         "color_hex": "FF0000", "vendor": {"name": "V"}}}]

    def __init__(self, url):
        self.url = url
        FakeSpoolman.locations = getattr(FakeSpoolman, "locations", {})

    def connect(self):
        return {"via": "direct"}

    def spools(self):
        return [dict(s, location=FakeSpoolman.locations.get(s["id"], "")) for s in self.spools_data]

    def set_location(self, sid, loc):
        FakeSpoolman.locations[sid] = loc

    used = []

    def use_weight(self, sid, grams):
        FakeSpoolman.used.append((sid, grams))


class Base(unittest.TestCase):
    state = "free"

    def setUp(self):
        self.fake = FakeKobra().start()
        self.addCleanup(self.fake.stop)
        f = self.fake
        f.reply("info", "query", {"printerName": "KX", "version": "2.1.0", "project": {"state": self.state, "taskid": "42"},
                                  "urls": {"fileUploadurl": f.upload_url, "rtspUrl": "rtsp://127.0.0.1:1/live"},
                                  "temp": {"curr_nozzle_temp": 25, "target_nozzle_temp": 0}})
        f.reply("print", "query", {"taskid": "42"}, state=self.state)
        f.reply("multiColorBox", "getInfo", {"multi_color_box": [ACE0]})
        self.tmp = tempfile.mkdtemp()
        self.published, self.logs = [], []
        self.svc = service.Service(self.published.append, self.logs.append, cert_dir=self.tmp, tls=lambda: None,
                                   http_port=f.http_port, mqtt_port=f.mqtt_port, camera_factory=FakeCamera,
                                   relay_factory=FakeCamera, spoolman_factory=FakeSpoolman, **MORE_READERS)
        self.addCleanup(self.svc.close)
        self.svc.set_target(service.Target(f.host, spoolman_url="http://spoolman.invalid"))
        self.conn = self.svc.connections[f.host]
        wait(lambda: self.conn.connected and self.conn.view()["multi_color_box"])

    def run_cmd(self, cmd, timeout=8.0, **args):
        rid = "r%d" % len(self.published) + cmd + str(time.monotonic())
        self.svc.submit(rid, cmd, args, self.svc.generation)
        return wait(lambda: next((m for m in self.published if m.get("type") == "reply" and m.get("id") == rid), None),
                    timeout)

    def sent(self, type_, action):
        return [r["msg"] for r in self.fake.requests if isinstance(r["msg"], dict)
                and (r["msg"].get("type"), r["msg"].get("action")) == (type_, action)]

    def kinds(self):
        return {(r["msg"]["type"], r["msg"]["action"]) for r in self.fake.requests if isinstance(r["msg"], dict)}

    def set_state(self, state):
        info = self.fake.replies.get(("info", "query"))
        if isinstance(info, dict) and isinstance(info.get("data"), dict):   # the 5 s info poll must agree
            info["data"] = {**info["data"], "project": {"state": state, "taskid": "42", "filename": "a.gcode"}}
        query = self.fake.replies.get(("print", "query"))
        if isinstance(query, dict):   # so is the print/query poll made while printing
            query["state"] = state
        self.fake.report("print/report", {"type": "print", "action": "start", "state": state,
                                          "data": {"taskid": "42", "filename": "a.gcode", "progress": 10}})
        wait(lambda: self.conn.view()["kobra_state"] == state)


class OtherSavedPrinters(Base):
    """X4: another saved printer's spools are never this one's, by the model-name rule or by the slot follower."""

    def setUp(self):
        super().setUp()
        saved = [{"id": "a", "name": "Anycubic Kobra X", "host": "localhost", "cloud": ""},
                 {"id": "b", "name": "Desk", "host": self.fake.host, "cloud": ""}]
        self.svc.set_target(service.Target(self.fake.host, name="Desk", spoolman_url="http://spoolman.invalid", saved=saved))
        self.addCleanup(setattr, FakeSpoolman, "locations", {})

    def test_the_model_name_of_another_saved_printer_does_not_bind(self):
        FakeSpoolman.locations = {7: "Anycubic Kobra X S1"}
        self.assertEqual(self.run_cmd("spools")["result"]["bindings"], {})

    def test_the_slot_follower_leaves_another_printers_spool(self):
        FakeSpoolman.locations = {7: "Anycubic Kobra X S1"}
        with self.svc.lock:
            self.svc._last_slots = {self.fake.host: {}}   # every loaded slot reads as changed
        self.svc._follow_slots()
        self.assertEqual(FakeSpoolman.locations[7], "Anycubic Kobra X S1")

    def test_the_slot_follower_links_on_a_printer_that_is_not_selected(self):
        """K9: a printer kept open (a tracked print) while another is selected is followed under its own name."""
        FakeSpoolman.locations = {}
        conn = wait(lambda: self.svc.connections.get(self.fake.host))
        wait(lambda: conn.connected)
        with self.svc.lock:
            self.svc._last_slots = {self.fake.host: {}}
            gen, target = self.svc.generation, self.svc.target
        self.svc._follow_one(gen, conn, target, False)
        self.assertRegex(FakeSpoolman.locations.get(7, ""), r"^Desk S\d+$")
        self.assertEqual(self.svc.bindings, {})   # the tab's own links are the selected printer's only
        notice = next(m["text"] for m in self.published if m.get("type") == "notice")
        self.assertTrue(notice.startswith("Desk: "), notice)
        self.assertNotIn("#", notice)


class Connect(Base):
    def test_fresh_connect_sends_only_read_only_queries(self):
        wait(lambda: READ_ONLY <= self.kinds())
        time.sleep(0.3)
        self.assertEqual(self.kinds(), READ_ONLY)
        self.assertEqual(len(self.fake.ctrl_calls), 1)

    def test_connect_command(self):
        reply = self.run_cmd("connect")
        self.assertEqual(reply["result"]["limits"], {"nozzle_max": 320, "bed_max": 120, "chamber_max": 0})
        self.assertEqual(reply["result"]["firmware"], "2.1.0")

    def test_status_while_leased(self):
        self.svc.touch(camera=False)
        msg = wait(lambda: next((m for m in self.published if m.get("type") == "status"), None))
        data = msg["data"]
        for key in set(kobra.VIEW_KEYS) - {"file_details"} | {"mode", "slots", "loaded_slot", "ace_units", "can"}:
            self.assertIn(key, data)
        self.assertNotIn("file_details", data)   # stale details of some file: skip names come from cmd objects
        self.assertEqual(data["upload_url"], "")
        self.assertEqual(data["mode"], "ace_direct")
        self.assertEqual([s["tray"] for s in data["slots"]], [0, 1, 2, 3])
        self.assertEqual(data["can"], {"pause": False, "resume": False, "stop": False, "move": True, "heat": True,
                                       "feed": True, "dry": True, "print": True, "console": False, "skip": False})
        self.assertEqual(data["ace_units"][0]["auto_feed"], True)
        self.assertEqual(msg["gen"], self.svc.generation)

    def test_a_hidden_page_lets_go_of_the_lease_at_once(self):
        self.svc.touch(camera=False)
        self.assertGreater(self.svc.lease_until, time.monotonic() + service.LEASE_SECONDS - 1)
        self.svc.touch(camera=False, hidden=True)
        self.assertEqual(self.svc.lease_until, 0.0)

    def test_no_secret_reaches_page_or_log(self):
        self.svc.touch(camera=False)
        wait(lambda: any(m.get("type") == "status" for m in self.published))
        self.fake.drop_clients()
        wait(lambda: len(self.fake.ctrl_calls) >= 2 and self.conn.connected)
        text = json.dumps(self.published) + "\n".join(map(str, self.logs))
        for secret in (self.fake.password, self.fake.token, self.fake.upload_token):
            self.assertNotIn(secret, text)

    def test_reconnects_after_drop(self):
        self.fake.drop_clients()
        wait(lambda: self.conn.connected and len(self.fake.ctrl_calls) == 2)   # credentials recovered again
        self.assertEqual(len(self.fake.client_ids), 2)

    def test_stale_generation(self):
        self.svc.submit("x", "connect", {}, gen=self.svc.generation + 5)
        reply = wait(lambda: next((m for m in self.published if m.get("id") == "x"), None))
        self.assertEqual(reply["error"], service.STALE)

    def test_destructive_file_commands_never_default_to_the_current_printer(self):
        for cmd, args in (("video_delete", {"name": "a.mp4"}), ("file_delete", {"names": ["a.gcode"]}),
                          ("file_print", {"name": "a.gcode"})):
            with mock.patch.object(self.svc, "cmd_" + cmd) as command:
                self.svc.submit(cmd, cmd, args)
                reply = wait(lambda: next((m for m in self.published if m.get("id") == cmd), None))
                self.assertEqual(reply.get("error"), service.STALE)
                command.assert_not_called()

    def test_unknown_command(self):
        self.assertIn("unknown command", self.run_cmd("__class__")["error"])


class LateAce(unittest.TestCase):
    """A Kobra X on firmware 1.1.5.1 showed "no filament slots" with 4 spools in its ACE: it answered only the
    connect's getInfo, before its ACE was there. Not a capture from that firmware (none exists yet): this fake
    answers the first getInfo with no boxes and later ones with the ACE and the spool holder, as KX-Bridge and
    Kobralink would see them by asking every poll."""

    def test_spooler_distinguishes_waiting_holder_late_ace_and_disconnect(self):
        state = kobra.State("Kobra X")
        state.set_model("20030", "Kobra X")
        held = {"type": "PLA", "color": [5, 4, 3], "private": "omit"}
        conn = types.SimpleNamespace(connected=True, view=lambda: {**state.view(), "holder": held})
        svc = types.SimpleNamespace(connections={"192.0.2.11:8000": conn})

        def shared():
            return service.Service.shared_printers(svc)[0]

        def report(boxes):
            state.apply("multiColorBox/report", {"state": "success", "data": {"multi_color_box": boxes}})

        for _ in range(kobra.EMPTY_BOX_REPORTS):
            report([None])
        for _ in range(kobra.EMPTY_BOX_REPORTS):
            self.assertFalse(shared()["boxes_reported"])
            self.assertNotIn("holder", shared())
            report([])
        self.assertEqual(shared(), {"host": "192.0.2.11:8000", "device": "", "connected": True,
                                    "boxes_reported": True, "boxes": [],
                                    "holder": {"type": "PLA", "color": [5, 4, 3]}})
        report([HOLDER_BOX, {**ACE0, "private": "omit", "slots": [
            {"index": 2, "type": "PETG", "color": [1, 2, 3], "status": 5, "consumables_percent": 67,
             "rfid": "private", "sku": "private", "url": "https://example.org/private"},
            {"index": 3, "type": "https://example.org/private", "color": ["private"] * 3}]}])
        row = shared()
        self.assertNotIn("holder", row)
        self.assertEqual([b["id"] for b in row["boxes"]], [-1, 0])
        self.assertEqual(row["boxes"][1]["slots"][0], {"index": 2, "type": "PETG", "color": [1, 2, 3],
                                                       "status": 5, "consumables_percent": 67})
        self.assertNotIn("private", json.dumps(row))
        conn.connected = False
        self.assertFalse(shared()["boxes_reported"])
        self.assertEqual(shared()["boxes"], [])
        self.assertNotIn("holder", shared())

    def test_held_printers_and_their_slots_are_shared_with_spooler(self):
        fake = FakeKobra().start()
        self.addCleanup(fake.stop)
        fake.reply("info", "query", {"printerName": "KX", "version": "1.1.5.1", "project": None,
                                     "urls": {"fileUploadurl": fake.upload_url, "rtspUrl": ""}}, state="done")
        fake.reply("print", "query", {}, state="free")
        fake.reply("multiColorBox", "getInfo", {"multi_color_box": [HOLDER_BOX, ACE0]}, state="success")
        svc = service.Service(lambda m: None, lambda m: None, cert_dir=tempfile.mkdtemp(), tls=lambda: None,
                              http_port=fake.http_port, mqtt_port=fake.mqtt_port, camera_factory=FakeCamera,
                              relay_factory=FakeCamera, spoolman_factory=FakeSpoolman)
        self.addCleanup(svc.close)
        pokes = []
        svc.peers = types.SimpleNamespace(presence=types.SimpleNamespace(poke=lambda: pokes.append(1)))
        with mock.patch.object(connection, "POLL_EVERY", 0.2):
            svc.set_target(service.Target(fake.host))
            conn = svc.connections[fake.host]
            wait(lambda: conn.connected and len(conn.view()["multi_color_box"]) == 2)
            shared = svc.shared_printers()
        self.assertEqual([(p["host"], p["connected"], len(p["boxes"])) for p in shared], [(fake.host, True, 2)])
        self.assertTrue(pokes)
        conn.mismatch = "other"   # a different printer answered there: not one Spooler should leave alone
        self.assertEqual(svc.shared_printers(), [])

    def test_slots_appear_on_a_later_poll(self):
        fake = FakeKobra().start()
        self.addCleanup(fake.stop)
        fake.reply("info", "query", {"printerName": "KX", "version": "1.1.5.1", "project": None,
                                     "urls": {"fileUploadurl": fake.upload_url, "rtspUrl": ""}}, state="done")
        fake.reply("print", "query", {}, state="free")
        fake.reply("multiColorBox", "getInfo", {"multi_color_box": []}, state="success")
        svc = service.Service(lambda m: None, lambda m: None, cert_dir=tempfile.mkdtemp(), tls=lambda: None,
                              http_port=fake.http_port, mqtt_port=fake.mqtt_port, camera_factory=FakeCamera,
                              relay_factory=FakeCamera, spoolman_factory=FakeSpoolman)
        self.addCleanup(svc.close)
        with mock.patch.object(connection, "POLL_EVERY", 0.2):
            svc.set_target(service.Target(fake.host))
            conn = svc.connections[fake.host]
            wait(lambda: conn.connected and conn.view()["firmware"] == "1.1.5.1")
            self.assertEqual(conn.view()["multi_color_box"], [])
            fake.reply("multiColorBox", "getInfo", {"head_tools_model": 1, "multi_color_box": [HOLDER_BOX, ACE0]},
                       state="success")
            wait(lambda: len(conn.view()["multi_color_box"]) == 2)
        data, _ = service.status_data(conn.view())
        self.assertEqual(data["mode"], "ace_hub")
        self.assertEqual(len(data["slots"]), 7)


class NoCert(unittest.TestCase):
    @mock.patch.object(certs, "bundled", return_value=None)   # no saved and no bundled certificate
    def test_no_certificate_flag(self, _bundled):
        with FakeKobra() as fake:
            published = []
            svc = service.Service(published.append, lambda m: None, cert_dir=tempfile.mkdtemp(),
                                  http_port=fake.http_port, mqtt_port=fake.mqtt_port, camera_factory=FakeCamera)
            try:
                svc.set_target(service.Target(fake.host))
                svc.submit("c", "connect", {})
                reply = wait(lambda: next((m for m in published if m.get("id") == "c"), None), 15)
                self.assertTrue(reply["no_certificate"])
                self.assertIn("Find Anycubic certificate", reply["error"])
                self.assertEqual(fake.ctrl_calls, [])     # nothing asked of the printer without a certificate
            finally:
                svc.close()


class IdleCommands(Base):
    def test_print_controls_refused_when_idle(self):
        for cmd in ("pause", "resume", "stop"):
            self.assertIn("not possible while the printer is idle", self.run_cmd(cmd)["error"])
        self.assertFalse(self.sent("print", "stop"))

    def test_set_temp_idle_clamps(self):
        self.assertEqual(self.run_cmd("set_temp", nozzle=999, bed=-5)["result"], {"nozzle": 320, "bed": 0})
        msg = wait(lambda: self.sent("tempature", "set"))[0]
        self.assertEqual(msg["data"], {"type": 2, "target_nozzle_temp": 320, "target_hotbed_temp": 0})

    def test_set_temp_chamber_refused_without_a_chamber_heater(self):
        self.assertIn("no chamber heater", self.run_cmd("set_temp", chamber=40)["error"])
        self.assertFalse(self.sent("tempature", "set"))

    def test_move_and_home(self):
        self.fake.reply("axis", "move", {})
        self.assertTrue(self.run_cmd("move", axis="y", distance=-5)["result"])
        self.assertEqual(self.sent("axis", "move")[0]["data"], {"axis": 2, "move_type": 0, "distance": 5.0})
        self.assertTrue(self.run_cmd("home", axes="z")["result"])
        self.assertEqual(self.sent("axis", "move")[1]["data"], {"axis": 3, "move_type": 2, "distance": 0})
        self.assertIn("no distance", self.run_cmd("move", axis="x", distance=0)["error"])

    def test_home_codes_follow_kx_bridge_issue_4(self):
        """KX-Bridge CHANGELOG 0.9.1-beta14 (its Issue #4, found on a real printer): axis 5 homes X, Y and Z,
        axis 4 homes X and Y. Kobralink's 4 for "all" would leave Z unhomed."""
        self.fake.reply("axis", "move", {})
        for axes, code in (("xyz", 5), ("xy", 4), ("z", 3)):
            before = len(self.sent("axis", "move"))
            self.assertTrue(self.run_cmd("home", axes=axes)["result"])
            self.assertEqual(self.sent("axis", "move")[before]["data"], {"axis": code, "move_type": 2, "distance": 0})

    def test_move_is_clamped_to_50_mm(self):   # L5: whatever the page sends
        self.fake.reply("axis", "move", {})
        self.assertTrue(self.run_cmd("move", axis="z", distance=-120)["result"])
        self.assertEqual(self.sent("axis", "move")[-1]["data"], {"axis": 3, "move_type": 0, "distance": 50.0})
        self.assertIn("axis", self.run_cmd("move", axis="e", distance=1)["error"])

    def test_fan_light(self):
        self.assertTrue(self.run_cmd("set_fan", pct=150)["result"])
        self.assertEqual(wait(lambda: self.sent("fan", "setSpeed"))[0]["data"], {"fan_speed_pct": 100})
        time.sleep(0.2)
        self.assertFalse(self.sent("print", "update"))   # idle: fan/setSpeed only
        self.assertTrue(self.run_cmd("set_light", on=True)["result"])
        self.assertEqual(wait(lambda: self.sent("light", "control"))[0]["data"], {"type": 3, "status": 1, "brightness": 100})
        self.assertTrue(self.run_cmd("set_light", on=False)["result"])
        self.assertEqual(wait(lambda: self.sent("light", "control")[1:])[0]["data"], {"type": 3, "status": 0, "brightness": 0})

    def test_device_asks_net_statistics_and_assist(self):
        self.fake.reply("properties", "read", {"assistant_settings": [{"option": 0, "value": 1}, {"option": 3, "value": 0}]})
        self.fake.reply("info", "net", {"mac": "AA:BB"})
        self.fake.reply("info", "statistic-query", {"print_total_minutes": 90, "print_count": 4})
        self.assertEqual(self.run_cmd("device")["result"], {"sent": True, "assist": True})
        for kind in (("info", "net"), ("info", "statistic-query"), ("properties", "read")):
            self.assertIn("/web/", next(r["topic"] for r in self.fake.requests if r["msg"] and
                                        (r["msg"]["type"], r["msg"]["action"]) == kind), kind)
        data = wait(lambda: (lambda d: d if d["mac"] and d["stats"] and d["assist"] else None)(self.svc._data(self.conn)))
        self.assertEqual((data["mac"], data["stats"], data["assist"]),
                         ("AA:BB", {"print_minutes": 90, "print_count": 4}, {0: True, 3: False}))

    def test_device_without_answers_leaves_the_fields_empty(self):
        """A firmware that ignores the Workbench queries (2.0.2.8 may): nothing is guessed."""
        self.fake.send_ack = False
        self.assertEqual(self.run_cmd("device", timeout=12)["result"], {"sent": True, "assist": False})
        data = self.svc._data(self.conn)
        self.assertEqual((data["mac"], data["stats"], data["assist"]), ("", {}, None))

    def test_assist_writes_only_reported_options(self):
        self.fake.reply("properties", "read", {"assistant_settings": [{"option": 3, "value": 0}]})
        self.run_cmd("device")
        wait(lambda: self.svc._data(self.conn)["assist"])
        self.fake.reply("properties", "write", {"assistant_settings": [{"option": 3, "value": 1}]})
        self.assertEqual(self.run_cmd("assist", option="breakAlert", on=True)["result"], {"confirmed": True})
        self.assertEqual(self.sent("properties", "write")[0]["data"], {"assistant_settings": [{"option": 3, "value": 1}]})
        wait(lambda: self.svc._data(self.conn)["assist"] == {3: True})
        self.assertIn("did not report", self.run_cmd("assist", option="belt", on=True)["error"])
        self.assertIn("unknown", self.run_cmd("assist", option="nozzle", on=True)["error"])
        self.assertEqual(len(self.sent("properties", "write")), 1)

    def test_assist_auto_feed_sets_every_ace(self):
        self.assertTrue(self.run_cmd("assist", option="autoFeed", on=False)["result"])
        self.assertEqual(wait(lambda: self.sent("multiColorBox", "setAutoFeed"))[0]["data"],
                         {"multi_color_box": [{"id": 0, "auto_feed": 0}]})

    def test_writes_wait_for_the_device_queries(self):
        """While the read-only queries are out, an assist write or a rename is refused: their answers share topics."""
        self.fake.send_ack = False   # unanswered: the device command waits its full 5 s
        self.conn.state._v["assist"] = {3: False}
        rid = "dev"
        self.svc.submit(rid, "device", {})
        wait(lambda: self.sent("properties", "read"))
        for cmd, args in (("assist", {"option": "breakAlert", "on": True}), ("rename", {"name": "Shop"})):
            self.assertIn("still being read", self.run_cmd(cmd, **args)["error"], cmd)
        self.assertFalse(self.kinds() & {("properties", "write"), ("info", "setPrinterName")})
        wait(lambda: next((m for m in self.published if m.get("id") == rid), None), 12)

    def test_rename_not_confirmed_by_an_unrelated_info_report(self):
        self.fake.reply("info", "setPrinterName", {"printerName": "Shop"})
        self.fake.replies[("info", "setPrinterName")]["action"] = "report"   # what every info poll answers with
        self.assertEqual(self.run_cmd("rename", name="Shop", timeout=20)["result"], {"confirmed": False, "name": "Shop"})

    def test_rename(self):
        self.fake.reply("info", "setPrinterName", {"printerName": "Shop"})
        result = self.run_cmd("rename", name="  Shop   X ", timeout=15)["result"]
        self.assertEqual(result["name"], "Shop X")
        self.assertEqual(self.sent("info", "setPrinterName")[0]["data"], {"printerName": "Shop X"})
        for bad in ("", "   ", "x" * (service.NAME_MAX + 1), "é" * (service.NAME_MAX // 2 + 1), 'a"b', "<b>", "a\\b", "a\x00b"):
            self.assertIn("bytes (UTF-8)", self.run_cmd("rename", name=bad)["error"], repr(bad))
        self.assertEqual(len(self.sent("info", "setPrinterName")), 1)
        self.assertEqual(self.run_cmd("rename", name="é" * (service.NAME_MAX // 2), timeout=15)["result"]["name"], "é" * 16)   # 32 bytes

    def test_speed_needs_a_print(self):
        self.assertIn("running print", self.run_cmd("set_speed", mode=3)["error"])

    def test_objects_needs_a_print(self):
        self.assertIn("no print is running", self.run_cmd("objects")["error"])
        self.assertFalse(self.sent("file", "fileDetails"))

    def test_retract_with_nothing_loaded_says_so(self):
        """No slot given (the Device tab's unload) and nothing loaded: a plain reason, never "slot 0 does not exist"."""
        error = self.run_cmd("slot_retract")["error"]
        self.assertEqual(error, service.NOTHING_LOADED)
        self.assertFalse(self.sent("multiColorBox", "feedFilament"))

    def test_slot_set_and_feed_with_ack(self):
        self.assertTrue(self.run_cmd("slot_set", slot=2, type="petg", colour="#00ff00")["result"])
        data = wait(lambda: self.sent("multiColorBox", "setInfo"))[0]["data"]
        self.assertEqual(data["multi_color_box"][0]["slots"][0], {"index": 2, "type": "PETG", "color": [0, 255, 0]})
        self.assertIn("empty", self.run_cmd("slot_feed", slot=2)["error"])
        self.assertTrue(self.run_cmd("slot_feed", slot=1)["result"])
        feed = wait(lambda: self.sent("multiColorBox", "feedFilament"))[0]["data"]
        self.assertEqual(feed["multi_color_box"][0]["feed_status"], {"slot_index": 1, "type": 1})
        box = dict(ACE0, feed_status={"current_status": 10, "slot_index": 1, "type": 1})
        self.fake.report("multiColorBox/report", {"type": "multiColorBox", "action": "update", "state": "success",
                                                  "data": {"multi_color_box": [box]}})
        acks = wait(lambda: [m for m in self.sent("multiColorBox", "feedFilament")
                             if m["data"]["multi_color_box"][0]["feed_status"]["type"] == 3], 6)
        self.assertEqual(acks[0]["data"]["multi_color_box"][0]["feed_status"]["slot_index"], 1)

    def test_dry_and_auto_feed(self):
        self.assertTrue(self.run_cmd("dry_start", aces=[0], temp=99, minutes=5)["result"])
        dry = wait(lambda: self.sent("multiColorBox", "setDry"))[0]["data"]["multi_color_box"][0]["drying_status"]
        self.assertEqual(dry, {"status": 1, "target_temp": 80, "duration": 10, "remain_time": 10})
        self.assertIn("ACE", self.run_cmd("dry_stop", aces=[3])["error"])
        self.assertTrue(self.run_cmd("auto_feed", ace=0, on=False)["result"])

    def test_spools_bind_unbind(self):
        self.assertEqual(self.run_cmd("spools")["result"]["spools"][0]["id"], 7)
        self.assertEqual(self.run_cmd("bind", slot=0, spool_id=7)["result"]["bindings"], {"0": 7})
        self.assertEqual(FakeSpoolman.locations[7], "Anycubic Kobra X S1")
        self.assertEqual(self.run_cmd("unbind", slot=0)["result"]["bindings"], {})
        self.assertEqual(FakeSpoolman.locations[7], "")

    def test_a_renamed_printer_keeps_its_spools(self):
        """PRINTERS-CRUD: Settings > Printers renames "Anycubic Kobra X" to "Shop": its Spoolman links move with it."""
        self.run_cmd("bind", slot=0, spool_id=7)
        moved = self.svc.relink_renamed("http://spoolman.invalid", {"Anycubic Kobra X": "Shop"})
        self.assertEqual((moved, FakeSpoolman.locations[7]), (1, "Shop S1"))
        self.assertEqual(self.svc.relink_renamed("http://spoolman.invalid", {"Other": "Desk"}), 0)   # not its link
        self.assertEqual(FakeSpoolman.locations[7], "Shop S1")
        self.assertEqual(self.svc.relink_renamed("", {"Shop": "Desk"}), 0)   # no Spoolman: nothing to move

    def test_agent_call_for_host(self):
        self.svc.call(self.fake.host, "set_light", on=False)
        self.assertEqual(wait(lambda: self.sent("light", "control"))[0]["data"]["status"], 0)


class CountingSpoolman(FakeSpoolman):
    """Counts what reaches Spoolman; `gate` (an Event) holds the list read, `fail` makes writes fail."""
    calls, gate, fail = [], None, False

    def connect(self):
        CountingSpoolman.calls.append("health")
        return {}

    def spools(self):
        CountingSpoolman.calls.append("list")
        if CountingSpoolman.gate is not None:
            CountingSpoolman.gate.wait(5)
        return super().spools()

    def set_location(self, sid, loc):
        CountingSpoolman.calls.append("patch")
        if CountingSpoolman.fail:
            raise service.sm.SpoolmanError("down")
        super().set_location(sid, loc)


class SpoolCache(Base):
    """Selecting a spool: the list is kept (memory and file) and served at once; a bind is optimistic and never waits
    for a list read."""

    def setUp(self):
        super().setUp()
        FakeSpoolman.locations = {}
        CountingSpoolman.calls, CountingSpoolman.gate, CountingSpoolman.fail = [], None, False
        self.svc.spoolman_factory = CountingSpoolman
        self.svc.spools_path = os.path.join(self.tmp, "spools.json")

    def test_cache_is_served_without_spoolman_and_survives_a_restart(self):
        self.assertEqual(self.run_cmd("spools_cache")["result"], {"spools": [], "bindings": {}, "cached": False})
        self.assertEqual(self.run_cmd("spools")["result"]["spools"][0]["id"], 7)
        CountingSpoolman.calls.clear()
        self.assertEqual(self.run_cmd("spools_cache")["result"]["spools"][0]["id"], 7)
        with self.svc.lock:   # as after a restart: nothing in memory, only the file
            self.svc.spools, self.svc._spool_cache, self.svc._spool_cache_read = [], None, False
        self.assertEqual(self.run_cmd("spools_cache")["result"]["spools"][0]["id"], 7)
        self.assertEqual(CountingSpoolman.calls, [])

    def test_a_bind_does_not_fail_when_the_list_cant_be_kept(self):
        """Review r2 (Gemini): _remember_spools ("never raises") let an OSError from spools.json through, so a bind
        Spoolman had already taken was reported as failed."""
        with mock.patch.object(service.peers, "write_json", side_effect=PermissionError("in use")):
            self.assertEqual(self.run_cmd("spools")["result"]["spools"][0]["id"], 7)
            self.assertEqual(self.run_cmd("bind", slot=0, spool_id=7)["result"]["bindings"], {"0": 7})

    def test_cache_of_another_spoolman_is_not_shown(self):
        self.run_cmd("spools")
        with self.svc.lock:
            self.svc.spools, self.svc._spool_cache = [], {**self.svc._spool_cache, "url": "http://elsewhere"}
        self.assertEqual(self.run_cmd("spools_cache")["result"]["spools"], [])

    def test_bind_with_a_cached_list_is_one_write_and_no_read(self):
        self.run_cmd("spools")
        CountingSpoolman.calls.clear()
        self.assertEqual(self.run_cmd("bind", slot=0, spool_id=7)["result"]["bindings"], {"0": 7})
        self.assertEqual(CountingSpoolman.calls, ["patch"])   # the list is not read again, nor Spoolman probed again
        self.assertEqual(self.run_cmd("spools_cache")["result"]["spools"][0]["location"], "Anycubic Kobra X S1")

    def test_bind_does_not_wait_for_a_slow_list_read(self):
        self.run_cmd("spools")
        CountingSpoolman.gate = threading.Event()
        self.addCleanup(CountingSpoolman.gate.set)
        self.svc.submit("slow", "spools", {})
        wait(lambda: CountingSpoolman.calls.count("list") == 2)
        self.assertEqual(self.run_cmd("bind", slot=1, spool_id=7, timeout=3.0)["result"]["bindings"], {"1": 7})
        CountingSpoolman.gate.set()
        wait(lambda: next((m for m in self.published if m.get("id") == "slow"), None))
        self.assertEqual(self.svc.bindings, {1: 7})   # the read that started before the bind does not undo it

    def test_a_refused_bind_puts_the_links_back(self):
        self.run_cmd("spools")
        self.run_cmd("bind", slot=0, spool_id=7)
        CountingSpoolman.fail = True
        self.assertIn("down", self.run_cmd("bind", slot=2, spool_id=7)["error"])
        self.assertEqual(self.svc.bindings, {0: 7})
        self.assertIn("down", self.run_cmd("unbind", slot=0)["error"])
        self.assertEqual(self.svc.bindings, {0: 7})


class PrintingCommands(Base):
    def setUp(self):
        super().setUp()
        self.set_state("printing")

    def test_refusals_while_printing(self):
        for cmd, args in (("move", {"axis": "x", "distance": 1}), ("home", {"axes": "xyz"}), ("motors_off", {}),
                          ("slot_feed", {"slot": 0}), ("file_print", {"name": "a.gcode"}), ("resume", {})):
            self.assertIn("printing", self.run_cmd(cmd, **args)["error"], cmd)
        self.assertFalse(self.kinds() & {("axis", "move"), ("axis", "turnOff"), ("multiColorBox", "feedFilament"),
                                         ("print", "start"), ("print", "resume")})

    def test_new_job_rejects_controls_confirmed_for_the_previous_run(self):
        old = self.conn.view()["job_id"]
        self.set_state("free")
        self.set_state("printing")
        for cmd in ("pause", "stop", "objects", "skip_objects"):
            args = {"names": ["B"]} if cmd == "skip_objects" else {}
            self.assertIn("print changed", self.run_cmd(cmd, job_id=old, **args)["error"])
        self.assertFalse(self.kinds() & {("print", "pause"), ("print", "stop"), ("skip", "start"), ("file", "fileDetails")})

    def test_skip_rechecks_job_after_object_lookup(self):
        old = self.conn.view()["job_id"]

        def changed(name):
            self.set_state("free")
            self.set_state("printing")
            return {"objects_skip_parts": ["B"]}

        with mock.patch.object(self.conn.printer, "file_details", changed):
            self.assertIn("print changed", self.run_cmd("skip_objects", job_id=old, names=["B"])["error"])
        self.assertFalse(self.sent("skip", "start"))

    def test_unknown_printer_refuses_skip_before_asking_for_details(self):
        self.conn.state.set_model("29999", "Unlisted")
        self.assertIn("error", self.run_cmd("skip_objects", names=["B"]))
        self.assertFalse(self.kinds() & {("skip", "start"), ("file", "fileDetails")})

    def test_pause_and_stop_carry_task_id(self):
        self.fake.reply("print", "pause", {}, state="paused")
        self.assertEqual(self.run_cmd("pause")["result"], {"confirmed": True})
        self.assertEqual(self.sent("print", "pause")[0]["data"], {"taskid": "42"})
        self.fake.reply("print", "stop", {}, state="stoped")
        self.assertEqual(self.run_cmd("stop", job_id=self.conn.view()["job_id"])["result"], {"confirmed": True})

    def test_printer_settings_refused_while_printing(self):
        """Print Assist and the printer's name change only on an idle printer."""
        self.conn.state._v["assist"] = {3: False}
        for cmd, args in (("assist", {"option": "breakAlert", "on": True}), ("assist", {"option": "autoFeed", "on": True}),
                          ("rename", {"name": "Shop"})):
            self.assertIn("printing", self.run_cmd(cmd, **args)["error"], cmd)
        self.assertFalse(self.kinds() & {("properties", "write"), ("info", "setPrinterName"), ("multiColorBox", "setAutoFeed")})

    def test_fan_while_printing_sends_set_speed_then_print_update(self):
        """fan/setSpeed (verified) is always sent; print/update (Anycubic's page, untested) only as a second message."""
        self.assertTrue(self.run_cmd("set_fan", pct=40)["result"])
        self.assertEqual(wait(lambda: self.sent("fan", "setSpeed"))[0]["data"], {"fan_speed_pct": 40})
        msg = wait(lambda: self.sent("print", "update"))[0]
        self.assertEqual(msg["data"], {"taskid": "42", "settings": {"fan_speed_pct": 40}})
        kinds = [(r["msg"]["type"], r["msg"]["action"]) for r in self.fake.requests if isinstance(r["msg"], dict)]
        self.assertLess(kinds.index(("fan", "setSpeed")), kinds.index(("print", "update")))

    def test_device_queries_never_sent_while_printing(self):
        self.assertIn("printing", self.run_cmd("device")["error"])
        self.assertFalse(self.kinds() & {("info", "net"), ("info", "statistic-query"), ("properties", "read")})

    def test_temperature_while_printing_uses_print_update(self):
        self.run_cmd("set_temp", nozzle=215.4)
        msg = wait(lambda: self.sent("print", "update"))[0]
        self.assertEqual(msg["data"], {"taskid": "42", "settings": {"target_nozzle_temp": 215}})
        self.assertIn("/web/", next(r["topic"] for r in self.fake.requests if r["msg"] is msg))

    def test_speed(self):
        self.assertIn("1 (quiet) to 3 (sport)", self.run_cmd("set_speed", mode=4)["error"])
        self.assertTrue(self.run_cmd("set_speed", mode=3)["result"])
        self.assertEqual(wait(lambda: self.sent("print", "update"))[0]["data"]["settings"], {"print_speed_mode": 3})

    def test_objects_of_the_running_file(self):
        self.fake.reply("file", "fileDetails", {"root": "local", "filename": "/a.gcode", "file_details": {"objects_skip_parts": ["A", {"name": "B"}, 7]}})
        self.fake.report("skip/report", {"type": "skip", "action": "update", "state": "success",
                                         "data": {"objects_skip_parts": ["A"]}})
        wait(lambda: self.conn.view()["skipped_objects"])
        result = self.run_cmd("objects")["result"]
        self.assertEqual(result, {"filename": "a.gcode", "objects": ["A", "B", "7"], "skipped": ["A"], "shapes": {}, "bed": []})
        asked = self.sent("file", "fileDetails")[-1]["data"]
        self.assertEqual(asked["filename"], "a.gcode")

    def test_objects_carry_the_outlines_kobra_control_sent(self):
        """GitHub #205: the outlines read from the G-code this plugin uploaded (gcode_check.objects) come with the
        printer's names; an object without one is still listed, and another printer's file of the same name has none."""
        self.fake.reply("file", "fileDetails", {"root": "local", "filename": "/a.gcode",
                                                "file_details": {"objects_skip_parts": ["obj_1_A", "B"]}})
        square = {"center": [5, 5], "polygon": [[0, 0], [10, 0], [10, 10], [0, 10]]}
        self.svc.object_shapes = {(self.fake.host, "a.gcode"): {"shapes": {"A": square}, "bed": [[0, 0], [250, 0], [250, 250]]},
                                  ("10.9.9.9", "a.gcode"): {"shapes": {"B": square}, "bed": []}}
        result = self.run_cmd("objects")["result"]
        self.assertEqual(result["objects"], ["obj_1_A", "B"])
        self.assertEqual(result["shapes"], {"obj_1_A": square})
        self.assertEqual(result["bed"], [[0, 0], [250, 0], [250, 250]])

    def test_objects_without_outlines(self):
        self.fake.reply("file", "fileDetails", {"root": "local", "filename": "/a.gcode", "file_details": {"objects_skip_parts": ["A"]}})
        result = self.run_cmd("objects")["result"]
        self.assertEqual((result["shapes"], result["bed"]), ({}, []))

    def test_skip_is_lan_only(self):
        view = {**self.conn.view(), "state": "printing", "connected": True}
        self.assertTrue(service.can_flags(view)["skip"])
        self.assertTrue(service.can_flags({**view, "state": "paused"})["skip"])
        self.assertFalse(service.can_flags({**view, "state": "free"})["skip"])
        self.assertFalse(service.can_flags({**view, "transport": "cloud"})["skip"])
        self.assertFalse(service.can_flags({**view, "transport": "rinkhals"})["skip"])

    def test_skip_checks_names_against_the_running_file(self):
        self.fake.reply("file", "fileDetails", {"root": "local", "filename": "/a.gcode", "file_details": {"objects_skip_parts": ["A", "B"]}})
        self.fake.reply("skip", "start", {})
        self.assertIn("not in a.gcode: Z", self.run_cmd("skip_objects", names=["B", "Z"])["error"])
        self.assertFalse(self.sent("skip", "start"))
        self.assertTrue(self.run_cmd("skip_objects", names=["B"])["result"])
        self.assertEqual(self.sent("skip", "start")[0]["data"], {"objects_skip_parts": ["B"]})

    def test_objects_without_an_answer(self):
        self.set_state("printing")   # the scripted info poll answers "free" otherwise
        self.fake.send_ack = False
        self.assertIn("did not answer the details of a.gcode", self.run_cmd("objects", timeout=15)["error"])
        self.fake.send_ack = True   # received, no report: told apart from "did not answer"
        self.assertIn("received the details of a.gcode but reported no result", self.run_cmd("objects", timeout=15)["error"])

    def test_print_job_refused(self):
        path = make_3mf(self.tmp)
        with self.assertRaisesRegex(kobra.KobraError, "printing"):
            self.svc.print_job(self.fake.host, path, 1, "cube", [0], [{"colour": "#FF0000", "type": "PLA"}])
        self.assertEqual(self.fake.uploads, [])


GCODE = b"; HEADER\nG28\nG1 X10\n" * 50


def make_3mf(folder, plate=1, weights=((1, "3.5"), (2, "1.25"))):
    path = os.path.join(folder, "job.3mf")
    fil = "".join('<filament id="%d" type="PLA" used_g="%s"/>' % w for w in weights)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("Metadata/plate_%d.gcode" % plate, GCODE)
        z.writestr("Metadata/slice_info.config",
                   '<config><plate><metadata key="index" value="%d"/>%s</plate></config>' % (plate, fil))
        z.writestr("../evil.gcode", b"x")
    return path


class JobsMaterial(Base):
    """print_job refuses a filament sent to a slot of another material family, also when the slot changed during
    the upload (the check runs again under start_lock)."""

    def setUp(self):
        super().setUp()
        self.fake.print_start = "ok"

    def test_other_material_refused_before_upload(self):
        tray_petg = 1   # ACE0 slot 2 (PETG)
        with self.assertRaises(kobra.KobraError):
            self.svc.print_job(self.fake.host, make_3mf(self.tmp), 1, "cube", [tray_petg], [{"colour": "#FF0000", "type": "PLA"}])
        self.assertEqual(self.fake.uploads, [])

    def test_slot_swapped_during_upload_refused_before_start(self):
        real = self.svc._data

        def stage(name):   # from now on the printer reports PETG in slot 1, as after a swap on the touchscreen
            if name == "start":
                self.svc._data = lambda conn=None: {**real(conn), "slots": [
                    {**s, "type": "PETG"} if s["global_index"] == 0 else s for s in real(conn)["slots"]]}
        with self.assertRaises(kobra.KobraError) as e:
            self.svc.print_job(self.fake.host, make_3mf(self.tmp), 1, "cube", [0], [{"colour": "#FF0000", "type": "PLA"}],
                               stage=stage)
        self.assertIn("another material", str(e.exception))
        self.assertEqual(len(self.fake.uploads), 1)
        self.assertEqual(self.sent("print", "start"), [])

    def test_auto_feed_after_checks(self):
        self.svc.print_job(self.fake.host, make_3mf(self.tmp), 1, "cube", [0], [{"colour": "#FF0000", "type": "PLA"}],
                           auto_feed=False)
        self.assertEqual(wait(lambda: self.sent("multiColorBox", "setAutoFeed"))[0]["data"]["multi_color_box"][0]["auto_feed"], 0)

    def test_auto_feed_failure_is_told_and_the_print_starts(self):
        notices = []
        with mock.patch.object(self.svc, "call", side_effect=kobra.KobraError("refused")):
            self.svc.print_job(self.fake.host, make_3mf(self.tmp), 1, "cube", [0], [{"colour": "#FF0000", "type": "PLA"}],
                               auto_feed=False, notice=notices.append)
        wait(lambda: self.sent("print", "start"))
        self.assertIn("auto feed", notices[0])

    def test_auto_feed_not_sent_when_refused(self):
        with self.assertRaises(kobra.KobraError):
            self.svc.print_job(self.fake.host, make_3mf(self.tmp), 1, "cube", [1], [{"colour": "#FF0000", "type": "PLA"}],
                               auto_feed=False)
        self.assertEqual(self.sent("multiColorBox", "setAutoFeed"), [])


class Jobs(Base):
    def setUp(self):
        super().setUp()
        self.fake.print_start = "ok"
        self.tempdir = tempfile.mkdtemp()
        self.addCleanup(setattr, tempfile, "tempdir", tempfile.tempdir)
        tempfile.tempdir = self.tempdir

    def test_print_job_uploads_plate_and_starts_with_trays(self):
        stages, progress = [], []
        name = self.svc.print_job(self.fake.host, make_3mf(self.tmp), 1, "My cube/1", [1, 3],
                                  [{"colour": "#112233", "type": "PETG"}, {"colour": "00FF00FF", "type": "PLA"}],
                                  {"auto_leveling": True}, lambda s, t: progress.append((s, t)), lambda: False,
                                  stages.append)
        self.assertEqual(name, "My cube_1.gcode")
        self.assertEqual(stages, ["upload", "start"])
        self.assertEqual(self.fake.uploads[0]["filename"], name)
        self.assertEqual(self.fake.uploads[0]["data"], GCODE)
        self.assertEqual(progress[-1], (len(GCODE), len(GCODE)))
        start = wait(lambda: self.sent("print", "start"))[0]["data"]
        self.assertEqual(start["filename"], name)
        self.assertEqual(start["task_settings"]["auto_leveling"], 1)
        mapping = start["ams_settings"]["ams_box_mapping"]
        self.assertEqual([(m["paint_index"], m["ams_index"], m["material_type"]) for m in mapping],
                         [(0, 1, "PETG"), (1, 3, "PLA")])
        self.assertEqual(mapping[0]["paint_color"], [0x11, 0x22, 0x33, 255])
        self.assertEqual(glob.glob(os.path.join(self.tempdir, "kobracontrol-*")), [])   # temp G-code removed
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(self.tmp), "evil.gcode")))

    def test_print_and_send_remember_the_outlines(self):
        """GitHub #205: print_job and send_file read the plate's object outlines for the skip preview; a file without
        them leaves nothing behind, and a G-code read failure never fails the print."""
        gcode = (b"; EXECUTABLE_BLOCK_START\nEXCLUDE_OBJECT_DEFINE NAME=A CENTER=5,5 POLYGON=[[0,0],[10,0],[10,10]]\n"
                 + GCODE + b"; printable_area = 0x0,250x0,250x250\n")
        path = os.path.join(self.tmp, "o.gcode")
        with open(path, "wb") as f:
            f.write(gcode)

        class Now:   # the outlines are read on their own thread: here at once, so absence can be asserted
            def __init__(self, target, args, **_):
                self.run = lambda: target(*args)

            def start(self):
                self.run()
        self.enterContext(mock.patch.object(jobs.threading, "Thread", Now))
        name = self.svc.print_job(self.fake.host, path, 1, "cube", [0], [{"colour": "#FF0000", "type": "PLA"}])
        shapes = self.svc.object_shapes[(self.fake.host, name)]
        self.assertEqual(shapes["shapes"], {"A": {"center": [5, 5], "polygon": [[0, 0], [10, 0], [10, 10]]}})
        self.assertEqual(shapes["bed"], [[0, 0], [250, 0], [250, 250]])
        sent = self.svc.send_file(self.fake.host, make_3mf(self.tmp), "plain")
        self.assertNotIn((self.fake.host, sent), self.svc.object_shapes)
        with mock.patch.object(jobs.gcode_check, "objects", side_effect=OSError("boom")):
            self.svc.send_file(self.fake.host, path, "again")
        self.assertNotIn((self.fake.host, "again.gcode"), self.svc.object_shapes)

    def test_print_job_records_usage(self):
        self.svc.print_job(self.fake.host, make_3mf(self.tmp), 1, "cube", [0, 1],
                           [{"colour": "#FF0000", "type": "PLA"}, {"colour": "#0000FF", "type": "PETG"}])
        jobs = list(self.svc.ledger.jobs.values())
        self.assertEqual(jobs[0].per_slot, {0: 3.5, 1: 1.25})

    def test_switching_printers_mid_print_still_books_the_job(self):
        """K1: the printer switched away from keeps its connection while its print runs: the finish is seen and booked,
        then the connection is let go."""
        FakeSpoolman.used, FakeSpoolman.locations = [], {7: "Anycubic Kobra X S1"}
        self.svc.print_job(self.fake.host, make_3mf(self.tmp), 1, "a", [0], [{"colour": "#FF0000", "type": "PLA"}])
        self.set_state("printing")
        wait(lambda: all(j.armed for j in self.svc.ledger.pending()))
        self.svc.set_target(service.Target("localhost", spoolman_url="http://spoolman.invalid"))
        self.assertIs(self.svc.connections.get(self.fake.host), self.conn)
        self.set_state("finished")
        wait(lambda: FakeSpoolman.used == [(7, 3.5)])
        wait(lambda: self.fake.host not in self.svc.connections)

    def test_a_printer_switched_away_from_is_released_once_its_job_is_too_old(self):
        """A kept connection is not kept forever: a job past JOB_TTL (the printer stayed offline) no longer holds it."""
        self.svc.print_job(self.fake.host, make_3mf(self.tmp), 1, "a", [0], [{"colour": "#FF0000", "type": "PLA"}])
        self.svc.set_target(service.Target("localhost", spoolman_url="http://spoolman.invalid"))
        self.assertIn(self.fake.host, self.svc.connections)
        self.fake.stop()   # offline from now on: the ledger never sees the job again
        wait(lambda: not self.conn.connected, 15)
        for job in self.svc.ledger.pending():
            job.created -= usage.JOB_TTL + 1
        self.svc._changed.set()
        wait(lambda: self.fake.host not in self.svc.connections)

    def test_the_job_keeps_the_printer_it_was_sent_to(self):
        """K3: a switch during the upload books the print under the printer it went to."""
        saved = [{"id": "a", "name": "Shop", "host": self.fake.host, "cloud": ""},
                 {"id": "b", "name": "Desk", "host": "localhost", "cloud": ""}]
        self.svc.set_target(service.Target(self.fake.host, name="Shop", spoolman_url="http://spoolman.invalid", saved=saved))

        def progress(sent, total):
            with self.svc.lock:
                self.svc.target = service.Target("localhost", name="Desk", spoolman_url="http://other.invalid", saved=saved)
        self.svc.print_job(self.fake.host, make_3mf(self.tmp), 1, "cube", [0], [{"colour": "#FF0000", "type": "PLA"}],
                           progress=progress)
        job = self.svc.ledger.pending()[0]
        self.assertEqual((job.printer_name, job.others, job.spoolman_url), ("Shop", ["Desk"], "http://spoolman.invalid"))

    def test_bad_tray_refused_before_upload(self):
        with self.assertRaisesRegex(kobra.KobraError, "tray 2 is empty"):
            self.svc.print_job(self.fake.host, make_3mf(self.tmp), 1, "cube", [2], [{"colour": "#FF0000", "type": "PLA"}])
        self.assertEqual(self.fake.uploads, [])

    def test_missing_plate(self):
        with self.assertRaisesRegex(kobra.KobraError, "plate 2"):
            self.svc.print_job(self.fake.host, make_3mf(self.tmp), 2, "cube", [0], [{"colour": "#FF0000"}])

    def test_cancel_during_upload(self):
        calls = []

        def cancelled():
            calls.append(1)
            return len(calls) > 1
        big = os.path.join(self.tmp, "big.gcode")
        with open(big, "wb") as f:
            f.write(b"G1 X1\n" * 200000)
        with self.assertRaises(kobra.Cancelled):
            self.svc.print_job(self.fake.host, big, 1, "big", [0], [{"colour": "#FF0000"}], cancelled=cancelled)
        time.sleep(0.2)
        self.assertFalse(self.sent("print", "start"))

    def test_send_file_uploads_only(self):
        self.assertEqual(self.svc.send_file(self.fake.host, make_3mf(self.tmp), "part"), "part.gcode")
        self.assertEqual(self.fake.uploads[0]["data"], GCODE)
        time.sleep(0.2)
        self.assertFalse(self.sent("print", "start"))

    def test_no_trays_uses_loaded_slots(self):
        self.svc.print_job(self.fake.host, make_3mf(self.tmp), 1, "cube", [-1], [{"colour": "#FF0000"}])
        mapping = wait(lambda: self.sent("print", "start"))[0]["data"]["ams_settings"]["ams_box_mapping"]
        self.assertEqual([m["ams_index"] for m in mapping], [0, 1, 3, 3])


def start_mapping(test):
    start = wait(lambda: test.sent("print", "start"))[0]["data"]
    return [m["ams_index"] for m in start["ams_settings"]["ams_box_mapping"]]


class Files(Base):
    def test_active_print_protects_the_whole_batch_before_the_lan_request(self):
        self.fake.reply("file", "listLocal", {"records": []}, code=200)
        self.fake.reply("file", "deleteBatch", {}, code=200)
        for state in ("printing", "paused"):
            self.set_state(state)
            self.assertIn("a.gcode", self.run_cmd("file_delete", names=["b.gcode", "a.gcode"])["error"])
            self.assertFalse(self.sent("file", "deleteBatch"))
        self.assertIn("files", self.run_cmd("file_delete", names=["b.gcode"])["result"])
        self.assertEqual(len(self.sent("file", "deleteBatch")), 1)

    def test_list_details_delete_print(self):
        records = [{"filename": "a.gcode", "size": 10, "timestamp": 2}, {"filename": "b.gcode", "size": 5, "timestamp": 1}]
        self.fake.reply("file", "listLocal", {"records": records}, code=200)
        self.fake.reply("file", "fileDetails", {"root": "local", "filename": "/a.gcode", "file_details": {"thumbnail": "iVBORw0KGgo=", "objects_skip_parts": ["A"]}})
        self.fake.reply("file", "deleteBatch", {}, code=200)
        self.fake.print_start = "ok"
        self.assertEqual([r["name"] for r in self.run_cmd("files")["result"]["files"]], ["a.gcode", "b.gcode"])
        details = self.run_cmd("file_details", name="a.gcode")["result"]
        self.assertTrue(details["thumbnail"].startswith("data:image/png;base64,"))
        self.assertEqual((details["materials"], details["info"]["model_ok"]), ([], True))   # no paint_infos in this fake
        self.assertTrue(self.run_cmd("file_print", name="a.gcode", auto_leveling=True)["result"])
        self.assertEqual(start_mapping(self), [0, 1, 3, 3])   # the loaded ACE slots, Kobralink's auto mapping
        start = wait(lambda: self.sent("print", "start"))[0]["data"]
        self.assertEqual((start["filename"], start["filesize"]), ("a.gcode", 10))
        self.assertIn("files", self.run_cmd("file_delete", names=["b.gcode"])["result"])
        self.assertIn("path separators", self.run_cmd("file_details", name="../x")["error"])

    def test_several_files_are_deleted_in_one_message(self):
        """The Files tab's multi-select: one file/deleteBatch carries every selected name, in the order chosen."""
        records = [{"filename": name, "size": 1, "timestamp": i} for i, name in enumerate(("a.gcode", "b.gcode", "c.gcode"))]
        self.fake.reply("file", "listLocal", {"records": records}, code=200)
        self.fake.reply("file", "deleteBatch", {}, code=200)
        self.assertIn("files", self.run_cmd("file_delete", names=["c.gcode", "a.gcode"])["result"])
        sent = self.sent("file", "deleteBatch")
        self.assertEqual([m["data"] for m in sent], [{"root": "local", "files": [{"path": "/", "filename": "c.gcode"},
                                                                                  {"path": "/", "filename": "a.gcode"}]}])
        self.assertIn("no files chosen", self.run_cmd("file_delete", names=[])["error"])


VIDEO = {"createTime": 1794838471, "duration": 6, "fileKey": "f" * 32, "fileSize": 109048,
         "file_image": "benchy-20261116215053_8_6.jpg", "filename": "benchy-20261116215053_8.mp4", "main_file_name": "benchy"}
ABORTED = {**VIDEO, "createTime": 1794000000, "duration": 0, "fileSize": 156, "filename": "cube-20261107_1.mp4",
           "main_file_name": "cube"}


class Videos(Base):
    """Time-lapse videos: the page's `videos` and `video_delete` commands (docs/architecture.md)."""

    def script(self):
        self.fake.reply("file", "listVideo", {"records": [ABORTED, VIDEO, {"filename": "../x.mp4"}, "junk"]})
        self.fake.reply("file", "deleteVideo", None, state="success")

    def test_list_newest_first_with_the_aborted_one_marked(self):
        self.script()
        self.assertEqual(self.run_cmd("videos")["result"], {"videos": [
            {"filename": "benchy-20261116215053_8.mp4", "name": "benchy", "created": 1794838471, "duration": 6,
             "size": 109048, "empty": False},
            {"filename": "cube-20261107_1.mp4", "name": "cube", "created": 1794000000, "duration": 0, "size": 156,
             "empty": True}]})
        self.assertEqual(self.sent("file", "listVideo")[0]["data"], {"page_num": 1, "page_size": 200, "path": "/", "keyword": ""})

    def test_delete_sends_one_named_video(self):
        self.script()
        self.assertEqual(self.run_cmd("video_delete", name="cube-20261107_1.mp4")["result"], {"deleted": "cube-20261107_1.mp4"})
        self.assertEqual([m["data"] for m in self.sent("file", "deleteVideo")], [{"path": "/", "filename": "cube-20261107_1.mp4"}])

    def test_a_name_that_is_not_a_plain_mp4_name_is_refused_before_the_printer(self):
        self.script()
        for bad in ("../x.mp4", "x/y.mp4", "x\\y.mp4", "a.gcode", "", ".mp4", "x" * 300 + ".mp4", 5, None, ["a.mp4"]):
            self.assertIn("error", self.run_cmd("video_delete", name=bad), repr(bad))
        self.assertIn("error", self.run_cmd("video_delete"))                       # no name at all
        self.assertIn("error", self.run_cmd("video_delete", names=["a.mp4"]))      # the file command's argument
        self.assertEqual(self.sent("file", "deleteVideo"), [])

    def test_what_the_printer_refuses_is_an_error_with_its_code(self):
        self.fake.reply("file", "listVideo", None, state="failed", code=10112)
        self.fake.reply("file", "deleteVideo", None, state="failed", code=10110)
        self.assertIn("10112", self.run_cmd("videos")["error"])
        self.assertIn("10110", self.run_cmd("video_delete", name="a.mp4")["error"])

    def test_nothing_else_is_sent(self):
        self.script()
        before = self.kinds()
        self.run_cmd("videos")
        self.run_cmd("video_delete", name="a.mp4")
        self.assertEqual(self.kinds() - before - READ_ONLY, {("file", "listVideo"), ("file", "deleteVideo")})


class VideosWhilePrinting(Videos):
    """Listing and deleting videos does not move the printer: both work during a print."""

    def setUp(self):
        super().setUp()
        self.set_state("printing")


if __name__ == "__main__":
    unittest.main()


class Preparing(Base):
    def test_pause_refused_while_preparing_but_stop_allowed(self):
        self.set_state("auto_leveling")
        self.svc.touch(camera=False)
        data = wait(lambda: next((m["data"] for m in reversed(self.published) if m.get("type") == "status"
                                  and m["data"]["preparing"]), None))
        self.assertEqual((data["can"]["pause"], data["can"]["stop"]), (False, True))
        self.assertIn("not possible", self.run_cmd("pause")["error"])


class FakePeers:
    def __init__(self, spooler_state, stock_state):
        self.spooler_state, self.stock_state = spooler_state, stock_state

    def want_stock(self, refresh):
        pass

    def stock(self):
        return ({"state": self.spooler_state, "text": "", "detail": "", "version": "1", "session": "s", "origin": ""},
                {"state": self.stock_state, "code": "waiting", "text": "", "rows": [], "key": "", "ts": 0})


class Stock(Base):
    def stock(self):
        return self.run_cmd("stock")["result"]

    def test_reasons(self):
        self.svc.own_stock = lambda target, refresh=False: None   # no Spoolman of Kobra Control's own to list instead
        self.assertEqual((self.stock()["available"], self.stock()["reason"]), (False, "absent"))   # no Spooler link
        self.svc.peers = FakePeers("active", "missing")
        self.assertEqual(self.stock()["reason"], "waiting")
        self.svc._stock_missing_since -= service.STOCK_UNSUPPORTED_S
        self.assertEqual(self.stock()["reason"], "unsupported")   # released Spooler publishes only for u1control
        self.svc.peers = FakePeers("active", "stale")
        self.assertEqual(self.stock()["reason"], "stale")
        self.svc.peers = FakePeers("active", "ok")
        self.assertEqual((self.stock()["available"], self.stock()["reason"]), (True, None))


class StockWithoutSpooler(Base):
    """Spooler runs but shares no list (it publishes only for u1control), or isn't there: with a Spoolman address the
    Stock tab gets Kobra Control's own Spoolman list at once."""

    def test_own_list_instead_of_waiting(self):
        self.svc.own_stock = lambda target, refresh=False: {"state": "ok", "code": "own", "rows": [{"id": 3}], "key": "spoolman:x",
                                             "source": "spoolman"}
        self.svc.peers = FakePeers("active", "missing")
        out = self.run_cmd("stock")["result"]
        self.assertEqual((out["available"], out["reason"], out["spooler_reason"]), (True, None, "waiting"))
        self.assertEqual((out["stock"]["source"], out["same_spoolman"]), ("spoolman", None))
        self.svc.peers = FakePeers("active", "ok")   # Spooler's own list wins when it has one
        self.assertNotIn("spooler_reason", self.run_cmd("stock")["result"])


class LoopSurvives(unittest.TestCase):
    """M1: no unexpected exception ends a printer's connection loop or a service thread."""

    def setUp(self):
        self.fake = FakeKobra().start()
        self.addCleanup(self.fake.stop)
        self.fake.reply("info", "query", {"urls": {"fileUploadurl": self.fake.upload_url}})
        self.fake.reply("print", "query", {}, state="free")
        self.fake.reply("multiColorBox", "getInfo", {"multi_color_box": [ACE0]})
        self.logs = []

    def service(self, fetch=kobra.fetch_credentials):
        svc = service.Service(lambda m: None, self.logs.append, cert_dir=tempfile.mkdtemp(), tls=lambda: None,
                              http_port=self.fake.http_port, mqtt_port=self.fake.mqtt_port, fetch=fetch,
                              camera_factory=FakeCamera)
        self.addCleanup(svc.close)
        return svc

    def test_deeply_nested_info_answer(self):
        self.fake.info_answer = b"[" * 200000
        conn = self.service().connection(self.fake.host)
        wait(lambda: conn.error)
        self.assertTrue(conn._thread.is_alive())
        self.fake.info_answer = None
        conn.retry()
        wait(lambda: conn.connected, 15)

    def test_any_exception_is_logged_and_retried(self):
        calls = []

        def fetch(host, port):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("boom")
            return kobra.fetch_credentials(host, port=port)
        conn = self.service(fetch).connection(self.fake.host)
        wait(lambda: conn.error)
        self.assertIn("RuntimeError", conn.error)
        conn.retry()
        wait(lambda: conn.connected, 15)
        self.assertTrue(any("RuntimeError: boom" in str(m) for m in self.logs))

    def test_retry_restarts_a_dead_loop(self):
        conn = self.service().connection(self.fake.host)
        wait(lambda: conn.connected)
        dead = threading.Thread(target=lambda: None)
        dead.start()
        dead.join()
        conn._thread = dead
        conn.retry()
        self.assertTrue(conn._thread.is_alive())

    def test_monitor_survives_an_exception(self):
        published = []
        svc = self.service()
        svc.publish = published.append
        svc.set_target(service.Target(self.fake.host))
        wait(lambda: svc.connections[self.fake.host].connected)
        real, fail = svc._data, [True]

        def flaky(conn=None):
            if fail and fail.pop():
                raise RuntimeError("bad report")
            return real(conn)
        svc._data = flaky
        svc.touch(camera=False)
        wait(lambda: any(m.get("type") == "status" for m in published))
        self.assertTrue(svc.monitor.is_alive())


@unittest.skipUnless(shutil.which("openssl"), "openssl CLI needed to generate throwaway certificates")
class PrinterCertificate(unittest.TestCase):
    """The printer's TLS certificate is remembered per address; a different one is shown, the connection kept."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        tls = make_tls_files(self.tmp)
        self.fake = FakeKobra(tls=tls).start()
        self.addCleanup(self.fake.stop)
        self.fake.reply("info", "query", {"project": {"state": "free"}})
        self.fake.reply("print", "query", {"taskid": "1"}, state="free")
        self.fake.reply("multiColorBox", "getInfo", {"multi_color_box": [ACE0]})
        self.ctx = lambda: certs.context(tls.client_cert, tls.client_key)
        with open(tls.server_cert) as f:
            self.fingerprint = hashlib.sha256(ssl.PEM_cert_to_DER_cert(f.read())).hexdigest()

    def connect(self):
        published, logs = [], []
        svc = service.Service(published.append, logs.append, cert_dir=self.tmp, tls=self.ctx, http_port=self.fake.http_port,
                              mqtt_port=self.fake.mqtt_port, camera_factory=FakeCamera)
        self.addCleanup(svc.close)
        svc.set_target(service.Target(self.fake.host))
        conn = svc.connections[self.fake.host]
        wait(lambda: conn.connected)
        return svc._data(conn), logs

    def test_first_connection_remembers_the_certificate(self):
        data, logs = self.connect()
        self.assertEqual(data["tls"], {"fingerprint": self.fingerprint, "changed_from": ""})
        data, _ = self.connect()
        self.assertEqual(data["tls"]["changed_from"], "")

    def test_a_different_certificate_is_reported_and_still_connects(self):
        with open(os.path.join(self.tmp, certs.PINS_FILE), "w") as f:
            json.dump({"printers": {self.fake.host: "ab" * 32}}, f)
        data, logs = self.connect()
        self.assertTrue(data["connected"])
        self.assertEqual(data["tls"], {"fingerprint": self.fingerprint, "changed_from": "ab" * 32})
        self.assertTrue(any("certificate" in line and "changed" in line for line in logs), logs)

    def test_the_agent_path_checks_the_pin_of_a_known_printer_warn_only(self):
        """N2: Print/Send/Device tab (service.call with no tab target) at an address in the address book: the pin is
        checked under that printer's identity; a different certificate is logged and shown, the session kept."""
        locate.Addresses(os.path.join(self.tmp, "addresses.json")).put("P", self.fake.host, "SERIAL-A", "")
        with open(os.path.join(self.tmp, certs.PINS_FILE), "w") as f:
            json.dump({"printers": {"id:SERIAL-A": "ab" * 32}}, f)
        logs = []
        svc = service.Service(lambda m: None, logs.append, cert_dir=self.tmp, tls=self.ctx, http_port=self.fake.http_port,
                              mqtt_port=self.fake.mqtt_port, camera_factory=FakeCamera,
                              addresses_path=os.path.join(self.tmp, "addresses.json"))
        self.addCleanup(svc.close)
        conn = svc.ready(self.fake.host, timeout=15)   # what the printer agent does
        self.assertEqual(conn.identity, "SERIAL-A")
        self.assertEqual(svc._data(conn)["tls"], {"fingerprint": self.fingerprint, "changed_from": "ab" * 32})
        self.assertTrue(any("certificate" in line and "changed" in line for line in logs), logs)

    def located_after_the_agent(self, pin):
        """The reviewer's case: the printer agent opens the session first (identity from the address book, no pin
        enforced); then the tab locates the same remembered printer with `pin` as its pinned certificate."""
        locate.Addresses(os.path.join(self.tmp, "addresses.json")).put("P", self.fake.host, "SERIAL-A", pin)
        published = []
        svc = service.Service(published.append, lambda m: None, cert_dir=self.tmp, tls=self.ctx,
                              http_port=self.fake.http_port, mqtt_port=self.fake.mqtt_port, camera_factory=FakeCamera,
                              addresses_path=os.path.join(self.tmp, "addresses.json"),
                              probe=lambda ip: {"ip": ip, "name": "KX", "model": "", "id": "SERIAL-A"})
        self.addCleanup(svc.close)
        conn = svc.ready(self.fake.host, timeout=15)   # the agent's Print/Send path
        svc.set_target(service.Target("", preset_key="P", preset_agent="kobracontrol"))
        svc._join_locators(30)
        return svc, conn, published

    def test_a_pin_given_to_an_open_session_that_does_not_match_closes_it(self):
        svc, conn, published = self.located_after_the_agent("ab" * 32)
        wait(lambda: svc.target.host == "" and getattr(svc.locate_error, "candidates", None), 15)
        self.assertEqual(conn.mismatch, self.fingerprint)
        wait(lambda: not conn.connected and not conn._thread.is_alive(), 15)
        self.assertNotIn(self.fake.host, svc.connections)
        self.assertEqual(svc.generation, 2)   # the tab's selection, then the impostor refused
        self.assertTrue(svc.locate_error.candidates[0]["different"])
        wait(lambda: {"type": "selection_changed"} in published, 15)   # published right after the offer is set

    def test_a_pin_given_to_an_open_session_that_matches_keeps_it(self):
        svc, conn, _ = self.located_after_the_agent(self.fingerprint)
        self.assertIs(svc.connections[self.fake.host], conn)
        self.assertTrue(conn.connected)
        self.assertEqual((conn.mismatch, svc.target.host, svc.generation), ("", self.fake.host, 1))

    def test_plain_session_reports_none(self):
        self.assertEqual(service.status_data(kobra.State().view())[0].get("tls"), None)


class CameraNeedsFfmpeg(Base):
    """No ffmpeg: the camera is never started (no reader thread failing every second); with it, it is."""

    def check(self, found):
        with mock.patch.object(service.requirements, "check_ffmpeg",
                               return_value=service.requirements.item("ffmpeg", "ok" if found else "missing", found)), \
                mock.patch.object(service.requirements, "check_anycubic_slicer",
                                  return_value=service.requirements.item("anycubic_slicer", "missing")):
            self.svc.check_requirements("")
            wait(lambda: not self.svc.requirements.checking)
        return wait(lambda: [m for m in self.published if m.get("type") == "requirements" and not m["checking"]])[-1]

    def test_missing_ffmpeg_never_starts_the_camera(self):
        msg = self.check("")
        self.assertEqual(msg["items"][0], {"id": "ffmpeg", "state": "missing", "details": ""})
        self.svc.touch(camera=True)
        time.sleep(0.6)   # the monitor ticks every 0.1 s
        self.assertNotIn("start", self.svc.camera.calls)
        self.assertEqual([m["reason"] for m in self.published if m.get("type") == "camera_error"], ["no_ffmpeg"])   # once

    def test_missing_ffmpeg_does_not_stop_the_page_player(self):
        self.check("")
        self.fake.report("info/report", {"type": "info", "action": "update", "state": "success",
                                         "data": {"urls": {"rtspUrl": "http://127.0.0.1:18088/live/t"}}})
        wait(lambda: self.conn.view()["camera_url"].startswith("http://"))
        self.svc.touch(camera=True, mse=True)
        wait(lambda: "start" in self.svc.relay.calls)
        self.assertNotIn("start", self.svc.camera.calls)

    def test_before_the_check_the_camera_looks_for_ffmpeg_itself(self):
        self.svc.target.ffmpeg_path = "/my/ffmpeg"
        self.svc.touch(camera=True)
        wait(lambda: "start" in self.svc.camera.calls)
        self.assertIn(("ffmpeg", "/my/ffmpeg"), self.svc.camera.calls)
        self.svc.camera.on_error("no_ffmpeg", "ffmpeg was not found")   # its one lookup failed
        time.sleep(0.3)
        starts = self.svc.camera.calls.count("start")
        time.sleep(0.6)
        self.assertEqual(self.svc.camera.calls.count("start"), starts)   # not started again and again

    def test_requirements_reach_the_page_through_the_service_publish(self):
        """The checker thread's answer goes out through Service.publish, the path every worker-thread message takes."""
        threads, publish = [], self.svc.publish
        self.svc.publish = lambda m: (threads.append((m.get("type"), threading.current_thread().name)), publish(m))
        self.check("")
        self.assertIn(("requirements", "kobracontrol-requirements"), threads)

    def test_found_ffmpeg_starts_the_camera_with_that_path(self):
        self.check("/opt/ff/ffmpeg")
        self.svc.touch(camera=True)
        wait(lambda: "start" in self.svc.camera.calls)
        self.assertIn(("ffmpeg", "/opt/ff/ffmpeg"), self.svc.camera.calls)

    def test_ffmpeg_gone_mid_session_is_marked_missing_and_not_restarted(self):
        self.check("/opt/ff/ffmpeg")
        self.svc.touch(camera=True)
        wait(lambda: "start" in self.svc.camera.calls)
        self.svc.camera.on_error("no_ffmpeg", "ffmpeg was not found")   # the reader found it gone and ended
        self.assertEqual(self.svc.requirements.items()[0]["state"], "missing")
        self.assertEqual(self.svc.requirements.ffmpeg(), "")
        time.sleep(0.3)
        starts = self.svc.camera.calls.count("start")
        time.sleep(0.6)
        self.assertEqual(self.svc.camera.calls.count("start"), starts)   # the monitor stopped starting it
        last = [m for m in self.published if m.get("type") == "requirements"][-1]
        self.assertEqual(last["items"][0]["state"], "missing")   # the page is told at once

    def test_a_recheck_keeps_a_running_camera_running(self):
        self.check("/opt/ff/ffmpeg")
        self.svc.touch(camera=True)
        wait(lambda: "start" in self.svc.camera.calls)
        gate, seen = threading.Event(), len(self.svc.camera.calls)
        self.addCleanup(gate.set)
        slow = lambda s: gate.wait(10) and service.requirements.item("ffmpeg", "ok", "/opt/ff/ffmpeg")
        with mock.patch.object(service.requirements, "check_ffmpeg", side_effect=slow), \
                mock.patch.object(service.requirements, "check_anycubic_slicer",
                                  return_value=service.requirements.item("anycubic_slicer", "missing")):
            self.svc.check_requirements("", force=True)   # a Settings save
            self.assertTrue(self.svc.requirements.checking)
            self.assertEqual(self.svc.requirements.ffmpeg(), "/opt/ff/ffmpeg")   # the last result stays meanwhile
            time.sleep(0.5)
            gate.set()
            wait(lambda: not self.svc.requirements.checking)
        time.sleep(0.3)
        self.svc.touch(camera=True)
        self.assertNotIn("stop", self.svc.camera.calls[seen:])   # never switched off while checking

    def test_spoolman_and_agent_in_the_message(self):
        msg = self.check("")
        items = {i["id"]: i for i in msg["items"]}
        self.assertEqual(items["spoolman"], {"id": "spoolman", "state": "ok", "details": "http://spoolman.invalid"})
        self.assertEqual(items["printer_agents"]["state"], "missing")   # not detected


class CameraPrinterGone(Base):
    """The session can be replaced (printer None) between the connected check and the capture thread."""

    class Swapped:
        host, connected, printer = "127.0.0.1", True, None

        def view(self):
            return {"camera_url_rev": 0, "connected": True, "camera_url": ""}

    def test_camera_tick_with_no_printer(self):
        errors = []
        old = threading.excepthook
        threading.excepthook = lambda args: errors.append(args.exc_value)
        self.addCleanup(setattr, threading, "excepthook", old)
        target = service.Target("swapped")
        self.svc.connections["swapped"] = self.Swapped()
        self.addCleanup(self.svc.connections.pop, "swapped", None)
        self.svc._camera_tick(target)
        time.sleep(0.2)
        self.assertEqual(errors, [])


class CameraTurnedOn(Base):
    """camera_enabled is only whether the page turns the camera on by itself (settings default False). Pressing
    Turn on must start the reader anyway, else the page waits on "Starting the camera…" forever."""

    def test_turn_on_starts_the_camera_with_the_default_off(self):
        self.svc.target.camera_enabled = False
        self.svc.touch(camera=True)
        wait(lambda: "start" in self.svc.camera.calls)


class CameraPlayer(Base):
    """Which reader runs. The page plays H.264 itself (lease mse): Relay streams the printer's HTTP-FLV without ffmpeg,
    FfmpegRelay copies RTSP, HTTPS or what Relay cannot read. Plain HTTP MJPEG has its own reader. ffmpeg's pictures
    (Camera) are for a page without the player and whatever the others refused."""

    def started(self):
        """The readers running: their last start or stop was a start."""
        out = []
        for name in ("camera", "relay", "ffmpeg_relay", "mjpeg"):
            calls = [c for c in getattr(self.svc, name).calls if c in ("start", "stop")]
            out += [name] if calls and calls[-1] == "start" else []
        return out

    def custom(self, url, *readers):
        """With this Settings stream, the monitor runs exactly these readers."""
        self.svc.target.camera_url = url
        wait(lambda: self.started() == list(readers))

    def use(self, url, mse):
        self.fake.report("info/report", {"type": "info", "action": "update", "state": "success",
                                         "data": {"urls": {"rtspUrl": url}}})
        wait(lambda: self.conn.view()["camera_url"] == url)
        self.svc.touch(camera=True, mse=mse)

    def test_the_page_player_runs_without_ffmpeg(self):
        self.use("http://127.0.0.1:18088/live/t", True)
        wait(lambda: "start" in self.svc.relay.calls)
        self.assertNotIn("start", self.svc.camera.calls)

    def test_each_custom_stream_gets_its_reader_and_only_that_one(self):
        self.svc.touch(camera=True, mse=True)
        for url, reader in (("http://10.42.20.240:8080/?action=stream", "mjpeg"),
                            ("http://10.42.20.240:18088/flv", "relay"),
                            ("http://127.0.0.1:1984/api/stream.mjpeg?src=cam", "mjpeg"),
                            ("rtsp://10.42.20.240/live", "ffmpeg_relay"),
                            # MJPEG has no H.264 to copy: no ffmpeg started in vain
                            ("https://cam.example/webcam/?action=stream", "camera"),
                            ("https://cam.example/live.flv", "ffmpeg_relay"),
                            ("http://u:p@10.42.20.240/?action=stream", "camera"),
                            ("http://u:p@10.42.20.240/live.flv", "ffmpeg_relay")):
            with self.subTest(url):
                self.custom(url, reader)
        self.svc.touch(camera=True, mse=False)   # a page without H.264: pictures only
        for url, reader in (("http://10.42.20.240:8080/?action=stream", "mjpeg"),
                            ("http://10.42.20.240:18088/flv", "camera"),
                            ("http://127.0.0.1:1984/api/stream.mjpeg?src=cam", "mjpeg"),
                            ("rtsp://10.42.20.240/live", "camera")):
            with self.subTest(url, mse=False):
                self.custom(url, reader)

    def test_a_refusing_reader_hands_the_stream_to_the_next_one(self):
        self.svc.touch(camera=True, mse=True)
        mjpeg, flv = "http://10.42.20.240:8080/?action=stream", "http://10.42.20.240/stream"
        self.custom(mjpeg, "mjpeg")
        self.svc._on_mjpeg_error("unsupported", "not an MJPEG stream")
        self.custom(mjpeg, "camera")
        self.custom(flv, "relay")
        self.svc._on_relay_error("unsupported", "not an FLV stream")
        self.custom(flv, "ffmpeg_relay")
        self.svc._on_ffmpeg_relay_error("unsupported", "the camera stream is not H.264")
        self.custom(flv, "camera")
        with mock.patch.object(service.time, "monotonic", return_value=time.monotonic() + 100000):
            self.assertTrue(self.svc._refused(flv, service.COPY))   # a playing fallback is never interrupted for a retry
        self.assertEqual([m for m in self.published if m.get("type") == "camera_error"], [])   # nothing to tell the user
        self.svc.touch(camera=False)   # Turn off: the copy may only have met a camera that was off
        wait(lambda: self.started() == [])
        self.svc.touch(camera=True, mse=True)
        self.custom(flv, "ffmpeg_relay")
        self.custom(mjpeg, "camera")     # what is not MJPEG stays so

    def test_a_page_that_cannot_play_a_copied_stream_gets_pictures(self):
        self.svc.touch(camera=True, mse=True)
        self.custom("rtsp://10.42.20.240/live", "ffmpeg_relay")
        self.svc.video_error()
        self.custom("rtsp://10.42.20.240/live", "camera")

    def test_without_ffmpeg_only_the_streams_that_need_it_say_so(self):
        errors = lambda: [m["reason"] for m in self.published if m.get("type") == "camera_error"]
        self.svc.requirements.ffmpeg = lambda: ""
        self.svc.target.camera_url = "http://10.42.20.240:8080/?action=stream"
        self.svc.touch(camera=True, mse=True)
        self.custom("http://10.42.20.240:8080/?action=stream", "mjpeg")
        self.custom("http://10.42.20.240:18088/flv", "relay")
        self.assertEqual(errors(), [])
        self.custom("rtsp://10.42.20.240/live")
        wait(errors)
        time.sleep(0.4)
        self.assertEqual(errors(), ["no_ffmpeg"])   # once

    def test_stop_acks_and_close_reach_every_reader(self):
        readers = [self.svc.camera, self.svc.relay, self.svc.ffmpeg_relay, self.svc.mjpeg]
        for r in readers:
            r.calls.clear()
        self.svc.stop_cameras()
        self.svc.ack_frame()
        self.svc.video_ack()
        self.svc.video_reset()
        self.svc.close()
        for r in readers:
            self.assertIn("stop", r.calls)
            self.assertIn("ack", r.calls)
            self.assertIn("close", r.calls)
        self.assertEqual(["resend" in r.calls for r in readers], [False, True, True, False])

    def test_video_leaves_no_old_picture_for_the_printers_tab(self):
        self.svc._on_frame(b"\xff\xd8A\xff\xd9")
        self.svc._on_video({"data": b"\xff", "key": True})
        self.assertIsNone(self.svc.last_frame)

    def test_ffmpeg_without_the_page_player_or_for_rtsp(self):
        self.use("http://127.0.0.1:18088/live/t", False)
        wait(lambda: "start" in self.svc.camera.calls)
        self.assertNotIn("start", self.svc.relay.calls)
        self.svc.camera.calls.clear()
        self.use("rtsp://127.0.0.1/live", True)
        wait(lambda: self.started() == ["ffmpeg_relay"])
        self.assertNotIn("start", self.svc.relay.calls)

    def test_a_stream_the_relay_cannot_read_falls_back_to_ffmpeg(self):
        self.use("http://127.0.0.1:18088/live/t", True)
        wait(lambda: "start" in self.svc.relay.calls)
        self.svc._on_relay_error("unsupported", "not an FLV stream")
        wait(lambda: self.started() == ["ffmpeg_relay"])
        self.svc._on_ffmpeg_relay_error("unsupported", "ffmpeg ended")
        wait(lambda: self.started() == ["camera"])
        self.assertNotIn({"type": "camera_error", "reason": "unsupported", "error": "not an FLV stream"}, self.published)

    def test_a_non_flv_answer_from_the_printer_goes_to_ffmpeg_with_the_real_relay(self):
        import camera, http.server
        class Html(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"<html>booting</html>")
            def log_message(self, *a):
                pass
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Html)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        real = camera.Relay(self.svc._camera_url, self.svc._on_video, self.svc._on_relay_error, log=lambda *a: None)
        self.addCleanup(real.close)
        self.svc.relay = real
        self.use("http://127.0.0.1:%d/live/t" % server.server_port, True)
        wait(lambda: "start" in self.svc.ffmpeg_relay.calls)
        self.assertFalse([m for m in self.published if m.get("type") in ("camera_error", "video")])

    def test_a_custom_stream_the_relay_refused_is_not_tried_again(self):
        """KBR-015: a stream URL set in Settings that is not FLV stays with ffmpeg for the session, also after the
        camera is turned off and on; another URL is tried with the relay again."""
        custom = "http://192.0.2.5:8080/stream"
        self.svc.target.camera_url = custom
        self.use("http://127.0.0.1:18088/live/t", True)
        self.assertEqual(self.svc._camera_url(), custom)
        self.svc._on_relay_error("unsupported", "not an FLV stream")
        with mock.patch.object(service.time, "monotonic", return_value=time.monotonic() + 100000):
            self.assertTrue(self.svc._refused(custom))
        self.svc.touch(camera=False)
        self.svc.touch(camera=True, mse=True)
        self.assertTrue(self.svc._refused(custom))
        self.svc.target.camera_url = "http://192.0.2.5:8080/other.flv"
        self.assertFalse(self.svc._refused(self.svc._camera_url()))

    def test_no_stream_yet_is_said_by_the_relay_not_as_missing_ffmpeg(self):
        self.svc._camera_url = lambda: ""   # the printer has not announced one
        self.svc.touch(camera=True, mse=True)
        wait(lambda: "start" in self.svc.relay.calls)
        self.assertNotIn("start", self.svc.camera.calls)

    def test_a_refusal_lasts_a_while_and_ends_when_the_camera_is_turned_off(self):
        url = "http://127.0.0.1:18088/live/t"
        self.use(url, True)
        self.svc.video_error()
        self.assertTrue(self.svc._refused(url))
        with mock.patch.object(service.time, "monotonic", return_value=time.monotonic() + 61):
            self.assertFalse(self.svc._refused(url))   # tried again later (a printer that was still booting)
            self.svc.video_error()                      # refused again: 5 min this time, not another minute
        with mock.patch.object(service.time, "monotonic", return_value=time.monotonic() + 61 + 200):
            self.assertTrue(self.svc._refused(url))
        with mock.patch.object(service.time, "monotonic", return_value=time.monotonic() + 61 + 301):
            self.assertFalse(self.svc._refused(url))
        self.assertFalse(self.svc._refused("http://127.0.0.1:18088/live/other"))   # per URL
        self.svc.touch(camera=False)   # the user turned it off: Turn on tries the built-in player again
        self.assertFalse(self.svc._refused(url))

    def test_a_stream_the_page_took_but_never_played_stays_with_ffmpeg_for_the_camera_session(self):
        """#248: a web view that takes the stream but never moves the picture does so again on every retry, and each
        retry blanks the working ffmpeg picture for over 10 s. Once ffmpeg shows it, the camera session ends when no page
        shows the camera (Turn off, a hidden page, another tab or printer) or the stream changes (a printer reboot
        rotates its token)."""
        url, rebooted = "http://127.0.0.1:18088/live/t", "http://127.0.0.1:18088/live/t2"
        ends = (("Turn off", lambda: self.svc.touch(camera=False), url),
                ("hidden page", lambda: self.svc.touch(camera=False, hidden=True), url),
                ("new stream", lambda: self.use(rebooted, True), rebooted))
        for name, end, next_url in ends:
            with self.subTest(name):
                self.stuck_on(url)
                self.svc._on_frame(b"\xff\xd8jpeg")   # ffmpeg's first picture of it
                for later in (61, 301, 1501, 3601, 100000):   # past every retry the usual refusal would make
                    with mock.patch.object(service.time, "monotonic", return_value=time.monotonic() + later):
                        self.assertTrue(self.svc._refused(url), later)
                        self.assertTrue(self.svc._refused(url, service.COPY), later)   # the same player
                self.assertFalse(self.svc._refused("http://127.0.0.1:18088/live/other"))   # per stream: other printers
                end()
                self.assertFalse(self.svc._refused(next_url))
                self.svc.touch(camera=True, mse=True)
                wait(lambda: self.started() == ["relay"])   # the next session tries the built-in player again

    def test_without_ffmpeg_a_stuck_player_gets_the_usual_retries(self):
        """Nothing to keep for the session without ffmpeg: the built-in player is tried again after a minute."""
        url = "http://127.0.0.1:18088/live/t"
        self.svc.requirements.ffmpeg = lambda: ""
        self.use(url, True)
        self.svc.video_error(stuck=True)
        self.assertTrue(self.svc._refused(url))
        with mock.patch.object(service.time, "monotonic", return_value=time.monotonic() + 61):
            self.assertFalse(self.svc._refused(url))

    def stuck_on(self, url):
        """The built-in player took url, then said stuck: the camera runs ffmpeg's pictures."""
        self.use(url, True)
        wait(lambda: self.started() == ["relay"])
        self.svc.video_error(stuck=True)
        wait(lambda: self.started() == ["camera"])

    def test_a_stuck_player_is_tried_again_when_ffmpeg_turns_out_missing(self):
        """Review of #248: ffmpeg not checked yet when the player stuck (requirements.ffmpeg() None), and the camera's
        own look finds none. No ffmpeg picture to keep: the built-in player is tried again after a minute, as before,
        not left off until the camera is turned off."""
        url = "http://127.0.0.1:18088/live/t"
        self.assertIsNone(self.svc.requirements.ffmpeg())
        self.stuck_on(url)
        self.svc._on_camera_error("no_ffmpeg", "ffmpeg was not found")
        self.assertEqual(self.svc.requirements.ffmpeg(), "")
        self.assertTrue(self.svc._refused(url))
        with mock.patch.object(service.time, "monotonic", return_value=time.monotonic() + 61):
            self.assertFalse(self.svc._refused(url))
            self.assertFalse(self.svc._refused(url, service.COPY))

    def test_a_stuck_player_is_tried_again_while_ffmpeg_shows_no_picture(self):
        """Review of #248: ffmpeg is installed, but its reader has not sent one picture of this stream (it fails on
        it, or the camera is not sending): nothing to keep, so the usual retries, whether ffmpeg was checked or not."""
        url = "http://127.0.0.1:18088/live/t"
        for found in (None, "/usr/bin/ffmpeg"):
            with self.subTest(ffmpeg=found):
                self.svc.requirements.ffmpeg = lambda found=found: found
                try:
                    self.stuck_on(url)
                    self.svc._on_camera_error("failed", "ffmpeg: Invalid data found when processing input")
                    with mock.patch.object(service.time, "monotonic", return_value=time.monotonic() + 61):
                        self.assertFalse(self.svc._refused(url))
                finally:
                    self.svc.touch(camera=False)
                    wait(lambda: self.started() == [])

    def test_after_a_stuck_player_no_earlier_short_refusal_brings_the_page_player_back(self):
        """Review of #248: one of the page's two routes (the built-in player, ffmpeg's H.264 copy) was refused for a
        minute before; once ffmpeg shows the stuck stream, neither comes back before the camera session ends."""
        url = "http://127.0.0.1:18088/live/t"
        for earlier in (service.COPY, service.RELAY):
            with self.subTest(earlier=earlier):
                try:
                    self.use(url, True)
                    self.svc._refuse(url, "refused earlier", (earlier,))   # 60 s
                    self.svc.video_error(stuck=True)
                    self.svc._on_frame(b"\xff\xd8jpeg")   # ffmpeg's first picture
                    for later in (61, 301, 3601, 100000):
                        with mock.patch.object(service.time, "monotonic", return_value=time.monotonic() + later):
                            self.assertTrue(self.svc._refused(url), later)
                            self.assertTrue(self.svc._refused(url, service.COPY), later)
                finally:
                    self.svc.touch(camera=False)
                self.assertFalse(self.svc._refused(url))

    def test_a_picture_after_the_camera_session_keeps_nothing_for_the_next(self):
        """ffmpeg's last picture can land after Turn off, or come from the rotated stream after a printer restart:
        neither keeps the built-in player off the next session or the new stream."""
        url, rebooted = "http://127.0.0.1:18088/live/t", "http://127.0.0.1:18088/live/t2"
        self.stuck_on(url)
        self.svc.touch(camera=False)
        self.svc._on_frame(b"\xff\xd8jpeg")
        self.svc.touch(camera=True, mse=True)
        self.assertFalse(self.svc._refused(url))
        wait(lambda: self.started() == ["relay"])
        self.svc.video_error(stuck=True)
        self.use(rebooted, True)
        self.svc._on_frame(b"\xff\xd8jpeg")
        for later in (61, 3601):
            with mock.patch.object(service.time, "monotonic", return_value=time.monotonic() + later):
                self.assertFalse(self.svc._refused(rebooted), later)

    def sim_clock(self):
        """service.py's clock, moved ahead by the test (clock.skipped seconds) while the monitor and the readers run."""
        class Clock:
            skipped = 0.0

            def monotonic(self):
                return time.monotonic() + self.skipped

            def __getattr__(self, name):
                return getattr(time, name)
        clock = Clock()
        p = mock.patch.object(service, "time", clock)
        p.start()
        self.addCleanup(p.stop)
        return clock

    def retried_after_stuck(self, url, clock):
        """The built-in player stayed still on url, ffmpeg showed no picture of it, and a minute later the built-in player
        got the stream again (the usual retry) while the page kept renewing its lease."""
        self.stuck_on(url)
        self.svc._on_camera_error("failed", "ffmpeg: Invalid data found when processing input")
        clock.skipped += 61
        self.svc.touch(camera=True, mse=True)
        wait(lambda: self.started() == ["relay"])

    def test_an_ordinary_error_after_the_retry_gets_the_usual_retries(self):
        """Review of #248: an ordinary error of that retry (not stuck), then ffmpeg's first picture of the stream, did
        not keep ffmpeg for the rest of the camera session: the built-in player is tried again after 5 minutes."""
        url, clock = "http://127.0.0.1:18088/live/t", self.sim_clock()
        self.retried_after_stuck(url, clock)
        self.svc.video_error()   # the page's player failed another way this time
        wait(lambda: self.started() == ["camera"])
        self.svc._on_frame(b"\xff\xd8jpeg")   # ffmpeg's first picture of the stream
        clock.skipped += 301
        self.svc.touch(camera=True, mse=True)
        self.assertFalse(self.svc._refused(url))
        self.assertFalse(self.svc._refused(url, service.COPY))
        wait(lambda: self.started() == ["relay"])

    def test_pictures_for_a_page_without_the_player_after_the_retry_keep_nothing(self):
        """Review of #248: after the retry the built-in player has the stream, then a web access page that can't play
        H.264 turns the camera on too, so ffmpeg sends pictures. Its first picture is not for the still player: once
        that page lets go, the tab's built-in player gets the stream again."""
        url, clock = "http://127.0.0.1:18088/live/t", self.sim_clock()
        self.retried_after_stuck(url, clock)
        self.svc.touch(camera=True, mse=False, page="web:phone")
        wait(lambda: self.started() == ["camera"])
        self.svc._on_frame(b"\xff\xd8jpeg")
        self.svc.touch(camera=False, hidden=True, page="web:phone")
        self.assertFalse(self.svc._refused(url))
        self.assertFalse(self.svc._refused(url, service.COPY))
        wait(lambda: self.started() == ["relay"])

    def test_still_again_after_the_retry_keeps_ffmpeg_for_the_camera_session(self):
        """The retry stays still too, and ffmpeg then shows the stream: ffmpeg for the rest of the camera session."""
        url, clock = "http://127.0.0.1:18088/live/t", self.sim_clock()
        self.retried_after_stuck(url, clock)
        self.svc.video_error(stuck=True)
        wait(lambda: self.started() == ["camera"])
        self.svc._on_frame(b"\xff\xd8jpeg")
        clock.skipped += 100000
        self.svc.touch(camera=True, mse=True)
        self.assertTrue(self.svc._refused(url))
        self.assertTrue(self.svc._refused(url, service.COPY))
        time.sleep(0.3)   # monitor ticks
        self.assertEqual(self.started(), ["camera"])

    def test_a_page_that_cannot_play_it_hands_the_stream_to_ffmpeg(self):
        self.use("http://127.0.0.1:18088/live/t", True)
        wait(lambda: "start" in self.svc.relay.calls)
        self.svc.video_error()
        wait(lambda: "start" in self.svc.camera.calls)
        self.assertIn("stop", self.svc.relay.calls)

    def test_video_reset_asks_relay_for_the_init_again(self):
        self.svc.video_reset()
        self.assertIn("resend", self.svc.relay.calls)

    def test_fragments_reach_the_page_as_base64(self):
        self.svc._on_video({"codec": "avc1.64c028", "init": b"\x00\x01"})
        self.svc._on_video({"data": b"\xff"})
        self.assertEqual([m for m in self.published if m["type"] == "video"],
                         [{"type": "video", "codec": "avc1.64c028", "init": "AAE="}, {"type": "video", "data": "/w=="}])


class CameraHost(Base):
    """M2: a stream URL that does not point at the printer itself never reaches ffmpeg."""

    def test_foreign_stream_host_dropped(self):
        self.assertEqual(self.svc._camera_url(), "rtsp://127.0.0.1:1/live")
        self.fake.report("info/report", {"type": "info", "action": "update", "state": "success",
                                         "data": {"urls": {"rtspUrl": "rtsp://203.0.113.9/live"}}})
        wait(lambda: self.conn.view()["camera_url"] == "rtsp://203.0.113.9/live")
        self.assertEqual(self.svc._camera_url(), "")
        self.assertEqual(service.camera_url_for({"connected": True, "camera_url": "http://169.254.169.254/x"},
                                                "127.0.0.1"), "")
        self.assertTrue(any("203.0.113.9" in str(m) for m in self.logs))

    def test_a_user_set_stream_replaces_the_printers_even_off_the_printer(self):
        url = "https://camera-proxy.example/webcam/?action=stream"
        self.svc.target.camera_url = url
        self.fake.report("info/report", {"type": "info", "action": "update", "state": "success",
                                         "data": {"urls": {"rtspUrl": "rtsp://203.0.113.9/live"}}})
        wait(lambda: self.conn.view()["camera_url"] == "rtsp://203.0.113.9/live")
        self.assertEqual(self.svc._camera_url(), url)
        self.svc._push_status(self.svc.target, self.svc.generation)
        self.assertEqual([m for m in self.published if m["type"] == "status"][-1]["data"]["camera_url"], url)

    def test_stream_credentials_never_reach_the_page(self):
        url = "rtsp://admin:s3cret@10.42.20.240:554/live"
        self.svc.target.camera_url = url
        self.fake.report("info/report", {"type": "info", "action": "update", "state": "success",
                                         "data": {"urls": {"rtspUrl": "rtsp://203.0.113.9/live"}}})
        wait(lambda: self.conn.view()["camera_url"] == "rtsp://203.0.113.9/live")
        self.assertEqual(self.svc._camera_url(), url)   # ffmpeg still gets them
        self.svc._push_status(self.svc.target, self.svc.generation)
        self.assertEqual([m for m in self.published if m["type"] == "status"][-1]["data"]["camera_url"],
                         "rtsp://[hidden]@10.42.20.240:554/live")
        self.svc._on_camera_error("failed", "%s: Server returned 401 Unauthorized" % url)
        error = [m for m in self.published if m["type"] == "camera_error"][-1]["error"]
        self.assertNotIn("s3cret", error)
        self.assertIn("401", error)


class SliceInfoCap(Base):
    """L2: zip members are read only after their declared size is checked."""

    def test_huge_slice_info_is_ignored(self):
        self.fake.print_start = "ok"
        path = os.path.join(self.tmp, "big.3mf")
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("Metadata/plate_1.gcode", GCODE)
            z.writestr("Metadata/slice_info.config", '<config><plate><metadata key="index" value="1"/>'
                       '<filament id="1" used_g="5"/></plate>' + " " * (9 * 1024 * 1024) + "</config>")
        with zipfile.ZipFile(path) as z:
            self.assertEqual(jobs._plate_weights(z, 1), {})
        self.svc.print_job(self.fake.host, path, 1, "big", [0], [{"colour": "#FF0000"}])
        self.assertEqual(self.fake.uploads[0]["data"], GCODE)


class Bounded(Base):
    """L6: one certificate search (and one stock or usage job) at a time; page paths resolved first."""

    def test_one_certificate_search_at_a_time(self):
        gate = threading.Event()
        real = service.certs.find
        service.certs.find = lambda paths, workdir=None: gate.wait(5) and real(paths, workdir=workdir)
        self.addCleanup(setattr, service.certs, "find", real)
        self.svc.submit("a", "find_certificate", {"path": self.tmp})
        time.sleep(0.1)
        before = threading.active_count()
        self.svc.submit("b", "find_certificate", {"path": self.tmp})
        reply = wait(lambda: next((m for m in self.published if m.get("id") == "b"), None))
        self.assertIn("already running", reply["error"])
        self.assertEqual(threading.active_count(), before)
        gate.set()
        wait(lambda: next((m for m in self.published if m.get("id") == "a"), None))
        self.assertIn("error", self.run_cmd("find_certificate", path=self.tmp))   # free again (nothing found)

    def test_stock_bounded(self):
        gate = threading.Event()
        self.svc.cmd_stock = lambda refresh=False: gate.wait(5)
        self.svc.submit("s1", "stock", {})
        self.svc.submit("s2", "stock", {})
        reply = wait(lambda: next((m for m in self.published if m.get("id") == "s2"), None))
        self.assertIn("already running", reply["error"])
        gate.set()

    def test_page_path_must_exist(self):
        reply = self.run_cmd("find_certificate", path=os.path.join(self.tmp, "nope", "..", "missing"))
        self.assertIn("does not exist", reply["error"])


class FeedAckAnyBox(Base):
    """M3: a type-3 feedFilament for EVERY box reporting feed status 10/11 (Kobralink printer-bridge.ts:820-830,
    KX-Bridge bridge_ams.py:426-440), once per event, two seconds later."""

    def box_report(self, status, slot=2, box_id=0):
        box = dict(ACE0, id=box_id, feed_status={"current_status": status, "slot_index": slot, "type": 1})
        self.fake.report("multiColorBox/report", {"type": "multiColorBox", "action": "update", "state": "success",
                                                  "data": {"multi_color_box": [box]}})

    def acks(self):
        return [m["data"]["multi_color_box"][0] for m in self.sent("multiColorBox", "feedFilament")
                if m["data"]["multi_color_box"][0]["feed_status"].get("type") == 3]

    def test_touchscreen_feed_is_acknowledged_once(self):
        self.box_report(10)
        started = time.monotonic()
        ack = wait(lambda: self.acks(), 6)[0]
        self.assertGreaterEqual(time.monotonic() - started, 1.5)
        self.assertEqual(ack, {"id": 0, "feed_status": {"slot_index": 2, "type": 3}})
        for _ in range(3):   # the status lingers: no repeat
            self.box_report(10)
            time.sleep(0.3)
        time.sleep(2.5)
        self.assertEqual(len(self.acks()), 1)
        self.box_report(0)
        self.box_report(11)   # a new event
        wait(lambda: len(self.acks()) == 2, 6)


class PausedTemperature(Base):
    def test_paused_uses_tempature_set(self):   # M1: print/update only while exactly printing
        self.set_state("paused")
        self.assertTrue(self.run_cmd("set_temp", bed=55)["result"])
        msg = wait(lambda: self.sent("tempature", "set"))[0]
        self.assertEqual(msg["data"]["target_hotbed_temp"], 55)
        self.assertFalse(self.sent("print", "update"))


class NothingSent(Base):
    def test_set_temp_reports_failure_when_nothing_was_sent(self):   # L1
        self.conn.printer.set_idle_temperature = lambda nozzle=None, bed=None, chamber=None: False
        self.assertIn("nothing was sent", self.run_cmd("set_temp", nozzle=200)["error"])


class PrintStartLock(Base):
    def test_check_and_start_are_serialised(self):   # L6
        self.fake.print_start = "ok"
        result = {}
        with self.conn.start_lock:
            t = threading.Thread(target=lambda: result.setdefault("r", self._job()), daemon=True)
            t.start()
            wait(lambda: self.fake.uploads)
            time.sleep(0.3)
            self.set_state("printing")   # another start won the race while this job waited
        t.join(10)
        self.assertIsInstance(result["r"], kobra.KobraError)
        self.assertFalse(self.sent("print", "start"))

    def _job(self):
        try:
            return self.svc.print_job(self.fake.host, make_3mf(self.tmp), 1, "cube", [0], [{"colour": "#FF0000"}])
        except kobra.KobraError as e:
            return e


class SlowCamera(FakeCamera):
    """A camera whose stop() blocks until the test releases it."""
    gate = None

    def stop(self):
        self.gate.wait(30)


class NoJoinsOnCallers(Base):
    """M4: page messages and agent callbacks never wait for teardown."""

    def test_fast(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.svc.camera = SlowCamera(None, None)
        self.svc.camera.gate = gate   # stop() blocks until the end of the test
        for call in (lambda: self.svc.touch(camera=False), self.svc.clear_target,
                     lambda: self.svc.set_target(service.Target("127.0.0.2")), lambda: self.svc.release("127.0.0.2")):
            caller = threading.Thread(target=call)
            caller.start()
            caller.join(20)
            self.assertFalse(caller.is_alive())   # returned while the camera's stop() is still blocked
            self.assertFalse(gate.is_set())


class ReconnectStorm(unittest.TestCase):
    """H1: a session dropped right after it opens must not turn into a reconnect loop."""

    def test_backoff_after_short_sessions(self):
        fake = FakeKobra().start()
        self.addCleanup(fake.stop)
        fake.reply("info", "query", {})
        fake.reply("print", "query", {}, state="free")
        fake.reply("multiColorBox", "getInfo", {"multi_color_box": []})
        stop = threading.Event()

        def dropper():
            seen = 0
            while not stop.is_set():
                if len(fake.client_ids) > seen:
                    seen = len(fake.client_ids)
                    time.sleep(0.05)
                    fake.drop_clients()
                time.sleep(0.01)
        threading.Thread(target=dropper, daemon=True).start()
        self.addCleanup(stop.set)
        svc = service.Service(lambda m: None, lambda m: None, cert_dir=tempfile.mkdtemp(), tls=lambda: None,
                              http_port=fake.http_port, mqtt_port=fake.mqtt_port, camera_factory=FakeCamera)
        self.addCleanup(svc.close)
        conn = svc.connection(fake.host)
        time.sleep(5)
        self.assertLessEqual(len(fake.client_ids), 3)   # waits of 2 s then 4 s, never a tight loop
        self.assertGreaterEqual(len(fake.client_ids), 2)
        self.assertIn("another app connected to the printer", conn.error)   # says what happened, not only "lost"


class CannotConnect(unittest.TestCase):
    """The printer's HTTP side answers (credentials come back) but its MQTT port does not: the page's hello and
    its once-a-second status must not cut the retry delay short; only the user's Retry does, and it answers at
    that attempt's failure instead of after CONNECT_WAIT."""

    def setUp(self):
        self.fake = FakeKobra().start()
        self.addCleanup(self.fake.stop)
        closed = socket.create_server(("127.0.0.1", 0))
        self.mqtt_port = closed.getsockname()[1]
        closed.close()
        self.attempts, self.published = [], []

        def fetch(host, port):
            self.attempts.append(time.monotonic())
            return kobra.fetch_credentials(host, port=port)
        self.fetch = fetch

    def service(self, **kw):
        # A first retry delay far longer than any test: an attempt beyond the first one can only come from a
        # reset of the backoff, never from the clock (no wall-clock assertions).
        patcher = mock.patch.object(connection, "RETRY_FIRST", 60.0)
        patcher.start()
        self.addCleanup(patcher.stop)
        svc = service.Service(self.published.append, lambda m: None, cert_dir=tempfile.mkdtemp(),
                              http_port=self.fake.http_port, mqtt_port=self.mqtt_port, fetch=self.fetch,
                              camera_factory=FakeCamera, **{"tls": lambda: None, **kw})
        self.addCleanup(svc.close)
        svc.set_target(service.Target(self.fake.host))
        return svc, svc.connections[self.fake.host]

    def connect(self, svc, timeout=3.0, **args):
        rid = "c%d" % len(self.published)
        svc.submit(rid, "connect", args)
        return wait(lambda: next((m for m in self.published if m.get("id") == rid), None), timeout)

    def test_hello_answers_the_last_error_at_once_and_keeps_the_backoff(self):
        svc, conn = self.service()
        wait(lambda: conn.failures)
        for _ in range(10):   # the 0.2.0 page said hello again on every status
            reply = self.connect(svc, timeout=3.0)
            self.assertIn("no answer on the printer's MQTT port", reply["error"])
            svc.touch(camera=False)
        self.assertEqual(len(self.attempts), 1)   # still in the first (60 s) wait: nothing reset it

    def test_retry_tries_now_and_answers_at_its_failure(self):
        svc, conn = self.service()
        wait(lambda: conn.failures)
        reply = self.connect(svc, timeout=service.CONNECT_WAIT - 1, retry=True)   # answered at the failure
        self.assertEqual(len(self.attempts), 2)   # at once, not after the 60 s delay
        self.assertIn("no answer on the printer's MQTT port", reply["error"])

    def test_status_and_hellos_do_not_reset_the_growing_delay(self):
        svc, conn = self.service()
        wait(lambda: conn.failures)
        for _ in range(10):
            self.connect(svc, timeout=3.0)
            svc.touch(camera=False)
            svc._push_status(svc.target, svc.generation)
        self.assertEqual(len(self.attempts), 1)
        self.assertEqual([m.get("type") for m in self.published if m.get("type") == "notice"], [])

    def test_failed_attempts_never_search_the_slicer_install(self):
        """Every attempt loads the saved or bundled certificate; only Find certificate reads Anycubic Slicer
        Next's folders (each read there can be an OrcaSlicer sandbox block or prompt)."""
        with mock.patch.object(certs, "find", side_effect=AssertionError("scan")) as find, \
                mock.patch.object(certs, "default_locations", side_effect=AssertionError("scan")) as where:
            _, conn = self.service(tls=connection.tls_from(tempfile.mkdtemp()))
            for count in range(1, 4):
                wait(lambda n=count: conn.failures >= n)
                conn.retry()
        self.assertGreaterEqual(len(self.attempts), 3)
        self.assertIn("no answer on the printer's MQTT port", conn.error)
        find.assert_not_called()
        where.assert_not_called()


class DeniedExplained(unittest.TestCase):
    def test_denied_message(self):   # H2
        error = kobra.KobraError("printer not reachable at 10.0.0.5 (denied)", code="denied")
        text = connection._explain("10.0.0.5", error)
        self.assertIn("Allow kobracontrol to reach 10.0.0.5", text)
        self.assertIn("press Try now", text)   # the tab's button (ui target.tryNow); there is no Retry button
        self.assertNotIn("Retry", text)
        self.assertIn("restart OrcaSlicer", text)
        self.assertNotIn("Allow kobracontrol", connection._explain("10.0.0.5", kobra.KobraError("timed out")))

    def test_retry_attempts_at_once(self):
        calls = []

        def fetch(host, port):
            calls.append(time.monotonic())
            raise kobra.KobraError("denied", code="denied")
        conn = connection.Connection("10.0.0.5", lambda: None, lambda m: None, fetch=fetch).start()
        self.addCleanup(conn.stop)
        wait(lambda: calls)
        conn.retry()
        wait(lambda: len(calls) >= 2, 1.0)   # not after the 2 s backoff


class NameChangeMidPrint(Base):
    """MEDIUM-1: printer name and Spoolman address are not part of what selects the printer: saving them during a
    print keeps the connection, the session and the generation."""
    state = "printing"

    def test_name_and_spoolman_change_apply_in_place(self):
        gen, conn, sessions = self.svc.generation, self.conn, len(self.fake.client_ids)
        self.svc.set_target(service.Target(self.fake.host, name="Lab KX", spoolman_url="http://other:7912"), retry=True)
        self.assertEqual((self.svc.target.name, self.svc.target.spoolman_url), ("Lab KX", "http://other:7912"))
        self.assertIs(self.svc.connections[self.fake.host], conn)
        self.assertEqual(self.svc.generation, gen)
        time.sleep(0.5)
        self.assertTrue(conn.connected)
        self.assertEqual(len(self.fake.client_ids), sessions)
        self.svc.set_target(service.Target("localhost"))   # the address does select the printer
        self.assertEqual(self.svc.generation, gen + 1)


class RefusedInfoPort(unittest.TestCase):
    """The owner's case with the address in Settings: something answers at the address, but port 18910 is refused
    at once. Every attempt fails in microseconds, so only the backoff keeps it calm."""

    def setUp(self):
        closed = socket.create_server(("127.0.0.1", 0))
        self.port = closed.getsockname()[1]
        closed.close()
        self.attempts, self.published = [], []

        def fetch(host, port):
            self.attempts.append(time.monotonic())
            return kobra.fetch_credentials(host, port=port, timeout=10)   # Windows: a refused connect takes ~2 s
        self.delays = []
        real = connection.Connection._backoff

        def backoff(conn, delay):   # record only this test's connection, not another service's background loop
            svc = getattr(self, "svc", None)
            if svc is not None and conn is svc.connections.get("127.0.0.1"):
                self.delays.append(delay[0])
            return real(conn, delay)
        for patcher in (mock.patch.object(connection.Connection, "_backoff", backoff),
                        mock.patch.object(connection, "RETRY_FIRST", 0.05)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.svc = service.Service(self.published.append, lambda m: None, cert_dir=tempfile.mkdtemp(), tls=lambda: None,
                                   http_port=self.port, mqtt_port=self.port, fetch=fetch, camera_factory=FakeCamera)
        self.addCleanup(self.svc.close)

    def test_backoff_spy_before_the_service_is_assigned(self):
        foreign = connection.Connection("127.0.0.1", lambda: None, log=lambda m: None)
        self.addCleanup(foreign.stop)
        foreign._retry.set()
        delay = [0.05]
        # The class-wide spy is already installed while Service's constructor is still running.
        with mock.patch.dict(self.__dict__):
            del self.svc
            foreign._backoff(delay)
        self.assertEqual(delay, [0.1])
        self.assertEqual(self.delays, [])

    def test_backoff_spy_ignores_another_connection_at_the_same_address(self):
        own = connection.Connection("127.0.0.1", lambda: None, log=lambda m: None)
        foreign = connection.Connection("127.0.0.1", lambda: None, log=lambda m: None)
        self.svc.connections[own.host] = own
        self.addCleanup(foreign.stop)
        # Neither connection starts or performs I/O. Wake each wait and still exercise the real doubling.
        for conn in (foreign, own):
            conn._retry.set()
            delay = [0.05]
            conn._backoff(delay)
            self.assertEqual(delay, [0.1])
            self.assertEqual(self.delays, [] if conn is foreign else [0.05])

    def test_says_what_answers_and_where_the_address_came_from_and_backs_off(self):
        self.svc.set_target(service.Target("127.0.0.1"))
        conn = self.svc.connections["127.0.0.1"]
        wait(lambda: conn.failures)
        self.assertIn("Something answers at 127.0.0.1, but it is not an Anycubic printer in LAN mode", conn.error)
        self.assertIn("not a bridge such as Kobralink", conn.error)
        self.assertIn("LAN mode", conn.error)
        self.assertIn("The address comes from Settings > Printer address.", conn.error)
        self.assertTrue(conn.http_failed)
        waiting = conn._retry.wait

        def push_while_waiting(timeout):   # a status published during the backoff wait, whatever the timing
            self.svc._push_status(self.svc.target, self.svc.generation)
            return waiting(timeout)
        conn._retry.wait = push_while_waiting
        offline = wait(lambda: next((m for m in self.published if m.get("type") == "offline" and m.get("retry_at")), None), 60)
        self.assertGreater(offline["retry_at"], 0)   # the page shows when the next try is
        wait(lambda: len(self.delays) >= 5, 60)
        self.assertEqual(self.delays[:5], [0.05, 0.1, 0.2, 0.4, 0.8])   # each failure doubles the wait: never a spin

    def test_save_retries_at_once_with_a_fresh_delay(self):
        self.svc.set_target(service.Target("127.0.0.1"))
        conn = self.svc.connections["127.0.0.1"]
        wait(lambda: len(self.delays) >= 5, 60)
        with mock.patch.object(connection, "RETRY_FIRST", 0.07):   # a value only a fresh start can produce
            before = len(self.delays)
            self.svc.set_target(service.Target("127.0.0.1"), retry=True)   # Save with the same address
            wait(lambda: 0.07 in self.delays[before:], 60)
        self.assertTrue(conn._thread.is_alive())

    def test_save_with_a_new_address_stops_the_old_loop(self):
        self.svc.set_target(service.Target("127.0.0.1"))
        old = self.svc.connections["127.0.0.1"]
        self.svc.set_target(service.Target("localhost"), retry=True)
        wait(lambda: "127.0.0.1" not in self.svc.connections and not old._thread.is_alive(), 5)
        self.assertIn("localhost", self.svc.connections)


class SpoolmanFromSpooler(unittest.TestCase):
    def test_usage_is_booked_unless_spooler_books_this_printer_in_the_same_spoolman(self):
        """M-C. Spooler 0.26 reads only slots from a Kobra X (no print state), so it never books its prints, and
        Kobra Control books them, also in Spooler's Spoolman. A Spooler that declares it books Anycubic prints
        (presence provides.books contains "anycubic") makes Kobra Control stand down in that Spoolman."""
        books = []
        target = service.Target("10.0.0.5")
        target.spooler_origin, target.spooler_books = (lambda: "http://box:7912"), (lambda: bool(books))
        self.assertTrue(target.spoolman_report_usage)                     # fallback, Spooler does not book
        books.append("anycubic")
        self.assertFalse(target.spoolman_report_usage)                    # same Spoolman, Spooler books
        own = service.Target("10.0.0.5", spoolman_url="http://other:7912")
        own.spooler_origin, own.spooler_books = (lambda: "http://box:7912"), (lambda: True)
        self.assertTrue(own.spoolman_report_usage)                        # another Spoolman: no double count
        self.assertEqual(service.Service._usage_owner(target), "spooler")
        self.assertEqual(service.Service._origin_check(target, "http://box:7912"), "fallback")
        self.assertIs(service.Service._origin_check(own, "http://box:7912"), False)   # the real comparison


    def test_spooler_address_is_used_when_none_is_set_here(self):
        class Peers:
            origin = "http://box:7912"

            def spooler(self):
                return {"origin": self.origin}
        svc = service.Service(lambda m: None, lambda m: None, cert_dir=tempfile.mkdtemp(), tls=lambda: None,
                              camera_factory=FakeCamera)
        self.addCleanup(svc.close)
        svc.peers = Peers()
        with mock.patch.object(svc, "connection"):
            svc.set_target(service.Target("10.0.0.5"))
            self.assertEqual((svc.target.spoolman_url, svc.target.spoolman_source), ("http://box:7912", "spooler"))
            svc.set_target(service.Target("10.0.0.5", spoolman_url="http://mine:7912"))
            self.assertEqual((svc.target.spoolman_url, svc.target.spoolman_source), ("http://mine:7912", "settings"))
            Peers.origin = ""
            svc.set_target(service.Target("10.0.0.5"))
            self.assertEqual((svc.target.spoolman_url, svc.target.spoolman_source), ("", ""))


class Features(Base):
    """Print options the printer says it does not support (info/report features) are never sent as on."""

    def setUp(self):
        super().setUp()
        self.fake.print_start = "ok"
        self.conn.state._v["features"] = {"auto_leveling_support": False, "vibration_compensation_support": True}

    def test_print_job_drops_unsupported_options(self):
        self.svc.print_job(self.fake.host, make_3mf(self.tmp), 1, "cube", [0], [{"colour": "#FF0000"}],
                           {"auto_leveling": True, "vibration_compensation": True})
        task = wait(lambda: self.sent("print", "start"))[0]["data"]["task_settings"]
        self.assertEqual((task["auto_leveling"], task["vibration_compensation"]), (0, 1))

    def test_file_print_drops_unsupported_options(self):
        self.fake.reply("file", "listLocal", {"records": [{"filename": "a.gcode", "size": 1, "timestamp": 1}]}, code=200)
        self.run_cmd("file_print", name="a.gcode", auto_leveling=True, vibration_compensation=True)
        task = wait(lambda: self.sent("print", "start"))[0]["data"]["task_settings"]
        self.assertEqual((task["auto_leveling"], task["vibration_compensation"]), (0, 1))

    def test_file_print_uses_the_chosen_slots(self):
        """Orca Cloud comment 5726fb87: a file already on the printer printed from the loaded slots in order, with no
        say in which slot each filament takes. The slots chosen in Kobra print setup now go with it."""
        self.fake.reply("file", "listLocal", {"records": [{"filename": "a.gcode", "size": 1, "timestamp": 1}]}, code=200)
        self.run_cmd("file_print", name="a.gcode", trays=[3, 0], filaments=[{"colour": "#00FF00", "type": ""},
                                                                          {"colour": "#FF0000", "type": ""}])
        self.assertEqual(start_mapping(self), [3, 0])

    def test_file_print_flow_calibration_and_timelapse(self):
        self.fake.reply("file", "listLocal", {"records": [{"filename": "a.gcode", "size": 1, "timestamp": 1}]}, code=200)
        self.conn.state._v["features"] = {"flow_calibration_support": True, "camera_timelapse_support": False}
        self.run_cmd("file_print", name="a.gcode", flow_calibration=True, timelapse=True)
        task = wait(lambda: self.sent("print", "start"))[0]["data"]["task_settings"]
        self.assertEqual((task["flow_calibration"], task["timelapse"]["status"]), (1, 0))   # no time-lapse support

    def test_print_job_flow_calibration_and_timelapse(self):
        self.conn.state._v["features"] = {"flow_calibration_support": True, "camera_timelapse_support": True}
        self.svc.print_job(self.fake.host, make_3mf(self.tmp), 1, "cube", [0], [{"colour": "#FF0000"}],
                           {"auto_leveling": False, "vibration_compensation": False, "flow_calibration": True,
                            "timelapse": True})
        task = wait(lambda: self.sent("print", "start"))[0]["data"]["task_settings"]
        self.assertEqual((task["flow_calibration"], task["timelapse"]), (1, {"status": 1, "count": 0, "type": 64}))

    def test_slots_carry_percent(self):
        box = dict(ACE0, slots=[dict(ACE0["slots"][0], consumables_percent=42)] + ACE0["slots"][1:])
        self.fake.report("multiColorBox/report", {"type": "multiColorBox", "action": "update", "state": "success",
                                                  "data": {"multi_color_box": [box]}})
        wait(lambda: self.svc._data(self.conn)["slots"][0]["percent"] == 42)


class ReplyOutcomes(Base):
    """The printer acks every request on <deviceId>/response and answers later on <type>/report (fw 2.0.2.8).
    Three outcomes are told apart: success, the printer's failure (code and msg), received but no result."""

    def setUp(self):
        super().setUp()
        self.set_state("printing")

    def test_success(self):
        self.fake.reply("print", "pause", {})
        self.assertEqual(self.run_cmd("pause")["result"], {"confirmed": True})

    def test_failure_carries_code_and_msg(self):
        self.fake.reply("print", "pause", None, state="failed", code=10500, msg="cannot pause now")
        error = self.run_cmd("pause")["error"]
        self.assertIn("10500", error)
        self.assertIn("cannot pause now", error)

    def test_urgent_received_without_result_is_not_an_error(self):
        self.fake.ack_only = True
        for cmd in ("pause", "stop"):
            self.assertEqual(self.run_cmd(cmd, timeout=20)["result"], {"confirmed": False}, cmd)

    def test_no_ack_at_all_is_an_error(self):
        self.fake.send_ack = False
        self.fake.ack_only = True
        self.assertIn("did not answer", self.run_cmd("pause", timeout=20)["error"])

    def test_skip_received_without_result_is_an_error(self):
        self.fake.reply("file", "fileDetails", {"root": "local", "filename": "/a.gcode", "file_details": {"objects_skip_parts": ["A"]}})
        self.fake.reply("skip", "start", {})
        self.run_cmd("objects")
        self.fake.ack_only = True
        self.assertIn("reported no result", self.run_cmd("skip_objects", names=["A"], timeout=20)["error"])

    def test_another_clients_report_is_not_our_answer(self):
        """A pause report triggered by someone else before ours was sent must not count as our success."""
        self.fake.report("print/report", {"type": "print", "action": "pause", "state": "done", "code": 200,
                                          "data": {"taskid": "42"}})
        time.sleep(0.2)
        self.set_state("printing")
        self.fake.reply("print", "pause", None, state="failed", code=1, msg="refused")
        self.assertIn("refused", self.run_cmd("pause")["error"])


class HomingInProgress(Base):
    def test_home_acknowledged_without_result_is_in_progress(self):
        self.fake.ack_only = True
        printer = self.conn.printer   # the real 90 s homing wait, shortened for the test
        printer.move_axis = lambda axis, move_type, distance=0: printer.request(
            "axis", "move", {"axis": axis, "move_type": move_type, "distance": distance}, 1)
        self.assertEqual(self.run_cmd("home", axes="xyz")["result"], {"confirmed": False})

    def test_busy_blocks_move_heat_and_print(self):
        # Homing as the printer reports it: info state "busy" with no project (a print/report state during a
        # job is a job phase, not "busy").
        self.fake.report("info/report", {"type": "info", "action": "report", "state": "done", "code": 200,
                                         "data": {"state": "busy", "project": None}})
        wait(lambda: self.conn.view()["state"] == "busy")
        can = self.svc._data(self.conn)["can"]
        self.assertEqual((can["move"], can["heat"], can["print"]), (False, False, False))
        self.assertIn("busy", self.run_cmd("move", axis="x", distance=1)["error"])


class AbnormalEnd(Base):
    """Real fw 2.0.2.8: print/start answered "done", then print/report stop/stoped code 10111 ~1 s later."""

    def script_abnormal_end(self):
        self.fake.print_start = "abnormal"   # start/checking, start/printing, stop/stoped code 10111

    def test_print_ending_right_after_start_fails_the_job(self):
        self.script_abnormal_end()
        with self.assertRaisesRegex(kobra.KobraError, r"ended the print at once \(code 10111\): abnormal end of task"):
            self.svc.print_job(self.fake.host, make_3mf(self.tmp), 1, "cube", [0], [{"colour": "#FF0000"}])

    def test_tab_file_print_fails_too(self):
        self.script_abnormal_end()
        self.fake.reply("file", "listLocal", {"records": [{"filename": "a.gcode", "size": 1, "timestamp": 1}]})
        self.assertIn("abnormal end of task", self.run_cmd("file_print", name="a.gcode", timeout=15)["error"])

    def test_normal_start_succeeds(self):
        self.fake.print_start = "ok"
        self.assertEqual(self.svc.print_job(self.fake.host, make_3mf(self.tmp), 1, "cube", [0],
                                            [{"colour": "#FF0000"}]), "cube.gcode")


def job_report(test, state, code=200, filename="/cube.gcode"):
    """A print/report as firmware 2.0.2.8 sends during our job (action "start", taskid "-1")."""
    test.fake.report("print/report", {"type": "print", "action": "start", "state": state, "code": code,
                                      "data": {"taskid": "-1", "filename": filename, "progress": 50}})


class LiveJob(Base):
    """The finished live print (reports-print.jsonl): states, usage booking, busy info reports."""

    def setUp(self):
        super().setUp()
        self.fake.print_start = "ok"
        FakeSpoolman.used, FakeSpoolman.locations = [], {7: "Anycubic Kobra X S1"}
        self.svc.cmd_spools = lambda: None
        self.svc.bindings = {0: 7}

    def print_cube(self):
        self.svc.print_job(self.fake.host, make_3mf(self.tmp), 1, "cube", [0, 1],
                           [{"colour": "#FF0000", "type": "PLA"}, {"colour": "#0000FF", "type": "PETG"}])

    def test_finished_books_usage_once(self):
        self.print_cube()
        job_report(self, "printing")
        wait(lambda: self.conn.view()["state"] == "printing")
        time.sleep(1.2)   # the tracker sees the job printing
        job_report(self, "finished")
        wait(lambda: FakeSpoolman.used, 10)
        self.assertEqual(FakeSpoolman.used, [(7, 3.5)])   # slot 0 is bound; slot 1 is not, so not booked

    def test_cancelled_books_nothing(self):
        self.print_cube()
        job_report(self, "printing")
        time.sleep(1.2)
        job_report(self, "stoped")
        time.sleep(2)
        self.assertEqual(FakeSpoolman.used, [])

    def test_busy_info_during_a_job_still_allows_pause_and_stop(self):
        self.fake.report("info/report", {"type": "info", "action": "report", "state": "done", "code": 200,
                                         "data": {"state": "busy", "project": {"state": "ace_filament_feeding",
                                                                               "taskid": "-1", "filename": "cube.gcode"}}})
        wait(lambda: self.conn.view()["kobra_state"] == "ace_filament_feeding")
        can = self.svc._data(self.conn)["can"]
        self.assertTrue(can["stop"])
        self.assertFalse(can["move"] or can["print"])

    def test_busy_without_a_job_blocks_everything(self):   # homing: info busy, project null
        self.fake.report("info/report", {"type": "info", "action": "report", "state": "done", "code": 200,
                                         "data": {"state": "busy", "project": None}})
        wait(lambda: self.conn.view()["state"] == "busy")
        self.assertFalse(any(self.svc._data(self.conn)["can"].values()))


class ForeignFileDetails(Base):
    """Kobralink polls file/fileDetails for other files; those reports reach us on the shared topic."""

    def test_details_of_another_file_are_not_ours(self):
        self.set_state("printing")

        def details(msg):
            self.fake.report("file/report", {"type": "file", "action": "fileDetails", "state": "done", "code": 200,
                                             "data": {"root": "local", "filename": "/other.gcode",
                                                      "file_details": {"objects_skip_parts": ["FOREIGN"]}}})
            time.sleep(0.1)
            return {"type": "file", "action": "fileDetails", "state": "done", "code": 200,
                    "data": {"root": "local", "filename": "/a.gcode", "file_details": {"objects_skip_parts": ["A"]}}}
        self.fake.replies[("file", "fileDetails")] = details
        self.assertEqual(self.run_cmd("objects")["result"]["objects"], ["A"])


class RemoteName(unittest.TestCase):
    def test_suffixes(self):   # PrintJob appends ".gcode.3mf" to the project name for LAN prints
        self.assertEqual(jobs.remote_name("a" * 119 + " b"), "a" * 119 + ".gcode")   # KBR-041: cut, then strip
        for name, want in (("cube.gcode.3mf", "cube.gcode"), ("cube.3mf", "cube.gcode"), ("cube.GCODE", "cube.gcode"),
                           ("cube", "cube.gcode"), ("", "kobracontrol.gcode")):
            self.assertEqual(jobs.remote_name(name), want, name)


class ReviewTwo(Base):
    def short_requests(self):
        printer = self.conn.printer   # the real waits (5 s jog, 90 s homing), shortened for the test
        real = printer.request
        printer.request = lambda type_, action, data=None, timeout=5, **kw: real(type_, action, data, 1, **kw)

    def test_move_received_without_result_is_in_progress(self):   # M4
        self.fake.ack_only = True
        self.short_requests()
        self.assertEqual(self.run_cmd("move", axis="z", distance=50)["result"], {"confirmed": False})

    def test_resume_received_without_result_is_in_progress(self):   # L2
        self.set_state("paused")
        self.fake.ack_only = True
        self.short_requests()
        self.assertEqual(self.run_cmd("resume")["result"], {"confirmed": False})

    def test_home_does_not_hold_the_worker(self):   # M5
        self.fake.ack_only = True
        gate = threading.Event()
        printer = self.conn.printer
        printer.move_axis = lambda *a, **k: gate.wait(10) and None
        self.svc.submit("h", "home", {"axes": "xyz"})
        self.assertTrue(self.run_cmd("set_light", on=True, timeout=20)["result"])   # answered while home waits
        self.assertFalse(gate.is_set())
        self.svc.submit("h2", "home", {"axes": "z"})
        reply = wait(lambda: next((m for m in self.published if m.get("id") == "h2"), None))
        self.assertIn("already running", reply["error"])
        gate.set()

    def test_dry_start_payload_from_ace_builder(self):   # L7: one builder, clamped first
        self.run_cmd("dry_start", aces=[0], temp=99.6, minutes=5)
        data = wait(lambda: self.sent("multiColorBox", "setDry"))[0]["data"]
        self.assertEqual(data, ace.set_dry_payload([0], 80, 10))


class ReviewTwo(Base):
    def test_send_refuses_the_file_being_printed(self):   # M1: as the upload bridge does
        self.set_state("printing")
        with self.assertRaises(kobra.KobraError):
            self.svc.send_file(self.fake.host, make_3mf(self.tmp), "a")
        self.assertFalse(self.fake.uploads)

    def test_late_move_is_dropped(self):   # M4: the page gave up on it and let the user jog again
        self.fake.reply("axis", "move", {})
        with mock.patch.object(service, "LATE_AFTER_S", -1.0):
            self.assertIn("dropped", self.run_cmd("move", axis="x", distance=5)["error"])
        self.assertFalse(self.sent("axis", "move"))

    def test_feed_status_without_slot_is_not_acknowledged(self):   # M3
        box = dict(ACE0, id=0, feed_status={"current_status": 10, "type": 1})
        self.fake.report("multiColorBox/report", {"type": "multiColorBox", "action": "update", "state": "success",
                                                  "data": {"multi_color_box": [box]}})
        time.sleep(3.5)
        self.assertFalse(self.sent("multiColorBox", "feedFilament"))
