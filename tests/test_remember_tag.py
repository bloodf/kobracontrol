import json
import os
import sys
import unittest
from unittest.mock import Mock, call

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol")]

import spoolman as sm  # noqa: E402


FIELD = "stock_label"
TAG = 'Blue "A"'
FIELDS = [{"key": FIELD, "field_type": "text"}]
GET_FIELDS = call("GET", "/v1/field/spool")
GET_SPOOL = call("GET", "/v1/spool/1")


def client(*answers):
    spoolman = sm.Spoolman()
    spoolman.call = Mock(side_effect=answers)
    return spoolman


class RememberTagTests(unittest.TestCase):
    def test_only_the_selected_field_changes(self):
        other = {sm.PRESET_FIELD: '"PLA"', "second_tag": "Raw name", "count": "0", "options": '[1,  2]', "note": ""}
        spool = {"id": 1, "extra": {**other, FIELD: '"Old"'}}
        expected = {**other, FIELD: json.dumps(TAG)}
        for reply in ({}, {"id": 1}, {"id": 1, "extra": {}}, {"id": 1, "extra": expected},
                      {"extra": {FIELD: ' blue  "a" '}}):
            with self.subTest(reply=reply):
                c = client(FIELDS, spool, reply)
                self.assertIs(c.remember_tag("1", FIELD, TAG), reply)
                self.assertEqual(c.call.call_args_list, [
                    GET_FIELDS, GET_SPOOL, call("PATCH", "/v1/spool/1", body={"extra": expected})])
                self.assertEqual(spool["extra"], {**other, FIELD: '"Old"'})

    def test_unreadable_field_list_never_triggers_registration(self):
        for fields in (None, {}, {"detail": "bad"}, [None], [{}], [{"key": 1}], [{"key": " "}]):
            with self.subTest(fields=fields):
                c = client(fields, {}, {"id": 1, "extra": {}}, {})
                with self.assertRaises(sm.SpoolmanError) as error:
                    c.remember_tag(1, FIELD, TAG)
                self.assertEqual((error.exception.kind, error.exception.maybe_applied), ("answer", False))
                self.assertEqual(c.call.call_args_list, [GET_FIELDS])

    def test_a_conflicting_non_text_definition_blocks_the_write(self):
        c = client([*FIELDS, {"key": FIELD, "field_type": "integer"}], {"id": 1, "extra": {}}, {})
        with self.assertRaises(sm.SpoolmanError) as error:
            c.remember_tag(1, FIELD, TAG)
        self.assertEqual(error.exception.kind, "field_type")
        self.assertEqual(c.call.call_args_list, [GET_FIELDS])

    def test_registration_can_return_a_field_or_the_catalog(self):
        definition = {"name": sm.TAG_FIELD_NAME, "field_type": "text"}
        for registered in (None, definition, FIELDS[0], [{"key": "another"}, *FIELDS]):
            with self.subTest(registered=registered):
                c = client([], registered, {"id": 1, "extra": {FIELD: None, "other": "1"}}, {})
                self.assertEqual(c.remember_tag(1, FIELD, TAG), {})
                self.assertEqual(c.call.call_args_list, [
                    GET_FIELDS, call("POST", "/v1/field/spool/" + FIELD, body=definition), GET_SPOOL,
                    call("PATCH", "/v1/spool/1", body={"extra": {FIELD: json.dumps(TAG), "other": "1"}})])

    def test_contradictory_registration_stops_before_the_spool(self):
        wrong_type = {"key": FIELD, "field_type": "integer"}
        for registered in (False, {"detail": "bad"}, {"key": "another"}, wrong_type, [wrong_type]):
            with self.subTest(registered=registered):
                c = client([], registered, {"id": 1, "extra": {}}, {})
                with self.assertRaises(sm.SpoolmanError) as error:
                    c.remember_tag(1, FIELD, TAG)
                self.assertEqual((error.exception.kind, error.exception.maybe_applied), ("answer", True))
                self.assertEqual(c.call.call_args_list, [
                    GET_FIELDS, call("POST", "/v1/field/spool/" + FIELD,
                                     body={"name": sm.TAG_FIELD_NAME, "field_type": "text"})])

    def test_no_patch_from_a_partial_or_different_spool(self):
        bad = [None, {}, ["bad"], {"id": 1}, {"id": 2, "extra": {"second_tag": '"Other"'}},
               {"id": True, "extra": {}}, {"id": 1.0, "extra": {}}, {"id": 1, "extra": []}, {"id": 1, "extra": ""}]
        for value in (None, False, 0, [], {}):
            bad.append({"id": 1, "extra": {"second_tag": '"Keep"', "other": value}})
        for spool in bad:
            with self.subTest(spool=spool):
                c = client(FIELDS, spool, {})
                with self.assertRaises(sm.SpoolmanError) as error:
                    c.remember_tag(1, FIELD, TAG)
                self.assertEqual((error.exception.kind, error.exception.maybe_applied), ("answer", False))
                self.assertEqual(c.call.call_args_list, [GET_FIELDS, GET_SPOOL])

    def test_unreadable_or_contradictory_patch_may_have_been_applied(self):
        for reply in (None, False, [], "bad", {"detail": "bad"}, {"id": 2}, {"id": True}, {"extra": []},
                      {"extra": {"other": False}}, {"extra": {FIELD: 1}}, {"extra": {FIELD: '"Old"'}}):
            with self.subTest(reply=reply):
                c = client(FIELDS, {"id": 1, "extra": None}, reply)
                with self.assertRaises(sm.SpoolmanError) as error:
                    c.remember_tag(1, FIELD, TAG)
                self.assertEqual((error.exception.kind, error.exception.maybe_applied), ("answer", True))
                self.assertEqual(c.call.call_args_list, [
                    GET_FIELDS, GET_SPOOL, call("PATCH", "/v1/spool/1", body={"extra": {FIELD: json.dumps(TAG)}})])


if __name__ == "__main__":
    unittest.main()
