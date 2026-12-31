"""Kobra Control's print dialog rules (printsetup.py): matching, warnings, options, the answer and the plate."""

import json
import os
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol")]

import kobra  # noqa: E402
import printsetup as ps  # noqa: E402


def slot(g, typ="PLA", rgb=(255, 0, 0), status=5, box=0):
    return {"global_index": g, "box_id": box, "box_pos": box + 1 if box >= 0 else 0, "index": g % 4, "status": status,
            "type": typ, "color": list(rgb), "usable": status == 5}


def fil(i, typ="PLA", colour="#FF0000"):
    return {"index": i, "type": typ, "colour": colour, "grams": 1.0}


# ACE in direct mode: tray id = (box + 1) * 4 + index
SLOTS = [slot(0, "PLA", (255, 0, 0)), slot(1, "PETG", (0, 0, 255)), slot(2, "", (0, 0, 0), status=0),
         slot(3, "PLA", (0, 255, 0))]
MODE = "ace_direct"
T = {s["global_index"]: 4 + s["index"] for s in SLOTS}   # global index -> tray id


class Matching(unittest.TestCase):
    def test_exact_material_and_colour(self):
        fils = [fil(0, "PLA", "#00FF00"), fil(1, "PETG", "#0000FF"), fil(2, "PLA", "#FF0000")]
        self.assertEqual(ps.auto_match(fils, SLOTS, MODE), {0: T[3], 1: T[1], 2: T[0]})

    def test_early_filament_does_not_take_a_later_exact_match(self):
        fils = [fil(0, "PLA", "#EE1111"), fil(1, "PLA", "#FF0000")]
        out = ps.auto_match(fils, SLOTS, MODE)
        self.assertEqual(out[1], T[0])
        self.assertEqual(out[0], T[3])

    def test_more_filaments_than_slots_share_their_best(self):
        fils = [fil(i, "PLA", "#FF0000") for i in range(5)]
        out = ps.auto_match(fils, SLOTS, MODE)
        self.assertEqual(len(out), 5)
        self.assertTrue(all(t in (T[0], T[1], T[3]) for t in out.values()))
        self.assertEqual(ps.check(fils, SLOTS, MODE, out)[0], [])

    def test_no_usable_slot(self):
        self.assertEqual(ps.auto_match([fil(0)], [slot(0, status=0)], MODE), {0: -1})

    def test_orca_choice_kept_unless_unusable(self):
        fils = [fil(0, "PLA", "#FF0000"), fil(1, "PETG", "#0000FF")]
        self.assertEqual(ps.initial_trays([T[3], T[2]], fils, SLOTS, MODE), {0: T[3], 1: T[1]})   # empty -> auto
        self.assertEqual(ps.initial_trays([], fils, SLOTS, MODE), {0: T[0], 1: T[1]})


class Checks(unittest.TestCase):
    def test_kinds(self):
        fils = [fil(0, "PLA", "#FF0000"), fil(1, "PETG", "#FF0000"), fil(2, "PLA", "#FFFFFF"), fil(3), fil(4),
                fil(5, "PLA Silk", "#FF0000")]
        trays = {0: T[0], 1: T[0], 2: T[3], 3: T[2], 4: -1, 5: T[0]}
        blocking, warnings, hints = ps.check(fils, SLOTS, MODE, trays)
        self.assertEqual([(b["kind"], b["f"]) for b in blocking], [("material", 1), ("empty", 3), ("none", 4)])
        self.assertEqual([w["id"] for w in warnings], ["variant:5:%d" % T[0]])
        self.assertEqual([h["id"] for h in hints], ["colour:2:%d" % T[3]])

    def test_aliases_are_the_same_material(self):
        self.assertTrue(ps.same_material("PLA+", "pla plus"))
        self.assertTrue(ps.same_material("", "PETG"))
        self.assertFalse(ps.same_material("PLA", "PLA SILK"))
        self.assertTrue(ps.same_family("PLA", "PLA SILK"))

    def test_missing_tray(self):
        self.assertEqual(ps.check([fil(0)], SLOTS, MODE, {0: 99})[0][0]["kind"], "empty")


class Options(unittest.TestCase):
    DEFAULTS = {"auto_leveling": True, "flow_calibration": False, "timelapse": False}

    def opts(self, defaults=None, features=None, orca=None, remembered=None):
        return {o["key"]: (o["on"], o["lock"]) for o in ps.offered_options(
            defaults or self.DEFAULTS, features or {}, orca or {k: True for k in ps.OPTIONS}, remembered or {})}

    def test_untested_options_need_the_setting(self):
        out = self.opts()
        self.assertEqual(out["flow_calibration"], (False, "setting"))
        self.assertEqual(out["timelapse"], (False, "setting"))
        self.assertEqual(out["auto_leveling"], (True, ""))
        on = self.opts({**self.DEFAULTS, "flow_calibration": True, "timelapse": True})
        self.assertEqual((on["flow_calibration"], on["timelapse"]), ((True, ""), (True, "")))

    def test_auto_leveling_setting_off_locks_it(self):
        self.assertEqual(self.opts({**self.DEFAULTS, "auto_leveling": False})["auto_leveling"], (False, "setting"))

    def test_unsupported_feature_locks_it(self):
        self.assertEqual(self.opts(features={"vibration_compensation_support": False})["vibration_compensation"],
                         (False, "unsupported"))

    def test_remembered_wins_over_orca(self):
        self.assertEqual(self.opts(remembered={"auto_leveling": False})["auto_leveling"], (False, ""))
        self.assertEqual(self.opts(orca={"auto_leveling": False})["auto_leveling"], (False, ""))

    def test_memory(self):
        mem = {}
        for i in range(ps.MEMORY_MAX + 3):
            mem = ps.remember(mem, "10.0.0.%d" % i, {"auto_leveling": True, "junk": 1})
        self.assertEqual(len(mem), ps.MEMORY_MAX)
        self.assertEqual(mem["10.0.0.%d" % (ps.MEMORY_MAX + 2)], {"auto_leveling": True})
        self.assertEqual(ps.clean_memory({"a": {"timelapse": "yes", "auto_leveling": False}, "": {}, "b": 3}),
                         {"a": {"auto_leveling": False}})
        self.assertIsNone(ps.clean_memory([]))


class Answer(unittest.TestCase):
    fils = [fil(0, "PLA", "#FF0000"), fil(1, "PLA Silk", "#0000FF")]
    start = {0: T[0], 1: T[3]}
    options = [{"key": "auto_leveling", "on": True, "lock": ""}, {"key": "timelapse", "on": False, "lock": "setting"}]

    def read(self, answer, auto_feed=None):
        return ps.read_answer(answer, self.fils, SLOTS, MODE, self.start, self.options, auto_feed)

    def test_cancel(self):
        for answer in (None, {"cancelled": True}, "x"):
            with self.assertRaises(ps.Cancelled):
                self.read(answer)

    def test_chosen_slots_and_options_are_sent(self):
        out = self.read({"trays": {"0": T[3], "9": T[0], "1": "x"}, "options": {"auto_leveling": False, "timelapse": True},
                         "remember": True, "name": "My cube", "acknowledged": ["variant:1:%d" % T[3]]}, auto_feed=True)
        self.assertEqual(out["trays"], {0: T[3], 1: T[3]})
        self.assertEqual(out["name"], "My cube")
        self.assertEqual(out["task"], {"auto_leveling": False, "timelapse": False})   # a locked option stays off
        self.assertEqual((out["auto_feed"], out["remember"]), (True, True))

    def test_nothing_answered_keeps_the_offer(self):
        out = self.read({"acknowledged": ["variant:1:%d" % T[3]]})
        self.assertEqual((out["trays"], out["task"], out["remember"]), (self.start, {"auto_leveling": True, "timelapse": False}, None))

    def test_variant_warning_needs_exact_ack(self):
        answer = {"trays": {"1": T[0]}}
        with self.assertRaises(kobra.KobraError):
            self.read(answer)
        with self.assertRaises(kobra.KobraError):
            self.read({**answer, "acknowledged": ["variant:1:%d" % T[3]]})
        self.assertEqual(self.read({**answer, "acknowledged": ["variant:1:%d" % T[0]]})["trays"][1], T[0])

    def test_other_material_refused_even_acknowledged(self):
        with self.assertRaises(kobra.KobraError) as e:
            self.read({"trays": {"1": T[1]}, "acknowledged": ["material:1:%d" % T[1]]})
        self.assertIn("another material", str(e.exception))

    def test_task_name_becomes_a_safe_file_name(self):
        import jobs
        name = lambda text: jobs.remote_name(ps.task_name(text, "fallback"))
        self.assertEqual(name("../x"), "_x.gcode")
        self.assertNotIn("/", name("a/b\\c"))
        self.assertNotIn("\\", name("a/b\\c"))
        self.assertEqual(name("..."), "kobracontrol.gcode")
        self.assertEqual(name("a.gcode.3mf"), "a.gcode")
        self.assertEqual(name(""), "fallback.gcode")

    def test_task_name(self):
        self.assertEqual(ps.task_name("  My\x00 cube \n v2 ", "x"), "My cube v2")
        self.assertEqual(ps.task_name("", "fallback"), "fallback")
        self.assertEqual(len(ps.task_name("a" * 300, "x")), 120)

    def test_empty_slot_refused(self):
        with self.assertRaises(kobra.KobraError):
            self.read({"trays": {"0": T[2]}})

    def test_tray_list(self):
        ids, described = ps.tray_list({1: T[1], 3: T[0]}, [fil(1, "PETG", "#0000FF"), fil(3)], 2)
        self.assertEqual(ids, [-1, T[1], -1, T[0]])
        self.assertEqual(described[1], {"colour": "#0000FF", "type": "PETG"})


class Plate(unittest.TestCase):
    def test_summary_and_filaments(self):
        path = os.path.join(tempfile.mkdtemp(), "job.3mf")
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("Metadata/plate_2.png", b"\x89PNG")
            z.writestr("Metadata/slice_info.config",
                       '<config><plate><metadata key="index" value="2"/><metadata key="prediction" value="3725"/>'
                       '<metadata key="weight" value="12.5"/><filament id="1" type="PLA" color="#112233" used_g="2.5" used_m="0.8"/>'
                       '<filament id="3" type="PETG" color="#AABBCC" used_g="10" used_m="3.2"/></plate></config>')
        plate = ps.plate_summary(path, 2)
        self.assertEqual((plate["seconds"], plate["grams"], plate["thumbnail"]), (3725, 12.5, "iVBORw=="))
        self.assertAlmostEqual(plate["metres"], 4.0)
        self.assertEqual(sorted(plate["filaments"]), [0, 2])
        fils = ps.job_filaments([-1, -1, -1], [], plate)   # OrcaSlicer chose nothing: the plate's list
        self.assertEqual([(f["index"], f["type"], f["colour"]) for f in fils], [(0, "PLA", "#112233"), (2, "PETG", "#AABBCC")])
        told = ps.job_filaments([5, -1], [{"colour": "#FF0000FF", "type": "PLA+"}], plate)
        self.assertEqual(told, [{"index": 0, "colour": "#FF0000", "type": "PLA+", "family": "PLA", "material": "PLA+", "grams": 2.5}])

    def test_a_file_on_the_printer(self):
        """Kobra print setup for a file already on the printer: its filaments from the printer's file details, else
        (Anycubic Cloud has none) one per tool the loaded slots print, each starting on its own slot."""
        details = {"info": {"estimated_s": 600, "filament_g": 4.5},
                   "materials": [{"paint_index": 0, "material": "PLA", "colour": "#00FF00", "grams": 1.5},
                                 {"paint_index": 1, "material": "PETG", "colour": "#0000FF", "grams": 3.0}]}
        plate = ps.printer_file_plate(details, SLOTS, MODE)
        self.assertEqual((plate["seconds"], plate["grams"]), (600, 4.5))
        self.assertEqual(plate["filaments"], {0: {"type": "PLA", "colour": "#00FF00", "grams": 1.5},
                                              1: {"type": "PETG", "colour": "#0000FF", "grams": 3.0}})
        fils = ps.job_filaments([], [], plate)
        self.assertEqual(ps.auto_match(fils, SLOTS, MODE), {0: T[3], 1: T[1]})
        cloud = ps.printer_file_plate({}, SLOTS, MODE)
        self.assertEqual({i: f["colour"] for i, f in cloud["filaments"].items()},
                         {0: "#FF0000", 1: "#0000FF", 2: "#00FF00", 3: "#00FF00"})   # tool 2: no slot 2, the top one
        fils = ps.job_filaments([], [], cloud)
        self.assertEqual(ps.auto_match(fils, SLOTS, MODE), {0: T[0], 1: T[1], 2: T[3], 3: T[3]})

    def test_unreadable_or_plain_gcode(self):
        path = os.path.join(tempfile.mkdtemp(), "a.gcode")
        with open(path, "w") as f:
            f.write("G1\n")
        self.assertEqual(ps.plate_summary(path)["filaments"], {})
        self.assertEqual(ps.plate_summary("/nope/x.3mf")["seconds"], 0)

    def test_spool_links(self):
        spools = [{"id": 4, "vendor": "Elegoo", "name": "Red", "remaining": 250, "initial": 1000}, {"id": 5, "vendor": "", "name": "", "remaining": 300}]
        self.assertEqual(ps.spool_links(spools, {0: 4, 1: 5, 2: 9}),
                         {0: {"name": "Elegoo Red", "fraction": 0.25}, 1: {"name": "Spoolman", "fraction": None}})   # never the Spoolman number

    def test_page_slots_fraction(self):
        """The level drawn on each slot's spool: Spoolman's, else the ACE percentage, else unknown; never for an empty slot."""
        def slot(g, **o):
            return {"global_index": g, "box_id": 0, "box_pos": 1, "index": g, "type": "PLA", "color": [255, 0, 0], "usable": True, **o}
        data = {"slots": [slot(0, percent=80), slot(1, percent=40), slot(2), slot(3, percent=55, usable=False), slot(4, percent=130)]}
        links = {0: {"name": "Elegoo Red", "fraction": 0.25}, 1: {"name": "#5", "fraction": None}}
        got = [(s["spool"], s["fraction"]) for s in ps.page_slots(data, links)]
        self.assertEqual(got, [("Elegoo Red", 0.25), ("#5", 0.4), ("", None), ("", None), ("", 1.0)])


class ColourHintOnThePage(unittest.TestCase):
    """Neon review #10: the dialog's page judged "colour differs" by plain RGB distance (0.25) while the plugin uses
    filmatch.delta_e (DELTA_E_FAR). The plugin now sends the far pairs, so the page shows the plugin's own verdict."""

    def test_the_page_gets_the_plugins_colour_verdict_for_every_pair(self):
        data = {"slots": [slot(0, "PLA", (0, 0, 255)), slot(1, "PLA", (0, 80, 255)), slot(2, "PLA", (255, 0, 0))]}
        fils = [{"index": 0, "type": "PLA", "colour": "#0000FF", "grams": 1}, {"index": 1, "type": "PLA", "colour": "#FFD700", "grams": 1}]
        page = ps.page_data({}, {}, fils, data, {}, {0: T[0]}, [], None, False)
        far = set(page["colour_far"])
        for f in fils:
            for s in data["slots"]:
                key = "%d:%d" % (f["index"], T[s["global_index"]])
                with self.subTest(key=key):
                    self.assertEqual(key in far, ps.colour_distance(f["colour"], s["color"]) > ps.COLOUR_FAR)
        # two blues delta_e 12 apart are close; blue against red (53) differs
        self.assertNotIn("0:%d" % T[1], far)
        self.assertIn("0:%d" % T[2], far)


class Numbers(unittest.TestCase):
    def test_infinite_or_bad_numbers_read_as_zero(self):
        self.assertEqual(ps._num("inf", int), 0)
        self.assertEqual(ps._num("nan", int), 0)
        self.assertEqual(ps._num("x"), 0.0)


class PresetVariants(unittest.TestCase):
    """OrcaSlicer writes filament_type='PLA' for PLA Matte, PLA High Speed, PLA Silk and PLA+ presets while ACE RFID
    tags report the specific variant. Refining bare base types from filament_id / filament_settings_id matches RFID
    slots without suppressing real plain-PLA vs variant warnings."""

    def test_refine_material_from_generic_ids_and_preset_names(self):
        cases = [
            (("PLA",), {"filament_id": "OFmY0l6t"}, "PLA Matte"),
            (("PLA",), {"filament_id": "OFmpMwxS"}, "PLA High Speed"),
            (("PLA",), {"filament_id": "OFesA6rF"}, "PLA Silk"),
            (("PLA", "Generic PLA @System"), {"filament_id": "OFDSrzZ8"}, "PLA"),
            (("PLA", "_local/spooler/ANYCUBIC Matte Black PLA @Anycubic Kobra S1"), {"filament_id": "SPL1111111111"}, "PLA Matte"),
            (("PLA", "_local/spooler/ANYCUBIC PLA High Speed Bright White @Anycubic Kobra S1"), {}, "PLA High Speed"),
            (("PLA", "Anycubic PLA High Speed @Anycubic Kobra S1 0.4 nozzle"), {}, "PLA High Speed"),
            (("PLA", "_local/spooler/ANYCUBIC Texture Grey PLA+ @Anycubic Kobra S1"), {}, "PLA+"),
            (("PLA", "Vendor PLA Plus @System"), {}, "PLA+"),
            (("PLA", "_local/spooler/Vendor PLA Silk Multi @Anycubic Kobra S1"), {}, "PLA Silk"),
            (("PLA", "_local/spooler/Vendor Matte PLA Tan @Anycubic Kobra S1"), {}, "PLA Matte"),
            (("PLA", "_local/spooler/ANYCUBIC PLA Basic Brown @Anycubic Kobra S1"), {}, "PLA"),
            (("PLA", "MatterHackers Build PLA @System"), {}, "PLA"),
            (("PLA", "Vendor Metallic Blue PLA @System"), {}, "PLA"),
            (("PLA", "Vendor Rosewood PLA @System"), {}, "PLA"),
            (("PLA", "Broken Matte PLA-CF @System"), {}, "PLA"),
            (("PLA-CF", "Some Matte PLA-CF @System"), {}, "PLA-CF"),
            (("PETG", "Vendor PETG+ @System"), {}, "PETG+"),
            (("ABS", "Vendor ABS Plus @System"), {}, "ABS+"),
            # a variant word that is also a colour name counts only next to PLA, never from the colour alone
            (("PLA", "_local/spooler/ANYCUBIC Metal Grey PLA @Anycubic Kobra S1"), {}, "PLA"),
            (("PLA", "_local/spooler/Vendor Galaxy Black PLA @Anycubic Kobra S1"), {}, "PLA"),
            (("PLA", "_local/spooler/Vendor Wood Brown PLA @Anycubic Kobra S1"), {}, "PLA"),
            (("PLA", "Glow in the Dark Green"), {}, "PLA"),
            (("PLA", "Marble White"), {}, "PLA"),
            (("PLA", "Anycubic PLA Metal @Anycubic Kobra 3 V2 0.4 nozzle"), {}, "PLA Metal"),
            (("PLA", "Anycubic PLA Galaxy @Anycubic Kobra 3 V2 0.4 nozzle"), {}, "PLA Galaxy"),
            (("PLA", "Vendor Marble PLA White @System"), {}, "PLA Marble"),
            # the exact type wins over an id of another family or of a coarser kind
            (("PC-ABS", "My PC-ABS"), {"filament_id": "OFLakOUI"}, "PC-ABS"),
            (("PLA", "Some PLA"), {"filament_id": "OFLakOUI"}, "PLA"),
            (("PET", "Generic PET @K2-all"), {"filament_id": "OFYPdQJh"}, "PET"),
            (("PA6-CF", "Anycubic PA6-CF @Anycubic Kobra S1 Max 0.4 nozzle"), {"filament_id": "OFQLcbps"}, "PA6-CF"),
            (("PLA-AERO",), {"filament_id": "OFDSrzZ8"}, "PLA-AERO"),
        ]
        for args, kw, want in cases:
            with self.subTest(args=args, kw=kw):
                self.assertEqual(ps.refine_material(*args, **kw), want)

    def test_3mf_and_gcode_refine_variants_and_match_rfid_slots_without_warnings(self):
        tmp = tempfile.mkdtemp()
        tmf = os.path.join(tmp, "rfid.3mf")
        with zipfile.ZipFile(tmf, "w") as z:
            z.writestr("Metadata/project_settings.config", json.dumps({
                "filament_settings_id": [
                    "_local/spooler/ANYCUBIC Matte Black PLA @Anycubic Kobra S1",
                    "Anycubic PLA High Speed @Anycubic Kobra S1 0.4 nozzle",
                    "Generic PLA @System",
                ],
                "filament_id": ["SPL0000000001", "OFjVOWfJ", "OFDSrzZ8"],   # the older singular key still read
            }))
            z.writestr("Metadata/slice_info.config",
                       '<config><plate><metadata key="index" value="1"/><metadata key="prediction" value="120"/>'
                       '<metadata key="weight" value="6.0"/>'
                       '<filament id="1" type="PLA" color="#101010" used_g="2.0" used_m="0.6"/>'
                       '<filament id="2" type="PLA" color="#FFFFFF" used_g="2.0" used_m="0.6"/>'
                       '<filament id="3" type="PLA" color="#00AA00" used_g="2.0" used_m="0.6"/></plate></config>')
        plate = ps.plate_summary(tmf, 1)
        self.assertEqual([plate["filaments"][i]["type"] for i in (0, 1, 2)], ["PLA", "PLA", "PLA"])   # as OrcaSlicer wrote
        self.assertEqual([plate["filaments"][i].get("variant") for i in (0, 1, 2)], ["PLA Matte", "PLA High Speed", None])
        # Printer-agent ams_mapping_info reports bare filamentType="PLA" for Spooler/vendor presets: the slice's
        # refined variant wins over bare "PLA", while an explicit told variant ("PLA+") still wins over bare "PLA".
        fils = ps.job_filaments([4, 5, 6], [{"colour": "#101010", "type": "PLA"},
                                            {"colour": "#FFFFFF", "type": "PLA"},
                                            {"colour": "#00AA00", "type": "PLA"}], plate)
        self.assertEqual([f["type"] for f in fils], ["PLA Matte", "PLA High Speed", "PLA"])
        self.assertEqual([f.get("sent") for f in fils], ["PLA", "PLA", None])   # what goes back to the print job
        told = ps.job_filaments([4], [{"colour": "#101010", "type": "PLA+"}], plate)
        self.assertEqual((told[0]["type"], told[0].get("sent")), ("PLA+", None))

        rfid_slots = [slot(0, "PLA Matte", (16, 16, 16)), slot(1, "PLA High Speed", (255, 255, 255)),
                      slot(2, "PLA", (0, 170, 0))]
        trays = ps.auto_match(fils, rfid_slots, MODE)
        self.assertEqual(trays, {0: 4, 1: 5, 2: 6})
        self.assertEqual(ps.check(fils, rfid_slots, MODE, trays), ([], [], []))
        # Plain PLA mapped to an RFID PLA Matte slot STILL warns.
        self.assertEqual([w["kind"] for w in ps.check([fils[2]], rfid_slots, MODE, {2: 4})[1]], ["variant"])

        gpath = os.path.join(tmp, "rfid.gcode")
        with open(gpath, "w", encoding="utf-8") as f:
            f.write('; estimated printing time (normal mode) = 2m 0s\nG1 X1 E1\n'
                    '; filament used [g] = 2.0, 2.0\n; filament used [mm] = 600, 600\n'
                    '; filament_type = PLA;PLA\n; filament_colour = #101010;#FFFFFF\n'
                    '; filament_settings_id = "_local/spooler/ANYCUBIC Matte; Black PLA @Anycubic Kobra S1";'
                    '"Generic PLA High Speed @System"\n')
        gplate = ps.gcode_summary(gpath)
        self.assertEqual([gplate["filaments"][i]["type"] for i in (0, 1)], ["PLA", "PLA"])
        self.assertEqual([gplate["filaments"][i]["variant"] for i in (0, 1)], ["PLA Matte", "PLA High Speed"])

    def test_spool_slots_refines_untagged_bare_slot_without_overriding_rfid_tag(self):
        untagged = {**slot(0, "PLA", (237, 213, 166)), "tag": ""}
        tagged_basic = {**slot(1, "PLA", (146, 121, 104)), "tag": "AHPLBR-101"}
        tagged_matte = {**slot(2, "PLA Matte", (16, 16, 16)), "tag": "HYGBK-102"}
        spools = [
            {"id": 1, "vendor": "Vendor", "name": "Matte PLA Tan", "material": "PLA", "remaining": 800, "initial": 1000},
            {"id": 2, "vendor": "Vendor", "name": "Matte Wrong Link", "material": "PLA", "remaining": 800, "initial": 1000},
            {"id": 3, "vendor": "ANYCUBIC", "name": "Black", "material": "PLA", "remaining": 800, "initial": 1000},
        ]
        refined = ps.spool_slots([untagged, tagged_basic, tagged_matte], spools, {0: 1, 1: 2, 2: 3})
        self.assertEqual([s["type"] for s in refined], ["PLA Matte", "PLA", "PLA Matte"])

    def test_spool_slots_and_the_device_tab_agree(self):
        """The print dialog's slots (spool_slots) and the Device tab's (spool_type, plugin.as_loaded) give an untagged
        plain slot the same variant; an RFID tag of the same family wins in both, even against a spool named "Matte Black"
        or "Metal Grey"; a colour name alone ("Metal Grey") is no variant."""
        spools = [{"id": 1, "name": "Matte Black", "material": "PLA"}, {"id": 2, "name": "Metal Grey", "material": "PLA"},
                  {"id": 3, "name": "Black", "material": "PLA", "orca_preset": "Anycubic PLA Silk @Anycubic Kobra S1 0.4 nozzle"},
                  {"id": 4, "name": "Clear", "material": "PETG"}, {"id": 5, "name": "Grey", "material": "PLA Silk"}]
        cases = [   # slot type, tag, spool id -> Device tab type, print dialog type
            ("PLA", "", 1, "PLA Matte", "PLA Matte"),
            ("PLA", "", 2, "PLA", "PLA"),
            ("PLA", "", 3, "PLA Silk", "PLA Silk"),
            ("PLA", "", 5, "PLA Silk", "PLA Silk"),
            ("PLA", "AHPLBK-101", 1, "PLA", "PLA"),
            ("PLA Matte", "AHPLMT-101", 2, "PLA Matte", "PLA Matte"),
            ("PLA Matte", "AHPLMT-101", 5, "PLA Matte", "PLA Matte"),
            ("PLA Matte", "", 2, "PLA Matte", "PLA Matte"),   # never downgraded to the spool's plain PLA
            ("PLA", "", 4, "PETG", "PLA"),   # another family: the Device tab follows the spool, the dialog the printer
        ]
        for own, tag, sid, device, dialog in cases:
            with self.subTest(own=own, tag=tag, spool=sid):
                s = {**slot(0, own), "tag": tag}
                spool = next(sp for sp in spools if sp["id"] == sid)
                self.assertEqual(ps.spool_type(s, spool), device)
                self.assertEqual(ps.spool_slots([s], spools, {0: sid})[0]["type"], dialog)
        self.assertEqual(ps.spool_type({**slot(0, "PLA "), "tag": ""}, {"name": "Matte"}), "PLA ")   # no material: as is

    def test_an_untagged_plain_slot_takes_a_variant_preset_without_a_warning(self):
        """GitHub #247 regression: the ACE says "PLA" for any spool it has no tag for, so an untagged "PLA" slot tells no
        variant. A job sliced with a PLA Matte, Silk or High Speed preset (OrcaSlicer sends "PLA") takes it without a
        variant warning, as before 0.39.1. A tag saying plain PLA, a slot that names its variant, what OrcaSlicer sent
        itself ("PLA Silk" of a Goofoo preset, "PLA-CF") and another family still warn or block."""
        presets = ("Anycubic PLA Matte @Anycubic Kobra S1 0.4 nozzle", "Generic PLA Silk @System",
                   "Anycubic PLA High Speed @Anycubic Kobra S1 0.4 nozzle", "Generic PLA @System")
        plate = {"filaments": {i: ps._sliced("PLA", "#FF0000", 1.0, p) for i, p in enumerate(presets)}}
        fils = ps.job_filaments([4] * 4, [{"colour": "#FF0000", "type": "PLA"}] * 4, plate)
        self.assertEqual([f["type"] for f in fils], ["PLA Matte", "PLA Silk", "PLA High Speed", "PLA"])
        self.assertEqual([f.get("sent_material") for f in fils], ["PLA", "PLA", "PLA", None])
        told = ps.job_filaments([4, 4], [{"colour": "#FF0000", "type": "PLA Silk"}, {"colour": "#FF0000", "type": "PLA-CF"}],
                                {"filaments": {0: ps._sliced("PLA Silk", "#FF0000", 1.0, "Goofoo PLA Silk @System"),
                                               1: ps._sliced("PLA-CF", "#FF0000", 1.0, "Generic PLA-CF @System")}})

        def kinds(f, own, tag=""):
            b, w, _ = ps.check([f], [{**slot(0, own), "tag": tag}], MODE, {f["index"]: T[0]})
            return [x["kind"] for x in b + w]
        for f in fils:
            with self.subTest(job=f["type"]):
                self.assertEqual(kinds(f, "PLA"), [])                                    # untagged: no variant known
                self.assertEqual(kinds(f, "PLA", "AHPLBK-101"), [] if f["type"] == "PLA" else ["variant"])   # RFID plain PLA
                self.assertEqual(kinds(f, "PLA Matte"), [] if f["type"] == "PLA Matte" else ["variant"])   # named variant
                self.assertEqual(kinds(f, "PETG"), ["material"])
        self.assertEqual([kinds(f, "PLA") for f in told], [["variant"], ["variant"]])   # as OrcaSlicer sent them
        data = {"slots": [{**slot(0, "PLA"), "tag": ""}, {**slot(1, "PLA"), "tag": "AHPLBK-101"}, {**slot(2, "PLA Matte"), "tag": ""}]}
        self.assertEqual([s["loose"] for s in ps.page_slots(data, {})], [True, False, False])   # the page's checkChoice

    def sample(self, folder, order=(0, 1, 2, 3, 4, 5, 6), project=None):
        """A sliced .3mf shaped as OrcaSlicer 2.5.4 writes it (project_settings.config arrays from save_to_json,
        slice_info.config <filament> with tray_info_idx = filament_ids[i]): Spooler, Generic PLA Matte, Anycubic PETG,
        Generic PET, Anycubic PA6-CF, a user "My PC-ABS" inheriting Generic PC (the parent's id, an edited type) and a
        preset with no filament_id. order: the project's filaments in another order, every list kept aligned."""
        rows = [("_local/spooler/ANYCUBIC Matte Black PLA @Anycubic Kobra S1", "SPLEE51AE9992", "PLA", "#101010"),
                ("Generic PLA Matte @System", "OFmY0l6t", "PLA", "#202020"),
                ("Anycubic PETG @Anycubic Kobra X 0.4 nozzle", "OFo6n2pB", "PETG", "#303030"),
                ("Generic PET @K2-all", "OF6MOPWx", "PET", "#404040"),
                ("Anycubic PA6-CF @Anycubic Kobra S1 Max 0.4 nozzle", "OFQe7sAx", "PA6-CF", "#505050"),
                ("My PC-ABS", "OFLakOUI", "PC-ABS", "#606060"),
                ("Some PLA", "", "PLA", "#707070")]
        rows = [rows[i] for i in order]
        path = os.path.join(folder, "sample-%s.3mf" % "".join(map(str, order)))
        settings = {"filament_ids": [r[1] for r in rows], "filament_settings_id": [r[0] for r in rows],
                    "filament_type": [r[2] for r in rows]} if project is None else project(rows)
        with zipfile.ZipFile(path, "w") as z:
            if settings is not False:
                z.writestr("Metadata/project_settings.config", json.dumps(settings))
            z.writestr("Metadata/slice_info.config", '<config><plate><metadata key="index" value="1"/>' + "".join(
                '<filament id="%d" tray_info_idx="%s" type="%s" color="%s" used_m="0.60" used_g="2.00"/>'
                % (n + 1, r[1], r[2], r[3]) for n, r in enumerate(rows)) + "</plate></config>")
        return path, rows

    WANT = {"#101010": ("PLA", "PLA Matte"), "#202020": ("PLA", "PLA Matte"), "#303030": ("PETG", None),
            "#404040": ("PET", None), "#505050": ("PA6-CF", None), "#606060": ("PC-ABS", None), "#707070": ("PLA", None)}

    def kinds(self, plate):
        return {f["colour"]: (f["type"], f.get("variant")) for f in plate["filaments"].values()}

    def test_orcaslicer_project_lists_stay_aligned_in_any_order(self):
        folder = tempfile.mkdtemp()
        for order in ((0, 1, 2, 3, 4, 5, 6), (6, 5, 4, 3, 2, 1, 0), (3, 0, 5, 1, 6, 2, 4)):
            with self.subTest(order=order):
                self.assertEqual(self.kinds(ps.plate_summary(self.sample(folder, order)[0])), self.WANT)

    def test_project_fields_named_or_not(self):
        """filament_ids (OrcaSlicer's key), the older filament_id, only the preset names, only the ids, neither, or no
        project settings at all (slice_info's tray_info_idx): never a variant from another filament's entry."""
        folder = tempfile.mkdtemp()
        variants = lambda path: [self.kinds(ps.plate_summary(path))[c][1] for c in sorted(self.WANT)]
        both = ["PLA Matte", "PLA Matte"] + [None] * 5
        singular = lambda rows: {"filament_id": [r[1] for r in rows], "filament_settings_id": [r[0] for r in rows]}
        names = lambda rows: {"filament_settings_id": [r[0] for r in rows]}
        ids = lambda rows: {"filament_ids": [r[1] for r in rows]}
        self.assertEqual(variants(self.sample(folder, project=singular)[0]), both)
        self.assertEqual(variants(self.sample(folder, project=names)[0]), both)   # the Spooler name, then Generic PLA Matte's
        self.assertEqual(variants(self.sample(folder, project=ids)[0]), [None, "PLA Matte"] + [None] * 5)
        self.assertEqual(variants(self.sample(folder, project=lambda rows: {})[0]), [None, "PLA Matte"] + [None] * 5)
        self.assertEqual(variants(self.sample(folder, project=lambda rows: False)[0]), [None, "PLA Matte"] + [None] * 5)
        short = lambda rows: {"filament_ids": [r[1] for r in rows][:2], "filament_settings_id": [r[0] for r in rows][:1]}
        self.assertEqual(variants(self.sample(folder, project=short)[0]), both)

    def test_orcaslicer_gcode_settings_block(self):
        """The same project as G-code (append_full_config, escape_strings_cstyle): a name with a space is quoted, an empty
        id in the list keeps its place (;;), a lone empty one is "", a type with a space is quoted too."""
        folder = tempfile.mkdtemp()
        _, rows = self.sample(folder)
        path = os.path.join(folder, "sample.gcode")
        ids = ";".join(r[1] for r in rows[:5]) + ";;" + rows[5][1]   # the empty id in the middle, PC-ABS last
        order = list(range(5)) + [6, 5]
        with open(path, "w", encoding="utf-8") as f:
            f.write("; estimated printing time (normal mode) = 1m 0s\nG1 X1 E1\n"
                    "; filament used [g] = %s\n" % ", ".join(["2.00"] * 7)
                    + "; filament_ids = %s\n" % ids
                    + "; filament_settings_id = %s\n" % ";".join('"%s"' % rows[i][0] for i in order)
                    + "; filament_type = %s\n" % ";".join(rows[i][2] for i in order)
                    + "; filament_colour = %s\n" % ";".join(rows[i][3] for i in order))
        self.assertEqual(self.kinds(ps.gcode_summary(path)), self.WANT)
        with open(path, "w", encoding="utf-8") as f:
            f.write('; filament used [g] = 2.00, 2.00\n; filament_ids = "";OFmY0l6t\n'
                    '; filament_type = "PLA Flex";PLA\n; filament_colour = #111111;#222222\n')
        self.assertEqual(self.kinds(ps.gcode_summary(path)), {"#111111": ("PLA Flex", None), "#222222": ("PLA", "PLA Matte")})

    def test_the_print_goes_out_with_orcaslicers_own_types(self):
        """Matching uses the variant; the job the printer gets keeps OrcaSlicer's type: an untyped ready slot gets the
        "PLA" OrcaSlicer sent, not the "PLA High Speed" the preset was matched as, and a typed slot its own type."""
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, "hs.3mf")
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("Metadata/project_settings.config", json.dumps({
                "filament_ids": ["OFmY0l6t", "OFmpMwxS"],
                "filament_settings_id": ["Generic PLA Matte @System", "Generic PLA High Speed @System"]}))
            z.writestr("Metadata/slice_info.config", '<config><plate><metadata key="index" value="1"/>'
                       '<filament id="1" type="PLA" color="#101010" used_g="2"/>'
                       '<filament id="2" type="PLA" color="#FFFFFF" used_g="2"/></plate></config>')
        slots = [{**slot(0, "PLA Matte", (16, 16, 16)), "tag": "AHPLMT-101"}, slot(1, "", (255, 255, 255))]
        fils = ps.job_filaments([4, 5], [{"colour": "#101010", "type": "PLA"}, {"colour": "#FFFFFF", "type": "PLA"}],
                                ps.plate_summary(path))
        self.assertEqual([f["type"] for f in fils], ["PLA Matte", "PLA High Speed"])
        answer = ps.read_answer({"trays": {"0": 4, "1": 5}}, fils, slots, MODE, {0: 4, 1: 5}, [], None)
        self.assertEqual(ps.check(fils, slots, MODE, answer["trays"]), ([], [], []))
        ids, described = ps.tray_list(answer["trays"], fils, 2)
        self.assertEqual((ids, described), ([4, 5], [{"colour": "#101010", "type": "PLA"}, {"colour": "#FFFFFF", "type": "PLA"}]))
        mapping, used = ps.chosen_mapping(ids, described, slots, MODE)
        self.assertEqual([(m["paint_index"], m["material_type"]) for m in mapping], [(0, "PLA Matte"), (1, "PLA")])
        self.assertEqual(used, {0: 0, 1: 1})


if __name__ == "__main__":
    unittest.main()
