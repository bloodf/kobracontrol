"""Rinkhals (rinkhals.py): a Kobra 3 / S1 / S1 Max running the Rinkhals community firmware, reached through its
Moonraker when Anycubic's LAN mode does not answer. Everything here talks to FakeMoonraker on 127.0.0.1: no printer,
no LAN traffic. Run from tests/: python3 -m unittest test_rinkhals -v"""

import os
import socket
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import connection  # noqa: E402
import kobra  # noqa: E402
import rinkhals  # noqa: E402
import service  # noqa: E402
from fake_moonraker import LAN_WARNING, FakeMoonraker  # noqa: E402
from test_service import MORE_READERS, FakeCamera, FakeSpoolman, wait  # noqa: E402

# Happy-Hare style /server/mmu-ace answer (mmu_ace.py:1138-1235 get_status, 1270-1300 units): one ACE, gate 1 loaded.
MMU = {"status": {
    "mmu": {"gate": 1, "filament_pos": 10, "num_gates": 4, "gate_status": [1, 2, 0, -1],
            "gate_material": ["PLA", "PETG", "", ""], "gate_color": ["FF0000FF", "00FF00FF", "000000FF", "000000FF"],
            "gate_temperature": [210, 240, 0, 0], "gate_spool_id": [0, 7, 0, 0]},
    "mmu_machine": {"num_units": 1,
                    "unit_0": {"num_gates": 4, "first_gate": 0, "dryer_status": "drying", "dryer_temp": 44,
                               "dryer_target_temp": 45, "dryer_remaining": 120, "dryer_humidity": 30},
                    "unit_1": {"num_gates": 0, "first_gate": 0, "dryer_status": "stop"}}}}


def closed_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class Translation(unittest.TestCase):
    def test_idle_status_becomes_an_info_report(self):
        status = {"extruder": {"temperature": 24.5, "target": 0}, "heater_bed": {"temperature": 60.2, "target": 60},
                  "print_stats": {"state": "standby", "filename": ""}, "fan": {"speed": 0.5}}
        report = rinkhals.info_report(status, "192.0.2.5")
        state = kobra.State()
        state.connected = True
        state.apply("info/report", report)
        v = state.view()
        self.assertEqual((v["state"], v["nozzle_temp"], v["bed_temp"], v["bed_target"], v["fan_pct"]),
                         ("idle", 24.5, 60.2, 60, 50))
        self.assertEqual(v["camera_url"], "http://192.0.2.5/webcam/?action=stream")
        self.assertTrue(v["upload_url"])

    def test_a_print_in_progress(self):
        status = {"print_stats": {"state": "printing", "filename": "cube.gcode", "print_duration": 600,
                                  "info": {"current_layer": 12, "total_layer": 80}},
                  "virtual_sdcard": {"progress": 0.25}}
        state = kobra.State()
        state.connected = True
        state.apply("info/report", rinkhals.info_report(status, "h"))
        v = state.view()
        self.assertEqual((v["state"], v["filename"], v["progress"], v["layer"], v["total_layers"], v["elapsed_s"],
                          v["remaining_s"]), ("printing", "cube.gcode", 25, 12, 80, 600, 1800))

    def test_paused_complete_cancelled_error(self):
        for moon, view in (("paused", "paused"), ("complete", "finished"), ("cancelled", "cancelled"), ("error", "error")):
            state = kobra.State()
            state.connected = True
            state.apply("info/report", rinkhals.info_report({"print_stats": {"state": moon, "filename": "a.gcode"}}, "h"))
            self.assertEqual(state.view()["state"], view, moon)

    def test_mmu_ace_becomes_a_box_report(self):
        report = rinkhals.box_report(MMU)
        box = report["data"]["multi_color_box"][0]
        self.assertEqual((box["id"], box["loaded_slot"]), (0, 1))
        self.assertEqual([(s["index"], s["status"], s["type"], s["color"]) for s in box["slots"]],
                         [(0, 5, "PLA", [255, 0, 0]), (1, 5, "PETG", [0, 255, 0]), (2, 0, "", [0, 0, 0]), (3, 0, "", [0, 0, 0])])
        self.assertEqual(box["drying_status"], {"status": 1, "target_temp": 45, "remain_time": 120, "duration": 120})
        self.assertEqual((box["temp"], box["humidity"]), (44, 30))
        self.assertEqual(len(report["data"]["multi_color_box"]), 1, "an absent second unit is no box")

    def test_mmu_ace_parsed_defensively(self):
        for bad in (None, {}, {"status": "x"}, {"status": {"mmu": [], "mmu_machine": {"num_units": "two"}}}, [1]):
            self.assertIsNone(rinkhals.box_report(bad), bad)
        bare = {"mmu": MMU["status"]["mmu"], "mmu_machine": MMU["status"]["mmu_machine"]}   # without the "status" wrapper
        self.assertEqual(rinkhals.box_report(bare)["data"]["multi_color_box"][0]["id"], 0)


class Detection(unittest.TestCase):
    def setUp(self):
        self.fake = FakeMoonraker().start()
        self.addCleanup(self.fake.stop)

    def test_probe_finds_rinkhals(self):
        info = rinkhals.probe(self.fake.host, self.fake.port)
        self.assertIn("kobra", info["components"])

    def test_plain_moonraker_is_not_rinkhals(self):
        self.fake.components = ["file_manager"]
        self.assertIsNone(rinkhals.probe(self.fake.host, self.fake.port))

    def test_nothing_listening(self):
        self.assertIsNone(rinkhals.probe("127.0.0.1", closed_port(), timeout=1))

    def test_lan_mode_from_the_warning(self):
        self.assertFalse(rinkhals.lan_mode({"warnings": [LAN_WARNING]}))
        self.assertTrue(rinkhals.lan_mode({"warnings": []}))
        self.assertTrue(rinkhals.lan_mode({"warnings": "junk"}))

    def _conn(self, lan_port):
        conn = connection.Connection(self.fake.host, lambda: None, lambda *_: None, http_port=lan_port, mqtt_port=closed_port())
        conn.rinkhals_port = self.fake.port
        self.addCleanup(conn.stop)
        return conn.start()

    def test_a_printer_without_lan_mode_connects_through_rinkhals(self):
        self.fake.mmu = MMU
        conn = self._conn(self.fake.port)   # its /info says cloud mode
        self.assertTrue(conn.wait_connected(8), conn.error)
        v = conn.view()
        self.assertEqual((v["transport"], v["lan_mode"], v["mode_id"], v["model"]), ("rinkhals", False, "20025", "Anycubic Kobra S1"))
        self.assertEqual(v["camera_url"], "http://127.0.0.1/webcam/?action=stream")
        wait(lambda: conn.view()["multi_color_box"])
        self.assertEqual(conn.view()["multi_color_box"][0]["loaded_slot"], 1)
        self.assertTrue(conn.view()["light_on"], "the chamber light's power device is on")

    def test_refused_lan_port_falls_back_too(self):
        conn = self._conn(closed_port())
        self.assertTrue(conn.wait_connected(8), conn.error)
        self.assertEqual(conn.view()["transport"], "rinkhals")
        self.assertEqual(conn.view()["mode_id"], "rinkhals", "no /info: the model stays unknown (read-only)")

    def test_unknown_model_is_read_only(self):
        self.fake.anycubic_info = {"ctrlType": "cloud"}
        conn = self._conn(self.fake.port)
        self.assertTrue(conn.wait_connected(8), conn.error)
        can = service.can_flags(conn.view())
        self.assertFalse(can["heat"] or can["move"] or can["print"] or can["feed"])
        self.assertTrue(service.read_only(conn.view()))

    def test_no_rinkhals_keeps_the_lan_error(self):
        self.fake.components = ["file_manager"]
        conn = self._conn(closed_port())
        wait(lambda: conn.failures)
        self.assertFalse(conn.connected)
        self.assertNotIn("transport", conn.view())
        self.assertTrue(conn.error)

    def test_a_dead_moonraker_drops_the_session(self):
        conn = self._conn(self.fake.port)
        self.assertTrue(conn.wait_connected(8))
        self.fake.stop()
        conn.printer.request("info", "query")
        self.assertFalse(conn.connected)

    def _spied(self, lan_port, pins=None):
        fetches = []

        def fetch(host, port=18910):
            fetches.append(port)
            return kobra.fetch_credentials(host, port=port, timeout=2)
        conn = connection.Connection(self.fake.host, lambda: None, lambda *_: None, http_port=lan_port,
                                     mqtt_port=closed_port(), fetch=fetch, pins=pins)
        conn.rinkhals_port = self.fake.port
        self.addCleanup(conn.stop)
        return conn, fetches

    def test_retry_tries_the_lan_again(self):
        conn, _ = self._spied(self.fake.port)
        conn.transport = "rinkhals"
        with mock.patch.object(conn, "start"):
            conn.retry()
        self.assertEqual(conn.transport, "")

    def test_a_failed_moonraker_connect_tries_the_lan_again(self):
        conn = self._conn(self.fake.port)
        self.assertTrue(conn.wait_connected(8))
        self.fake.stop()
        conn.printer.request("info", "query")
        wait(lambda: conn.transport == "", 10)

    def test_lan_mode_back_on_leaves_rinkhals(self):
        """On Rinkhals with LAN mode reported on, Anycubic's /info is asked again now and then; once it answers in LAN
        mode the loop goes back to the LAN session."""
        self.fake.warnings = []
        conn, fetches = self._spied(self.fake.port)
        conn.start()
        self.assertTrue(conn.wait_connected(8), conn.error)
        self.assertEqual(len(fetches), 1)
        with mock.patch.object(connection, "LAN_RECHECK", 0.0):
            conn._poll()   # still cloud mode: stays on Rinkhals
            self.assertEqual((conn.transport, len(fetches)), ("rinkhals", 1))
            self.fake.anycubic_info = {"ctrlType": "lan", "token": "t" * 32, "modelId": "20025"}
            conn._poll()
            wait(lambda: len(fetches) >= 2)

    def test_no_recheck_without_lan_mode(self):
        conn, fetches = self._spied(self.fake.port)
        conn.start()
        self.assertTrue(conn.wait_connected(8), conn.error)
        self.fake.anycubic_info = {"ctrlType": "lan", "token": "t" * 32}
        with mock.patch.object(connection, "LAN_RECHECK", 0.0):
            conn._poll()
        self.assertEqual((conn.transport, len(fetches)), ("rinkhals", 1))

    def test_no_fallback_after_stop(self):
        """A LAN step that fails after stop() (its join gave up first) reads no pin, probes no Moonraker and opens
        nothing: the loop ends. Without stop() the same failure still falls back (control case)."""
        for stop_at in (None, "fetch", "probe"):
            pins = mock.Mock(get=mock.Mock(return_value=None))
            probes, fetches = [], []

            def fetch(host, port=18910):
                fetches.append(port)
                if stop_at == "fetch":
                    conn.stop()   # on the loop thread: no join, as when stop()'s join already gave up
                raise kobra.KobraError("timed out")

            def probe(host, port=rinkhals.PORT, timeout=rinkhals.PROBE_TIMEOUT):
                probes.append(port)
                if stop_at == "probe":
                    conn.stop()
                return None if stop_at is None else {"components": ["kobra"]}
            conn = connection.Connection(self.fake.host, lambda: None, lambda *_: None, http_port=closed_port(),
                                         mqtt_port=closed_port(), fetch=fetch, pins=pins)
            conn.rinkhals_port = self.fake.port
            self.addCleanup(conn.stop)
            with mock.patch.object(rinkhals, "probe", probe), \
                    mock.patch.object(rinkhals, "model_code", side_effect=AssertionError("opened after stop")):
                conn.start()
                if stop_at is None:
                    wait(lambda: conn.failures)
                    conn.stop()
                conn._thread.join(5)
            self.assertFalse(conn._thread.is_alive(), stop_at)
            self.assertEqual(conn.transport, "", stop_at)
            self.assertEqual(len(fetches), 1, stop_at)
            if stop_at == "fetch":
                self.assertEqual((probes, pins.get.call_count), ([], 0))
            else:
                self.assertEqual((probes, pins.get.call_count), ([self.fake.port], 1), stop_at)

    def test_no_moonraker_session_after_stop(self):
        """Already on Rinkhals: stop() while the model is read (its join gave up) opens no Moonraker session."""
        conn = connection.Connection(self.fake.host, lambda: None, lambda *_: None, http_port=closed_port(),
                                     mqtt_port=closed_port())
        conn.rinkhals_port, conn.transport = self.fake.port, "rinkhals"
        self.addCleanup(conn.stop)

        def model_code(host, port):
            conn.stop()   # on the loop thread: no join
            return "20025"
        with mock.patch.object(rinkhals, "model_code", model_code), \
                mock.patch.object(rinkhals.MoonrakerPrinter, "connect", autospec=True) as connect:
            conn.start()
            conn._thread.join(5)
        self.assertFalse(conn._thread.is_alive())
        connect.assert_not_called()
        self.assertFalse(conn.connected)

    def test_a_pinned_printer_never_falls_back(self):
        """A printer whose certificate is remembered from a LAN session is reached over the LAN: its LAN error stays."""
        import certs
        pins = certs.Pins(os.path.join(tempfile.mkdtemp(), "pins.json"))
        pins.check(self.fake.host, "ab" * 32)
        conn, _ = self._spied(self.fake.port, pins)
        conn.start()
        wait(lambda: conn.failures)
        self.assertNotIn("transport", conn.view())
        self.assertIn("cloud", conn.error.lower())


class Ipv6(unittest.TestCase):
    def test_camera_url_brackets_the_address(self):
        report = rinkhals.info_report({}, "fe80::1")
        self.assertEqual(report["data"]["urls"]["rtspUrl"], "http://[fe80::1]/webcam/?action=stream")
        self.assertEqual(rinkhals.info_report({}, "192.0.2.5")["data"]["urls"]["rtspUrl"],
                         "http://192.0.2.5/webcam/?action=stream")

    def test_unreachable_names_the_bracketed_address(self):
        with self.assertRaises(kobra.KobraError) as e:
            rinkhals.call("::1", "GET", "/server/info", port=closed_port(), timeout=1)
        self.assertIn("[::1]:", str(e.exception))


class Commands(unittest.TestCase):
    """service.Service against FakeMoonraker: each command's HTTP call and the LAN gates."""

    def setUp(self):
        self.fake = FakeMoonraker().start()
        self.addCleanup(self.fake.stop)
        self.fake.mmu = MMU
        patch = mock.patch.object(connection.Connection, "rinkhals_port", self.fake.port)
        patch.start()
        self.addCleanup(patch.stop)
        self.published = []
        self.svc = service.Service(self.published.append, lambda *_: None, cert_dir=tempfile.mkdtemp(), tls=lambda: None,
                                   http_port=self.fake.port, mqtt_port=closed_port(), camera_factory=FakeCamera,
                                   relay_factory=FakeCamera, spoolman_factory=FakeSpoolman, **MORE_READERS)
        self.addCleanup(self.svc.close)
        self.svc.set_target(service.Target(self.fake.host))
        self.conn = self.svc.connections[self.fake.host]
        self.assertTrue(self.conn.wait_connected(8), self.conn.error)
        wait(lambda: self.conn.view()["multi_color_box"])

    def run_cmd(self, cmd, **args):
        rid = "r%d%s" % (len(self.published), cmd)
        self.svc.submit(rid, cmd, args, self.svc.generation)
        return wait(lambda: next((m for m in self.published if m.get("type") == "reply" and m.get("id") == rid), None))

    def ok(self, cmd, **args):
        reply = self.run_cmd(cmd, **args)
        self.assertNotIn("error", reply)
        return reply

    def printing(self, state="printing"):
        self.fake.status["print_stats"] = {"state": state, "filename": "cube.gcode", "print_duration": 60}
        self.conn.printer.request("info", "query")
        wait(lambda: self.conn.view()["state"] == state)

    def test_status_data_says_rinkhals_and_no_lan_mode(self):
        data = self.svc._data(self.conn)
        self.assertEqual((data["transport"], data["lan_mode"]), ("rinkhals", False))
        self.assertFalse(data["can"]["print"], "print start needs LAN mode")
        self.assertTrue(data["can"]["move"] and data["can"]["feed"])
        self.assertFalse(data["can"]["heat"] or data["can"]["dry"], "heating and drying are off until confirmed")
        self.assertEqual(data["unconfirmed"], ["heat", "dry"])
        self.assertEqual([s["type"] for s in data["slots"]][:2], ["PLA", "PETG"])
        with mock.patch.object(rinkhals, "HEAT_ENABLED", True):
            data = self.svc._data(self.conn)
        self.assertTrue(data["can"]["heat"] and data["can"]["dry"])
        self.assertEqual(data["unconfirmed"], [])

    def test_heating_and_drying_are_off_until_confirmed(self):
        """rinkhals.HEAT_ENABLED off: the nozzle, the bed and ACE drying send nothing and say why; the fan, the light,
        ACE loading and stopping a drying still go."""
        for cmd, args in (("set_temp", {"nozzle": 200}), ("dry_start", {"aces": [0], "temp": 50, "minutes": 240})):
            reply = self.run_cmd(cmd, **args)
            self.assertIn("off until they are confirmed on a real printer; nothing was sent", reply.get("error", ""), cmd)
        for call in (lambda p: p.set_idle_temperature(200), lambda p: p.set_printing_temperature("-1", bed=60),
                     lambda p: p.set_idle_temperature(chamber=40),
                     lambda p: p.set_dry([0], {"status": 1, "target_temp": 50, "duration": 240})):
            with self.assertRaises(kobra.KobraError) as e:
                call(self.conn.printer)
            self.assertIn("confirmed on a real printer", str(e.exception))
        self.ok("set_fan", pct=50)
        self.ok("slot_feed", slot=0)
        self.ok("dry_stop", aces=[0])
        self.assertEqual(self.fake.scripts(), ["M106 S128", "MMU_LOAD GATE=0"])
        self.assertEqual(self.fake.calls("POST", "/server/filament_hub/start_drying"), [])

    def test_print_start_is_refused_without_lan_mode(self):
        self.fake.files = [{"path": "cube.gcode", "modified": 1764600000.5, "size": 2048}]
        reply = self.run_cmd("file_print", name="cube.gcode")
        self.assertFalse("error" not in reply)
        self.assertIn("print start needs LAN mode on the printer (Settings > Network > LAN mode)", reply["error"])
        self.assertEqual(self.fake.calls("POST", "/printer/print/start"), [])
        with self.assertRaises(kobra.KobraError) as e:
            self.conn.printer.start_print({"filename": "cube.gcode"})
        self.assertIn("LAN mode", str(e.exception))

    def test_an_orca_print_is_refused_before_the_upload(self):
        path = os.path.join(tempfile.mkdtemp(), "part.gcode")
        with open(path, "wb") as f:
            f.write(b"G28\n")
        with self.assertRaises(kobra.KobraError) as e:
            self.svc.print_job(self.fake.host, path)
        self.assertIn("LAN mode", str(e.exception))
        self.assertEqual(self.fake.calls("POST", "/server/files/upload"), [])

    def test_print_start_with_lan_mode(self):
        self.fake.warnings = []
        self.fake.files = [{"path": "cube.gcode", "modified": 1764600000.5, "size": 2048}]
        self.conn.printer.request("info", "query")
        wait(lambda: self.svc._data(self.conn)["can"]["print"])
        self.ok("file_print", name="cube.gcode")
        self.assertEqual([c["query"] for c in self.fake.calls("POST", "/printer/print/start")], [{"filename": "cube.gcode"}])

    def test_files_in_folders_are_listed_printed_and_deleted(self):
        """Review r4 (Codex), owner decision 2026-12-10: Moonraker's files in subfolders were dropped from Files."""
        self.fake.warnings = []
        self.fake.files = [{"path": "parts/example.gcode", "modified": 1764600000.5, "size": 2048},
                           {"path": ".thumbs/example.png", "modified": 1764600000.5, "size": 9},
                           {"path": "cube.gcode", "modified": 1700000000.0, "size": 1}]
        self.assertEqual([f["name"] for f in self.ok("files")["result"]["files"]], ["parts/example.gcode", "cube.gcode"])
        self.conn.printer.request("info", "query")
        wait(lambda: self.svc._data(self.conn)["can"]["print"])
        self.ok("file_print", name="parts/example.gcode")
        self.assertEqual([c["query"] for c in self.fake.calls("POST", "/printer/print/start")],
                         [{"filename": "parts/example.gcode"}])
        self.ok("file_delete", names=["parts/example.gcode"])
        self.assertEqual(len(self.fake.calls("DELETE", "/server/files/gcodes/parts/example.gcode")), 1)

    def test_folder_paths_are_checked_strictly(self):
        self.fake.files = [{"path": p, "modified": 1.0, "size": 1} for p in ("../etc/passwd", "/abs.gcode")]
        for bad in ("../etc/passwd", "/abs.gcode", "a//b.gcode", "a/./b.gcode", "a/../b.gcode", "a\\b.gcode",
                    "a/b.gcode/", "", "a/\x01.gcode"):
            self.assertIn("error", self.run_cmd("file_delete", names=[bad]), bad)
        self.assertEqual(self.ok("files")["result"]["files"], [])
        self.assertEqual(self.fake.calls("DELETE", "/server/files/gcodes/../etc/passwd"), [])

    def test_pause_resume_stop(self):
        self.printing()
        self.ok("pause")
        self.printing("paused")
        self.ok("resume")
        self.ok("stop")
        self.assertEqual([r["path"] for r in self.fake.requests if r["path"].startswith("/printer/print/")],
                         ["/printer/print/pause", "/printer/print/resume", "/printer/print/cancel"])

    @mock.patch.object(rinkhals, "HEAT_ENABLED", True)
    def test_temperatures_clamped_to_the_profile(self):
        self.ok("set_temp", nozzle=999, bed=200)   # Kobra S1: 320 / 120 (profiles.py)
        self.assertEqual(self.fake.scripts(), ["M104 S320", "M140 S120"])

    def test_fan_and_light(self):
        self.ok("set_fan", pct=50)
        self.ok("set_light", on=False)
        self.assertEqual(self.fake.scripts(), ["M106 S128"])
        self.assertEqual([c["query"] for c in self.fake.calls("POST", "/machine/device_power/device")],
                         [{"device": "chamber_light", "action": "off"}])
        wait(lambda: self.conn.view()["light_on"] is False)

    def test_moves_and_home_only_when_idle(self):
        self.ok("move", axis="x", distance=10)
        self.ok("move", axis="z", distance=-1)
        self.ok("home", axes="xy")
        self.ok("motors_off")
        self.assertEqual(self.fake.scripts(), ["G91\nG1 X10.000 F3000", "G90", "G91\nG1 Z-1.000 F600", "G90", "G28 X Y", "M84"])
        self.printing()
        self.assertFalse("error" not in self.run_cmd("move", axis="x", distance=10))
        self.assertEqual(len(self.fake.scripts()), 6, "no move during a print")

    def test_feed_and_retract(self):
        self.ok("slot_feed", slot=0)
        self.ok("slot_retract", slot=-1)   # unloads what is loaded: gate 1
        self.assertEqual(self.fake.scripts(), ["MMU_LOAD GATE=0", "MMU_UNLOAD GATE=1"])
        self.assertFalse("error" not in self.run_cmd("slot_feed", slot=2), "an empty gate")

    @mock.patch.object(rinkhals, "HEAT_ENABLED", True)
    def test_drying(self):
        self.ok("dry_start", aces=[0], temp=50, minutes=240)
        self.ok("dry_stop", aces=[0])
        self.assertEqual([c["query"] for c in self.fake.calls("POST", "/server/filament_hub/start_drying")],
                         [{"id": "0", "duration": "240", "temp": "50", "fan_speed": "0"}])
        self.assertEqual([c["query"] for c in self.fake.calls("POST", "/server/filament_hub/stop_drying")], [{"id": "0"}])

    def test_slot_editing_is_refused_with_a_reason(self):
        reply = self.run_cmd("slot_set", slot=0, type="PLA", colour="#00ff00")
        self.assertFalse("error" not in reply)
        self.assertIn("Rinkhals", reply["error"])
        self.assertEqual(self.fake.scripts(), [])

    def test_files_list_and_delete(self):
        self.fake.files = [{"path": "old.gcode", "modified": 1700000000.0, "size": 1},
                           {"path": "new.gcode", "modified": 1764600000.9, "size": 2048}]
        self.assertEqual(self.conn.printer.list_files(), [{"filename": "new.gcode", "size": 2048, "timestamp": 1764600000},
                                                          {"filename": "old.gcode", "size": 1, "timestamp": 1700000000}])
        self.ok("file_delete", names=["a b.gcode"])
        self.assertEqual([c["path"] for c in self.fake.calls("DELETE", "/server/files/gcodes/a%20b.gcode")],
                         ["/server/files/gcodes/a%20b.gcode"])

    def test_upload_is_multipart_to_gcodes(self):
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, "part.gcode")
        with open(path, "wb") as f:
            f.write(b"G28\nG1 X1\n")
        seen = []
        self.conn.printer.upload("part.gcode", path, "rinkhals", progress=lambda s, t: seen.append((s, t)))
        call = self.fake.calls("POST", "/server/files/upload")[0]
        self.assertIn("multipart/form-data", call["headers"]["Content-Type"])
        self.assertIn(b'filename="part.gcode"', call["body"])
        self.assertIn(b"G28\nG1 X1\n", call["body"])
        self.assertIn(b'name="root"\r\n\r\ngcodes', call["body"])
        self.assertEqual(seen[-1], (10, 10))

    def test_a_refused_jog_still_goes_back_to_absolute(self):
        """Klipper aborts a script at its first error: G90 in the same script as a refused G1 never ran and left the
        printer relative. G90 is its own call, sent whatever the move did."""
        route = self.fake.route
        self.fake.route = lambda m, p, q: (400, "Move out of range") if "G1" in q.get("script", "") else route(m, p, q)
        self.assertIn("error", self.run_cmd("move", axis="x", distance=10))
        self.assertEqual(self.fake.scripts(), ["G91\nG1 X10.000 F3000", "G90"])

    def test_small_distances_are_never_exponents(self):
        self.conn.printer.move_axis(1, 0, 0.01)
        self.assertEqual(self.fake.scripts(), ["G91\nG1 X-0.010 F3000", "G90"])
        reply = self.run_cmd("move", axis="x", distance=0.00005)   # "%g" made X5e-05, which Klipper reads as X5 E-5
        self.assertIn("no distance given", reply["error"])
        self.assertEqual(len(self.fake.scripts()), 2)

    def test_file_places_are_not_commands(self):
        """getattr(printer, "places", ()) hit the catch-all and got a function back: TypeError instead of the answer."""
        self.assertIsNone(getattr(self.conn.printer, "places", None))
        self.assertIn("not a file place", self.run_cmd("files", place="usb")["error"])
        with self.assertRaises(kobra.KobraError):
            self.conn.printer.set_ams_slot_info(0, 0, "PLA", [0, 0, 0])   # a kobra.Printer command: still refused

    def test_camera_is_the_printers_mjpeg(self):
        self.assertEqual(connection.camera_url_for(self.conn.view(), self.conn.host), "http://127.0.0.1/webcam/?action=stream")

    def test_the_mjpeg_camera_needs_no_ffmpeg_and_no_player(self):
        self.svc.requirements.ffmpeg = lambda: ""
        for mse in (True, False):
            self.svc.camera_mse = mse
            self.svc.mjpeg.calls.clear()
            self.svc._camera_tick(self.svc.target)
            self.assertIn("start", self.svc.mjpeg.calls)
        for other in (self.svc.camera, self.svc.relay, self.svc.ffmpeg_relay):
            self.assertNotIn("start", other.calls)

    def test_a_cloud_printer_without_rinkhals_runs_no_lan_camera(self):
        """Review r4 (Gemini): a pure cloud printer ran Relay on "" (no_stream) or said no_ffmpeg."""
        self.svc.camera_mse = True
        real = self.conn.view
        self.conn.view = lambda: {**real(), "transport": "cloud", "rinkhals_host": ""}
        self.svc._camera_tick(self.svc.target)
        for reader in (self.svc.camera, self.svc.relay, self.svc.ffmpeg_relay, self.svc.mjpeg):
            self.assertNotIn("start", reader.calls)


    def test_a_cloud_printer_plays_a_camera_url_set_in_settings(self):
        """KBR-014: a Settings stream is a camera the printer does not serve (go2rtc, a webcam): it plays over the cloud
        too, and while the printer is offline; the page is told so it shows that camera, not Anycubic's."""
        self.svc.requirements.ffmpeg = lambda: "/usr/bin/ffmpeg"
        self.svc.target.camera_url = "http://10.42.20.240:8080/?action=stream"
        real = self.conn.view
        self.conn.view = lambda: {**real(), "transport": "cloud", "rinkhals_host": ""}
        self.svc._camera_tick(self.svc.target)
        self.assertIn("start", self.svc.mjpeg.calls)
        self.assertEqual(self.svc._camera_url(), "http://10.42.20.240:8080/?action=stream")
        self.svc.mjpeg.calls.clear()
        self.conn.view = lambda: {**real(), "transport": "cloud", "rinkhals_host": "", "connected": False}
        with mock.patch.object(type(self.conn), "connected", property(lambda _: False)):
            self.svc._camera_tick(self.svc.target)
        self.assertIn("start", self.svc.mjpeg.calls)
        self.assertEqual(self.svc._camera_url(), "http://10.42.20.240:8080/?action=stream")

if __name__ == "__main__":
    unittest.main()
