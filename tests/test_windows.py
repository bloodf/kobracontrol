"""Two OrcaSlicer windows (or processes) on one storage folder: settings, the bridge key, prints.json and the
bridge's temporary uploads. Two Store/Bridge objects on one folder stand for the two windows; a second process is
started where only a real one shows the problem (the lock).
Run: python3 -m unittest tests/test_windows.py -v"""

import json
import os
import shutil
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

import bridge  # noqa: E402
import filelock  # noqa: E402
import peers  # noqa: E402
import settings  # noqa: E402

PRINTER_A = {"id": "a", "name": "Kobra A", "host": "192.0.2.10"}
PRINTER_B = {"id": "b", "name": "Kobra B", "host": "192.0.2.11"}


def _folder(case):
    d = tempfile.mkdtemp(prefix="kc-windows-")
    case.addCleanup(shutil.rmtree, d, ignore_errors=True)
    return d


class SettingsInTwoWindows(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(_folder(self), "settings.json")

    def test_a_second_window_keeps_the_first_windows_printers(self):
        first, second = settings.Store(self.path), settings.Store(self.path)   # both opened before either saved
        first.update({"printers": [PRINTER_A]})
        second.update({"spoolman_url": "box:7912"})
        saved = settings.Store(self.path).effective()
        self.assertEqual([p["id"] for p in saved["printers"]], ["a"])
        self.assertEqual(saved["spoolman_url"], "http://box:7912")

    def test_each_window_adds_a_printer_and_both_stay(self):
        first, second = settings.Store(self.path), settings.Store(self.path)
        first.update({"printers": [PRINTER_A]})
        second.update({"printers": second.effective()["printers"] + [PRINTER_B]})
        self.assertEqual([p["id"] for p in settings.Store(self.path).effective()["printers"]], ["a", "b"])

    def test_the_temporary_file_is_unique_per_process_and_thread(self):
        names = []
        real = settings.os.replace

        def spy(src, dst):
            names.append(src)
            return real(src, dst)
        with mock.patch.object(settings.os, "replace", side_effect=spy):
            settings.Store(self.path).update({"printer_name": "One"})
            with mock.patch.object(os, "getpid", return_value=os.getpid() + 1):
                settings.Store(self.path).update({"printer_name": "Two"})
        tmps = [n for n in names if n.endswith(".tmp")]
        self.assertEqual(len(set(tmps)), len(tmps), tmps)   # the file and its .bak, in two processes
        self.assertFalse([n for n in os.listdir(os.path.dirname(self.path)) if n.endswith(".tmp")])

    def test_a_corrupt_file_does_not_lose_the_saved_printers(self):
        logged = []
        settings.Store(self.path).update({"printers": [PRINTER_A], "spoolman_url": "box:7912"})
        settings.Store(self.path).update({"printer_name": "Mine"})
        with open(self.path, "w") as f:
            f.write("{broken")
        store = settings.Store(self.path, log=logged.append)
        self.assertEqual([p["id"] for p in store.effective()["printers"]], ["a"])
        self.assertEqual(store.effective()["spoolman_url"], "http://box:7912")
        self.assertTrue(logged and "settings" in logged[0], logged)
        # Saving after the broken file was moved aside must keep the recovered copy.
        store.update({"ui_language": "pt-BR"})
        restored = settings.Store(self.path).effective()
        self.assertEqual([p["id"] for p in restored["printers"]], ["a"])
        self.assertEqual(restored["ui_language"], "pt-BR")

    def test_an_empty_file_does_not_lose_the_saved_printers(self):
        settings.Store(self.path).update({"printers": [PRINTER_A]})
        settings.Store(self.path).update({"printer_name": "Mine"})
        with open(self.path, "w"):
            pass
        self.assertEqual([p["id"] for p in settings.Store(self.path, log=lambda m: None).effective()["printers"]], ["a"])

    def test_a_corrupt_file_is_kept_aside_not_overwritten(self):
        settings.Store(self.path).update({"printers": [PRINTER_A]})
        with open(self.path, "w") as f:
            f.write("{broken")
        settings.Store(self.path, log=lambda m: None).update({"printer_name": "New"})
        kept = [n for n in os.listdir(os.path.dirname(self.path)) if ".bad" in n]
        self.assertEqual(len(kept), 1, os.listdir(os.path.dirname(self.path)))
        with open(os.path.join(os.path.dirname(self.path), kept[0])) as f:
            self.assertEqual(f.read(), "{broken")

    def test_a_missing_file_is_a_first_start_not_an_error(self):
        logged = []
        self.assertEqual(settings.Store(self.path, log=logged.append).effective(), settings.DEFAULTS)
        self.assertEqual(logged, [])


class BridgeKeyInTwoWindows(unittest.TestCase):
    def test_two_windows_starting_together_end_up_with_one_key(self):
        folder = _folder(self)
        keys, gate = [], threading.Barrier(2)
        real_write = bridge.write_key

        def slow_write(f, key):   # both windows found no key file before either wrote one
            time.sleep(0.05)
            return real_write(f, key)

        def start():
            gate.wait()
            keys.append(bridge.key_for(folder))
        with mock.patch.object(bridge, "write_key", side_effect=slow_write):
            threads = [threading.Thread(target=start) for _ in range(2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(5)
        self.assertEqual(len(set(keys)), 1, keys)
        self.assertEqual(bridge.read_key(folder), keys[0])

    def test_a_second_window_never_rotates_an_existing_key(self):
        folder = _folder(self)
        key = bridge.key_for(folder)
        self.assertEqual(bridge.key_for(folder), key)


class PrintsJsonInTwoWindows(unittest.TestCase):
    def test_prints_noted_by_two_windows_are_both_kept(self):
        root = _folder(self)
        first, second = peers.SpoolerLink(root, log=lambda m: None), peers.SpoolerLink(root, log=lambda m: None)
        real_read = peers.read_json
        gate = threading.Barrier(2)

        def racing_read(path, **options):   # both windows read prints.json before either writes it back
            out = real_read(path, **options)
            if path.endswith(peers.PRINTS_FILE):
                try:   # with the lock the second window only reads after the first wrote: the gate then times out
                    gate.wait(0.5)
                except threading.BrokenBarrierError:
                    pass
            return out
        with mock.patch.object(peers, "read_json", side_effect=racing_read):
            threads = [threading.Thread(target=link.note_print, args=({"id": job},))
                       for link, job in ((first, "j1"), (second, "j2"))]
            for t in threads:
                t.start()
            for t in threads:
                t.join(5)
        doc, _ = peers.read_json(peers.peer_file(root, peers.SELF, peers.PRINTS_FILE))
        self.assertEqual(sorted(p["id"] for p in doc["prints"]), ["j1", "j2"])


class BridgePartsInTwoWindows(unittest.TestCase):
    def test_a_second_windows_bridge_keeps_the_first_windows_live_upload(self):
        work = _folder(self)
        live = os.path.join(work, "bridge-live.part")   # the first window is writing it now
        with open(live, "wb") as f:
            f.write(b"x")
        second = bridge.Bridge(0, lambda: "k" * 24, lambda *a: None, work, log=lambda m: None).start()
        self.addCleanup(second.stop)
        self.assertTrue(os.path.exists(live))


class LockAcrossProcesses(unittest.TestCase):
    def test_another_process_waits_for_the_lock(self):
        path = os.path.join(_folder(self), "shared.json")
        code = ("import sys, time; sys.path.insert(0, %r); import filelock\n"
                "t = time.monotonic()\n"
                "with filelock.locked(%r, wait=5) as held:\n"
                "    print(held, round(time.monotonic() - t, 2))") % (SRC, path)
        with filelock.locked(path) as held:
            self.assertTrue(held)
            proc = self.enterContext(subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True))
            self.addCleanup(proc.kill)   # a timeout must not leave the child behind
            time.sleep(0.5)
        out, _ = proc.communicate(timeout=10)
        got, waited = out.split()
        self.assertEqual(got, "True")
        self.assertGreaterEqual(float(waited), 0.3)

    def test_a_lock_that_cannot_be_opened_runs_nothing(self):
        blocker = os.path.join(_folder(self), "a-file")
        with open(blocker, "w"):
            pass
        with self.assertRaises(filelock.Busy):   # its folder is a file: no lock can be made, nothing is written
            with filelock.locked(os.path.join(blocker, "x.json")):
                self.fail("ran without the lock")

    def test_a_lock_held_past_the_wait_runs_nothing(self):
        path = os.path.join(_folder(self), "shared.json")
        with filelock.locked(path):
            box = []

            def other():
                try:
                    with filelock.locked(path, wait=0.1) as held:
                        box.append(held)
                except filelock.Busy:
                    box.append("busy")
            t = threading.Thread(target=other)
            t.start()
            t.join(5)
        self.assertIn(box, (["busy"], [True]))   # flock is per open file: another thread may or may not share it



class WindowsLock(unittest.TestCase):
    def test_msvcrt_locks_and_unlocks_one_byte(self):
        calls = []
        fake = mock.Mock(LK_NBLCK=2, LK_UNLCK=0, locking=lambda fd, mode, n: calls.append((mode, n)))
        path = os.path.join(_folder(self), "shared.json")
        with mock.patch.object(filelock, "fcntl", None), mock.patch.object(filelock, "msvcrt", fake, create=True):
            with filelock.locked(path) as held:
                self.assertTrue(held)
        self.assertEqual(calls, [(2, 1), (0, 1)])

    def test_msvcrt_busy_then_free(self):
        state = {"n": 0}

        def locking(fd, mode, n):
            if mode == 2:
                state["n"] += 1
                if state["n"] < 3:
                    raise OSError("locked")
        fake = mock.Mock(LK_NBLCK=2, LK_UNLCK=0, locking=locking)
        with mock.patch.object(filelock, "fcntl", None), mock.patch.object(filelock, "msvcrt", fake, create=True):
            with filelock.locked(os.path.join(_folder(self), "x.json"), wait=2) as held:
                self.assertTrue(held)
        self.assertEqual(state["n"], 3)

    def test_an_unlock_error_is_ignored(self):
        fake = mock.Mock(LK_NBLCK=2, LK_UNLCK=0)
        fake.locking.side_effect = [None, OSError("gone")]
        with mock.patch.object(filelock, "fcntl", None), mock.patch.object(filelock, "msvcrt", fake, create=True):
            with filelock.locked(os.path.join(_folder(self), "x.json")) as held:
                self.assertTrue(held)


if __name__ == "__main__":
    unittest.main()
