"""Fixes from the Fable review (data side): the ledger, carryover, diagnostics, booking, presets, slice weights and
malformed remote data. Run: python3 -m unittest tests.test_fable_data"""

import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import io  # noqa: E402
import zipfile  # noqa: E402

import certs  # noqa: E402
import cloud  # noqa: E402
import diagnostics  # noqa: E402
import jobs  # noqa: E402
import kobra  # noqa: E402
import peers  # noqa: E402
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


class DiagnosticsMaskTests(unittest.TestCase):
    """KBR-018: one line per class of identifier the docs say is hidden."""

    def test_mask_table(self):
        for raw, masked in [
            ("GET http://kobra-x.local:18910/info", "GET http://[host-1]:18910/info"),
            ("spoolman at https://spool.tail1234.ts.net/api", "spoolman at https://[host-1]/api"),
            ("rtsp://[hidden]@cam.lan/live", "rtsp://[hidden]@[host-1]/live"),
            ("http://localhost:7912 and http://127.0.0.1:7912", "http://localhost:7912 and http://[ip-1]:7912"),
            ('"host": "printer.home", host=box', '"host": "[host-1]", host=[host-2]'),
            ("Host: kobra.example:8780", "Host: [host-1]:8780"),
            ("host=10.0.0.5", "host=[ip-1]"),
            ("from fe80::1c2b:3a4d%en0 and 2001:db8:0:0:0:0:0:7", "from [ip-1] and [ip-2]"),
            ("at http://[fd7a:115c::1]:8780/", "at http://[[ip-1]]:8780/"),
            ("12:34:56 started", "12:34:56 started"),
            ("printer 0f8fad5b-d9cb-469f-a165-70867728950e", "printer [id]"),
            ('"password": "correct horse battery"', '"password": "[hidden]"'),
            ("{'secret': 'two words'}", "{'secret': '[hidden]'}"),
            ('"token": "a\\"b c"', '"token": "[hidden]"'),
        ]:
            with self.subTest(raw=raw):
                self.assertEqual(diagnostics.mask(raw), masked)


class SliceWeightTests(LedgerCase):
    """KBR-022: NaN, infinite and negative slice weights are never booked."""

    def test_plate_weights_keep_only_finite_non_negative_grams(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("Metadata/slice_info.config", '<config><plate><metadata key="index" value="1"/>'
                       '<filament id="1" used_g="nan"/><filament id="2" used_g="-5"/><filament id="3" used_g="inf"/>'
                       '<filament id="4" used_g="2.5"/></plate></config>')
        with zipfile.ZipFile(buf) as z:
            self.assertEqual(jobs._plate_weights(z, 1), {3: 2.5})

    def test_remember_job_skips_bad_weights(self):
        host = self.start()
        job = host.remember_job("p.gcode", {0: 0, 1: 1, 2: 0}, [{"index": 0, "weight": float("nan")},
                                                                 {"index": 1, "weight": -5.0},
                                                                 {"index": 2, "weight": 1.5}])
        self.assertEqual(job.per_slot, {0: 1.5})
        self.assertIsNone(host.remember_job("q.gcode", {0: 0}, [{"index": 0, "weight": float("inf")}]))


class MalformedRemoteDataTests(unittest.TestCase):
    """KBR-023: malformed data from Spooler, Anycubic Cloud or the printer is handled, not raised."""

    def test_a_stock_row_with_colours_not_a_list(self):
        self.assertEqual(peers._row({"id": 4, "colours": 5})["colours"], [])

    def test_deeply_nested_cloud_json(self):
        nested = "[" * 200000
        self.assertEqual(cloud._obj("{" * 200000), {})
        account = cloud.Account(os.path.join(self.tmp(), "cloud.json"), http=lambda *a, **k: (200, nested.encode()))
        with self.assertRaises(cloud.CloudError):
            account._call("GET", "/x", None, False, 5)

    def test_a_box_whose_id_is_unhashable(self):
        old = [{"id": 0, "slots": []}]
        merged = kobra._merge_boxes(old, [{"id": [1], "slots": []}, {"id": {"a": 1}, "slots": []}])
        self.assertEqual(len(merged), 3)

    def tmp(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        return folder


class CertificateScanTests(unittest.TestCase):
    """KBR-046: Find certificate opens regular files only; a named pipe would block the read."""

    @unittest.skipUnless(hasattr(os, "mkfifo"), "named pipes are POSIX")
    def test_a_named_pipe_is_not_scanned(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        os.mkfifo(os.path.join(folder, "pipe.dll"))
        with open(os.path.join(folder, "real.dll"), "w", encoding="ascii") as f:
            f.write("x")
        self.assertEqual([os.path.basename(p) for p in certs._files([folder], [])], ["real.dll"])


if __name__ == "__main__":
    unittest.main()
