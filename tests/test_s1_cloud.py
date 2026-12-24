"""A Kobra S1 with an ACE 2 Pro over Anycubic Cloud (an S1 tester's report): LAN mode off detected and explained, the
sign-in found anywhere under Anycubic Slicer Next's folders, the ACE read from the cloud's printer details, the cloud
files on the Files tab, Save diagnostics and probe.py --out. Nothing here reaches a printer or Anycubic.

Payloads from public sources: the ACE 2 box (model_id 40002) is anycubic_ha_local tests/fixtures/multicolorbox_full.json
(a Kobra S1 Max, firmware 2.6.9.6); /info's ctrlType "cloud" is anycubic_ha_local tests/test_setup_failure.py; the
/v2/printer/info and /work/index/files fields are hass-anycubic_cloud's (data_models/printer.py from_info_json,
data_models/files.py). Addresses and ids are made up.
Run: python3 -m unittest tests/test_s1_cloud.py -v"""

import io
import json
import types
import os
import shutil
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests"), os.path.join(ROOT, "scripts")]

import ace  # noqa: E402
import cloud  # noqa: E402
import diagnostics  # noqa: E402
import kobra  # noqa: E402
import locate  # noqa: E402
import service  # noqa: E402
from test_cloud import ACCESS, PRINTER, FakeApi, jwt  # noqa: E402
from test_service import FakeCamera, FakeSpoolman  # noqa: E402

ACE2 = {"id": 0, "status": 1, "model_id": 40002, "auto_feed": 0, "loaded_slot": -1,
        "feed_status": {"code": 200, "type": -1, "current_status": -1, "slot_index": -1}, "temp": 35, "humidity": 24,
        "drying_status": {"status": 0, "target_temp": 0, "duration": 0, "remain_time": 0},
        "slots": [{"index": 0, "sku": "", "type": "PETG", "color": [33, 39, 33], "status": 5, "consumables_percent": 0},
                  {"index": 1, "sku": "AHPEFG-102", "type": "PETG", "color": [67, 82, 59], "status": 5,
                   "consumables_percent": 100}]}
S1 = {**PRINTER, "id": 848000, "name": "Workshop S1", "machine_type": 20025, "is_printing": 0}
S1_INFO = {"id": 848000, "name": "Workshop S1", "key": "k", "machine_type": 20025, "model": "Anycubic Kobra S1",
           "device_status": 1, "is_printing": 0, "version": {"firmware_version": "2.6.9.6"}, "multi_color_box": ACE2}
CLOUD_FILES = [
    {"id": 11, "old_filename": "cover.gcode", "filename": "f1.gcode", "size": 2048, "time": 1764600000},
    {"id": 12, "old_filename": "newer.gcode", "filename": "f2.gcode", "size": 4096, "time": 1764700000},
    {"id": 13, "old_filename": "model.stl", "size": 99, "time": 1764800000},   # not printable: left out
]


class LanMode(unittest.TestCase):
    def test_cloud_mode_info_is_named(self):
        kobra.check_lan_mode("192.0.2.5", {"ctrlType": "lan", "token": "x" * 40})
        with self.assertRaises(kobra.KobraError) as e:
            kobra.check_lan_mode("192.0.2.5", {"ctrlType": "cloud", "modelId": "20025"})
        self.assertEqual(e.exception.code, "cloud_mode")
        self.assertIn("LAN mode", str(e.exception))

    def test_locate_says_to_turn_lan_mode_on(self):
        def probe(ip):
            kobra.check_lan_mode(ip, {"ctrlType": "cloud"})
        with self.assertRaises(locate.NotFound) as e:
            locate.locate("", "", probe=probe, search=lambda: [("192.0.2.5", "")])
        self.assertIn("LAN mode", str(e.exception))
        self.assertIn("Anycubic Cloud", str(e.exception))


class SlicerSignIn(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)

    def write(self, rel, text, age=0):
        path = os.path.join(self.dir, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        t = time.time() - age
        os.utime(path, (t, t))
        return path

    def test_found_deep_in_the_data_folder_newest_unexpired_wins(self):
        old = jwt({"email": "a@example.com", "exp": 4102444800, "n": 1})
        new = jwt({"email": "a@example.com", "exp": 4102444800, "n": 2})
        gone = jwt({"email": "a@example.com", "exp": 1000})
        self.write("AnycubicSlicerNext/log/old.log", "x id_token=%s&state=1" % old, age=500)
        self.write("AnycubicSlicerNext/cache/web/Local Storage/leveldb/000003.ldb", "\x00id_token=%s\x00" % new, age=10)
        self.write("AnycubicSlicerNext/cache/expired.txt", "id_token=%s" % gone)
        self.write("AnycubicSlicerNext/cache/picture.png", "id_token=%s" % jwt({"exp": 4102444800, "n": 3}))
        self.assertEqual(cloud.find_slicer_token([os.path.join(self.dir, "AnycubicSlicerNext")]), new)

    def test_token_across_two_reads_is_whole(self):
        token = jwt({"email": "a@example.com", "exp": 4102444800})
        path = self.write("B/split.log", "x" * 100 + "id_token=" + token + "&rest")
        with mock.patch.object(cloud, "TOKEN_CHUNK", 120), mock.patch.object(cloud, "TOKEN_OVERLAP", len(token) + 20):
            self.assertEqual(list(cloud._tokens_in(path)), [token])
        self.assertEqual(cloud.find_slicer_token([os.path.join(self.dir, "B")]), token)

    def test_two_reports_in_one_second_both_kept(self):
        a = diagnostics.save(self.dir, "one", now=1764700000)
        b = diagnostics.save(self.dir, "two", now=1764700000)
        self.assertNotEqual(a, b)
        with open(a, encoding="utf-8") as f:
            self.assertEqual(f.read(), "one")

    def test_bounded(self):
        self.write("A/big.log", "id_token=" + jwt({"exp": 4102444800}))
        with mock.patch.object(cloud, "TOKEN_MAX_SIZE", 10):
            self.assertEqual(cloud.find_slicer_token([os.path.join(self.dir, "A")]), "")
        self.assertEqual(cloud.find_slicer_token([os.path.join(self.dir, "missing")]), "")

    def test_windows_folders_searched_deep(self):
        env = {"APPDATA": os.path.join(self.dir, "Roaming"), "LOCALAPPDATA": os.path.join(self.dir, "Local")}
        old, new = jwt({"email": "a@example.com", "exp": 4102444700}), jwt({"email": "a@example.com", "exp": 4102444800})
        self.write("Roaming/AnycubicSlicerNext/logs/x/y.log", "id_token=%s&x" % new, age=900)
        self.write("Local/AnycubicSlicerNext/logs/x/y.log", "id_token=%s&x" % old, age=5)
        self.write("Local/Anycubic Slicer Next/cache/a/b/c.log", "id_token=%s" % jwt({"exp": 1000}))
        with mock.patch.object(cloud.sys, "platform", "win32"), mock.patch.dict(os.environ, env):
            self.assertEqual(cloud.find_slicer_token(), new)   # the sign-in that lasts longest wins, not the newest file
        self.assertEqual(cloud.find_slicer_token(cloud.slicer_dirs("win32", env)), new)

    def test_windows_folders(self):
        dirs = cloud.slicer_dirs("win32", {"APPDATA": r"C:\U\AppData\Roaming", "LOCALAPPDATA": r"C:\U\AppData\Local",
                                           "USERPROFILE": r"C:\U"})
        self.assertIn(os.path.join(r"C:\U\AppData\Roaming", "AnycubicSlicerNext"), dirs)
        self.assertIn(os.path.join(r"C:\U\AppData\Local", "AnycubicSlicerNext"), dirs)


class CloudAce(unittest.TestCase):
    def test_ace2_from_printer_info(self):
        for boxes in (ACE2, [ACE2]):   # one object or a list, as hass-anycubic_cloud accepts
            report = cloud.box_report({**S1_INFO, "multi_color_box": boxes})
            st = kobra.State()
            st.connected = True
            st.apply("multiColorBox/report", report)
            view = st.view()
            mode = ace.detect_filament_mode(view["multi_color_box"], view.get("head_tools_model"))
            slots, _ = ace.aggregate_slots(view["multi_color_box"], mode)
            self.assertEqual([s["type"] for s in slots if s["box_id"] == 0][:2], ["PETG", "PETG"])
        self.assertIsNone(cloud.box_report({**S1_INFO, "multi_color_box": None}))

    def test_unknown_remaining_is_not_zero(self):
        """The cloud reports no remaining filament for an ACE slot (0 or nothing): the slot reads unknown, never 0 %."""
        box = {**ACE2, "slots": [dict(ACE2["slots"][0], weight=0), ACE2["slots"][1],
                                 {"index": 2, "type": "PLA", "color": [1, 2, 3], "status": 5}]}
        report = cloud.box_report({**S1_INFO, "multi_color_box": box})
        slots = report["data"]["multi_color_box"][0]["slots"]
        self.assertNotIn("consumables_percent", slots[0])
        self.assertNotIn("weight", slots[0])
        self.assertEqual(slots[1]["consumables_percent"], 100)
        self.assertEqual(ACE2["slots"][0]["consumables_percent"], 0)   # the answer itself is left as it came
        st = kobra.State()
        st.connected = True
        st.apply("multiColorBox/report", report)
        data, _ = service.status_data(st.view())
        self.assertEqual([s["percent"] for s in data["slots"] if s["box_id"] == 0][:3], [None, 100, None])
        self.assertIsNone([s for s in data["slots"] if s["box_id"] == 0][0]["weight"])


class Fixture(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.api = FakeApi()
        self.api.printers = [dict(S1)]
        self.api.answers["/v2/printer/info?id=848000"] = {"code": 1, "data": S1_INFO}
        self.api.answers["/work/index/files"] = {"code": 1, "data": CLOUD_FILES}
        self.api.answers["/work/index/delFiles"] = {"code": 1, "data": None}
        self.account = cloud.Account(os.path.join(self.dir, "cloud.json"), http=self.api, sleep=lambda s: None)
        self.account.sign_in(ACCESS)


class CloudFiles(Fixture):
    def test_list_print_delete(self):
        conn = mock.Mock(account=self.account, printer_id="848000", cloud_options=frozenset())
        printer = cloud.CloudPrinter(conn, mock.Mock())
        listed = printer.list_files()
        newer, cover = [row.pop("cloud_file") for row in listed]
        self.assertEqual(listed, [{"filename": "newer.gcode", "size": 4096, "timestamp": 1764700000},
                                  {"filename": "cover.gcode", "size": 2048, "timestamp": 1764600000}])
        self.assertEqual(printer.file_details("cover.gcode"), {})
        mapping = [{"paint_index": 0, "ams_index": 1, "material_type": "PETG", "paint_color": [1, 2, 3, 255],
                    "ams_color": [1, 2, 3, 255]}]
        printer.start_print({**kobra.print_file_payload("cover.gcode", 2048, mapping), kobra.LISTED: True}, cloud_file=cover)
        order = [c["body"] for c in self.api.calls if c["path"] == "/work/operation/sendOrder"][-1]
        self.assertEqual(order["data"]["file_id"], 11)
        self.assertEqual(order["ams_info"], {"use_ams": True, "ams_box_mapping": mapping})
        printer.start_print({**kobra.print_file_payload("newer.gcode", 4096, []), kobra.LISTED: True},
                            cloud_file=newer)   # no ACE: no ams_info, as before
        self.assertIsNone([c["body"] for c in self.api.calls if c["path"] == "/work/operation/sendOrder"][-1]["ams_info"])
        printer.delete_files(["cover.gcode"], cloud_refs={"cover.gcode": cover.revision})
        self.assertEqual(self.api.calls[-1]["body"], {"idArr": [11]})
        self.api.answers["/work/index/files"] = {"code": 1, "data": CLOUD_FILES[1:]}
        with self.assertRaises(kobra.KobraError):
            printer.delete_files(["cover.gcode"], cloud_refs={"cover.gcode": cover.revision})
        with self.assertRaises(kobra.KobraError):   # still no moves over the cloud
            printer.move_axis(1, 2)

    def test_poll_reads_the_ace(self):
        conn = cloud.CloudConnection("cloud:848000", self.account, log=lambda m: None)
        conn._poll(initial=True)
        boxes = conn.view()["multi_color_box"]
        self.assertEqual([(b["id"], b["model_id"]) for b in boxes], [(0, 40002)])
        self.assertEqual(conn.view()["transport"], "cloud")


class CloudAceOrders(Fixture):
    """ACE commands over the cloud as hass-anycubic_cloud sends them (api/functions.py _send_order_multi_color_box_*,
    verified there on a Kobra 3 Combo with an ACE Pro): one sendOrder each, after a fresh look at the printer."""

    def orders(self):
        return [c["body"] for c in self.api.calls if c["path"] == "/work/operation/sendOrder"]

    @mock.patch.object(cloud, "DRYING_ENABLED", True)
    def test_orders(self):
        conn = mock.Mock(account=self.account, printer_id="848000", cloud_options=frozenset())
        printer = cloud.CloudPrinter(conn, mock.Mock())
        self.assertTrue(printer.set_dry([0], {"status": 1, "target_temp": 50, "duration": 240, "remain_time": 240}))
        self.assertTrue(printer.set_dry([0], {"status": 0}))
        self.assertTrue(printer.feed_filament(0, 2, 1))
        self.assertTrue(printer.feed_filament(0, 2, 2))
        self.assertTrue(printer.feed_filament(0, 2, 3))
        self.assertTrue(printer.set_ams_slot_info(0, 1, "PETG", [1, 2, 3]))
        self.assertTrue(printer.set_auto_feed(0, True))
        orders = self.orders()
        self.assertEqual({(o["printer_id"], o["project_id"], o["ams_info"], o["settings"]) for o in orders}, {(848000, 0, None, None)})
        box = lambda o: o["data"]["multi_color_box"]  # noqa: E731
        self.assertEqual([(o["order_id"], box(o)) for o in orders], [
            (1207, [{"id": 0, "drying_status": {"duration": 240, "remain_time": None, "status": 1, "target_temp": 50}}]),
            (1207, [{"id": 0, "drying_status": {"duration": 0, "remain_time": None, "status": 0, "target_temp": 40}}]),
            (1208, [{"id": 0, "feed_status": {"slot_index": 2, "type": 1}}]),
            (1208, [{"id": 0, "feed_status": {"slot_index": -1, "type": 2}}]),   # retract: no slot, as hass sends it
            (1208, [{"id": 0, "feed_status": {"slot_index": 2, "type": 3}}]),
            (1211, [{"id": 0, "slots": [{"index": 1, "type": "PETG", "color": [1, 2, 3]}]}]),
            (1212, [{"id": 0, "auto_feed": 1}])])
        with self.assertRaises(kobra.KobraError):   # idle heating and moves still never go over the cloud
            printer.set_idle_temperature(200)

    def test_drying_and_print_settings_off_until_confirmed(self):
        printer = cloud.CloudPrinter(mock.Mock(account=self.account, printer_id="848000"), mock.Mock())
        with self.assertRaises(cloud.CloudError) as e:
            printer.set_dry([0], {"status": 1, "target_temp": 50, "duration": 240})
        self.assertIn("ACE drying is off until it is confirmed on a real printer", str(e.exception))
        for call in (lambda: printer.set_printing_temperature("8", 200), lambda: printer.set_fan(40),
                     lambda: printer.set_print_speed_mode("8", 3)):
            with self.assertRaises(cloud.CloudError) as e:
                call()
            self.assertIn("temperature, fan and speed changes are off until they are confirmed", str(e.exception))
        self.assertEqual(self.orders(), [])
        self.assertTrue(printer.set_dry([0], {"status": 0}))   # stopping a drying heats nothing
        self.assertEqual([o["order_id"] for o in self.orders()], [1207])

    def test_offline_sends_nothing(self):
        self.api.printers[0]["device_status"] = 2
        printer = cloud.CloudPrinter(mock.Mock(account=self.account, printer_id="848000"), mock.Mock())
        with self.assertRaises(cloud.CloudError):
            printer.feed_filament(0, 1, 1)
        self.assertEqual(self.orders(), [])

    def test_flags_off_until_confirmed(self):
        view = {"connected": True, "mode_id": "20025", "transport": "cloud"}
        for st in ("idle", "printing", "paused"):
            flags = service.can_flags({**view, "state": st})
            self.assertFalse(flags["heat"] or flags["dry"], st)
        self.assertTrue(service.can_flags({**view, "state": "idle"})["feed"])

    @mock.patch.multiple(cloud, PRINT_SETTINGS_ENABLED=True, DRYING_ENABLED=True)
    def test_flags(self):
        view = {"connected": True, "mode_id": "20025", "transport": "cloud"}
        idle, printing = service.can_flags({**view, "state": "idle"}), service.can_flags({**view, "state": "printing"})
        paused = service.can_flags({**view, "state": "paused"})
        self.assertTrue(idle["feed"] and idle["dry"] and paused["feed"] and printing["dry"])
        self.assertFalse(printing["feed"] or idle["heat"] or idle["move"] or printing["move"])
        self.assertTrue(printing["heat"] and paused["heat"])   # print settings (order 6) during a job only
        lan = {"connected": True, "mode_id": "20025"}
        for st in ("idle", "printing", "paused", "offline"):
            flags = service.can_flags({**lan, "state": st})
            self.assertEqual(flags["dry"], flags["heat"], st)
            self.assertEqual(service.can_flags({**view, "state": st})["heat"], st in ("printing", "paused"), st)
        self.assertFalse(service.can_flags({**view, "state": "idle", "mode_id": "29999"})["dry"])   # unknown model


class Diagnostics(unittest.TestCase):
    def test_mask(self):
        text = ("token=%s mail someone@example.com at 198.51.100.22 and 198.51.100.22 then 10.0.0.9 cloud:848913 "
                "cn: ABCDEF1234567890 mac 00:11:22:33:44:55 C:\\Users\\Someone\\AppData firmware update on 10.1.1.1\n"
                "Firmware:  2.6.9.6"
                % jwt({"exp": 1}))
        out = diagnostics.mask(text)
        for secret in ("eyJ", "someone@", "198.51.100.22", "10.0.0.9", "10.1.1.1", "848913", "ABCDEF1234567890", "00:11:22", "Someone"):
            self.assertNotIn(secret, out)
        self.assertEqual(out.count("[ip-1]"), 2)
        self.assertIn("[ip-2]", out)
        self.assertIn("2.6.9.6", out)

    def test_mask_hides_tokens_inside_addresses(self):
        """Review r2 (Gemini): a raw info/report carries the upload URL's ?s= token and the camera's /live/ token,
        short or with - and _, which no rule matched."""
        out = diagnostics.mask('{"urls":{"fileUploadurl":"http://192.0.2.50:18910/gcode_upload?s=aBcD_1234-xYz",'
                               '"rtspUrl":"http://192.0.2.50:18088/live/StReAmTk"}} https://login/?code=Ab-9_x&state=qq')
        for secret in ("aBcD_1234-xYz", "StReAmTk", "Ab-9_x", "qq"):
            self.assertNotIn(secret, out)
        self.assertIn("gcode_upload?s=[hidden]", out)
        self.assertIn("/live/[hidden]", out)

    def test_lan_check_names_cloud_mode(self):
        def probe(ip):
            if ip == "192.0.2.5":
                kobra.check_lan_mode(ip, {"ctrlType": "cloud"})
            raise kobra.KobraError("no answer")
        rows = diagnostics.lan_check(lambda: [("192.0.2.5", "")], probe, ["192.0.2.9"])
        self.assertEqual([ip for ip, _ in rows], ["192.0.2.9", "192.0.2.5"])
        self.assertTrue(rows[1][1].startswith("[cloud mode]"))
        self.assertIn("no Anycubic printer answered", diagnostics.lan_check(lambda: [], probe)[0][1])

    def test_service_saves_a_masked_report(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        svc = service.Service(lambda m: None, lambda m: None, cert_dir=d, tls=lambda: None, camera_factory=FakeCamera,
                               relay_factory=FakeCamera, spoolman_factory=FakeSpoolman,
                               search=lambda: [("192.0.2.5", "")], probe=lambda ip: {"model": "Anycubic Kobra S1"})
        self.addCleanup(svc.close)
        with self.assertRaises(kobra.KobraError):   # no folder from OrcaSlicer
            svc.cmd_diagnostics()
        svc.diag_dir = os.path.join(d, diagnostics.FOLDER)
        svc.about = {"version": "9.9.9", "orca": "2.5.3"}
        svc.log_tail.add("kobracontrol: connected to 192.0.2.5 with token=secret123")
        out = svc.cmd_diagnostics()
        self.assertTrue(out["path"].startswith(svc.diag_dir) and os.path.isfile(out["path"]))
        self.assertIn("Kobra Control", out["text"])
        self.assertIn("LAN mode on, Anycubic Kobra S1", out["text"])
        self.assertNotIn("192.0.2.5", out["text"])
        self.assertNotIn("secret123", out["text"])
        opened = []
        svc.open_folder = opened.append
        svc.cmd_open_diagnostics()
        self.assertEqual(opened, [svc.diag_dir])


class ProbeOut(unittest.TestCase):
    def test_out_file_written_and_masked(self):
        import probe
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        path = os.path.join(d, "report.txt")

        def run(ip, slicer=None, out=print):
            out("certificate: found")
            raise probe.StepFailed("credentials: printer not reachable at %s" % ip)
        with mock.patch.object(probe, "run", run), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(probe.main(["192.0.2.77", "--out", path]), 1)
        with open(path, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("certificate: found", text)
        self.assertIn("FAILED credentials", text)
        self.assertNotIn("192.0.2.77", text)


class AgentPresetAddress(unittest.TestCase):
    """OrcaSlicer lists an agent's printer for Print and Send only when the preset has a print host (GUI_App::
    select_machine then makes it with an access code): an S1 preset with the kobracontrol agent and no address showed
    "No available printers"."""

    def setUp(self):
        import test_plugin   # installs the fake orca module
        self.plugin, self.orca = test_plugin.plugin, test_plugin.orca
        self.plugin._agent_host_done.clear()
        self.values = {"printer_agent": "kobracontrol", "print_host": ""}
        preset = types.SimpleNamespace(name="Anycubic Kobra S1 0.4 nozzle", config_value=lambda k: self.values.get(k, ""))
        bundle = types.SimpleNamespace(current_printer_preset=lambda: preset, full_config_value=lambda k: "")
        self.written = []
        tx = types.SimpleNamespace(target_name=preset.name, set=lambda k, v: self.written.append((k, v)), commit=lambda: None)
        for name, value in (("preset_bundle", lambda: bundle),
                            ("preset", types.SimpleNamespace(printer=types.SimpleNamespace(begin_update=lambda n: tx)))):
            patcher = mock.patch.object(self.orca.host, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_cloud_printer_address_filled_once(self):
        plan = self.plugin.agent_host_plan("cloud:848000")
        self.assertEqual(plan, ("Anycubic Kobra S1 0.4 nozzle", "cloud:848000"))
        self.plugin.apply_agent_host(plan)
        self.assertEqual(self.written, [("print_host", "cloud:848000")])
        self.assertIsNone(self.plugin.agent_host_plan("cloud:848000"))   # once per preset per session

    def test_left_alone(self):
        self.assertIsNone(self.plugin.agent_host_plan(""))
        self.values["print_host"] = "192.0.2.5"
        self.assertIsNone(self.plugin.agent_host_plan("cloud:848000"))
        self.values.update(print_host="", printer_agent="moonraker")
        self.assertIsNone(self.plugin.agent_host_plan("cloud:848000"))

    def test_cloud_address_round_trip(self):
        self.assertEqual(self.plugin.host_of("cloud:848000"), "cloud:848000")
        self.assertEqual(self.plugin.host_of("http://192.0.2.5:18910/x"), "192.0.2.5")
        self.assertEqual(self.plugin.dev_id_from_address("cloud:848000", ""), "cloud:848000")


if __name__ == "__main__":
    unittest.main()
