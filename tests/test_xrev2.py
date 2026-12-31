"""Outside review, round 2 (kobracontrol): each finding as the test that shows it.
Run: python3 -m unittest tests/test_xrev2.py -v"""

import gc
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src", "kobracontrol")
sys.path[:0] = [SRC, os.path.join(ROOT, "tests")]

import test_plugin  # noqa: E402  (installs the fake orca module first)
import filelock  # noqa: E402
import jobs  # noqa: E402
import pagehost  # noqa: E402
import plugin  # noqa: E402
import printsetup  # noqa: E402
import settings  # noqa: E402
import usage  # noqa: E402


def ledger_file(case):
    folder = case.enterContext(tempfile.TemporaryDirectory())
    return os.path.join(folder, "ledger.json")


def on_disk(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


class LiveClaim(unittest.TestCase):
    """codex 1, agy 2: a second window leaves a live window's booking alone; only a dead owner's is recovered."""

    def booking(self, path):
        a = usage.Ledger(usage.LedgerStore(path, log=lambda m: None))
        job = usage.Job("192.0.2.10", "part.gcode", {0: 2.0}, {0: 7})
        a.add(job)
        a.observe(job.host, "printing", job.path)
        self.assertEqual(a.observe(job.host, "finished", ""), [(job, "book")])
        return a, job

    def test_a_second_window_keeps_the_live_claim(self):
        path = ledger_file(self)
        a, job = self.booking(path)
        self.assertTrue(a.begin_use(job, 0, 2.0))   # mid-booking: the sending marker is on disk
        b = usage.Ledger(usage.LedgerStore(path, log=lambda m: None))
        self.assertEqual(b.unconfirmed, [])   # not "OrcaSlicer closed while this was being recorded"
        self.assertEqual(b.observe(job.host, "finished", ""), [])
        saved = on_disk(path)["jobs"]
        self.assertEqual([(j["id"], j["claimed_by"], j["sending"]) for j in saved], [(job.id, a.owner, {"0": 2.0})])

    def test_begin_use_refuses_when_the_job_is_gone_from_the_file(self):
        path = ledger_file(self)
        a, job = self.booking(path)
        data = on_disk(path)
        data["jobs"] = []   # another window removed it
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        self.assertFalse(a.begin_use(job, 0, 2.0))
        self.assertEqual(job.per_slot, {0: 2.0})   # nothing taken off: nothing will be sent

    def test_a_dead_owners_claim_is_recovered(self):
        path = ledger_file(self)
        code = ("import sys; sys.path.insert(0, %r); import usage\n"
                "a = usage.Ledger(usage.LedgerStore(%r, log=lambda m: None))\n"
                "j = usage.Job('192.0.2.10', 'part.gcode', {0: 2.0}, {0: 7}); a.add(j)\n"
                "a.observe(j.host, 'printing', j.path); a.observe(j.host, 'finished', '')\n"
                "a.begin_use(j, 0, 2.0)\n") % (SRC, path)
        subprocess.run([sys.executable, "-c", code], check=True, timeout=30)   # that window crashed mid-booking
        b = usage.Ledger(usage.LedgerStore(path, log=lambda m: None))
        self.assertEqual(len(b.unconfirmed), 1)   # what it was sending is listed for the user to check
        self.assertIn("OrcaSlicer closed", b.unconfirmed[0]["error"])


class OwnerFiles(unittest.TestCase):
    def test_close_is_idempotent_with_or_without_a_file(self):
        ledger = usage.Ledger(usage.LedgerStore(ledger_file(self)))
        owner = ledger.store.owner_path(ledger.owner)
        self.assertTrue(filelock.alive(owner))
        ledger.close()
        ledger.close()
        self.assertFalse(filelock.alive(owner))
        usage.Ledger().close()
        with mock.patch.object(filelock, "hold", return_value=None):
            usage.Ledger(usage.LedgerStore(ledger_file(self))).close()

    def test_a_discarded_ledger_closes_the_lock_even_in_a_cycle(self):
        ledger = usage.Ledger(usage.LedgerStore(ledger_file(self)))
        ledger.loop = ledger
        handle = ledger._owner_lock
        self.assertFalse(handle.closed)
        del ledger
        gc.collect()
        self.assertTrue(handle.closed)

    def test_files_of_closed_windows_are_removed(self):
        path = ledger_file(self)
        a = usage.Ledger(usage.LedgerStore(path, log=lambda m: None))
        mine = a.store.owner_path(a.owner)
        gone = a.store.owner_path("deadbeef")
        with open(gone, "w"):
            pass
        usage.Ledger(usage.LedgerStore(path, log=lambda m: None))
        self.assertTrue(os.path.exists(mine))
        self.assertFalse(os.path.exists(gone))


class FailedClaimSave(unittest.TestCase):
    """agy 1: observe() and due() hand out nothing when the claim could not be saved."""

    def test_observe_returns_nothing_without_a_saved_claim(self):
        path = ledger_file(self)
        a = usage.Ledger(usage.LedgerStore(path, log=lambda m: None))
        self.addCleanup(a.close)   # before its folder goes: Windows cannot remove the open owner lock
        job = usage.Job("192.0.2.10", "part.gcode", {0: 2.0}, {0: 7})
        a.add(job)
        a.observe(job.host, "printing", job.path)
        with mock.patch.object(a.store, "save", side_effect=filelock.Busy("busy")):
            self.assertEqual(a.observe(job.host, "finished", ""), [])
        self.assertEqual(a.observe(job.host, "finished", ""), [(job, "book")])   # saved now: handed out once

    def test_due_returns_nothing_without_a_saved_claim(self):
        path = ledger_file(self)
        a = usage.Ledger(usage.LedgerStore(path, log=lambda m: None))
        self.addCleanup(a.close)   # before its folder goes: Windows cannot remove the open owner lock
        job = usage.Job("192.0.2.10", "part.gcode", {0: 2.0}, {0: 7})
        a.add(job)
        a.observe(job.host, "printing", job.path)
        self.assertEqual(a.observe(job.host, "finished", ""), [(job, "book")])
        a.retry_later(job, now=0)   # Spoolman was unreachable: tried again later
        with mock.patch.object(a.store, "save", side_effect=filelock.Busy("busy")):
            self.assertEqual(a.due(now=10 ** 10), [])
        self.assertEqual(a.due(now=10 ** 10), [job])


class UploadOnlyHost(unittest.TestCase):
    """codex 2: Upload only sends to the printer its print setup chose, not the one selected now."""

    def test_upload_only_goes_to_the_chosen_printer(self):
        class Svc(jobs.JobsMixin):
            def __init__(self):
                self.lock = threading.RLock()
                self.target = SimpleNamespace(host="192.0.2.20")
                self.sent = []

            def wait_located(self, timeout):
                pass

            def ready(self, host):
                return SimpleNamespace(host=host, start_lock=threading.Lock())

            def _data(self, conn):
                return {"state": "printing", "filename": "other.gcode", "can": {"print": False}}

            def _send(self, conn, path, name, plate, keep=False, **_):
                self.sent.append((conn.host, keep, conn.start_lock.locked()))
                return name, 10, None
        folder = tempfile.mkdtemp()
        svc = Svc()
        with mock.patch.object(plugin, "_storage", return_value=folder), mock.patch.object(plugin, "service", return_value=svc), \
                mock.patch.object(plugin, "get_store", return_value=SimpleNamespace(effective=lambda: {})):
            key = plugin.keep_setup({"host": "192.0.2.10", "upload_only": True, "trays": [], "filaments": [], "task": {},
                                     "auto_feed": None, "name": "part", "remember": lambda: None, "weights": {}})
            code = os.path.join(folder, "part.gcode")
            with open(code, "w") as f:
                f.write("G90\n" + printsetup.setup_line({"id": key}))
            plugin._bridge_upload(code, "part.gcode", 1, True)
        self.assertEqual(svc.sent, [("192.0.2.10", True, True)])


class SettingsBeforePermissions(unittest.TestCase):
    """codex 3 and agy 3: a damaged settings.json is set aside only after the permissions were asked for, and a file
    that can't be read right now (an OSError) is never set aside."""

    def test_registration_writes_nothing_before_the_permissions(self):
        folder = tempfile.mkdtemp()
        bad = os.path.join(folder, "settings.json")
        with open(bad, "w") as f:
            f.write("not json")
        state = {"asked": False, "early": []}

        def hook(event, args):
            if event in ("os.rename", "os.replace") and str(args[0]) == bad and not state["asked"]:
                state["early"].append(event)
        sys.addaudithook(hook)

        def ask(**kw):
            state["asked"] = True
        test_plugin.isolate(self)
        with mock.patch.object(plugin, "_storage_dir", folder), mock.patch.object(plugin, "_store", None), \
                mock.patch.object(plugin.orca, "request_permissions", side_effect=ask):
            plugin.KobraControl().register_capabilities()
            self.assertTrue(state["asked"])
            self.assertEqual(state["early"], [])
            plugin.get_store().effective()   # after the permissions: now set aside
            self.assertFalse(os.path.exists(bad) and open(bad).read() == "not json")
            self.assertTrue(any(n.startswith("settings.json.bad-") for n in os.listdir(folder)))

    @unittest.skipIf(os.name == "nt" or os.geteuid() == 0, "file modes")
    def test_an_unreadable_file_is_not_set_aside(self):
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, "settings.json")
        settings.Store(path).update({"bridge_port": 9001})
        os.chmod(path, 0)
        self.addCleanup(os.chmod, path, 0o600)
        settings.Store(path)
        self.assertTrue(os.path.exists(path))
        self.assertFalse(any(".bad-" in n for n in os.listdir(folder)))
        os.chmod(path, 0o600)
        self.assertEqual(settings.Store(path).effective()["bridge_port"], 9001)


class OldSetupFiles(unittest.TestCase):
    """agy 4: print setup files nobody took are removed once old."""

    def test_old_files_are_pruned(self):
        folder = tempfile.mkdtemp()
        with mock.patch.object(plugin, "_storage", return_value=folder):
            old = plugin.keep_setup({"host": "h", "remember": lambda: None})
            path = os.path.join(folder, plugin.SETUPS_DIR, old + ".json")
            os.utime(path, (time.time() - plugin.SETUP_TTL - 60,) * 2)
            plugin.keep_setup({"host": "h", "remember": lambda: None})
        self.assertFalse(os.path.exists(path))
        self.assertEqual(len(os.listdir(os.path.join(folder, plugin.SETUPS_DIR))), 1)


class KeyBroadcast(unittest.TestCase):
    """codex (agy 7 still open): the tab's config, pushed to the Device tab page too, carries no bridge key there."""

    def test_the_device_tab_copy_has_no_key(self):
        channel = pagehost.Channel()
        sid = "a" * 32
        channel.incoming(sid, {})
        running = SimpleNamespace(pages=SimpleNamespace(channel=channel))
        got = []
        with mock.patch.object(plugin, "_bridge", running):
            plugin.to_pages({"type": "config", "bridge": {"key": "secret-key", "port": 8765, "printer_keys": [{"id": "a", "name": "A", "key": "k2"}]}}, got.append)
        self.assertEqual(got[0]["bridge"]["key"], "secret-key")   # the tab shows it
        self.assertEqual(channel.poll(sid, wait=0)[0]["bridge"], {"key": "", "port": 8765, "printer_keys": []})


if __name__ == "__main__":
    unittest.main()
