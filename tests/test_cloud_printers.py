"""LAN and Anycubic Cloud printers in one list (Settings > Printers): the account's printers are adopted once, the
cloud printer chosen before 0.28 is migrated into the list, and the setup guide offers LAN mode or Anycubic Cloud.
Fakes only: no printer, no network. Run: python3 -m unittest tests/test_cloud_printers.py -v"""

import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import test_wizard  # noqa: E402  (installs the fake orca module first)
import guide  # noqa: E402
import plugin  # noqa: E402
import settings  # noqa: E402

K2 = {"id": "52074", "name": "Shop K2", "model": "Anycubic Kobra 2 Pro", "online": True, "printing": False}
S1 = {"id": "60001", "name": "", "model": "Anycubic Kobra S1", "online": False, "printing": False}


class Adopt(unittest.TestCase):
    def test_a_lan_user_keeps_the_printer_in_use_and_gets_the_account_printers(self):
        cfg = dict(settings.DEFAULTS, printer_name="Garage")
        changes = settings.adopt_cloud(cfg, [K2, S1], lan_host="192.0.2.5")
        rows = [(p["name"], p["host"], p["cloud"]) for p in changes["printers"]]
        self.assertEqual(rows, [("Garage", "192.0.2.5", ""), ("Shop K2", "", "52074"), ("Anycubic Kobra S1", "", "60001")])
        self.assertEqual(changes["active_printer"], changes["printers"][0]["id"])
        self.assertEqual(changes["cloud_known"], ["52074", "60001"])

    def test_the_cloud_printer_chosen_before_becomes_the_saved_printer_in_use(self):
        cfg = dict(settings.DEFAULTS, printer_name="Garage", host="192.0.2.5", cloud_enabled=True, cloud_printer="52074")
        changes = settings.adopt_cloud(cfg, [K2])
        self.assertEqual([(p["name"], p["host"], p["cloud"]) for p in changes["printers"]], [("Garage", "192.0.2.5", "52074")])
        self.assertEqual(changes["cloud_printer"], "")
        st = settings.Store()
        st.update(dict(cfg, **changes))
        eff = st.effective()   # what the tab drives is the same as before: that cloud printer, under the same name
        self.assertEqual((eff["cloud_printer"], eff["printer_name"], eff["host"]), ("52074", "Garage", "192.0.2.5"))

    def test_a_printer_removed_after_it_was_offered_is_not_added_again(self):
        st = settings.Store()
        st.update(settings.adopt_cloud(st.effective(), [K2]))
        self.assertEqual(settings.adopt_cloud(st.effective(), [K2]), {})
        st.update({"printers": [], "active_printer": ""})
        self.assertEqual(settings.adopt_cloud(st.effective(), [K2]), {})
        added = settings.adopt_cloud(st.effective(), [K2, S1])
        self.assertEqual([p["cloud"] for p in added["printers"]], ["60001"])

    def test_without_a_lan_address_the_printer_in_use_is_left_as_it_is(self):
        """Review high 1: a printer not located yet (no address) must not hand the tab to a cloud printer and drop the
        one printer's name; the account's printers are still saved, for the select."""
        cfg = dict(settings.DEFAULTS, printer_name="Garage")
        changes = settings.adopt_cloud(cfg, [K2])
        self.assertEqual([p["cloud"] for p in changes["printers"]], ["52074"])
        self.assertEqual(changes["active_printer"], "")
        self.assertNotIn("cloud_printer", changes)
        st = settings.Store()
        st.update(dict(printer_name="Garage", **changes))
        self.assertEqual((settings.active(st.effective()), st.effective()["printer_name"]), (None, "Garage"))

    def test_an_old_cloud_choice_without_a_lan_address_is_not_migrated(self):
        """Review high 3: with no LAN address the old choice stays cloud_printer, so turning the cloud off still
        reaches the preset's LAN printer."""
        cfg = dict(settings.DEFAULTS, cloud_enabled=True, cloud_printer="52074")
        self.assertEqual(settings.adopt_cloud(cfg, []), {})
        changes = settings.adopt_cloud(cfg, [K2])
        self.assertEqual((changes["active_printer"], "cloud_printer" in changes), ("", False))

    def test_an_id_the_list_refuses_never_drops_the_saved_printers(self):
        """Review high 2: a 21-digit cloud id made clean_printers refuse the list and the saved printers were wiped."""
        st = settings.Store()
        st.update({"printers": [{"id": "a", "name": "Shop", "host": "192.0.2.5", "cloud": ""}], "active_printer": "a"})
        changes = settings.adopt_cloud(st.effective(), [dict(K2, id="1" * 21), K2])
        self.assertEqual([p["cloud"] for p in changes["printers"]], ["", "52074"])
        self.assertEqual(changes["cloud_known"], ["52074"])
        self.assertEqual(settings.adopt_cloud(st.effective(), [dict(K2, id="1" * 21)]), {})
        self.assertGreaterEqual(settings.MAX_KNOWN, 512)   # review low 5: removed printers of a big account stay removed
        with mock.patch.object(settings, "clean_printers", return_value=None):
            self.assertEqual(settings.adopt_cloud(st.effective(), [S1]), {})

    def test_a_printer_left_out_for_want_of_room_is_offered_again(self):
        """Review low 10: only the ids actually saved count as offered."""
        full = [{"id": "p%d" % i, "name": "P%d" % i, "host": "192.0.2.%d" % i, "cloud": ""} for i in range(settings.MAX_PRINTERS)]
        cfg = dict(settings.DEFAULTS, printers=full, active_printer="p0")
        self.assertEqual(settings.adopt_cloud(cfg, [K2]), {})
        cfg["printers"] = full[:-1]
        changes = settings.adopt_cloud(cfg, [K2, S1])
        self.assertEqual((changes["cloud_known"], changes["printers"][-1]["cloud"]), (["52074"], "52074"))

    def test_nothing_known_and_nothing_found_changes_nothing(self):
        self.assertEqual(settings.adopt_cloud(dict(settings.DEFAULTS), []), {})
        self.assertEqual(settings.invalid({"cloud_known": ["1", "x"]}), [])
        self.assertEqual(settings.Store()._effective({"cloud_known": ["1", "x"]})["cloud_known"], ["1"])


class FakeAccount:
    """The service's cloud commands, as guide.actions calls them."""

    def __init__(self, signed_in=False, token=""):
        self.signed_in, self.token, self.listed = signed_in, token, 0

    def cmd_cloud_state(self):
        return {"enabled": True, "signed_in": self.signed_in, "email": "", "slicer_log": True}

    def cmd_cloud_find(self):
        if not self.token:
            raise RuntimeError("No Anycubic sign-in was found")
        self.signed_in = True
        return {"email": "someone@example.com"}

    def cmd_cloud_sign_in(self, token=""):
        self.signed_in = True
        return {"email": "someone@example.com"}

    def cmd_cloud_printers(self):
        self.listed += 1
        return [K2, S1]


class Guide(unittest.TestCase):
    def setUp(self):
        self.store, self.account, self.saved = settings.Store(), FakeAccount(token="t"), []
        self.actions = guide.actions(self.store, search=lambda: [("192.0.2.10", {})], account=self.account,
                                     on_saved=lambda: self.saved.append(1))

    def test_the_lan_path_leaves_the_cloud_off_and_saves_the_address(self):
        a = self.actions
        self.assertEqual(a["connection_values"]({})["data"]["values"], {"how": "lan"})
        a["save_connection"]({"values": {"how": "lan"}})
        self.assertTrue(a["sign_in"]({"values": {"token": ""}})["ok"])   # nothing to sign in to
        self.assertFalse(self.store.effective()["cloud_enabled"])
        self.assertEqual([i["id"] for i in a["find_printers"]({})["data"]["items"]], ["192.0.2.10"])
        self.assertEqual(self.account.listed, 0)
        self.assertTrue(a["use_printer"]({"item": {"id": "192.0.2.10"}})["ok"])
        self.assertEqual((self.store.effective()["host"], self.store.effective()["printers"]), ("192.0.2.10", []))

    def test_lan_chosen_skips_the_sign_in_with_the_cloud_already_on(self):
        """KBR-010: the account step goes by the connection step's choice, not by the cloud being on from before."""
        self.account.token = ""
        self.account.cmd_cloud_open_sign_in = mock.Mock(return_value={"opened": True, "url": "https://login.x/a"})
        self.store.update({"cloud_enabled": True})
        a = guide.actions(self.store, account=self.account, on_cloud=lambda: None)
        a["save_connection"]({"values": {"how": "cloud"}})
        a["save_connection"]({"values": {"how": "lan"}})   # changed back to LAN
        self.assertTrue(a["sign_in"]({"values": {"token": ""}})["ok"])
        self.account.cmd_cloud_open_sign_in.assert_not_called()
        self.assertFalse(self.account.signed_in)

    def test_a_failed_network_search_still_lists_the_cloud_printers(self):
        """Review r4 (Gemini): an OSError from the multicast search failed the step."""
        def search():
            raise OSError("no multicast route")
        a = guide.actions(self.store, search=search, account=self.account, on_cloud=lambda: None)
        a["save_connection"]({"values": {"how": "cloud"}})
        a["sign_in"]({"values": {"token": "https://login/?code=example"}})
        out = a["find_printers"]({})
        self.assertEqual([i["id"] for i in out["data"]["items"]], ["cloud:52074", "cloud:60001"])

    def test_the_cloud_path_signs_in_lists_the_account_and_picks_a_cloud_printer(self):
        a, cloud_on = self.actions, []
        a = guide.actions(self.store, search=lambda: [("192.0.2.10", {})], account=self.account,
                          on_cloud=lambda: cloud_on.append(1))
        a["save_connection"]({"values": {"how": "cloud"}})
        self.assertTrue(self.store.effective()["cloud_enabled"])
        self.assertEqual(cloud_on, [1])
        self.assertFalse(a["sign_in"]({"values": {"token": ""}})["ok"])
        self.assertFalse(self.account.signed_in)
        self.assertTrue(a["sign_in"]({"values": {"token": "https://login/?code=example"}})["ok"])
        items = a["find_printers"]({})["data"]["items"]
        self.assertEqual([i["id"] for i in items], ["192.0.2.10", "cloud:52074", "cloud:60001"])
        self.assertEqual(items[1]["detail"], "Anycubic Kobra 2 Pro · Anycubic Cloud")
        self.assertTrue(a["use_printer"]({"item": items[1]})["ok"])
        cfg = self.store.effective()
        self.assertEqual((cfg["cloud_printer"], cfg["printer_name"]), ("52074", "Shop K2"))
        self.assertTrue(a["use_printer"]({"item": {"id": "192.0.2.10", "label": "Anycubic printer"}})["ok"])
        cfg = self.store.effective()   # a LAN printer joins the saved ones once there are any
        self.assertEqual((cfg["host"], cfg["cloud_printer"], len(cfg["printers"])), ("192.0.2.10", "", 2))

    def test_no_sign_in_found_offers_the_browser_sign_in(self):
        self.account.token = ""
        self.store.update({"cloud_enabled": True})
        out = self.actions["sign_in"]({"values": {"token": ""}})
        self.assertFalse(out["ok"])
        self.assertIn("https://login", out["text"])
        self.assertTrue(self.actions["sign_in"]({"values": {"token": "eyJ.x.y"}})["ok"])
        self.assertTrue(self.account.signed_in)


    def test_a_sign_in_page_opened_before_is_not_opened_again(self):
        """Review r5 (Gemini): the page opens on the UI thread (plugin.guide_before); the action thread can't."""
        self.account.token = ""
        self.account.cmd_cloud_open_sign_in = mock.Mock(side_effect=AssertionError("opened on the action thread"))
        self.store.update({"cloud_enabled": True})
        out = self.actions["sign_in"]({"values": {"token": ""}, "sign_in_page": {"opened": True, "url": "https://login.x/a"}})
        self.assertFalse(out["ok"])
        self.assertIn("https://login.x/a", out["text"])


class PluginSide(test_wizard.Base):
    def test_an_old_cloud_printer_choice_is_migrated_on_hello(self):
        self.register()
        plugin.get_store().update({"cloud_enabled": True, "cloud_printer": "52074", "printer_name": "Garage",
                                   "host": "192.0.2.5"})
        plugin.migrate_cloud_printer()
        cfg = plugin.get_store().effective()
        self.assertEqual([(p["name"], p["cloud"]) for p in cfg["printers"]], [("Garage", "52074")])
        self.assertEqual((cfg["cloud_printer"], plugin.get_store().raw()["cloud_printer"]), ("52074", ""))
        self.assertEqual(plugin.selected_host(), "cloud:52074")

    def test_the_migrated_printer_keeps_the_preset_lan_address_for_the_cloud_off(self):
        """Review high 3: the old choice gets the preset's LAN address, so with the cloud off it is reached over the LAN."""
        self.register()
        plugin.get_store().update({"cloud_enabled": True, "cloud_printer": "52074", "printer_name": "Garage"})
        plugin.migrate_cloud_printer(("192.0.2.7", "Kobra X", ""))
        self.assertEqual([(p["host"], p["cloud"]) for p in plugin.get_store().effective()["printers"]], [("192.0.2.7", "52074")])
        self.assertEqual(plugin.selected_host(), "cloud:52074")
        plugin.get_store().update({"cloud_enabled": False})
        self.assertEqual(plugin.selected_host(), "192.0.2.7")

    def test_without_a_known_address_the_old_choice_still_falls_back_to_the_preset(self):
        self.register()
        plugin.get_store().update({"cloud_enabled": True, "cloud_printer": "52074"})
        with mock.patch.object(plugin, "_last_hints", ("", "", "")), mock.patch.object(plugin, "_service", None):
            plugin.migrate_cloud_printer(("", "", ""))
        self.assertEqual(plugin.get_store().effective()["printers"], [])
        plugin.get_store().update({"cloud_enabled": False})
        self.assertEqual(plugin.selected_host(), "")   # the preset's own printer, as before 0.28

    def test_adopting_tells_the_pages_and_moves_the_agents_when_the_printer_in_use_moved(self):
        """Review mediums: the open page reads the list again (a stale save would delete the adopted printers) and
        the printer agents follow a new printer in use."""
        self.register()
        svc = mock.Mock(target=None, addresses=None)
        plugin.get_store().update({"cloud_enabled": True, "host": "192.0.2.5"})
        with mock.patch.object(plugin, "_service", svc), mock.patch.object(plugin, "on_main") as main:
            self.assertTrue(plugin.adopt_cloud_printers([K2]))
        svc.publish.assert_called_with({"type": "printers_changed"})
        main.assert_not_called()   # still the same printer (now saved, first)
        plugin.get_store().update({"printers": [], "active_printer": "", "host": "", "cloud_known": []})
        moved = guide.actions(plugin.get_store(), search=lambda: [], on_saved=lambda: plugin.printers_changed(svc, True))
        with mock.patch.object(plugin, "on_main") as main:
            moved["use_printer"]({"item": {"id": "cloud:52074", "label": "Shop K2"}})
        self.assertEqual(main.call_args.args[:2], ("follow-selection", plugin.follow_selection))

    def test_only_a_set_address_is_saved_never_one_found_on_the_network(self):
        """Review low 6: a located (DHCP) address saved as fixed loses the printer when its IP changes. Only the preset's
        address counts (Settings' own is read by adopt_cloud); a printer only located stays the one printer, found
        again each time, and the printer in use is left as it is."""
        svc = mock.Mock(target=mock.Mock(host="192.0.2.99", preset_host="", preset_key="Kobra X"),
                        addresses=mock.Mock(records=lambda: [{"ip": "192.0.2.98"}], get=lambda key: {"ip": "192.0.2.98"}))
        self.assertEqual(plugin.known_lan_host(svc, ("192.0.2.7", "Kobra X", "")), "192.0.2.7")
        self.assertEqual(plugin.known_lan_host(svc, ("", "Kobra X", "")), "")
        self.register()
        plugin.get_store().update({"cloud_enabled": True, "printer_name": "Garage"})
        with mock.patch.object(plugin, "_service", svc), mock.patch.object(plugin, "_last_hints", ("", "Kobra X", "")), \
                mock.patch.object(plugin, "on_main"):
            self.assertTrue(plugin.adopt_cloud_printers([K2]))
        cfg = plugin.get_store().effective()
        self.assertEqual(([p["host"] for p in cfg["printers"]], settings.active(cfg), cfg["printer_name"]), ([""], None, "Garage"))

    def test_a_cloud_choice_while_the_cloud_is_off_is_left_alone(self):
        self.register()
        plugin.get_store().update({"cloud_enabled": False, "cloud_printer": "52074"})
        plugin.migrate_cloud_printer()
        self.assertEqual(plugin.get_store().effective()["printers"], [])

    def test_listing_the_account_adopts_its_printers_and_summaries_cover_each(self):
        self.register()
        plugin.get_store().update({"cloud_enabled": True})
        with mock.patch.object(plugin, "_service", None):
            plugin.get_store().update({"host": "192.0.2.5"})
            self.assertTrue(plugin.adopt_cloud_printers([K2, S1]))
            self.assertFalse(plugin.adopt_cloud_printers([K2, S1]))
            rows = plugin.printer_summaries()
        self.assertEqual([(r["name"], r["host"], r["active"], r["connected"]) for r in rows],
                         [("Anycubic Kobra X", "192.0.2.5", True, False), ("Shop K2", "cloud:52074", False, False),
                          ("Anycubic Kobra S1", "cloud:60001", False, False)])


if __name__ == "__main__":
    unittest.main()
