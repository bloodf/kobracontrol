"""Anycubic dispatch boundaries. Fake REST/storage, an isolated account and a loopback broker only."""

import io
import json
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/kobracontrol"))

import cloud
import kobra
import test_cloud as fixture
import test_cloud_camera as video
import test_edges_media as media
import test_edges_plugin as host  # installs the fake OrcaSlicer host

PID, HOST = 52074, "cloud:52074"
LOGIN = "/v3/public/loginWithAccessToken"
PRINTERS = "/work/printer/getPrinters"
PROJECTS = f"/work/project/getProjects?page=1&limit={cloud.PROJECTS}"
ORDER = "/work/operation/sendOrder"
LOCK, UNLOCK = (f"/v2/cloud_storage/{op}StorageSpace" for op in ("lock", "unlock"))
CLAIM, FILES = "/v2/profile/newUploadFile", "/work/index/files"
DELETE = "/work/index/delFiles"
ROTATED = {"code": 1, "data": {"token": "renewed-workbench"}}
PROJECT = {"id": 81, "printer_id": PID, "print_status": 1, "pause": 0}


def bodies(api, path=ORDER):
    """Every order but the read-only box query a poll may send at any time (cloud.BOX_INFO_ORDER)."""
    return [c["body"] for c in api.calls
            if c["path"] == path and (c["body"] or {}).get("order_id") != cloud.BOX_INFO_ORDER]


def switch(account, api):
    peer = cloud.Account(account.store.path, http=api, log=lambda _: None)
    api.answers[LOGIN] = {"code": 1, "data": {"token": "second-workbench"}}
    peer.sign_in(fixture.jwt({"email": "second@example.org", "exp": 4102444800}))


class Dispatch(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.api = fixture.FakeApi()
        self.account = cloud.Account(root / "cloud.json", http=self.api, sleep=lambda _: None, log=lambda _: None)
        self.account.sign_in(fixture.ACCESS)
        self.api.calls.clear()

    def test_lock_is_released_even_when_the_address_is_absent_or_malformed(self):
        for url in (None, "", "http://example.invalid", "https://[broken"):
            with self.subTest(url=url), self.assertRaises(cloud.CloudError):
                self.api.answers[LOCK] = {"code": 1, "data": {"id": 77, "url": url}}
                self.account.upload("part.gcode", io.BytesIO(b";A"), 2)
        self.assertEqual(self.api.puts, [])
        self.assertEqual(bodies(self.api, CLAIM), [])
        self.assertEqual(bodies(self.api, UNLOCK), [{"id": 77, "is_delete_cos": 1}] * 4)

    def test_cancel_before_claim_including_during_renewal(self):
        cancelled = threading.Event()

        def put(method, *args):
            response = self.api(method, *args)
            if method == "PUT":
                cancelled.set()
            return response

        self.account.http = put
        with self.assertRaises(kobra.Cancelled):
            self.account.upload("part.gcode", io.BytesIO(b";A"), 2, cancelled=cancelled.is_set, keep=True)
        self.assertEqual(bodies(self.api, CLAIM), [])
        cancelled.clear()
        self.account.http = self.api
        self.api.answers[CLAIM] = {"code": cloud.INVALID_TOKEN}
        self.api.answers[LOGIN] = lambda _: cancelled.set() or ROTATED
        with self.assertRaises(kobra.Cancelled):
            self.account.upload("part.gcode", io.BytesIO(b";B"), 2, cancelled=cancelled.is_set, keep=True)
        self.assertEqual([p["data"] for p in self.api.puts], [b";A", b";B"])
        self.assertEqual(bodies(self.api, CLAIM), [{"user_lock_space_id": 77}])
        self.assertEqual(bodies(self.api, UNLOCK), [{"id": 77, "is_delete_cos": 1}] * 2)
        self.assertEqual(self.api.calls[-1]["headers"]["XX-Token"], "renewed-workbench")

    def test_renewal_rechecks_the_printer_and_job_before_the_same_order(self):
        self.api.answers[LOGIN] = ROTATED
        responses = iter(({"code": cloud.INVALID_TOKEN}, {"code": 1}))
        self.api.send_order = lambda _: next(responses)
        self.account.start_print(PID, 501)
        self.assertEqual(self.api.paths(), [PRINTERS, PROJECTS, ORDER, LOGIN, PRINTERS, PROJECTS, ORDER])
        first, retry = bodies(self.api)
        self.assertEqual(first, retry)
        self.assertEqual((retry["printer_id"], retry["data"]["file_id"]), (PID, 501))
        self.assertEqual(self.api.calls[-1]["headers"]["XX-Token"], "renewed-workbench")

    def test_renewing_during_the_job_lookup_invalidates_the_earlier_idle_read(self):
        replies = iter(({"code": cloud.INVALID_TOKEN}, {"code": 1, "data": []}))
        self.api.answers[PROJECTS] = lambda _: next(replies)
        self.api.answers[LOGIN] = lambda _: self.api.printers[0].update(is_printing=cloud.BUSY) or ROTATED
        with self.assertRaisesRegex(cloud.CloudError, "already printing"):
            self.account.start_print(PID, 501)
        self.assertEqual(self.api.paths(), [PRINTERS, PROJECTS, LOGIN, PROJECTS, PRINTERS])
        self.assertEqual(bodies(self.api), [])

    def test_a_malformed_id_cannot_be_truncated_to_another_file_or_job(self):
        for invalid in (True, 91.7, -1, 0):
            with self.subTest(invalid=invalid):
                self.api.answers[CLAIM] = {"code": 1, "data": {"id": invalid}}
                with self.assertRaises(cloud.CloudError):
                    self.account.upload("part.gcode", io.BytesIO(b";A"), 2)
                self.assertEqual(bodies(self.api, UNLOCK)[-1], {"id": 77, "is_delete_cos": 1})
                self.api.projects = [dict(PROJECT, id=invalid, pause=1)]
                with self.assertRaises(cloud.CloudError):
                    self.account.control(PID, "stop")
                with self.assertRaises(cloud.CloudError):
                    self.account.order(PID, cloud.FEED_ORDER, {})
                self.assertEqual(bodies(self.api), [])

    def test_ambiguous_codes_never_authorize_a_second_order(self):
        for code in ("1", False, 0.5, cloud.INVALID_TOKEN + 0.5, None):
            with self.subTest(code=code):
                self.api.calls.clear()
                self.api.answers[ORDER] = {"code": code, "msg": "No file found"}
                with self.assertRaises(cloud.CloudError):
                    self.account.start_print(PID, 501, task={"flow_calibration": True})
                self.assertEqual(self.api.paths(), [PRINTERS, PROJECTS, ORDER])

    def test_a_new_job_cannot_inherit_a_refused_order(self):
        self.api.projects = [dict(PROJECT)]
        self.api.send_order = lambda _: {"code": cloud.INVALID_TOKEN}
        self.api.answers[LOGIN] = lambda _: self.api.projects[0].update(id=82) or ROTATED
        for action, expected in ((lambda: self.account.control(PID, "stop", 81), 4),
                                 (lambda: self.account.control(PID, "pause"), 2),
                                 (lambda: self.account.job_order(PID, cloud.LIGHT_ORDER, {}, need_job=False), 1233)):
            with self.subTest(order=expected):
                self.api.calls.clear()
                self.api.projects[0]["id"] = 81
                with self.assertRaisesRegex(cloud.CloudError, "print changed"):
                    action()
                self.assertEqual([(b["order_id"], b["project_id"]) for b in bodies(self.api)], [(expected, 81)])
                self.assertEqual(self.api.paths().count(LOGIN), 1)

    def test_busy_during_renewal_blocks_print_feed_and_delete(self):
        self.api.send_order = lambda _: {"code": cloud.INVALID_TOKEN}
        self.api.answers[LOGIN] = lambda _: self.api.printers[0].update(is_printing=cloud.BUSY) or ROTATED
        self.api.answers[PROJECTS + "&print_status=1"] = {"code": 1, "data": []}
        for action, expected in ((lambda: self.account.start_print(PID, 501), 1),
                                 (lambda: self.account.order(PID, cloud.FEED_ORDER, {}), 1208),
                                 (lambda: self.account.order(PID, 102, {}, idle=True), 102)):
            with self.subTest(order=expected):
                self.api.calls.clear()
                self.api.printers[0]["is_printing"] = 1
                with self.assertRaisesRegex(cloud.CloudError, "already printing"):
                    action()
                self.assertEqual([b["order_id"] for b in bodies(self.api)], [expected])
                self.assertEqual(self.api.paths().count(PRINTERS), 2)

    def test_busy_requires_an_actual_paused_job_and_never_allows_deletion(self):
        self.api.printers[0]["is_printing"] = cloud.BUSY
        self.api.answers[PROJECTS + "&print_status=1"] = {"code": 1, "data": []}
        for project in (None, PROJECT, dict(PROJECT, pause=1, print_status=4), dict(PROJECT, pause=1, id=None)):
            self.api.projects = [project] if project else []
            with self.subTest(project=project), self.assertRaises(cloud.CloudError):
                self.account.order(PID, cloud.FEED_ORDER, {})
        self.assertEqual(bodies(self.api), [])
        self.api.projects = [dict(PROJECT, pause=1)]
        self.assertTrue(self.account.order(PID, cloud.FEED_ORDER, {}))
        with self.assertRaises(cloud.CloudError):
            self.account.order(PID, 102, {}, idle=True)
        self.assertTrue(self.account.order(PID, 101, {}, during_job=True))
        self.assertEqual([b["order_id"] for b in bodies(self.api)], [1208, 101])

    def test_definitive_absence_at_first_poll_closes_without_signalling_connected(self):
        f = media.CloudConnectionOpen()
        self.addCleanup(f.doCleanups)
        f.setUp()
        for result, quiet in (([], False), ([dict(fixture.PRINTER, device_status=2)], True)):
            with self.subTest(quiet=quiet):
                presence = iter(([fixture.PRINTER], result))
                f.api.answers[PRINTERS] = lambda _, replies=presence: {"code": 1, "data": next(replies)}
                self.assertFalse(f.conn._open())
                self.assertFalse(f.conn.wait_connected(0))
                self.assertFalse(f.conn.connected)
                self.assertIsNone(f.conn.printer)
                self.assertEqual(f.conn.offline, quiet)
                self.assertEqual(f.conn.last_seen, 0)
                f.inner.close.assert_called_once_with()
                f.inner.close.reset_mock()
        self.assertEqual(bodies(f.api), [])


class CameraOwnership(unittest.TestCase):
    def setUp(self):
        f = video.Command()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.account, self.api, self.svc = f.account, f.api, f.svc

    def test_account_switch_during_feature_lookup_cannot_request_a_ticket(self):
        del self.api.printers[0]["features"]
        self.api.answers[video.HOME] = lambda _: switch(self.account, self.api) or {
            "code": 1, "data": {"printer": {"features": video.AGORA}}}
        with self.assertRaises(cloud.CloudError):
            self.svc.cmd_cloud_camera()
        self.assertEqual(bodies(self.api), [])

    def test_printer_switch_after_lookup_or_during_capture_cannot_deliver_a_ticket(self):
        def changed(_):
            self.svc.generation += 1
            return {"code": 1, "data": video.ORDER_DATA}

        self.api.send_order = changed
        with self.assertRaises(cloud.CloudError):
            self.svc.cmd_cloud_camera()
        self.api.answers[PRINTERS] = lambda _: {**changed(None), "data": self.api.printers}
        with self.assertRaises(cloud.CloudError):
            self.svc.cmd_cloud_camera()
        self.assertEqual([b["order_id"] for b in bodies(self.api)], [1001])

    def test_capture_retry_rechecks_camera_support(self):
        self.api.send_order = lambda _: {"code": cloud.INVALID_TOKEN}
        self.api.answers[LOGIN] = lambda _: self.api.printers[0].update(has_camera=0) or ROTATED
        with self.assertRaises(cloud.CloudError):
            self.svc.cmd_cloud_camera()
        self.assertEqual([b["order_id"] for b in bodies(self.api)], [1001])
        self.assertEqual(self.api.paths().count(PRINTERS), 2)


class PrintFlow(unittest.TestCase):
    def setUp(self):
        f = self.fixture = fixture.CloudConnectionTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.api, self.account, self.svc, self.conn = f.api, f.account, f.svc, f.conn
        self.path = str(Path(f.dir) / "part.gcode")
        Path(self.path).write_bytes(b";A\n")
        self.row = {"id": 91, "old_filename": "part.gcode", "size": 3, "time": 1764700000}
        self.api.answers[FILES] = {"code": 1, "data": [self.row]}
        ids = iter((501, 502, 503))
        self.api.answers[CLAIM] = lambda _: {"code": 1, "data": {"id": next(ids)}}

    def revision(self):
        row = self.svc.cmd_files("cloud")["files"][0]
        self.assertEqual(set(row), {"name", "size", "timestamp", "thumbnail", "cloud_ref"})
        self.assertRegex(row["cloud_ref"], r"^[a-f0-9]{32}$")
        self.assertNotIn(fixture.ACCESS, json.dumps(row))
        return [row["size"], row["timestamp"], row["cloud_ref"]]

    def page_one(self):
        # Full page, including non-G-code assets that do not appear on the Files tab.
        return [self.row] + [{"id": 200 + i, "filename": f"{i}.png"} for i in range(cloud.CLOUD_FILES - 1)]

    def pages(self, second):
        def listing(body):
            self.assertEqual(body["limit"], cloud.CLOUD_FILES)
            if body["page"] == 1:
                data = self.page_one()
            else:
                self.assertEqual(body["page"], 2)
                data = second() if callable(second) else second
            return {"code": 1, "data": data}

        self.api.answers[FILES] = listing

    def test_page_two_includes_older_gcode_after_other_file_types(self):
        self.pages([dict(self.row, id=92, old_filename="old.GCODE", time=10)])
        files = self.svc.cmd_files("cloud")["files"]
        self.assertEqual([f["name"] for f in files], ["part.gcode", "old.GCODE"])
        self.assertEqual(self.conn.printer.file_reference("old.GCODE").file_id, 92)
        self.assertEqual([b["page"] for b in bodies(self.api, FILES)], [1, 2] * 2)

    def test_page_two_empty_is_a_complete_list(self):
        self.pages([])
        self.assertEqual(self.account.files()[0]["id"], 91)
        self.assertEqual([b["page"] for b in bodies(self.api, FILES)], [1, 2])

    def test_page_two_limit_allows_exactly_full_last_page_but_never_silently_truncates(self):
        ref = self.revision()[2]
        with mock.patch.object(cloud, "CLOUD_FILE_PAGES", 1):
            self.pages([])
            self.assertEqual(len(self.account.files()), 1)
            self.pages([dict(self.row, id=92, old_filename="extra.gcode")])
            with self.assertRaisesRegex(cloud.CloudError, "incomplete"):
                self.svc.cmd_file_delete(["part.gcode"], "cloud", {"part.gcode": ref})
            self.assertFalse(bodies(self.api, DELETE))

    def test_page_two_deadline_stops_before_sending_anything_else(self):
        now = [0]
        self.account.clock = lambda: now[0]

        def listing(_):
            now[0] += 31
            return {"code": 1, "data": self.page_one()}

        self.api.answers[FILES] = listing
        with self.assertRaisesRegex(cloud.CloudError, "incomplete"):
            self.account.files()
        self.assertEqual(len(bodies(self.api, FILES)), 1)
        self.assertFalse(bodies(self.api, DELETE))

    def test_page_two_same_sign_in_renewal_preserves_selection(self):
        before = self.revision()
        self.api.answers[LOGIN] = ROTATED
        self.api.calls.clear()  # Count renewal separately from the fixture's initial sign-in.
        self.pages(lambda: [] if self.account.renew() else None)
        self.assertEqual(self.revision(), before)
        self.assertEqual(len(bodies(self.api, LOGIN)), 1)

    def test_page_two_namesake_stops_name_only_start_and_confirmed_delete(self):
        ref = self.revision()[2]
        self.pages([dict(self.row, id=92, time=10)])
        with self.assertRaisesRegex(cloud.CloudError, "file changed"):
            self.conn.printer.file_reference("part.gcode")
        with self.assertRaisesRegex(cloud.CloudError, "file changed"):
            self.svc.cmd_file_delete(["part.gcode"], "cloud", {"part.gcode": ref})
        self.assertFalse(bodies(self.api, DELETE))
        self.assertFalse(bodies(self.api))

    def test_page_two_unreadable_repeated_or_overlapping_page_cannot_authorize_delete(self):
        ref = self.revision()[2]
        for second in (None, self.page_one(), [dict(self.row, old_filename="other.gcode")]):
            self.pages(second)
            with self.subTest(type=type(second), size=len(second or [])), self.assertRaises(cloud.CloudError):
                self.svc.cmd_file_delete(["part.gcode"], "cloud", {"part.gcode": ref})
        self.assertFalse(bodies(self.api, DELETE))

    def test_page_two_cannot_finish_another_sign_ins_listing(self):
        self.pages(lambda: switch(self.account, self.api) or [])
        with self.assertRaises(cloud.CloudError):
            self.account.files()
        self.assertFalse(bodies(self.api, DELETE))

    def test_stored_file_requires_the_confirmation_even_after_another_page_refreshes(self):
        original = self.revision()
        self.row["id"] = 92
        current = self.revision()
        self.assertNotEqual(original, current)
        for revision in (None, original[:2], original, [4, *current[1:]], [current[0], 0, current[2]]):
            with self.subTest(revision=revision), self.assertRaisesRegex(ValueError, "file changed"):
                self.svc.cmd_file_print("part.gcode", revision=revision)
        self.assertEqual(bodies(self.api), [])
        self.api.answers[LOGIN] = ROTATED
        self.assertTrue(self.account.renew())
        self.assertEqual(current, self.revision())
        self.svc.cmd_file_print("part.gcode", revision=current)
        self.assertEqual([o["data"]["file_id"] for o in bodies(self.api)], [92])

    def test_user_revision_is_not_portable_across_printers_or_sign_ins(self):
        original = self.revision()
        other = cloud.CloudConnection("cloud:99", self.account, log=lambda _: None)
        self.assertNotEqual(cloud.CloudPrinter(other, None).file_reference("part.gcode").revision, original[2])
        switch(self.account, self.api)
        with self.assertRaises(cloud.CloudError):
            self.svc.cmd_file_print("part.gcode", revision=original)
        other = cloud.CloudConnection(HOST, self.account, log=lambda _: None)
        self.assertNotEqual(cloud.CloudPrinter(other, None).file_reference("part.gcode").revision, original[2])
        self.assertEqual(bodies(self.api), [])

    def selection(self):
        self.api.answers[FILES]["data"].append(dict(self.row, id=48, old_filename="plate.gcode"))
        rows = self.svc.cmd_files("cloud")["files"]
        return ["plate.gcode", "part.gcode"], {r["name"]: r["cloud_ref"] for r in rows}

    def test_delete_binds_the_whole_selection_and_reports_the_actual_remaining_rows(self):
        names, refs = self.selection()
        files = self.api.answers[FILES]["data"]
        def delete(_):
            files.pop()
            return {"code": 1}

        self.api.answers[DELETE] = delete
        result = self.fixture.run_cmd("file_delete", names=names, place="cloud", cloud_refs=refs)["result"]
        self.assertEqual([r["name"] for r in result["files"]], ["part.gcode"])
        self.assertEqual(result["files"][0]["cloud_ref"], refs["part.gcode"])
        self.assertEqual(self.svc.cmd_file_delete(["part.gcode"], cloud_refs={"part.gcode": refs["part.gcode"]}),
                         {"files": []})
        self.assertEqual(bodies(self.api, DELETE), [{"idArr": [48, 91]}, {"idArr": [91]}])
        self.assertEqual(bodies(self.api), [])

    def test_delete_with_unreadable_post_acknowledgement_listing_is_unverified(self):
        names, refs = self.selection()
        self.api.answers[DELETE] = lambda _: self.api.answers[FILES].update(data=None) or {"code": 1}
        self.assertEqual(self.svc.cmd_file_delete(names, "cloud", refs), {"unverified": True, "acknowledged": names})
        self.assertEqual(bodies(self.api, DELETE), [{"idArr": [48, 91]}])

    def test_delete_retries_exactly_the_confirmed_batch_after_a_refused_token(self):
        names, refs = self.selection()
        self.api.calls.clear()
        self.api.answers[LOGIN] = ROTATED

        def delete(_):
            if len(bodies(self.api, DELETE)) == 1:
                return {"code": cloud.INVALID_TOKEN}
            self.api.answers[FILES]["data"].clear()
            return {"code": 1}

        self.api.answers[DELETE] = delete
        self.assertEqual(self.svc.cmd_file_delete(names, "cloud", refs), {"files": []})
        self.assertEqual(self.api.paths(), [FILES, DELETE, LOGIN, FILES, DELETE, FILES])
        self.assertEqual(bodies(self.api, DELETE), [{"idArr": [48, 91]}] * 2)

    def test_delete_refuses_missing_mixed_or_duplicate_confirmations_before_sending_anything(self):
        names, refs = self.selection()
        swapped = {names[0]: refs[names[1]], names[1]: refs[names[0]]}
        for selected, proof in ((names, None), (names, {}), (names[:1], refs), (names, {names[0]: refs[names[0]]}),
                                (names, swapped), (names + names[:1], refs)):
            with self.subTest(names=selected, proof=proof), self.assertRaises((ValueError, cloud.CloudError)):
                self.svc.cmd_file_delete(selected, "cloud", proof)
        self.assertEqual(bodies(self.api, DELETE), [])

    def test_delete_rechecks_every_file_even_after_another_page_refreshes_the_listing(self):
        names, refs = self.selection()
        other = self.api.answers[FILES]["data"][1]
        for rows in ([], [dict(self.row, id=92)], [dict(self.row, size=4)], [dict(self.row, time=1)],
                     [self.row, dict(self.row, id=97, time=1)], [self.row, dict(self.row, old_filename="copy.gcode")]):
            with self.subTest(rows=rows):
                self.api.answers[FILES]["data"] = [other, *rows]
                self.svc.cmd_files("cloud")
                with self.assertRaisesRegex(cloud.CloudError, "file changed"):
                    self.svc.cmd_file_delete(names, "cloud", refs)
                self.assertEqual(bodies(self.api, DELETE), [])

    def test_delete_rechecks_the_selection_after_renewing_or_switching_printers(self):
        names, refs = self.selection()
        self.api.answers[DELETE] = {"code": cloud.INVALID_TOKEN}
        self.api.answers[LOGIN] = lambda _: self.row.update(id=92) or ROTATED
        with self.assertRaisesRegex(cloud.CloudError, "file changed"):
            self.svc.cmd_file_delete(names, "cloud", refs)
        self.assertEqual(bodies(self.api, DELETE), [{"idArr": [48, 91]}])
        self.row["id"] = 91
        listing = self.api.answers[FILES]
        self.api.answers[FILES] = lambda _: setattr(self.svc, "generation", self.svc.generation + 1) or listing
        with self.assertRaisesRegex(kobra.KobraError, "printer changed"):
            self.svc.cmd_file_delete(names, "cloud", refs)
        self.assertEqual(bodies(self.api, DELETE), [{"idArr": [48, 91]}])

    def test_delete_does_not_follow_a_new_sign_in_during_validation(self):
        names, refs = self.selection()
        listing = self.api.answers[FILES]
        self.api.answers[FILES] = lambda _: switch(self.account, self.api) or listing
        with self.assertRaises(cloud.CloudError) as failure:
            self.svc.cmd_file_delete(names, "cloud", refs)
        self.assertEqual(failure.exception.code, "signed_out")
        self.assertEqual(bodies(self.api, DELETE), [])

    def test_an_interleaved_send_cannot_become_the_direct_print(self):
        def stage(name):
            if name == "start":
                Path(self.path).write_bytes(b";B\n")
                self.svc.send_file(HOST, self.path, "part.gcode")

        with self.assertRaises(kobra.KobraError):
            self.svc.print_job(HOST, self.path, stage=stage, auto_feed=True)
        self.assertEqual([p["data"] for p in self.api.puts], [b";A\n", b";B\n"])
        self.assertEqual([b["is_temp_file"] for b in bodies(self.api, LOCK)], [1, 0])
        self.assertEqual(bodies(self.api), [])

    def pending(self):
        self.svc.bridge_upload(self.path, "part.gcode", 1, True, {})
        row = self.svc.bridge_pending_for(HOST)
        self.assertEqual(set(row), {"id", "name", "at"})
        return row["id"]

    def test_replacement_before_the_lock_needs_its_own_confirmation(self):
        original, start = self.pending(), self.svc.cmd_file_print
        replacement = []

        def replace(*args, **kwargs):
            Path(self.path).write_bytes(b";B\n")
            replacement.append(self.pending())
            return start(*args, **kwargs)

        with mock.patch.object(self.svc, "cmd_file_print", side_effect=replace), self.assertRaises(kobra.KobraError):
            self.svc.cmd_bridge_start(original)
        self.assertNotEqual(original, replacement[0])
        self.assertEqual(self.svc.bridge_pending_for(HOST)["id"], replacement[0])
        for fake in (True, {"id": replacement[0]}):
            self.assertIn("error", self.fixture.run_cmd("file_print", name="part.gcode", pending=fake))
        self.assertEqual(bodies(self.api), [])
        self.svc.cmd_bridge_start(replacement[0])
        self.assertEqual([o["data"]["file_id"] for o in bodies(self.api)], [502])
        self.assertIsNone(self.svc.bridge_pending_for(HOST))

    def test_a_cancelled_pending_print_cannot_start_after_the_final_status_read(self):
        pending = self.pending()

        def cancel(_):
            self.svc.cmd_bridge_cancel(pending)
            return {"code": 1, "data": []}

        self.api.answers[PROJECTS] = cancel
        with self.assertRaises(kobra.KobraError):
            self.svc.cmd_bridge_start(pending)
        self.assertIsNone(self.svc.bridge_pending_for(HOST))
        self.assertEqual(bodies(self.api), [])

    def test_two_pending_starts_that_both_reach_the_lock_can_only_dispatch_once(self):
        pending, start = self.pending(), self.svc.cmd_file_print
        both = threading.Barrier(2)

        def synchronized_start(*args, **kwargs):
            both.wait(timeout=4)
            return start(*args, **kwargs)

        with mock.patch.object(self.svc, "cmd_file_print", side_effect=synchronized_start), ThreadPoolExecutor(2) as pool:
            results = [pool.submit(self.svc.cmd_bridge_start, pending) for _ in range(2)]
            self.assertCountEqual([type(job.exception(timeout=6)) for job in results], [type(None), kobra.KobraError])
        self.assertIsNone(self.svc.bridge_pending_for(HOST))
        self.assertEqual([o["data"]["file_id"] for o in bodies(self.api)], [501])

    def test_cancel_waiting_for_start_lock_prevents_even_auto_feed(self):
        self.fixture.with_ace()
        cancelled, waiting = threading.Event(), threading.Event()
        with ThreadPoolExecutor(1) as pool:
            with self.conn.start_lock:
                job = pool.submit(self.svc.print_job, HOST, self.path, auto_feed=True, cancelled=cancelled.is_set,
                                  stage=lambda name: name == "start" and waiting.set())
                self.assertTrue(waiting.wait(4))
                cancelled.set()
            with self.assertRaises(kobra.Cancelled):
                job.result(5)
        self.assertEqual(bodies(self.api), [])

    def test_a_removed_connection_cannot_dispatch_the_upload_or_auto_feed(self):
        self.fixture.with_ace()
        with mock.patch.dict(self.svc.connections):
            def remove(stage):
                if stage == "start":
                    del self.svc.connections[HOST]

            with self.assertRaises(kobra.KobraError):
                self.svc.print_job(HOST, self.path, stage=remove, auto_feed=True)
        self.assertEqual(bodies(self.api), [])

    def test_switch_away_and_back_before_the_last_print_check_still_invalidates_the_selection(self):
        revision = self.revision()
        self.api.answers[PROJECTS] = lambda _: setattr(self.svc, "generation", self.svc.generation + 2) or {"code": 1, "data": []}
        with self.assertRaisesRegex(kobra.KobraError, "printer changed"):
            self.svc.cmd_file_print("part.gcode", revision=revision)
        self.assertEqual(bodies(self.api), [])

    def test_cancel_at_the_final_printer_check_prevents_automatic_feed(self):
        self.fixture.with_ace()
        cancelled = threading.Event()
        self.api.answers[PROJECTS] = lambda _: cancelled.set() or {"code": 1, "data": []}
        with self.assertRaises(kobra.Cancelled):
            self.svc.print_job(HOST, self.path, auto_feed=True, cancelled=cancelled.is_set)
        self.assertEqual(bodies(self.api), [])

    def test_cancel_during_auto_feed_is_not_swallowed_or_followed_by_a_print(self):
        self.fixture.with_ace()
        cancelled = threading.Event()
        self.api.send_order = lambda _: cancelled.set() or {"code": 1}
        with self.assertRaises(kobra.Cancelled):
            self.svc.print_job(HOST, self.path, auto_feed=True, cancelled=cancelled.is_set)
        self.assertEqual([b["order_id"] for b in bodies(self.api)], [1212])

    def test_cancel_prevents_renewal_replay_missing_file_retry_and_option_fallback(self):
        cancelled = threading.Event()
        self.api.answers[LOGIN] = lambda _: cancelled.set() or ROTATED
        self.conn._cloud_options = frozenset({"flow_calibration"})   # listed by getPrintOption: the option goes (#235)
        for refusal in ({"code": cloud.INVALID_TOKEN}, {"code": 0, "msg": "No file found"},
                        {"code": 0, "msg": "params error"}):
            with self.subTest(refusal=refusal):
                self.api.calls.clear()
                cancelled.clear()
                self.api.send_order = lambda _, reply=refusal: reply if reply["code"] else cancelled.set() or reply
                with self.assertRaises(kobra.Cancelled):
                    self.svc.print_job(HOST, self.path, task={"flow_calibration": True}, cancelled=cancelled.is_set)
                self.assertEqual([b["order_id"] for b in bodies(self.api)], [1])

    def test_cancel_after_dispatch_cannot_relabel_a_success_or_retry_an_unknown_result(self):
        cancelled = threading.Event()

        def lost(_):
            cancelled.set()
            raise cloud.CloudError("No file found in timeout context", code="unreachable")

        self.api.send_order = lost
        with self.assertRaises(cloud.CloudError) as error:
            self.svc.print_job(HOST, self.path, cancelled=cancelled.is_set)
        self.assertEqual(error.exception.code, "unreachable")
        self.assertEqual(len(bodies(self.api)), 1)
        cancelled.clear()
        self.api.send_order = lambda _: cancelled.set() or {"code": 1}
        self.assertEqual(self.svc.print_job(HOST, self.path, cancelled=cancelled.is_set), "part.gcode")
        self.assertEqual([b["data"]["file_id"] for b in bodies(self.api)], [501, 502])

    def agent(self):
        case = host.AgentJobs()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.svc, case.agent.host = self.svc, HOST
        host.plugin.get_store().update({"print_dialog": True})
        return case.agent

    def test_native_file_manager_binds_the_unique_file_before_print_setup(self):
        agent = self.agent()
        params = host._params(filename="part.gcode")
        choice = {"host": HOST, "trays": [], "filaments": [], "task": {}, "remember": mock.Mock()}
        with mock.patch.object(host.plugin, "ask_print", return_value=choice) as ask:
            self.api.answers[FILES]["data"].append(dict(self.row, id=92))
            self.assertEqual(agent.start_sdcard_print(params, None, None), host.plugin.ERR_LP_PUBLISH)
            ask.assert_not_called()
            self.api.answers[FILES]["data"].pop()
            ask.side_effect = lambda *_: self.row.update(id=92) or choice
            self.assertEqual(agent.start_sdcard_print(params, None, None), host.plugin.ERR_LP_PUBLISH)
            ask.assert_called_once()
            ask.side_effect = lambda *_: self.api.answers[FILES]["data"].append(dict(self.row, id=93, time=1)) or choice
            self.assertEqual(agent.start_sdcard_print(params, None, None), host.plugin.ERR_LP_PUBLISH)
            self.api.answers[FILES]["data"].pop()
            choice["remember"].assert_not_called()
            self.assertEqual(bodies(self.api), [])
            ask.side_effect = None
            self.assertEqual(agent.start_sdcard_print(params, None, None), host.plugin.OK)
        choice["remember"].assert_called_once_with()
        self.assertEqual([o["data"]["file_id"] for o in bodies(self.api)], [92])

    def test_native_selection_switch_or_late_cancellation_never_prints(self):
        agent = self.agent()
        params = host._params(filename="part.gcode")
        choice = {"host": "cloud:99", "trays": [], "filaments": [], "task": {}, "remember": mock.Mock()}
        with mock.patch.object(host.plugin, "ask_print", return_value=choice) as ask:
            self.assertEqual(agent.start_sdcard_print(params, None, None), host.plugin.ERR_LP_PUBLISH)
            choice["host"] = HOST
            ask.side_effect = lambda *_: setattr(self.svc, "generation", self.svc.generation + 1) or choice
            self.assertEqual(agent.start_sdcard_print(params, None, None), host.plugin.ERR_LP_PUBLISH)
            ask.side_effect = None
            cancelled = threading.Event()
            self.api.answers[PROJECTS] = lambda _: cancelled.set() or {"code": 1, "data": []}
            self.assertEqual(agent.start_sdcard_print(params, None, cancelled.is_set), host.plugin.ERR_CANCELED)
        choice["remember"].assert_not_called()
        self.assertEqual(bodies(self.api), [])

    def test_native_early_cancel_or_a_new_sign_in_during_setup_sends_nothing(self):
        agent = self.agent()
        params = host._params(filename="part.gcode")
        choice = {"host": HOST, "trays": [], "filaments": [], "task": {}, "remember": mock.Mock()}
        with mock.patch.object(host.plugin, "ask_print", side_effect=lambda *_: switch(self.account, self.api) or choice) as ask:
            self.assertEqual(agent.start_sdcard_print(params, None, lambda: True), host.plugin.ERR_CANCELED)
            ask.assert_not_called()
            self.assertEqual(bodies(self.api, FILES), [])
            self.assertEqual(agent.start_sdcard_print(params, None, None), host.plugin.ERR_LP_PUBLISH)
            ask.assert_called_once()
        choice["remember"].assert_not_called()
        self.assertEqual(bodies(self.api), [])


if __name__ == "__main__":
    unittest.main()
