"""The Printers tab (fleet.py): every saved printer's card, LAN connections held only while the tab asks, one camera
picture per printer at most two at a time, the cloud from two account calls, Pause/Resume/Stop on a listed printer only.
Fakes only: no printer, no Anycubic, no ffmpeg. Run: python3 -m unittest tests/test_fleet.py -v"""

import os
import subprocess
import sys
import threading
import time
import types
import unittest
import unittest.mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import camera  # noqa: E402
import cloud  # noqa: E402
import fleet  # noqa: E402
import kobra  # noqa: E402
import test_edges_plugin  # noqa: E402,F401  (installs the fake orca module first)
import plugin  # noqa: E402

JPEG = b"\xff\xd8JPEG\xff\xd9"
LAN_VIEW = {"connected": True, "state": "printing", "filename": "benchy.gcode", "progress": 42, "remaining_s": 1200,
            "nozzle_temp": 210.4, "nozzle_target": 210, "bed_temp": 60, "bed_target": 60,
            "camera_url": "http://192.0.2.5:18088/flv", "camera_url_rev": 1}


class FakePrinter:
    def __init__(self):
        self.captures, self.fail = 0, False

    def start_camera(self):
        self.captures += 1
        if self.fail == "silent":
            return None   # kobra.Printer.request: unanswered
        if self.fail:
            raise kobra.KobraError("no answer")
        return {"state": "done"}


class FakeConn:
    def __init__(self, host, view):
        self.host, self._view, self.error = host, view, "" if view.get("connected") else "timed out"
        self.printer = FakePrinter() if view.get("connected") else None
        self.listeners, self.stopped = [], False

    def view(self):
        return dict(self._view)

    def add_listener(self, fn):
        self.listeners.append(fn)

    def remove_listener(self, fn):
        self.listeners.remove(fn)


class FakeRequirements:
    def ffmpeg(self):
        return sys.executable   # any executable file: the snapshot itself is faked


class FakeAccount:
    def __init__(self, printers, projects):
        self._printers, self._projects, self.calls, self.orders = printers, projects, 0, []

    def printers(self):
        self.calls += 1
        return self._printers

    def active_projects(self):
        self.calls += 1
        return self._projects

    def control(self, pid, action, taskid=None):
        self.orders.append((pid, action))


class FakeService:
    """service.Service's rules that matter here: one shared connection per address, release() closes it unless it is the
    tab's printer or someone still listens."""

    def __init__(self, views, account=None):
        self.views, self.cloud, self.target = views, account, None
        self.requirements, self.opened, self.released, self.calls = FakeRequirements(), {}, [], []
        self.connections, self.release_delay, self.camera_on, self.last_frame = {}, 0.0, False, None
        self.camera_mse, self.closed, self.during_call = False, False, None

    def connection(self, host):
        if host not in self.views:
            raise kobra.KobraError("no")
        conn = self.connections.get(host)
        if conn is None:
            conn = self.connections[host] = self.opened[host] = FakeConn(host, self.views[host])
        return conn

    def release(self, host):
        time.sleep(self.release_delay)
        conn = self.connections.get(host)
        if conn is None or conn.listeners or (self.target and self.target.host == host):
            return
        del self.connections[host]
        conn.stopped = True
        self.released.append(host)

    def call(self, host, command, **args):
        self.calls.append((host, command))
        if self.during_call:
            self.during_call()
        self.connection(host)   # as service.call: it opens the printer's connection when there is none


def rows(*specs):
    return [{"id": i, "name": n, "host": h, "active": a, "connected": False, "state": "", "progress": None, "filename": ""}
            for i, n, h, a in specs]


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def wait_for(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


class Cards(unittest.TestCase):
    def test_lan_card_shows_the_job_only_while_there_is_one(self):
        card = fleet.lan_card({"id": "a"}, LAN_VIEW)
        self.assertEqual((card["state"], card["filename"], card["progress"], card["left"]), ("printing", "benchy.gcode", 42, 1200))
        self.assertEqual(card["nozzle"], {"temp": 210.4, "target": 210})
        idle = fleet.lan_card({"id": "a"}, {**LAN_VIEW, "state": "finished"})
        self.assertEqual((idle["filename"], idle["progress"], idle["left"]), ("", None, None))
        off = fleet.lan_card({"id": "a"}, None, "timed out")
        self.assertEqual((off["online"], off["state"], off["error"], off["nozzle"]), (False, "offline", "timed out", None))

    def test_cloud_card_from_the_list_entry_and_the_job(self):
        entry = {"id": 7, "name": "K2", "device_status": 1,
                 "parameter": {"curr_nozzle_temp": 200, "target_nozzle_temp": 205, "curr_hotbed_temp": 55, "target_hotbed_temp": 60}}
        job = {"printer_id": 7, "print_status": 1, "pause": 0, "progress": 30, "remain_time": 25, "gcode_name": "cube.gcode"}
        card = fleet.cloud_card({"id": "c", "name": "K2", "host": "cloud:7"}, entry, job)
        self.assertEqual((card["cloud"], card["state"], card["filename"], card["progress"], card["left"]), (True, "printing", "cube.gcode", 30, 1500))
        self.assertEqual(card["bed"], {"temp": 55, "target": 60})
        self.assertEqual(fleet.cloud_card({"id": "c", "name": "K2", "host": "cloud:7"}, entry, {**job, "pause": 1})["state"], "paused")
        self.assertEqual(fleet.cloud_card({"id": "c", "name": "K2", "host": "cloud:7"}, entry, None)["state"], "idle")
        offline = fleet.cloud_card({"id": "c", "name": "K2", "host": "cloud:7"}, {**entry, "device_status": 2}, None)
        self.assertEqual((offline["online"], offline["state"]), (False, "offline"))
        self.assertEqual(offline["error"], "", "switched off is a state: the card says Offline, no error to read")
        gone = fleet.cloud_card({"id": "c", "name": "K2", "host": "cloud:7"}, None, None)
        self.assertFalse(gone["online"])


class Summary(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.account = FakeAccount([{"id": 7, "name": "K2", "device_status": 1}], {"7": {"print_status": 1, "progress": 5, "gcode_name": "x.gcode"}})
        self.svc = FakeService({"192.0.2.5": LAN_VIEW, "192.0.2.6": {"connected": False}}, self.account)
        self.snaps = []
        self.fleet = fleet.Fleet(self.svc, lambda m: None, snapshot=self._snap, clock=self.clock)
        self.addCleanup(self.fleet.let_go)
        self.rows = rows(("a", "Shop", "192.0.2.5", True), ("b", "Garage", "192.0.2.6", False), ("c", "K2", "cloud:7", False))

    def _snap(self, url, exe):
        self.snaps.append(url)
        return JPEG

    def test_every_saved_printer_has_a_card_in_order(self):
        cards = self.fleet.summary(self.rows, camera_on=False)
        self.assertEqual([(c["id"], c["online"], c["state"]) for c in cards],
                         [("a", True, "printing"), ("b", False, "offline"), ("c", True, "printing")])
        self.assertEqual(cards[1]["error"], "timed out")
        self.assertEqual(sorted(self.svc.opened), ["192.0.2.5", "192.0.2.6"], "only the saved LAN printers")

    def test_a_refused_printer_card_names_no_button_the_card_lacks(self):
        """A card has no Try now button: OrcaSlicer's refusal is said in one line, without the tab's instruction."""
        self.fleet.summary(self.rows, camera_on=False)
        conn = self.fleet._held["192.0.2.6"]
        conn.denied, conn.error = True, "OrcaSlicer has not let kobracontrol reach 192.0.2.6 yet. ... press Try now ..."
        self.assertEqual(self.fleet.summary(self.rows, camera_on=False)[1]["error"],
                         "OrcaSlicer has not let kobracontrol reach 192.0.2.6.")
        conn.denied = False   # control: any other error is shown as it is
        self.assertEqual(self.fleet.summary(self.rows, camera_on=False)[1]["error"], conn.error)

    def test_the_cloud_is_asked_twice_for_all_its_printers_and_not_again_for_a_while(self):
        self.fleet.summary(self.rows, camera_on=False)
        self.fleet.summary(self.rows, camera_on=False)
        self.assertEqual(self.account.calls, 2)
        self.clock.t += fleet.CLOUD_EVERY
        self.fleet.summary(self.rows, camera_on=False)
        self.assertTrue(wait_for(lambda: self.account.calls == 4))

    def test_cloud_off_says_so_on_its_cards(self):
        self.svc.cloud = None
        card = self.fleet.summary(self.rows, camera_on=False)[2]
        self.assertFalse(card["online"])
        self.assertIn("Anycubic Cloud is off", card["error"])

    def test_held_connections_are_let_go_when_the_tab_hides(self):
        self.fleet.summary(self.rows, camera_on=False)
        conn = self.svc.opened["192.0.2.5"]
        self.addCleanup(lambda: None)
        self.assertEqual(len(conn.listeners), 1, "held open for the tab")
        self.fleet.let_go()
        self.assertEqual(conn.listeners, [])
        self.assertEqual(sorted(self.svc.released), ["192.0.2.5", "192.0.2.6"])

    def test_a_printer_removed_from_the_list_is_let_go(self):
        self.fleet.summary(self.rows, camera_on=False)
        self.fleet.summary(self.rows[:1], camera_on=False)
        self.assertEqual(self.svc.released, ["192.0.2.6"])

    def test_nobody_asking_lets_go_after_the_hold(self):
        self.fleet.summary(self.rows, camera_on=False)
        self.clock.t += fleet.HOLD_S
        self.assertTrue(wait_for(lambda: len(self.svc.released) == 2, 3.0))

    def test_lan_picture_comes_from_one_frame_and_is_renewed_only_after_a_while(self):
        first = self.fleet.summary(self.rows)[0]
        self.assertIsNone(first["image"], "the first ask starts the grab")
        self.assertTrue(wait_for(lambda: self.snaps))
        self.assertTrue(wait_for(lambda: self.fleet.summary(self.rows)[0]["image"] is not None))
        self.assertTrue(self.fleet.summary(self.rows)[0]["image"].startswith("data:image/jpeg;base64,"))
        self.assertEqual(self.snaps, ["http://192.0.2.5:18088/flv"])
        self.assertEqual(self.svc.opened["192.0.2.5"].printer.captures, 1, "the stream is asked for once")
        self.clock.t += fleet.SNAP_EVERY
        self.fleet.summary(self.rows)
        self.assertTrue(wait_for(lambda: len(self.snaps) == 2))

    def test_a_rinkhals_printer_gets_a_picture_too(self):
        """Review r2 (Gemini): Rinkhals' start_camera said None (its stream runs by itself), which the card took for an
        unanswered request, so a Rinkhals printer never had a picture."""
        import rinkhals
        with unittest.mock.patch.object(FakePrinter, "start_camera", lambda printer: rinkhals.MoonrakerPrinter.start_camera(printer)):
            self.fleet.summary(self.rows)
            self.assertTrue(wait_for(lambda: self.snaps == ["http://192.0.2.5:18088/flv"]))

    def test_at_most_two_pictures_at_once(self):
        gate, running, peak = threading.Event(), [0], [0]
        lock = threading.Lock()

        def slow(url, exe):
            with lock:
                running[0] += 1
                peak[0] = max(peak[0], running[0])
            gate.wait(2)
            with lock:
                running[0] -= 1
            return JPEG
        hosts = ["192.0.2.%d" % i for i in range(10, 15)]
        self.svc.views.update({h: {**LAN_VIEW, "camera_url": "http://%s/flv" % h} for h in hosts})
        self.fleet.snapshot = slow
        self.fleet.summary(rows(*[(h, h, h, False) for h in hosts]))
        time.sleep(0.2)
        gate.set()
        self.assertTrue(wait_for(lambda: all(c["image"] for c in self.fleet.summary(rows(*[(h, h, h, False) for h in hosts])))))
        self.assertEqual(peak[0], fleet.SNAP_WORKERS)

    def test_cloud_job_picture_only_from_a_known_host(self):
        fetched = []
        self.fleet.https = lambda m, host, path, h, b, t, limit=None: fetched.append(host) or (200, b"\x89PNG\r\n\x1a\nxx")
        self.account._projects["7"]["img"] = "https://elsewhere.example/p.png"
        self.fleet.summary(self.rows)
        self.account._projects["7"]["img"] = "https://cloud-slice-prod.s3.us-east-2.amazonaws.com/p/x.png?X-Amz-Signature=s"
        self.clock.t += fleet.CLOUD_EVERY
        self.fleet.summary(self.rows)
        self.assertTrue(wait_for(lambda: fetched))
        self.assertEqual(fetched, ["cloud-slice-prod.s3.us-east-2.amazonaws.com"])
        self.assertIn("cloud-slice-prod.s3.us-east-2.amazonaws.com", plugin.cloud_hosts(), "asked for with the other cloud hosts")
        self.assertTrue(wait_for(lambda: (self.fleet.summary(self.rows)[2]["image"] or "").startswith("data:image/png")))


class Review(unittest.TestCase):
    """The farm review's findings (2026-12-07), each a test first."""

    def setUp(self):
        self.clock = Clock()
        self.account = FakeAccount([{"id": 7, "name": "K2", "device_status": 1}],
                                   {"7": {"print_status": 1, "progress": 5, "gcode_name": "x.gcode"}})
        self.svc = FakeService({"192.0.2.5": LAN_VIEW, "192.0.2.6": {**LAN_VIEW, "camera_url": "http://192.0.2.6:18088/flv"}}, self.account)
        self.snaps = []
        self.fleet = fleet.Fleet(self.svc, lambda m: None, snapshot=self._snap, clock=self.clock)
        self.addCleanup(lambda: [self.fleet.let_go(p) for p in ("tab", "device")])
        self.rows = rows(("a", "Shop", "192.0.2.5", True), ("b", "Garage", "192.0.2.6", False), ("c", "K2", "cloud:7", False))

    def _snap(self, url, exe):
        self.snaps.append(url)
        return b"\xff\xd8%d\xff\xd9" % len(self.snaps)   # each picture a new one

    def held_alive(self):
        """Every connection the tab holds is the service's live one, with our listener on it."""
        return all(self.svc.connections.get(h) is c and c.listeners for h, c in self.fleet._held.items())

    # 1 (high): hide and show at once, or the service dropping a connection, never leave a dead one held
    def test_a_connection_the_service_dropped_is_taken_again(self):
        self.fleet.summary(self.rows, camera_on=False)
        old = self.svc.connections.pop("192.0.2.5")   # stopped by the service (an impostor, close)
        card = self.fleet.summary(self.rows, camera_on=False)[0]
        self.assertIsNot(self.svc.connections["192.0.2.5"], old)
        self.assertTrue(card["online"])
        self.assertTrue(self.held_alive())

    def test_hide_and_show_racing_leave_no_dead_connection_held(self):
        self.svc.release_delay = 0.05
        for _ in range(5):
            self.fleet.summary(self.rows, camera_on=False)
            hide = threading.Thread(target=self.fleet.let_go)
            hide.start()
            self.fleet.summary(self.rows, camera_on=False)
            hide.join()
            self.assertTrue(self.held_alive())

    # 2 (high): presigned URLs change every call; one picture per printer, fetched once per path
    def test_a_new_signature_of_the_same_picture_is_not_fetched_again(self):
        fetched, gate = [], threading.Event()

        def https(m, host, path, h, b, t, limit=None):
            fetched.append(path)
            gate.wait(2)
            return 200, b"\x89PNG\r\n\x1a\n" + path.split("?")[0].encode()
        self.fleet.https = https
        job = self.account._projects["7"]
        base = "https://cloud-slice-prod.s3.us-east-2.amazonaws.com"
        job["img"] = base + "/p/one.png?X-Amz-Signature=1"
        self.fleet.summary(self.rows)
        gate.set()
        self.assertTrue(wait_for(lambda: self.fleet.summary(self.rows)[2]["image"]))
        first = self.fleet.summary(self.rows)[2]["image"]
        for n in range(2, 5):
            job["img"] = base + "/p/one.png?X-Amz-Signature=%d" % n
            self.clock.t += fleet.CLOUD_EVERY
            self.fleet.summary(self.rows)
            self.assertTrue(wait_for(lambda: self.account.calls >= 2 * n))
        self.assertEqual(fetched, ["/p/one.png?X-Amz-Signature=1"])
        gate.clear()
        job["img"] = base + "/p/two.png?X-Amz-Signature=9"
        self.clock.t += fleet.CLOUD_EVERY
        self.fleet.summary(self.rows)
        self.assertTrue(wait_for(lambda: len(fetched) == 2))
        self.assertEqual(self.fleet.summary(self.rows)[2]["image"], first, "the old picture stays until the new one is in")
        gate.set()
        self.assertTrue(wait_for(lambda: self.fleet.summary(self.rows)[2]["image"] not in (first, None)))
        self.assertEqual(len(self.fleet._thumbs), 1, "one entry per printer")

    def test_a_picture_elsewhere_is_neither_fetched_nor_kept(self):
        self.fleet.https = lambda *a, **k: self.fail("fetched")
        self.account._projects["7"]["img"] = "https://elsewhere.example/p.png"
        self.assertIsNone(self.fleet.summary(self.rows)[2]["image"])
        self.assertEqual(self.fleet._thumbs, {})

    def test_a_malformed_picture_address_is_no_picture(self):
        """Review r4 (Gemini): urlsplit's ValueError failed the whole summary."""
        self.fleet.https = lambda *a, **k: self.fail("fetched")
        self.account._projects["7"]["img"] = "https://[::1/bad.png"
        self.assertIsNone(self.fleet.summary(self.rows)[2]["image"])

    def test_an_unexpected_fetch_error_is_asked_again(self):
        """Review r4 (Gemini): anything but KobraError/OSError left the entry fetching for good."""
        calls = []

        def https(*a, **k):
            calls.append(1)
            raise RuntimeError("boom")
        self.fleet.https = https
        self.account._projects["7"]["img"] = "https://cloud-slice-prod.s3.us-east-2.amazonaws.com/p/x.png"
        self.fleet.summary(self.rows)
        self.assertTrue(wait_for(lambda: calls and not any(e["fetching"] for e in self.fleet._thumbs.values())))
        self.fleet.summary(self.rows)
        self.assertTrue(wait_for(lambda: len(calls) >= 2))

    # 3 (medium): a slow cloud never holds the LAN cards back, and one read runs at a time
    def test_a_slow_cloud_is_read_once_in_the_background(self):
        self.fleet.summary(self.rows, camera_on=False)
        gate, calls = threading.Event(), []
        slow = self.account.printers

        def printers():
            calls.append(1)
            gate.wait(5)
            return slow()
        self.account.printers = printers
        self.clock.t += fleet.CLOUD_EVERY
        started = time.monotonic()
        cards = [self.fleet.summary(self.rows, camera_on=False) for _ in range(3)]
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertEqual(len(calls), 1, "no second read while one runs")
        self.assertEqual(cards[-1][2]["state"], "printing", "the last cloud answer meanwhile")
        gate.set()

    # 4 (medium): Pause on a printer the tab does not hold leaves no connection behind
    def test_an_action_on_a_printer_not_held_releases_it(self):
        self.fleet.act(self.rows, "b", "pause")
        self.assertEqual((self.svc.calls, self.svc.released), ([("192.0.2.6", "pause")], ["192.0.2.6"]))
        self.fleet.summary(self.rows, camera_on=False)
        self.fleet.act(self.rows, "a", "pause")
        self.assertIn("192.0.2.5", self.svc.connections, "a held one stays")

    # 5 (medium): a printer asked for right after the reaper gave up is still let go later
    def test_the_hold_is_let_go_after_any_ask(self):
        for _ in range(3):
            self.fleet.summary(self.rows, camera_on=False)
            self.clock.t += fleet.HOLD_S
            self.assertTrue(wait_for(lambda: not self.fleet._held, 3.0))
        with self.fleet._op:   # _held empties before the reaper's last release returns; it holds _op until then
            self.assertEqual(self.svc.connections, {})

    # 6 (medium): a saved printer without an address (found on the network) is the tab's printer when in use
    def test_the_printer_in_use_without_an_address_is_its_located_one(self):
        self.svc.target = types.SimpleNamespace(host="192.0.2.5", ffmpeg_path="")
        listed = rows(("a", "Shop", "", True), ("b", "Garage", "", False))
        cards = self.fleet.summary(listed, camera_on=False)
        self.assertEqual((cards[0]["online"], cards[0]["host"]), (True, "192.0.2.5"))
        self.assertEqual((cards[1]["online"], cards[1]["error"]), (False, fleet.tr(fleet.NO_ADDRESS)))
        self.fleet.act(listed, "a", "pause")
        self.assertEqual(self.svc.calls, [("192.0.2.5", "pause")])
        with self.assertRaises(kobra.KobraError):
            self.fleet.act(listed, "b", "pause")

    # 6b: a printer without an address keeps the one it was found at while in use, after another is picked
    def test_a_printer_without_an_address_keeps_where_it_was_found(self):
        self.svc.target = types.SimpleNamespace(host="192.0.2.5", ffmpeg_path="")
        self.fleet.summary(rows(("a", "Shop", "", True), ("b", "Garage", "192.0.2.6", False)), camera_on=False)
        self.svc.target = types.SimpleNamespace(host="192.0.2.6", ffmpeg_path="")
        listed = rows(("a", "Shop", "", False), ("b", "Garage", "192.0.2.6", True))
        cards = self.fleet.summary(listed, camera_on=False)
        self.assertEqual((cards[0]["online"], cards[0]["host"]), (True, "192.0.2.5"))
        self.fleet.act(listed, "a", "pause")
        self.assertEqual(self.svc.calls[-1], ("192.0.2.5", "pause"))
        self.assertEqual(fleet.Fleet(self.svc).summary(listed, camera_on=False)[0]["error"], fleet.tr(fleet.NO_ADDRESS),
                         "a new Fleet (a restart) knows nothing: an address found on the network is never kept")

    # 7 (medium): a picture is sent once per change, not on every ask
    def test_a_picture_is_sent_only_when_the_page_does_not_have_it(self):
        self.fleet.summary(self.rows)
        self.assertTrue(wait_for(lambda: self.fleet.summary(self.rows)[0].get("image")))
        card = self.fleet.summary(self.rows)[0]
        again = self.fleet.summary(self.rows, have={"a": card["image_rev"]})[0]
        self.assertNotIn("image", again)
        self.assertEqual(again["image_rev"], card["image_rev"])
        self.clock.t += fleet.SNAP_EVERY
        self.fleet.summary(self.rows)
        self.assertTrue(wait_for(lambda: self.fleet.summary(self.rows, have={"a": card["image_rev"]})[0].get("image")))

    # 8 (low): a failed stream start is asked again
    def test_a_failed_camera_start_is_tried_again(self):
        self.fleet.summary(self.rows, camera_on=False)   # opens the connections
        printer = self.svc.connections["192.0.2.5"].printer
        printer.fail = True
        self.fleet.summary(self.rows)
        self.assertTrue(wait_for(lambda: printer.captures == 1))
        printer.fail = False
        self.assertTrue(wait_for(lambda: not self.fleet._grabbing))
        self.clock.t += fleet.SNAP_EVERY
        self.fleet.summary(self.rows)
        self.assertTrue(wait_for(lambda: printer.captures >= 2 and self.snaps))

    # 12 (low): the tab and the Device tab's page hold the printers each for themselves
    def test_one_page_hiding_keeps_the_other_pages_printers(self):
        self.fleet.summary(self.rows, camera_on=False, page="tab")
        self.fleet.summary(self.rows, camera_on=False, page="device")
        self.fleet.let_go("device")
        self.assertEqual(self.svc.released, [])
        self.fleet.let_go("tab")
        self.assertEqual(sorted(self.svc.released), ["192.0.2.5", "192.0.2.6"])

    # 13 (low): an action's fresh read is not overwritten by an older one still under way
    def test_an_older_cloud_read_does_not_win_over_an_action(self):
        self.fleet.summary(self.rows, camera_on=False)
        gate = threading.Event()
        slow = self.account.printers
        self.account.printers = lambda: (gate.wait(5), slow())[1]
        self.clock.t += fleet.CLOUD_EVERY
        self.fleet.summary(self.rows, camera_on=False)   # a read starts
        self.fleet.act(self.rows, "c", "pause")
        self.account._projects["7"] = {"print_status": 1, "pause": 1, "progress": 5, "gcode_name": "x.gcode"}
        gate.set()
        self.account.printers = slow
        self.assertTrue(wait_for(lambda: self.fleet.summary(self.rows, camera_on=False)[2]["state"] == "paused"))

    # re-review (a): a page playing the camera itself (MSE/Relay) leaves no frame: no picture, and no second client
    def test_the_printer_in_use_is_not_opened_twice_while_its_camera_plays_without_a_frame(self):
        self.svc.target = types.SimpleNamespace(host="192.0.2.5", ffmpeg_path="")
        self.svc.camera_on, self.svc.camera_mse, self.svc.last_frame = True, True, None   # service._on_video clears it
        self.fleet.summary(self.rows)
        self.assertTrue(wait_for(lambda: self.fleet.summary(self.rows)[1].get("image")))
        self.assertTrue(wait_for(lambda: not self.fleet._grabbing))
        self.assertNotIn(LAN_VIEW["camera_url"], self.snaps)
        self.assertIsNone(self.fleet.summary(self.rows)[0]["image"])
        self.svc.camera_mse = False   # ffmpeg, no frame yet: still no second client
        self.clock.t += fleet.SNAP_EVERY
        self.fleet.summary(self.rows)
        self.assertTrue(wait_for(lambda: not self.fleet._grabbing))
        self.assertNotIn(LAN_VIEW["camera_url"], self.snaps)

    # re-review (8): an unanswered startCapture is asked again
    def test_an_unanswered_camera_start_is_asked_again(self):
        self.fleet.summary(self.rows, camera_on=False)
        printer = self.svc.connections["192.0.2.5"].printer
        printer.fail = "silent"
        self.fleet.summary(self.rows)
        self.assertTrue(wait_for(lambda: printer.captures == 1 and not self.fleet._grabbing))
        self.assertNotIn(LAN_VIEW["camera_url"], self.snaps, "no stream asked for: no picture")
        printer.fail = False
        self.clock.t += fleet.SNAP_EVERY
        self.fleet.summary(self.rows)
        self.assertTrue(wait_for(lambda: printer.captures == 2 and LAN_VIEW["camera_url"] in self.snaps))

    # re-review (b): a new Fleet (the plugin reloaded) never reuses a revision the page still has
    def test_revisions_do_not_start_again_with_a_new_fleet(self):
        self.fleet.summary(self.rows)
        self.assertTrue(wait_for(lambda: self.fleet.summary(self.rows)[0].get("image")))
        rev = self.fleet.summary(self.rows)[0]["image_rev"]
        other = fleet.Fleet(self.svc, lambda m: None, snapshot=self._snap, clock=self.clock)
        self.addCleanup(other.let_go)
        other.summary(self.rows)
        self.assertTrue(wait_for(lambda: other.summary(self.rows)[0].get("image_rev")))
        self.assertGreater(other.summary(self.rows)[0]["image_rev"], rev)

    # re-review (c): a closed service is not read for
    def test_no_cloud_read_once_the_service_is_closed(self):
        self.svc.closed = True
        self.fleet.summary(self.rows, camera_on=False)
        self.assertEqual(self.account.calls, 0)

    # re-review (d): a held printer is not let go while its command runs
    def test_a_hold_ending_during_an_action_does_not_close_the_printer_under_it(self):
        self.fleet.summary(self.rows, camera_on=False)
        conn = self.svc.connections["192.0.2.5"]
        self.svc.during_call = self.fleet.let_go
        self.fleet.act(self.rows, "a", "pause")
        self.assertTrue(self.svc.released, "let go once the command is done")
        self.assertEqual(conn.listeners, [])
        self.assertNotIn("192.0.2.5", self.svc.connections)
        self.svc.during_call = lambda: self.assertIn("192.0.2.5", self.svc.connections)
        self.fleet.act(self.rows, "a", "pause")

    # re-review (e): a stale held connection is dropped without releasing the live one
    def test_a_replaced_connection_is_not_released(self):
        self.fleet.summary(self.rows, camera_on=False)
        old = self.svc.connections["192.0.2.5"]
        new = self.svc.connections["192.0.2.5"] = FakeConn("192.0.2.5", LAN_VIEW)
        self.fleet.summary(self.rows, camera_on=False)
        self.assertEqual(old.listeners, [])
        self.assertNotIn("192.0.2.5", self.svc.released)
        self.assertIs(self.fleet._held["192.0.2.5"], new)

    # open question: the printer in use whose camera the Dashboard plays is not opened a second time
    def test_the_dashboards_camera_frame_is_used_for_the_printer_in_use(self):
        self.svc.target = types.SimpleNamespace(host="192.0.2.5", ffmpeg_path="")
        self.svc.camera_on, self.svc.last_frame = True, JPEG
        self.fleet.summary(self.rows)
        self.assertTrue(wait_for(lambda: self.fleet.summary(self.rows)[0].get("image")))
        self.assertTrue(wait_for(lambda: self.fleet.summary(self.rows)[1].get("image")))
        self.assertEqual(self.snaps, ["http://192.0.2.6:18088/flv"], "only the other printer's stream is opened")
        self.assertTrue(self.fleet.summary(self.rows)[0]["image"].startswith("data:image/jpeg"))


class Actions(unittest.TestCase):
    def setUp(self):
        self.account = FakeAccount([], {})
        self.svc = FakeService({"192.0.2.5": LAN_VIEW}, self.account)
        self.fleet = fleet.Fleet(self.svc, lambda m: None)
        self.addCleanup(self.fleet.let_go)
        self.rows = rows(("a", "Shop", "192.0.2.5", True), ("c", "K2", "cloud:7", False))

    def test_lan_goes_through_the_service_command_and_cloud_through_the_account(self):
        self.assertEqual(self.fleet.act(self.rows, "a", "pause"), {"id": "a", "action": "pause"})
        self.fleet.act(self.rows, "c", "stop")
        self.assertEqual(self.svc.calls, [("192.0.2.5", "pause")])
        self.assertEqual(self.account.orders, [("7", "stop")])

    def test_fleet_refuses_moved_printer_and_passes_approved_job_to_both_transports(self):
        with self.assertRaisesRegex(kobra.KobraError, "print changed"):
            self.fleet.act(self.rows, "a", "stop", "first", "192.0.2.9")
        self.assertEqual(self.svc.calls, [])
        with unittest.mock.patch.object(self.svc, "call") as call, unittest.mock.patch.object(self.account, "control") as control:
            self.fleet.act(self.rows, "a", "stop", "first", "192.0.2.5")
            self.fleet.act(self.rows, "c", "stop", "8", "cloud:7")
            call.assert_called_once_with("192.0.2.5", "stop", job_id="first")
            control.assert_called_once_with("7", "stop", "8")

    def test_only_listed_printers_and_known_actions(self):
        with self.assertRaises(ValueError):
            self.fleet.act(self.rows, "zzz", "pause")
        with self.assertRaises(ValueError):
            self.fleet.act(self.rows, "a", "home")
        self.assertEqual((self.svc.calls, self.account.orders), ([], []))


class Snapshot(unittest.TestCase):
    def test_one_frame_from_ffmpeg_with_frames_1(self):
        seen = []

        def popen(cmd, **kw):
            seen.append(cmd)
            script = "import sys; sys.stdout.buffer.write(b'junk\\xff\\xd8A\\xff\\xd9\\xff\\xd8B\\xff\\xd9')"
            return subprocess.Popen([sys.executable, "-c", script], **kw)
        self.assertEqual(camera.snapshot("http://192.0.2.5/flv", "ffmpeg", popen=popen), b"\xff\xd8A\xff\xd9")
        self.assertEqual(seen[0][-3:], ["-frames:v", "1", "pipe:1"])
        self.assertIn("scale=640:-2", seen[0])   # a card's picture stays small, whatever the live one's size

    def pipes(self):
        """The pipe fds snapshot() makes, to check each is closed (a count of every fd would race other threads)."""
        made, real = [], os.pipe

        def pipe():
            fds = real()
            made.extend(fds)
            return fds
        patcher = unittest.mock.patch.object(camera.os, "pipe", pipe)
        patcher.start()
        self.addCleanup(patcher.stop)
        return made

    def assertClosed(self, fds):
        self.assertTrue(fds)
        for fd in fds:
            with self.assertRaises(OSError, msg="fd %d still open" % fd):
                os.fstat(fd)

    def test_the_read_end_is_closed_whatever_the_launch_raises(self):
        def boom(cmd, **kw):
            raise RuntimeError("bad argument")
        made = self.pipes()
        with self.assertRaises(RuntimeError):
            camera.snapshot("http://192.0.2.5/flv", "ffmpeg", popen=boom)
        self.assertClosed(made)

    def test_no_stream_url_or_no_ffmpeg_is_no_picture(self):
        self.assertIsNone(camera.snapshot("ftp://192.0.2.5/x", "ffmpeg"))

        def missing(cmd, **kw):
            raise FileNotFoundError(cmd[0])
        made = self.pipes()
        self.assertIsNone(camera.snapshot("http://192.0.2.5/flv", "/nonexistent/ffmpeg", popen=missing))
        self.assertClosed(made)

    def test_the_job_picture_read_stops_at_its_limit(self):
        class Resp:
            status = 200

            def read(self, n):
                self.asked = n
                return b"x" * n
        resp = Resp()

        class Conn:
            def __init__(self, *a, **k): pass
            def request(self, *a, **k): pass
            def getresponse(self): return resp
            def close(self): pass
        orig = cloud.http.client.HTTPSConnection
        cloud.http.client.HTTPSConnection = Conn
        try:
            status, data = cloud.https("GET", "h", "/p", {}, limit=fleet.THUMB_MAX + 1)
        finally:
            cloud.http.client.HTTPSConnection = orig
        self.assertEqual((status, resp.asked), (200, fleet.THUMB_MAX + 1))

    def test_a_stream_that_never_answers_is_killed(self):
        def popen(cmd, **kw):
            return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], **kw)
        started = time.monotonic()
        self.assertIsNone(camera.snapshot("http://192.0.2.5/flv", "ffmpeg", timeout=0.3, popen=popen))
        self.assertLess(time.monotonic() - started, 5)


class AccountProjects(unittest.TestCase):
    def test_one_call_gives_each_printers_newest_open_job(self):
        acc = cloud.Account.__new__(cloud.Account)
        acc.call = lambda method, path, body=None: {"data": [
            {"printer_id": 7, "print_status": 1, "id": 3}, {"printer_id": 7, "print_status": 1, "id": 2},
            {"printer_id": 8, "print_status": 2, "id": 1}, {"printer_id": 9, "print_status": 4, "id": 9}]}
        self.assertEqual({k: v["id"] for k, v in acc.active_projects().items()}, {"7": 3, "9": 9})
        self.assertEqual(acc.active_project(7)["id"], 3)
        self.assertIsNone(acc.active_project(8))


class PluginMessage(unittest.TestCase):
    """plugin.py's "fleet" message: cards, actions and hidden, each answered from its own thread with the saved rows."""

    def test_the_page_message_reaches_the_fleet_and_is_answered(self):
        from unittest import mock

        class Case(test_edges_plugin.PageCase):
            def runTest(inner):
                fake = mock.Mock()
                fake.summary.return_value = [{"id": "a"}]
                fake.act.return_value = {"id": "a", "action": "pause"}
                inner.patch(plugin, "printers_fleet", lambda svc: fake)
                inner.patch(plugin, "printer_summaries", lambda: [{"id": "a", "host": "cloud:7"}])
                for i, msg in enumerate(({"type": "fleet", "have": {"a": 3}},
                                         {"type": "fleet", "printer": "a", "action": "pause", "host": "cloud:7", "job_id": "8"},
                                         {"type": "fleet", "hidden": True}, {"type": "fleet", "camera": False})):
                    inner.page.handle({**msg, "id": i})
                    self.assertTrue(wait_for(lambda: inner.replies(i)), msg)
                self.assertEqual([r.get("result") for r in inner.replies() if r["id"] < 10],
                                 [{"printers": [{"id": "a"}]}, {"id": "a", "action": "pause"}, {}, {"printers": [{"id": "a"}]}])
                used = []
                inner.patch(plugin, "use_printer", lambda pid: used.append(pid) or pid == "a")
                inner.page.handle({"type": "fleet", "printer": "a", "use": True, "id": 10})
                inner.page.handle({"type": "fleet", "printer": "zz", "use": True, "id": 11})
                self.assertTrue(wait_for(lambda: inner.replies(10) and inner.replies(11)))
                self.assertEqual(inner.replies(10)[0]["result"], {"id": "a"})
                self.assertIn("not in Settings > Printers", inner.replies(11)[0]["error"])
                self.assertEqual(sorted(used), ["a", "zz"])
                self.assertEqual(fake.summary.call_args_list[0].args[3], {"a": 3}, "the pictures the page has")
                fake.act.assert_called_once_with([{"id": "a", "host": "cloud:7"}], "a", "pause", "8", "cloud:7")
                fake.let_go.assert_called_once_with("tab")
                self.assertEqual([c.args[1:3] for c in fake.summary.call_args_list], [(True, "tab"), (False, "tab")])
        result = unittest.TestResult()
        Case().run(result)
        self.assertEqual(result.errors + result.failures, [])


class ServiceFrame(unittest.TestCase):
    def test_the_tabs_camera_frame_is_kept_until_the_camera_stops(self):
        import shutil
        import tempfile
        import service
        from test_service import FakeCamera, FakeSpoolman
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        svc = service.Service(lambda m: None, lambda m: None, cert_dir=folder, tls=lambda: None,
                              camera_factory=FakeCamera, relay_factory=FakeCamera, spoolman_factory=FakeSpoolman)
        self.addCleanup(svc.close)
        svc._on_frame(JPEG)
        self.assertEqual(svc.last_frame, JPEG)
        svc.stop_cameras()
        self.assertIsNone(svc.last_frame)


class ImageRevisions(unittest.TestCase):
    host = "192.0.2.5"

    def setUp(self):
        self.rows = rows(("a", "Shop", self.host, True))
        self.wall = self.enterContext(unittest.mock.patch.object(fleet, "time", wraps=time)).time
        self.wall.return_value = 1_800_000_000.0
        self.enterContext(unittest.mock.patch.object(fleet.Fleet, "_last_rev", 0))

    def new_fleet(self):
        svc = FakeService({self.host: LAN_VIEW})
        svc.target, svc.camera_on = types.SimpleNamespace(host=self.host), True
        tab = fleet.Fleet(svc, clock=Clock())
        tab._reaper = object()   # drive the grabs synchronously, with no background threads
        tab.summary(self.rows, camera_on=False)
        return tab

    def grab(self, tab, frame, have=0):
        tab.svc.last_frame = frame
        tab._grab(self.host, tab.svc.connections[self.host])
        card = tab.summary(self.rows, have={"a": have})[0]
        self.assertIs(type(card["image_rev"]), int)
        self.assertTrue(0 < card["image_rev"] < 1 << 53)
        return card

    def test_same_millisecond_different_picture_is_sent_once(self):
        first = self.grab(self.new_fleet(), JPEG)
        tab = self.new_fleet()
        png = b"\x89PNG\r\n\x1a\nnew"
        changed = self.grab(tab, png, first["image_rev"])
        self.assertEqual(changed.get("image"), "data:image/png;base64,iVBORw0KGgpuZXc=")
        self.assertGreater(changed["image_rev"], first["image_rev"])
        same = self.grab(tab, png, changed["image_rev"])
        self.assertEqual(same["image_rev"], changed["image_rev"])
        self.assertNotIn("image", same)

    def test_new_fleet_is_ahead_of_all_previous_updates(self):
        tab = self.new_fleet()
        for n in range(8):
            last = self.grab(tab, b"\xff\xd8%d\xff\xd9" % n)
        self.wall.return_value += .001
        self.assertGreater(self.grab(self.new_fleet(), JPEG)["image_rev"], last["image_rev"])

    def test_new_fleet_after_the_clock_moves_back(self):
        first = self.grab(self.new_fleet(), JPEG)
        self.wall.return_value -= 3600
        self.assertGreater(self.grab(self.new_fleet(), JPEG)["image_rev"], first["image_rev"])

    def test_an_unsafe_js_revision_sends_the_picture_instead_of_trusting_the_cache(self):
        fleet.Fleet._last_rev = (1 << 53) - 1
        tab = self.new_fleet()
        tab.svc.last_frame = JPEG
        tab._grab(self.host, tab.svc.connections[self.host])
        card = tab.summary(self.rows, have={"a": 0})[0]
        self.assertEqual(card["image_rev"], 0)
        self.assertTrue(card["image"].startswith("data:image/jpeg;base64,"))

    def test_concurrent_fleets_never_share_a_revision(self):
        from concurrent.futures import ThreadPoolExecutor

        def revisions(i):
            tab = self.new_fleet()
            return [self.grab(tab, b"\xff\xd8%d/%d\xff\xd9" % (i, n))["image_rev"] for n in range(16)]

        with ThreadPoolExecutor(max_workers=4) as pool:
            batches = list(pool.map(revisions, range(4)))
        self.assertEqual(len({rev for batch in batches for rev in batch}), 4 * 16)
        for batch in batches:
            self.assertEqual(batch, sorted(batch))


if __name__ == "__main__":
    unittest.main()
