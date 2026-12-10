"""Other installed copies of Kobra Control (copies.py). OrcaSlicer loads each folder in <data>/orca_plugins and
<data>/orca_plugins/_subscribed/<user> as its own plugin: a hand-installed wheel next to the Orca Cloud copy, or a second
download saved as "kobracontrol_any (1).whl", registers the same capabilities twice, and an old copy may be the one
that runs. A Windows tester's plugin folder held five copies, one of them 0.19.1."""

import os
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol")]

import copies  # noqa: E402


def install(folder, wheel, package="kobracontrol", version="0.26.0"):
    """A plugin folder as OrcaSlicer 2.5.3 lays it out: its entry wheel, .install_state.json and the package."""
    os.makedirs(os.path.join(folder, "site", package))
    with open(os.path.join(folder, ".install_state.json"), "w") as f:
        f.write("{}")
    with zipfile.ZipFile(os.path.join(folder, wheel), "w") as z:
        z.writestr(package + "/__init__.py", "")
        if version:
            z.writestr("%s-%s.dist-info/METADATA" % (package, version), "Name: %s\nVersion: %s\n" % (package, version))
    here = os.path.join(folder, "site", package, "copies.py")
    open(here, "w").close()
    return here


class OtherCopiesTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.plugins = os.path.join(tmp.name, "orca_plugins")
        os.makedirs(os.path.join(tmp.name, "system"))   # OrcaSlicer's data folder always holds it

    def test_alone(self):
        here = install(os.path.join(self.plugins, "kobracontrol_any.whl"), "kobracontrol_any.whl")
        install(os.path.join(self.plugins, "u1control_any.whl"), "u1control_any.whl", package="u1control")
        os.makedirs(os.path.join(self.plugins, "plugin_data", "kobracontrol_any.whl"))
        self.assertEqual(copies.other_copies(here), [])

    def test_hand_installed_and_cloud_copies_see_each_other(self):
        local = os.path.join(self.plugins, "kobracontrol_any.whl")
        cloud = os.path.join(self.plugins, "_subscribed", "user-1", "3f2a6c1e-uuid")
        here_local = install(local, "kobracontrol_any.whl")
        here_cloud = install(cloud, "kobracontrol_any.whl", version="0.25.5")
        self.assertEqual(copies.other_copies(here_local), [{"path": cloud, "version": "0.25.5"}])
        self.assertEqual(copies.other_copies(here_cloud), [{"path": local, "version": "0.26.0"}])

    def test_every_extra_download_is_named_with_its_version(self):
        here = install(os.path.join(self.plugins, "kobracontrol_any.whl"), "kobracontrol_any.whl")
        old = os.path.join(self.plugins, "kobracontrol_any (1).whl")
        install(old, "kobracontrol_any (1).whl", version="0.19.1")
        unknown = os.path.join(self.plugins, "kobracontrol_any (2).whl")
        install(unknown, "kobracontrol_any (2).whl", version="")
        self.assertEqual(copies.other_copies(here), [{"path": old, "version": "0.19.1"},
                                                     {"path": unknown, "version": ""}])

    def test_unknown_place_or_broken_wheel(self):
        self.assertEqual(copies.other_copies(os.path.join(self.plugins, "..", "elsewhere", "copies.py")), [])
        here = install(os.path.join(self.plugins, "kobracontrol_any.whl"), "kobracontrol_any.whl")
        broken = os.path.join(self.plugins, "broken")
        os.makedirs(broken)
        with open(os.path.join(broken, "x.whl"), "w") as f:
            f.write("not a zip")
        self.assertEqual(copies.other_copies(here), [])


if __name__ == "__main__":
    unittest.main()
