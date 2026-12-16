"""A spool ID has to identify one active row before it can select a slot or a profile."""

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src" / "kobracontrol"), str(ROOT / "tests")]

import spoolman as sm
import test_usage as booking
import usage
from test_cached_tag_boundary import hub
from test_edges_service import FakeConn, FakeSm, attach, bare_service, base_view, raw_spool

URL = "http://spools.invalid"
PRINTER = "Anycubic Kobra X"
RED = raw_spool(41, location=PRINTER + " S1", name="Red")
BLUE = raw_spool(41, colour="0000FF", name="Blue")
SPARE = raw_spool(42, name="Spare")


class SpoolIdentity(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.cache = os.path.join(self.tmp, "inventory.json")
        self.svc, _, _ = bare_service(self, spools_path=self.cache)
        self.conn = FakeConn(view=base_view(boxes_reported=True))
        self.target = attach(self.svc, self.conn, spoolman_url=URL)
        self.slots = [hub(status=4, sku="")]
        self.svc._data = lambda conn: {"slots": self.slots}

    def read(self, *rows):
        FakeSm.spools_data = [dict(r) for r in rows]
        return self.svc.cmd_spools()

    def test_inventory_and_agent_omit_only_the_ambiguous_id(self):
        for first, second in ((RED, BLUE), (BLUE, RED), (RED, RED)):
            with self.subTest(first=first["filament"]["name"], second=second["filament"]["name"]):
                reply = self.read(first, SPARE, second)
                self.assertEqual(reply["spools"], [sm.spool_view(SPARE)])
                self.assertEqual(reply["bindings"], {})
                self.assertEqual(self.svc.links_for(self.target), ([sm.spool_view(SPARE)], {}))
                with self.assertRaises(ValueError):
                    self.svc.cmd_bind(0, 41)
                self.assertEqual(FakeSm.calls, [])
        self.assertEqual(self.read(RED, SPARE)["bindings"], {"0": 41})

    def test_archived_rows_cannot_supply_profile_or_balance(self):
        for rows in ((dict(BLUE, archived=True), RED), (RED, dict(BLUE, archived=True))):
            reply = self.read(*rows)
            self.assertEqual(reply["spools"], [sm.spool_view(RED)])
            self.assertEqual(reply["bindings"], {"0": 41})
        self.assertEqual(self.read(dict(RED, archived=True))["spools"], [])

    def test_cached_links_do_not_reintroduce_a_duplicate(self):
        data = {"v": 1, "url": URL, "spools": [sm.spool_view(s) for s in (RED, BLUE, SPARE)]}
        Path(self.cache).write_text(json.dumps(data))
        before = Path(self.cache).read_bytes()
        self.assertEqual(self.svc.cmd_spools_cache(),
                         {"spools": [sm.spool_view(SPARE)], "bindings": {}, "cached": True})
        self.assertEqual(Path(self.cache).read_bytes(), before)
        self.assertEqual(self.read(RED)["bindings"], {"0": 41})

    def test_invalid_ids_cannot_shadow_a_positive_integer(self):
        good = raw_spool(1, location=PRINTER + " S1")
        for bad in (True, "1", 1.0, None, 0, -3, []):
            with self.subTest(bad=bad):
                reply = self.read(good, dict(BLUE, id=bad))
                self.assertEqual(reply["spools"], [sm.spool_view(good)])
                self.assertEqual(reply["bindings"], {"0": 1})

    def test_conflict_does_not_trigger_colour_fallback_to_a_spare(self):
        FakeSm.spools_data = [dict(r) for r in (RED, BLUE, SPARE)]
        self.svc._follow_one(self.svc.generation, self.conn, self.target, True)
        self.slots[:] = [hub(sku="")]
        self.svc._follow_one(self.svc.generation, self.conn, self.target, True)
        self.assertEqual(FakeSm.calls, [])
        self.assertEqual(self.svc.bindings, {})

    def test_rename_is_refused_before_the_first_location_change(self):
        FakeSm.spools_data = [dict(r) for r in (RED, BLUE, SPARE)]
        self.assertEqual(self.svc.relink_renamed(URL, {PRINTER: "Office"}), 0)
        self.assertEqual(FakeSm.calls, [])
        FakeSm.spools_data = [dict(RED)]
        self.assertEqual(self.svc.relink_renamed(URL, {PRINTER: "Office"}), 1)
        self.assertEqual(FakeSm.calls, [(41, "Office S1")])

    def test_hidden_conflict_cannot_promote_another_location_on_a_cold_start(self):
        self.target.name = "Desk"
        desk = dict(RED, location="Desk S1")
        for location in (PRINTER + " S1", "Desk S1"):
            other = dict(SPARE, location=location)
            for rows in ((desk, other, BLUE), (BLUE, other, desk)):
                with self.subTest(location=location, first=rows[0]["location"]):
                    reply = self.read(*rows)
                    self.assertEqual(reply["spools"], [sm.spool_view(other)])
                    self.assertEqual(reply["bindings"], {})
                    self.assertEqual(self.svc.links_for(self.target)[1], {})
                    self.svc._spool_cache_read = False
                    self.svc.spools, self.svc.bindings = [], {}
                    self.assertEqual(self.svc.cmd_spools_cache(), {**reply, "cached": True})
        self.assertEqual(self.read(RED, BLUE, dict(SPARE, location="Desk S1"))["bindings"], {"0": 42})

    def test_location_ties_never_compare_invalid_ids(self):
        rows = [dict(RED, id="41"), RED]
        self.assertEqual(sm.bindings_from_locations(rows, PRINTER), {0: 41})
        self.assertEqual(sm.bindings_from_locations([*rows, BLUE], PRINTER), {})


class DelayedLookup(booking.LedgerCase):
    def test_ambiguous_id_waits_for_a_clean_location_instead_of_booking_it(self):
        host = self.start(bindings={})
        self.remember(host)
        found = dict(RED, location=booking.NAME + " S1")
        booking.FakeSpoolman.spools_list = [found, BLUE]
        self.feed(host, ("printing", "part.gcode"), ("finished", ""))
        self.assertEqual(booking.FakeSpoolman.uses, [])
        self.assertEqual(len(host.ledger.pending()), 1)
        booking.FakeSpoolman.spools_list = [found, dict(BLUE, archived=True)]
        with mock.patch.object(usage.time, "time", return_value=time.time() + usage.RETRY_AFTER + 1):
            host.retry_due()
            host.retry_due()
        self.assertEqual(booking.FakeSpoolman.uses, [(41, 2.0)])
        self.assertFalse(host.ledger.pending())
