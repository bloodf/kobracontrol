"""Settings > Printers: several saved printers, one in use. The tab, the printer agent, Print and Send follow it; the
print setup can pick another. Two saved printers here are "127.0.0.1" and "localhost": two connections (two printers
to the plugin) that reach the same FakeKobra. Run: python3 -m unittest tests/test_printers.py -v"""

import os
import sys
import threading
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_plugin  # noqa: F401  (installs the fake orca module first)
from test_plugin import Base, ShowDialog, make_3mf, orca, pa, plugin, wait
import kobra
import settings

A, B = {"id": "a", "name": "Shop", "host": "127.0.0.1", "cloud": ""}, {"id": "b", "name": "Desk", "host": "localhost", "cloud": ""}


class StoreTests(unittest.TestCase):
    def test_no_saved_printers_is_one_printer_as_before(self):
        st = settings.Store()
        st.update({"host": "10.0.0.5", "printer_name": "Mine"})
        cfg = st.effective()
        self.assertEqual((cfg["host"], cfg["printer_name"], cfg["printers"], settings.active(cfg)), ("10.0.0.5", "Mine", [], None))

    def test_the_printer_in_use_stands_for_host_name_and_cloud(self):
        st = settings.Store()
        st.update({"host": "10.0.0.5", "printers": [A, dict(B, host="", cloud="42")], "active_printer": "b"})
        cfg = st.effective()
        self.assertEqual((cfg["host"], cfg["printer_name"], cfg["cloud_printer"]), ("", "Desk", "42"))
        st.update({"active_printer": "a"})
        self.assertEqual((st.effective()["host"], st.effective()["cloud_printer"]), ("127.0.0.1", ""))
        st.update({"active_printer": "gone"})   # not saved: the one printer of host and printer_name again
        self.assertEqual(st.effective()["host"], "10.0.0.5")

    def test_name_and_address_edits_go_to_the_printer_in_use(self):
        st = settings.Store()
        st.update({"host": "10.0.0.5", "printer_name": "Mine", "printers": [A, B], "active_printer": "b"})
        st.update({"printer_name": " Desk  2 ", "host": "10.0.0.9"})
        raw = st.raw()
        self.assertEqual((raw["host"], raw["printer_name"]), ("10.0.0.5", "Mine"))   # the one printer's stay
        self.assertEqual(raw["printers"][1], {"id": "b", "name": "Desk 2", "host": "10.0.0.9", "cloud": ""})
        self.assertEqual(raw["printers"][0], A)
        with self.assertRaises(settings.InvalidSettings):
            st.update({"host": ""})   # a saved printer needs an address or a cloud printer
        self.assertEqual(st.effective()["host"], "10.0.0.9")

    def test_each_saved_printer_keeps_its_own_camera_stream(self):
        st = settings.Store()
        shop = "http://10.0.0.5:8080/?action=stream"
        st.update({"printers": [A, B], "active_printer": "a", "camera_url": shop})
        self.assertEqual(st.effective()["camera_url"], shop)
        self.assertEqual(st.raw()["printers"][0]["camera_url"], shop)
        self.assertNotIn("camera_url", st.raw()["printers"][1])
        desk = "https://cam.example/webcam/?action=stream"
        st.update({"active_printer": "b", "camera_url": desk})
        self.assertEqual(st.effective()["camera_url"], desk)
        self.assertEqual(st.raw()["printers"][0]["camera_url"], shop)
        st.update({"camera_url": ""})
        self.assertEqual(st.effective()["camera_url"], "")
        self.assertNotIn("camera_url", st.raw()["printers"][1])
        self.assertEqual(settings.clean_printers([dict(A, camera_url="file:///etc/passwd")]), None)
        lone = settings.Store()
        lone.update({"host": "10.0.0.5", "camera_url": shop})
        lone.update({"printers": [A, B], "active_printer": "a"})   # the list did not carry the stream; the first keeps it
        self.assertEqual(lone.raw()["printers"][0]["camera_url"], shop)
        self.assertNotIn("camera_url", lone.raw()["printers"][1])

    def test_invalid_lists_are_refused(self):
        for bad in ([A, A], [dict(A, id="")], [dict(A, id="a/b")], [dict(A, host="", cloud="")], [dict(A, cloud="x1")],
                    [dict(A, host="a b")], [A] * 17, "a", [1]):
            self.assertEqual(settings.invalid({"printers": bad}), ["printers"], bad)
        self.assertEqual(settings.clean_printers([dict(A, name="  ")])[0]["name"], settings.DEFAULT_PRINTER_NAME)

    def test_names_are_unique_and_addresses_and_cloud_ids_saved_once(self):
        long = "x" * 56
        got = settings.clean_printers([
            dict(A, id="a", name=""), dict(A, id="b", name="", host="192.0.2.11"), dict(A, id="c", name="anycubic kobra x 2", host="192.0.2.12"),
            dict(A, id="d", name=long, host="192.0.2.13"), dict(A, id="e", name=long.upper(), host="192.0.2.14"),
            dict(A, id="f", name="Dup", host="HTTP://127.0.0.1:80/"), dict(A, id="g", name="Cloud", host="", cloud="42"),
            dict(A, id="h", name="Cloud again", host="", cloud="42"), dict(A, id="i", name="Both", host="192.0.2.12", cloud="7")])
        self.assertEqual([(p["id"], p["name"], p["host"], p["cloud"]) for p in got], [
            ("a", "Anycubic Kobra X", "127.0.0.1", ""), ("b", "Anycubic Kobra X 3", "192.0.2.11", ""),   # "2" is c's
            ("c", "anycubic kobra x 2", "192.0.2.12", ""), ("d", long, "192.0.2.13", ""),
            ("e", "X" * 54 + " 2", "192.0.2.14", ""), ("g", "Cloud", "", "42"), ("i", "Both", "", "7")])
        got = settings.clean_printers([dict(A, id="a", name="Shop"), dict(A, id="b", name="shop", host="192.0.2.11"),
                                       dict(A, id="c", name="Shop 2", host="192.0.2.12")])
        self.assertEqual([p["name"] for p in got], ["Shop", "shop 3", "Shop 2"])   # a later name already taken is left alone

    def test_a_dropped_duplicate_in_use_hands_over_to_the_kept_one(self):
        st = settings.Store()
        st.update({"printers": [A, dict(B, id="c", name="Again", host="HTTP://127.0.0.1")], "active_printer": "c"})
        self.assertEqual((st.effective()["active_printer"], st.effective()["host"]), ("a", "127.0.0.1"))


class CrudTests(unittest.TestCase):
    """PRINTERS-CRUD.md: add, edit and remove saved printers, one case each. The page saves the whole list."""

    def store(self, printers=(A, B), active="a"):
        st = settings.Store()
        st.update({"printers": list(printers), "active_printer": active})
        return st

    def test_add_a_lan_printer(self):
        st = self.store([A])
        st.update({"printers": [A, B]})
        self.assertEqual(st.effective()["printers"], [A, B])
        self.assertEqual(st.effective()["active_printer"], "a")   # adding leaves the printer in use alone

    def test_add_a_duplicate_name_gets_a_unique_one(self):
        st = self.store([A])
        st.update({"printers": [A, dict(B, name="shop")]})
        self.assertEqual([p["name"] for p in st.effective()["printers"]], ["Shop", "shop 2"])

    def test_add_a_duplicate_address_is_saved_once(self):
        st = self.store([A])
        st.update({"printers": [A, dict(B, host="HTTP://127.0.0.1:80/")]})
        self.assertEqual(st.effective()["printers"], [A])

    def test_add_an_invalid_address_is_refused(self):
        self.assertEqual(settings.invalid({"printers": [A, dict(B, host="10.0.0.5 x")]}), ["printers"])
        self.assertEqual(settings.invalid({"printers": [A, dict(B, host="h" * 254)]}), ["printers"])

    def test_edit_name_only(self):
        st = self.store()
        st.update({"printers": [A, dict(B, name="Desk 2")]})
        self.assertEqual(st.effective()["printers"][1], dict(B, name="Desk 2"))

    def test_edit_address_only_of_the_printer_in_use(self):
        st = self.store()
        st.update({"printers": [dict(A, host="192.0.2.50"), B]})
        cfg = st.effective()
        self.assertEqual((cfg["active_printer"], cfg["host"], cfg["printer_name"]), ("a", "192.0.2.50", "Shop"))

    def test_edit_name_and_address_of_a_printer_not_in_use(self):
        st = self.store()
        st.update({"printers": [A, dict(B, name="Far", host="192.0.2.60")]})
        cfg = st.effective()
        self.assertEqual(cfg["printers"][1], dict(B, name="Far", host="192.0.2.60"))
        self.assertEqual((cfg["active_printer"], cfg["host"]), ("a", "127.0.0.1"))

    def test_edit_keeps_the_cloud_printer_id(self):
        cloudy = dict(B, host="", cloud="42")
        st = self.store([A, cloudy], "b")
        st.update({"printers": [A, dict(cloudy, name="Garage")]})
        self.assertEqual(st.effective()["printers"][1], {"id": "b", "name": "Garage", "host": "", "cloud": "42"})
        st.update({"printers": [A, dict(cloudy, name="Garage", host="192.0.2.70")]})   # an address added: the id stays
        self.assertEqual((st.effective()["printers"][1]["cloud"], st.effective()["cloud_printer"]), ("42", "42"))

    def test_renames_lists_old_and_new_names(self):
        before = self.store().effective()
        st = self.store()
        st.update({"printers": [dict(A, name="Big"), dict(B, host="192.0.2.80")]})
        self.assertEqual(settings.renames(before, st.effective()), {"Shop": "Big"})
        one = settings.Store()
        one.update({"host": "192.0.2.5", "printer_name": "Mine"})
        old = one.effective()
        one.update({"printer_name": "Yours"})
        self.assertEqual(settings.renames(old, one.effective()), {"Mine": "Yours"})
        self.assertEqual(settings.renames(before, self.store(active="b").effective()), {})   # a switch is no rename

    def test_remove_a_printer_not_in_use(self):
        st = self.store()
        st.update({"printers": [A]})
        self.assertEqual((st.effective()["printers"], st.effective()["active_printer"]), ([A], "a"))

    def test_remove_the_printer_in_use_hands_over(self):
        st = self.store()
        st.update({"printers": [B], "active_printer": "b"})
        self.assertEqual((st.effective()["host"], st.effective()["printer_name"]), ("localhost", "Desk"))

    def test_remove_the_last_printer_is_the_one_printer_again(self):
        st = self.store()
        st.update({"host": "192.0.2.5"})   # stored on printer a, not the one printer
        st.update({"printers": [], "active_printer": ""})
        cfg = st.effective()
        self.assertEqual((cfg["printers"], settings.active(cfg)), ([], None))

    def test_edits_and_removals_survive_a_restart(self):
        path = os.path.join(self.enterContext(__import__("tempfile").TemporaryDirectory()), "settings.json")
        st = settings.Store(path)
        st.update({"printers": [A, B], "active_printer": "b"})
        st.update({"printers": [dict(B, name="Desk 2", host="192.0.2.90")], "active_printer": "b"})
        cfg = settings.Store(path).effective()
        self.assertEqual((cfg["printers"], cfg["host"], cfg["printer_name"]), ([dict(B, name="Desk 2", host="192.0.2.90")], "192.0.2.90", "Desk 2"))


class Printers(Base):
    def save(self, page, n, **changes):
        guard = settings.printer_guard(plugin.get_store().effective(), full="printers" in changes)
        page.on_message({"type": "save_settings", "id": n, "settings": changes, "printer_guard": guard})
        reply = wait(lambda: next((m for m in page.posted if m.get("type") == "reply" and m.get("id") == n), None))
        self.assertNotIn("error", reply)

    def page(self):
        page = plugin.KobraControlPage()
        page.posted = []
        page.post_message = page.posted.append
        return page

    def test_switching_printers_moves_the_tab_and_releases_the_old_connection(self):
        page, svc = self.page(), plugin._service
        page.on_message({"type": "hello", "id": 1})
        self.save(page, 2, printers=[A, B], active_printer="a")
        wait(lambda: svc.view_for("127.0.0.1") and svc.view_for("127.0.0.1")["connected"])
        gen = svc.generation
        self.save(page, 3, active_printer="b")
        self.assertEqual((svc.target.host, svc.target.name), ("localhost", "Desk"))
        self.assertGreater(svc.generation, gen)   # a command for the old printer is refused as stale
        wait(lambda: "127.0.0.1" not in svc.connections)   # its MQTT session was closed, not leaked
        wait(lambda: svc.view_for("localhost") and svc.view_for("localhost")["connected"])

    def test_editing_the_address_of_the_printer_in_use_moves_the_connection_at_once(self):
        page, svc = self.page(), plugin._service
        self.save(page, 1, printers=[A, B], active_printer="a")
        wait(lambda: svc.view_for("127.0.0.1") and svc.view_for("127.0.0.1")["connected"])
        self.save(page, 2, printers=[dict(A, host="localhost"), dict(B, host="192.0.2.99")])
        self.assertEqual((svc.target.host, svc.target.name), ("localhost", "Shop"))
        wait(lambda: svc.view_for("localhost") and svc.view_for("localhost")["connected"])

    def test_editing_a_printer_not_in_use_leaves_the_connection_alone(self):
        page, svc = self.page(), plugin._service
        self.save(page, 1, printers=[A, B], active_printer="a")
        gen = svc.generation
        self.save(page, 2, printers=[A, dict(B, name="Far", host="192.0.2.98")])
        self.assertEqual(svc.target.host, "127.0.0.1")
        self.assertEqual(svc.generation, gen)

    def test_renaming_a_printer_moves_its_spoolman_links(self):
        page, svc = self.page(), plugin._service
        self.save(page, 1, printers=[A, B], active_printer="a")
        with mock.patch.object(svc, "relink_renamed") as relink:
            self.save(page, 2, printers=[dict(A, name="Big"), B])
            wait(lambda: relink.called)
        self.assertEqual(relink.call_args[0][1], {"Shop": "Big"})

    def test_agent_and_send_follow_the_printer_in_use(self):
        plugin.get_store().update({"printers": [A, B], "active_printer": "b"})
        params = pa.PrinterConnectionParams(dev_id="127.0.0.1", host=self.fake.host, password="1234")
        self.assertEqual(self.agent.connect_printer(params), 0)
        self.assertEqual(self.agent.host, "localhost")
        job = pa.PrintParams(project_name="cube", filename=make_3mf(self.tmp), dev_ip="127.0.0.1")
        self.assertEqual(self.agent._job_host(job), "localhost")
        page = self.page()
        self.save(page, 1, active_printer="a")
        self.assertEqual((self.agent.host, self.agent._job_host(job)), ("127.0.0.1", "127.0.0.1"))

    def test_a_saved_cloud_printer_while_the_cloud_is_off_is_never_a_lan_printer(self):
        """K2: the tab and the agents agree on the printer, and a Save that picks it is not an error."""
        self.connect()
        page = self.page()
        self.save(page, 1, printers=[A, dict(B, host="", cloud="42")], active_printer="b")
        self.assertEqual((plugin.selected_host(), plugin._target(("", "", "")).host), ("cloud:42", "cloud:42"))
        self.assertEqual(plugin._service.target.host, "cloud:42")
        self.assertEqual(self.agent.host, "127.0.0.1")   # attach refused: the agent stays where it was, attached
        self.assertIn(self.agent._on_change, plugin._service.connections["127.0.0.1"].listeners)
        self.assertFalse(self.agent._stop.is_set())
        plugin.get_store().update({"printers": [A, dict(B, cloud="42")]})   # an address too: the LAN one while the cloud is off
        self.assertEqual((plugin.selected_host(), plugin._target(("", "", "")).host), ("localhost", "localhost"))
        plugin.get_store().update({"cloud_enabled": True})
        self.assertEqual((plugin.selected_host(), plugin._target(("", "", "")).host), ("cloud:42", "cloud:42"))

    def test_an_agent_that_cannot_attach_leaves_the_others_and_the_save_alone(self):
        plugin.get_store().update({"printers": [A, B], "active_printer": "a"})
        self.connect()
        other = plugin.KobraAgent()
        other.host = "127.0.0.1"
        plugin._live_agents.add(other)
        self.addCleanup(plugin._live_agents.discard, other)
        with mock.patch.object(other, "attach", side_effect=kobra.KobraError("boom")):
            self.save(self.page(), 1, active_printer="b")
        self.assertEqual(self.agent.host, "localhost")

    def test_device_tab_follows_a_pick_made_while_the_ui_thread_is_busy(self):
        """K4: the agents move as soon as the UI thread is free, not at their next connect."""
        plugin.get_store().update({"printers": [A, B], "active_printer": "a"})
        self.connect()
        late = []
        plugin._queue_on_main = late.append
        with mock.patch.object(plugin, "UI_WAIT", 0.05):
            self.assertTrue(plugin.use_printer("b"))
        self.assertEqual(self.agent.host, "127.0.0.1")
        for task in late:
            task()
        self.assertEqual(self.agent.host, "localhost")

    def test_presence_names_every_saved_lan_printer(self):
        """X6: Spooler learns each printer's address and the name its Spoolman links use."""
        plugin.get_store().update({"printers": [dict(A, host="http://127.0.0.1"), B, dict(B, id="c", name="Far", host="", cloud="42")],
                                   "active_printer": "a"})
        self.assertEqual(plugin.presence_locations(), [{"host": "http://127.0.0.1", "name": "Shop"}, {"host": "localhost", "name": "Desk"}])
        plugin.get_store().update({"printers": [], "host": "192.0.2.5", "printer_name": "Mine"})
        self.assertEqual(plugin.presence_locations(), [{"host": "192.0.2.5", "name": "Mine"}])
        plugin.get_store().update({"printer_name": "  My   Kobra "})
        self.assertEqual(plugin.presence_locations(), [{"host": "192.0.2.5", "name": "My Kobra"}])
        plugin.get_store().update({"host": ""})
        plugin._service.target = None
        self.assertEqual(plugin.presence_locations(), [])

    def test_no_saved_printers_sends_where_the_job_says(self):
        job = pa.PrintParams(project_name="cube", filename=make_3mf(self.tmp), dev_ip="127.0.0.1")
        self.agent.host = "localhost"
        self.assertEqual(self.agent._job_host(job), "127.0.0.1")

    def test_quick_adds_list_known_and_found_printers(self):
        svc = plugin._service
        svc.search = lambda: [("192.168.1.20", {}), ("127.0.0.1", {})]
        svc.target = types.SimpleNamespace(host="127.0.0.1")
        found = svc.cmd_printers_found()
        self.assertEqual([f["host"] for f in found], ["127.0.0.1", "192.168.1.20"])


class PrintSetupPicksAPrinter(ShowDialog, Base):
    def test_picking_another_printer_sends_the_job_there(self):
        plugin.get_store().update({"printers": [A, B], "active_printer": "a", "remember_print_options": True})
        self.connect()
        posted = []

        def create_window(html, on_message=None, on_submit=None, **kw):
            on_message({"ready": True})
            w = types.SimpleNamespace(is_open=lambda: True, close=lambda: None, post=posted.append)

            def answer():
                on_message({"printer": "b"})
                page = wait(lambda: next((p["page"] for p in posted if "page" in p), None), 20)
                on_submit({"trays": page["trays"], "options": {}, "remember": True})
            threading.Thread(target=answer, daemon=True).start()
            return w
        params = pa.PrintParams(project_name="cube", filename=make_3mf(self.tmp), ams_mapping="[0]", dev_ip="127.0.0.1",
                                ams_mapping_info='[{"sourceColor": "#FF0000FF", "filamentType": "PLA"}]')
        with mock.patch.object(plugin, "DIALOG_REFRESH", 0.1), mock.patch.object(orca.host.ui, "create_window", create_window):
            code = self.agent.start_local_print(params, None, lambda: False)
        self.assertEqual(code, 0)
        page = next(p["page"] for p in posted if "page" in p)
        self.assertEqual((page["printer"]["host"], page["printer"]["name"], page["printer"]["id"]), ("localhost", "Desk", "b"))
        self.assertEqual([c["id"] for c in page["printer"]["choices"]], ["a", "b"])
        wait(lambda: self.sent("print", "start"))
        cfg = plugin.get_store().effective()
        self.assertEqual(cfg["active_printer"], "b")   # the pick is remembered
        self.assertIn("localhost", cfg["print_memory"])   # the options were remembered for the printer it went to

    def test_an_answer_for_the_printer_switched_away_from_sends_nothing(self):
        plugin.get_store().update({"printers": [A, B], "active_printer": "a"})
        self.connect()
        posted = []

        def create_window(html, on_message=None, on_submit=None, **kw):
            on_message({"ready": True})
            w = types.SimpleNamespace(is_open=lambda: True, close=lambda: None, post=posted.append)

            def answer():
                on_message({"printer": "b"})
                page = wait(lambda: next((p["page"] for p in posted if "page" in p), None), 20)
                on_submit({"trays": page["trays"], "options": {}, "printer": "a"})   # built for the old printer
            threading.Thread(target=answer, daemon=True).start()
            return w
        params = pa.PrintParams(project_name="cube", filename=make_3mf(self.tmp), ams_mapping="[0]",
                                ams_mapping_info='[{"sourceColor": "#FF0000FF", "filamentType": "PLA"}]')
        with mock.patch.object(plugin, "DIALOG_REFRESH", 0.1), mock.patch.object(orca.host.ui, "create_window", create_window):
            code = self.agent.start_local_print(params, None, lambda: False)
        self.assertEqual((code, self.fake.uploads), (plugin.ERR_LP_PUBLISH, []))

    def test_a_pick_not_reachable_yet_is_made_once_and_only_its_page_retried(self):
        """K5: Print setup's pick is saved once; the dialog only builds the new printer's page again until it answers."""
        plugin.get_store().update({"printers": [A, B], "active_printer": "a"})
        picks, built, posted, closed = [], [], [], [False]

        def rebuild(host):
            built.append(host)
            if len(built) < 3:
                raise kobra.KobraError("not yet")
            return {"printer": {"host": host}}, {"slots": [], "state": "idle"}

        def create_window(html, on_message=None, on_close=None, **kw):
            on_message({"ready": True})
            on_message({"printer": "b"})

            def answer():
                wait(lambda: any("page" in p for p in posted), 20)
                closed[0] = True
            threading.Thread(target=answer, daemon=True).start()
            return types.SimpleNamespace(is_open=lambda: not closed[0], close=lambda: None, post=posted.append)
        with mock.patch.object(plugin, "DIALOG_REFRESH", 0.05), mock.patch.object(orca.host.ui, "create_window", create_window), \
                mock.patch.object(plugin, "use_printer", side_effect=lambda pid: picks.append(pid) or True):
            plugin._show_print_dialog({"printer": {"host": "127.0.0.1"}}, "127.0.0.1", lambda: False, {"slots": [], "state": "idle"},
                                      rebuild)
        self.assertEqual(picks, ["b"])
        self.assertEqual(len(built), 3)

    def test_dialog_lists_no_choices_without_saved_printers(self):
        self.connect()
        _, data, _ = self.show({"cancelled": True})
        self.assertEqual(data["printer"]["choices"], [])


if __name__ == "__main__":
    unittest.main()
