"""Fixes from the Fable review (data side): the ledger, carryover, diagnostics, booking, presets, slice weights and
malformed remote data. Run: python3 -m unittest tests.test_fable_data"""

import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import usage  # noqa: E402
from test_usage import FakeSpoolman, LedgerCase  # noqa: E402


class UnreadableLedgerTests(LedgerCase):
    """KBR-012: a ledger file that can't be read at save time is set aside, never saved over as empty."""

    def test_this_windows_entries_survive_a_broken_file(self):
        host = self.start()
        self.remember(host, "a.gcode")
        host.ledger.unconfirmed_use({"id": "u1", "spool": 3, "grams": 4.0})
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("{garbage")
        host.ledger.sync()
        self.assertEqual([j.path for j in host.ledger.pending()], ["a.gcode"])
        self.assertEqual([u["id"] for u in host.ledger.unconfirmed], ["u1"])
        doc = self.saved()
        self.assertEqual([j["path"] for j in doc["jobs"]], ["a.gcode"])
        self.assertEqual([u["id"] for u in doc["unconfirmed"]], ["u1"])
        self.assertTrue(host.ledger.save_error)
        self.assertTrue([n for n in os.listdir(self.folder) if ".bad-" in n])

    def test_a_missing_file_is_no_error(self):
        host = self.start()
        self.remember(host, "a.gcode")
        os.remove(self.path)
        self.assertTrue(host.ledger.sync())
        self.assertEqual(host.ledger.save_error, "")


class UnexpectedBookingErrorTests(LedgerCase):
    """KBR-019: an unexpected error while booking keeps the job's grams as unconfirmed entries."""

    def test_grams_are_kept_as_unconfirmed(self):
        host = self.start()
        self.remember(host)
        with mock.patch.object(FakeSpoolman, "use_weight", side_effect=TypeError("odd answer")):
            self.feed(host, ("printing", "part.gcode"), ("finished", ""))
        self.assertEqual(host.ledger.pending(), [])
        self.assertEqual(sorted((u["slot"], u["grams"]) for u in host.ledger.unconfirmed), [(0, 2.0), (1, 3.0)])
        self.assertEqual(sorted((u["slot"], u["grams"]) for u in self.saved()["unconfirmed"]), [(0, 2.0), (1, 3.0)])


if __name__ == "__main__":
    unittest.main()
