"""Kobra Control with OrcaSlicer's printer agents off: Kobra print setup (slicing pipeline) + the upload bridge,
Automagic's preset setup, and Sync to project. Fake orca host and fake slicing ctx, FakeKobra on 127.0.0.1.
Run: python3 -m unittest tests/test_noagent.py -v"""

import os
import sys
import time
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import test_plugin  # noqa: E402  (installs the fake orca module first)
from test_service import ACE0, wait  # noqa: E402
import fake_orca  # noqa: E402
import plugin  # noqa: E402
import printsetup  # noqa: E402

orca = test_plugin.orca
BRIDGE = "127.0.0.1:8765"
GCODE = """; HEADER_BLOCK_START
; estimated printing time (normal mode) = 1h 2m 3s
; HEADER_BLOCK_END
G90
M83
G1 X1 E1
; filament used [mm] = 1000.00,0.00
; filament used [g] = 3.00,0.00
; CONFIG_BLOCK_START
; filament_type = PLA;PETG
; filament_colour = #FF0000;#0000FF
; CONFIG_BLOCK_END
"""


def gcode_file(folder, text=GCODE):
    path = os.path.join(folder, "cube.gcode")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


def slicing_ctx(path, host="OctoPrint", print_host=BRIDGE, cancelled=lambda: False):
    values = {"print_host": print_host}
    return types.SimpleNamespace(step=orca.slicing.Step.psGCodePostProcess, host=host, gcode_path=path,
                                 output_name="cube.gcode", config_value=values.get, cancelled=cancelled)


class Marker(unittest.TestCase):
    def setUp(self):
        test_plugin.isolate(self)
        self.addCleanup(plugin._setups.clear)

    def test_round_trip_in_the_gcode(self):
        import tempfile
        path = gcode_file(tempfile.mkdtemp())
        with open(path, "a") as f:
            f.write(printsetup.setup_line({"id": "abc"}))
        self.assertEqual(printsetup.read_setup(path), {"id": "abc"})
        self.assertIsNone(printsetup.read_setup(gcode_file(tempfile.mkdtemp())))

    def test_a_choice_is_taken_once_and_only_while_fresh(self):
        key = plugin.keep_setup({"host": "h"})
        self.assertIsNone(plugin.take_setup({"id": "another session's"}))
        self.assertEqual(plugin.take_setup({"id": key})["host"], "h")
        self.assertIsNone(plugin.take_setup({"id": key}))   # a second upload of the same file waits for Start
        old = plugin.keep_setup({"host": "h"})
        plugin._setups[old]["at"] -= plugin.SETUP_TTL + 1
        self.assertIsNone(plugin.take_setup({"id": old}))
        self.assertIsNone(plugin.take_setup(None))

    def test_gcode_summary_reads_the_used_filaments(self):
        import tempfile
        plate = printsetup.gcode_summary(gcode_file(tempfile.mkdtemp()))
        self.assertEqual(plate["seconds"], 3723)
        self.assertEqual(plate["grams"], 3.0)
        self.assertEqual(plate["filaments"], {0: {"type": "PLA", "colour": "#FF0000", "grams": 3.0}})   # PETG unused


class PrintSetup(test_plugin.Base):
    """Print and Send in print-host mode: the pipeline step, then OrcaSlicer's upload to the bridge."""

    def setUp(self):
        super().setUp()
        self.addCleanup(plugin._setups.clear)
        self.fake.reply("file", "listLocal", {"records": []}, code=200)
        self.connect()
        self.path = gcode_file(self.tmp)
        self.booked = []
        self.enterContext(mock.patch.object(plugin._service, "remember_job",
                                            lambda *a, **k: self.booked.append((a, k))))

    def setup(self, answer=None, ctx=None):
        """Run Kobra print setup with the window answering `answer` (a callable gets the page data)."""
        plugin.get_store().update({"print_dialog": answer is not None})
        windows = []

        def create_window(html, on_message=None, on_submit=None, **kw):
            data = test_plugin.json.loads(test_plugin.re.search(r'id="kobra-boot">(.*?)</script>', html, test_plugin.re.S).group(1))["data"]
            windows.append(data)
            return fake_orca.FakeWindow(on_message, on_submit, answer(data) if callable(answer) else answer)
        with mock.patch.object(orca.host.ui, "create_window", create_window):
            result = plugin.KobraPrintSetup().execute(ctx or slicing_ctx(self.path))
        return result, windows

    def upload(self, start=True):
        return plugin._bridge_upload(self.path, "cube.gcode", 1, start)

    def test_print_maps_the_chosen_slot_starts_and_books(self):
        result, windows = self.setup(lambda d: {"trays": {"0": d["slots"][3]["tray"]}})
        self.assertEqual(result.status, "success", result.message)
        self.assertEqual([(f["index"], f["type"]) for f in windows[0]["filaments"]], [(0, "PLA")])
        self.assertIsNotNone(printsetup.read_setup(self.path))
        self.assertEqual(self.upload(), {"name": "cube.gcode"})
        start = wait(lambda: self.sent("print", "start"))[0]["data"]
        self.assertEqual([m["ams_index"] for m in start["ams_settings"]["ams_box_mapping"]], [3])   # no Start in the tab
        self.assertEqual(self.fake.uploads[-1]["filename"], "cube.gcode")
        (filename, used, filaments), opts = self.booked[0]
        self.assertEqual((filename, used, filaments), ("cube.gcode", {0: 3}, [{"index": 0, "weight": 3.0}]))
        self.assertIsNone(plugin._service.bridge_pending_for(self.fake.host))

    def purge_job(self, report=True, url="http://127.0.0.1:7912", tool=0):
        self.path = gcode_file(self.tmp, GCODE + (
            "; printer_model = Anycubic Kobra X\n; total filament change = 1\n; filament_density = 1.24,1.24\n"
            "; filament_diameter = 1.75,1.75\n; FLUSH_START\n;;; G1 E100 F300\nT%d ; inline\n; FLUSH_END\n" % tool))
        svc = plugin._service
        opts = dict(svc.job_options(self.fake.host), spoolman_url=url, spoolman_report_usage=report)
        return mock.patch.object(svc, "job_options", return_value=opts)

    def test_purge_is_added_only_to_the_chosen_spool_from_the_actual_slice(self):
        with self.purge_job():
            result, windows = self.setup(lambda d: {"trays": {"0": d["slots"][3]["tray"]}, "book_purge": True,
                                                    "weights": {"0": 999}, "purge": [{"tool": 0, "grams": 999}]})
            self.assertEqual(result.status, "success", result.message)
            estimate = windows[0]["job"]["kobra_x"]
            self.assertTrue(estimate["bookable"])
            self.assertEqual(self.upload(), {"name": "cube.gcode"})
            self.assertEqual(len(self.booked), 1)
            (_, mapping, filaments), _ = self.booked[0]
            self.assertEqual(mapping, {0: 3})
            self.assertEqual(filaments, [{"index": 0, "weight": 3 + estimate["purge"][0]["grams"]}])
            self.assertIsNone(plugin.take_setup(printsetup.read_setup(self.path)))

    def test_purge_needs_explicit_consent_and_a_mapped_destination_kobra_control_books(self):
        for opts, answer, offered in (({}, {}, True), ({}, {"book_purge": 1}, True),
                                      ({"report": False}, {"book_purge": True}, False),
                                      ({"url": ""}, {"book_purge": True}, False),
                                      ({"tool": 1}, {"book_purge": True}, False)):
            with self.subTest(opts=opts, answer=answer), self.purge_job(**opts):
                result, windows = self.setup(answer)
                self.assertEqual(result.status, "success", result.message)
                self.assertEqual(windows[0]["job"]["kobra_x"]["bookable"], offered)
                self.assertEqual(plugin.take_setup(printsetup.read_setup(self.path))["weights"], {0: 3.0})

    def test_switching_to_another_model_drops_the_purge_choice(self):
        svc = plugin._service
        data, names = svc.print_snapshot(self.fake.host)
        other = dict(data, mode_id="20024", model="Anycubic Kobra S1")

        def switch(page, host, cancel_fn, snapshot, build):
            self.assertTrue(page["job"]["kobra_x"]["bookable"])
            with mock.patch.object(svc, "print_snapshot", return_value=(other, names)):
                next_page, latest = build("127.0.0.2")
            self.assertFalse(next_page["job"]["kobra_x"]["bookable"])
            return {"book_purge": True}, latest

        with self.purge_job(), mock.patch.object(plugin, "_show_print_dialog", switch):
            result, _ = self.setup({})
            self.assertEqual(result.status, "success", result.message)
            self.assertEqual(plugin.take_setup(printsetup.read_setup(self.path))["weights"], {0: 3.0})

    def test_send_uploads_only(self):
        self.assertEqual(self.setup({}).__getitem__(0).status, "success")
        self.assertEqual(self.upload(start=False), {"name": "cube.gcode"})
        time.sleep(0.3)
        self.assertEqual((self.sent("print", "start"), self.booked, plugin._setups), ([], [], {}))   # the choice is dropped

    def test_export_is_left_alone(self):
        for host in ("File", ""):
            result, windows = self.setup({}, slicing_ctx(self.path, host=host))
            self.assertEqual((result.status, windows), ("skipped", []))
        with open(self.path) as f:
            self.assertEqual(f.read(), GCODE)

    def test_the_agents_print_is_left_to_the_agent(self):
        ctx = slicing_ctx(self.path)
        ctx.config_value = {"print_host": BRIDGE, "printer_agent": "kobracontrol"}.get
        result, windows = self.setup({}, ctx)
        self.assertEqual((result.status, windows), ("skipped", []))

    def test_another_print_host_is_left_alone(self):
        result, windows = self.setup({}, slicing_ctx(self.path, print_host="http://192.0.2.7"))
        self.assertEqual((result.status, windows), ("skipped", []))

    def test_cancel_sends_nothing(self):
        result, _ = self.setup({"cancelled": True})
        self.assertEqual(result.status, "failure")
        self.assertIn("cancelled", result.message)
        self.assertIsNone(printsetup.read_setup(self.path))
        self.assertEqual((self.fake.uploads, plugin._setups), ([], {}))

    def test_without_the_window_the_loaded_slots_print_in_order(self):
        result, windows = self.setup(None)
        self.assertEqual((result.status, windows), ("success", []))
        self.upload()
        start = wait(lambda: self.sent("print", "start"))[0]["data"]
        self.assertEqual(start["ams_settings"]["ams_box_mapping"][0]["ams_index"], 0)

    def test_an_upload_without_print_setup_still_waits_for_start(self):
        result = self.upload()
        self.assertTrue(result["pending"])
        time.sleep(0.3)
        self.assertEqual(self.sent("print", "start"), [])

    def test_a_busy_printer_refuses_at_the_upload(self):
        self.setup({})
        with mock.patch.object(plugin._service, "_job_mapping", side_effect=plugin.kobra.KobraError("the printer is printing")):
            with self.assertRaises(plugin.bridge.Refused) as e:
                self.upload()
        self.assertEqual(e.exception.status, 502)


class Automagic(test_plugin.Base):
    """A Kobra printer preset with no print host is pointed at the bridge, its process preset runs Kobra print setup."""

    def setUp(self):
        super().setUp()
        self.addCleanup(plugin.stop_bridge)
        self.port = test_plugin.free_port()
        plugin.get_store().update({"bridge_port": self.port})
        self.preset = {"name": "Anycubic Kobra X 0.4 nozzle", "printer_model": "Anycubic Kobra X", "print_host": ""}
        self.enterContext(mock.patch.object(orca.host, "preset_bundle", lambda: self.bundle()))
        orca.printer_calls.clear()
        orca.process_calls.clear()
        plugin._bridge_done.clear()
        plugin._pipeline_done.clear()

    def bundle(self):
        p = self.preset
        preset = types.SimpleNamespace(name=p["name"], config_value=p.get)
        return types.SimpleNamespace(current_printer_preset=lambda: preset, current_process_preset=lambda: preset,
                                     full_config_value=p.get)

    def run_plan(self):
        plan = plugin.bridge_plan()
        if plan:
            with mock.patch.object(orca.host.preset.printer, "begin_update", self.printer_tx):
                plugin.apply_bridge_plan(plan)
        return plan

    def printer_tx(self, name):
        calls = orca.printer_calls

        class Tx:
            target_name, values = self.preset["name"], {}

            def set(tx, k, v):
                tx.values = {**tx.values, k: v}

            def commit(tx):
                calls.append(tx.values)
        return Tx()

    def test_empty_preset_points_at_the_bridge(self):
        self.assertTrue(self.run_plan())
        self.assertEqual(orca.printer_calls, [{"host_type": "octoprint", "print_host": "127.0.0.1:%d" % self.port,
                                               "printhost_apikey": plugin.bridge_key()}])   # no Printer Agent to clear
        self.assertEqual(orca.process_calls[-1][1], {"slicing_pipeline_plugin": '"Kobra print setup"'})
        self.assertTrue(plugin.get_store().effective()["bridge_enabled"])
        self.assertIsNotNone(plugin._bridge)
        self.assertIsNone(self.run_plan())   # once per preset per session

    def test_a_bridge_turned_off_stays_off(self):
        self.run_plan()
        plugin.get_store().update({"bridge_enabled": False})
        self.preset.update({"print_host": "127.0.0.1:%d" % self.port})
        plugin.bridge_plan()   # the same preset selected again
        self.assertFalse(plugin.get_store().effective()["bridge_enabled"])

    def test_another_process_preset_meanwhile_is_left_alone(self):
        plan = plugin.bridge_plan()

        class Moved:
            target_name = "Other process"

            def set(self, k, v):
                raise AssertionError("written into another preset")
        with mock.patch.object(orca.host.preset.process, "begin_update", lambda name: Moved()), \
                mock.patch.object(orca.host.preset.printer, "begin_update", self.printer_tx):
            plugin.apply_bridge_plan(plan)
        self.assertNotIn(self.preset["name"], plugin._pipeline_done)   # tried again at the next selection

    def test_another_host_or_agent_is_left_alone(self):
        for extra in ({"print_host": "192.168.1.9"}, {"printer_agent": "kobracontrol"}, {"printer_agent": "moonraker"},
                      {"printer_model": "Snapmaker U1", "name": "Snapmaker U1"}):
            self.preset.update(extra)
            self.assertIsNone(plugin.bridge_plan(), extra)
            self.preset = {"name": "Anycubic Kobra X 0.4 nozzle", "printer_model": "Anycubic Kobra X", "print_host": ""}
        self.assertEqual((orca.printer_calls, orca.process_calls), ([], []))
        self.assertFalse(plugin.get_store().effective()["bridge_enabled"])

    def test_a_bridge_turned_off_stays_off_in_a_new_session(self):
        """A preset already on the bridge, the bridge off in Settings, a new session (Automagic's memory is per
        process): the user's switch decides."""
        plugin.get_store().update({"bridge_enabled": False})
        self.preset.update({"host_type": "octoprint", "print_host": "127.0.0.1:%d" % self.port,
                            "printhost_apikey": plugin.bridge_key()})
        plugin._bridge_done.clear()
        plugin.bridge_plan()
        self.assertFalse(plugin.get_store().effective()["bridge_enabled"])
        self.assertIsNone(plugin._bridge)

    def test_a_key_that_cant_be_saved_is_not_a_port_error(self):
        plugin.get_store().update({"bridge_enabled": True})
        with mock.patch.object(plugin, "bridge_key", side_effect=PermissionError(13, "Permission denied")):
            plugin.sync_bridge()
        self.assertIsNone(plugin._bridge)
        self.assertIn("API key could not be saved", plugin.bridge_state()["error"])
        self.assertNotIn("port", plugin.bridge_state()["error"])

    def test_bridge_state_reads_the_bridge_once(self):
        """stop_bridge() on another thread may clear _bridge between two reads: bridge_state reads it once."""
        import ast
        import inspect
        tree = ast.parse(inspect.getsource(plugin.bridge_state).strip())
        self.assertEqual(sum(isinstance(n, ast.Name) and n.id == "_bridge" for n in ast.walk(tree)), 1)
        plugin.get_store().update({"bridge_enabled": True})
        plugin.sync_bridge()
        state = plugin.bridge_state()
        self.assertEqual((state["running"], state["port"]), (True, plugin._bridge.port))

    def test_a_saved_bridge_preset_loses_its_printer_agent(self):
        """A preset saved on the bridge with a Printer Agent (moonraker, kobracontrol): OrcaSlicer runs that agent with
        printer agents off too, and a Moonraker one polls the bridge without a key. Cleared when it is selected."""
        plugin.get_store().update({"bridge_enabled": True})
        for agent in ("moonraker", "kobracontrol"):
            plugin._bridge_done.clear()
            orca.printer_calls.clear()
            self.preset = {"name": "My Kobra X", "printer_model": "Anycubic Kobra X", "host_type": "octoprint",
                           "print_host": "127.0.0.1:%d" % self.port, "printhost_apikey": plugin.bridge_key(),
                           "printer_agent": agent}
            page = plugin.KobraControlPage()
            page.posted = []
            event = types.SimpleNamespace(msg="printer")
            plans = []
            with mock.patch.object(plugin, "apply_bridge_plan", plans.append):
                page.on_lifecycle_event(orca.LifecycleEvent.PresetSelected, event)   # a preset switch
                wait(lambda: plans)
            with mock.patch.object(orca.host.preset.printer, "begin_update", self.printer_tx):
                plugin.apply_bridge_plan(plans[0])
            self.assertEqual(orca.printer_calls, [{"printer_agent": ""}], agent)

    def test_bridge_off_preserves_printer_agent_on_bridged_preset(self):
        plugin.get_store().update({"bridge_enabled": False})
        plugin._bridge_done.clear()
        orca.printer_calls.clear()
        self.preset = {"name": "My Kobra X", "printer_model": "Anycubic Kobra X", "host_type": "octoprint",
                       "print_host": "127.0.0.1:%d" % self.port, "printhost_apikey": plugin.bridge_key(),
                       "printer_agent": "kobracontrol"}
        self.assertIsNone(plugin.bridge_plan())
        self.assertIsNone(plugin.bridge_plan())
        self.assertFalse(plugin.get_store().effective()["bridge_enabled"])
        self.assertIsNone(plugin._bridge)
        self.assertEqual(orca.printer_calls, [])

    def test_preset_on_the_bridge_already_only_adds_the_pipeline(self):
        plugin.get_store().update({"bridge_enabled": True})
        self.preset.update({"host_type": "octoprint", "print_host": "127.0.0.1:%d" % self.port,
                            "printhost_apikey": plugin.bridge_key(), "slicing_pipeline_plugin": "Other"})
        self.run_plan()
        self.assertEqual(orca.printer_calls, [])
        self.assertEqual(orca.process_calls[-1][1], {"slicing_pipeline_plugin": "Other;\"Kobra print setup\""})


class SyncToProject(test_plugin.Base):
    """Sync to project: every loaded slot (ACE and spool holder), empty ones skipped, never a project slot deleted."""

    def setUp(self):
        super().setUp()
        self.connect()
        plugin._service.set_target(plugin._target())   # what the tab's hello does
        plugin._service.wait_located(10)
        orca.filament_calls.clear()
        self.reads = {"presets": [], "label": "Anycubic Kobra X", "users": [], "own": [], "available": None,
                      "project": [{"preset": "Generic PLA @System", "colour": "#FFFFFF"}] * 4}

    def sync(self, host=None):
        with mock.patch.object(orca, "host", host or orca.host):
            return plugin.sync_to_project(plugin._service, self.reads)

    def test_loaded_slots_in_print_order_and_colours_by_hand_on_2_5(self):
        class Tx:
            def __init__(tx, slot, name):
                tx.slot, tx.name = slot, name

            def set(tx, key, value):
                raise ValueError("filament_colour is not a filament preset setting")

            def commit(tx):
                orca.filament_calls.append((tx.slot, tx.name))
        with mock.patch.object(orca.host.preset.filament, "begin_update", Tx):
            result = self.sync()
        # the 3rd ACE slot is empty: project slots 1-3 are the loaded PLA, PETG, PLA; slot 4 is left alone
        self.assertEqual([(n, "PETG" in name) for n, name in orca.filament_calls], [(1, False), (2, True), (3, False)])
        self.assertEqual(result["severity"], "warn")   # a note, never an error's tone
        self.assertTrue(result["text"])

    def test_tools_host_adds_slots_and_sets_colours(self):
        calls = []
        tools = types.SimpleNamespace(call=lambda name, args=None: calls.append((name, args)))
        host = types.SimpleNamespace(**{**vars(orca.host), "tools": tools})
        self.reads["project"] = self.reads["project"][:1]
        result = self.sync(host)
        self.assertEqual([c for c in calls if c[0] == "filament_add"], [("filament_add", None)] * 2)
        self.assertIn(("filament_set_colour", {"filament_slot": 1, "colour": "#FF0000"}), calls)
        self.assertNotIn("filament_delete", [c[0] for c in calls])
        self.assertEqual(result["severity"], "ok")

    def test_page_message_replies_and_notifies(self):
        page = plugin.KobraControlPage()
        page.posted = []
        orca.notifications.clear()
        with mock.patch.object(plugin, "sync_reads", lambda: self.reads):
            page.on_message({"type": "sync_project", "id": 9})
        reply = wait(lambda: next((m for m in page.posted if m.get("id") == 9), None))
        self.assertIn(reply["result"]["severity"], ("ok", "warn"))
        self.assertTrue(orca.notifications)

    def test_script_runs_off_the_ui_thread(self):
        with mock.patch.object(plugin, "sync_reads", lambda: self.reads):
            result = plugin.SyncSlotsToProject().execute()
        self.assertEqual(result.status, "success", result.message)

    def test_disconnected_printer_is_said(self):
        with mock.patch.object(plugin._service, "view_for", lambda host: None):
            with self.assertRaises(plugin.kobra.KobraError):
                self.sync()


class Requirements(unittest.TestCase):
    def test_printer_agents_not_seen_is_optional(self):
        import checkup
        out = checkup.printer_agents_check(types.SimpleNamespace(agent_seen=False))
        self.assertEqual(out[0]["state"], checkup.OFF)


if __name__ == "__main__":
    unittest.main()


class OtherAgentNote(unittest.TestCase):
    """The page's "this preset uses another printer agent" note: a Kobra preset with printer agents on only."""

    def setUp(self):
        test_plugin.isolate(self)
        saved = (plugin._agent_seen, dict(plugin._last_setup))

        def restore():
            plugin._agent_seen = saved[0]
            plugin._last_setup.clear()
            plugin._last_setup.update(saved[1])
        self.addCleanup(restore)

    def note(self, agent, kobra, agents_on, browser=False):
        plugin._last_setup.clear()
        plugin._last_setup.update({"kobra": kobra})
        plugin._agent_seen = agents_on
        target = types.SimpleNamespace(preset_agent=agent)
        with mock.patch.object(orca.host, "selected_printer", lambda: {"agent": ""}, create=True):
            return plugin.other_agent(target, browser)

    def test_a_snapmaker_preset_is_none_of_kobras_business(self):
        self.assertEqual(self.note("snapmaker", kobra=False, agents_on=True), "")
        self.assertEqual(self.note("snapmaker", kobra=False, agents_on=False), "")

    def test_with_printer_agents_off_the_agent_field_is_ignored(self):
        self.assertEqual(self.note("moonraker", kobra=True, agents_on=False), "")
        self.assertEqual(self.note("moonraker", kobra=True, agents_on=False, browser=True), "")

    def test_a_kobra_preset_on_another_agent_with_agents_on(self):
        self.assertEqual(self.note("moonraker", kobra=True, agents_on=True), "moonraker")
        self.assertEqual(self.note("moonraker", kobra=True, agents_on=True, browser=True), "moonraker")
        self.assertEqual(self.note("kobracontrol", kobra=True, agents_on=True), "")
        self.assertEqual(self.note("", kobra=True, agents_on=True), "")


class AgentsAndTheBridge(unittest.TestCase):
    def test_the_kobracontrol_agent_never_talks_to_the_bridge_port(self):
        """OrcaSlicer creates the preset's printer agent with printer agents off too (GUI_App::switch_printer_agent).
        The kobracontrol agent takes only the host of print_host, never its port, so a preset on the bridge never makes
        it poll 127.0.0.1:8765 (Kobra's printer ports are its own). Only a Moonraker-type agent would; Automagic
        clears the Printer Agent of a preset on the bridge, and the bridge answers such polls with 404."""
        self.assertEqual(plugin.host_of("127.0.0.1:%d" % plugin.bridge.DEFAULT_PORT), "127.0.0.1")
        self.assertEqual(plugin.host_of("http://localhost:%d/" % plugin.bridge.DEFAULT_PORT), "localhost")


class TpuWithoutAgents(unittest.TestCase):
    def test_tpu_from_the_spool_holder_or_the_ace_is_not_refused(self):
        """#132, printer agents off: Kobra print setup and the bridge have no AMS rule of OrcaSlicer's. A TPU
        filament takes a TPU slot (a "TPU 95A" spool is the same family: a variant to confirm, not a refusal)."""
        import ace
        holder = {"id": -1, "slots": [{"index": 0, "status": 5, "type": "TPU 95A", "color": [33, 39, 33]}]}
        box = {"id": 0, "slots": [{"index": 0, "status": 5, "type": "TPU", "color": [0, 0, 0]}]}
        mode = ace.detect_filament_mode([box, holder])
        slots = ace.aggregate_slots([box, holder], mode)[0]
        for slot in slots:
            fil = [{"index": 0, "type": "TPU", "colour": "#212721"}]
            blocking, warnings, _ = printsetup.check(fil, slots, mode, {0: ace.tray_id(slot)})
            self.assertEqual(blocking, [], slot)
            printsetup.refuse_other_material([ace.tray_id(slot)], [{"type": "TPU", "colour": "#212721"}], slots, mode)
