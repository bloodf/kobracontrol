"""Try again on a failed Spoolman booking (usage.UsageMixin.cmd_usage_retry): a use that may have reached Spoolman is
never booked twice. The spool's used weight is read before every send; a retry first reads it again, and a rise of
the booking's grams since means the earlier call did land. Spoolman is an in-memory fake; no network."""

import json
import os
import socket
import sys
import unittest
from pathlib import Path
import urllib.error
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import spoolman as sm  # noqa: E402
import test_usage  # noqa: E402 (its fixtures; not its classes, which unittest would run here again)
import usage  # noqa: E402


class Spoolman(test_usage.FakeSpoolman):
    """Keeps each spool's used weight. `landed`: spools whose next use is applied and then fails. A failing use is an
    error answer (HTTP 503, may have been applied: Try again stays); `silent`: it gets no answer at all (a timeout:
    never sent again, owner decision 2026-12-10)."""
    used, landed, refuse, down, silent = {}, set(), set(), False, False

    def used_weight(self, sid):
        if Spoolman.down:
            raise sm.SpoolmanError("can't reach Spoolman", "unreachable", maybe_applied=False)
        return Spoolman.used.get(sid, 0.0)

    def use_weight(self, sid, grams):
        if sid in Spoolman.refuse:
            raise sm.SpoolmanError("Spoolman said HTTP 400", "rejected", maybe_applied=False)
        if sid in test_usage.FakeSpoolman.fail_on:
            if sid in Spoolman.landed:
                Spoolman.used[sid] = Spoolman.used.get(sid, 0.0) + grams
            if Spoolman.silent:
                raise sm.SpoolmanError("timed out", "unreachable", maybe_applied=True)
            raise sm.SpoolmanError("Spoolman said HTTP 503", "rejected", maybe_applied=True)
        Spoolman.used[sid] = Spoolman.used.get(sid, 0.0) + grams
        test_usage.FakeSpoolman.uses.append((sid, grams))


class RetryCase(test_usage.LedgerCase):
    def setUp(self):
        super().setUp()
        settle = mock.patch.object(usage, "SETTLE", 0.0)   # SettleWait tests the wait itself
        settle.start()
        self.addCleanup(settle.stop)
        Spoolman.used, Spoolman.landed, Spoolman.refuse, Spoolman.down = {7: 100.0, 9: 50.0}, set(), set(), False
        Spoolman.silent = False

    def start(self, **kw):
        host = super().start(**kw)
        host.spoolman_factory = Spoolman
        return host

    @staticmethod
    def uses7():
        return [u for u in test_usage.FakeSpoolman.uses if u[0] == 7]

    def failed(self, landed=False, refused=False):
        """A finished print whose slot 0 (spool 7, 2 g) failed to book (slot 1 waits for the next retry)."""
        host = self.start()
        if refused:
            Spoolman.refuse = {7}
        else:
            test_usage.FakeSpoolman.fail_on = {7}
            Spoolman.landed = {7} if landed else set()
        self.remember(host)
        self.feed(host, ("printing", "part.gcode"), ("finished", ""))
        test_usage.FakeSpoolman.fail_on, Spoolman.landed, Spoolman.refuse = set(), set(), set()
        [entry] = host.cmd_usage()["unconfirmed"]
        return host, entry


class Retry(RetryCase):
    def test_a_timeout_that_landed_is_found_not_booked_again(self):
        host, entry = self.failed(landed=True)
        self.assertTrue(entry["retry"])
        self.assertEqual(Spoolman.used[7], 102.0)
        result = host.cmd_usage_retry(entry["id"])
        self.assertEqual(self.uses7(), [], "nothing sent again")
        self.assertEqual(Spoolman.used[7], 102.0)
        self.assertEqual(result["unconfirmed"], [])
        self.assertEqual(result["acknowledged"][-1]["id"], entry["id"])
        self.assertTrue(result["acknowledged"][-1]["found"])

    def test_a_timeout_that_did_not_land_is_booked_once(self):
        host, entry = self.failed()
        result = host.cmd_usage_retry(entry["id"])
        self.assertEqual(self.uses7(), [(7, 2.0)])
        self.assertEqual(Spoolman.used[7], 102.0)
        self.assertEqual(result["unconfirmed"], [])
        self.assertFalse(result["acknowledged"][-1].get("found"))
        self.assertIn("retried_at", result["acknowledged"][-1])
        with self.assertRaises(ValueError):
            host.cmd_usage_retry(entry["id"])   # gone: a second press sends nothing
        self.assertEqual(self.uses7(), [(7, 2.0)])

    def test_two_equal_failed_bookings_on_one_spool_are_both_sent(self):
        """Review r4 (Codex): the first retry's rise was read as the second's own landing; 2 g was lost."""
        for refused in (False, True):
            with self.subTest(refused=refused):
                Spoolman.used, test_usage.FakeSpoolman.uses = {7: 100.0, 9: 50.0}, []
                host, entry = self.failed(refused=refused)
                twin = {**host.ledger.unconfirmed[0], "id": entry["id"] + "-twin"}
                host.ledger.unconfirmed = host.ledger.unconfirmed + [twin]
                host.cmd_usage_retry(entry["id"])
                result = host.cmd_usage_retry(twin["id"])
                self.assertEqual(Spoolman.used[7], 104.0)
                self.assertEqual(self.uses7(), [(7, 2.0), (7, 2.0)])
                self.assertFalse(result["acknowledged"][-1].get("found"))

    def test_a_later_print_booked_on_the_spool_is_not_read_as_the_failed_ones_landing(self):
        """Review r5 (both): a normal booking on the spool moved its weight, and Try again read that rise as its own."""
        for grams in (2.0, 3.0):   # equal: read as landed, 2 g lost; other: refused as changed
            with self.subTest(grams=grams):
                Spoolman.used, test_usage.FakeSpoolman.uses = {7: 100.0, 9: 50.0}, []
                host, entry = self.failed()
                host.bindings = {0: 7}
                host.remember_job("b.gcode", {0: 0}, [{"index": 0, "weight": grams}])
                self.feed(host, ("printing", "b.gcode"), ("finished", ""))
                self.assertEqual(Spoolman.used[7], 100.0 + grams)
                result = host.cmd_usage_retry(entry["id"])
                self.assertEqual(Spoolman.used[7], 102.0 + grams)
                self.assertFalse(result["acknowledged"][-1].get("found"))

    def test_a_mark_moved_by_a_booking_stays_moved_when_that_save_fails(self):
        """Review r5 pass: the ledger file busy in another window as the booking ended lost the moved mark."""
        host, entry = self.failed()
        host.bindings = {0: 7}
        host.remember_job("b.gcode", {0: 0}, [{"index": 0, "weight": 2.0}])
        self.feed(host, ("printing", "b.gcode"))
        save = host.ledger.store.save

        def busy_at_the_end(jobs, unconfirmed, acknowledged=(), merge=None):
            if Spoolman.used[7] == 102.0:   # every save after the booking landed, until this window is done
                raise OSError("the ledger is busy in another window")
            return save(jobs, unconfirmed, acknowledged, merge)
        with mock.patch.object(host.ledger.store, "save", busy_at_the_end):
            self.feed(host, ("finished", ""))
        self.assertEqual(Spoolman.used[7], 102.0)
        result = host.cmd_usage_retry(entry["id"])
        self.assertEqual(Spoolman.used[7], 104.0)
        self.assertFalse(result["acknowledged"][-1].get("found"))

    def test_the_retry_and_the_twins_new_mark_are_saved_together(self):
        """Review r5 (Codex): settled in one save and the twin's mark moved in a second one; closing in between
        left the twin reading the first booking as its own."""
        host, entry = self.failed()
        twin = {**host.ledger.unconfirmed[0], "id": entry["id"] + "-twin"}
        host.ledger.unconfirmed = host.ledger.unconfirmed + [twin]
        save = host.ledger.store.save

        def closes_after_the_ack(jobs, unconfirmed, acknowledged=(), merge=None):
            if any(u["id"] == entry["id"] for u in json.loads(Path(self.path).read_text())["acknowledged"]):
                raise OSError("OrcaSlicer closed")
            return save(jobs, unconfirmed, acknowledged, merge)
        with mock.patch.object(host.ledger.store, "save", closes_after_the_ack):
            host.cmd_usage_retry(entry["id"])
        [left] = self.saved()["unconfirmed"]
        self.assertEqual(left["id"], twin["id"])
        self.assertEqual(left["used_before"], 102.0)

    def test_a_booking_from_another_window_waits_for_a_try_again_on_the_spool(self):
        """Review r6 (Codex): another window booked a print on the spool between Try again's weight read and its send;
        Try again read that rise as its own landing and sent nothing (2 g lost). A booking waits for Try again."""
        import threading
        import time
        a, entry = self.failed()
        b = self.start()
        b.bindings = {0: 7}
        b.remember_job("b.gcode", {0: 0}, [{"index": 0, "weight": 2.0}])
        self.feed(b, ("printing", "b.gcode"))
        real, booking = Spoolman.used_weight, []

        def used_weight(this, sid):
            if not booking:   # Try again's read: the other window's print finishes now, and gives up on the lock
                booking.append(threading.Thread(target=self.feed, args=(b, ("finished", ""))))
                booking[0].start()
                booking[0].join(10)
            return real(this, sid)
        with mock.patch.object(Spoolman, "used_weight", used_weight), mock.patch.object(usage, "BOOK_WAIT", 0.05):
            result = a.cmd_usage_retry(entry["id"])
        self.assertFalse(result["acknowledged"][-1].get("found"))
        self.assertEqual(Spoolman.used[7], 102.0)
        for job in b.ledger.due(now=time.time() + 3600):   # the booking's retry, a minute later
            b._settle(job, "book")
        self.assertEqual(Spoolman.used[7], 104.0)

    def test_a_booking_while_a_try_again_holds_the_spool_sends_nothing_and_waits(self):
        import filelock
        host = self.start()
        host.bindings = {0: 7}
        host.remember_job("b.gcode", {0: 0}, [{"index": 0, "weight": 2.0}])
        self.feed(host, ("printing", "b.gcode"))
        with filelock.locked(host.ledger.store.path + ".retry"), mock.patch.object(usage, "BOOK_WAIT", 0.05):
            self.feed(host, ("finished", ""))
        self.assertEqual((Spoolman.used[7], self.uses7()), (100.0, []))
        self.assertEqual([j.retry_at is not None for j in host.ledger.pending()], [True])

    def test_a_landing_whose_write_failed_moves_another_windows_entry_on_the_next_save(self):
        """Review r6 pass: the booking's save merged in an entry only another window had, moved it, then failed to write;
        the move was lost and that entry read the booking as its own landing."""
        a, entry = self.failed()
        b = self.start()
        a.bindings = {0: 7}
        a.remember_job("b.gcode", {0: 0}, [{"index": 0, "weight": 2.0}])
        self.feed(a, ("printing", "b.gcode"))
        real_use, real_replace = Spoolman.use_weight, usage._replace
        theirs = {**entry, "id": entry["id"] + "-b"}
        theirs.pop("retry", None)

        def use_weight(this, sid, grams):   # b lists a failed booking of its own on the spool meanwhile
            b.ledger.unconfirmed_use(dict(theirs))
            return real_use(this, sid, grams)

        def replace(src, dst):
            if Spoolman.used[7] == 102.0 and not getattr(replace, "failed", False):
                replace.failed = True
                raise OSError("disk full")
            return real_replace(src, dst)
        with mock.patch.object(Spoolman, "use_weight", use_weight), mock.patch.object(usage, "_replace", replace):
            self.feed(a, ("finished", ""))
        self.assertTrue(replace.failed)
        self.assertTrue(a.ledger.sync())
        marks = {u["id"]: u["used_before"] for u in self.saved()["unconfirmed"]}
        self.assertEqual(marks, {entry["id"]: 102.0, theirs["id"]: 102.0})

    def test_a_booking_never_overwrites_another_windows_newer_mark(self):
        """Review r6 (AGY): a booking moved this window's stale copy of an entry up one rev before the merge, so it
        tied with another window's Try again mark and overwrote it on disk."""
        a, entry = self.failed()
        b = self.start()
        a.bindings = {0: 7}
        a.remember_job("b.gcode", {0: 0}, [{"index": 0, "weight": 2.0}])
        self.feed(a, ("printing", "b.gcode"))
        real = Spoolman.use_weight

        def use_weight(this, sid, grams):   # b's Try again saves its mark while a's booking is sent
            b.ledger.replace(entry["id"], error="marked in b", tried_at=1.0)
            return real(this, sid, grams)
        with mock.patch.object(Spoolman, "use_weight", use_weight):
            self.feed(a, ("finished", ""))
        self.assertEqual(Spoolman.used[7], 102.0)
        [left] = self.saved()["unconfirmed"]
        self.assertEqual((left["error"], left["tried_at"], left["used_before"]), ("marked in b", 1.0, 102.0))

    def test_a_tiny_booking_that_did_not_land_is_sent(self):
        """Review r2 (Gemini): a booking of 0.05 g or less counted as landed when nothing had risen at all."""
        host, entry = self.failed()
        host.ledger.unconfirmed[0] = {**host.ledger.unconfirmed[0], "grams": 0.04}
        result = host.cmd_usage_retry(entry["id"])
        self.assertEqual(self.uses7(), [(7, 0.04)])
        self.assertFalse(result["acknowledged"][-1].get("found"))

    def test_no_mark_after_a_refusal_no_retry(self):
        """Refused with no mark (the read before failed too): a use added by hand since couldn't be seen."""
        host, entry = self.failed(refused=True)
        host.ledger.unconfirmed[0] = {**host.ledger.unconfirmed[0], "used_before": None}
        self.assertFalse(host.cmd_usage()["unconfirmed"][0]["retry"])

    def test_a_refusal_is_retried_as_sent_nothing(self):
        host, entry = self.failed(refused=True)
        self.assertTrue(entry["retry"])
        host.cmd_usage_retry(entry["id"])
        self.assertEqual(Spoolman.used[7], 102.0)

    def test_a_retry_that_times_out_again_keeps_the_entry_and_its_new_mark(self):
        host, entry = self.failed()
        test_usage.FakeSpoolman.fail_on, Spoolman.landed = {7}, {7}   # applied, then the answer is lost again
        with self.assertRaises(ValueError) as e:
            host.cmd_usage_retry(entry["id"])
        self.assertIn("may", str(e.exception))
        [kept] = host.cmd_usage()["unconfirmed"]
        self.assertEqual((kept["id"], kept["used_before"]), (entry["id"], 100.0))
        test_usage.FakeSpoolman.fail_on, Spoolman.landed = set(), set()
        host = self.start()                                            # after a restart too
        result = host.cmd_usage_retry(entry["id"])
        self.assertTrue(result["acknowledged"][-1]["found"])
        self.assertEqual(Spoolman.used[7], 102.0, "booked once in all")

    def test_spoolman_down_sends_nothing_and_keeps_the_entry(self):
        host, entry = self.failed()
        Spoolman.down = True
        with self.assertRaises(ValueError):
            host.cmd_usage_retry(entry["id"])
        self.assertEqual(Spoolman.used[7], 100.0)
        self.assertEqual([u["id"] for u in host.cmd_usage()["unconfirmed"]], [entry["id"]])

    def test_no_mark_no_retry(self):
        """A use that may have landed with no weight read before it (an older file, a crash mid-call, a failed
        read) can't be told apart: only "I checked it in Spoolman"."""
        host, entry = self.failed()
        host.ledger.unconfirmed[0] = {**host.ledger.unconfirmed[0], "used_before": None}
        self.assertFalse(host.cmd_usage()["unconfirmed"][0]["retry"])
        with self.assertRaises(ValueError):
            host.cmd_usage_retry(entry["id"])
        self.assertEqual(Spoolman.used[7], 100.0)

    def test_prints_not_seen_finishing_are_not_retried(self):
        host = self.start()
        self.remember(host)
        self.feed(host, ("printing", "part.gcode"))
        host = self.start()
        self.feed(host, ("finished", ""))
        self.assertTrue(host.cmd_usage()["unconfirmed"])
        self.assertFalse(any(u["retry"] for u in host.cmd_usage()["unconfirmed"]))

    def test_a_mark_that_cannot_be_saved_sends_nothing(self):
        host, entry = self.failed()
        with mock.patch.object(usage.LedgerStore, "save", side_effect=OSError("disk full")):
            with self.assertRaises(ValueError):
                host.cmd_usage_retry(entry["id"])
        self.assertEqual(Spoolman.used[7], 100.0)


class NoAnswer(RetryCase):
    """Owner decision 2026-12-10: a send that got no answer (a timeout) is never sent again, by Try again either; only
    "I checked it in Spoolman". A refusal, an error answer or Spoolman unreachable before sending keep Try again."""

    def test_a_booking_that_got_no_answer_offers_only_i_checked_it(self):
        Spoolman.silent = True
        host, entry = self.failed()
        self.assertTrue(entry["no_answer"])
        self.assertFalse(entry["retry"])
        with self.assertRaises(ValueError):
            host.cmd_usage_retry(entry["id"])
        self.assertEqual((self.uses7(), Spoolman.used[7]), ([], 100.0))
        self.assertEqual(host.cmd_usage_ack(entry["id"])["unconfirmed"], [])

    def test_a_try_again_that_gets_no_answer_is_not_offered_again(self):
        host, entry = self.failed()                   # an error answer: Try again offered
        self.assertTrue(entry["retry"])
        test_usage.FakeSpoolman.fail_on, Spoolman.silent = {7}, True
        with self.assertRaises(ValueError) as e:
            host.cmd_usage_retry(entry["id"])
        self.assertIn("did not answer", str(e.exception))
        [kept] = host.cmd_usage()["unconfirmed"]
        self.assertEqual((kept["retry"], kept["no_answer"]), (False, True))

    def test_only_a_send_without_an_answer_counts(self):
        err = sm.SpoolmanError
        self.assertTrue(usage.no_answer(err("timed out", "unreachable", maybe_applied=True)))
        self.assertTrue(usage.no_answer(socket.timeout("timed out")))
        self.assertFalse(usage.no_answer(err("refused", "unreachable", maybe_applied=False)))   # before sending
        self.assertFalse(usage.no_answer(err("HTTP 503", "rejected", maybe_applied=True)))      # an error answer
        self.assertFalse(usage.no_answer(err("HTTP 400", "rejected")))
        self.assertFalse(usage.no_answer(ValueError("bad")))


class Guard(Retry):
    """The paths that could book twice: other windows, hand edits, a weight that moved."""

    def test_added_by_hand_after_a_refusal_is_found(self):
        host, entry = self.failed(refused=True)
        Spoolman.used[7] += 2.0                       # the user booked it by hand, as the notice suggested
        self.assertTrue(host.cmd_usage_retry(entry["id"])["acknowledged"][-1]["found"])
        self.assertEqual(Spoolman.used[7], 102.0)

    def test_another_use_or_a_weigh_in_since_is_left_to_the_user(self):
        for change in (+5.0, -3.0):
            with self.subTest(change=change):
                Spoolman.used = {7: 100.0, 9: 50.0}
                host, entry = self.failed(landed=True)  # 102 now
                Spoolman.used[7] += change
                with self.assertRaises(ValueError) as e:
                    host.cmd_usage_retry(entry["id"])
                self.assertIn("changed", str(e.exception))
                self.assertEqual(Spoolman.used[7], 102.0 + change, "nothing sent")
                host.cmd_usage_ack(entry["id"])

    def test_settled_in_another_window_is_not_sent_from_this_one(self):
        a, entry = self.failed(refused=True)
        b = self.start()                              # a second OrcaSlicer window on the same ledger
        self.assertEqual([u["id"] for u in b.ledger.unconfirmed], [entry["id"]])
        a.cmd_usage_retry(entry["id"])
        with self.assertRaises(ValueError):
            b.cmd_usage_retry(entry["id"])
        self.assertEqual(Spoolman.used[7], 102.0)

    def test_an_old_copy_never_overwrites_a_newer_mark(self):
        a, entry = self.failed(refused=True)          # mark 100, surely not applied
        b = self.start()
        test_usage.FakeSpoolman.fail_on, Spoolman.landed = {7}, {7}
        with self.assertRaises(ValueError):
            a.cmd_usage_retry(entry["id"])            # mark 100 again, applied (102), answer lost
        test_usage.FakeSpoolman.fail_on, Spoolman.landed = set(), set()
        with b.ledger.lock:
            b.ledger._save()                          # b saves its old copy for some other reason
        self.assertTrue(b.cmd_usage_retry(entry["id"])["acknowledged"][-1]["found"])
        self.assertEqual(Spoolman.used[7], 102.0, "booked once")

    def test_a_crash_after_the_mark_before_the_call_is_sent_on_the_next_try(self):
        host, entry = self.failed()
        with mock.patch.object(Spoolman, "use_weight", side_effect=SystemExit("crash")):
            with self.assertRaises(SystemExit):
                host.cmd_usage_retry(entry["id"])
        host = self.start()
        host.cmd_usage_retry(entry["id"])
        self.assertEqual(Spoolman.used[7], 102.0)

    def test_checking_by_hand_waits_for_another_windows_retry(self):
        a, entry = self.failed()
        import filelock
        with filelock.locked(a.ledger.store.path + ".retry"):
            with mock.patch.object(usage, "RETRY_WAIT", 0.1):
                with self.assertRaises(ValueError) as e:
                    self.start().cmd_usage_ack(entry["id"])
        self.assertIn("Another OrcaSlicer window", str(e.exception))
        self.assertEqual([u["id"] for u in a.cmd_usage()["unconfirmed"]], [entry["id"]])

    def test_one_retry_at_a_time_across_windows(self):
        a, entry = self.failed()
        import filelock
        with filelock.locked(a.ledger.store.path + ".retry"):
            with mock.patch.object(usage, "RETRY_WAIT", 0.1):
                with self.assertRaises(ValueError):
                    self.start().cmd_usage_retry(entry["id"])
        self.assertEqual(Spoolman.used[7], 100.0)


class SettleWait(RetryCase):
    def test_a_call_that_may_land_is_not_sent_again_too_soon(self):
        """Review r1 (GPT): a timed-out booking may still be applied by Spoolman after the answer was lost. Try again
        pressed right away saw no rise, sent it again, and then both landed. The resend waits SETTLE s."""
        host, entry = self.failed()
        with mock.patch.object(usage, "SETTLE", 120.0):
            with self.assertRaises(ValueError) as caught:
                host.cmd_usage_retry(entry["id"])
            self.assertIn("Wait two minutes", str(caught.exception))
            self.assertEqual(self.uses7(), [], "nothing sent")
            later = usage.time.time() + 121
            with mock.patch.object(usage.time, "time", lambda: later):
                host.cmd_usage_retry(entry["id"])
        self.assertEqual(self.uses7(), [(7, 2.0)])

    def test_a_call_that_landed_late_is_found_without_waiting(self):
        host, entry = self.failed()
        Spoolman.used[7] += 2.0   # the lost request applied after all
        with mock.patch.object(usage, "SETTLE", 120.0):
            result = host.cmd_usage_retry(entry["id"])
        self.assertTrue(result["acknowledged"][-1]["found"])
        self.assertEqual(self.uses7(), [])


class MaybeApplied(unittest.TestCase):
    """spoolman.Spoolman.call: whether a failed call may still have been applied (Spooler's rfid.maybe_applied)."""

    def fails(self, error):
        client = sm.Spoolman("http://box:7912", opener=mock.Mock(open=mock.Mock(side_effect=error)))
        with self.assertRaises(sm.SpoolmanError) as e:
            client.use_weight(7, 2.0)
        return e.exception.maybe_applied

    def test_kinds(self):
        http = lambda code: urllib.error.HTTPError("u", code, "x", {}, None)  # noqa: E731
        self.assertTrue(self.fails(socket.timeout("timed out")))
        self.assertTrue(self.fails(urllib.error.URLError(socket.timeout("timed out"))))
        self.assertTrue(self.fails(ConnectionResetError()))
        self.assertTrue(self.fails(http(500)))
        self.assertFalse(self.fails(http(400)))
        self.assertFalse(self.fails(http(404)))
        self.assertFalse(self.fails(urllib.error.URLError(ConnectionRefusedError())))
        self.assertFalse(self.fails(urllib.error.URLError(socket.gaierror())))

    def test_a_write_whose_answer_cannot_be_read_may_have_landed(self):
        resp = mock.MagicMock()
        resp.__enter__.return_value.read.return_value = b"<html>proxy</html>"
        client = sm.Spoolman("http://box:7912", opener=mock.Mock(open=mock.Mock(return_value=resp)))
        with self.assertRaises(sm.SpoolmanError) as e:
            client.use_weight(7, 2.0)
        self.assertTrue(e.exception.maybe_applied)
        with self.assertRaises(sm.SpoolmanError) as e:
            client.spools()
        self.assertFalse(e.exception.maybe_applied)


if __name__ == "__main__":
    unittest.main()
