"""A retry batch can outlive its owner and overlap a later print of the same file."""

import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import test_usage as fixture  # noqa: E402
import usage  # noqa: E402

PART = "gcodes/Part.GCode"
OTHER = "other.gcode"
PRINTER = fixture.PRINTER


class QueueIdentityTests(fixture.LedgerCase):
    def session(self):
        host = self.start()
        self.addCleanup(host.ledger.close)
        return host

    def send(self, host, name=PART):
        return host.remember_job(name, {0: 0}, [{"index": 0, "weight": 5.13}])

    def delayed(self, host, *grams):
        job = host.remember_job(PART, {i: i for i in range(len(grams))},
                                [{"index": i, "weight": g} for i, g in enumerate(grams)],
                                options={"spoolman_url": "http://previous.invalid"})
        with mock.patch.object(fixture.FakeSpoolman, "unreachable", True):
            self.feed(host, ("printing", PART))
            host.track(PRINTER, {"state": "finished", "filename": "", "model": "Kobra X"})
        self.assertIsNotNone(job.retry_at)
        return job

    def claim(self, host, *jobs):
        self.assertEqual(host.ledger.due(now=max(j.retry_at for j in jobs)), list(jobs))

    def test_interrupted_slot_and_unsent_slots_keep_their_own_ids(self):
        host = self.session()
        a = self.delayed(host, 0.23, 0.27)
        b = self.delayed(host, 2.09)
        c = self.send(host)
        self.feed(host, ("printing", PART))
        self.claim(host, a, b)
        self.assertTrue(host.ledger.begin_use(a, 0, 0.23))
        host.ledger.close()  # the call may have landed

        reviews = []
        for _ in range(2):  # reopen again before the first status
            host = self.session()
            self.assertCountEqual([j["id"] for j in self.saved()["jobs"]], [a.id, b.id, c.id])
            [uncertain] = host.cmd_usage()["unconfirmed"]
            self.assertEqual((uncertain["job"], uncertain["slot"], uncertain["retry"]), (a.id, 0, False))
            reviews.append(uncertain)
            host.ledger.close()
        self.assertEqual(reviews[0], reviews[1])
        host = self.session()
        host.cmd_usage_ack(uncertain["id"])
        self.feed(host, ("printing", PART), ("finished", ""), ("finished", ""))
        host.retry_due()
        self.assertEqual(fixture.FakeSpoolman.uses, [(7, 5.13)])
        self.assertEqual(self.saved()["jobs"], [])
        self.assertEqual([u["id"] for u in self.saved()["acknowledged"]], [uncertain["id"]])
        self.assertCountEqual([(u["job"], u["slot"], u["grams"]) for u in self.saved()["unconfirmed"]],
                              [(a.id, 1, 0.27), (b.id, 0, 2.09)])

    def between_bookings(self, name, early):
        host = self.session()
        a = self.delayed(host, 0.23)
        b = self.delayed(host, 2.09)
        if early:
            c = self.send(host, name)
            self.feed(host, ("printing", name))
        self.claim(host, a, b)
        host._settle(a, "book")
        self.assertEqual(fixture.FakeSpoolman.uses, [(7, 0.23)])
        [waiting] = [j for j in self.saved()["jobs"] if j["booking"]]
        self.assertEqual((waiting["id"], waiting["sending"]), (b.id, {}))
        host.ledger.close()  # after A, before the first call for B

        host = self.session()
        if not early:
            c = self.send(host, name)
        self.assertCountEqual([j["id"] for j in self.saved()["jobs"]], [b.id, c.id])
        self.feed(host, ("printing", name), ("finished", ""), ("finished", ""))
        self.assertEqual(fixture.FakeSpoolman.uses, [(7, 0.23), (7, 5.13)])
        [review] = self.saved()["unconfirmed"]
        self.assertEqual((review["job"], review["grams"], review["finished_at"], review["model"], review["spoolman"]),
                         (b.id, 2.09, b.finished_at, "Kobra X", b.spoolman_url))
        self.assertEqual(self.saved()["jobs"], [])

    def test_same_file_before_recovery(self):
        self.between_bookings(PART, True)

    def test_same_file_after_recovery(self):
        self.between_bookings(PART, False)

    def test_different_file_before_recovery(self):
        self.between_bookings(OTHER, True)

    def test_different_file_after_recovery(self):
        self.between_bookings(OTHER, False)

    def test_stale_retry_cannot_replay_a_recovered_partial_booking(self):
        host = self.session()
        job = self.delayed(host, 0.23, 0.27)
        stale = self.session()  # still has the entire retry batch when the owner goes away
        self.claim(host, job)
        self.assertTrue(host.ledger.begin_use(job, 0, 0.23))
        host.ledger.close()
        current = self.session()
        [entry] = current.ledger.unconfirmed
        current.cmd_usage_ack(entry["id"])
        self.assertEqual(stale.ledger.due(now=job.created + 3600), [])
        self.feed(current, ("finished", ""))
        stale.ledger.sync()
        self.assertEqual([u["id"] for u in self.saved()["acknowledged"]], [entry["id"]])
        self.assertEqual([(u["job"], u["slot"]) for u in self.saved()["unconfirmed"]], [(job.id, 1)])
        self.assertEqual(fixture.FakeSpoolman.uses, [])

    def fill_reviews(self, host, count):
        for index in range(count):
            host.ledger.unconfirmed_use({"id": f"previous-{index}", "slot": 0, "grams": 1.25, "file": PART})

    def finish_without_answer(self, host):
        job = self.send(host)
        with mock.patch.object(fixture.FakeSpoolman, "use_weight", side_effect=TimeoutError("no reply")) as use:
            self.feed(host, ("printing", PART), ("finished", ""))
        use.assert_called_once_with(7, 5.13)
        return job.id

    def test_normal_bookings_never_forget_a_timeout_at_the_review_limit(self):
        host = self.session()
        jobs = [self.finish_without_answer(host) for _ in range(usage.MAX_UNCONFIRMED + 1)]
        reviews = self.saved()["unconfirmed"]
        self.assertCountEqual([u["job"] for u in reviews], jobs)
        self.assertTrue(all(u["no_answer"] for u in reviews))
        host.ledger.close()
        fresh = self.session()
        self.assertEqual(self.saved()["unconfirmed"], reviews)
        response = fresh.cmd_usage()
        self.assertEqual(response["unconfirmed_total"], len(jobs))
        batch = response["unconfirmed"]
        self.assertEqual([u["job"] for u in batch], jobs[1:])
        self.assertFalse(any(u["retry"] for u in batch))
        response = fresh.cmd_usage_ack(batch[-1]["id"])
        self.assertEqual(response["unconfirmed_total"], len(jobs) - 1)
        next_batch = response["unconfirmed"]
        self.assertEqual([u["job"] for u in next_batch], jobs[:-1])
        with self.assertRaises(ValueError):
            fresh.cmd_usage_retry(next_batch[0]["id"])
        fresh.retry_due()
        self.assertEqual(fixture.FakeSpoolman.uses, [])

    def test_two_writers_filling_the_last_space_keep_both_reviews(self):
        a = self.session()
        self.fill_reviews(a, usage.MAX_UNCONFIRMED - 1)
        b = self.session()
        last_a = self.finish_without_answer(a)
        last_b = self.finish_without_answer(b)
        full = self.saved()["unconfirmed"]
        self.assertEqual(len(full), usage.MAX_UNCONFIRMED + 1)
        self.assertCountEqual([u["job"] for u in full if "job" in u], [last_a, last_b])
        self.assertEqual(b.cmd_usage()["unconfirmed_total"], len(full))
        first = next(u for u in full if u.get("job") == last_a)
        a.cmd_usage_ack(first["id"])
        self.assertTrue(b.ledger.sync())
        self.assertEqual([u["job"] for u in self.saved()["unconfirmed"] if "job" in u], [last_b])
        self.assertEqual([u["job"] for u in self.saved()["acknowledged"]], [last_a])
        self.assertEqual(b.cmd_usage()["unconfirmed_total"], len(full) - 1)
        self.assertNotIn(first["id"], [u["id"] for u in b.cmd_usage()["unconfirmed"]])

    def test_failed_check_at_capacity_preserves_the_entry_until_another_window_resolves_it(self):
        a = self.session()
        self.fill_reviews(a, usage.MAX_UNCONFIRMED + 1)
        b = self.session()
        before = self.saved()
        with mock.patch.object(usage, "_replace", side_effect=OSError("disk full")):
            with self.assertRaises(ValueError):
                a.ledger.acknowledge("previous-1")
        self.assertEqual(self.saved(), before)
        self.assertEqual(a.cmd_usage()["unconfirmed_total"], usage.MAX_UNCONFIRMED + 1)
        b.cmd_usage_ack("previous-1")
        self.assertTrue(a.ledger.sync())
        view = a.cmd_usage()
        self.assertEqual(view["unconfirmed_total"], usage.MAX_UNCONFIRMED)
        self.assertEqual({u["id"] for u in view["unconfirmed"]},
                         {u["id"] for u in before["unconfirmed"]} - {"previous-1"})
        self.assertEqual([u["id"] for u in self.saved()["acknowledged"]], ["previous-1"])
        self.assertEqual(fixture.FakeSpoolman.uses, [])

    def test_failed_save_at_acknowledgement_limit_does_not_drop_a_previous_check(self):
        host = self.session()
        old = [{"id": f"done-{i}", "acknowledged_at": i + 1} for i in range(usage.MAX_ACKNOWLEDGED)]
        host.ledger.store.save([], [{"id": "open", "grams": 3.25}], old)
        host.ledger.close()
        current = self.session()
        for method, args in ((current.ledger.acknowledge, ("open",)), (current.ledger.settle, ("open", 12.5))):
            with self.subTest(method=method.__name__):
                with mock.patch.object(usage, "_replace", side_effect=OSError("disk full")):
                    with self.assertRaises(ValueError):
                        method(*args)
                self.assertEqual(current.ledger.acknowledged, old)
                self.assertTrue(current.ledger.sync())
                self.assertEqual(self.saved()["acknowledged"], old)
                self.assertEqual(self.saved()["unconfirmed"][0]["id"], "open")
        current.cmd_usage_ack("open")
        checked = self.saved()["acknowledged"]
        self.assertEqual(checked[:-1], old[1:])
        self.assertEqual(checked[-1]["id"], "open")
        self.assertEqual(fixture.FakeSpoolman.uses, [])

    def test_unbooked_slots_and_unobserved_finishes_do_not_drop_earlier_reviews(self):
        host = self.session()
        self.fill_reviews(host, usage.MAX_UNCONFIRMED)
        first = usage.Job(PRINTER, PART, {0: 0.27, 1: 2.09})
        host.ledger.unbooked(first, "stopped before recording")
        second = usage.Job(PRINTER, PART, {0: 5.13})
        host._settle(second, "ambiguous")
        self.assertEqual(len(host.cmd_usage()["unconfirmed"]), usage.MAX_UNCONFIRMED)
        self.assertEqual(len(self.saved()["unconfirmed"]), usage.MAX_UNCONFIRMED + 3)
        self.assertEqual([(u["job"], u["slot"]) for u in self.saved()["unconfirmed"] if "job" in u],
                         [(first.id, 0), (first.id, 1), (second.id, 0)])
        self.assertEqual(fixture.FakeSpoolman.uses, [])

    def test_loading_a_backlog_does_not_trim_it_on_the_first_save(self):
        host = self.session()
        reviews = [{"id": str(i), "grams": 0.25, "file": PART} for i in range(usage.MAX_UNCONFIRMED + 3)]
        host.ledger.store.save([], reviews)
        host.ledger.close()
        fresh = self.session()
        self.assertEqual(self.saved()["unconfirmed"], reviews)
        self.assertEqual(len(fresh.cmd_usage()["unconfirmed"]), usage.MAX_UNCONFIRMED)
        self.assertEqual(fixture.FakeSpoolman.uses, [])

    def test_a_full_review_list_keeps_the_rest_pending_across_windows(self):
        host = self.session()
        weights = [i + 0.25 for i in range(usage.MAX_UNCONFIRMED + 1)]
        job = self.delayed(host, *weights)
        self.claim(host, job)
        self.assertTrue(host.ledger.begin_use(job, 0, 0.25))
        host.ledger.close()
        current = self.session()
        stale = self.session()
        self.feed(current, ("finished", ""))
        reviews = self.saved()["unconfirmed"]
        self.assertEqual([u["slot"] for u in reviews], list(range(usage.MAX_UNCONFIRMED)))
        self.assertEqual([j["per_slot"] for j in self.saved()["jobs"]], [{str(usage.MAX_UNCONFIRMED): weights[-1]}])
        current.cmd_usage_ack(reviews[0]["id"])
        self.feed(stale, ("printing", PART), ("finished", ""))
        self.feed(current, ("finished", ""))
        fresh = self.session()
        self.assertEqual(fresh.ledger.pending(), [])
        self.assertEqual([u["id"] for u in fresh.ledger.acknowledged], [reviews[0]["id"]])
        self.assertCountEqual([(u["job"], u["slot"], u["grams"]) for u in fresh.ledger.unconfirmed],
                              [(job.id, i, g) for i, g in enumerate(weights) if i])
        self.assertEqual(fixture.FakeSpoolman.uses, [])

    def test_recovered_review_and_removal_are_one_save_even_after_a_write_error(self):
        host = self.session()
        job = self.delayed(host, 0.23, 0.27)
        self.claim(host, job)
        host.ledger.close()
        first, second = self.session(), self.session()
        with mock.patch.object(usage, "_replace", side_effect=OSError("disk full")):
            self.feed(first, ("cancelled", PART))
        self.assertTrue(first.ledger.save_error)
        self.assertEqual([j["id"] for j in self.saved()["jobs"]], [job.id])
        self.assertEqual(self.saved()["unconfirmed"], [])
        self.feed(second, ("error", PART))
        self.assertEqual(self.saved()["jobs"], [])
        self.assertEqual([u["slot"] for u in self.saved()["unconfirmed"]], [0, 1])
        a, b = self.saved()["unconfirmed"]
        second.cmd_usage_ack(a["id"])
        first.ledger.sync()
        self.assertEqual([u["id"] for u in self.saved()["unconfirmed"]], [b["id"]])
        self.assertEqual([u["id"] for u in self.saved()["acknowledged"]], [a["id"]])
        self.assertEqual(fixture.FakeSpoolman.uses, [])

    def test_new_send_cannot_replace_a_finish_whose_claim_failed_to_save(self):
        host = self.session()
        host.peers = mock.Mock()
        a = self.send(host)
        self.feed(host, ("printing", PART))
        with mock.patch.object(usage.LedgerStore, "save", side_effect=OSError("disk full")):
            self.feed(host, ("finished", ""))
        self.assertEqual(fixture.FakeSpoolman.uses, [])
        b = self.send(host)
        self.assertCountEqual([j["id"] for j in self.saved()["jobs"]], [a.id, b.id])
        self.feed(host, ("printing", PART), ("finished", ""))
        self.assertEqual(fixture.FakeSpoolman.uses, [(7, 5.13), (7, 5.13)])
        self.assertEqual([call.args[0]["id"] for call in host.peers.note_print.call_args_list], [a.id, b.id])

    def test_failed_retry_save_cannot_restore_a_peers_completed_booking(self):
        host = self.session()
        a, b = self.delayed(host, 0.23), self.delayed(host, 2.09)
        stale = self.session()
        self.claim(host, a, b)
        host._settle(a, "book")
        later = b.created + 300
        with mock.patch.object(usage, "_replace", side_effect=OSError("disk full")):
            self.assertEqual(stale.ledger.due(now=later), [])
        self.assertTrue(stale.ledger.save_error)
        self.assertEqual(stale.ledger.due(now=later), [])
        host._settle(b, "book")
        self.assertEqual(fixture.FakeSpoolman.uses, [(7, 0.23), (7, 2.09)])

    def test_failed_finish_save_cannot_restore_a_peers_completed_booking(self):
        host = self.session()
        self.send(host)
        stale = self.session()
        self.feed(stale, ("printing", PART))
        self.feed(host, ("printing", PART), ("finished", ""))
        with mock.patch.object(usage, "_replace", side_effect=OSError("disk full")):
            self.feed(stale, ("finished", ""))
        self.assertTrue(stale.ledger.save_error)
        self.feed(stale, ("finished", ""))
        self.assertEqual(fixture.FakeSpoolman.uses, [(7, 5.13)])

    def test_failed_send_marker_cannot_retry_a_claim_already_checked_elsewhere(self):
        with mock.patch.object(usage.filelock, "hold", return_value=None):
            host = self.session()  # owner lock unavailable, so the other window recovers the claim
        job = self.send(host)
        self.feed(host, ("printing", PART))
        self.assertEqual(host.ledger.observe(PRINTER, "finished", ""), [(job, "book")])
        other = self.session()
        self.feed(other, ("finished", ""))
        [entry] = other.ledger.unconfirmed
        other.cmd_usage_ack(entry["id"])
        with mock.patch.object(usage, "_replace", side_effect=OSError("disk full")):
            host._settle(job, "book")
        self.assertEqual(host.ledger.due(now=job.created + 300), [])
        self.assertEqual([u["id"] for u in self.saved()["acknowledged"]], [entry["id"]])
        self.assertEqual(fixture.FakeSpoolman.uses, [])


if __name__ == "__main__":
    unittest.main()
