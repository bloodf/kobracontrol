"""Issue #155: a slot's RFID tag (the SKU the printer reports for a read tag) links the Spoolman spool whose tag field
holds it, and a tag can be remembered for a spool (docs/protocol.md, "RFID tags and Spoolman")."""

import io
import json
import math
import os
import sys
import time
import unittest
from unittest import mock
import urllib.error
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import ace  # noqa: E402
import service  # noqa: E402
import settings  # noqa: E402
import spoolman as sm  # noqa: E402
from test_edges_service import FakeConn, FakeSm, ace_view, attach, bare_service, base_view, raw_spool  # noqa: E402


def slot(**raw):
    return ace._to_slot({"index": 0, "status": 5, "type": "PLA", "color": [255, 0, 0], **raw}, 0, 0, 0)


def reported():
    """A printer whose box report has come (before it, the slots are a placeholder)."""
    return FakeConn(view=base_view(boxes_reported=True))


def hub_slot(index=0, **raw):
    """A Kobra X head hub slot (box_id -1)."""
    return ace._to_slot({"index": index, "status": 5, "type": "PLA", "color": [255, 0, 0], **raw}, index, -1, 0)


class SlotTag(unittest.TestCase):
    def test_a_tag_read_by_rfid_is_its_sku(self):
        self.assertEqual(slot(sku=" KC-0042 ", edit_status=0)["tag"], "KC-0042")

    def test_a_slot_set_by_hand_or_unknown_has_no_tag(self):
        self.assertEqual(slot(sku="KC-0042", edit_status=1)["tag"], "")
        self.assertEqual(slot(sku="KC-0042", edit_status=2)["tag"], "")

    def test_kobra_x_hub_slot_keeps_sku_with_edit_status_1_or_2(self):
        for status in (0, 1, 2):
            s = ace._to_slot({"index": 0, "status": 5, "type": "PLA+", "color": [232, 61, 137],
                              "sku": "1", "edit_status": status}, 0, -1, 0)
            self.assertEqual(s["tag"], "1")

    def test_no_sku_no_tag_and_a_report_without_edit_status_keeps_the_sku(self):
        self.assertEqual(slot(sku="", edit_status=0)["tag"], "")
        self.assertEqual(slot()["tag"], "")
        self.assertEqual(slot(sku="AHPLBK-101")["tag"], "AHPLBK-101")

    def test_edit_status_as_the_printer_may_spell_it(self):
        self.assertEqual(slot(sku="KC-1", edit_status="0")["tag"], "KC-1")
        self.assertEqual(slot(sku="KC-1", edit_status=0.0)["tag"], "KC-1")
        self.assertEqual(slot(sku="KC-1", edit_status=False)["tag"], "")
        self.assertEqual(slot(sku="KC-1", edit_status="1")["tag"], "")
        self.assertEqual(slot(sku="KC-1", edit_status="x")["tag"], "")

    def test_a_new_tag_is_a_slot_change(self):
        self.assertTrue(sm.slot_changed(slot(sku="A", edit_status=0), slot(sku="B", edit_status=0)))


class SpoolForTag(unittest.TestCase):
    def view(self, sid, tag=None, archived=False):
        extra = {} if tag is None else {"kobra_tag": json.dumps(tag), "other": json.dumps("x")}
        return sm.spool_view({**raw_spool(sid), "extra": extra, "archived": archived})

    def test_extras_are_decoded_in_the_view(self):
        self.assertEqual(self.view(1, "KC-1")["extra"], {"kobra_tag": "KC-1", "other": "x"})
        self.assertEqual(self.view(2)["extra"], {})

    def test_one_spool_with_the_tag_case_and_spacing_ignored(self):
        spools = [self.view(1, "KC-1"), self.view(2, "kc-2 ")]
        self.assertEqual(sm.spool_for_tag(spools, "kobra_tag", "KC-2")["id"], 2)

    def test_an_empty_spool_never_holds_the_tag(self):
        empty = {**self.view(1, "AHPLBK-101"), "remaining": 0}
        self.assertEqual(sm.spool_for_tag([empty, self.view(2, "AHPLBK-101")], "kobra_tag", "AHPLBK-101")["id"], 2)
        self.assertIsNone(sm.spool_for_tag([empty], "kobra_tag", "AHPLBK-101"))

    def test_none_several_archived_or_no_field(self):
        spools = [self.view(1, "AHPLBK-101"), self.view(2, "AHPLBK-101"), self.view(3, "KC-3", archived=True)]
        self.assertIsNone(sm.spool_for_tag(spools, "kobra_tag", "AHPLBK-101"))   # a factory SKU on two spools
        self.assertIsNone(sm.spool_for_tag(spools, "kobra_tag", "KC-3"))
        self.assertIsNone(sm.spool_for_tag(spools, "kobra_tag", "KC-9"))
        self.assertIsNone(sm.spool_for_tag(spools, "", "KC-3"))
        self.assertIsNone(sm.spool_for_tag(spools, "kobra_tag", ""))


class TagFieldSetting(unittest.TestCase):
    def test_off_by_default_and_only_a_spoolman_key_is_kept(self):
        self.assertEqual(settings.DEFAULTS["spoolman_tag_field"], "")
        self.assertEqual(settings._clean("spoolman_tag_field", " Kobra_Tag "), "kobra_tag")
        self.assertEqual(settings._clean("spoolman_tag_field", ""), "")
        self.assertIsNone(settings._clean("spoolman_tag_field", "nfc id"))
        self.assertIsNone(settings._clean("spoolman_tag_field", "x" * 65))

    def test_the_preset_field_is_never_the_tag_field(self):
        """Remember would overwrite the spool's OrcaSlicer preset name."""
        self.assertIsNone(settings._clean("spoolman_tag_field", sm.PRESET_FIELD))
        self.assertIsNone(settings._clean("spoolman_tag_field", sm.PRESET_FIELD.upper()))


class Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class RememberTag(unittest.TestCase):
    def client(self, fields, extra):
        calls = []

        def answer(req, timeout):
            body = json.loads(req.data) if req.data else None
            calls.append((req.get_method(), req.full_url.split("/api", 1)[1], body))
            if req.get_method() == "GET" and req.full_url.endswith("/field/spool"):
                return Resp(json.dumps(fields).encode())
            if req.get_method() == "GET":
                return Resp(json.dumps({"id": 7, "extra": extra}).encode())
            return Resp(b"{}")
        return sm.Spoolman("http://box:7912", opener=SimpleNamespace(open=answer)), calls

    def test_a_missing_field_is_registered_and_other_extras_are_kept(self):
        client, calls = self.client([{"key": "orca_filament_preset"}], {"orca_filament_preset": '"My PLA"'})
        client.remember_tag(7, "kobra_tag", "KC-0042")
        self.assertEqual(calls, [
            ("GET", "/v1/field/spool", None),
            ("POST", "/v1/field/spool/kobra_tag", {"name": "Kobra Control tag", "field_type": "text"}),
            ("GET", "/v1/spool/7", None),
            ("PATCH", "/v1/spool/7", {"extra": {"orca_filament_preset": '"My PLA"', "kobra_tag": '"KC-0042"'}})])

    def test_a_refused_write_raises_and_a_retry_finishes_it(self):
        registered, calls, patches = [], [], []

        def answer(req, timeout):
            method, path = req.get_method(), req.full_url.split("/api", 1)[1]
            calls.append((method, path))
            if method == "GET" and path == "/v1/field/spool":
                return Resp(json.dumps([{"key": k} for k in registered]).encode())
            if method == "POST":
                registered.append("kobra_tag")
                return Resp(b"[]")
            if method == "PATCH":
                patches.append(path)
            if len(patches) == 1 and method == "PATCH":
                raise urllib.error.HTTPError(req.full_url, 500, "boom", {}, None)
            return Resp(json.dumps({"id": 7, "extra": {}}).encode())
        client = sm.Spoolman("http://box:7912", opener=SimpleNamespace(open=answer))
        with self.assertRaises(sm.SpoolmanError) as e:
            client.remember_tag(7, "kobra_tag", "KC-0042")
        self.assertEqual(e.exception.kind, "rejected")
        self.assertEqual(registered, ["kobra_tag"])   # the field stays registered: half done
        calls.clear()
        client.remember_tag(7, "kobra_tag", "KC-0042")   # the retry writes the tag and registers nothing again
        self.assertEqual([c[0] for c in calls], ["GET", "GET", "PATCH"])

    def test_a_field_of_another_type_is_refused_before_any_write(self):
        client, calls = self.client([{"key": "kobra_tag", "field_type": "integer"}], {})
        with self.assertRaises(sm.SpoolmanError) as e:
            client.remember_tag(7, "kobra_tag", "KC-0042")
        self.assertEqual(e.exception.kind, "field_type")
        self.assertIn("kobra_tag", str(e.exception))
        self.assertIn("Text", sm.user_reason(e.exception))
        self.assertEqual([c[0] for c in calls], ["GET"])

    def test_a_registered_field_is_not_registered_again(self):
        client, calls = self.client([{"key": "kobra_tag"}], None)
        client.remember_tag(7, "kobra_tag", "KC-0042")
        self.assertEqual([c[0] for c in calls], ["GET", "GET", "PATCH"])
        self.assertEqual(calls[-1][2], {"extra": {"kobra_tag": '"KC-0042"'}})


class FollowByTag(unittest.TestCase):
    """spoolman_auto with a tag field: a slot's tag beats the colour match."""

    def setUp(self):
        self.svc, self.published, _ = bare_service(self)
        self.conn = FakeConn(view=ace_view())
        self.target = attach(self.svc, self.conn, spoolman_url="http://sm.invalid", spoolman_tag_field="kobra_tag")
        self.slot = {"global_index": 0, "status": 5, "type": "PLA", "color": [255, 0, 0], "tag": "KC-0042"}
        self.svc._changed_slots = lambda conn: ({0: self.slot}, [0], {0})
        self.other = FakeConn(host="10.0.0.99", view=ace_view())
        self.svc.connections[self.other.host] = self.other
        # steady state: the connect-time tag sync (#189) is done for both (its own tests start from a fresh service)
        self.svc._tag_sync_at = {self.conn.host: math.inf, self.other.host: math.inf}

    def follow(self):
        self.svc._follow_one(self.svc.generation, self.other, self.target, False)

    def test_the_tagged_spool_wins_over_a_closer_colour(self):
        FakeSm.spools_data = [raw_spool(1), {**raw_spool(2, colour="00FF00", name="Green"), "extra": {"kobra_tag": '"KC-0042"'}}]
        self.follow()
        self.assertEqual(FakeSm.calls, [(2, "Anycubic Kobra X S1")])
        self.assertIn("Anycubic Kobra X: S1 now uses the Spoolman spool V Green",
                      [m["text"] for m in self.published if m.get("type") == "notice"])

    def test_a_hand_link_stays_while_the_tag_is_the_same(self):
        """Review #169: a colour or status re-read must not flip a deliberate link back to the tagged spool."""
        FakeSm.spools_data = [{**raw_spool(1, location="Anycubic Kobra X S1", colour="0000FF"), "extra": {}},
                              {**raw_spool(2), "extra": {"kobra_tag": '"KC-0042"'}}]
        self.svc._changed_slots = lambda conn: ({0: self.slot}, [0], set())   # changed, but not its tag
        self.follow()
        self.assertEqual(FakeSm.calls, [])

    def test_a_spool_taken_from_another_printer_says_where_from(self):
        FakeSm.spools_data = [{**raw_spool(2, name="Green", location="Desk S3"), "extra": {"kobra_tag": '"KC-0042"'}}]
        self.follow()
        self.assertEqual(FakeSm.calls, [(2, "Anycubic Kobra X S1")])
        self.assertIn("Anycubic Kobra X: S1 now uses the Spoolman spool V Green (moved from Desk S3)",
                      [m["text"] for m in self.published if m.get("type") == "notice"])

    def test_selected_printer_keeps_a_hand_link_then_follows_a_new_tag(self):
        FakeSm.spools_data = [{**raw_spool(1, location="Anycubic Kobra X S1", colour="0000FF"), "extra": {}},
                              {**raw_spool(2), "extra": {"kobra_tag": '"KC-0042"'}}]
        self.svc._changed_slots = lambda conn: ({0: self.slot}, [0], set())   # a colour or status re-read
        self.svc._follow_one(self.svc.generation, self.conn, self.target, True)
        self.assertEqual(FakeSm.calls, [])
        self.svc._changed_slots = lambda conn: ({0: self.slot}, [0], {0})      # the tag is read anew
        self.svc._follow_one(self.svc.generation, self.conn, self.target, True)
        self.assertEqual(self.svc.bindings, {0: 2})
        self.assertEqual(FakeSm.calls[0], (2, "Anycubic Kobra X S1"))

    def test_already_linked_to_the_tagged_spool_writes_nothing(self):
        FakeSm.spools_data = [{**raw_spool(2, location="Anycubic Kobra X S1"), "extra": {"kobra_tag": '"KC-0042"'}}]
        self.follow()
        self.assertEqual(FakeSm.calls, [])

    def test_an_unknown_tag_or_no_field_falls_back_to_colour(self):
        FakeSm.spools_data = [raw_spool(1), {**raw_spool(2, colour="00FF00"), "extra": {"kobra_tag": '"OTHER"'}}]
        self.follow()
        self.assertEqual(FakeSm.calls, [(1, "Anycubic Kobra X S1")])
        FakeSm.calls[:] = []
        self.target.spoolman_tag_field = ""
        FakeSm.spools_data = [raw_spool(1), {**raw_spool(2, colour="00FF00"), "extra": {"kobra_tag": '"KC-0042"'}}]
        self.follow()
        self.assertEqual(FakeSm.calls, [(1, "Anycubic Kobra X S1")])

    def test_initial_connect_syncs_matching_tag_without_colour_fallback(self):
        svc, _, _ = bare_service(self)
        conn = reported()
        attach(svc, conn, spoolman_url="http://sm.invalid", spoolman_tag_field="kobra_tag")
        target = svc.target
        FakeSm.spools_data = [raw_spool(1, colour="0000FF"),
                              {**raw_spool(2, colour="00FF00"), "extra": {"kobra_tag": '"KC-0042"'}}]
        s0 = slot(sku="KC-0042", edit_status=0, color=[0, 0, 255])
        s1 = ace._to_slot({"index": 1, "status": 5, "type": "PLA", "color": [0, 0, 255],
                           "sku": "UNKNOWN", "edit_status": 0}, 1, 0, 1)
        svc._data = lambda c: {"slots": [s0, s1]}
        svc._follow_one(svc.generation, conn, target, True)
        self.assertEqual(FakeSm.calls, [(2, "Anycubic Kobra X S1")])

    def initial(self, spools, slots, selected=True, fail=None):
        svc, self.published, _ = bare_service(self)
        FakeSm.fail = fail
        conn = reported()
        attach(svc, conn, spoolman_url="http://sm.invalid", spoolman_tag_field="kobra_tag")
        FakeSm.spools_data = spools
        svc._data = lambda c: {"slots": slots}
        svc._follow_one(svc.generation, conn, svc.target, selected)
        return svc, conn

    def test_initial_connect_is_tried_again_after_spoolman_failed(self):
        svc, conn = self.initial([{**raw_spool(2), "extra": {"kobra_tag": '"1"'}}], [slot(sku="1", edit_status=0)],
                                 selected=False, fail="spools")
        self.assertEqual(FakeSm.calls, [])
        FakeSm.fail = None
        svc._follow_one(svc.generation, conn, svc.target, False)   # not every second while Spoolman is down
        self.assertEqual(FakeSm.calls, [])
        later = time.monotonic() + service.TAG_SYNC_RETRY + 1
        with mock.patch.object(service.time, "monotonic", return_value=later):
            svc._follow_one(svc.generation, conn, svc.target, False)
        self.assertEqual(FakeSm.calls, [(2, "Anycubic Kobra X S1")])

    def test_an_unexpected_error_waits_for_the_retry_too(self):
        """Not every second: any failure, not only Spoolman's, puts the connect sync off for a minute."""
        svc, published, _ = bare_service(self)
        conn = reported()
        attach(svc, conn, spoolman_url="http://sm.invalid", spoolman_tag_field="kobra_tag")
        svc._data = lambda c: {"slots": [slot(sku="1", edit_status=0)]}
        svc.job_options = mock.Mock(side_effect=RuntimeError("boom"))
        with self.assertRaises(RuntimeError):
            svc._follow_one(svc.generation, conn, svc.target, False)
        self.assertGreater(svc._tag_sync_at[conn.host], time.monotonic())

    def test_a_slot_whose_colour_changed_is_still_synced_on_connect(self):
        """A retry tick where the slot also changed (same tag): its tag still links it, once."""
        svc, conn = self.initial([{**raw_spool(2), "extra": {"kobra_tag": '"1"'}}], [slot(sku="1", edit_status=0)],
                                 fail="spools")
        FakeSm.fail = None
        svc._data = lambda c: {"slots": [slot(sku="1", edit_status=0, color=[250, 0, 0])]}
        later = time.monotonic() + service.TAG_SYNC_RETRY + 1
        with mock.patch.object(service.time, "monotonic", return_value=later):
            svc._follow_one(svc.generation, conn, svc.target, True)
        self.assertEqual(FakeSm.calls, [(2, "Anycubic Kobra X S1")])

    def test_a_failed_connect_sync_alone_posts_no_notice(self):
        self.initial([{**raw_spool(2), "extra": {"kobra_tag": '"1"'}}], [slot(sku="1", edit_status=0)],
                     selected=False, fail="spools")
        self.assertFalse([m for m in self.published if m.get("type") == "notice"])

    def test_initial_connect_runs_once_not_again_after_a_printer_switch(self):
        """A hand link made after the connect sync stays when the printer state is reset (switch, relocation)."""
        svc, conn = self.initial([{**raw_spool(2), "extra": {"kobra_tag": '"1"'}}], [slot(sku="1", edit_status=0)])
        self.assertEqual(FakeSm.calls, [(2, "Anycubic Kobra X S1")])
        FakeSm.calls[:] = []
        FakeSm.spools_data = [{**raw_spool(2), "extra": {"kobra_tag": '"1"'}},
                              {**raw_spool(3, location="Anycubic Kobra X S1", colour="0000FF"), "extra": {"kobra_tag": '"9"'}}]
        with svc.lock:
            svc._reset_printer_state()
        svc._follow_one(svc.generation, conn, svc.target, True)
        self.assertEqual(FakeSm.calls, [])

    def test_initial_connect_leaves_a_tag_shared_by_two_loaded_slots_alone(self):
        """Two slots reading one tag name no slot: linking both would bounce the spool between them every launch."""
        self.initial([{**raw_spool(2), "extra": {"kobra_tag": '"1"'}}],
                     [slot(sku="1", edit_status=0), ace._to_slot({"index": 1, "status": 5, "type": "PLA", "color": [255, 0, 0], "sku": "1", "edit_status": 0}, 1, 0, 1)])
        self.assertEqual(FakeSm.calls, [])

    def test_initial_connect_keeps_a_hand_link_to_an_untagged_spool_that_still_matches(self):
        """The tradeoff in #189: a slot linked by hand to an untagged spool of its colour is not snapped back."""
        self.initial([{**raw_spool(1, location="Anycubic Kobra X S1"), "extra": {}},
                      {**raw_spool(2, colour="00FF00"), "extra": {"kobra_tag": '"1"'}}],
                     [slot(sku="1", edit_status=0)])
        self.assertEqual(FakeSm.calls, [])

    def test_initial_connect_replaces_a_link_to_a_spool_with_another_tag(self):
        """A spool swapped while OrcaSlicer was closed: the old spool's own tag says it is not this one."""
        self.initial([{**raw_spool(1, location="Anycubic Kobra X S1"), "extra": {"kobra_tag": '"2"'}},
                      {**raw_spool(2, colour="00FF00"), "extra": {"kobra_tag": '"1"'}}],
                     [slot(sku="1", edit_status=0)])
        self.assertEqual(FakeSm.calls, [(2, "Anycubic Kobra X S1"), (1, "")])

    def test_initial_connect_replaces_a_link_whose_colour_no_longer_matches(self):
        self.initial([{**raw_spool(1, location="Anycubic Kobra X S1", colour="0000FF"), "extra": {}},
                      {**raw_spool(2, colour="00FF00"), "extra": {"kobra_tag": '"1"'}}],
                     [slot(sku="1", edit_status=0)])
        self.assertEqual(FakeSm.calls, [(2, "Anycubic Kobra X S1"), (1, "")])

    def test_initial_connect_never_links_a_kobra_x_hub_slot(self):
        """The hub keeps an unloaded slot's sku, so on connect its tag may belong to a spool loaded before (#198)."""
        self.initial([{**raw_spool(2), "extra": {"kobra_tag": '"1"'}}], [hub_slot(0, sku="1", edit_status=1)])
        self.assertEqual(FakeSm.calls, [])

    def test_initial_connect_without_a_tag_field_writes_nothing(self):
        svc, _, _ = bare_service(self)
        conn = reported()
        attach(svc, conn, spoolman_url="http://sm.invalid", spoolman_tag_field="")
        FakeSm.spools_data = [raw_spool(1)]
        svc._data = lambda c: {"slots": [slot(sku="1", edit_status=0)]}
        svc._follow_one(svc.generation, conn, svc.target, True)
        self.assertEqual(FakeSm.calls, [])


class ChangedTags(unittest.TestCase):
    def test_only_a_slot_whose_tag_changed_is_a_new_tag(self):
        svc, _, _ = bare_service(self)
        conn = reported()
        views = iter([[slot(sku="A", edit_status=0)], [slot(sku="A", edit_status=0, color=[0, 0, 255])],
                      [slot(sku="B", edit_status=0)]])
        svc._data = lambda c: {"slots": next(views)}
        self.assertEqual(svc._changed_slots(conn)[1:], ([], set()))   # the first sample changes nothing
        self.assertEqual(svc._changed_slots(conn)[1:], ([0], set()))  # colour changed, same tag
        self.assertEqual(svc._changed_slots(conn)[1:], ([0], {0}))    # a new tag

    def hub_samples(self, *samples):
        svc, _, _ = bare_service(self)
        conn = reported()
        views = iter([[hub_slot(sku=sku, status=status, edit_status=1 if status == 5 else 2)] for sku, status in samples])
        svc._data = lambda c: {"slots": next(views)}
        return [svc._changed_slots(conn)[1:] for _ in samples]

    def test_a_hub_slot_reloaded_with_its_cached_sku_is_not_a_new_tag(self):
        """#198: the hub keeps an unloaded slot's sku, so an untagged spool loaded there still reports it."""
        self.assertEqual(self.hub_samples(("1", 4), ("1", 5))[1], ([0], set()))
        self.assertEqual(self.hub_samples(("1", 5), ("1", 4), ("1", 5))[2], ([0], set()))

    def test_a_hub_slot_tapped_while_unloaded_then_loaded_is_a_new_tag(self):
        """Kobra X (#188): unload, tap another tag (sku changes while unloaded), load: a new tag."""
        self.assertEqual(self.hub_samples(("1", 5), ("1", 4), ("2", 4), ("2", 5))[3], ([0], {0}))
        self.assertEqual(self.hub_samples(("1", 4), ("2", 5))[1], ([0], {0}))

    def test_a_hub_tag_once_loaded_is_the_new_reference(self):
        """After 2 was loaded, unloading and reloading with 2 still cached is not new; tapping 1 again is."""
        out = self.hub_samples(("1", 5), ("2", 5), ("2", 4), ("2", 5), ("1", 4), ("1", 5))
        self.assertEqual([out[1], out[3], out[5]], [([0], {0}), ([0], set()), ([0], {0})])

    def test_a_hub_tag_seen_while_unloaded_but_never_loaded_is_no_reference(self):
        """Tapped 2 then 1 again while unloaded: loading 1 is the slot's old tag, not a new read."""
        self.assertEqual(self.hub_samples(("1", 5), ("1", 4), ("2", 4), ("1", 4), ("1", 5))[4], ([0], set()))

    def test_an_ace_slot_coming_back_with_the_same_tag_is_not_a_new_tag(self):
        """ACE Pro (box_id >= 0) keeps #169's rule: only a changed tag is new, so a hand link survives a status flap."""
        svc, _, _ = bare_service(self)
        conn = reported()
        views = iter([[slot(sku="1", status=4)], [slot(sku="1", status=5)]])
        svc._data = lambda c: {"slots": next(views)}
        svc._changed_slots(conn)
        self.assertEqual(svc._changed_slots(conn)[1:], ([0], set()))


class BeforeTheBoxReport(unittest.TestCase):
    def test_no_sample_is_kept_before_the_first_box_report(self):
        """The placeholder slots shown before the box report would make every real slot look newly loaded."""
        svc, _, _ = bare_service(self)
        conn = FakeConn(view=base_view(boxes_reported=False))
        svc._data = lambda c: {"slots": [slot(status=5)]}
        self.assertEqual(svc._changed_slots(conn), (None, [], set()))
        self.assertNotIn(conn.host, svc._last_slots)


class RememberCommand(unittest.TestCase):
    def setUp(self):
        self.svc, _, _ = bare_service(self)
        self.written = []
        FakeSm.remember_tag = lambda smc, sid, field, tag, before_write=None: self.written.append((sid, field, tag))
        self.addCleanup(delattr, FakeSm, "remember_tag")
        self.svc.spools = [sm.spool_view(raw_spool(7))]

    def link(self):
        attach(self.svc, FakeConn(), spoolman_url="http://sm.invalid", spoolman_tag_field="kobra_tag")
        FakeSm.spools_data = [raw_spool(7)]
        self.svc._view = lambda: {"slots": [{"global_index": 2, "tag": "KC-0042"}]}
        return self.svc.cmd_bind(2, 7)["link_token"]

    def test_writes_the_tag_and_the_list_knows_it(self):
        token = self.link()
        self.svc.cmd_remember_tag(7, "  KC-0042 ", slot=2, link_token=token)
        self.assertEqual(self.written, [(7, "kobra_tag", "KC-0042")])
        self.assertEqual(self.svc.spools[0]["extra"], {"kobra_tag": "KC-0042"})

    def remember_during_read(self, change, expected_writes=()):
        token = self.link()
        client, writes = sm.Spoolman("http://sm.invalid"), []

        def request(method, path, *args, **kwargs):
            if method != "GET":
                writes.append((method, path))
                return {}
            row = {**FakeSm.spools_data[0], "extra": {"note": '"Keep me"'}}
            if path == "/v1/spool":
                return [row]
            if path == "/v1/field/spool":
                if change == "registration":
                    self.svc.bindings.clear()
                    return []
                return [{"key": "kobra_tag", "field_type": "text"}]
            self.assertEqual(path, "/v1/spool/7")
            if change == "tag":
                row["extra"]["kobra_tag"] = '"someone else"'
            if change == "invalid":
                row["extra"]["kobra_tag"] = 42
            if change == "empty":
                row["extra"]["kobra_tag"] = '""'
            if change == "location":
                row["location"] = "Shelf"
            if change == "archived":
                row["archived"] = True
            if change == "missing":
                del row["id"]
            if change == "server":
                self.svc.target.own_spoolman_url = "http://other.invalid"
            if change == "field":
                self.svc.target.spoolman_tag_field = "replacement"
            if change == "slot":
                self.svc._view = lambda: {"slots": [{"global_index": 2, "tag": "another tag"}]}
            if change == "link":
                self.svc._last_links.pop(2)
            return row

        client.call = request
        with mock.patch.object(self.svc, "_spoolman", return_value=client):
            if expected_writes:
                self.svc.cmd_remember_tag(7, "KC-0042", slot=2, link_token=token)
            else:
                with self.assertRaises(ValueError):
                    self.svc.cmd_remember_tag(7, "KC-0042", slot=2, link_token=token)
        self.assertEqual(writes, list(expected_writes))

    def test_changes_during_the_field_or_spool_read_expire_the_offer(self):
        for change in ("registration", "tag", "invalid", "archived", "location", "missing", "server", "field", "slot", "link"):
            with self.subTest(change=change):
                self.remember_during_read(change)

    def test_still_linked_empty_field_accepts_one_write(self):
        for change in ("empty", "absent"):
            with self.subTest(change=change):
                self.remember_during_read(change, [("PATCH", "/v1/spool/7")])

    def test_a_different_tag_binding_or_field_expires_the_offer(self):
        token = self.link()
        with self.assertRaises(ValueError):
            self.svc.cmd_remember_tag(7, "KC-0043", slot=2, link_token=token)
        with self.assertRaises(ValueError):
            self.svc.cmd_remember_tag(7, "KC-0042")
        FakeSm.spools_data[0]["location"] = ""
        with self.assertRaises(ValueError):
            self.svc.cmd_remember_tag(7, "KC-0042", slot=2, link_token=token)
        FakeSm.spools_data[0]["location"] = "Anycubic Kobra X S3"
        self.svc.target.spoolman_tag_field = "another_field"
        with self.assertRaises(ValueError):
            self.svc.cmd_remember_tag(7, "KC-0042", slot=2, link_token=token)
        self.assertEqual(self.written, [])

    def test_refused_without_a_field_a_tag_or_a_spool(self):
        attach(self.svc, FakeConn(), spoolman_url="http://sm.invalid")
        with self.assertRaises(ValueError):
            self.svc.cmd_remember_tag(7, "KC-0042")
        attach(self.svc, FakeConn(), spoolman_url="http://sm.invalid", spoolman_tag_field="kobra_tag")
        for sid, tag in ((7, ""), (7, None), (7, "x" * 65), (0, "KC"), (True, "KC")):
            with self.assertRaises(ValueError):
                self.svc.cmd_remember_tag(sid, tag)
        self.assertEqual(self.written, [])


if __name__ == "__main__":
    unittest.main()
