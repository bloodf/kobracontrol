"""Findings of an outside review (kobracontrol 4, 5, 7, 8 and 9), each as the test that shows it.
Run: python3 -m unittest tests/test_xrev_agy.py -v"""

import os
import sys
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import test_plugin  # noqa: E402  (installs the fake orca module first)
from test_service import Base, wait  # noqa: E402
import cloud  # noqa: E402
import plugin  # noqa: E402
import service  # noqa: E402

orca = test_plugin.orca


class Leases(unittest.TestCase):
    """4: the tab and the page in OrcaSlicer's Device tab each hold their own lease; one hidden lets go of its own only."""

    def svc(self):
        svc = service.Service(lambda m: None, lambda m: None)
        self.addCleanup(svc.close)
        svc.stop_cameras = mock.Mock()
        return svc

    def test_a_hidden_page_leaves_the_other_pages_lease_and_camera(self):
        svc = self.svc()
        svc.touch(camera=True, mse=True, page="tab")
        svc.touch(camera=False, hidden=True, page="device")   # the Device tab, behind another tab
        time.sleep(0.05)
        self.assertGreater(svc.lease_until, time.monotonic())
        self.assertTrue(svc.camera_on)
        svc.stop_cameras.assert_not_called()

    def test_the_last_page_to_let_go_stops_everything(self):
        svc = self.svc()
        svc.touch(camera=True, page="tab")
        svc.touch(camera=True, page="device")
        svc.touch(camera=False, page="tab")
        self.assertTrue(svc.camera_on)        # the Device tab still watches
        svc.touch(camera=False, hidden=True, page="device")
        self.assertEqual((svc.lease_until > time.monotonic(), svc.camera_on), (True, False))   # the tab still leases
        wait(lambda: svc.stop_cameras.called)

    def test_web_browsers_each_hold_their_own_lease(self):
        """KBR-003: two web access browsers, one watching the camera and one not, never turn it off for each other;
        a browser that went away is dropped once its lease ran out."""
        svc = self.svc()
        for _ in range(3):
            svc.touch(camera=True, mse=True, page="web:a")
            svc.touch(camera=False, mse=False, page="web:b")
            self.assertEqual((svc.camera_on, svc.camera_mse), (True, True))
        time.sleep(0.05)
        svc.stop_cameras.assert_not_called()
        svc.touch(hidden=True, page="web:b")
        self.assertTrue(svc.lease_until > time.monotonic())   # a still leases
        svc._leases["web:old"] = [time.monotonic() - 1, True, False]
        svc.touch(page="web:a")
        self.assertEqual(sorted(svc._leases), ["web:a"])   # expired web leases pruned; tab/device keys are kept

    def test_one_page_works_as_before(self):
        svc = self.svc()
        svc.touch(camera=True, mse=True)
        self.assertEqual((svc.camera_on, svc.camera_mse), (True, True))
        svc.touch(hidden=True)
        self.assertEqual(svc.lease_until, 0.0)


class CloudFiles(unittest.TestCase):
    """5: the uploaded file's cloud id survives an MQTT reconnect (a new CloudPrinter)."""

    def test_reconnect_keeps_the_uploaded_files(self):
        conn = mock.Mock()
        conn.cloud_files = {}
        p1 = cloud.CloudPrinter(conn, None)
        p1._files["part.gcode"] = 999
        p2 = cloud.CloudPrinter(conn, None)
        self.assertEqual(p2._files.get("part.gcode"), 999)


class DeviceTabKey(Base):
    """7: the page in OrcaSlicer's Device tab never gets the bridge key; the tab still does."""

    def test_the_key_is_left_out_for_the_device_tab(self):
        plugin._storage_dir, plugin._store = self.tmp, None
        plugin.get_store().update({"bridge_enabled": True})
        page = plugin.KobraControlPage()
        self.assertTrue(page._config_message()["bridge"]["key"])
        self.assertEqual(page._config_message(browser=True)["bridge"]["key"], "")


class NotANumber(Base):
    """8: "nan" is no fan speed, drying temperature or time (it clamped to the maximum)."""

    def test_nan_is_refused(self):
        for cmd, args in (("set_fan", {"pct": "nan"}), ("set_temp", {"nozzle": "nan"}), ("set_temp", {"bed": "inf"}),
                          ("dry_start", {"aces": [0], "temp": "nan", "minutes": 60}),
                          ("dry_start", {"aces": [0], "temp": 50, "minutes": "nan"})):
            reply = self.run_cmd(cmd, **args)
            self.assertIn("not a number", reply.get("error", ""), (cmd, args, reply))
        time.sleep(0.2)
        self.assertEqual((self.sent("fan", "setSpeed"), self.sent("multiColorBox", "setDry")), ([], []))


class SetupAcrossWindows(unittest.TestCase):
    """6: a second OrcaSlicer window prints through the first window's bridge (only one binds the port): the print
    setup choice made in the second is found by the first, through the storage folder both share."""

    def setUp(self):
        import tempfile
        test_plugin.isolate(self)
        self.addCleanup(plugin._setups.clear)
        plugin._storage_dir, plugin._store = tempfile.mkdtemp(), None

    def test_a_choice_kept_in_another_process_is_taken_once(self):
        remembered = []
        with mock.patch.object(plugin, "remember_choice", lambda *a: remembered.append(a)):
            key = plugin.keep_setup({"host": "192.0.2.10", "trays": [4, -1], "filaments": [{"colour": "#FF0000", "type": "PLA"}],
                                     "task": {"auto_leveling": True}, "auto_feed": None, "name": "cube",
                                     "remember": lambda: None, "remember_args": ["192.0.2.10", True, {"timelapse": False}],
                                     "weights": {0: 3.5}})
            plugin._setups.clear()   # the other window's process: nothing in memory
            setup = plugin.take_setup({"id": key})
            self.assertEqual((setup["host"], setup["trays"], setup["weights"]), ("192.0.2.10", [4, -1], {0: 3.5}))
            setup["remember"]()
            self.assertEqual(remembered, [("192.0.2.10", True, {"timelapse": False})])
            self.assertIsNone(plugin.take_setup({"id": key}))   # once

    def test_old_or_odd_markers_find_nothing(self):
        key = plugin.keep_setup({"host": "h", "trays": [], "filaments": [], "task": {}, "auto_feed": None, "name": "n",
                                 "remember": lambda: None, "weights": {}})
        plugin._setups.clear()
        folder = os.path.join(plugin._storage_dir, plugin.SETUPS_DIR)
        path = os.path.join(folder, key + ".json")
        later = time.time() + plugin.SETUP_TTL + 5
        with mock.patch.object(plugin.time, "time", lambda: later):
            self.assertIsNone(plugin.take_setup({"id": key}))
        self.assertFalse(os.path.exists(path))   # an old one is removed
        for odd in ("../settings", "a/b", "", "x" * 200, None, 5):
            self.assertIsNone(plugin.take_setup({"id": odd}), odd)


class KeyFile(unittest.TestCase):
    """2: a key file saved with a BOM (an editor) or with junk in it is not a transient read error: the BOM is
    dropped and the key kept; junk gets a new key, instead of an upload bridge that refuses every request for good."""

    def test_bom_and_junk(self):
        import tempfile
        import bridge
        folder = tempfile.mkdtemp()
        key = bridge.new_key()
        with open(os.path.join(folder, bridge.KEY_FILE), "wb") as f:
            f.write(b"\xef\xbb\xbf" + key.encode("ascii") + b"\r\n")
        self.assertEqual(bridge.read_key(folder, missing=None), key)
        self.assertEqual(bridge.key_for(folder), key)
        for junk in (b"\xff\xfe\x00k", b"not a key", b""):
            with open(os.path.join(folder, bridge.KEY_FILE), "wb") as f:
                f.write(junk)
            self.assertIsNone(bridge.read_key(folder, missing=None), junk)
            new = bridge.key_for(folder)
            self.assertRegex(new, r"^[\w-]{20,}$")
            self.assertEqual(bridge.read_key(folder), new)

    def test_a_transient_read_error_keeps_the_file(self):
        import tempfile
        import bridge
        folder = tempfile.mkdtemp()
        key = bridge.key_for(folder)
        with mock.patch("builtins.open", side_effect=PermissionError("busy")):
            self.assertEqual(bridge.key_for(folder), "")
        self.assertEqual(bridge.read_key(folder), key)


class SettingsTwoWindows(unittest.TestCase):
    """3: two windows saving settings at once (fixed in 0.23.8, kept as a test)."""

    def test_concurrent_saves(self):
        import tempfile
        import threading
        import settings
        path = os.path.join(tempfile.mkdtemp(), "settings.json")
        errors = []

        def run():
            store = settings.Store(path)
            for n in range(200):
                try:
                    store.update({"bridge_port": 8000 + (n % 100)})
                except Exception as e:
                    errors.append(e)
        threads = [threading.Thread(target=run) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])


class CloudPrinterId(unittest.TestCase):
    """9: "cloud:abc" is no cloud printer: its id is a number."""

    def test_only_digits(self):
        self.assertEqual(cloud.printer_id("cloud:123"), "123")
        for host in ("cloud:abc", "cloud:", "cloud:12a", "cloud:-1", "192.0.2.10", None):
            self.assertEqual(cloud.printer_id(host), "", host)
        self.assertEqual(plugin.host_of("cloud:abc"), "cloud:abc")   # kept as written; it just names no printer


if __name__ == "__main__":
    unittest.main()
