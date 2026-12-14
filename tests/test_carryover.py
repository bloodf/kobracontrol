"""Saved printers survive a new storage folder (Orca Cloud comment 56708fd0: "I have to re-add all my printers after
each update"). OrcaSlicer keys a plugin's storage folder by its install: the wheel's file name for a file install
(a browser saves a second download as "kobracontrol_any (1).whl"), the Orca Cloud listing and the signed-in Orca
account for a subscription. A new key starts empty, so Kobra Control looked like a new install. A fresh storage
folder now takes the settings of the newest earlier Kobra Control folder under the same plugin_data."""

import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol")]

import carryover  # noqa: E402
import usage  # noqa: E402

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

    def test_ledger_tls_and_web_token_come_along_and_secrets_stay_private(self):
        """KBR-017: prints waiting to be booked, the found certificate and pins, the web token; secrets 0600."""
        job = usage.Job("192.0.2.5", "a.gcode", {0: 12.5})
        old = self.kobra("kobracontrol_any", extra={"cloud.json": {"token": "t"}, "bridge_key.txt": "k",
                                                   "web_access.json": {"digest": "d"}})
        usage.LedgerStore(os.path.join(old, "usage_ledger.json")).save([job], [{"id": "u1", "grams": 2.0}])
        os.makedirs(os.path.join(old, "tls"))
        for name in ("client.pem", "client.key"):
            with open(os.path.join(old, "tls", name), "w", encoding="utf-8") as f:
                f.write(name)
        new = self.folder("kobracontrol_any (1)")
        mine = usage.Job("192.0.2.6", "b.gcode", {0: 1.0})   # already in the new folder: kept
        usage.LedgerStore(os.path.join(new, "usage_ledger.json")).save([mine], [{"id": "u2", "grams": 1.0}])
        self.assertEqual(carryover.recover(new), old)
        jobs, unconfirmed, _ = usage.LedgerStore(os.path.join(new, "usage_ledger.json")).read()
        self.assertEqual(sorted(j.path for j in jobs), ["a.gcode", "b.gcode"])
        self.assertEqual(sorted(u["id"] for u in unconfirmed), ["u1", "u2"])
        for name in ("client.pem", "client.key"):
            self.assertTrue(os.path.isfile(os.path.join(new, "tls", name)), name)
        self.assertTrue(os.path.isfile(os.path.join(new, "web_access.json")))
        if os.name == "posix":
            for name in ("cloud.json", "bridge_key.txt", "web_access.json", os.path.join("tls", "client.key")):
                self.assertEqual(os.stat(os.path.join(new, name)).st_mode & 0o777, 0o600, name)

    def test_subscription_takes_a_file_install_and_the_newest_wins(self):
        self.kobra("kobracontrol_any", settings={**PRINTERS, "printer_name": "old"}, age=3600)
        newer = self.kobra("_subscribed", "user1", "old-listing", settings={**PRINTERS, "printer_name": "newer"}, age=60)
        new = self.folder("_subscribed", "user1", "5d572581-28dc-4c72-a044-36a3d26f7982")
        self.assertEqual(carryover.recover(new), newer)

    def test_another_orca_account_is_never_read(self):
        """Its folder holds that account's Anycubic sign-in (cloud.json)."""
        self.kobra("_subscribed", "user2", "5d572581-28dc-4c72-a044-36a3d26f7982", extra={"cloud.json": "{}"})
        self.assertEqual(carryover.recover(self.folder("_subscribed", "user1", "5d572581-28dc-4c72-a044-36a3d26f7982")), "")

    def test_file_install_takes_the_orca_cloud_install_without_its_sign_ins(self):
        """KBR-039: moving from the Orca Cloud copy back to a sideloaded wheel keeps the printers. A file install's
        folder is not keyed by Orca account, so it never takes cloud.json (the Anycubic sign-in) or bridge_key.txt."""
        cloud = self.kobra("_subscribed", "user1", "5d572581-28dc-4c72-a044-36a3d26f7982",
                           extra={"addresses.json": {"p": "192.0.2.5"}, "cloud.json": {"token": "t"},
                                  "bridge_key.txt": "k", "wizard.json": {"done": True}})
        new = self.folder("kobracontrol_any")
        self.assertEqual(carryover.recover(new), cloud)
        with open(os.path.join(new, "settings.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["printers"], PRINTERS["printers"])
        self.assertTrue(os.path.exists(os.path.join(new, "addresses.json")))
        for name in ("cloud.json", "bridge_key.txt"):
            self.assertFalse(os.path.exists(os.path.join(new, name)), name)

    def test_file_install_never_takes_tls_ledger_or_web_token_from_an_orca_cloud_install(self):
        """Like cloud.json: an Orca Cloud copy gives a file install SHARED_FILES only; the web token digest, tls/ and the
        ledger come from the newest file install, or not at all."""
        cloud = self.kobra("_subscribed", "user1", "listing", extra={"web_access.json": {"digest": "d"},
                                                                   "holder.json": {"h": 1}})
        usage.LedgerStore(os.path.join(cloud, "usage_ledger.json")).save([usage.Job("192.0.2.5", "a.gcode", {0: 1.0})], [])
        os.makedirs(os.path.join(cloud, "tls"))
        with open(os.path.join(cloud, "tls", "client.key"), "w", encoding="utf-8") as f:
            f.write("k")
        new = self.folder("kobracontrol_any")
        self.assertEqual(carryover.recover(new), cloud)
        self.assertTrue(os.path.exists(os.path.join(new, "holder.json")))
        for name in ("web_access.json", "tls", "usage_ledger.json"):
            self.assertFalse(os.path.exists(os.path.join(new, name)), name)

    def test_file_install_takes_the_newest_of_file_and_cloud_installs(self):
        self.kobra("kobracontrol_any", settings={**PRINTERS, "printer_name": "old"}, age=3600)
        cloud = self.kobra("_subscribed", "user1", "listing", settings={**PRINTERS, "printer_name": "cloud"}, age=60)
        self.assertEqual(carryover.recover(self.folder("kobracontrol_any (1)")), cloud)
        with open(os.path.join(self.data, "kobracontrol_any (1)", "settings.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["printer_name"], "cloud")

    def test_wheel_cloud_wheel_keeps_the_sign_in_of_the_earlier_wheel(self):
        """The Orca Cloud copy gives the printers; the sign-in and key it can't give come from the newest file install."""
        self.kobra("kobracontrol_any", settings={**PRINTERS, "printer_name": "wheel"}, age=3600,
                   extra={"cloud.json": {"token": "wheel"}, "bridge_key.txt": "wheel-key"})
        cloud = self.kobra("_subscribed", "user1", "listing", settings={**PRINTERS, "printer_name": "cloud"}, age=60,
                           extra={"cloud.json": {"token": "cloud"}, "bridge_key.txt": "cloud-key"})
        new = self.folder("kobracontrol_any (1)")
        self.assertEqual(carryover.recover(new), cloud)

        def read(name):
            return Path(new, name).read_text(encoding="utf-8")

        self.assertEqual(json.loads(read("settings.json"))["printer_name"], "cloud")
        self.assertEqual((json.loads(read("cloud.json")), read("bridge_key.txt")), ({"token": "wheel"}, "wheel-key"))

    def test_a_sign_out_in_the_newest_install_stays_signed_out(self):
        self.kobra("kobracontrol_any", age=3600, extra={"cloud.json": {"token": "old"}})
        newest = self.kobra("kobracontrol_any (1)", age=60)   # signed out: no cloud.json
        new = self.folder("kobracontrol_any (2)")
        self.assertEqual(carryover.recover(new), newest)
        self.assertFalse(os.path.exists(os.path.join(new, "cloud.json")))

    def test_file_install_never_guesses_between_two_orca_accounts(self):
        """Kobra Control can't tell which Orca account is signed in, so with two accounts' copies it takes neither."""
        self.kobra("_subscribed", "user1", "listing", age=60)
        self.kobra("_subscribed", "user2", "listing", age=30)
        self.folder("_subscribed", "user3", "other-plugin", files={"settings.json": PRINTERS})   # not Kobra Control
        new = self.folder("kobracontrol_any")
        self.assertEqual(carryover.recover(new), "")
        self.assertFalse(os.path.exists(os.path.join(new, "settings.json")))
        old = self.kobra("kobracontrol_old", age=3600)   # file installs are still taken
        self.assertEqual(carryover.recover(new), old)

    def test_file_install_never_overwrites_its_own_files(self):
        self.kobra("_subscribed", "user1", "listing", extra={"addresses.json": {"p": "192.0.2.5"}})
        new = self.folder("kobracontrol_any", files={"addresses.json": {"mine": "198.51.100.1"}})
        self.assertTrue(carryover.recover(new))
        with open(os.path.join(new, "addresses.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"mine": "198.51.100.1"})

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
