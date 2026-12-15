"""Only one active Spoolman row can supply a slot's name and level in print setup."""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol")]

import printsetup as ps  # noqa: E402
import service  # noqa: E402
import spoolman as sm  # noqa: E402


RUBY = {"id": 41, "vendor": "QA", "name": "Ruby", "location": "Kobra S1", "colour": "#FF0000", "remaining": 800, "initial": 1000}
BLUE = {"id": 41, "vendor": "QA", "name": "Blue", "location": "", "colour": "#0000FF", "remaining": 150, "initial": 1000}


class SetupSpoolIdentity(unittest.TestCase):
    def assert_slot(self, rows, name, fraction):
        self.assertEqual(sm.bindings_from_locations(rows, "Kobra"), {0: 41} if name else {})
        bindings = {0: 41}  # A link from the previous read can still be in the dialog.
        ace = {"index": 0, "status": 5, "type": "PLA", "color": [255, 0, 0], "consumables_percent": 37}
        data, _ = service.status_data({"multi_color_box": [{"id": 0, "slots": [ace]}]}, bindings=bindings)
        links = ps.spool_links(rows, bindings)
        slot, = ps.page_slots(data, links)
        self.assertEqual((slot["spool"], slot["fraction"], slot["colour"], slot["tray"]), (name, fraction, "#FF0000", 0))
        self.assertEqual(links, {0: {"name": name, "fraction": fraction}} if name else {})

    def test_duplicate_id_keeps_ace_even_if_only_one_row_has_a_location(self):
        for rows in ([RUBY, BLUE], [BLUE, RUBY], [RUBY, RUBY], [RUBY, BLUE, RUBY]):
            with self.subTest(order=[r["name"] for r in rows]):
                self.assert_slot(rows, "", 0.37)

    def test_archived_rows_do_not_compete_or_satisfy_a_stale_binding(self):
        archived = dict(BLUE, location="Kobra S1", archived=True)
        for rows in ([RUBY, archived], [archived, RUBY]):
            with self.subTest(first=rows[0]["name"]):
                self.assert_slot(rows, "QA Ruby", 0.8)
        self.assertEqual(ps.spool_links([archived], {0: 41}), {})

    def test_only_the_ambiguous_id_is_omitted_until_the_next_valid_read(self):
        other = dict(BLUE, id=42)
        bindings = {0: 41, 1: 42, 2: 99}
        rows = [RUBY, BLUE, other]
        valid = {1: {"name": "QA Blue", "fraction": 0.15}}
        self.assertEqual(ps.spool_links(rows, bindings), valid)
        self.assertEqual(ps.spool_links(rows[::-1], bindings), valid)
        self.assertEqual(ps.spool_links([other, RUBY], bindings), {**valid, 0: {"name": "QA Ruby", "fraction": 0.8}})

    def test_only_positive_integer_ids_can_link(self):
        for sid in (True, False, 1.0, "41", 0, -1, None):
            with self.subTest(sid=sid):
                self.assertEqual(ps.spool_links([dict(RUBY, id=sid)], {0: sid}), {})

    def test_bool_and_float_cannot_alias_an_integer_on_either_side(self):
        for alias in (True, 1.0):
            with self.subTest(alias=alias):
                rows = [dict(RUBY, id=1), dict(BLUE, id=alias)]
                self.assertEqual(ps.spool_links(rows, {0: 1, 1: alias}), {0: {"name": "QA Ruby", "fraction": 0.8}})


if __name__ == "__main__":
    unittest.main()
