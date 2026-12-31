"""Run: python3 -m unittest tests.test_bambu -v"""

import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import ace  # noqa: E402
import bambu  # noqa: E402
import kobra  # noqa: E402


def view(**kw):
    state = kobra.State("Anycubic Kobra X")
    state.connected = True
    v = state.view()
    v.update(kw)
    v["state"] = kobra.normalise(v["kobra_state"])
    return v


def slots_of(boxes):
    mode = ace.detect_filament_mode(boxes)
    return ace.aggregate_slots(boxes, mode)[0], mode


ACE0 = {"id": 0, "loaded_slot": 1, "slots": [
    {"index": 0, "status": 5, "type": "PLA", "color": [255, 0, 0]},
    {"index": 1, "status": 5, "type": "PETG", "color": [0, 128, 255]},
    {"index": 2, "status": 0, "type": "", "color": [0, 0, 0]},
    {"index": 3, "status": 5, "type": "WEIRD", "color": [1, 2, 3]}]}
ACE1 = {"id": 1, "slots": [{"index": 0, "status": 5, "type": "ABS", "color": [9, 9, 9]}]}


class PushStatus(unittest.TestCase):
    def push(self, v=None, boxes=(), **kw):
        slots, mode = slots_of(list(boxes))
        return bambu.push_status(v or view(), slots, mode, **kw)["print"]

    def test_core_fields(self):
        p = self.push(view(kobra_state="printing", progress=41.6, remaining_s=754, layer=12, total_layers=200,
                           nozzle_temp=219.5, nozzle_target=220, bed_temp=59, bed_target=60, fan_pct=50,
                           filename="cube.gcode", speed_mode=3, light_on=True))
        self.assertEqual(p["command"], "push_status")
        self.assertEqual(p["sequence_id"], "0")   # else OrcaSlicer logs "command_handle_response, error reponse." per push
        self.assertEqual(p["gcode_state"], "RUNNING")
        self.assertEqual(p["mc_percent"], 42)
        self.assertEqual(p["mc_remaining_time"], 12)
        self.assertEqual((p["layer_num"], p["total_layer_num"]), (12, 200))
        self.assertEqual((p["nozzle_temper"], p["nozzle_target_temper"]), (219.5, 220))
        self.assertEqual((p["bed_temper"], p["bed_target_temper"]), (59, 60))
        self.assertEqual(p["fan_gear"], 128)
        self.assertEqual(p["subtask_name"], "cube.gcode")
        self.assertEqual(p["gcode_file"], "cube.gcode")
        self.assertEqual(p["spd_lvl"], 3)
        self.assertEqual(self.push(view(speed_mode=4))["spd_lvl"], 2)   # the Kobra has modes 1-3 only
        self.assertEqual(p["lights_report"], [{"node": "chamber_light", "mode": "on"}])
        self.assertEqual((p["mc_print_error_code"], p["print_error"]), (0, 0))
        json.dumps(p)

    def test_printer_type_and_nozzle_for_the_sync_button(self):
        """Plater.cpp:2339 sync_extruder_list compares printer_type (DM:3574) with the preset's model id and selects a
        preset by the nozzle diameter DM:3799 reads with nozzle_type; with no diameter it is 0.0, which no preset
        has, and OrcaSlicer leaves the kobracontrol preset for a system one."""
        p = self.push(printer_type="Anycubic Kobra S1", nozzle_diameter=0.4)
        self.assertEqual(p["printer_type"], "Anycubic Kobra S1")
        self.assertEqual((p["nozzle_diameter"], p["nozzle_type"]), ("0.4", ""))
        self.assertEqual(self.push(nozzle_diameter=0.6000001)["nozzle_diameter"], "0.6")
        p = self.push()
        self.assertNotIn("printer_type", p)
        self.assertNotIn("nozzle_diameter", p)
        self.assertNotIn("nozzle_type", p)

    def test_states(self):
        for kobra_state, want in (("free", "IDLE"), ("printing", "RUNNING"), ("auto_leveling", "RUNNING"),
                                  ("paused", "PAUSE"), ("finished", "FINISH"), ("stoped", "FAILED"),
                                  ("failed", "FAILED"), ("mystery", "RUNNING")):
            self.assertEqual(self.push(view(kobra_state=kobra_state))["gcode_state"], want, kobra_state)

    def test_job_phases_become_device_tab_stages(self):
        """DM:3712-3727 reads stg/stg_cur; get_stage_string (DM:178-260) names them."""
        for phase, stage in (("hotbed_heating", 2), ("nozzle_heating", 7), ("auto_leveling", 1),
                             ("frequency_sweeping", 3), ("ace_filament_feeding", 24), ("ace_filament_unfeeding", 22),
                             ("nozzle_purging", 14), ("nozzle_wiping", 14), ("nozzle_cooling", 0), ("printing", 0),
                             ("z_offset_calibrating", 0)):
            p = self.push(view(kobra_state=phase))
            self.assertEqual((p["stg_cur"], p["stg"]), (stage, [stage]), phase)
        self.assertEqual(self.push()["stg"], [])   # idle: no stage list, so no stage text

    def test_filament_change_mid_print_stays_running(self):
        p = self.push(view(kobra_state="ace_filament_feeding", preparing=True, layer=40))
        self.assertEqual((p["gcode_state"], p["stg_cur"]), ("RUNNING", 24))

    def test_preparing_is_prepare(self):
        self.assertEqual(self.push(view(kobra_state="auto_leveling", preparing=True))["gcode_state"], "PREPARE")

    def test_storage_flags_let_orca_send(self):
        p = self.push()
        self.assertIs(p["sdcard"], True)
        self.assertEqual(p["home_flag"] >> 8 & 3, 1)   # DevStorage::HAS_SDCARD_NORMAL in bits 8-9
        self.assertIs(p["support_send_to_sd"], True)

    def test_offline_reports_no_storage(self):
        v = view()
        v["connected"], v["state"] = False, "offline"
        p = self.push(v)
        self.assertIs(p["sdcard"], False)
        self.assertEqual(p["home_flag"] >> 8 & 3, 0)

    def test_temperature_ranges(self):
        p = self.push(nozzle_max=320, bed_max=120)
        self.assertEqual(p["nozzle_temp_range"], [0, 320])
        self.assertEqual(p["bed_temp_range"], [0, 120])

    def test_camera(self):
        self.assertEqual(self.push(view(camera_url="rtsp://x/1"))["ipcam"]["ipcam_dev"], "1")
        self.assertEqual(self.push()["ipcam"]["ipcam_dev"], "0")

    def test_ams_trays(self):
        p = self.push(boxes=[ACE0, ACE1])
        ams = p["ams"]
        self.assertEqual([u["id"] for u in ams["ams"]], ["0", "1"])
        trays = ams["ams"][0]["tray"]
        self.assertEqual([t["id"] for t in trays], ["0", "1", "2", "3"])
        self.assertEqual(trays[0]["tray_type"], "PLA")
        self.assertEqual(trays[0]["tray_color"], "FF0000FF")
        self.assertEqual(trays[0]["tray_info_idx"], "OFDSrzZ8")   # Generic PLA @System
        self.assertEqual(trays[1]["tray_info_idx"], "OFYPdQJh")   # Generic PETG @System
        self.assertEqual(trays[2]["tray_type"], "")          # empty slot
        self.assertEqual(trays[3]["tray_info_idx"], "")      # no generic preset for that material
        self.assertEqual(ams["ams_exist_bits"], "3")
        self.assertEqual(ams["tray_exist_bits"], "1B")       # trays 0, 1, 3 and 4 (ACE 1 slot 0)

    def test_tray_ids_prefer_the_linked_spools_preset_then_generic_by_material(self):
        own = {0: "SPLA1B2C3D4E5"}   # slot 0 is linked to a spool whose Spooler preset carries this id
        p = self.push(boxes=[ACE0, ACE1], preferred=lambda s: own.get(s["global_index"], ""))
        trays = [t for unit in p["ams"]["ams"] for t in unit["tray"]]
        self.assertEqual([t["tray_info_idx"] for t in trays], ["SPLA1B2C3D4E5", "OFYPdQJh", "", "", "OFY9muEs", "", "", ""])

    def test_tray_type_and_preset_from_the_slot_card(self):
        """AMS sync (owner 2026-12-02): the ACE says PLA for every spool without a tag, so each tray carries the material
        and preset id the slot card shows: the linked spool's material, its preset id, else the Generic id of it."""
        box = {"id": 0, "slots": [{"index": i, "status": 5, "type": "PLA", "color": c}
                                  for i, c in enumerate(([225, 6, 0], [124, 77, 58], [212, 185, 150], [101, 137, 70]))]}
        picks = {0: {"id": "", "type": "PLA"}, 1: {"id": "", "type": "PETG"}, 2: {"id": "", "type": "ABS"},
                 3: {"id": "P1234567", "type": "TPU"}}   # slot 4: a user preset (standalone, its own filament_id)
        trays = self.push(boxes=[box], preferred=lambda s: picks[s["global_index"]])["ams"]["ams"][0]["tray"]
        self.assertEqual([(t["tray_type"], t["tray_info_idx"]) for t in trays],
                         [("PLA", "OFDSrzZ8"), ("PETG", "OFYPdQJh"), ("ABS", "OFY9muEs"), ("TPU", "P1234567")])
        self.assertEqual([t["tray_color"] for t in trays], ["E10600FF", "7C4D3AFF", "D4B996FF", "658946FF"])

    def test_four_loaded_ace_slots_are_four_trays(self):
        """Owner: "kobra just knows 1 color and we have 4": the captured ACE with 4 spools gives 4 trays, 4 colours."""
        import kobra_captures
        boxes = kobra_captures.MULTICOLORBOX_GETINFO["data"]["multi_color_box"]
        ams = self.push(boxes=boxes)["ams"]
        self.assertEqual(len(ams["ams"]), 1)
        self.assertEqual(ams["tray_exist_bits"], "F")
        self.assertEqual(len({t["tray_color"] for t in ams["ams"][0]["tray"]}), 4)

    def test_tpu_on_the_spool_holder_is_the_external_spool(self):
        """#132: OrcaSlicer refuses TPU in any AMS slot ("TPU is not supported by AMS.", filaments_blacklist.json,
        slot "ams"), so a TPU spool on the holder goes out as the external spool (vt_tray, id 255), which the rule
        doesn't cover, and its holder tray is empty. Holder only (no ACE), the issue's printer."""
        holder = {"id": -1, "slots": [{"index": 0, "status": 5, "type": "PETG", "color": [101, 137, 70]},
                                      {"index": 1, "status": 5, "type": "TPU 95A", "color": [33, 39, 33]},
                                      {"index": 2, "status": 5, "type": "TPU", "color": [0, 0, 0]},
                                      {"index": 3, "status": 5, "type": "PETG", "color": [239, 240, 241]}]}
        p = self.push(boxes=[holder])
        vt = p["vt_tray"]
        self.assertEqual((vt["id"], vt["tray_type"], vt["tray_color"], vt["tray_info_idx"]), ("255", "TPU", "212721FF", "OFgbpcy9"))
        trays = p["ams"]["ams"][0]["tray"]
        self.assertEqual([t.get("tray_type") for t in trays], ["PETG", "", "TPU", "PETG"])   # one external spool only
        self.assertEqual(p["ams"]["tray_exist_bits"], "D")

    def test_tpu_in_the_ace_stays_an_ams_tray(self):   # the AMS rule stands for the ACE: no external spool
        ace0 = {"id": 0, "slots": [{"index": 0, "status": 5, "type": "TPU", "color": [0, 0, 0]}]}
        p = self.push(boxes=[ace0])
        self.assertNotIn("vt_tray", p)
        self.assertEqual(p["ams"]["ams"][0]["tray"][0]["tray_type"], "TPU")

    def test_no_external_spool_without_tpu_on_the_holder(self):
        holder = {"id": -1, "slots": [{"index": 0, "status": 5, "type": "PLA", "color": [0, 0, 0]},
                                      {"index": 1, "status": 0, "type": "TPU", "color": [0, 0, 0]}]}   # empty slot
        self.assertNotIn("vt_tray", self.push(boxes=[holder]))

    def test_the_slot_cards_preset_decides(self):   # a holder slot the user set to a TPU preset
        holder = {"id": -1, "slots": [{"index": 0, "status": 5, "type": "PLA", "color": [0, 0, 0]}]}
        slots, mode = slots_of([holder])
        p = bambu.push_status(view(), slots, mode, preferred=lambda slot: {"id": "OFgbpcy9", "type": "TPU"})["print"]
        self.assertEqual(p["vt_tray"]["tray_type"], "TPU")

    def test_no_ams_block_while_the_feeders_are_unknown(self):
        self.assertNotIn("ams", bambu.push_status(view(), None, "toolhead")["print"])

    def test_generic_id_by_the_real_material(self):
        self.assertEqual(bambu.generic_filament_id("PETG"), "OFYPdQJh")
        self.assertEqual(bambu.generic_filament_id("pla matte"), "OFmY0l6t")
        self.assertEqual(bambu.material_family("PLA+"), "PLA")       # not in the table: by word
        self.assertEqual(bambu.material_family("PETG HF"), "PETG")
        self.assertEqual(bambu.material_family("PLA-CF Matte"), "PLA-CF")   # longest family
        self.assertIsNone(bambu.material_family("PETGX"))
        self.assertEqual(bambu.generic_filament_id("WEIRD"), "")
        self.assertTrue(set(bambu.FILAMENT_FAMILIES.values()) <= set(bambu.GENERIC_IDS))   # an id for every family

    def test_tray_type_uses_orcaslicer_filament_type_so_send_dialog_keeps_variant_slots_selectable(self):
        """When tray_info_idx is a Spooler or user preset id (SPL...), DeviceManager::setting_id_to_type falls back to
        tray_type, and SelectMachine.cpp greys out trays whose type ('PLA Matte', 'PLA+') differs from the sliced
        filament_type ('PLA'). tray_info_idx still carries the exact variant or Spooler preset id."""
        box = {"id": 0, "slots": [
            {"index": 0, "status": 5, "type": "PLA Matte", "color": [16, 16, 16]},
            {"index": 1, "status": 5, "type": "PLA High Speed", "color": [255, 255, 255]},
            {"index": 2, "status": 5, "type": "PLA+", "color": [128, 128, 128]},
            {"index": 3, "status": 5, "type": "PETG-CF", "color": [30, 30, 30]},
        ]}
        unlinked = self.push(boxes=[box])["ams"]["ams"][0]["tray"]
        self.assertEqual([(t["tray_type"], t["tray_info_idx"]) for t in unlinked], [
            ("PLA", "OFmY0l6t"), ("PLA", "OFmpMwxS"), ("PLA", "OFDSrzZ8"), ("PETG-CF", "OFYPdQJh"),
        ])
        picks = {0: {"id": "SPL0000000001", "type": "PLA Matte"}, 2: {"id": "SPL0000000003", "type": "PLA+"}}
        linked = self.push(boxes=[box], preferred=lambda s: picks.get(s["global_index"], ""))["ams"]["ams"][0]["tray"]
        self.assertEqual([(linked[0]["tray_type"], linked[0]["tray_info_idx"]),
                          (linked[2]["tray_type"], linked[2]["tray_info_idx"])],
                         [("PLA", "SPL0000000001"), ("PLA", "SPL0000000003")])
        self.assertEqual(bambu.slicer_type("PLA-CF"), "PLA-CF")
        self.assertEqual(bambu.slicer_type("PET-CF"), "PET-CF")
        self.assertEqual(bambu.slicer_type("PETG CF"), "PETG-CF")
        self.assertEqual(bambu.slicer_type("PA6-CF"), "PA6-CF")   # OrcaSlicer's own type, not the coarser PA-CF
        self.assertEqual(bambu.slicer_type("WEIRD"), "WEIRD")

    # OrcaSlicer 2.5.4's filament types (src/libslic3r/MaterialType.cpp, MaterialType::all), copied here on purpose:
    # the test must not read the list it checks from the module.
    ORCA_254_TYPES = (
        "ABS", "ABS-CF", "ABS-GF", "ASA", "ASA-CF", "ASA-GF", "ASA-AERO", "BVOH", "CoPE", "EVA", "FLEX", "HIPS", "PA",
        "PA-CF", "PA-GF", "PA6", "PA6-CF", "PA6-GF", "PA11", "PA11-CF", "PA11-GF", "PA12", "PA12-CF", "PA12-GF", "PAHT",
        "PAHT-CF", "PAHT-GF", "PC", "PC-ABS", "PC-CF", "PC-PBT", "PCL", "PCTG", "PE", "PE-CF", "PE-GF", "PEI-1010",
        "PEI-1010-CF", "PEI-1010-GF", "PEI-9085", "PEI-9085-CF", "PEI-9085-GF", "PEEK", "PEEK-CF", "PEEK-GF", "PEKK",
        "PEKK-CF", "PES", "PET", "PET-CF", "PET-GF", "PETG", "PETG-CF", "PETG-GF", "PHA", "PI", "PLA", "PLA-AERO",
        "PLA-CF", "POM", "PP", "PP-CF", "PP-GF", "PPA-CF", "PPA-GF", "PPS", "PPS-CF", "PPSU", "PSU", "PVA", "PVB", "PVDF",
        "SBS", "TPI", "TPS", "TPU")

    def spooler_trays(self, types):
        """The trays of a push with one ACE slot per type, each reported with a Spooler preset id (SPL...): OrcaSlicer
        then takes the tray's type from tray_type (DeviceManager::setting_id_to_type)."""
        boxes = [{"id": n // 4, "slots": [{"index": i, "status": 5, "type": t, "color": [10, 20, 30]}
                                          for i, t in enumerate(types[n:n + 4])]} for n in range(0, len(types), 4)]
        picks = lambda s: {"id": "SPL%010d" % s["global_index"], "type": types[s["global_index"]]}
        p = self.push(boxes=boxes, preferred=picks)
        return [t for unit in p["ams"]["ams"] for t in unit["tray"]]

    def test_every_orcaslicer_type_reaches_tray_type_exactly(self):
        """AmsMapingPopup::is_match_material compares tray_type with the sliced filament_type exactly: PET is not PETG,
        PC-ABS not ABS, PC-PBT not PC, PLA-AERO not PLA, PA6/PA11/PA12/PAHT (and their -CF/-GF) not PA."""
        self.assertEqual(len(self.ORCA_254_TYPES), 76)
        trays = self.spooler_trays(list(self.ORCA_254_TYPES))
        self.assertEqual([t["tray_type"] for t in trays], list(self.ORCA_254_TYPES))
        self.assertEqual([t["tray_info_idx"] for t in trays], ["SPL%010d" % g for g in range(76)])   # the preset kept
        for t in self.ORCA_254_TYPES:
            self.assertEqual(bambu.slicer_type(t.lower()), t)   # spelled as OrcaSlicer spells it
            self.assertEqual(bambu.slicer_type(t.replace("-", " ")), t)

    def test_only_real_variants_become_their_base(self):
        """A variant the system presets type as its base polymer (Generic and Anycubic PLA Matte, High Speed, Silk,
        PLA+: filament_type "PLA") is told as that base, in any word order; composites keep their filler; anything
        else stays as given."""
        cases = {"PLA Matte": "PLA", "Matte PLA": "PLA", "PLA High Speed": "PLA", "High-Speed PLA": "PLA",
                 "PLA-HS": "PLA", "PLA Silk": "PLA", "silk_pla": "PLA", "PLA+": "PLA", "PLA Plus": "PLA",
                 "PLAPLUS": "PLA", "PLA Glow": "PLA", "PLA Basic": "PLA", "PETG+": "PETG", "PETG HF": "PETG",
                 "ABS+": "ABS", "TPU 95A": "TPU", "PLA-CF Matte": "PLA-CF", "Matte PETG CF": "PETG-CF",
                 "PLA Flex": "PLA Flex", "TPU-AMS": "TPU-AMS", "PEBA 95A": "PEBA 95A", "NYLON": "NYLON",
                 "PLA High Temp": "PLA High Temp", "PLA CF GF": "PLA CF GF", "PLA PETG": "PLA PETG",
                 "PLA 95A": "PLA 95A", "WEIRD": "WEIRD", "": ""}
        trays = self.spooler_trays(list(cases))
        self.assertEqual({k: t["tray_type"] for k, t in zip(cases, trays)}, cases)

    def test_a_presets_own_type_when_orcaslicer_reads_it_as_the_slots(self):
        """GitHub #247 regression: Goofoo's PLA Silk and PETG HF presets are typed "PLA Silk" and "PETG HF" (OrcaSlicer
        2.5.4 profiles), so with such a Spooler or user preset's id the slice says "PLA Silk" and tray_type must too.
        Generic and Anycubic variants are typed "PLA" and stay so; another type (PLA-CF, PET), a type without the
        preset's id, or none at all leave slicer_type of the slot's material."""
        cases = [   # slot material, pick -> tray_type
            ("PLA", {"id": "SPL1", "preset_type": "PLA Silk"}, "PLA Silk"),
            ("PLA Matte", {"id": "SPL1", "preset_type": "PLA Silk"}, "PLA Silk"),
            ("PETG", {"id": "P1", "preset_type": " PETG HF "}, "PETG HF"),
            ("PLA Matte", {"id": "SPL1", "preset_type": "PLA"}, "PLA"),
            ("PLA", {"id": "SPL1", "preset_type": "PLA-CF"}, "PLA"),
            ("PETG", {"id": "SPL1", "preset_type": "PET"}, "PETG"),
            ("PLA", {"id": "SPL1", "preset_type": "PETG HF"}, "PLA"),
            ("PLA", {"id": "", "preset_type": "PLA Silk"}, "PLA"),
            ("PLA Silk", {"id": "SPL1"}, "PLA"),
            ("PA6-CF", {"id": "SPL1", "preset_type": "PA6-CF"}, "PA6-CF"),
        ]
        trays = self.spooler_trays([c[0] for c in cases])[:len(cases)]
        self.assertEqual([t["tray_type"] for t in trays], [bambu.slicer_type(c[0]) for c in cases])   # no preset type
        boxes = [{"id": n // 4, "slots": [{"index": i, "status": 5, "type": c[0], "color": [10, 20, 30]}
                                          for i, c in enumerate(cases[n:n + 4])]} for n in range(0, len(cases), 4)]
        p = self.push(boxes=boxes, preferred=lambda s: {"type": cases[s["global_index"]][0], **cases[s["global_index"]][1]})
        got = [t for unit in p["ams"]["ams"] for t in unit["tray"]][:len(cases)]
        self.assertEqual([t["tray_type"] for t in got], [c[2] for c in cases])
        self.assertEqual([t["tray_info_idx"] for t in got], [c[1]["id"] or bambu.generic_filament_id(c[0]) for c in cases])

    def test_remaining_percent(self):   # DevFilaSystem.cpp:783-789 tray "remain"; :450 calibrate_remain_flag
        box = {"id": 0, "slots": [{"index": 0, "status": 5, "type": "PLA", "color": [1, 2, 3], "consumables_percent": 37},
                                  {"index": 1, "status": 5, "type": "PLA", "color": [1, 2, 3]}]}
        ams = self.push(boxes=[box])["ams"]
        self.assertEqual([t.get("remain") for t in ams["ams"][0]["tray"]], [37, -1, None, None])
        self.assertIs(ams["calibrate_remain_flag"], True)
        self.assertIs(self.push(boxes=[ACE1])["ams"]["calibrate_remain_flag"], False)

    def test_flow_calibration_bit_follows_features(self):
        """home_flag bit 16 shows Flow Dynamics Calibration in OrcaSlicer's Print dialog (DM parse_home_flag)."""
        on = lambda **f: self.push(view(features=f))["home_flag"] >> 16 & 1
        self.assertEqual(on(flow_calibration_support=True), 1)
        self.assertEqual(on(flow_calibration_support=False), 0)
        self.assertEqual(self.push()["home_flag"] >> 16 & 1, 1)   # not reported yet: shown, the job drops it if unsupported
        self.assertEqual(self.push(view(features={"flow_calibration_support": True}))["home_flag"] >> 8 & 3, 1)   # storage kept
        self.assertNotIn("support_auto_flow_calibration", self.push())   # on/off, never "auto"

    def test_timelapse_support_only_when_the_printer_says(self):
        """is_support_timelapse defaults to false in OrcaSlicer (DeviceManager.hpp): without it Timelapse is greyed out."""
        self.assertIs(self.push(view(features={"camera_timelapse_support": True}))["support_timelapse"], True)
        self.assertIs(self.push(view(features={"camera_timelapse_support": False}))["support_timelapse"], False)
        self.assertIs(self.push()["support_timelapse"], False)   # unknown: not claimed

    def test_bed_leveling_follows_features(self):
        self.assertEqual(self.push(view(features={"auto_leveling_support": False}))["support_bed_leveling"], 0)
        self.assertEqual(self.push(view(features={"auto_leveling_support": True}))["support_bed_leveling"], 1)
        self.assertEqual(self.push()["support_bed_leveling"], 1)   # not reported: no guess against it

    def test_no_boxes_external_spool_only(self):
        """No ACE, no reported holder slot: the external spool is the one tray OrcaSlicer can pick."""
        ams = self.push()["ams"]
        self.assertEqual([(u["id"], u["display_name"], u["tray"][0]["id"]) for u in ams["ams"]],
                         [("0", "Spool holder", "0")])
        self.assertEqual((ams["ams_exist_bits"], ams["tray_exist_bits"]), ("1", "1"))

    def test_hub_mode_ace_then_spool_holder(self):
        """The 3 spool-holder positions (box -1) and the 4 ACE slots: 7 sources in two 4-tray units, the ACE first."""
        head = {"id": -1, "slots": [{"index": 0, "status": 5, "type": "PLA", "color": [1, 1, 1]},
                                    {"index": 1, "status": 0, "type": "", "color": [0, 0, 0]},
                                    {"index": 2, "status": 5, "type": "PETG", "color": [20, 40, 60]}]}
        ams = self.push(boxes=[head, ACE0])["ams"]
        self.assertEqual([(u["id"], u["display_name"]) for u in ams["ams"]], [("0", "ACE 1"), ("1", "Spool holder")])
        self.assertEqual(ams["ams"][0]["tray"][1]["tray_type"], "PETG")
        holder = ams["ams"][1]["tray"]
        self.assertEqual([t["id"] for t in holder], ["0", "1", "2", "3"])   # the Device tab draws 4-tray units only
        self.assertEqual([t["tray_type"] for t in holder], ["PLA", "", "PETG", ""])
        self.assertEqual(holder[2]["tray_color"], "14283CFF")
        self.assertEqual([t.get("tray_slot_placeholder") for t in holder], [None, "1", None, "1"])
        self.assertEqual(ams["ams_exist_bits"], "3")
        self.assertEqual(ams["tray_exist_bits"], "5B")   # ACE 0, 1, 3; holder 1 and 3 (trays 4, 6)

    def test_two_aces_and_the_spool_holder(self):
        """Chained ACE units (box ids 0, 1) are units 0 and 1, the holder unit 2: N x 4 + 3 sources."""
        head = {"id": -1, "slots": [{"index": i, "status": 5, "type": "PLA", "color": [i, i, i]} for i in range(3)]}
        ams = self.push(boxes=[head, ACE0, ACE1])["ams"]
        self.assertEqual([(u["id"], u["display_name"]) for u in ams["ams"]],
                         [("0", "ACE 1"), ("1", "ACE 2"), ("2", "Spool holder")])
        self.assertEqual(ams["ams_exist_bits"], "7")
        slots, mode = slots_of([head, ACE0, ACE1])
        self.assertEqual([ace.slot_to_print_ams_index(s, mode) for s in slots if s["box_id"] == 1], [8])
        self.assertEqual([ace.slot_to_print_ams_index(s, mode) for s in slots if s["box_id"] < 0], [0, 1, 2])

    def test_unit_names(self):
        ams = self.push(boxes=[ACE0, ACE1])["ams"]["ams"]
        self.assertEqual([u["display_name"] for u in ams], ["ACE 1", "ACE 2"])
        self.assertEqual(len(ams[1]["tray"]), 4)


class Replies(unittest.TestCase):
    def test_version(self):
        r = bambu.version_reply("2.1.0", "Anycubic Kobra X")
        self.assertEqual(r["info"]["command"], "get_version")
        self.assertEqual(r["info"]["module"][0], {"name": "ota", "sw_ver": "2.1.0", "product_name": "Anycubic Kobra X"})

    def test_access_code(self):
        self.assertEqual(bambu.access_code_reply("1234"), {"system": {"command": "get_access_code", "access_code": "1234"}})


def cmd(obj):
    return bambu.parse_command(json.dumps(obj))


class ParseCommand(unittest.TestCase):
    def test_print_controls(self):
        for name in ("pause", "resume", "stop"):
            self.assertEqual(cmd({"print": {"command": name, "sequence_id": "3"}})["kind"], name)

    def test_info_system_pushing(self):
        self.assertEqual(cmd({"info": {"command": "get_version"}})["kind"], "get_version")
        self.assertEqual(cmd({"system": {"command": "get_access_code"}})["kind"], "get_access_code")
        self.assertEqual(cmd({"pushing": {"command": "pushall"}})["kind"], "pushall")
        # M7: the host sends pushing start on a timer until it sees a push (DevManager.cpp:262-268): never -7010
        self.assertEqual(cmd({"pushing": {"command": "start"}})["kind"], "pushall")
        self.assertEqual(cmd({"pushing": {"command": "stop"}})["kind"], "noop")

    def test_temperatures(self):
        self.assertEqual(cmd({"print": {"command": "set_bed_temp", "temp": 60}}), {"kind": "set_temp", "bed": 60, "seq": ""})
        self.assertEqual(cmd({"print": {"command": "set_nozzle_temp", "target_temp": 210, "extruder_index": 0}})["nozzle"], 210)
        self.assertEqual(cmd({"print": {"command": "set_nozzle_temp", "target_temp": 210, "extruder_index": 1}})["kind"],
                         "unsupported")

    def test_gcode_subset(self):
        def g(text):
            return cmd({"print": {"command": "gcode_line", "param": text, "sequence_id": "7"}})
        self.assertEqual(g("M104 S215\n"), {"kind": "set_temp", "nozzle": 215, "seq": "7", "gcode": True})
        self.assertEqual(g("M140 S0\n")["bed"], 0)
        self.assertEqual(g("M106 P1 S255 \n")["pct"], 100)
        self.assertEqual(g("M106 P1 S128 \n")["pct"], 50)
        self.assertEqual(g("M106 P2 S255 \n")["kind"], "unsupported")
        self.assertEqual(g("G28 \n")["axes"], "xyz")
        self.assertEqual(g("G28 X\n")["kind"], "unsupported")
        self.assertEqual(g("G28 Z\n")["axes"], "z")
        self.assertEqual(g("G91 \nG1 X10.0 F3000\nG90 \n"), {"kind": "move", "axis": "x", "distance": 10.0, "seq": "7",
                                                               "gcode": True})
        self.assertEqual(g("G91 \nG1 Z-1.0 F600\nG90 \n")["distance"], -1.0)
        self.assertEqual(g("G90 \n")["kind"], "noop")
        for unsupported in ("M83 \nG0 E10.0 F300\n", "G29 \n", "M112\n", "G1 X10\n", "M104 S20 T1\n", "", "M104\n"):
            self.assertEqual(g(unsupported)["kind"], "unsupported", unsupported)

    def test_a_fan_speed_that_is_not_a_number_is_never_full(self):
        """Review r4 (Gemini): "nan"/"inf" clamped to 100 %."""
        for speed in ("nan", "inf", float("nan"), float("inf")):
            self.assertNotEqual(cmd({"print": {"command": "set_fan", "fan_index": 1, "speed": speed}}).get("pct"), 100)

    def test_fan_speed_light(self):
        self.assertEqual(cmd({"print": {"command": "set_fan", "fan_index": 1, "speed": 40}})["pct"], 40)
        self.assertEqual(cmd({"print": {"command": "set_fan", "fan_index": 3, "speed": 40}})["kind"], "unsupported")
        self.assertEqual(cmd({"print": {"command": "print_speed", "param": "3"}}), {"kind": "set_speed", "mode": 3, "seq": ""})
        self.assertEqual(cmd({"print": {"command": "print_speed", "param": "4"}})["kind"], "unsupported")   # ludicrous
        self.assertEqual(cmd({"print": {"command": "print_speed", "param": "9"}})["kind"], "unsupported")
        self.assertEqual(cmd({"system": {"command": "ledctrl", "led_node": "chamber_light", "led_mode": "off"}}),
                         {"kind": "set_light", "on": False, "seq": ""})
        self.assertEqual(cmd({"system": {"command": "ledctrl", "led_node": "work_light", "led_mode": "on"}})["kind"],
                         "unsupported")

    def test_ams(self):
        self.assertEqual(cmd({"print": {"command": "ams_filament_setting", "ams_id": 1, "slot_id": 2,
                                        "tray_color": "00FF00FF", "tray_type": "PETG"}}),
                         {"kind": "slot_set", "tray": 6, "type": "PETG", "colour": "#00FF00", "seq": ""})
        self.assertEqual(cmd({"print": {"command": "ams_change_filament", "ams_id": 0, "slot_id": 3, "target": 3}}),
                         {"kind": "slot_feed", "tray": 3, "seq": ""})
        self.assertEqual(cmd({"print": {"command": "ams_change_filament", "ams_id": 0, "slot_id": 255, "target": 255}}),
                         {"kind": "slot_retract", "seq": ""})
        self.assertEqual(cmd({"print": {"command": "ams_control", "param": "resume"}})["kind"], "unsupported")
        self.assertEqual(cmd({"print": {"command": "ams_filament_setting", "ams_id": 0, "slot_id": 0,
                                        "tray_color": "zz", "tray_type": "PLA"}})["kind"], "unsupported")

    def test_unsupported_and_invalid(self):
        self.assertEqual(cmd({"print": {"command": "skip_objects", "obj_list": [1]}})["kind"], "unsupported")
        self.assertEqual(cmd({"print": {"command": "calibration"}})["kind"], "unsupported")
        self.assertEqual(cmd({"camera": {"command": "ipcam_record_set"}})["kind"], "unsupported")
        self.assertEqual(bambu.parse_command("{nope")["kind"], "invalid")
        self.assertEqual(bambu.parse_command("[1]")["kind"], "invalid")
        self.assertEqual(cmd({"print": {"command": 3}})["kind"], "invalid")

    def test_gcode_reply(self):
        r = bambu.gcode_reply({"kind": "set_temp", "seq": "7", "gcode": True}, "M104 S1\n", True)
        self.assertEqual(r, {"print": {"command": "gcode_line", "sequence_id": "7", "param": "M104 S1\n", "result": "success"}})


class BadSlotIndex(unittest.TestCase):
    def test_negative_index_is_skipped(self):   # L9: one bad slot never breaks every push
        box = {"id": 0, "slots": [{"index": -1, "status": 5, "type": "PLA", "color": [1, 2, 3]},
                                  {"index": 1, "status": 5, "type": "PLA", "color": [1, 2, 3]}]}
        slots, mode = slots_of([box])
        trays = bambu.push_status(view(), slots, mode)["print"]["ams"]["ams"][0]["tray"]
        self.assertEqual([t["id"] for t in trays if t.get("tray_type")], ["1"])


if __name__ == "__main__":
    unittest.main()
