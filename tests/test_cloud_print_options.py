"""Anycubic Cloud prints carry the print window's options as LAN prints do (owner request 2026-12-11), limited to the
ones GET /v2/device/getPrintOption lists for the printer's model, as Anycubic Slicer Next 2.0.0.7 does (GitHub #235);
nothing before that answer or for a model it leaves out. A job that has not reached printing yet is not pausable
(review r6 #6). Fakes only: FakeApi, no broker, no printer.
Run: python3 -m unittest tests/test_cloud_print_options.py -v"""

import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import cloud  # noqa: E402
import diagnostics  # noqa: E402
import files  # noqa: E402
import jobs  # noqa: E402
import kobra  # noqa: E402
import service  # noqa: E402
from test_cloud import ACCESS, FakeApi  # noqa: E402

ALL_ON = {"auto_leveling": True, "vibration_compensation": True, "flow_calibration": True, "timelapse": True}
VERIFIED = {"ai_detect": 0, "camera_timelapse": 0}   # Bob-41's live-verified order and hass-anycubic_cloud's
ALL_OPTIONS = frozenset(cloud.CLOUD_PRINT_OPTIONS)
FEATURES = tuple(cloud.CLOUD_PRINT_OPTIONS.values())


def option_list(*models):
    """A getPrintOption answer: (machine_type, [option names]) per model, as Slicer Next 2.0.0.7 reads it."""
    return {"code": 1, "msg": "ok", "data": [
        {"machine_type": model, "name": "Kobra", "option": [{"function_name": n, "function_des": "", "name": n} for n in names]}
        for model, names in models]}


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
        # the model's listed options go as 0/1, as RemoteManger::SendRemotePrint sends them; the others not at all
        self.account.start_print(52074, 5, task=self.lan_task(ALL_ON), supported=ALL_OPTIONS)
        self.account.start_print(52074, 5, task=self.lan_task({}), supported=ALL_OPTIONS)
        self.account.start_print(52074, 5, task=self.lan_task(ALL_ON), supported=frozenset({"auto_leveling"}))
        self.assertEqual([o["data"]["task_settings"] for o in self.orders], [
            {"ai_detect": 0, "camera_timelapse": 1, "auto_leveling": 1, "vibration_compensation": 1, "flow_calibration": 1},
            {"ai_detect": 0, "camera_timelapse": 0, "auto_leveling": 0, "vibration_compensation": 0, "flow_calibration": 0},
            {"ai_detect": 0, "camera_timelapse": 0, "auto_leveling": 1}])

    def test_no_listed_options_send_the_verified_order(self):
        # before the answer, or for a model it leaves out (CloudConnection.cloud_options: frozenset()): nothing extra
        self.account.start_print(52074, 5, task=self.lan_task(ALL_ON), supported=frozenset())
        self.assertEqual(self.orders[0]["data"]["task_settings"], VERIFIED)

    def test_task_settings_without_supported(self):
        self.assertEqual(cloud.task_settings(), VERIFIED)
        self.assertEqual(cloud.task_settings({}), VERIFIED)
        self.assertEqual(cloud.task_settings(self.lan_task({})), VERIFIED)
        self.assertEqual(cloud.task_settings(self.lan_task({"flow_calibration": True})), {**VERIFIED, "flow_calibration": 1})
        self.assertEqual(list(cloud.task_settings(self.lan_task({}), ALL_OPTIONS).values()), [0] * 5)   # ints, never bools

    def test_options_off_send_the_verified_order_unchanged(self):
        self.account.start_print(52074, 5, task=self.lan_task({}))
        self.account.start_print(52074, 6)
        self.assertEqual([o["data"]["task_settings"] for o in self.orders], [VERIFIED, VERIFIED])

    def test_unverified_options_refused_fall_back_to_the_verified_order(self):
        # no reference sends leveling, vibration or flow over the cloud: if Anycubic refuses them, the print still goes
        self.api.send_order = lambda b: self.orders.append(b) or (
            {"code": 0, "msg": "params error"} if "flow_calibration" in b["data"]["task_settings"] else {"code": 1})
        self.account.start_print(52074, 5, task=self.lan_task(ALL_ON), supported=ALL_OPTIONS)
        self.assertEqual([o["data"]["task_settings"] for o in self.orders][1], {"ai_detect": 0, "camera_timelapse": 1})
        self.assertEqual(len(self.orders), 2)

    def test_listed_options_refused_fall_back_to_the_verified_order(self):
        # listed but turned off: still sent as 0, and still dropped if Anycubic refuses the order with them
        self.api.send_order = lambda b: self.orders.append(b) or (
            {"code": 0, "msg": "params error"} if "auto_leveling" in b["data"]["task_settings"] else {"code": 1})
        self.account.start_print(52074, 5, task=self.lan_task({}), supported=ALL_OPTIONS)
        self.assertEqual([o["data"]["task_settings"] for o in self.orders], [
            {**VERIFIED, "auto_leveling": 0, "vibration_compensation": 0, "flow_calibration": 0}, VERIFIED])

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
        task = self.lan_task({"timelapse": True, "auto_leveling": True, "flow_calibration": True})
        data = cloud.local_print_data("a.gcode", 1, task, frozenset({"camera_timelapse", "auto_leveling", "vibration_compensation"}))
        self.assertEqual(data["task_settings"], {"ai_detect": 0, "camera_timelapse": 1, "auto_leveling": 1, "vibration_compensation": 0})
        self.assertEqual(cloud.local_print_data("a.gcode", 1, task, frozenset())["task_settings"], VERIFIED)

    def test_gated_options_never_ride_along(self):
        # drying stays behind cloud.DRYING_ENABLED (and print settings behind PRINT_SETTINGS_ENABLED): the print
        # window's dry_mode / drying_settings are not forwarded
        lan = {**self.lan_task(ALL_ON), "dry_mode": 1, "drying_settings": {"status": 1, "target_temp": 55}}
        for supported in (None, ALL_OPTIONS | {"dry_mode", "drying_settings", "ai_detect"}):
            self.account.start_print(52074, 5, task=lan, supported=supported)
            sent = self.orders[-1]["data"]["task_settings"]
            self.assertNotIn("dry_mode", sent)
            self.assertNotIn("drying_settings", sent)
            self.assertEqual(sent["ai_detect"], 0)
            self.assertEqual(self.orders[-1]["settings"], None)

    def test_the_cloud_printer_passes_the_print_window_options(self):
        calls = []

        class Account:
            identity = self.account.identity

            def start_print(self, *a, **k):
                calls.append((a, k))

        supported = frozenset({"camera_timelapse"})
        conn = type("Conn", (), {"account": Account(), "printer_id": 52074, "cloud_files": {"a.gcode": 5},
                                 "cloud_uploads": {}, "poll_now": lambda self: None, "cloud_options": supported})()
        printer = cloud.CloudPrinter(conn, None)
        payload = {**kobra.print_file_payload("a.gcode", 4, [], ALL_ON), kobra.LISTED: True}
        ref = cloud.CloudFile(conn.account.identity, conn.printer_id, "a.gcode", 5, 4)
        printer.start_print(payload, cloud_file=ref)
        printer.start_print(payload, place=next(iter(cloud.PLACES)))
        self.assertEqual([k.get("task") for _, k in calls], [payload["task_settings"]] * 2)
        self.assertEqual([k.get("supported") for _, k in calls], [supported] * 2)
        self.assertEqual(calls[1][0][3]["task_settings"], {"ai_detect": 0, "camera_timelapse": 1})   # local_print_data


class PrintOptionList(unittest.TestCase):
    """GET /v2/device/getPrintOption (Anycubic Slicer Next 2.0.0.7 CloudClient::PrintOptions)."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.api, self.now = FakeApi(), [1000.0]
        self.account = cloud.Account(os.path.join(self.dir, "cloud.json"), http=self.api, sleep=lambda s: None,
                                     clock=lambda: self.now[0])
        self.account.sign_in(ACCESS)

    def asks(self):
        return [c for c in self.api.calls if c["path"] == cloud.PRINT_OPTIONS_PATH]

    def test_the_answer_by_model(self):
        answer = option_list((20025, ["auto_leveling", "camera_timelapse", "ai_detect", "dry_mode", "flow_calibration"]),
                             ("20021", ["vibration_compensation"]), (20030, []))
        answer["data"] += [None, "x", {"machine_type": None, "option": [{"name": "auto_leveling"}]},
                           {"machine_type": "abc", "option": [{"name": "auto_leveling"}]}, {"machine_type": 20040},
                           {"machine_type": 20050, "option": [None, {"name": 7}, {"name": "auto_leveling"}, "auto_leveling"]}]
        self.api.answers[cloud.PRINT_OPTIONS_PATH] = answer
        self.assertEqual(self.account.print_options(), {
            "20025": frozenset({"auto_leveling", "camera_timelapse", "flow_calibration"}),
            "20021": frozenset({"vibration_compensation"}), "20030": frozenset(), "20040": frozenset(),
            "20050": frozenset({"auto_leveling"})})
        call = self.asks()[0]
        self.assertEqual((call["method"], call["body"]), ("GET", None))
        self.assertTrue(call["headers"]["XX-Token"])   # signed, as every workbench call

    def test_odd_answers_list_nothing(self):
        for data in (None, {}, "x", 3):
            self.account._options = None
            self.api.answers[cloud.PRINT_OPTIONS_PATH] = {"code": 1, "data": data}
            self.assertEqual(self.account.print_options(), {})

    def test_kept_per_sign_in_for_an_hour(self):
        self.api.answers[cloud.PRINT_OPTIONS_PATH] = option_list((20025, ["auto_leveling"]))
        self.account.print_options()
        self.now[0] += cloud.PRINT_OPTIONS_TTL - 1
        self.account.print_options()
        self.assertEqual(len(self.asks()), 1)
        self.now[0] += 2
        self.account.print_options()
        self.assertEqual(len(self.asks()), 2)
        self.account.sign_out()
        self.account.sign_in(ACCESS)
        self.api.answers[cloud.PRINT_OPTIONS_PATH] = option_list((20025, ["flow_calibration"]))
        self.assertEqual(self.account.print_options(), {"20025": frozenset({"flow_calibration"})})
        self.assertEqual(len(self.asks()), 3)

    def test_another_account_asks_again(self):
        self.api.answers[cloud.PRINT_OPTIONS_PATH] = option_list((20025, ["auto_leveling"]))
        self.account.print_options()
        self.account.sign_in(jwt_for("other@example.com"))   # another account: a new identity
        self.account.print_options()
        self.assertEqual(len(self.asks()), 2)

    def test_a_failure_is_not_kept(self):
        self.api.answers[cloud.PRINT_OPTIONS_PATH] = {"code": 0, "msg": "busy"}
        with self.assertRaises(cloud.CloudError):
            self.account.print_options()
        self.api.answers[cloud.PRINT_OPTIONS_PATH] = option_list((20025, ["auto_leveling"]))
        self.assertEqual(self.account.print_options(), {"20025": frozenset({"auto_leveling"})})
        self.assertEqual(len(self.asks()), 2)

    def test_signed_out_asks_nothing(self):
        self.account.sign_out()
        with self.assertRaises(cloud.CloudError):
            self.account.print_options()
        self.assertEqual(self.asks(), [])


def jwt_for(email):
    import test_cloud
    return test_cloud.jwt({"email": email, "exp": 4102444800})


class FakeState:
    def __init__(self, mode_id="20025"):
        self.mode_id = mode_id

    def view(self):
        return {"mode_id": self.mode_id, "features": {"auto_leveling_support": True, "x_support": True}}


class ConnectionOptions(unittest.TestCase):
    """CloudConnection: the options for its model, their features, a retry after a failure, Save diagnostics."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.api, self.logs = FakeApi(), []
        self.account = cloud.Account(os.path.join(self.dir, "cloud.json"), http=self.api, sleep=lambda s: None)
        self.account.sign_in(ACCESS)
        self.conn = cloud.CloudConnection("cloud:52074", self.account, self.logs.append, tls=lambda: None)
        self.conn.state = FakeState()
        self.conn.raw_reports = diagnostics.RawReports()
        self.conn.raw_reports.enabled = True

    def asks(self):
        return [c for c in self.api.calls if c["path"] == cloud.PRINT_OPTIONS_PATH]

    def test_before_the_answer_every_option_is_off(self):
        features = self.conn.view()["features"]
        self.assertEqual({f: features[f] for f in FEATURES}, dict.fromkeys(FEATURES, False))   # even one MQTT said on
        self.assertTrue(features["x_support"])
        self.assertEqual(self.conn.cloud_options, frozenset())

    def test_the_model_listed(self):
        self.api.answers[cloud.PRINT_OPTIONS_PATH] = option_list((20025, ["auto_leveling", "camera_timelapse"]))
        self.assertIsNone(self.conn._poll_options())
        self.assertEqual(self.conn.cloud_options, frozenset({"auto_leveling", "camera_timelapse"}))
        features = self.conn.view()["features"]
        self.assertEqual({f: features[f] for f in FEATURES}, {"auto_leveling_support": True, "vibration_compensation_support": False,
                                                              "flow_calibration_support": False, "camera_timelapse_support": True})
        self.assertIn('printOptions/cloud {"machine_type":20025,"listed":true,"options":["auto_leveling","camera_timelapse"]}',
                      self.conn.raw_reports.lines()[-1])
        self.conn._poll_options()
        self.assertEqual(len(self.asks()), 1)   # read once per session

    def test_a_model_left_out_has_none(self):
        self.api.answers[cloud.PRINT_OPTIONS_PATH] = option_list((20021, ["auto_leveling"]))
        self.conn._poll_options()
        self.assertEqual(self.conn._cloud_options, frozenset())
        self.assertEqual({f: self.conn.view()["features"][f] for f in FEATURES}, dict.fromkeys(FEATURES, False))
        self.assertIn('"listed":false', self.conn.raw_reports.lines()[-1])

    def test_a_failure_is_tried_again_later_and_logged_once(self):
        self.api.answers[cloud.PRINT_OPTIONS_PATH] = {"code": 0, "msg": "busy"}
        self.conn._poll_options()
        self.conn._poll_options()   # within PRINT_OPTIONS_RETRY: not asked again
        self.assertEqual(len(self.asks()), 1)
        self.assertIsNone(self.conn._cloud_options)
        self.conn._options_at = 0.0
        self.conn._poll_options()
        self.assertEqual(len(self.asks()), 2)
        self.assertEqual(len([m for m in self.logs if "print options not read" in m]), 1)
        self.assertIn('"error"', self.conn.raw_reports.lines()[-1])
        self.api.answers[cloud.PRINT_OPTIONS_PATH] = option_list((20025, ["flow_calibration"]))
        self.conn._options_at = 0.0
        self.conn._poll_options()
        self.assertEqual(self.conn.cloud_options, frozenset({"flow_calibration"}))
        self.assertTrue(self.conn.view()["features"]["flow_calibration_support"])

    def test_a_signed_out_account_ends_the_session(self):
        ended = []
        self.conn._auth_failed = lambda e: ended.append(e.code) or True
        self.account.sign_out()
        self.assertIs(self.conn._poll_options(), False)
        self.assertEqual(ended, ["signed_out"])


class OptionGates(unittest.TestCase):
    """What the bridge's jobs and the Files tab let through, by transport (the print setup window's:
    test_edges_plugin test_cloud_print_setup_offers_the_listed_options)."""

    ON = {"auto_leveling_support": True, "vibration_compensation_support": True, "flow_calibration_support": True,
          "camera_timelapse_support": True}

    def test_supported_task(self):
        cloud_view = {"transport": "cloud", "features": {"auto_leveling_support": True, "camera_timelapse_support": False}}
        self.assertEqual(jobs.supported_task(cloud_view, ALL_ON), {**ALL_ON, "vibration_compensation": False,
                                                                   "flow_calibration": False, "timelapse": False})
        self.assertEqual(jobs.supported_task({"transport": "cloud"}, ALL_ON), dict.fromkeys(ALL_ON, False))
        self.assertEqual(jobs.supported_task({"transport": "rinkhals", "features": self.ON}, ALL_ON), dict.fromkeys(ALL_ON, False))
        self.assertEqual(jobs.supported_task({}, ALL_ON), ALL_ON)   # LAN, features not reported yet: the user's choice
        self.assertEqual(jobs.supported_task({"features": {"flow_calibration_support": False}}, ALL_ON),
                         {**ALL_ON, "flow_calibration": False})

    def test_file_print_over_the_cloud(self):
        sent = []

        class Printer(cloud.CloudPrinter):
            def __init__(self):
                pass
            uploaded = lambda self, *a: False   # noqa: E731
            list_files = lambda self, **k: [{"filename": "a.gcode", "size": 4, "timestamp": 1}]   # noqa: E731
            start_print = lambda self, payload, **k: sent.append(payload["task_settings"])   # noqa: E731

        class Host(files.FilesMixin):
            features = {}
            _require_idle = lambda self: None   # noqa: E731
            _printer = lambda self: Printer()   # noqa: E731
            _view = lambda self: {"slots": [], "mode": "single", "features": self.features}   # noqa: E731

        host = Host()
        for features in ({}, {"auto_leveling_support": True, "camera_timelapse_support": True}, self.ON):
            host.features = features
            host.cmd_file_print("a.gcode", place="printer", **ALL_ON)
        got = [(t["auto_leveling"], t["vibration_compensation"], t["flow_calibration"], t["timelapse"]["status"]) for t in sent]
        self.assertEqual(got, [(0, 0, 0, 0), (1, 0, 0, 1), (1, 1, 1, 1)])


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
