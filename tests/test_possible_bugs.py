"""review-kobra's possible bugs (0.23.8 report), each as the test that shows it.
Run: python3 -m unittest tests/test_possible_bugs.py -v"""

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src", "kobracontrol")
sys.path[:0] = [SRC, os.path.join(ROOT, "tests")]

import connection  # noqa: E402
import filelock  # noqa: E402
import kobra  # noqa: E402
import peers  # noqa: E402
import settings  # noqa: E402
import spooler_bridge as sb  # noqa: E402
import usage  # noqa: E402
from test_edges_service import FakePrinter, new_conn  # noqa: E402
from test_service import wait  # noqa: E402
import test_service  # noqa: E402
import test_usage  # noqa: E402


class OpenLeak(unittest.TestCase):
    """1: anything raised after the session opened closes it (a one-client printer stays free) and goes on up."""

    def test_an_error_while_noting_the_certificate_closes_the_session(self):
        pins = mock.Mock()
        pins.check.side_effect = RuntimeError("broken pins file")
        conn, _ = new_conn(self, pins=pins)
        made = []
        with mock.patch.object(kobra, "Printer", lambda *a, **k: made.append(FakePrinter(*a, **k)) or made[-1]):
            with self.assertRaises(RuntimeError):
                conn._open()
        self.assertTrue(made[0].closed)
        self.assertIsNone(conn.printer)


class OpenDropRace(unittest.TestCase):
    """2: the session drops between the last check and "connected": the page must not show connected."""

    def test_a_drop_at_the_last_moment_is_not_connected(self):
        conn, _ = new_conn(self)

        class Flaky(FakePrinter):
            reads = 0

            @property
            def connected(self):
                Flaky.reads += 1
                if Flaky.reads == 2 and self._up:   # dropped on the reader thread, right after the check
                    self._up = False
                    self.kw["on_disconnect"]("closed")
                return self._up

            @connected.setter
            def connected(self, value):
                self._up = value
        with mock.patch.object(kobra, "Printer", Flaky):
            conn._open()
        self.assertFalse(conn.view()["connected"])


class HttpsCamera(test_service.Base):
    """3: an https stream with the page's player on goes to ffmpeg (Relay reads http only) instead of looping: copied
    for the player, decoded to pictures when that can't be done."""

    def test_https_goes_to_ffmpeg(self):
        url = "https://127.0.0.1:18088/live/t"
        self.fake.report("info/report", {"type": "info", "action": "update", "state": "success",
                                         "data": {"urls": {"rtspUrl": url}}})
        wait(lambda: self.conn.view()["camera_url"] == url)
        self.svc.touch(camera=True, mse=True)
        wait(lambda: "start" in self.svc.ffmpeg_relay.calls)
        self.svc._on_ffmpeg_relay_error("unsupported", "the camera stream is not H.264")
        wait(lambda: "start" in self.svc.camera.calls)
        self.assertNotIn("start", self.svc.relay.calls)


class LabelPrefix(unittest.TestCase):
    """4: a Kobra 3 never gets a Kobra 3 Max preset; "Anycubic Kobra X 0.4" still matches "Anycubic Kobra X"."""

    def test_only_a_nozzle_size_after_the_label(self):
        prof = {"version": 1, "filaments": {"70": {"anycubic kobra 3 max 0.4": "_local/spooler/Max",
                                                   "anycubic kobra x 0.4 nozzle": "_local/spooler/X"}}}
        self.assertIsNone(sb.profile_lookup(prof, 70, "Anycubic Kobra 3"))
        self.assertEqual(sb.profile_lookup(prof, 70, "Anycubic Kobra 3 Max"), "_local/spooler/Max")
        self.assertEqual(sb.profile_lookup(prof, 70, "Anycubic Kobra X"), "_local/spooler/X")
        self.assertIsNone(sb.profile_lookup(prof, 70, "Anycubic Kobra"))


class NeverWriteUnlocked(unittest.TestCase):
    """5: another window holding the lock past the wait fails the save (logged, said); it is never written unlocked."""

    def setUp(self):
        self.folder = self.enterContext(tempfile.TemporaryDirectory())

    def hold(self, path):
        code = ("import sys, time; sys.path.insert(0, %r); import filelock\n"
                "with filelock.locked(%r, wait=5):\n"
                "    print('held', flush=True); time.sleep(4)") % (SRC, path)
        proc = self.enterContext(subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True))
        self.addCleanup(proc.kill)   # before Popen.__exit__ closes stdout and waits for the child
        self.assertEqual(proc.stdout.readline().strip(), "held")

    def test_the_lock_raises_busy_after_the_wait(self):
        path = os.path.join(self.folder, "shared.json")
        self.hold(path)
        ran = []
        with self.assertRaises(filelock.Busy):
            with filelock.locked(path, wait=0.2):
                ran.append(1)
        self.assertEqual(ran, [])
        self.assertIsInstance(filelock.Busy("x"), OSError)   # the callers' OSError handling covers it

    def test_settings_are_not_saved_and_say_why(self):
        path = os.path.join(self.folder, "settings.json")
        store = settings.Store(path)
        store.update({"bridge_port": 9001})
        self.hold(path)
        with mock.patch.object(filelock, "WAIT_S", 0.2), self.assertRaises(filelock.Busy) as e:
            store.update({"bridge_port": 9002})
        self.assertIn("another OrcaSlicer window", str(e.exception))
        with open(path, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["bridge_port"], 9001)

    def test_a_lock_file_that_cannot_be_made_is_busy_too(self):
        blocker = os.path.join(self.folder, "a-file")
        with open(blocker, "w"):
            pass
        with self.assertRaises(filelock.Busy):
            with filelock.locked(os.path.join(blocker, "x.json")):
                pass

    def test_spoolers_print_history_skips_the_print_quietly(self):
        root = self.folder
        logs = []
        link = peers.SpoolerLink(root, log=logs.append)
        path = peers.peer_file(root, peers.SELF, peers.PRINTS_FILE)
        self.hold(path)
        with mock.patch.object(filelock, "WAIT_S", 0.2):
            link.note_print({"id": "j1", "spoolman": ""})   # never raises
        self.assertFalse(os.path.exists(path))
        self.assertTrue(any("another OrcaSlicer window" in m for m in logs), logs)


class TwoWindowsOneFile(test_usage.LedgerCase):
    """6: the same file sent from two windows is one print: booked once."""

    def test_booked_once(self):
        a, b = self.start(), self.start()
        self.remember(a)
        self.remember(b)
        self.feed(a, ("printing", "part.gcode"))
        self.feed(b, ("printing", "part.gcode"))
        self.feed(a, ("finished", ""))
        self.feed(b, ("finished", ""))
        self.assertEqual(sorted(test_usage.FakeSpoolman.uses), [(7, 2.0), (9, 3.0)])


class CloudFinish(test_usage.LedgerCase):
    """7: the cloud says a printer is busy or free, never "finished": a print seen active that ends near 100 % is
    booked; one that ends earlier is listed for the user to check, never booked blind."""

    def cloud(self, state, filename, progress):
        return {"state": state, "filename": filename, "progress": progress, "transport": "cloud"}

    def test_active_then_idle_near_the_end_books(self):
        host = self.start()
        self.remember(host)
        for v in (self.cloud("printing", "part.gcode", 40), self.cloud("printing", "part.gcode", 99),
                  self.cloud("idle", "part.gcode", 0)):
            host.track(test_usage.PRINTER, v)
        self.assertEqual(sorted(test_usage.FakeSpoolman.uses), [(7, 2.0), (9, 3.0)])

    def test_active_then_idle_early_is_for_the_user_to_check(self):
        host = self.start()
        self.remember(host)
        for v in (self.cloud("printing", "part.gcode", 40), self.cloud("idle", "part.gcode", 0)):
            host.track(test_usage.PRINTER, v)
        self.assertEqual(test_usage.FakeSpoolman.uses, [])
        self.assertTrue(self.saved()["unconfirmed"])
        self.assertTrue(any("Anycubic Cloud doesn't say whether it finished" in n for n in host.notices), host.notices)

    def test_the_lan_is_unchanged(self):   # idle after printing on the LAN is not a finish
        host = self.start()
        self.remember(host)
        host.track(test_usage.PRINTER, {"state": "printing", "filename": "part.gcode", "progress": 99})
        host.track(test_usage.PRINTER, {"state": "idle", "filename": "part.gcode", "progress": 0})
        self.assertEqual(test_usage.FakeSpoolman.uses, [])


if __name__ == "__main__":
    unittest.main()
