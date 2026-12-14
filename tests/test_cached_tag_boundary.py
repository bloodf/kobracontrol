"""Cached/manual head SKUs must not become new physical RFID evidence (fake clients only)."""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, 'src', 'kobracontrol'), os.path.join(ROOT, 'tests')]
import ace
import spoolman as sm
from test_edges_service import FakeConn, FakeSm, attach, bare_service, base_view, raw_spool


def hub(index=0, status=5, edit_status=1, sku='old', **kw):
    return ace._to_slot(dict(index=index, status=status, edit_status=edit_status, sku=sku,
                            type='PLA', color=[255, 0, 0], **kw), index, -1, 0)


class CachedTagBoundary(unittest.TestCase):
    def setup_service(self, slots, spools):
        svc, _, _ = bare_service(self)
        conn = FakeConn(view=base_view(boxes_reported=True))
        target = attach(svc, conn, spoolman_url='http://sm.invalid', spoolman_tag_field='kobra_tag')
        FakeSm.spools_data = spools
        svc._data = lambda c: {'slots': slots}
        return svc, conn, target

    def test_hub_states_1_and_2_keep_the_tag_ace_states_do_not(self):
        """Kobra X reports tapped tags with edit_status 1/2 (#155, #188); whether one is new is _changed_slots' call."""
        for state in (1, 2, '1', '2'):
            self.assertEqual(hub(edit_status=state)['tag'], 'old')
            self.assertEqual(ace._to_slot(dict(index=0, status=5, edit_status=state, sku='old'), 0, 0, 0)['tag'], '')

    def test_first_report_and_repeat_do_not_relocate_tagged_spool(self):
        spool = dict(raw_spool(1, colour='00FF00'), extra={'kobra_tag': '"old"'})
        svc, conn, target = self.setup_service([hub()], [spool])
        for _ in range(2):
            svc._follow_one(svc.generation, conn, target, True)
        self.assertEqual(FakeSm.calls, [])
        self.assertEqual(svc.bindings, {})

    def test_untagged_swap_does_not_replace_manual_colour_link_with_cached_spool(self):
        spools = [dict(raw_spool(1, colour='00FF00'), extra={'kobra_tag': '"old"'}),
                  raw_spool(2, location='Anycubic Kobra X S1')]
        slots = [hub(status=4, edit_status=2)]
        svc, conn, target = self.setup_service(slots, spools)
        svc._follow_one(svc.generation, conn, target, True)
        slots[:] = [hub(status=5)]
        svc._follow_one(svc.generation, conn, target, True)
        self.assertEqual(FakeSm.calls, [])
        self.assertEqual(FakeSm.spools_data[1]['location'], 'Anycubic Kobra X S1')

    def test_untagged_swap_of_another_colour_drops_the_cached_spools_link(self):
        """KBR-011: a red spool loaded without a tap after a linked green one still reports the green one's tag; the
        colour rules see the slot no longer matches it and link the red spool instead."""
        def slot(status=5, edit_status=1, color=(255, 0, 0)):
            return ace._to_slot(dict(index=0, status=status, edit_status=edit_status, sku='old', type='PLA',
                                     color=list(color)), 0, -1, 0)
        green = dict(raw_spool(1, colour='00FF00', location='Anycubic Kobra X S1'), extra={'kobra_tag': '"old"'})
        slots = [slot(color=(0, 255, 0))]
        svc, conn, target = self.setup_service(slots, [green, raw_spool(2)])
        svc._follow_one(svc.generation, conn, target, True)
        slots[:] = [slot(status=4, edit_status=2, color=(0, 255, 0))]
        svc._follow_one(svc.generation, conn, target, True)
        slots[:] = [slot()]   # red, untagged: the hub's cached sku 'old'
        svc._follow_one(svc.generation, conn, target, True)
        self.assertEqual(svc.bindings, {0: 2})

    def test_two_loaded_cached_skus_do_not_bounce_one_spool_on_reload(self):
        spool = dict(raw_spool(1, colour='00FF00'), extra={'kobra_tag': '"old"'})
        slots = [hub(0, status=4), hub(1, status=4)]
        svc, conn, target = self.setup_service(slots, [spool])
        svc._follow_one(svc.generation, conn, target, True)
        slots[:] = [hub(0), hub(1)]
        svc._follow_one(svc.generation, conn, target, True)
        self.assertEqual(FakeSm.calls, [])

    def test_two_changed_normalized_tags_do_not_move_or_guess(self):
        for second_is_hub in (True, False):
            with self.subTest(second_is_hub=second_is_hub):
                spools = [dict(raw_spool(1, colour='00FF00'), extra={'kobra_tag': '"new tag"'}),
                          raw_spool(2)]
                def second(sku):
                    return hub(1, sku=sku) if second_is_hub else ace._to_slot(
                        dict(index=1, status=5, sku=sku, edit_status=0, type='PLA', color=[255, 0, 0]), 1, 0, 1)
                slots = [hub(0, sku='prior A'), second('prior B')]
                svc, conn, target = self.setup_service(slots, spools)
                svc._follow_one(svc.generation, conn, target, True)
                slots[:] = [hub(0, sku='NEW  TAG'), second('new tag')]
                svc._follow_one(svc.generation, conn, target, True)
                self.assertEqual(FakeSm.calls, [])
                # A truncated next snapshot must not replay a rejected change.
                slots[:] = slots[:1]
                svc._follow_one(svc.generation, conn, target, True)
                self.assertEqual(FakeSm.calls, [])
                slots[:] = [second(' new   TAG ')]
                svc._follow_one(svc.generation, conn, target, True)
                self.assertEqual(FakeSm.calls, [])

    def test_shared_factory_sku_naming_no_spool_still_colour_links(self):
        """Two ACE Pro slots loaded with the same Anycubic product report one factory SKU; it names no spool, so
        each slot still gets its own colour match, as before the quarantine."""
        def slot(i, sku):
            return ace._to_slot(dict(index=i, status=5, sku=sku, edit_status=0, type='PLA', color=[255, 0, 0]), i, 0, i)
        slots = [dict(slot(0, ''), status=4), dict(slot(1, ''), status=4)]
        svc, conn, target = self.setup_service(slots, [raw_spool(1), raw_spool(2)])
        svc._follow_one(svc.generation, conn, target, True)
        slots[:] = [slot(0, 'PLA-RED-1KG'), slot(1, 'PLA-RED-1KG')]
        svc._follow_one(svc.generation, conn, target, True)
        self.assertEqual(sorted(FakeSm.calls), [(1, 'Anycubic Kobra X S1'), (2, 'Anycubic Kobra X S2')])

    def test_quarantine_is_bounded_per_printer(self):
        svc, conn, target = self.setup_service([], [])
        slots = []
        svc._data = lambda c: {'slots': slots}
        for n in range(200):
            slots[:] = [hub(0, sku='t%d' % n), hub(1, sku='t%d' % n)]
            svc._follow_one(svc.generation, conn, target, True)
        self.assertLessEqual(len(svc._ambiguous_tags[conn.host]), 64)
        self.assertIn('t199', svc._ambiguous_tags[conn.host])

    def test_quarantine_does_not_cross_hosts_or_service_sessions(self):
        spool = dict(raw_spool(1, colour='00FF00'), extra={'kobra_tag': '"new"'})
        slots = [hub(0, sku='old'), hub(1, sku='old')]
        svc, conn, target = self.setup_service(slots, [spool])
        svc._follow_one(svc.generation, conn, target, True)
        self.assertIn('old', svc._ambiguous_tags[conn.host])
        other = FakeConn(host='127.0.0.2', view=base_view(boxes_reported=True))
        svc._changed_slots(other)
        self.assertNotIn(other.host, svc._ambiguous_tags)
        fresh, _, _ = self.setup_service([hub(sku='old')], [spool])
        self.assertEqual(fresh._ambiguous_tags, {})

    def test_repeated_same_slot_is_one_identity(self):
        spool = dict(raw_spool(1), extra={'kobra_tag': '"new"'})
        slots = [hub(sku='previous')]
        svc, conn, target = self.setup_service(slots, [spool])
        svc._follow_one(svc.generation, conn, target, True)
        slots[:] = [hub(sku='new'), hub(sku='new')]
        svc._follow_one(svc.generation, conn, target, True)
        self.assertEqual(FakeSm.calls, [(1, 'Anycubic Kobra X S1')])

    def test_true_new_rfid_still_links_same_as_ordinary_ace(self):
        for box in (-1, 0):
            with self.subTest(box=box):
                spool = dict(raw_spool(1, colour='00FF00'), extra={'kobra_tag': '"new"'})
                slots = [ace._to_slot(dict(index=0, status=5, type='PLA', color=[255, 0, 0],
                                           edit_status=0, sku='old'), 0, box, 0)]
                svc, conn, target = self.setup_service(slots, [spool])
                svc._follow_one(svc.generation, conn, target, True)
                slots[:] = [dict(slots[0], tag='new', sku='new')]
                svc._follow_one(svc.generation, conn, target, True)
                self.assertEqual(FakeSm.calls, [(1, 'Anycubic Kobra X S1')])

    def test_a_hub_tap_of_another_tag_links_with_edit_status_1(self):
        """Kobra X (#188): unload, tap a tag with another sku, load. The hub reports edit_status 1, still a real read."""
        spool = dict(raw_spool(1, colour='00FF00'), extra={'kobra_tag': '"new"'})
        slots = [hub(status=4, edit_status=2)]
        svc, conn, target = self.setup_service(slots, [spool])
        svc._follow_one(svc.generation, conn, target, True)
        slots[:] = [hub(status=4, edit_status=2, sku='new')]
        svc._follow_one(svc.generation, conn, target, True)
        slots[:] = [hub(sku='new')]
        svc._follow_one(svc.generation, conn, target, True)
        self.assertEqual(FakeSm.calls, [(1, 'Anycubic Kobra X S1')])

    def test_placeholder_never_becomes_a_filament_observation(self):
        svc, conn, _ = self.setup_service([hub()], [])
        conn.view = lambda: base_view(boxes_reported=False)
        self.assertEqual(svc._changed_slots(conn), (None, [], set()))
        self.assertNotIn(conn.host, svc._last_slots)

    def test_manual_binding_remains_and_is_retained(self):
        svc, conn, target = self.setup_service([hub()], [raw_spool(1)])
        svc.cmd_spools()
        svc.cmd_bind(0, 1)
        self.assertEqual(FakeSm.calls, [(1, 'Anycubic Kobra X S1')])
        FakeSm.calls[:] = []
        slots = [hub(status=4)]
        svc._data = lambda c: {'slots': slots}
        svc._follow_one(svc.generation, conn, target, True)
        slots[:] = [hub(status=5)]
        svc._follow_one(svc.generation, conn, target, True)
        self.assertEqual(FakeSm.calls, [])


    def test_legacy_colour_auto_still_links_a_unique_matching_spool_after_baseline(self):
        slots = [hub(status=4)]
        svc, conn, target = self.setup_service(slots, [raw_spool(1)])
        svc._follow_one(svc.generation, conn, target, True)
        self.assertEqual(FakeSm.calls, [])
        slots[:] = [hub(status=5)]
        svc._follow_one(svc.generation, conn, target, True)
        self.assertEqual(FakeSm.calls, [(1, 'Anycubic Kobra X S1')])


if __name__ == '__main__':
    unittest.main()
