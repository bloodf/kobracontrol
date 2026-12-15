"""FullSpectrum's mixed ("virtual") filaments: a virtual slot has no spool and no tray of its own and prints through its
physical components, whose grams already hold its share (purge included). Four physical filaments 1..4 and two virtual
ones, 5 = (1,3) and 6 = (3,4); the slice used 13.5, 0, 14 and 9.7 g. Everything is judged by filament index (the slice's
own evidence) and by tray id, never by the total, a recipe, a name or a colour. Offline: fake slots, fake host, no printer.
Run: python3 -m unittest tests/test_mixed_filament.py -v"""

import json
import os
import sys
import tempfile
import types
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import test_plugin  # noqa: E402,F401  (installs the fake orca module first)
from test_edges_plugin import FPreset, PluginCase  # noqa: E402
import ace  # noqa: E402
import kobra  # noqa: E402
import plugin  # noqa: E402
import printsetup as ps  # noqa: E402
import projectsync  # noqa: E402

MODE = "ace_direct"
SLOTS = [{"global_index": g, "box_id": 0, "box_pos": 1, "index": g, "status": 5, "type": "PLA",
          "color": [40 * g, 20, 200 - 40 * g], "usable": True} for g in range(4)]
TRAY = {s["global_index"]: ace.tray_id(s) for s in SLOTS}
GRAMS = {0: 13.5, 2: 14.0, 3: 9.7}   # filament index: grams, purge included; filament 2 (index 1) is unused
FLAGS = "0,0,0,0,1,1"

GCODE = """; HEADER_BLOCK_START
; filament: 1,3,4
; HEADER_BLOCK_END
G1 X1
; filament used [mm] = 4500.00, 0.00, 4600.00, 3200.00
; filament used [g] = 13.50, 0.00, 14.00, 9.70
; filament_type = PLA;PLA;PLA;PLA;PLA;PLA
; filament_colour = #FF0000;#00FF00;#0000FF;#FFFF00;#AA5500;#00AAAA
; filament_is_mixed = {flags}
; filament_mixed_components = ;;;;1,3;3,4
"""


def gcode(tmp, text=GCODE, **kw):
    path = os.path.join(tmp, "plate_1.gcode")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text.format(flags=kw.pop("flags", FLAGS)) if "{flags}" in text else text)
    return path


def sliced_3mf(tmp, filaments, flags=("0", "0", "0", "0", "1", "1")):
    """A sliced .3mf; filaments: [(id, grams)]; flags: its project's filament_is_mixed, None for a project without it."""
    path = os.path.join(tmp, "mixed.3mf")
    items = "".join('<filament id="%d" type="PLA" color="#%02X0000" used_g="%s" used_m="1"/>' % (n, n, g) for n, g in filaments)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("Metadata/slice_info.config", '<config><plate><metadata key="index" value="1"/>'
                   '<metadata key="prediction" value="600"/><metadata key="weight" value="%s"/>%s</plate></config>'
                   % (sum(g for _, g in filaments if _ <= 4), items))
        if flags is not None:
            z.writestr("Metadata/project_settings.config", json.dumps({"filament_is_mixed": list(flags)}))
    return path


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)


class Slice(Tmp):
    """The slice's physical evidence, by index."""

    def test_gcode_keeps_the_used_physical_filaments_with_their_own_grams(self):
        plate = ps.gcode_summary(gcode(self.tmp.name))
        self.assertEqual(plate["virtual"], [4, 5])
        self.assertEqual({i: f["grams"] for i, f in plate["filaments"].items()}, GRAMS)   # not 1, 4 or 5; 14 once, not twice
        self.assertEqual(plate["grams"], 37.2)

    def test_gcode_without_a_used_line_for_the_last_filament_or_without_weights(self):
        short = GCODE.replace("13.50, 0.00, 14.00, 9.70", "13.50, 0.00, 14.00").replace("; filament: 1,3,4", "; filament: 1,3")
        plate = ps.gcode_summary(gcode(self.tmp.name, short))   # a missing trailing zero is the 4th filament unused
        self.assertEqual(sorted(plate["filaments"]), [0, 2])
        none = "\n".join(line for line in GCODE.splitlines() if "filament used" not in line)
        plate = ps.gcode_summary(gcode(self.tmp.name, none))   # no weights: the header names the physical ones, never a guess
        self.assertEqual({i: f["grams"] for i, f in plate["filaments"].items()}, {0: 0.0, 2: 0.0, 3: 0.0})

    def test_gcode_of_a_project_without_mixed_filaments_is_read_as_before(self):
        plain = ps.gcode_summary(gcode(self.tmp.name, flags="0,0,0,0,0,0"))
        self.assertEqual((plain["virtual"], sorted(plain["filaments"])), ([], [0, 2, 3]))
        none = "\n".join(line for line in GCODE.splitlines() if "filament used" not in line and "is_mixed" not in line)
        self.assertEqual(sorted(ps.gcode_summary(gcode(self.tmp.name, none))["filaments"]), [0, 1, 2, 3, 4, 5])

    def test_3mf_keeps_the_used_physical_filaments_by_id(self):
        used = [(1, 13.5), (2, 0), (3, 14.0), (4, 9.7), (5, 0), (6, 0)]
        plate = ps.plate_summary(sliced_3mf(self.tmp.name, used))
        self.assertEqual(plate["virtual"], [4, 5])
        self.assertEqual({i: f["grams"] for i, f in plate["filaments"].items()}, GRAMS)
        # a virtual slot with grams of its own would book component 3 twice: never kept
        plate = ps.plate_summary(sliced_3mf(self.tmp.name, used[:4] + [(5, 14.0), (6, 23.7)]))
        self.assertEqual(sorted(plate["filaments"]), [0, 2, 3])

    def test_3mf_without_the_flag_keeps_every_listed_filament(self):
        plate = ps.plate_summary(sliced_3mf(self.tmp.name, [(1, 13.5), (2, 0), (3, 14.0)], flags=None))
        self.assertEqual((plate["virtual"], sorted(plate["filaments"])), ([], [0, 1, 2]))
        broken = os.path.join(self.tmp.name, "broken.3mf")
        with zipfile.ZipFile(broken, "w") as z:
            z.writestr("Metadata/project_settings.config", "[1, 2")
        self.assertEqual(ps.plate_summary(broken)["filaments"], {})


class Mapping(Tmp):
    """OrcaSlicer's choice (a tray per project filament, by index) against the slice's physical filaments."""

    def plate(self):
        return ps.gcode_summary(gcode(self.tmp.name))

    def trays(self, **chosen):
        out = [-1] * 6
        for i, tray in chosen.items():
            out[int(i[1:])] = tray
        return out

    def test_the_payload_follows_each_filament_id_not_the_order_or_the_total(self):
        trays = self.trays(f0=TRAY[3], f2=TRAY[0], f3=TRAY[1])   # not the identity: 1->slot 4, 3->slot 1, 4->slot 2
        plate = self.plate()
        self.assertEqual(ps.physical_trays(trays, plate, strict=True), trays)
        fils = ps.job_filaments(trays, [], plate)
        self.assertEqual([(f["index"], f["grams"]) for f in fils], [(0, 13.5), (2, 14.0), (3, 9.7)])
        mapping, used = ps.chosen_mapping(trays, [{"colour": f["colour"], "type": "PLA"} for f in
                                                  [{"colour": "#FF0000"}, {"colour": "#00FF00"}, {"colour": "#0000FF"},
                                                   {"colour": "#FFFF00"}]], SLOTS, MODE)
        self.assertEqual({m["paint_index"]: m["ams_index"] for m in mapping}, {0: 3, 2: 0, 3: 1})
        self.assertEqual(used, {0: 3, 2: 0, 3: 1})
        booked = {used[i]: GRAMS[i] for i in used}   # what usage books per slot
        self.assertEqual(booked, {3: 13.5, 0: 14.0, 1: 9.7})
        self.assertNotIn(2, booked)   # no tray for filament 2 (zero) and none for the virtual 5 and 6 (indexes 4, 5)

    def test_equal_weights_still_follow_the_ids(self):
        text = GCODE.replace("13.50, 0.00, 14.00, 9.70", "10.00, 0.00, 10.00, 10.00")
        plate = ps.gcode_summary(gcode(self.tmp.name, text))
        trays = self.trays(f0=TRAY[2], f2=TRAY[3], f3=TRAY[0])
        mapping, _ = ps.chosen_mapping(ps.physical_trays(trays, plate), [{"colour": "#FF0000"}] * 4, SLOTS, MODE)
        self.assertEqual({m["paint_index"]: m["ams_index"] for m in mapping}, {0: 2, 2: 3, 3: 0})   # not 0, 1, 2

    def test_a_virtual_slot_has_no_tray_of_its_own(self):
        trays = self.trays(f0=TRAY[3], f2=TRAY[0], f3=TRAY[1], f4=TRAY[2], f5=TRAY[2])   # the dialog mapped 5 and 6 too
        plate = self.plate()
        clean = ps.physical_trays(trays, plate, strict=True)
        self.assertEqual(clean, self.trays(f0=TRAY[3], f2=TRAY[0], f3=TRAY[1]))
        self.assertEqual([f["index"] for f in ps.job_filaments(trays, [], plate)], [0, 2, 3])
        only = self.trays(f4=TRAY[2], f5=TRAY[1])   # nothing but the virtual ones: no choice at all
        self.assertEqual(ps.physical_trays(only, plate, strict=True), [-1] * 6)
        self.assertEqual([f["index"] for f in ps.job_filaments(only, [], plate)], [0, 2, 3])   # the slice's own list

    def test_a_partial_mapping_never_loses_a_used_physical_filament(self):
        trays = self.trays(f0=TRAY[3], f3=TRAY[1])   # filament 3 (14 g) has no tray
        plate = self.plate()
        self.assertEqual([f["index"] for f in ps.job_filaments(trays, [], plate)], [0, 2, 3])   # the dialog offers it
        with self.assertRaises(kobra.KobraError) as caught:   # no dialog: nothing is sent
            ps.physical_trays(trays, plate, strict=True)
        self.assertIn("filament 3 has no usable slot", str(caught.exception))
        self.assertEqual(ps.physical_trays(trays, plate), trays)   # asked in the dialog: nothing to refuse yet
        short = [TRAY[3], -1]   # a list that ends before the used filament 3
        with self.assertRaises(kobra.KobraError):
            ps.physical_trays(short, plate, strict=True)

    def test_without_mixed_filaments_nothing_changes(self):
        plate = ps.gcode_summary(gcode(self.tmp.name, flags="0,0,0,0,0,0"))
        trays = self.trays(f0=TRAY[3], f3=TRAY[1])
        self.assertEqual(ps.physical_trays(trays, plate, strict=True), trays)   # no refusal, no change
        self.assertEqual([f["index"] for f in ps.job_filaments(trays, [], plate)], [0, 3])
        self.assertEqual([f["index"] for f in ps.job_filaments([-1] * 6, [], plate)], [0, 2, 3])
        self.assertEqual(ps.physical_trays([5, -1], {"filaments": {}}, strict=True), [5, -1])   # a plate of another shape

    def test_the_3mf_path_checks_the_same(self):
        plate = ps.plate_summary(sliced_3mf(self.tmp.name, [(1, 13.5), (3, 14.0), (4, 9.7)]))
        with self.assertRaises(kobra.KobraError):
            ps.physical_trays(self.trays(f0=TRAY[3], f2=TRAY[0]), plate, strict=True)   # filament 4 has no tray
        self.assertEqual(ps.physical_trays(self.trays(f0=TRAY[3], f2=TRAY[0], f3=TRAY[1], f4=TRAY[2]), plate, strict=True),
                         self.trays(f0=TRAY[3], f2=TRAY[0], f3=TRAY[1]))


class ExternalSpool(unittest.TestCase):
    """SelectMachine.cpp get_ams_mapping_result: a project filament the plate doesn't use (a virtual one too) is -1 in
    ams_mapping, 255 / 255 in ams_mapping2 and has no type, colour or id in ams_mapping_info; the external spool is
    also 255 there, but with its filament's own type and colour."""

    UNUSED = ({"ams_id": 255, "slot_id": 255}, {"ams": -1, "targetColor": "", "filamentId": "", "filamentType": ""})
    EXT = ({"ams_id": 255, "slot_id": 255}, {"ams": 255, "sourceColor": "#262626", "targetColor": "", "filamentId": "GFL99",
                                             "filamentType": "TPU"})

    def mapped(self, tray):
        return ({"ams_id": 0, "slot_id": tray}, {"ams": tray, "sourceColor": "#0000FF", "filamentId": "GFA00",
                                                  "filamentType": "PLA"})

    def params(self, *items):
        mapping = [-1 if i in (self.UNUSED, self.EXT) else i[1]["ams"] for i in items]
        return types.SimpleNamespace(ams_mapping=json.dumps(mapping), ams_mapping2=json.dumps([i[0] for i in items]),
                                     ams_mapping_info=json.dumps([i[1] for i in items]))

    def test_two_physical_filaments_and_one_virtual_show_no_external_spool(self):
        trays, filaments = plugin.job_filaments(self.params(self.mapped(2), self.mapped(5), self.UNUSED))
        self.assertEqual(trays, [2, 5, -1])
        self.assertEqual(filaments[2], {"colour": "#FFFFFF", "type": ""})

    def test_the_real_external_spool_stays_whatever_else_is_unused(self):
        trays, filaments = plugin.job_filaments(self.params(self.EXT, self.mapped(3), self.UNUSED, self.UNUSED))
        self.assertEqual(trays, [plugin.bambu.VIRTUAL_TRAY, 3, -1, -1])
        self.assertEqual(filaments[0], {"colour": "#262626", "type": "TPU"})

    def test_several_filaments_on_the_external_spool_are_still_no_choice(self):
        trays, _ = plugin.job_filaments(self.params(self.EXT, self.EXT, self.mapped(2), self.UNUSED))
        self.assertEqual(trays, [-1, -1, 2, -1])

    def test_without_filament_info_a_255_is_the_external_spool_as_before(self):
        params = types.SimpleNamespace(ams_mapping="[-1, 3]", ams_mapping2=json.dumps([self.UNUSED[0], {"ams_id": 0}]))
        self.assertEqual(plugin.job_filaments(params)[0], [plugin.bambu.VIRTUAL_TRAY, 3])
        params.ams_mapping_info = json.dumps([{}, {}])
        self.assertEqual(plugin.job_filaments(params)[0], [plugin.bambu.VIRTUAL_TRAY, 3])


class AgentPrint(PluginCase):
    """OrcaSlicer's Print without Kobra's dialog, through the agent's start_local_print: a fake service, no printer."""

    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        plugin.get_store().update({"print_dialog": False})
        self.sent = []
        self.patch(plugin, "service", lambda: types.SimpleNamespace(
            check_gcode=lambda *a: [], print_job=lambda *a, **k: self.sent.append(a)))
        self.agent = plugin.KobraAgent()
        self.patch(self.agent, "_job_host", lambda params: "10.0.0.9")
        self.patch(self.agent, "_job_check", lambda params, verified=None: None)

    def start(self, trays, used=((1, 13.5), (3, 14.0), (4, 9.7))):
        path = sliced_3mf(self.tmp.name, used)
        params = types.SimpleNamespace(project_name="mixed", task_name="", filename=path, dst_file="", plate_index=1,
                                       ams_mapping=json.dumps(trays), ams_mapping2="", ams_mapping_info="")
        return self.agent.start_local_print(params, None, lambda: False)

    def test_a_virtual_slot_is_sent_no_tray_and_the_used_physical_ones_keep_theirs(self):
        self.assertEqual(self.start([7, -1, 4, 5, 6, 6]), plugin.OK)   # the dialog also mapped the virtual 5 and 6
        self.assertEqual(self.sent[0][4], [7, -1, 4, 5, -1, -1])

    def test_a_used_physical_filament_without_a_tray_is_refused_before_anything_is_sent(self):
        self.assertEqual(self.start([7, -1, -1, 5, -1, -1]), plugin.ERR_LP_PUBLISH)
        self.assertEqual(self.sent, [])

    def test_a_project_without_mixed_filaments_prints_as_before(self):
        path = sliced_3mf(self.tmp.name, [(1, 13.5), (3, 14.0)], flags=None)
        params = types.SimpleNamespace(project_name="plain", task_name="", filename=path, dst_file="", plate_index=1,
                                       ams_mapping="[7, -1, -1]", ams_mapping2="", ams_mapping_info="")
        self.assertEqual(self.agent.start_local_print(params, None, lambda: False), plugin.OK)
        self.assertEqual(self.sent[0][4], [7, -1, -1])


class Host:
    """A fake host.preset.filament / host.tools: every write recorded, a slot added when asked."""

    def __init__(self, add=True):
        self.preset_calls, self.colours, self.added = [], [], 0
        host = types.SimpleNamespace(preset=types.SimpleNamespace(filament=types.SimpleNamespace(begin_update=self.begin)))
        if add:
            host.tools = types.SimpleNamespace(call=self.call)
        self.orca = types.SimpleNamespace(host=host)

    def begin(self, slot, name):
        calls = self.preset_calls
        return types.SimpleNamespace(set=lambda k, v: None, commit=lambda: calls.append((slot, name)))

    def call(self, tool, args=None):
        if tool == "filament_add":
            self.added += 1
        else:
            self.colours.append((args["filament_slot"], args["colour"]))


def loaded(*types_):
    return [{"type": t, "colour": c, "loaded": True, "preset": "Generic %s @System" % t}
            for t, c in zip(types_, ("#FF0000", "#00FF00", "#0000FF", "#FFFF00", "#AA00AA", "#00AAAA"), strict=False)]


PROJECT = [{"preset": "Generic PLA @System", "colour": "#FFFFFF"}] * 4 + [{"preset": "Mixed %d" % n, "colour": "#808080"} for n in (5, 6)]


class Sync(PluginCase):
    def test_the_projects_virtual_slots_are_read(self):
        self.bundle(full={"filament_is_mixed": "0,0,0,0,1,1"}, project=["a"] * 6, filaments=[FPreset("a")])
        self.assertEqual(plugin.sync_reads()["virtual"], [4, 5])
        self.bundle(full={}, project=["a"], filaments=[FPreset("a")])   # no such setting: none
        self.assertEqual(plugin.sync_reads()["virtual"], [])

    def test_more_loaded_slots_than_physical_ones_add_a_slot_and_never_take_a_virtual_one(self):
        printer = loaded("PLA", "PETG", "PLA", "PETG", "PLA")   # five loaded, four physical project slots
        planned = plugin.plan_physical(printer, PROJECT, None, [4, 5])
        self.assertEqual((planned["add"], planned["count"], [s["slot"] for s in planned["steps"]]), (1, 6, [1, 2, 3, 4, 7]))
        host = Host()
        done, problems = projectsync.apply(planned, host.orca, log=lambda m: None)
        self.assertEqual(host.added, 1)
        self.assertEqual(sorted(n for n, _ in host.preset_calls), [2, 4, 7])   # the PLA ones already match; 5 and 6 never
        self.assertEqual(sorted(n for n, _ in host.colours), [1, 2, 3, 4, 7])
        self.assertEqual((sorted(n for n, _ in done), problems), ([1, 2, 3, 4, 7], []))

    def test_no_slot_can_be_added_so_the_fifth_stays_unwritten_and_the_virtual_ones_untouched(self):
        planned = plugin.plan_physical(loaded("PLA", "PETG", "PLA", "PETG", "PLA"), PROJECT, None, [4, 5])
        host = Host(add=False)
        done, problems = projectsync.apply(planned, host.orca, log=lambda m: None)
        self.assertEqual(problems[0], ["add_slots", 1])
        self.assertEqual(sorted(n for n, _ in host.preset_calls), [1, 2, 3, 4])   # colours go with the preset; never 5, 6 or 7
        self.assertTrue(all(n <= 4 for n, _ in done))
        self.assertEqual(projectsync.summary(done, problems)["severity"], "warn")

    def test_fewer_loaded_slots_leave_the_virtual_ones_alone(self):
        planned = plugin.plan_physical(loaded("PETG", "PLA"), PROJECT, None, [4, 5])
        self.assertEqual((planned["add"], [(s["slot"], s["preset"]) for s in planned["steps"]]),
                         (0, [(1, "Generic PETG @System"), (2, None)]))

    def test_a_virtual_slot_between_physical_ones_is_skipped_by_number(self):
        project = [PROJECT[0], PROJECT[4], PROJECT[0], PROJECT[5], PROJECT[0]]   # physical 1, 3, 5; virtual 2, 4
        planned = plugin.plan_physical(loaded("PETG", "PETG", "PETG", "PETG"), project, None, [1, 3])
        self.assertEqual((planned["add"], [s["slot"] for s in planned["steps"]]), (1, [1, 3, 5, 6]))
        self.assertEqual(planned["steps"][1]["current"], "Generic PLA @System")   # the physical slot's own preset

    def test_without_virtual_slots_it_is_the_projectsync_plan(self):
        printer = loaded("PLA", "PETG", "PLA", "PETG", "PLA")
        self.assertEqual(plugin.plan_physical(printer, PROJECT[:4], None, []), projectsync.plan(printer, PROJECT[:4], None))
        self.assertEqual(plugin.plan_physical(printer, PROJECT[:4], None, ()), projectsync.plan(printer, PROJECT[:4], None))


if __name__ == "__main__":
    unittest.main()
