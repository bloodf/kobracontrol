"""Sharing a finished print must not lose history or interfere with booking it."""

import json
import os
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import peers  # noqa: E402
import test_usage  # noqa: E402


def history(**fields):
    return {"schema": "kobracontrol-prints", "version": 1, "prints": [{"id": "old", "extra": [None, 7]}],
            "extension": {"opaque": True}, **fields}


class PrintFileSafety(test_usage.LedgerCase):
    def setUp(self):
        super().setUp()
        self.history = Path(self.folder, peers.SELF, peers.PRINTS_FILE)
        self.history.parent.mkdir()
        self.logs = []
        self.link = peers.SpoolerLink(self.folder, log=self.logs.append)

    def assert_warning(self):
        self.assertEqual(len(self.logs), 1, self.logs)
        self.assertIn("Spooler's history won't show this print", self.logs[0])

    def assert_refused(self, raw):
        self.history.write_bytes(raw)
        self.logs.clear()
        with mock.patch.object(peers, "write_json", wraps=peers.write_json) as write:
            self.assertIsNone(self.link.note_print({"id": "new"}))
        self.assertEqual(self.history.read_bytes(), raw)
        write.assert_not_called()
        self.assert_warning()

    def test_damaged_or_ambiguous_json_is_left_in_place(self):
        prefix = json.dumps(history()).encode()[:-1]
        for raw in (b"", b"\xff", prefix, b"[]", b"null", prefix + b',"prints":[]}',
                    prefix + b',"number":NaN}', prefix + b',"number":1e999}'):
            with self.subTest(raw=raw):
                self.assert_refused(raw)

    def test_only_a_recognized_v1_history_can_be_extended(self):
        for doc in ({}, {"prints": []}, {"schema": peers.PRINTS_SCHEMA, "version": 1},
                    {"schema": peers.PRINTS_SCHEMA, "prints": []}, {"version": 1, "prints": []},
                    history(schema="other"), history(version=2), history(version=True), history(version=1.0),
                    history(version="1"), history(prints={}), history(prints=None), history(prints=[None]),
                    history(prints=[{"id": "new"}, {}]), history(prints=[{"id": ""}]), history(prints=[{"id": 1}])):
            with self.subTest(doc=doc):
                self.assert_refused(json.dumps(doc, indent=2).encode())

    def test_v1_preserves_opaque_fields_and_duplicates_change_no_bytes(self):
        for doc in (history(prints=[]), history()):
            with self.subTest(doc=doc):
                self.history.write_text(json.dumps(doc), encoding="utf-8")
                self.link.note_print({"id": "new", "spoolman": "HTTP://EXAMPLE.ORG:80/"})
                saved = self.history.read_bytes()
                new = {"id": "new", "spoolman": "http://example.org"}
                self.assertEqual(json.loads(saved), {**doc, "prints": doc["prints"] + [new]})
                peers.SpoolerLink(self.folder, log=self.logs.append).note_print({"id": "new"})
                self.assertEqual(self.history.read_bytes(), saved)
                self.assertEqual(self.logs, [])

    def test_bad_incoming_id_does_not_make_a_valid_history_unusable(self):
        original = json.dumps(history()).encode()
        self.history.write_bytes(original)
        for bad in ({}, {"id": True}, {"id": ""}, {"id": 7}):
            with self.subTest(bad=bad):
                self.logs.clear()
                self.link.note_print(bad)
                self.assertEqual(self.history.read_bytes(), original)
                self.assert_warning()

    def test_a_read_failure_is_not_a_first_run(self):
        with mock.patch.object(peers, "read_json", return_value=(None, "unreadable")):
            self.link.note_print({"id": "new"})
        self.assertFalse(self.history.exists())
        self.assert_warning()

    def test_transient_failures_keep_the_old_file_for_the_next_window(self):
        original = json.dumps(history()).encode()
        for problem in ("unreadable", "missing", "replace"):
            with self.subTest(problem=problem):
                self.history.write_bytes(original)
                self.logs.clear()
                failure = (mock.patch.object(peers, "_replace", side_effect=PermissionError("busy"))
                           if problem == "replace" else mock.patch.object(peers, "read_json", return_value=(None, problem)))
                with failure:
                    self.link.note_print({"id": "skipped"})
                self.assertEqual(self.history.read_bytes(), original)
                self.assert_warning()
                peers.SpoolerLink(self.folder, log=self.logs.append).note_print({"id": "later"})
                self.assertEqual([p["id"] for p in json.loads(self.history.read_bytes())["prints"]], ["old", "later"])
                self.assert_warning()

    def test_neither_a_file_link_nor_a_dangling_link_is_replaced(self):
        target = self.history.with_name("other.json")
        try:
            self.history.symlink_to(target)
        except (OSError, NotImplementedError):
            self.skipTest("Symbolic links are unavailable")
        self.link.note_print({"id": "first"})
        self.assertTrue(self.history.is_symlink())
        self.assertFalse(target.exists())
        self.assert_warning()
        self.logs.clear()
        original = json.dumps(history()).encode()
        target.write_bytes(original)
        self.link.note_print({"id": "second"})
        self.assertTrue(self.history.is_symlink())
        self.assertEqual(target.read_bytes(), original)
        self.assert_warning()

    def test_unknown_history_survives_while_the_next_booking_can_proceed(self):
        raw = json.dumps(history(version=2)).encode()
        self.history.write_bytes(raw)
        host = self.start()
        host.peers = self.link
        self.remember(host)
        self.feed(host, ("printing", "part.gcode"), ("finished", ""), ("finished", ""))
        host.retry_due()
        self.assertEqual(self.history.read_bytes(), raw)
        self.assertEqual(sorted(test_usage.FakeSpoolman.uses), [(7, 2.0), (9, 3.0)])
        self.assert_warning()

    def test_unreadable_history_does_not_block_or_repeat_a_booking(self):
        first = self.start()
        self.remember(first)
        second = self.start()
        for host in (first, second):
            host.peers = peers.SpoolerLink(self.folder, log=self.logs.append)
            self.feed(host, ("printing", "part.gcode"))
        with mock.patch.object(peers, "read_json", side_effect=RecursionError("nested JSON")):
            for host in (first, second):
                self.feed(host, ("finished", ""), ("finished", ""))
                host.retry_due()
        self.assertEqual(sorted(test_usage.FakeSpoolman.uses), [(7, 2.0), (9, 3.0)])
        self.assertEqual(self.saved()["jobs"], [])
        self.assertEqual(self.saved()["unconfirmed"], [])
        self.assertFalse(self.history.exists())
        self.assert_warning()
