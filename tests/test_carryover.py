"""Saved printers survive a new storage folder (Orca Cloud comment 56708fd0: "I have to re-add all my printers after
each update"). OrcaSlicer keys a plugin's storage folder by its install: the wheel's file name for a file install
(a browser saves a second download as "kobracontrol_any (1).whl"), the Orca Cloud listing and the signed-in Orca
account for a subscription. A new key starts empty, so Kobra Control looked like a new install. A fresh storage
folder now takes the settings of the newest earlier Kobra Control folder under the same plugin_data."""

import json
import os
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol")]

import carryover  # noqa: E402

PRINTERS = {"printers": [{"id": "a1", "name": "IMP1", "host": "192.0.2.5", "cloud": ""}], "active_printer": "a1"}


class CarryOver(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = os.path.join(self.tmp.name, "orca_plugins", "plugin_data")

    def tearDown(self):
        self.tmp.cleanup()

    def folder(self, *parts, files=None, age=0):
        path = os.path.join(self.data, *parts)
        os.makedirs(path, exist_ok=True)
        for name, value in (files or {}).items():
            full = os.path.join(path, name)
            with open(full, "w", encoding="utf-8") as f:
                f.write(value if isinstance(value, str) else json.dumps(value))
            stamp = time.time() - age
            os.utime(full, (stamp, stamp))
        return path

    def kobra(self, *parts, settings=PRINTERS, age=0, extra=None):
        return self.folder(*parts, files={"kobracontrol-icon.png": "x", "settings.json": settings, **(extra or {})}, age=age)

    def test_new_file_name_takes_the_old_install_settings(self):
        old = self.kobra("kobracontrol_any", extra={"addresses.json": {"p": "192.0.2.5"}, "bridge_key.txt": "k",
                                                   "cloud.json": {"token": "t"}, "wizard.json": {"done": True}})
        new = self.folder("kobracontrol_any (1)")
        self.assertEqual(carryover.recover(new), old)
        with open(os.path.join(new, "settings.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["printers"], PRINTERS["printers"])
        for name in ("addresses.json", "bridge_key.txt", "cloud.json", "wizard.json"):
            self.assertTrue(os.path.exists(os.path.join(new, name)), name)

    def test_subscription_takes_a_file_install_and_the_newest_wins(self):
        self.kobra("kobracontrol_any", settings={**PRINTERS, "printer_name": "old"}, age=3600)
        newer = self.kobra("_subscribed", "user1", "old-listing", settings={**PRINTERS, "printer_name": "newer"}, age=60)
        new = self.folder("_subscribed", "user1", "5d572581-28dc-4c72-a044-36a3d26f7982")
        self.assertEqual(carryover.recover(new), newer)

    def test_another_orca_account_is_never_read(self):
        """Its folder holds that account's Anycubic sign-in (cloud.json)."""
        self.kobra("_subscribed", "user2", "5d572581-28dc-4c72-a044-36a3d26f7982", extra={"cloud.json": "{}"})
        self.assertEqual(carryover.recover(self.folder("_subscribed", "user1", "5d572581-28dc-4c72-a044-36a3d26f7982")), "")
        self.assertEqual(carryover.recover(self.folder("kobracontrol_any")), "")

    def test_other_plugins_and_empty_settings_are_never_taken(self):
        self.folder("u1control_any", files={"u1control-icon.png": "x", "settings.json": PRINTERS})
        self.kobra("kobra_empty", settings={"ui_language": "pt-BR"})
        new = self.folder("kobracontrol_any")
        self.assertEqual(carryover.recover(new), "")
        self.assertFalse(os.path.exists(os.path.join(new, "settings.json")))

    def test_a_folder_in_use_is_left_alone(self):
        self.kobra("kobracontrol_any (1)", age=3600)
        own = self.kobra("kobracontrol_any", settings={"printers": [], "printer_name": "mine"})
        self.assertEqual(carryover.recover(own), "")
        with open(os.path.join(own, "settings.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["printer_name"], "mine")

    def test_no_plugin_data_folder_finds_nothing(self):
        lone = os.path.join(self.tmp.name, "elsewhere", "kobracontrol")
        os.makedirs(lone)
        self.assertEqual(carryover.recover(lone), "")
        self.assertEqual(carryover.recover(""), "")

    def test_a_damaged_settings_file_is_skipped(self):
        self.kobra("broken", settings="{not json")
        good = self.kobra("good", age=3600)
        self.assertEqual(carryover.recover(self.folder("fresh")), good)


if __name__ == "__main__":
    unittest.main()
