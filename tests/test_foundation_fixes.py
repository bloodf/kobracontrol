"""ui-foundation 5.22.5's fixes, through Kobra Control's vendored copies (src/kobracontrol/filmatch.py, mesh.py,
wizard.py): a test each that fails on the 5.22.3 copies. projectsync's colour fallback (5.22.4) is in
test_edges_plugin.Apply and pagehost's failure status in test_device_tab.DeviceTab."""

import os
import sys
import threading
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import test_plugin  # noqa: E402,F401  (the fake orca, before plugin)
import filmatch  # noqa: E402
import mesh  # noqa: E402
import plugin  # noqa: E402
import wizard  # noqa: E402


class VendoredVersion(unittest.TestCase):
    def test_kobra_reports_the_foundation_it_vendors(self):
        """ui/package.json pins the foundation it vendors from: the published GitHub tag (orca-ui-foundation#vX) or, until
        that tag is pushed, the packed tarball of the same version (orca-plugins-ui-foundation-X.tgz, 6.0.0 before its push)."""
        with open(os.path.join(ROOT, "ui", "package.json"), encoding="utf-8") as f:
            text = f.read()
        tag, tarball = "orca-ui-foundation#v%s\"" % plugin.FOUNDATION, "orca-plugins-ui-foundation-%s.tgz\"" % plugin.FOUNDATION
        self.assertTrue(tag in text or tarball in text, "ui/package.json pins neither %s nor %s" % (tag, tarball))


class MeshUpdates(unittest.TestCase):
    """mesh.update: a printer worker's printers and the guide's completion, updated at once, both kept."""

    def test_two_threads_updating_different_fields_keep_both(self):
        reg = mesh._registry()
        saved = reg.entries
        self.addCleanup(setattr, reg, "entries", saved)
        m = mesh.Mesh("kobracontrol", "Kobra Control", plugin.VERSION, foundation=plugin.FOUNDATION)
        m.join()
        self.addCleanup(m.leave)
        gate, real = threading.Barrier(2), mesh.plain

        def slow_plain(value, depth=0):
            if depth == 0 and "caps" in value:
                try:
                    gate.wait(0.3)
                except threading.BrokenBarrierError:
                    pass
            return real(value, depth)
        with mock.patch.object(mesh, "plain", side_effect=slow_plain):
            threads = [threading.Thread(target=m.update, kwargs=kw) for kw in
                       ({"printers": [{"host": "192.0.2.5"}]}, {"wizard": {"done": True}})]
            for t in threads:
                t.start()
            for t in threads:
                t.join(5)
        entry = reg.entries["kobracontrol"]
        self.assertEqual((entry["printers"], entry["wizard"]), ([{"host": "192.0.2.5"}], {"done": True}))


class GuideWords(unittest.TestCase):
    def test_every_companion_state_has_words_in_every_guide_language(self):
        for lang, words in wizard.TEXT.items():
            with self.subTest(lang=lang):
                self.assertEqual(set(mesh.STATE_TEXT) - set(words), set())


if __name__ == "__main__":
    unittest.main()
