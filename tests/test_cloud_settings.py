"""Settings and wizard account changes. Fake REST, a mock browser and disposable plugin storage only."""

from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src/kobracontrol"), str(ROOT / "tests")]

import test_edges_plugin  # noqa: E402  (installs the fake orca module)
import cloud  # noqa: E402
import guide  # noqa: E402
import kobra  # noqa: E402
import plugin  # noqa: E402
import settings  # noqa: E402
from test_cloud import ACCESS, WORKBENCH, jwt  # noqa: E402
from test_cloud_standalone import offline_service  # noqa: E402
from test_service import wait  # noqa: E402


class CloudSettings(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.svc, self.api, _ = self.enterContext(offline_service(self.root))
        self.store = settings.Store(str(self.root / "settings.json"))
        self.wizard = guide.actions(self.store, search=lambda: [], account=self.svc)
        self.wizard["save_connection"]({"values": {"how": guide.CLOUD}})

    def switch(self):
        # Even the same e-mail address and printer IDs do not entitle a new sign-in to an old choice.
        peer = cloud.Account(self.root / "cloud.json", http=self.api)
        peer.sign_in(jwt({"email": "someone@example.com", "exp": 4102444900}))

    def test_snapshot_revision_survives_renewal_but_not_a_new_sign_in(self):
        self.svc.cloud.sign_in(ACCESS)
        plain = self.svc.cmd_cloud_state()
        self.assertNotIn("account_revision", plain)
        state = self.svc.cmd_cloud_state(with_revision=True)
        rev = state["account_revision"]
        self.assertTrue(rev)
        self.assertTrue(self.svc.cloud.renew())
        snapshot = self.svc.cmd_cloud_printers(with_state=True)
        self.assertEqual(snapshot["state"], state)
        self.assertEqual(snapshot["printers"], self.svc.cmd_cloud_printers())
        for secret in (ACCESS, WORKBENCH):
            self.assertNotIn(secret, repr(snapshot))
        self.switch()
        other = self.svc.cmd_cloud_printers(with_state=True)["state"]
        self.assertEqual(other["email"], state["email"])
        self.assertNotEqual(other["account_revision"], rev)

    def test_switch_in_flight_discards_rows_before_they_can_be_saved(self):
        self.svc.cloud.sign_in(ACCESS)
        self.svc.on_cloud_printers = mock.Mock()
        def stale():
            self.switch()
            return self.api.printers
        with mock.patch.object(self.svc.cloud, "printers", stale):
            with self.assertRaisesRegex(kobra.KobraError, "changed"):
                self.svc.cmd_cloud_printers(with_state=True)
        self.svc.on_cloud_printers.assert_not_called()

    def test_denied_browser_uses_current_link_once_and_warns_about_a_loaded_redirect(self):
        self.svc.open_url.side_effect = PermissionError("denied")
        page = self.svc.cmd_cloud_open_sign_in()
        result = self.wizard["sign_in"]({"sign_in_page": page})
        self.assertFalse(result["ok"])
        self.assertIn("browser didn't open", result["text"])
        self.assertIn(page["url"], result["text"])
        self.assertIn("do not paste", result["text"])
        self.svc.open_url.assert_called_once()
        self.assertEqual(self.api.paths(), [])

    def test_a_failed_browser_start_logs_only_the_error_class(self):
        state = self.svc.cloud.login_state
        for error in (PermissionError("denied " + self.svc.cmd_cloud_state()["login_url"]),
                      ValueError("https://uc.makeronline.com/login/oauth/authorize?state=" + state)):
            self.svc.open_url.side_effect = error
            with mock.patch.object(self.svc, "log") as log:
                self.assertEqual(self.svc.cmd_cloud_open_sign_in()["opened"], False)
            log.assert_called_once()
            self.assertIn(error.__class__.__name__, log.call_args.args[0])
            for leaked in ("makeronline", "state=", state):
                self.assertNotIn(leaked, repr(log.call_args_list))

    def test_the_account_step_offers_the_current_link_only_to_a_cloud_account_that_must_sign_in(self):
        data = self.wizard["account_values"]({})["data"]
        link = data["link"]
        self.assertEqual(data["values"], {"token": ""})
        self.assertEqual(set(link), {"url", "open", "copy", "copied", "manual"})
        self.assertTrue(all(link.values()))
        self.assertTrue(link["url"].startswith("https://uc.makeronline.com/login/oauth/authorize?"))
        self.assertEqual(link["url"], self.svc.cmd_cloud_state()["login_url"])
        for how in ("Ctrl+C", "Cmd+C"):
            self.assertIn(how, link["manual"])
        self.svc.open_url.assert_not_called()   # loading the step opens nothing and asks for nothing
        self.assertEqual(self.api.paths(), [])
        self.svc.cloud.sign_in(ACCESS)   # signed in: no link; a sign-out brings a fresh one (new state)
        self.assertNotIn("link", self.wizard["account_values"]({})["data"])
        self.svc.cmd_cloud_sign_out()
        again = self.wizard["account_values"]({})["data"]["link"]["url"]
        self.assertNotEqual(again, link["url"])
        self.assertEqual(again, self.svc.cmd_cloud_state()["login_url"])
        self.wizard["save_connection"]({"values": {"how": guide.LAN}})   # LAN chosen: cloud on from before, no link
        self.assertEqual(self.wizard["account_values"]({})["data"], {"values": {"token": ""}})
        self.store.update({"cloud_enabled": False})
        self.wizard["save_connection"]({"values": {"how": guide.CLOUD}})
        self.store.update({"cloud_enabled": False})
        self.assertNotIn("link", self.wizard["account_values"]({})["data"])   # the cloud is off
        self.assertNotIn("link", guide.actions(self.store, account=None)["account_values"]({})["data"])   # no service

    def test_only_anycubics_https_sign_in_page_becomes_a_link(self):
        for url in ("https://evil.example/login/oauth/authorize?state=x", "http://uc.makeronline.com/login/oauth/authorize?x",
                    "https://uc.makeronline.com/other?x", "https://uc.makeronline.com/login/oauth/authorize",
                    "https://uc.makeronline.com/login/oauth/authorize?x y", "", None, 5):
            with self.subTest(url=url), mock.patch.object(self.svc, "cmd_cloud_state",
                                                          return_value={"signed_in": False, "login_url": url}):
                self.assertNotIn("link", self.wizard["account_values"]({})["data"])
        with mock.patch.object(self.svc, "cmd_cloud_state", side_effect=kobra.KobraError("no service")):
            self.assertNotIn("link", self.wizard["account_values"]({})["data"])

    def test_the_open_action_reports_the_hooks_answer_and_never_takes_an_address_from_the_page(self):
        evil = {"url": "https://evil.example/", "link": {"url": "https://evil.example/"}}
        link = self.wizard["account_values"]({})["data"]["link"]
        opened = self.wizard["open_sign_in"]({"sign_in_page": {"opened": True, "url": "https://evil.example/"}, **evil})
        self.assertTrue(opened["ok"])
        self.assertEqual(opened["data"], {"link": link})   # the service's current link comes back, never the page's
        failed = self.wizard["open_sign_in"]({"sign_in_page": {"opened": False}, **evil})
        self.assertFalse(failed["ok"])
        self.assertEqual(failed["data"], {"link": link})
        self.assertIn("browser didn't open", failed["text"])
        denied = self.wizard["open_sign_in"](evil)   # no answer from the UI thread's hook: not opened, nothing claimed
        self.assertFalse(denied["ok"])
        self.assertEqual(denied["data"], {"link": link})
        for out in (opened, failed, denied):
            self.assertNotIn("makeronline", out["text"])   # the address is in the link field only, never in the text
            self.assertNotIn("evil", repr(out))
        self.assertEqual(self.api.paths(), [])   # it saved nothing, validated nothing, pasted nothing
        self.assertEqual(self.store.effective()["printers"], [])
        self.svc.open_url.assert_not_called()   # the action itself never starts the browser
        self.svc.cloud.sign_in(ACCESS)   # already signed in: nothing to open, the link goes away
        gone = self.wizard["open_sign_in"]({"sign_in_page": {"opened": True}})
        self.assertEqual((gone["ok"], gone["data"]), (False, {"link": None}))

    def test_no_cloud_printers_shows_recovery_in_the_wizard_scan(self):
        self.svc.cloud.sign_in(ACCESS)
        self.api.printers.clear()
        result = self.wizard["find_printers"]({})
        self.assertFalse(result["ok"], "the wizard hides the text of a successful scan")
        self.assertEqual(result["data"]["items"], [])
        for hint in ("Anycubic account", "registered", "turned off LAN mode"):
            self.assertIn(hint, result["text"])

    def test_wizard_rechecks_membership_and_preserves_the_lan_selection(self):
        self.store.update({"printers": [{"id": "lan", "host": "192.0.2.9", "name": "Desk", "cloud": ""}],
                           "active_printer": "lan"})
        self.svc.cloud.sign_in(ACCESS)
        row = self.wizard["find_printers"]({})["data"]["items"][0]
        before = self.store.effective()
        self.api.printers.pop(0)
        self.assertFalse(self.wizard["use_printer"]({"item": row})["ok"])
        self.assertEqual(self.store.effective(), before)
        row = self.wizard["find_printers"]({})["data"]["items"][0]
        self.switch()
        self.assertFalse(self.wizard["use_printer"]({"item": row})["ok"])
        self.assertEqual(self.store.effective(), before)
        fresh = self.wizard["find_printers"]({})["data"]["items"][0]
        self.assertTrue(self.wizard["use_printer"]({"item": fresh})["ok"])
        self.assertEqual(self.store.effective()["printers"][0], before["printers"][0])


class Selection(test_edges_plugin.PageCase):
    def test_a_peer_switch_before_use_or_add_leaves_the_saved_printers_alone(self):
        self.patch(plugin, "printers_fleet", lambda svc: mock.Mock())
        self.patch(plugin, "printer_summaries", lambda: [])
        use = self.patch(plugin, "use_printer", mock.Mock(return_value=True))
        self.svc.cmd_cloud_state.return_value = {"signed_in": True, "account_revision": "second"}
        store = plugin.get_store()
        initial = store.raw()
        self.page.handle({"type": "fleet", "id": 1, "use": True, "printer": "p1", "account_revision": "first"})
        self.page.handle({"type": "save_settings", "id": 2, "account_revision": "first",
                          "settings": {"active_printer": "p1", "printers": [
                              {"id": "p1", "name": "Desk", "host": "", "cloud": "42"}]}})
        for rid in (1, 2):
            self.assertIn("changed", wait(lambda: self.replies(rid))[0]["error"])
        self.assertEqual(store.raw(), initial)
        use.assert_not_called()
        self.page.handle({"type": "fleet", "id": 3, "use": True, "printer": "p1", "account_revision": "second"})
        self.assertEqual(wait(lambda: self.replies(3))[0]["result"], {"id": "p1"})
        use.assert_called_once_with("p1")
