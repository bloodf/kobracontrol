"""Shared print history contains confirmed spool usage, including late confirmations."""
import json
import time
from pathlib import Path
from unittest import mock

import test_usage as fixture
import test_usage_retry as retry


class ConfirmedPrints(retry.RetryCase):
    def setUp(self):
        super().setUp()
        self.path_to_prints = Path(self.folder, "kobracontrol", fixture.peers.PRINTS_FILE)
        self.logs = []
        self.link = fixture.peers.SpoolerLink(self.folder, log=self.logs.append)

    def host(self):
        host = self.start(bindings={0: 31, 1: 72, 2: 84})
        host.peers = self.link
        return host

    def finish(self, host):
        job = host.remember_job("part.gcode", {i: i for i in range(3)},
                                [{"index": i, "weight": g} for i, g in enumerate((1.23, 0.04, 0.07))])
        self.feed(host, ("printing", "part.gcode"))
        host.track(fixture.PRINTER, {"state": "finished", "filename": "", "model": "Kobra X"})
        return job

    def read(self):
        [record] = json.loads(self.path_to_prints.read_text(encoding="utf-8"))["prints"]
        return record

    def test_only_confirmed_slots_reach_history_across_retry_and_restart(self):
        host = self.host()
        retry.Spoolman.refuse = {72}
        job = self.finish(host)
        first = self.read()
        self.assertEqual(first["slots"], [{"slot": 0, "grams": 1.23, "spool": 31}])
        self.assertTrue(first["confirmed_slots"])
        self.assertEqual(first["id"], job.id)
        host.ledger.close()
        other = self.host()
        [rejected] = other.cmd_usage()["unconfirmed"]
        with mock.patch.object(fixture.usage.time, "time", return_value=time.time() + 120):
            other.retry_due()
        self.assertEqual([s["spool"] for s in self.read()["slots"]], [31, 84])
        retry.Spoolman.refuse.clear()
        other.cmd_usage_retry(rejected["id"])
        last = self.read()
        self.assertEqual([s["spool"] for s in last["slots"]], [31, 72, 84])
        self.assertEqual([s["grams"] for s in last["slots"]], [1.23, 0.04, 0.07])
        self.assertEqual({**first, "slots": last["slots"]}, last)
        self.assertEqual(last["model"], "Kobra X")
        self.assertEqual(fixture.FakeSpoolman.uses, [(31, 1.23), (84, 0.07), (72, 0.04)])

    def test_no_publication_while_first_response_pending_or_after_mark_checked(self):
        host = self.host()
        observations = []

        class Pending(retry.Spoolman):
            def use_weight(client, sid, grams):
                observations.append(self.path_to_prints.exists())
                super().use_weight(sid, grams)

        host.spoolman_factory = Pending
        retry.Spoolman.silent = True
        fixture.FakeSpoolman.fail_on = {31}
        self.finish(host)
        self.assertEqual(observations, [False])
        [entry] = host.cmd_usage()["unconfirmed"]
        self.assertFalse(entry["retry"])
        host.cmd_usage_ack(entry["id"])
        self.assertFalse(self.path_to_prints.exists())

    def test_a_verified_landing_adds_one_slot_without_resending(self):
        host = self.host()
        fixture.FakeSpoolman.fail_on = retry.Spoolman.landed = {31}
        self.finish(host)
        [entry] = host.cmd_usage()["unconfirmed"]
        self.assertFalse(self.path_to_prints.exists())
        self.assertTrue(host.cmd_usage_retry(entry["id"])["acknowledged"][-1]["found"])
        self.assertEqual(self.read()["slots"], [{"slot": 0, "grams": 1.23, "spool": 31}])
        self.assertEqual(fixture.FakeSpoolman.uses, [])

    def test_subcentigram_trace_cannot_hide_a_confirmed_spool(self):
        host = self.host()
        host.remember_job("part.gcode", {0: 0, 1: 1, 2: 4}, [{"index": 0, "weight": 0.004},
                                                              {"index": 1, "weight": 1.19},
                                                              {"index": 2, "weight": 0.004}])
        self.feed(host, ("printing", "part.gcode"), ("finished", ""))
        self.assertEqual(self.read()["slots"], [{"slot": 1, "grams": 1.19, "spool": 72}])

    def test_busy_history_recovers_confirmations_without_booking_stock_again(self):
        host = self.host()
        locks = fixture.peers.filelock
        with locks.locked(str(self.path_to_prints)), mock.patch.object(locks, "WAIT_S", 0):
            job = self.finish(host)
            host.retry_due()
            self.assertFalse(self.path_to_prints.exists())
        self.assertEqual(fixture.FakeSpoolman.uses, [(31, 1.23), (72, 0.04), (84, 0.07)])
        host.retry_due()
        self.assertTrue(self.path_to_prints.exists(), "confirmed usage lost after lock was released")
        record = self.read()
        self.assertEqual(record["id"], job.id)
        self.assertEqual([(s["spool"], s["grams"]) for s in record["slots"]], fixture.FakeSpoolman.uses)
        with mock.patch.object(fixture.peers, "write_json") as write:
            host.retry_due()
            write.assert_not_called()
        self.assertEqual(len(fixture.FakeSpoolman.uses), 3)

    def test_failed_history_replace_can_merge_with_a_late_manual_confirmation(self):
        host = self.host()
        retry.Spoolman.refuse = {72}
        with mock.patch.object(fixture.peers, "_replace", side_effect=PermissionError("busy")):
            job = self.finish(host)
        self.assertFalse(self.path_to_prints.exists())
        [rejected] = host.cmd_usage()["unconfirmed"]
        retry.Spoolman.refuse.clear()
        host.cmd_usage_retry(rejected["id"])
        host.retry_due()
        self.assertEqual(self.read()["id"], job.id)
        self.assertEqual([row["spool"] for row in self.read()["slots"]], [31, 72])
        self.assertEqual(fixture.FakeSpoolman.uses, [(31, 1.23), (72, 0.04)])

    def test_the_shared_history_never_holds_a_spoolman_password(self):
        self.link.note_print({"id": "c" * 32, "finished_at": 1000, "confirmed_slots": True, "file": "p.gcode",
                              "printer": "Kobra", "model": "X", "spoolman": "https://admin:s3cret@Box:7912/",
                              "slots": [{"slot": 0, "spool": 3, "grams": 0.25}]})
        self.assertNotIn("s3cret", self.path_to_prints.read_text(encoding="utf-8"))
        self.assertEqual(self.read()["spoolman"], "https://box:7912")

    def test_later_writer_keeps_its_own_slots_and_an_older_deferred_receipt_is_frozen(self):
        base = {"id": "a" * 32, "finished_at": 1000, "confirmed_slots": True, "file": "p.gcode",
                "printer": "Kobra", "model": "X", "spoolman": fixture.URL}
        first = {"slot": 0, "spool": 3, "grams": 0.25}
        last = {"slot": 2, "spool": 7, "grams": 0.09}
        with mock.patch.object(fixture.peers, "_replace", side_effect=PermissionError("busy")):
            self.link.note_print({**base, "slots": [first]})
            self.link.note_print({**base, "slots": [last]})
        first["spool"], last["grams"] = 99, 88
        other = fixture.peers.SpoolerLink(self.folder, log=self.logs.append)
        other.note_print({**base, "slots": [{"slot": 1, "spool": 9, "grams": 3}]})
        self.link.retry_prints()
        self.assertEqual([(r["spool"], r["grams"]) for r in self.read()["slots"]],
                         [(3, 0.25), (9, 3), (7, 0.09)])

    def test_denied_read_during_retry_keeps_all_receipts_and_merges_another_windows_slot(self):
        record = {"id": "a" * 32, "finished_at": 1000, "confirmed_slots": True, "file": "p.gcode",
                  "printer": "Kobra", "model": "X", "spoolman": fixture.URL,
                  "slots": [{"slot": 0, "spool": 600, "grams": 10.17}]}
        second = {**record, "id": "b" * 32}
        with mock.patch.object(fixture.peers, "_replace", side_effect=PermissionError("busy")):
            self.link.note_print(record)
            self.link.note_print(second)
        other = fixture.peers.SpoolerLink(self.folder, log=self.logs.append)
        other.note_print({**record, "slots": [{"slot": 1, "spool": 601, "grams": 13.68}]})
        original = self.path_to_prints.read_bytes()
        with mock.patch.object(fixture.peers, "open", create=True, side_effect=PermissionError("denied")) as read:
            self.link.retry_prints()
        self.assertEqual(read.call_count, 1)
        self.assertEqual(self.path_to_prints.read_bytes(), original)
        self.assertEqual(list(self.link._pending_prints), [record["id"], second["id"]])
        self.link.retry_prints()
        self.link.retry_prints()
        self.assertFalse(self.link._pending_prints)
        first, later = json.loads(self.path_to_prints.read_text(encoding="utf-8"))["prints"]
        self.assertEqual([(row["slot"], row["grams"]) for row in first["slots"]], [(0, 10.17), (1, 13.68)])
        self.assertEqual(later["id"], second["id"])
        self.assertEqual(later["slots"], second["slots"])
        self.assertEqual(fixture.FakeSpoolman.uses, [])

    def test_initial_read_error_defers_confirmed_usage_but_bad_json_does_not(self):
        record = {"id": "a" * 32, "finished_at": 1000, "confirmed_slots": True, "file": "p.gcode",
                  "printer": "Kobra", "model": "X", "spoolman": fixture.URL,
                  "slots": [{"slot": 0, "spool": 600, "grams": 10.17}]}
        self.path_to_prints.parent.mkdir(parents=True, exist_ok=True)
        self.path_to_prints.write_bytes(b"{")
        self.assertFalse(self.link.note_print(record))
        self.assertFalse(self.link._pending_prints)
        self.assertEqual(self.path_to_prints.read_bytes(), b"{")
        other = fixture.peers.SpoolerLink(self.folder, log=self.logs.append)
        self.path_to_prints.unlink()
        other.note_print({**record, "id": "b" * 32})
        before = self.path_to_prints.read_bytes()
        with mock.patch.object(fixture.peers, "open", create=True, side_effect=OSError("temporary")):
            self.assertTrue(self.link.note_print(record))
        self.assertEqual(self.path_to_prints.read_bytes(), before)
        self.assertEqual(list(self.link._pending_prints), [record["id"]])
        self.link.retry_prints()
        self.assertEqual([r["id"] for r in json.loads(self.path_to_prints.read_bytes())["prints"]],
                         ["b" * 32, record["id"]])
        self.assertFalse(self.link._pending_prints)

    def test_conflicting_deferred_job_does_not_hide_an_unrelated_receipt(self):
        base = {"id": "a" * 32, "finished_at": 1000, "confirmed_slots": True, "file": "p.gcode",
                "printer": "Kobra", "model": "X", "spoolman": fixture.URL,
                "slots": [{"slot": 0, "spool": 3, "grams": 0.25}]}
        with mock.patch.object(fixture.peers, "_replace", side_effect=PermissionError("busy")):
            self.link.note_print(base)
            self.link.note_print({**base, "id": "b" * 32})
        other = fixture.peers.SpoolerLink(self.folder, log=self.logs.append)
        other.note_print({**base, "file": "other.gcode"})
        self.link.retry_prints()
        records = json.loads(self.path_to_prints.read_text(encoding="utf-8"))["prints"]
        self.assertEqual([(r["id"], r["file"]) for r in records],
                         [(base["id"], "other.gcode"), ("b" * 32, "p.gcode")])

    def test_unmarked_history_cannot_be_extended_or_repriced(self):
        base = {"id": "b" * 32, "finished_at": 123, "file": "a.gcode", "printer": "Kobra", "model": "X",
                "spoolman": fixture.URL, "slots": [{"slot": 1, "grams": 2, "spool": 7}], "future": [4]}
        self.link.note_print(base)
        original = self.path_to_prints.read_bytes()
        self.link.note_print({**base, "confirmed_slots": True, "slots": [{"slot": 2, "grams": 3, "spool": 9}]})
        self.assertEqual(self.path_to_prints.read_bytes(), original)

    def test_cumulative_writers_cannot_change_an_earlier_slot_or_its_origin(self):
        base = {"id": "a" * 32, "finished_at": 1000, "confirmed_slots": True, "file": "p.gcode",
                "printer": "Kobra", "model": "X", "spoolman": fixture.URL}
        row = {"slot": 0, "spool": 3, "grams": 0.25}
        other = {**row, "slot": 2}
        self.link.note_print({**base, "slots": [row]})
        second = fixture.peers.SpoolerLink(self.folder, log=self.logs.append)
        second.note_print({**base, "slots": [other]})
        self.assertEqual(self.read()["slots"], [row, other])
        saved = self.path_to_prints.read_bytes()
        new = {**row, "slot": 3}
        for changes in ({"slots": [row]}, {"slots": [new, {**row, "grams": 1}]},
                        {"slots": [new, new]}, {"slots": [new], "spoolman": "http://other"},
                        {"slots": [new], "finished_at": 999}, {"slots": [new], "file": "different.gcode"},
                        {"slots": [new], "confirmed_slots": False}, {"slots": [{**new, "spool": True}]}):
            with self.subTest(changes=changes):
                self.link.note_print({**base, **changes})
                self.assertEqual(self.path_to_prints.read_bytes(), saved)
