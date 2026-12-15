"""A delayed booking belongs to the year of the observed finish, even after reopening the ledger."""

import json
import os
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import peers  # noqa: E402
import test_usage  # noqa: E402
import usage  # noqa: E402

YEAR = datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp()
FINISH = YEAR - 20
MODEL = "Kobra X"


class JobTests(unittest.TestCase):
    def test_finish_uses_epoch_seconds_even_with_a_relative_scheduler(self):
        job = usage.Job("qa.invalid", "a.gcode", {0: 0.13}, now=10)
        ledger = usage.Ledger()
        ledger.add(job)
        ledger.observe(job.host, "printing", job.path, now=11)
        self.assertIsNone(job.finished_at)
        with mock.patch.object(usage.time, "time", return_value=FINISH + 0.25):
            self.assertEqual(ledger.observe(job.host, "finished", "", now=12), [(job, "book")])
        ledger.retry_later(job, now=15)
        self.assertEqual(job.retry_at, 15 + usage.RETRY_AFTER)
        self.assertEqual(usage.Job.from_dict(job.to_dict()).finished_at, FINISH + 0.25)

    def test_failed_claim_save_keeps_the_first_observed_finish(self):
        job = usage.Job("qa.invalid", "a.gcode", {0: 0.13}, now=10)
        ledger = usage.Ledger()
        ledger.add(job)
        ledger.observe(job.host, "printing", job.path, now=11)
        with (mock.patch.object(ledger, "_save", return_value=False),
              mock.patch.object(usage.time, "time", return_value=FINISH)):
            self.assertEqual(ledger.observe(job.host, "finished", "", now=12), [])
        with mock.patch.object(usage.time, "time", return_value=YEAR + 5):
            self.assertEqual(ledger.observe(job.host, "finished", "", now=37), [(job, "book")])
        self.assertEqual(job.finished_at, FINISH)

    def test_only_a_bookable_finish_gets_a_timestamp(self):
        for state, armed, restored in (("finished", False, False), ("finished", True, True),
                                       ("cancelled", True, False), ("error", True, False), ("ended", True, False)):
            with self.subTest(state=state, armed=armed, restored=restored):
                job = usage.Job("qa.invalid", "a.gcode", {0: 0.13}, now=10)
                job.armed, job.restored = armed, restored
                self.assertNotEqual(usage._step(job, state, job.path, 12), "book")
                self.assertIsNone(job.finished_at)

    def test_legacy_or_invalid_metadata_keeps_the_job_and_uses_the_old_fallback(self):
        old = {"id": "legacy", "host": "qa.invalid", "path": "a.gcode", "per_slot": {"0": 0.13},
               "created": 10, "retry_at": 80, "bindings": {"0": 7}}
        invalid = (None, True, False, 0, -1, float("nan"), float("inf"), -float("inf"), 32e9,
                   10 ** 400, str(FINISH), [], {})
        host = usage.UsageMixin()
        host.peers = mock.Mock()
        for extra in [{}] + [{"finished_at": value, "model": []} for value in invalid]:
            with self.subTest(extra=extra):
                job = usage.Job.from_dict({**old, **extra})
                self.assertEqual((job.id, job.per_slot, job.bindings, job.retry_at), ("legacy", {0: 0.13}, {0: 7}, 80))
                self.assertEqual((job.finished_at, job.model), (None, ""))
                self.assertNotIn("finished_at", job.to_dict())
                self.assertNotIn("model", job.to_dict())
                json.dumps(job.to_dict(), allow_nan=False)
                with mock.patch.object(usage.time, "time", return_value=YEAR + 45):
                    host._share_print(job, job.bindings)
                record = host.peers.note_print.call_args.args[0]
                self.assertEqual((record["finished_at"], record["model"]), (YEAR + 45, ""))

    def test_bad_clock_or_model_does_not_discard_the_other_field(self):
        job = usage.Job("qa.invalid", "a.gcode", {0: 0.13}, now=10)
        job.armed = True
        with mock.patch.object(usage.time, "time", return_value=float("nan")):
            self.assertEqual(usage._step(job, "finished", "", 12), "book")
        job.model = MODEL
        saved = job.to_dict()
        self.assertNotIn("finished_at", saved)
        self.assertEqual(usage.Job.from_dict(saved).model, MODEL)
        restored = usage.Job.from_dict({**saved, "finished_at": FINISH, "model": 42})
        self.assertEqual((restored.finished_at, restored.model), (FINISH, ""))


class FinishedAtTests(test_usage.LedgerCase):
    def session(self):
        host = self.start()
        self.addCleanup(host.ledger.close)
        host.peers = peers.SpoolerLink(self.folder)
        return host

    def finish(self, host, at, weight):
        with mock.patch.object(usage.time, "time", return_value=at - 2):
            job = host.remember_job("part.gcode", {0: 0}, [{"index": 0, "weight": weight}])
            host.track(test_usage.PRINTER, test_usage.view("printing", "part.gcode"))
        with mock.patch.object(usage.time, "time", return_value=at):
            host.track(test_usage.PRINTER, {"state": "finished", "filename": "", "model": MODEL})
        return job.id

    def shared(self):
        return json.loads(Path(self.folder, "kobracontrol", peers.PRINTS_FILE).read_bytes())["prints"]

    def check_year(self, reopen):
        host = self.session()
        test_usage.FakeSpoolman.unreachable = True
        first = self.finish(host, FINISH, 0.13)
        if reopen:
            host.ledger.close()
            host = self.session()
        test_usage.FakeSpoolman.unreachable = False
        second = self.finish(host, YEAR + 12, 0.27)
        with mock.patch.object(usage.time, "time", return_value=YEAR + 45):
            host.retry_due()
        records = self.shared()
        self.assertEqual([r["slots"][0]["grams"] for r in records if r["finished_at"] >= YEAR], [0.27])
        self.assertEqual([(r["id"], r["finished_at"], r["model"]) for r in records],
                         [(second, YEAR + 12, MODEL), (first, FINISH, MODEL)])

    def test_delayed_booking_stays_in_the_previous_year(self):
        self.check_year(reopen=False)

    def test_reopened_booking_stays_in_the_previous_year(self):
        self.check_year(reopen=True)

    def test_repeated_retries_keep_the_finish_and_model_on_disk(self):
        host = self.session()
        test_usage.FakeSpoolman.unreachable = True
        first = self.finish(host, FINISH, 0.13)
        for attempt in (1, 2):
            [saved] = self.saved()["jobs"]
            due = FINISH + attempt * usage.RETRY_AFTER
            self.assertEqual((saved["id"], saved["retry_at"], saved["finished_at"], saved["model"]),
                             (first, due, FINISH, MODEL))
            host.ledger.close()
            host = self.session()
            test_usage.FakeSpoolman.unreachable = attempt == 1
            with mock.patch.object(usage.time, "time", return_value=due):
                host.retry_due()
        [record] = self.shared()
        self.assertEqual((record["finished_at"], record["model"]), (FINISH, MODEL))
        self.assertEqual(test_usage.FakeSpoolman.uses, [(7, 0.13)])
        self.assertEqual(self.saved()["jobs"], [])


if __name__ == "__main__":
    unittest.main()
