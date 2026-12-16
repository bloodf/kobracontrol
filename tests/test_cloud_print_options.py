"""Anycubic Cloud prints carry the print window's options as LAN prints do (owner request 2026-12-11) except
auto-leveling and vibration compensation, unverified over the cloud (owner, 2026-12-13, KBR-008), and a job
that has not reached printing yet is not pausable (review r6 #6). Fakes only: FakeApi, no broker, no printer.
Run: python3 -m unittest tests/test_cloud_print_options.py -v"""

import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import cloud  # noqa: E402
import kobra  # noqa: E402
import service  # noqa: E402
from test_cloud import ACCESS, FakeApi  # noqa: E402

ALL_ON = {"auto_leveling": True, "vibration_compensation": True, "flow_calibration": True, "timelapse": True}
VERIFIED = {"ai_detect": 0, "camera_timelapse": 0}   # Bob-41's live-verified order and hass-anycubic_cloud's


class CloudPrintOptions(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.api = FakeApi()
        self.account = cloud.Account(os.path.join(self.dir, "cloud.json"), http=self.api, sleep=lambda s: None)
        self.account.sign_in(ACCESS)
        self.orders = []
        self.api.send_order = lambda b: self.orders.append(b) or {"code": 1}

    def lan_task(self, task):
        return kobra.print_file_payload("a.gcode", 4, [], task)["task_settings"]

    def test_the_chosen_options_go_with_the_cloud_order(self):
        # leveling and vibration compensation never: unverified over the cloud (KBR-008)
        self.account.start_print(52074, 5, task=self.lan_task(ALL_ON))
        self.assertEqual(self.orders[0]["data"]["task_settings"], {"ai_detect": 0, "camera_timelapse": 1, "flow_calibration": 1})

    def test_options_off_send_the_verified_order_unchanged(self):
        self.account.start_print(52074, 5, task=self.lan_task({}))
        self.account.start_print(52074, 6)
        self.assertEqual([o["data"]["task_settings"] for o in self.orders], [VERIFIED, VERIFIED])

    def test_unverified_options_refused_fall_back_to_the_verified_order(self):
        # no reference sends leveling, vibration or flow over the cloud: if Anycubic refuses them, the print still goes
        self.api.send_order = lambda b: self.orders.append(b) or (
            {"code": 0, "msg": "params error"} if "flow_calibration" in b["data"]["task_settings"] else {"code": 1})
        self.account.start_print(52074, 5, task=self.lan_task(ALL_ON))
        self.assertEqual([o["data"]["task_settings"] for o in self.orders][1], {"ai_detect": 0, "camera_timelapse": 1})
        self.assertEqual(len(self.orders), 2)

    def test_a_timeout_never_sends_the_print_again(self):
        # the order may have gone through before the answer was lost: a second one could start a second print
        def timeout(b):
            self.orders.append(b)
            raise cloud.CloudError("Anycubic Cloud not reachable (timed out)", code="unreachable")
        self.api.send_order = timeout
        with self.assertRaises(cloud.CloudError):
            self.account.start_print(52074, 5, task=self.lan_task(ALL_ON))
        self.assertEqual(len(self.orders), 1)

    def test_the_fallback_keeps_every_no_file_retry(self):
        answers = [{"code": 0, "msg": "params error"}] + [{"code": 0, "msg": "No file found"}] * (cloud.NO_FILE_TRIES - 1) \
            + [{"code": 1}]
        self.api.send_order = lambda b: self.orders.append(b) or answers[len(self.orders) - 1]
        self.account.start_print(52074, 5, task=self.lan_task(ALL_ON))
        self.assertEqual(len(self.orders), cloud.NO_FILE_TRIES + 1)

    def test_a_file_on_the_printer_gets_them_too(self):
        data = cloud.local_print_data("a.gcode", 1, self.lan_task({"timelapse": True, "auto_leveling": True, "flow_calibration": True}))
        self.assertEqual(data["task_settings"], {"ai_detect": 0, "camera_timelapse": 1, "flow_calibration": 1})

    def test_gated_options_never_ride_along(self):
        # drying stays behind cloud.DRYING_ENABLED (and print settings behind PRINT_SETTINGS_ENABLED): the print
        # window's dry_mode / drying_settings are not forwarded
        lan = {**self.lan_task(ALL_ON), "dry_mode": 1, "drying_settings": {"status": 1, "target_temp": 55}}
        self.account.start_print(52074, 5, task=lan)
        sent = self.orders[0]["data"]["task_settings"]
        self.assertNotIn("dry_mode", sent)
        self.assertNotIn("drying_settings", sent)
        self.assertEqual(self.orders[0]["settings"], None)

    def test_the_cloud_printer_passes_the_print_window_options(self):
        calls = []

        class Account:
            identity = self.account.identity

            def start_print(self, *a, **k):
                calls.append((a, k))

        conn = type("Conn", (), {"account": Account(), "printer_id": 52074, "cloud_files": {"a.gcode": 5},
                                 "cloud_uploads": {}, "poll_now": lambda self: None})()
        printer = cloud.CloudPrinter(conn, None)
        payload = {**kobra.print_file_payload("a.gcode", 4, [], ALL_ON), kobra.LISTED: True}
        ref = cloud.CloudFile(conn.account.identity, conn.printer_id, "a.gcode", 5, 4)
        printer.start_print(payload, cloud_file=ref)
        printer.start_print(payload, place=next(iter(cloud.PLACES)))
        self.assertEqual([k.get("task") for _, k in calls], [payload["task_settings"]] * 2)


class NotYetPrinting(unittest.TestCase):
    def test_a_job_before_printing_is_busy_and_not_pausable(self):
        # print_status 4-7: a job that has not ended but is not printing (Bob-41 ACTIVE): Stop yes, Pause no
        state = kobra.State()
        state.connected = True
        entry = {"name": "K", "device_status": 1, "is_printing": 2}
        state.apply("info/report", cloud.info_report(entry, {"id": 9, "print_status": 5, "pause": 0}))
        view = {**state.view(), "transport": "cloud", "mode_id": "20025"}
        can = service.can_flags(view)
        self.assertFalse(can["pause"])
        self.assertTrue(can["stop"])

    def test_a_printing_job_is_pausable(self):
        state = kobra.State()
        state.connected = True
        state.apply("info/report", cloud.info_report({"name": "K", "device_status": 1},
                                                     {"id": 9, "print_status": 1, "pause": 0}))
        self.assertTrue(service.can_flags({**state.view(), "transport": "cloud", "mode_id": "20025"})["pause"])


if __name__ == "__main__":
    unittest.main()
