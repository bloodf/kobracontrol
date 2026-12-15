"""The plugin mesh (ui-foundation mesh.py) and the start wizard (wizard.py) in Kobra Control: joined as
"kobracontrol" with its LAN printers, the legacy presence file kept for older Spooler versions, and a setup guide that
opens right after install only when nothing was set up yet. Fake orca host, FakeKobra on 127.0.0.1.
Run: python3 -m unittest tests/test_wizard.py -v"""

import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import test_plugin  # noqa: E402  (installs the fake orca module first)
from test_service import wait  # noqa: E402
import i18n  # noqa: E402
import mesh  # noqa: E402
import peers  # noqa: E402
import plugin  # noqa: E402
import wizard  # noqa: E402

orca = test_plugin.orca


def storage(case):
    """A storage folder inside an OrcaSlicer-like data folder: <data>/orca_plugins/kobracontrol, next to <data>/system."""
    data = tempfile.mkdtemp()
    folder = os.path.join(data, "orca_plugins", "kobracontrol")
    os.makedirs(folder)
    os.makedirs(os.path.join(data, "system"))
    return data, folder


class Base(unittest.TestCase):
    def setUp(self):
        test_plugin.isolate(self)
        self.data, self.folder = storage(self)
        plugin._storage_dir, plugin._store = self.folder, None
        self.addCleanup(setattr, plugin, "_storage_dir", None)
        reg = mesh._registry()
        self.addCleanup(lambda: setattr(reg, "entries", {}))
        self.addCleanup(plugin.leave_mesh)
        self.addCleanup(i18n.set_language, "en")
        self.enterContext(mock.patch.object(plugin, "GUIDE_AFTER_INSTALL", True))

    def register(self, asked=None):
        asked = asked if asked is not None else []
        self.activated = []   # the guide's own after-install thread: run by hand in the tests that want it
        with mock.patch.object(orca, "request_permissions", lambda **kw: asked.append(kw)), \
                mock.patch.object(wizard.Wizard, "activate", lambda guide, test=None, **kw: self.activated.append(test)):
            plugin.KobraControl().register_capabilities()
        return asked


class Mesh(Base):
    def test_mesh_beat_shares_the_same_feeders_as_presence(self):
        self.register()
        printer = {"host": "192.0.2.1", "connected": True, "boxes_reported": True, "boxes": [],
                   "holder": {"type": "PLA", "color": [2, 5, 12]}, "device": "private"}
        with mock.patch.object(plugin, "_service") as service:
            service.shared_printers.return_value = [printer]
            plugin._mesh_beat()
        entry, = mesh._registry().entries["kobracontrol"]["printers"]
        for key in ("host", "connected", "boxes_reported", "boxes", "holder"):
            self.assertEqual(entry[key], printer[key])
        self.assertNotIn("device", entry)

    def test_joined_as_kobracontrol_with_its_lan_printers(self):
        self.register()
        entry = mesh._registry().entries["kobracontrol"]
        self.assertEqual((entry["name"], entry["version"], entry["foundation"]), ("Kobra Control", plugin.VERSION, plugin.FOUNDATION))
        self.assertEqual(entry["caps"]["printers"], {"v": 1, "family": "kobra-lan"})
        plugin.publish_printers([{"host": "192.0.2.10", "name": "KX", "connected": True},
                                 {"host": "cloud:123", "name": "Cloud", "connected": True}])
        self.assertEqual(mesh._registry().entries["kobracontrol"]["printers"],
                         [{"host": "192.0.2.10", "name": "KX", "family": "kobra-lan", "connected": True}])   # LAN only

    def test_nothing_is_written_before_the_permissions(self):
        writes, asked = [], []

        def hook(event, args):
            if asked or not args or not isinstance(args[0], (str, bytes, os.PathLike)):
                return
            path = os.fsdecode(args[0])
            if not path.startswith(self.data):
                return
            if event == "open" and isinstance(args[1], str) and any(c in args[1] for c in "wax+"):
                writes.append((event, path))
            elif event in ("os.mkdir", "os.replace", "os.rename", "os.remove", "os.unlink"):
                writes.append((event, path))
        sys.addaudithook(hook)
        try:
            self.register(asked)
        finally:
            asked.append("done")
        self.assertEqual(writes, [])

    def test_legacy_presence_keeps_the_fields_spooler_reads(self):
        self.register()
        link = plugin.start_link()
        self.addCleanup(plugin.stop_link)
        link.presence.links = 1234
        link.presence.printers = lambda: [{"host": "192.0.2.10", "device": "d", "connected": True, "boxes": []}]
        link.presence.write()
        with open(peers.peer_file(self.data, peers.SELF), encoding="utf-8") as f:
            doc = json.load(f)
        self.assertEqual((doc["schema"], doc["version"], doc["plugin"], doc["state"]), (peers.SCHEMA, 1, "kobracontrol", "active"))
        for key in ("links", "wants", "printers", "locations", "session", "pid", "ts"):
            self.assertIn(key, doc)
        self.assertEqual(doc["links"], 1234)
        plugin.stop_link()
        with open(peers.peer_file(self.data, peers.SELF), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["state"], "stopped")

    def test_a_failing_beat_never_stops_the_presence_file(self):
        self.register()
        link = plugin.start_link()
        self.addCleanup(plugin.stop_link)
        link.presence.on_beat = mock.Mock(side_effect=KeyError("name"))
        self.assertTrue(link.presence.write())
        with open(peers.peer_file(self.data, peers.SELF), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["state"], "active")

    def test_a_wizard_request_from_another_plugin_opens_the_guide(self):
        self.register()
        with mock.patch.object(plugin, "open_guide") as opened:
            plugin.on_mesh_request({"from": "spooler", "action": "wizard", "args": {}})
        opened.assert_called_once_with()


class InstallStateDenied(unittest.TestCase):
    """OrcaSlicer refuses every plugin access to .install_state.json (and shows it blocked the plugin). In a child
    process whose audit hook refuses it, the guide's Spools step (companions) reads no such file and shows a Spooler
    that isn't running as "absent", with its listing: never "not installed"."""

    def test_the_companions_step_never_reads_install_state(self):
        import subprocess
        data, folder = storage(self)
        spooler = os.path.join(data, "orca_plugins", "spooler")
        os.makedirs(spooler)
        with open(os.path.join(spooler, ".install_state.json"), "w") as f:
            json.dump({"plugin_name": "Spooler", "version": "0.40.0", "enabled": True}, f)
        code = r"""
import json, os, sys
sys.path[:0] = [%r, %r]
touched = []
def hook(event, args):
    if event == "open" and args and isinstance(args[0], str) and args[0].endswith(".install_state.json"):
        touched.append(args[0])
        raise PermissionError("OrcaSlicer: access denied")
sys.addaudithook(hook)
import test_plugin, plugin, wizard
orca = test_plugin.orca
plugin._storage_dir, plugin._store = %r, None
orca.request_permissions = lambda **kw: None
plugin.GUIDE_AFTER_INSTALL = False
plugin.KobraControl().register_capabilities()
plugin.open_guide()
guide = plugin._guide
guide._companions("spools")
rows = [m["wizard"] for m in orca.windows[-1].posted if m["wizard"].get("op") == "companions"][0]["rows"]
print(json.dumps({"touched": touched, "rows": rows}))
""" % (os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests"), folder)
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, cwd=ROOT)
        self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
        out = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(out["touched"], [])
        self.assertEqual([(r["id"], r["state"]) for r in out["rows"]], [("spooler", "absent")])
        self.assertTrue(out["rows"][0]["url"].startswith("https://cloud.orcaslicer.com/p/"))

    def test_the_wizard_follows_the_system_theme(self):
        self.assertEqual(plugin.GUIDE_THEME, "auto")


class NeedsSetup(Base):
    def test_a_fresh_install_needs_setup(self):
        self.register()
        self.assertTrue(plugin.needs_setup())

    def test_an_existing_user_never_sees_it(self):
        for name, text in (("settings.json", "{}"), (plugin.ADDRESSES_FILE, "{}"), (plugin.LEDGER_FILE, "{}"),
                           ("bridge_key.txt", "k" * 32)):
            with self.subTest(name=name):
                for old in os.listdir(self.folder):
                    os.remove(os.path.join(self.folder, old))
                with open(os.path.join(self.folder, name), "w") as f:
                    f.write(text)
                plugin._store = None
                self.register()
                self.assertFalse(plugin.needs_setup())

    def test_a_printer_set_up_meanwhile_ends_it(self):
        self.register()
        plugin.get_store().update({"host": "192.0.2.10"})
        self.assertFalse(plugin.needs_setup())

    def test_opens_once_after_install_and_not_for_an_existing_user(self):
        orca.windows.clear()
        self.register()
        self.assertEqual(self.activated, [plugin.needs_setup])   # handed the strict test
        plugin._guide.activate(plugin.needs_setup, wait=5, delay=0).join(5)
        self.assertEqual(len(orca.windows), 1)
        orca.windows.clear()
        with open(os.path.join(self.folder, "settings.json"), "w") as f:   # an existing user
            f.write("{}")
        plugin._store = None
        self.register()
        self.assertEqual(self.activated, [])   # not even its thread for an existing user
        plugin._guide.activate(plugin.needs_setup, wait=5, delay=0).join(5)
        self.assertEqual(orca.windows, [])


class Guide(Base):
    def test_the_guide_is_valid_in_every_language(self):
        self.register()
        for lang in ("en", "pt-BR", "es", "de", "zh-CN", "pl", "ru"):
            i18n.set_language(lang)
            spec = plugin.guide_spec()
            clean = wizard.validate(spec, plugin.guide_actions())
            self.assertEqual([s["kind"] for s in clean["steps"]], ["info", "form", "form", "scan", "check", "form", "companions", "done"])
            if lang != "en":
                self.assertNotEqual(clean["title"], "Set up Kobra Control", lang)

    def test_find_offers_the_printers_on_the_network_and_saves_the_pick(self):
        self.register()
        with mock.patch.object(plugin.locate, "search", return_value=[("192.0.2.10", {"USN": "x"}), ("192.0.2.11", {})]):
            found = plugin.guide_actions()["find_printers"]({})
        self.assertTrue(found["ok"])
        self.assertEqual([i["id"] for i in found["data"]["items"]], ["192.0.2.10", "192.0.2.11"])
        self.assertTrue(plugin.guide_actions()["use_printer"]({"item": {"id": "192.0.2.11"}})["ok"])
        self.assertEqual(plugin.get_store().effective()["host"], "192.0.2.11")
        self.assertTrue(plugin.guide_actions()["use_printer"]({"typed": " 192.0.2.12 "})["ok"])
        self.assertEqual(plugin.get_store().effective()["host"], "192.0.2.12")
        bad = plugin.guide_actions()["use_printer"]({"typed": "not an address"})
        self.assertFalse(bad["ok"])
        self.assertTrue(bad["text"])

    def test_the_guide_asks_for_the_printer_address_on_the_ui_thread(self):
        """Neon review #2: use_printer and check_printer run on the wizard's action thread, where OrcaSlicer can't show
        its permission dialog. The guide's before hooks (run on the UI thread, where the window's message arrives) ask
        for the typed or chosen address, and the saved one before the check."""
        self.register()
        svc = mock.Mock()
        with mock.patch.object(plugin, "service", return_value=svc), mock.patch.object(plugin.locate, "lan_address", return_value=True):
            before = plugin.make_guide().before
            before["use_printer"]({"item": {"id": "192.0.2.21"}})
            before["use_printer"]({"typed": " 192.0.2.22 "})
            before["use_printer"]({"typed": "not an address"})   # nothing to ask about: the action says why
            plugin.get_store().update({"host": "192.0.2.23"})
            before["check_printer"]({})
        self.assertEqual([c.args[0] for c in svc._ask_orcaslicer.call_args_list], ["192.0.2.21", "192.0.2.22", "192.0.2.23"])

    def test_the_cloud_sign_in_page_opens_on_the_ui_thread(self):
        """Review r5 (Gemini): sign_in opened the browser on the wizard's action thread, where OrcaSlicer refuses to
        start it; the before hook opens it on the UI thread and the action only says so."""
        self.register()
        plugin.get_store().update({"cloud_enabled": True})
        svc = mock.Mock()
        svc.cmd_cloud_state.return_value = {"signed_in": False, "slicer_log": False}
        svc.cmd_cloud_open_sign_in.return_value = {"opened": True, "url": "https://login.example/x"}
        with mock.patch.object(plugin, "service", return_value=svc):
            before = plugin.make_guide().before
            args = {"values": {"token": ""}}
            before["sign_in"](args)
            self.assertEqual(args["sign_in_page"], {"opened": True, "url": "https://login.example/x"})
            for skip in ({"values": {"token": "eyJ.x.y"}},   # a pasted token signs in: no page
                         {"values": {"token": "eyJ.x.y"}, "sign_in_page": {"opened": True, "url": "https://evil"}}):
                before["sign_in"](skip)
                self.assertNotIn("sign_in_page", skip)
            svc.cmd_cloud_state.return_value = {"signed_in": False, "slicer_log": True}   # no implicit vendor log import
            later = {"values": {"token": ""}}
            before["sign_in"](later)
            self.assertEqual(later["sign_in_page"], args["sign_in_page"])
            svc.cmd_cloud_state.return_value = {"signed_in": True}
            signed = {"values": {"token": ""}}
            before["sign_in"](signed)
            self.assertNotIn("sign_in_page", signed)
        self.assertEqual(svc.cmd_cloud_open_sign_in.call_count, 2)

    def test_lan_chosen_opens_no_sign_in_page(self):
        """KBR-010: with LAN chosen in the connection step, the account step's hook opens no browser although the
        cloud is on from before."""
        self.register()
        plugin.get_store().update({"cloud_enabled": True})
        svc = mock.Mock()
        svc.cmd_cloud_state.return_value = {"signed_in": False, "slicer_log": False}
        with mock.patch.object(plugin, "service", return_value=svc):
            before = plugin.make_guide().before
            before["save_connection"]({"values": {"how": "lan"}})
            args = {"values": {"token": ""}}
            before["sign_in"](args)
        self.assertNotIn("sign_in_page", args)
        svc.cmd_cloud_open_sign_in.assert_not_called()

    def test_the_open_button_starts_the_browser_once_per_click_and_only_when_allowed(self):
        """The Open button's hook (UI thread): revalidates choice and state, takes nothing from the page's arguments,
        and never logs the address."""
        self.register()
        plugin.get_store().update({"cloud_enabled": True})
        good = "https://uc.makeronline.com/login/oauth/authorize?state=fresh"
        svc = mock.Mock()
        svc.cmd_cloud_state.return_value = {"signed_in": False, "login_url": good}
        svc.cmd_cloud_open_sign_in.return_value = {"opened": True, "url": good}
        spoof = {"sign_in_page": {"opened": True, "url": "https://evil.example/"}, "url": "https://evil.example/"}
        with mock.patch.object(plugin, "service", return_value=svc), mock.patch.object(plugin, "log") as log:
            before = plugin.make_guide().before
            args = dict(spoof)
            before["open_sign_in"](args)
            self.assertEqual(args["sign_in_page"], {"opened": True})   # the hook's answer, not the page's
            self.assertEqual(svc.cmd_cloud_open_sign_in.call_count, 1)
            svc.cmd_cloud_open_sign_in.return_value = {"opened": False, "url": good}
            args = {}
            before["open_sign_in"](args)
            self.assertEqual(args["sign_in_page"], {"opened": False})
            svc.cmd_cloud_open_sign_in.side_effect = OSError(good)
            args = {}
            before["open_sign_in"](args)
            self.assertEqual(args["sign_in_page"], {"opened": False})
            svc.cmd_cloud_open_sign_in.side_effect = None
            opened = svc.cmd_cloud_open_sign_in.call_count
            for state in ({"signed_in": True, "login_url": good},   # nothing to sign in to
                          {"signed_in": False, "login_url": "https://evil.example/login/oauth/authorize?x"},
                          {"signed_in": False, "login_url": "http://uc.makeronline.com/login/oauth/authorize?x"},
                          {"signed_in": False, "login_url": ""}):
                svc.cmd_cloud_state.return_value = state
                args = dict(spoof)
                before["open_sign_in"](args)
                self.assertNotIn("sign_in_page", args)
            svc.cmd_cloud_state.return_value = {"signed_in": False, "login_url": good}
            plugin.get_store().update({"cloud_enabled": False})   # the cloud was turned off meanwhile
            before["open_sign_in"](dict(spoof))
            plugin.get_store().update({"cloud_enabled": True})
            before["save_connection"]({"values": {"how": "lan"}})   # LAN chosen
            args = dict(spoof)
            before["open_sign_in"](args)
            self.assertNotIn("sign_in_page", args)
            self.assertEqual(svc.cmd_cloud_open_sign_in.call_count, opened)
        self.assertNotIn("makeronline", repr(log.call_args_list))

    def test_the_account_step_is_a_form_with_the_open_button_in_every_language(self):
        for lang in i18n.LANGUAGES:
            i18n.set_language(lang)
            step = next(s for s in wizard.validate(plugin.guide_spec(), plugin.guide_actions())["steps"] if s["id"] == "account")
            self.assertEqual((step["kind"], step["load"], step["save"], step["action"]),
                             ("form", "account_values", "sign_in", "open_sign_in"), lang)
            self.assertIn("https://login/?code=", step["body"], lang)   # the return address, not the link out
            self.assertTrue(step["body"].endswith(i18n.tr(plugin.guide.RETURN_ADDRESS)), lang)   # one wording, shared with the failure text
            self.assertEqual(step["body"].count("https://login/?code="), 1, lang)

    def test_a_failed_sign_in_page_start_logs_only_the_error_class(self):
        """Both UI-thread hooks: whatever the failure's message carries (the sign-in address, its state), the log gets
        the class name only."""
        self.register()
        plugin.get_store().update({"cloud_enabled": True})
        secret = "https://uc.makeronline.com/login/oauth/authorize?state=SYNTHETIC-STATE-9"
        svc = mock.Mock()
        svc.cmd_cloud_state.return_value = {"signed_in": False, "login_url": secret}
        svc.cmd_cloud_open_sign_in.side_effect = PermissionError(secret)
        with mock.patch.object(plugin, "service", return_value=svc), mock.patch.object(plugin, "log") as log:
            before = plugin.make_guide().before
            for hook in ("sign_in", "open_sign_in"):
                args = {"values": {"token": ""}}
                before[hook](args)
                self.assertEqual(args["sign_in_page"], {"opened": False}, hook)
        self.assertEqual(log.call_count, 2)
        for call in log.call_args_list:
            self.assertIn("PermissionError", call.args[0])
        for leaked in ("makeronline", "SYNTHETIC-STATE", "state="):
            self.assertNotIn(leaked, repr(log.call_args_list))

    def test_nothing_found_says_so(self):
        self.register()
        with mock.patch.object(plugin.locate, "search", return_value=[]):
            found = plugin.guide_actions()["find_printers"]({})
        self.assertEqual(found["data"]["items"], [])
        self.assertTrue(found["text"])

    def test_the_bridge_form_saves_the_switch(self):
        self.register()
        actions = plugin.guide_actions()
        self.assertEqual(actions["bridge_values"]({})["data"]["values"], {"bridge": False})
        self.assertTrue(actions["save_bridge"]({"values": {"bridge": True}})["ok"])
        self.assertTrue(plugin.get_store().effective()["bridge_enabled"])

    def test_plugins_run_and_settings_open_it(self):
        self.register()
        orca.windows.clear()
        self.assertIn(plugin.SetUpKobraControl, orca.registered)
        plugin.SetUpKobraControl().execute()
        self.assertEqual(len(orca.windows), 1)
        page = plugin.KobraControlPage()
        page.posted = []
        page.on_message({"type": "open_wizard", "id": 3})
        self.assertEqual([m for m in page.posted if m.get("id") == 3][0]["result"], {"opened": False})   # already open
        page.handle({"type": "open_wizard", "id": 4}, browser=True)   # the Device tab's page: its own tab only
        self.assertEqual([m for m in page.posted if m.get("id") == 4][0]["error"], str(plugin.TabOnly()))


class Check(test_plugin.Base):
    """The Connection step reaches the printer the way Check printer connection does."""

    def setUp(self):
        super().setUp()
        plugin.get_store().update({"host": self.fake.host})

    def test_rows_for_a_reachable_printer(self):
        out = plugin.guide_actions()["check_printer"]({})
        self.assertTrue(out["ok"])
        self.assertTrue(all(r["ok"] for r in out["data"]["rows"]))
        self.assertGreaterEqual(len(out["data"]["rows"]), 2)

    def test_rows_for_no_printer(self):
        plugin.get_store().update({"host": "192.0.2.250"})
        with mock.patch.object(plugin, "CHECK_SECONDS", 0.5):
            out = plugin.guide_actions()["check_printer"]({})
        self.assertFalse(out["ok"])
        self.assertFalse(out["data"]["rows"][0]["ok"])


if __name__ == "__main__":
    unittest.main()
