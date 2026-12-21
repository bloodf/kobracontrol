"""A Kobra X with an external ACE Pro over Anycubic Cloud: the spool holder and the ACE from GET /v5/printer/home and
from the printer's own answer to order 1206. FakeApi is the cloud, FakeKobra the broker; nothing here reaches Anycubic.

The endpoint, the order and the topic are Anycubic Slicer Next's (its Workbench library); no capture of a Kobra X with an
ACE Pro over the cloud exists yet, so the boxes below have the LAN's shape (tests/kobra_captures.py). Ids are made up.
Run: python3 -m unittest tests/test_cloud_box.py -v"""

import copy
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import ace  # noqa: E402
import cloud  # noqa: E402
import cloudlink  # noqa: E402
import diagnostics  # noqa: E402
import kobra  # noqa: E402
import service  # noqa: E402
from fake_kobra import FakeKobra  # noqa: E402
from test_cloud import ACCESS, PRINTER, FakeApi  # noqa: E402
from test_service import wait  # noqa: E402

HOME, INFO = "/v5/printer/home?printer_id=52074", "/v2/printer/info?id=52074"
KOBRA_X = {**PRINTER, "name": "Workshop X", "machine_type": 20030, "is_printing": 0}


def slot(i, kind="PLA", **fields):
    return {"index": i, "type": kind, "color": [10 * i, 20, 30], "status": 5, "consumables_percent": 0, "weight": 0, **fields}


# With an ACE connected the head's fourth inlet carries it: that slot is a placeholder, not a spool
HOLDER = {"id": "-1", "loaded_slot": -1, "slots": [slot(0), slot(1), slot(2), slot(3, status=0)]}
ACE_PRO = {"id": "0", "model_id": 40001, "loaded_slot": -1, "slots": [slot(i, "PETG") for i in range(4)]}


def home(*boxes, **fields):
    return {"code": 1, "data": {"printer": {"id": 52074, "material_shelves": {
        "multi_color_box": list(boxes), "head_tools_model": 1}, **fields}}}


def live(*boxes, **fields):
    return {"type": "multiColorBox", "action": "getInfo", "state": "success", "code": 200,
            "data": {"head_tools_model": 1, "multi_color_box": list(boxes)}, **fields}


class BoxReport(unittest.TestCase):
    def test_material_shelves_come_first_and_ids_become_numbers(self):
        info = {**home(HOLDER, ACE_PRO)["data"]["printer"], "multi_color_box": [{"id": 3}], "head_tools_model": 0}
        before = copy.deepcopy(info)
        report = cloud.box_report(info)
        self.assertEqual({k: v for k, v in report.items() if k != "data"},
                         {"type": "multiColorBox", "action": "getInfo", "state": "success", "code": 200})
        self.assertEqual([b["id"] for b in report["data"]["multi_color_box"]], [-1, 0])
        self.assertEqual(report["data"]["head_tools_model"], 1)
        self.assertNotIn("weight", report["data"]["multi_color_box"][1]["slots"][0])
        self.assertEqual(info, before, "the answer itself is left as it came")

    def test_falls_back_to_the_top_level_boxes(self):
        for shelves in (None, "nope", {}, {"multi_color_box": None}, {"multi_color_box": [{"id": "x"}, "junk"]}):
            report = cloud.box_report({"material_shelves": shelves, "multi_color_box": {"id": "0"}, "head_tools_model": 2})
            self.assertEqual(report["data"], {"multi_color_box": [{"id": 0}], "head_tools_model": 2}, shelves)
        self.assertIsNone(cloud.box_report({"material_shelves": {"multi_color_box": []}}))
        self.assertIsNone(cloud.box_report({}))


class Topics(unittest.TestCase):
    def wants(self, topic):
        channel = cloudlink.Channel(mock.MagicMock(), mock.Mock(), None)
        channel.subscribe(cloudlink.PUBLIC_TOPIC % ("20030", "devA"))
        return channel.wants(topic)

    def test_any_sender_but_only_this_printer(self):
        base = "anycubic/anycubicCloud/v1/%s/%s/%s"
        for sender in ("printer", "web", "slicer"):
            self.assertTrue(self.wants(base % (sender, "public/20030", "devA/multiColorBox/report")), sender)
        for topic in (base % ("printer", "public/20030", "devB/info/report"), base % ("printer", "public/20021", "devA/info/report"),
                      base % ("printer", "public/20030", "devAB/info/report"), base % ("printer", "app/20030", "devA/info/report"),
                      base % ("web/printer", "public/20030", "devA/info/report"), "anycubic/anycubicCloud/v1/public/20030/devA/info/report"):
            self.assertFalse(self.wants(topic), topic)

    def test_wildcards_as_mqtt_defines_them(self):
        for pattern, topic, same in (("a/b/#", "a/b/c/d", True), ("a/b/#", "a/b", True), ("a/b/#", "a", False), ("a/b/#", "a/bc", False),
                                     ("a/+/c", "a/b/c", True), ("a/+/c", "a//c", True), ("a/+/c", "a/b/b/c", False),
                                     ("a/+", "a", False), ("a/b", "a/b", True), ("a/b", "a/b/c", False), ("#", "a/b", True)):
            self.assertIs(cloudlink._topic_matches(pattern, topic), same, (pattern, topic))


class Fixture(unittest.TestCase):
    printer = KOBRA_X

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.api, self.logs = FakeApi(), []
        self.api.printers = [dict(self.printer)]
        self.account = cloud.Account(os.path.join(self.dir, "cloud.json"), http=self.api, sleep=lambda s: None)
        self.account.sign_in(ACCESS)

    def connection(self, **kw):
        conn = cloud.CloudConnection("cloud:52074", self.account, log=self.logs.append, tls=lambda: None, **kw)
        conn.state.set_model(str(self.printer["machine_type"]), "")
        return conn

    def session(self):
        """A connection with an open MQTT session, polled by hand."""
        conn = self.connection()
        conn.printer = mock.Mock()
        return conn

    def slots(self, conn):
        boxes = conn.view()["multi_color_box"]
        mode = ace.detect_filament_mode(boxes)
        return mode, [(s["box_id"], s["index"]) for s in ace.aggregate_slots(boxes, mode)[0]]


SEVEN = ("ace_hub", [(0, 0), (0, 1), (0, 2), (0, 3), (-1, 0), (-1, 1), (-1, 2)])


class KobraXWithAce(Fixture):
    def test_the_home_answer_gives_seven_slots(self):
        self.api.answers[HOME] = home(HOLDER, ACE_PRO)
        conn = self.session()
        conn._poll(initial=True)
        self.assertEqual(self.slots(conn), SEVEN)
        self.assertNotIn(INFO, self.api.paths(), "the older details are only a fallback")

    def test_the_printer_info_answer_is_the_fallback(self):
        for answer in ({"code": 0, "msg": "nope"}, home(), {"code": 1, "data": None}):
            self.api.answers.update({HOME: answer, INFO: {"code": 1, "data": {"multi_color_box": [HOLDER, ACE_PRO]}}})
            conn = self.session()
            conn._poll(initial=True)
            self.assertEqual(self.slots(conn), SEVEN, answer)

    def test_the_live_answer_adds_the_ace_and_a_stale_copy_never_replaces_it(self):
        """The reported case: the cloud's copy knows only the spool holder; the printer, asked, names its ACE too."""
        fake = FakeKobra()
        fake.device_id = PRINTER["key"]
        fake.start()
        self.addCleanup(fake.stop)
        stale = {**HOLDER, "slots": [slot(i, "ABS") for i in range(4)]}
        self.api.answers[HOME] = home(stale)
        conn = self.connection(mqtt_host=fake.host, mqtt_port=fake.mqtt_port)
        patcher = mock.patch.object(cloud, "mqtt_login", lambda token, email: ("pcf_x", fake.username, fake.password))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.assertTrue(conn._open(), conn.error)
        self.addCleanup(lambda: conn.printer.close())
        self.assertEqual(self.slots(conn)[0], "toolhead")
        self.assertEqual(self.api.box_queries, [{"order_id": 1206, "printer_id": 52074, "project_id": 0, "data": None,
                                                 "ams_info": None, "settings": None}])
        fake.report("multiColorBox/report", live(HOLDER, ACE_PRO))
        wait(lambda: len(conn.view()["multi_color_box"]) == 2)
        self.assertEqual(self.slots(conn), SEVEN)
        data, _ = service.status_data(conn.view())
        self.assertEqual({(s["percent"], s["weight"]) for s in data["slots"]}, {(None, None)}, "0 is unknown, not empty")
        conn._rest_at = 0.0
        conn._poll()
        self.assertEqual(self.slots(conn), SEVEN)
        self.assertEqual(conn.view()["multi_color_box"][0]["slots"][0]["type"], "PLA", "the stale ABS is not applied")
        self.assertTrue(conn._open(), conn.error)   # a new session: nothing live yet
        self.assertEqual(conn._live_box_at, 0.0)
        self.assertEqual(len(self.api.box_queries), 2)

    def test_what_counts_as_a_live_report(self):
        conn = self.session()
        failed = live(HOLDER, state="failed")
        for payload in (failed, live(), live({"id": 0, "drying_status": {"status": 1}}), {"state": "success", "data": ["multi_color_box", []]}):
            conn._report("multiColorBox/report", payload)
            self.assertEqual(conn._live_box_at, 0.0, payload)
        payload = live(HOLDER, ACE_PRO)
        before = copy.deepcopy(payload)
        conn._report("multiColorBox/report", payload)
        self.assertGreater(conn._live_box_at, 0.0)
        self.assertEqual(payload, before, "the report itself is not changed")

    def test_asked_again_every_minute_and_after_every_command(self):
        conn = self.session()
        conn._poll(initial=True)
        conn._rest_at = 0.0
        conn._poll()
        self.assertEqual(len(self.api.box_queries), 1, "not on every poll")
        conn._rest_at, conn._box_query_at = 0.0, 1e-9
        conn._poll()
        self.assertEqual(len(self.api.box_queries), 2)
        conn._report("multiColorBox/report", live(HOLDER, ACE_PRO))
        conn._rest_at, conn._box_query_at = 0.0, 1e-9
        conn._poll()
        self.assertEqual(len(self.api.box_queries), 3, "a live report does not stop the queries")
        conn.poll_now()
        self.assertEqual(len(self.api.box_queries), 4)

    def test_a_refused_query_keeps_the_session(self):
        self.api.answers["/work/operation/sendOrder"] = {"code": 0, "msg": "nope"}
        conn = self.session()
        self.assertIsNot(conn._poll(initial=True), False)
        conn.printer.close.assert_not_called()
        self.assertTrue(any("ACE not asked for" in line for line in self.logs))

    def test_a_session_that_ended_closes_the_connection(self):
        for call in ("printer_home", "printer_info", "order"):
            conn = self.session()
            with mock.patch.object(self.account, call, side_effect=cloud.CloudError("ended", code="signed_out")):
                self.assertIs(conn._poll(initial=True), False, call)
            conn.printer.close.assert_called_once_with()

    def test_diagnostics_keep_the_cloud_boxes_masked(self):
        rfid = {**ACE_PRO, "slots": [slot(0, sku="AHPLBK-103", token="s3cret value", serial="AB12CD34EF56GH78")]}
        self.api.answers[HOME] = home(HOLDER, rfid, has_multi_color_box=1, name="Workshop X", ip="192.0.2.7")
        conn = self.session()
        conn.raw_reports = diagnostics.RawReports()
        conn._poll(initial=True)
        self.assertEqual(conn.raw_reports.lines(), [], "off by default")
        conn.raw_reports.enabled = True
        conn.poll_now()
        line, = conn.raw_reports.lines()
        self.assertIn("multiColorBox/cloud", line)
        self.assertNotIn("Workshop X", line, "only what is about the boxes")
        masked = diagnostics.mask(line)
        for kept in ("material_shelves", '"has_multi_color_box":1', '"head_tools_model":1', "AHPLBK-103"):
            self.assertIn(kept, masked)
        for secret in ("s3cret", "AB12CD34EF56GH78", "192.0.2.7"):
            self.assertNotIn(secret, masked)


class WithoutAnAce(Fixture):
    printer = PRINTER   # a Kobra 2 Pro

    def test_never_asked_unless_the_cloud_names_a_box(self):
        conn = self.session()
        conn._poll(initial=True)
        conn.poll_now()
        self.assertNotIn("/work/operation/sendOrder", self.api.paths())
        self.api.answers[INFO] = {"code": 1, "data": {"has_multi_color_box": 1}}
        conn.poll_now()
        self.assertEqual([o["order_id"] for o in self.api.box_queries], [1206])

    def test_not_asked_without_a_session_to_answer_on(self):
        self.api.answers[HOME] = home(HOLDER, ACE_PRO)
        self.connection()._poll(initial=True)
        self.assertEqual(self.api.box_queries, [])


if __name__ == "__main__":
    unittest.main()
