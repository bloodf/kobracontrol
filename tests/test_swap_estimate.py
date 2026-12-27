"""Kobra X filament change time and purge from the G-code's ";;;" change commands (gcode_check.swap_estimate, GitHub #239).

The fixtures are the two G-code excerpts attached to #239: the same two changes sliced by OrcaSlicer 2.5.4
(machine_load_filament_time = 38) and by Anycubic Slicer Next 2.0.0.7 (machine_load_filament_time = 0), which wrote
its own time before and after each block: 3.002 s .. 39.406 s and 295.281 s .. 327.403 s."""

import math
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol")]

import gcode_check as gc  # noqa: E402
import printsetup as ps  # noqa: E402

FIXTURES = os.path.join(ROOT, "tests", "fixtures")
ORCA = os.path.join(FIXTURES, "issue239_orca.gcode")
ANYCUBIC = os.path.join(FIXTURES, "issue239_anycubic.gcode")
ANYCUBIC_S = (39.406 - 3.002, 327.403 - 295.281)   # 36.404 s, 32.122 s
NET_E = (50.6978, 35.2732)   # mm: -2 -2 +5 -33, then +8 +13, the purge, -2 +2
ORCA_S = 6 * 3600 + 55 * 60 + 49
BLOCK = """; FLUSH_START
;;; SET_VELOCITY_LIMIT VELOCITY=350 ACCEL=10000
;;; G1 E-10 F600
;;; M400 P2000
T1
;;; G1 E30 F300
%s; FLUSH_END
"""


def text(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def blocks(path):
    """Each block's lines in the order of the file."""
    import mmap
    with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
        return [lines for _, lines in gc._blocks(mm)]


def grams(mm, diameter, density):
    return mm * math.pi * diameter * diameter / 4 * density / 1000


class SampleBlocks(unittest.TestCase):
    # Where the nozzle was before each block: the moves after it in Anycubic's file, at the layer's height.
    BEFORE = ([129.602, 174.098, 0.2], [131.663, 164.722, 0.36])

    def test_each_block_takes_what_anycubic_slicer_next_says(self):
        for path in (ORCA, ANYCUBIC):
            found = [gc.flush_block(lines, at, {}) for lines, at in zip(blocks(path), self.BEFORE)]
            for block, want, net, tool in zip(found, ANYCUBIC_S, NET_E, (2, 0)):
                self.assertAlmostEqual(block["seconds"], want, delta=0.5, msg=path)
                self.assertAlmostEqual(block["net_e"], net, places=3)
                self.assertEqual(block["tool"], tool)
                self.assertFalse(block["external"])

    def test_anycubic_rewritten_lines_read_the_same(self):
        # ";;; G1 E1.23395;;; G1 E1.23395 F300": the command ends at the next ";". The second block differs only in
        # its Z (0.96 and 3.36 against 0.8 and 3.2), started from the layer's height in each file.
        orca = [gc.flush_block(b, [100, 100, z], {}) for b, z in zip(blocks(ORCA), (0.2, 0.2))]
        anycubic = [gc.flush_block(b, [100, 100, z], {}) for b, z in zip(blocks(ANYCUBIC), (0.2, 0.36))]
        for a, b in zip(orca, anycubic):
            self.assertAlmostEqual(a["seconds"], b["seconds"], places=6)
            self.assertAlmostEqual(a["net_e"], b["net_e"], places=6)

    def test_an_unknown_position_costs_its_first_move_nothing(self):
        lines = blocks(ORCA)[0]
        unknown = gc.flush_block(lines, [None, None, None], {})["seconds"]
        known = gc.flush_block(lines, self.BEFORE[0], {})["seconds"]
        self.assertLess(unknown, known)
        self.assertAlmostEqual(unknown, ANYCUBIC_S[0], delta=1.0)

    def test_extruder_limits_slow_only_extruder_moves(self):
        lines = blocks(ORCA)[0]
        free = gc.flush_block(lines, self.BEFORE[0], {})["seconds"]
        capped = gc.flush_block(lines, self.BEFORE[0], {"speed_e": 2, "accel_e+": 500, "accel_e-": 500})["seconds"]
        self.assertGreater(capped, free + 10)


class SwapEstimate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def write(self, body, name="x.gcode"):
        path = os.path.join(self.tmp.name, name)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(body)
        return path

    def test_orca_fixed_38_s_per_change_is_replaced(self):
        out = ps.gcode_summary(ORCA)
        kx = out["kobra_x"]
        swap = sum(gc.flush_block(b, [None] * 3, {})["seconds"] for b in blocks(ORCA))
        self.assertEqual((kx["changes"], kx["orca_changes"], kx["fixed_s"], kx["orca_s"]), (2, 385, 38, ORCA_S))
        self.assertAlmostEqual(kx["swap_s"], swap, delta=0.05)
        self.assertEqual(kx["seconds"], round(ORCA_S - 2 * 38 + swap))
        purge = grams(NET_E[0], 1.75, 1.26) + grams(NET_E[1], 1.75, 1.36)   # T2 (slot 3) and T0 (slot 1) densities
        self.assertFalse(kx["purge_counted"])
        self.assertAlmostEqual(kx["purge_g"], purge, places=2)
        self.assertAlmostEqual(kx["grams"], out["grams"] + purge, places=2)

    def test_load_time_0_adds_the_changes(self):
        kx = ps.gcode_summary(ANYCUBIC)["kobra_x"]
        self.assertEqual(kx["fixed_s"], 0)
        self.assertEqual(kx["seconds"], round(kx["orca_s"] + sum(gc.flush_block(b, [None] * 3, {})["seconds"]
                                                                   for b in blocks(ANYCUBIC))))

    def test_unload_and_tool_change_times_are_replaced_too(self):
        head = "; estimated printing time (normal mode) = 1h\n; machine_load_filament_time = 10\n" \
               "; machine_unload_filament_time = 5\n; machine_tool_change_time = 2\n"
        kx = ps.gcode_summary(self.write(head + (BLOCK % "") * 3))["kobra_x"]
        self.assertEqual((kx["changes"], kx["fixed_s"]), (3, 17))
        self.assertEqual(kx["seconds"], round(3600 - 3 * 17 + kx["swap_s"]))

    def test_external_purge_is_not_counted_twice(self):
        head = "; total filament used [g] = 10\n; filament used [g] = 4, 6\n; filament_type = PLA;PLA\n"
        kx = ps.gcode_summary(self.write(head + BLOCK % "; EXTERNAL_PURGE 20\n" + BLOCK % ""))["kobra_x"]
        self.assertTrue(kx["purge_counted"])
        self.assertEqual((kx["purge_g"], kx["grams"]), (0, 10))

    def test_purge_in_prime_tower_is_not_counted_twice(self):
        head = "; filament used [g] = 4, 6\n; filament_type = PLA;PLA\n; purge_in_prime_tower = 1\n"
        kx = ps.gcode_summary(self.write(head + BLOCK % ""))["kobra_x"]
        self.assertTrue(kx["purge_counted"])
        self.assertEqual((kx["purge_g"], kx["grams"]), (0, 10))

    def test_uncounted_purge_uses_the_slot_or_the_default_filament(self):
        head = "; filament used [g] = 4, 6\n; filament_type = PLA;PLA\n; filament_diameter = 1.75,2.85\n" \
               "; filament_density = 1.24,bad\n"
        kx = ps.gcode_summary(self.write(head + BLOCK % ""))["kobra_x"]
        self.assertAlmostEqual(kx["purge_g"], round(grams(20, 2.85, gc.DENSITY), 2))   # T1: own diameter, default density
        kx = ps.gcode_summary(self.write(BLOCK % ""))["kobra_x"]
        self.assertAlmostEqual(kx["purge_g"], round(grams(20, gc.DIAMETER, gc.DENSITY), 2))

    def test_the_nozzle_position_before_a_block_is_taken_from_the_print(self):
        block = "; FLUSH_START\n;;; G1 X200 F6000\nT1\n; FLUSH_END\n"
        moved = ps.gcode_summary(self.write("G1 X10 Y10\nG1 Z0.2\nG1 X20 E1\n" + block))["kobra_x"]
        self.assertAlmostEqual(moved["swap_s"], 1.8)   # 180 mm at 100 mm/s, no acceleration limit given
        unknown = ps.gcode_summary(self.write(block))["kobra_x"]
        self.assertEqual(unknown["swap_s"], 0)

    def test_dwells(self):
        block = "; FLUSH_START\n;;; M400 P1500\n;;; G4 P500\n;;; G4 S2\nT1\n; FLUSH_END\n"
        self.assertEqual(ps.gcode_summary(self.write(block))["kobra_x"]["swap_s"], 4.0)

    def test_templates_in_the_settings_block_are_never_read(self):
        config = "; CONFIG_BLOCK_START\n" + BLOCK % "" + "; CONFIG_BLOCK_END\n"
        self.assertNotIn("kobra_x", ps.gcode_summary(self.write("G1 X1\n" + config)))
        kx = ps.gcode_summary(self.write(BLOCK % "" + config))["kobra_x"]
        self.assertEqual(kx["changes"], 1)
        one_line = "; change_filament_gcode = ; FLUSH_START\\n;;; M400 P1000\\nT[next_extruder]\\n; FLUSH_END\n"
        self.assertNotIn("kobra_x", ps.gcode_summary(self.write("; CONFIG_BLOCK_START\n" + one_line + "; CONFIG_BLOCK_END\n")))

    def test_no_kobra_x_blocks_change_nothing(self):
        for body in (text(os.path.join(FIXTURES, "gcode", "good.gcode")),    # other printers, single colour
                     "; FLUSH_START\nT1\n; FLUSH_END\n",                       # a block without ;;; commands
                     "; FLUSH_START\n;;; M400 P1000\n",                         # never ended
                     "; FLUSH_STARTED\n;;; M400 P1000\n; FLUSH_END\n",
                     ""):
            self.assertNotIn("kobra_x", ps.gcode_summary(self.write(body)), body[:40])
        self.assertIsNone(gc.swap_estimate(os.path.join(self.tmp.name, "none.gcode"), {}, 0, 0))

    def test_words_that_are_not_numbers_are_left_out(self):
        block = "; FLUSH_START\n;;; G1 Xnan F6000\n;;; G1 Einf\n;;; M400 Pabc\n;;; M400 P1000\nT1\n; FLUSH_END\n"
        self.assertEqual(ps.gcode_summary(self.write("G1 X1 Y1 Z1\n" + block))["kobra_x"]["swap_s"], 1.0)

    def test_never_below_zero(self):
        head = "; estimated printing time (normal mode) = 10s\n; machine_load_filament_time = 60\n"
        self.assertEqual(ps.gcode_summary(self.write(head + BLOCK % ""))["kobra_x"]["seconds"], 0)

    def test_crlf_files(self):
        body = (BLOCK % "").replace("\n", "\r\n")
        path = os.path.join(self.tmp.name, "crlf.gcode")
        with open(path, "wb") as f:
            f.write(body.encode())
        self.assertEqual(ps.gcode_summary(path)["kobra_x"]["changes"], 1)


if __name__ == "__main__":
    unittest.main()
