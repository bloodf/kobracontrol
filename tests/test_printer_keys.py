"""Upload bridge: each saved printer's own API key (bridge.printer_key). A printer preset holding one reaches that printer
whichever printer is in use, also through Kobra print setup and the Device tab, and selecting the preset makes it the
one in use. The keys never reach the Device tab, a web access page or settings.json. Fake orca host, FakeKobra on 127.0.0.1.
Run: python3 -m unittest tests/test_printer_keys.py -v"""

import json
import os
import sys
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import test_bridge  # noqa: E402
import test_device_tab  # noqa: E402
import test_noagent  # noqa: E402
import test_plugin  # noqa: E402
import bridge  # noqa: E402
import plugin  # noqa: E402
import webaccess  # noqa: E402
from test_service import wait  # noqa: E402

orca = test_plugin.orca
MASTER = "k" * 32
SHOP = {"id": "shop1", "name": "Shop", "host": "127.0.0.1", "cloud": ""}          # the fake printer
GARAGE = {"id": "garage2", "name": "Garage ção", "host": "192.0.2.9", "cloud": ""}   # nothing answers there


def own_tests(cls):
    """cls without the tests it inherits: those run in their own module; only their set-up and helpers are used here."""
    for name in dir(cls):
        if name.startswith("test") and name not in vars(cls):
            setattr(cls, name, None)
    return cls


def key_of(printer):
    return bridge.printer_key(plugin.bridge_key(), printer["id"])


def save_printers(printers=(SHOP, GARAGE), active=GARAGE):
    plugin.get_store().update({"printers": list(printers), "active_printer": active["id"]})


class PrinterKey(unittest.TestCase):
    def test_one_stable_key_per_printer_that_follows_the_bridges_key(self):
        key = bridge.printer_key(MASTER, "shop1")
        self.assertEqual(key, bridge.printer_key(MASTER, "shop1"))
        self.assertRegex(key, r"\A[\w-]{43}\Z")
        self.assertEqual(len({MASTER, key, bridge.printer_key(MASTER, "garage2"), bridge.printer_key("n" * 32, "shop1")}), 4)

    def test_no_key_without_a_usable_key_and_id(self):
        for master, pid in (("", "shop1"), (None, "shop1"), ("clé", "shop1"), (MASTER, ""), (MASTER, None), (MASTER, "a b"),
                            (MASTER, "é"), (MASTER, "a:b")):
            self.assertEqual(bridge.printer_key(master, pid), "", (master, pid))


@own_tests
class Requests(test_bridge.Server):
    """The bridge with resolve_key: the printers' own keys next to its own."""

    def setUp(self):
        super().setUp()
        self.printers, self.routed = [SHOP, GARAGE], []
        self.bridge.resolve_key = self.resolve

    def resolve(self, given):
        master = self.bridge.key()
        if not master:
            return "unavailable", None
        for p in self.printers:
            if given == bridge.printer_key(master, p["id"]):
                return "printer", {"id": p["id"], "name": p["name"]}
        return ("master" if given == master else "invalid"), None

    def on_upload(self, path, filename, plate, start, printer_id="not passed"):
        self.routed.append(printer_id)
        return super().on_upload(path, filename, plate, start)

    def test_version_names_the_keys_printer(self):
        status, data, _ = self.request("GET", "/api/version", key=bridge.printer_key(test_bridge.KEY, "garage2"))
        self.assertEqual((status, data["text"]), (200, "OctoPrint 1.0.0 (Kobra Control bridge — Garage ção)"))
        self.assertEqual(self.request("GET", "/api/version")[1], bridge.VERSION)   # the bridge's own key names none

    def test_upload_says_whose_key_it_brought(self):
        for key in (bridge.printer_key(test_bridge.KEY, "shop1"), test_bridge.KEY):
            self.assertEqual(self.request("POST", "/api/files/local", test_bridge.orca_body(), key=key)[0], 201)
        self.assertEqual(self.routed, ["shop1", None])

    def test_a_removed_printers_key_is_a_wrong_key(self):
        gone = bridge.printer_key(test_bridge.KEY, "garage2")
        self.printers = [SHOP]
        self.assertEqual(self.request("POST", "/api/files/local", test_bridge.orca_body(), key=gone)[0], 403)
        for _ in range(bridge.WRONG_KEYS_PER_MINUTE - 1):
            self.assertEqual(self.request("GET", "/api/version", key=gone)[0], 403)
        self.assertEqual(self.request("GET", "/api/version", key=bridge.printer_key(test_bridge.KEY, "shop1"))[0], 429)
        self.assertEqual(self.calls, [])


class Resolve(test_plugin.Base):
    def setUp(self):
        super().setUp()
        save_printers()

    def test_whose_key(self):
        self.assertEqual(plugin.resolve_bridge_key("x"), ("unavailable", None))   # no key made yet
        plugin.bridge_key()
        self.assertEqual(plugin.resolve_bridge_key(plugin.bridge_key()), ("master", None))
        self.assertEqual(plugin.resolve_bridge_key(key_of(SHOP)), ("printer", {"id": "shop1", "name": "Shop"}))
        for given in ("", "wrong", "clé"):
            self.assertEqual(plugin.resolve_bridge_key(given), ("invalid", None))
            self.assertIsNone(plugin.printer_by_api_key(given))
        self.assertIsNone(plugin.printer_by_api_key(plugin.bridge_key()))
        self.assertEqual(plugin.printer_by_api_key(key_of(GARAGE)), GARAGE)

    def test_a_rename_or_a_new_address_keeps_the_key_and_a_new_key_replaces_it(self):
        old = key_of(SHOP)
        save_printers((dict(SHOP, name="Bench", host="192.0.2.77"), GARAGE))
        self.assertEqual(plugin.printer_by_api_key(old)["name"], "Bench")
        plugin.bridge_key(renew=True)
        self.assertIsNone(plugin.printer_by_api_key(old))

    def test_every_key_is_compared_whichever_matches(self):
        plugin.bridge_key()
        with mock.patch.object(plugin.hmac, "compare_digest", wraps=plugin.hmac.compare_digest) as compare:
            for given in (plugin.bridge_key(), key_of(SHOP), "wrong"):
                compare.reset_mock()
                plugin.resolve_bridge_key(given)
                self.assertEqual(compare.call_count, 3)

    def test_settings_lists_the_keys_and_never_stores_them(self):
        plugin.get_store().update({"bridge_enabled": True})
        self.assertEqual(plugin.bridge_state()["printer_keys"], [{"id": p["id"], "name": p["name"], "key": key_of(p)} for p in (SHOP, GARAGE)])
        self.assertNotIn(key_of(SHOP), json.dumps(plugin.get_store().raw()))
        plugin.get_store().update({"printers": []})
        self.assertEqual(plugin.bridge_state()["printer_keys"], [])

    def test_no_browser_page_gets_a_key(self):
        plugin.get_store().update({"bridge_enabled": True})
        page = plugin.KobraControlPage()
        tab = page._config_message()
        self.assertEqual(len(tab["bridge"]["printer_keys"]), 2)
        device = page._config_message(browser=True)
        self.assertEqual((device["bridge"]["key"], device["bridge"]["printer_keys"]), ("", []))
        for secret in (plugin.bridge_key(), key_of(SHOP), key_of(GARAGE)):
            self.assertNotIn(secret, json.dumps(webaccess.outbound(tab)))
        self.assertNotIn("bridge", webaccess.outbound(tab))


@own_tests
class Routing(test_noagent.PrintSetup):
    """Print and Send from a preset that holds a printer's key: the fake printer is Shop, Garage never answers."""

    def setUp(self):
        super().setUp()
        save_printers(active=SHOP)

    def use(self, printer):
        plugin.get_store().update({"active_printer": printer["id"]})
        plugin._service.set_target(plugin._target(("", "", "")))

    def ctx(self, key):
        ctx = test_noagent.slicing_ctx(self.path)
        ctx.config_value = {"print_host": test_noagent.BRIDGE, "printhost_apikey": key}.get
        return ctx

    def test_an_upload_goes_to_the_keys_printer_not_the_one_in_use(self):
        self.use(GARAGE)
        self.assertEqual(plugin._bridge_upload(self.path, "cube.gcode", 1, False, printer_id="shop1"), {"name": "cube.gcode"})
        self.assertEqual(self.fake.uploads[-1]["filename"], "cube.gcode")
        self.use(SHOP)
        with mock.patch.object(plugin._service, "bridge_upload", return_value={}) as sent:
            plugin._bridge_upload(self.path, "cube.gcode", 1, True, printer_id="garage2")
        self.assertEqual(sent.call_args.kwargs["host"], "192.0.2.9")

    def test_a_printer_that_cant_be_reached_never_falls_back(self):
        with mock.patch.object(plugin._service, "ready", side_effect=plugin.kobra.KobraError("no answer")) as ready:
            with self.assertRaises(bridge.Refused) as e:
                plugin._bridge_upload(self.path, "cube.gcode", 1, False, printer_id="garage2")
        self.assertEqual((e.exception.status, ready.call_args.args[0], self.fake.uploads), (502, "192.0.2.9", []))

    def test_a_removed_printer_is_refused_and_nothing_is_sent(self):
        with self.assertRaises(bridge.Refused) as e:
            plugin._bridge_upload(self.path, "cube.gcode", 1, False, printer_id="gone3")
        self.assertEqual((e.exception.status, str(e.exception)), (403, "that printer is no longer in Settings > Printers"))
        self.assertEqual(self.fake.uploads, [])

    def test_the_print_setup_choice_wins_over_the_key(self):
        for start in (False, True):   # chosen for Shop in the window, from a preset holding Garage's key
            self.fake.uploads.clear()
            self.assertEqual(self.setup({})[0].status, "success")
            self.assertEqual(plugin._bridge_upload(self.path, "cube.gcode", 1, start, printer_id="garage2"), {"name": "cube.gcode"})
            self.assertEqual(len(self.fake.uploads), 1)

    def test_print_setup_opens_on_the_presets_printer(self):
        self.use(GARAGE)
        result, windows = self.setup({}, self.ctx(key_of(SHOP)))
        self.assertEqual(result.status, "success", result.message)
        shown = windows[0]["printer"]
        self.assertEqual((shown["id"], shown["name"], shown["host"]), ("shop1", "Shop", "127.0.0.1"))
        self.assertEqual([c["id"] for c in shown["choices"]], ["shop1", "garage2"])   # another can still be picked
        self.assertEqual(plugin._bridge_upload(self.path, "cube.gcode", 1, True, printer_id="shop1"), {"name": "cube.gcode"})
        wait(lambda: self.sent("print", "start"))

    def test_print_setup_without_the_window_keeps_the_presets_printer(self):
        for key, host in ((key_of(GARAGE), "192.0.2.9"), (plugin.bridge_key(), "127.0.0.1"), ("", "127.0.0.1")):
            plugin._setups.clear()
            result, windows = self.setup(None, self.ctx(key))
            self.assertEqual((result.status, windows), ("success", []))
            self.assertEqual([s["host"] for s in plugin._setups.values()], [host])

    def test_an_unreadable_preset_key_leaves_the_printer_in_use(self):
        ctx = self.ctx("")

        def config_value(key):
            if key == "printhost_apikey":
                raise AttributeError(key)
            return {"print_host": test_noagent.BRIDGE}.get(key)
        ctx.config_value = config_value
        self.assertEqual(self.setup(None, ctx)[0].status, "success")
        self.assertEqual([s["host"] for s in plugin._setups.values()], ["127.0.0.1"])


@own_tests
class Presets(test_noagent.Automagic):
    """Automagic and selecting a printer preset that holds a printer's key."""

    def setUp(self):
        super().setUp()
        save_printers()
        self.page = plugin.KobraControlPage()
        self.page.posted = []

    def select(self, key, msg="printer", event=None, **preset):
        self.preset = {"name": "Shop preset", "printer_model": "Anycubic Kobra X", "host_type": "octoprint",
                       "print_host": "127.0.0.1:%d" % self.port, "printhost_apikey": key, **preset}
        with mock.patch.object(plugin, "automagic"):
            self.page.on_lifecycle_event(event or orca.LifecycleEvent.PresetSelected, types.SimpleNamespace(msg=msg))
        return plugin.get_store().effective()["active_printer"]

    def test_the_presets_own_key_is_kept(self):
        plugin.get_store().update({"bridge_enabled": True})
        self.preset.update({"host_type": "octoprint", "print_host": "127.0.0.1:%d" % self.port, "printhost_apikey": key_of(SHOP)})
        self.run_plan()
        self.assertEqual(orca.printer_calls, [])

    def test_a_key_of_no_printer_becomes_the_bridges(self):
        plugin.get_store().update({"bridge_enabled": True})
        self.preset.update({"host_type": "octoprint", "print_host": "127.0.0.1:%d" % self.port, "printhost_apikey": "stale"})
        self.run_plan()
        self.assertEqual(orca.printer_calls, [{"printhost_apikey": plugin.bridge_key()}])

    def test_selecting_the_preset_uses_its_printer(self):
        self.assertEqual(self.select(key_of(SHOP)), "shop1")
        self.assertEqual(plugin._service.target.host, "127.0.0.1")
        self.assertEqual([m for m in self.page.posted if m["type"] == "selection_changed"], [{"type": "selection_changed"}])

    def test_the_ui_thread_never_waits_for_itself(self):
        plugin._queue_on_main = lambda task: None   # OrcaSlicer runs queued calls only after this callback returned
        with mock.patch.object(plugin, "UI_WAIT", 60):
            self.assertEqual(self.select(key_of(SHOP)), "shop1")

    def test_nothing_else_switches_printers(self):
        self.assertEqual(self.select(plugin.bridge_key()), "garage2")
        self.assertEqual(self.select("stale"), "garage2")
        self.assertEqual(self.select(key_of(SHOP), print_host="192.168.1.9"), "garage2")   # not the bridge
        self.assertEqual(self.select(key_of(SHOP), msg="process"), "garage2")
        self.assertEqual(self.select(key_of(SHOP), msg="", event=orca.LifecycleEvent.DeviceSelected), "garage2")
        self.page.on_message({"type": "hello", "id": 1})   # the tab opened again: a printer picked there stays
        self.assertEqual(plugin.get_store().effective()["active_printer"], "garage2")


@own_tests
class DeviceTab(test_device_tab.DeviceTab):
    """The page in the Device tab of a preset that holds a printer's own key."""

    def setUp(self):
        super().setUp()
        save_printers((SHOP, GARAGE), SHOP)
        self.master, self.key = self.key, key_of(SHOP)

    def test_config_holds_no_key(self):
        self.page.posted.clear()
        self.send({"type": "config", "id": 5})
        self.reply(5)
        text = json.dumps(self.got)
        for secret in (self.master, key_of(SHOP), key_of(GARAGE)):
            self.assertNotIn(secret, text)
        self.assertEqual([m for m in self.got if m.get("type") == "config"][-1]["bridge"]["printer_keys"], [])
        tab = [m for m in self.page.posted if m.get("type") == "config"][-1]["bridge"]
        self.assertEqual([k["key"] for k in tab["printer_keys"]], [key_of(SHOP), key_of(GARAGE)])   # the tab still shows them

    def test_refusals_and_the_lockout_stay(self):
        poll = ("POST", "/orca/message", {"type": "lease"})
        self.assertEqual(self.request(*poll)[0], 204)
        self.assertEqual(self.request(*poll, key="")[0], 401)
        self.assertEqual(self.request(*poll, headers={"Origin": "http://evil.example"})[0], 403)   # a right key is not enough
        with mock.patch.object(plugin, "bridge_key", return_value=""):
            self.assertEqual(self.request(*poll)[0], 503)
        plugin.get_store().update({"printers": [GARAGE], "active_printer": GARAGE["id"]})   # Shop removed: its key is wrong
        for _ in range(bridge.WRONG_KEYS_PER_MINUTE):
            self.assertEqual(self.request(*poll)[0], 403)
        self.assertEqual(self.request(*poll, key=self.master)[0], 429)
        self.assertEqual(self.request(*poll, key=key_of(GARAGE))[0], 429)



if __name__ == "__main__":
    unittest.main()
