import json
import os
import sys
import shutil
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol")]

import settings  # noqa: E402


class StoreTests(unittest.TestCase):
    def test_an_invalid_combination_preserves_the_entire_saved_record(self):
        st = settings.Store()
        st.update({"printers": [{"id": "a", "host": "192.0.2.11", "name": "Office"}], "active_printer": "a"})
        before = st.raw()
        with self.assertRaises(settings.InvalidSettings) as error:
            st.update({"host": "", "printer_name": "Study", "camera_url": "https://camera.invalid/live",
                       "ffmpeg_path": "/another/ffmpeg"})
        self.assertEqual(error.exception.keys, ["host"])
        self.assertEqual(st.raw(), before)
        st.update({"cloud_printer": "1234"})
        st.update({"host": "", "printer_name": "Study", "camera_url": "https://camera.invalid/live"})
        self.assertEqual(st.effective()["printers"], [{"id": "a", "name": "Study", "host": "", "cloud": "1234",
                                                      "camera_url": "https://camera.invalid/live"}])

    @unittest.skipIf(os.name == "nt", "POSIX file modes")
    def test_the_file_and_its_backup_are_private(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        path = os.path.join(folder, "settings.json")
        settings.Store(path).update({"printer_name": "Hall", "camera_url": "rtsp://user:pw@192.0.2.5/live"})
        for name in (path, path + ".bak"):
            self.assertEqual(os.stat(name).st_mode & 0o777, 0o600, name)
        self.assertEqual(settings.Store(path).effective()["printer_name"], "Hall")
        self.assertFalse([n for n in os.listdir(folder) if n.endswith(".tmp")])

    def test_same_length_rename_with_a_preserved_timestamp_cannot_be_overwritten(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "settings.json")
            writer = settings.Store(path)
            old = writer.update({"printers": [{"id": "a", "name": "Desk", "host": "192.0.2.1"}],
                                 "active_printer": "a"})
            reader = settings.Store(path)
            before = os.stat(path)
            settings.Store(path).update({"printer_name": "Hall"})
            self.assertEqual(before.st_size, os.stat(path).st_size)
            os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
            with self.subTest("an atomic replacement also refreshes ordinary readers"):
                self.assertEqual(reader.effective()["printer_name"], "Hall")
            # A filesystem with coarse metadata can even return the entire old stamp. Saves read under lock.
            with mock.patch.object(writer, "_stat", return_value=writer._stamp), self.assertRaises(settings.PrinterChanged):
                writer.update({"host": "192.0.2.33"}, guard=settings.printer_guard(old))
            latest = settings.Store(path).effective()
            self.assertEqual((latest["printer_name"], latest["host"]), ("Hall", "192.0.2.1"))

    def test_a_selection_preserves_concurrent_edits_and_guarded_saves_detect_conflicts(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "settings.json")
            a, b = settings.Store(path), settings.Store(path)
            old = a.update({"printers": [{"id": "a", "host": "192.0.2.11", "name": "Office"},
                                          {"id": "b", "host": "192.0.2.12", "name": "Desk"}], "active_printer": "a"})
            b.update({"printer_name": "Study"})
            # An older caller sent the last unchanged list along with the ID.
            selected = a.update({"printers": old["printers"], "active_printer": "b"})
            self.assertEqual(selected["printers"][0]["name"], "Study")
            self.assertEqual(b.effective()["active_printer"], "b")
            guard = settings.printer_guard(selected)
            full = settings.printer_guard(selected, full=True)
            b.update({"active_printer": "a"})
            with self.assertRaises(settings.PrinterChanged):
                a.update({"camera_url": "https://camera.invalid/live", "host": "192.0.2.30"}, guard=guard)
            self.assertEqual(b.effective()["host"], "192.0.2.11")
            b.update({"active_printer": "b", "printer_name": "Office 2"})
            with self.assertRaises(settings.PrinterChanged):
                a.update({"host": "192.0.2.40"}, guard=guard)
            with self.assertRaises(settings.PrinterChanged):
                a.update({"printers": selected["printers"][1:], "active_printer": "b"}, guard=full)
            self.assertEqual(b.effective()["printer_name"], "Office 2")
            self.assertEqual(len(b.effective()["printers"]), 2)
            b.update({"printers": selected["printers"][:1], "active_printer": "a"})
            with self.assertRaises(settings.PrinterChanged):
                a.update({"active_printer": "b"}, select=True)
            self.assertEqual(b.effective()["active_printer"], "a")

    def test_connection_address_of_another_saved_printer_drops_nothing(self):
        """Settings > Connection on the printer in use, set to an address (or cloud printer) another saved printer has:
        refused, both printers and the one in use stay (it used to drop one, leaving active_printer dangling)."""
        two = [{"id": "a", "name": "P1", "host": "192.0.2.50", "cloud": "12345"},
               {"id": "b", "name": "P2", "host": "192.0.2.51", "cloud": ""}]
        for active, change in (("b", {"host": "192.0.2.50:7125"}), ("a", {"host": "192.0.2.51"}),
                               ("b", {"cloud_printer": "12345"})):
            st = settings.Store()
            st.update({"printers": two, "active_printer": active})
            with self.assertRaises(ValueError):
                st.update(change)
            self.assertEqual(st.effective()["printers"], two)
            self.assertEqual(st.effective()["active_printer"], active)
        st = settings.Store()
        st.update({"printers": two, "active_printer": "b"})
        self.assertEqual(st.update({"host": "192.0.2.52", "printer_name": "P2"})["printers"][1]["host"], "192.0.2.52")

    def test_defaults_without_storage(self):
        s = settings.Store().effective()
        self.assertEqual(s, settings.DEFAULTS)
        self.assertEqual(s["printer_name"], "Anycubic Kobra X")
        self.assertFalse(s["camera_enabled"])   # the camera stays off until the user turns it on
        self.assertEqual(s["ui_language"], "auto")

    def test_a_file_that_cannot_be_read_now_is_never_overwritten(self):
        """Review r2 (Gemini): settings.json unreadable for a moment (a lock, a permission) made update() save the
        defaults plus the change over both settings.json and settings.json.bak: every saved printer was gone."""
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, "settings.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"host": "192.0.2.10", "printer_name": "Shop"}, f)
        st = settings.Store(path, log=lambda m: None)
        real = settings.Store._parse

        def locked(p):
            if p == path:
                raise PermissionError("in use")
            return real(p)
        os.utime(path, ns=(1, 1))   # changed on disk: the next update reads it again
        settings.i18n.set_language("ru")   # review r4 (Gemini): the message was English in every language
        self.addCleanup(settings.i18n.set_language, "en")
        with mock.patch.object(settings.Store, "_parse", staticmethod(locked)):
            with self.assertRaises(OSError) as e:
                st.update({"camera_enabled": True})
        self.assertIn("ничего не сохранено", str(e.exception))
        settings.i18n.set_language("en")
        with open(path, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["host"], "192.0.2.10")
        self.assertFalse(os.path.exists(path + ".bak"))
        self.assertTrue(st.update({"camera_enabled": True})["camera_enabled"])   # readable again: saved
        with open(path, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["host"], "192.0.2.10")

    def test_print_option_defaults(self):
        d = settings.DEFAULTS
        self.assertEqual((d["auto_leveling"], d["vibration_compensation"], d["flow_calibration"], d["timelapse"]),
                         (True, True, False, False))
        s = settings.Store()
        self.assertEqual(s.update({"flow_calibration": True, "timelapse": "yes"})["flow_calibration"], True)
        self.assertFalse(s.effective()["timelapse"])   # not a bool: ignored

    def test_update_validates_and_ignores_unknown(self):
        st = settings.Store()
        out = st.update({"host": "192.168.1.9", "camera_enabled": True, "auto_leveling": "yes", "nope": 1,
                         "ui_language": "klingon", "printer_name": "  Bob   X  "})
        self.assertEqual(out["host"], "192.168.1.9")
        self.assertTrue(out["camera_enabled"])
        self.assertTrue(out["auto_leveling"])              # wrong type ignored
        self.assertNotIn("nope", out)
        self.assertEqual(out["ui_language"], "auto")       # not in UI_LANGUAGES
        self.assertEqual(out["printer_name"], "Bob X")     # whitespace collapsed
        self.assertEqual(st.update({"ui_language": "pt-BR"})["ui_language"], "pt-BR")

    def test_empty_printer_name_falls_back(self):
        self.assertEqual(settings.Store().update({"printer_name": "   "})["printer_name"], "Anycubic Kobra X")

    def test_file_roundtrip_atomic_and_corrupt_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "settings.json")
            settings.Store(path).update({"spoolman_url": "box:7912"})
            self.assertEqual(settings.Store(path).effective()["spoolman_url"], "http://box:7912")
            self.assertEqual([n for n in os.listdir(d) if n.endswith(".tmp")], [])
            with open(path, "w") as f:
                f.write("{broken")
            # the last good copy is used (test_windows.py); with no copy either, the defaults
            self.assertEqual(settings.Store(path, log=lambda m: None).effective()["spoolman_url"], "http://box:7912")
            os.remove(path + ".bak")
            with open(path, "w") as f:
                f.write("{broken")
            self.assertEqual(settings.Store(path, log=lambda m: None).effective(), settings.DEFAULTS)

    def test_callables(self):
        box = []
        st = settings.Store(load=lambda: box[-1] if box else "", save=box.append)
        st.update({"host": "h"})
        self.assertEqual(json.loads(box[-1])["host"], "h")
        self.assertEqual(settings.Store(load=lambda: box[-1], save=box.append).effective()["host"], "h")

    def test_effective_is_a_copy_and_unchanged_update_does_not_write(self):
        box = []
        st = settings.Store(load=lambda: "", save=box.append)
        st.effective()["host"] = "x"
        self.assertEqual(st.effective()["host"], "")
        st.update({"host": "a"})
        st.update({"host": "a", "bogus": 1})
        self.assertEqual(len(box), 1)

    def test_spoolman_url_must_be_http_or_https(self):
        st = settings.Store()
        for bad in ("file:///etc/passwd#", "ftp://box", "http://", "gopher://x"):
            self.assertEqual(st.update({"spoolman_url": bad})["spoolman_url"], "", bad)
        self.assertEqual(st.update({"spoolman_url": " Box:7912/ "})["spoolman_url"], "http://box:7912")
        self.assertEqual(st.update({"spoolman_url": "https://box"})["spoolman_url"], "https://box")
        self.assertEqual(st.update({"spoolman_url": "ftp://box"})["spoolman_url"], "https://box")   # bad update ignored
        self.assertEqual(st.update({"spoolman_url": ""})["spoolman_url"], "")
        bad = settings.Store(load=lambda: '{"spoolman_url": "file:///etc/passwd"}')
        self.assertEqual(bad.effective()["spoolman_url"], "")

    def test_printer_label(self):
        self.assertEqual(settings.printer_label("  a   b "), "a b")
        self.assertEqual(settings.printer_label(None), settings.DEFAULT_PRINTER_NAME)

    def test_no_secret_keys(self):
        self.assertFalse([k for k in settings.DEFAULTS if "key" in k or "password" in k or "token" in k])

    def test_camera_url_is_blank_until_set_and_only_a_stream(self):
        st = settings.Store()
        self.assertEqual(st.effective()["camera_url"], "")
        url = "https://camera-proxy.example/webcam/?action=stream"
        self.assertEqual(st.update({"camera_url": "  " + url + "  "})["camera_url"], url)
        self.assertEqual(st.update({"camera_url": ""})["camera_url"], "")
        for bad in ("file:///etc/passwd", "ftp://cam/x", "http://", "javascript:alert(1)", "http://cam/\nx", 3):
            self.assertEqual(settings.invalid({"camera_url": bad}), ["camera_url"], bad)
            self.assertEqual(st.update({"camera_url": bad})["camera_url"], "", bad)


if __name__ == "__main__":
    unittest.main()
