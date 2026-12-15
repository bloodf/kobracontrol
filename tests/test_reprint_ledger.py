"""A finished print and the next send of the same file have separate booking lifetimes."""

import json
import os
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import peers  # noqa: E402
import usage  # noqa: E402
from test_usage import PRINTER, FakeSpoolman, LedgerCase  # noqa: E402


class ReprintTests(LedgerCase):
    def send(self, host, grams=2.09):
        return host.remember_job("gcodes/Part.GCode", {0: 0}, [{"index": 0, "weight": grams}])

    def sending(self, host):
        job = self.send(host, 0.23)
        self.feed(host, ("printing", job.path))
        self.assertEqual(host.ledger.observe(PRINTER, "finished", ""), [(job, "book")])
        self.assertTrue(host.ledger.begin_use(job, 0, 0.23))
        return job

    def test_retry_keeps_the_active_reprint_and_both_print_ids(self):
        host = self.start()
        host.peers = peers.SpoolerLink(self.folder)
        first = self.send(host)
        with mock.patch.object(FakeSpoolman, "unreachable", True):
            self.feed(host, ("printing", first.path), ("finished", ""))
        second = self.send(host)
        self.feed(host, ("printing", second.path))
        with mock.patch.object(usage.time, "time", return_value=first.retry_at + 1):
            host.retry_due()
        self.assertEqual([j["id"] for j in self.saved()["jobs"]], [second.id])
        self.feed(host, ("finished", ""), ("finished", ""))
        self.assertEqual(FakeSpoolman.uses, [(7, 2.09), (7, 2.09)])
        prints = json.loads(Path(self.folder, "kobracontrol", peers.PRINTS_FILE).read_text(encoding="utf-8"))["prints"]
        self.assertEqual([(p["id"], p["slots"][0]["grams"]) for p in prints], [(first.id, 2.09), (second.id, 2.09)])
        self.assertEqual(self.saved()["jobs"], [])

    def test_new_send_replaces_only_the_unfinished_copy_with_a_warning(self):
        host = self.start()
        first = self.sending(host)
        self.send(host, 1.0)
        last = self.send(host, 3.0)
        self.assertEqual(sum("sent again" in line for line in host.logs), 1)
        self.assertCountEqual([j["id"] for j in self.saved()["jobs"]], [first.id, last.id])
        host.ledger.end_use(first, 0, True)
        host.ledger.end_booking(first)
        self.feed(host, ("printing", last.path), ("finished", ""))
        self.assertEqual(FakeSpoolman.uses, [(7, 3.0)])

    def test_other_window_can_finish_a_reprint_while_the_first_claim_is_live(self):
        a = self.start()
        first = self.sending(a)
        b = self.start()
        second = self.send(b)
        self.feed(b, ("printing", second.path), ("finished", ""))
        self.assertEqual(FakeSpoolman.uses, [(7, 2.09)])
        [live] = self.saved()["jobs"]
        self.assertEqual((live["id"], live["claimed_by"], live["sending"]), (first.id, a.ledger.owner, {"0": 0.23}))
        self.assertEqual(b.ledger.unconfirmed, [])
        a.ledger.end_use(first, 0, True)
        a.ledger.end_booking(first)
        self.assertEqual(self.saved()["jobs"], [])

    def test_window_opened_before_the_finish_keeps_the_other_windows_retry(self):
        a = self.start()
        first = self.send(a)
        self.feed(a, ("printing", first.path))
        b = self.start()
        with mock.patch.object(FakeSpoolman, "unreachable", True):
            self.feed(a, ("finished", ""))
        second = self.send(b, 1.9)   # b still has the unfinished copy of the first job
        self.assertCountEqual([j["id"] for j in self.saved()["jobs"]], [first.id, second.id])
        self.assertFalse(any("sent again" in line for line in b.logs))
        self.feed(b, ("printing", second.path), ("finished", ""))
        with mock.patch.object(usage.time, "time", return_value=first.retry_at + 1):
            a.retry_due()
            b.retry_due()
        self.assertEqual(FakeSpoolman.uses, [(7, 1.9), (7, 2.09)])
        self.assertEqual(self.saved()["jobs"], [])

    def test_peer_retrying_a_failed_save_cannot_take_a_live_sending_slot(self):
        a = self.start()
        first = self.send(a)
        self.feed(a, ("printing", first.path))
        b = self.start()
        self.feed(b, ("printing", first.path))
        self.assertEqual(a.ledger.observe(PRINTER, "finished", ""), [(first, "book")])
        self.assertTrue(a.ledger.begin_use(first, 0, 2.09))
        with mock.patch.object(usage, "_replace", side_effect=OSError("disk full")):
            self.assertEqual(b.ledger.observe(PRINTER, "finished", ""), [])
        self.assertTrue(b.ledger.save_error)
        self.assertEqual(b.ledger.observe(PRINTER, "finished", ""), [])
        [live] = self.saved()["jobs"]
        self.assertEqual((live["claimed_by"], live["sending"]), (a.ledger.owner, {"0": 2.09}))

    def test_final_sending_is_reviewed_once_and_stays_checked_after_restart(self):
        a = self.start()
        first = self.sending(a)
        a.ledger.close()
        b = self.start()
        [entry] = b.cmd_usage()["unconfirmed"]
        self.assertEqual((entry["job"], entry["slot"], entry["grams"], entry["retry"]), (first.id, 0, 0.23, False))
        self.assertEqual([j["id"] for j in self.saved()["jobs"]], [])
        c = self.start()
        self.assertEqual(c.cmd_usage()["unconfirmed"], [entry])
        with self.assertRaises(ValueError):
            c.cmd_usage_retry(entry["id"])
        c.retry_due()
        c.cmd_usage_ack(entry["id"])
        b.ledger.sync()
        fresh = self.start()
        self.assertEqual(fresh.ledger.unconfirmed, [])
        self.assertEqual([u["id"] for u in fresh.ledger.acknowledged], [entry["id"]])
        self.assertEqual(FakeSpoolman.uses, [])
        next_job = self.send(fresh, 5.13)
        self.feed(fresh, ("printing", next_job.path), ("finished", ""))
        self.assertEqual(FakeSpoolman.uses, [(7, 5.13)])

    def test_old_checkpoint_already_checked_is_not_reported_again(self):
        a = self.start()
        job = self.sending(a)
        checkpoint, _, _ = a.ledger.store.read()
        a.ledger.close()
        b = self.start()
        [entry] = b.ledger.unconfirmed
        b.cmd_usage_ack(entry["id"])
        # Older versions kept the dead claim even after this slot was checked.
        b.ledger.store.save(checkpoint, [], b.ledger.acknowledged)
        fresh = self.start()
        self.assertEqual([u["id"] for u in fresh.ledger.unconfirmed], [])
        self.assertEqual(self.saved()["jobs"], [])
        self.assertEqual([u["job"] for u in self.saved()["acknowledged"]], [job.id])

    def test_two_windows_reading_the_same_crash_do_not_duplicate_the_review(self):
        a = self.start()
        self.sending(a)
        a.ledger.close()
        store = usage.LedgerStore(self.path)
        snapshot = store.load()   # second window read the old file before the first saved
        first = self.start()
        [entry] = first.ledger.unconfirmed
        with mock.patch.object(store, "load", return_value=snapshot):
            second = usage.Ledger(store)
        self.addCleanup(second.close)
        self.assertEqual([u["id"] for u in self.saved()["unconfirmed"]], [entry["id"]])
        self.assertEqual(second.unconfirmed, [entry])
        self.assertEqual(self.saved()["jobs"], [])


if __name__ == "__main__":
    unittest.main()
