"""A source checkout inside a folder named orca_plugins is never taken for OrcaSlicer's data folder: the plugin found
the data folder as the parent of the nearest orca_plugins folder, so tests run from such a checkout wrote presence
files next to it. OrcaSlicer's data folder always holds system/ (made before any plugin loads); a checkout has none."""

import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

from test_edges_plugin import PluginCase  # noqa: E402  (installs the fake orca module first)
import test_wizard  # noqa: E402
import copies  # noqa: E402
import peers  # noqa: E402
import plugin  # noqa: E402
import spooler_bridge  # noqa: E402

CHECKOUT_STORAGE = os.path.join(ROOT, "orca_plugins", "plugin_data", "kobracontrol")   # never created


def _outside_parent():
    """The parent of the nearest orca_plugins folder above this checkout, None when there is none."""
    cur = ROOT
    while os.path.dirname(cur) != cur:
        if os.path.basename(cur) == "orca_plugins":
            return os.path.dirname(cur)
        cur = os.path.dirname(cur)
    return None


def _snapshot(parent):
    """Names directly in parent (their mtimes move with sibling repos), plus the mtimes of everything under
    <parent>/kobracontrol and <parent>/spooler."""
    out = dict.fromkeys(os.listdir(parent))
    for sub in ("kobracontrol", "spooler"):
        for dirpath, _, files in os.walk(os.path.join(parent, sub)):
            for f in files:
                path = os.path.join(dirpath, f)
                out[path] = os.stat(path).st_mtime_ns
    return out


class CheckoutIsNotADataFolder(unittest.TestCase):
    def test_package_and_checkout_storage_resolve_to_nothing(self):
        self.assertEqual(peers.data_root(plugin.__file__), "")
        self.assertEqual(peers.data_root(CHECKOUT_STORAGE), "")
        self.assertEqual(spooler_bridge.data_dir(CHECKOUT_STORAGE), "")
        self.assertEqual(copies.other_copies(copies.__file__), [])
        saved = plugin._storage_dir
        self.addCleanup(setattr, plugin, "_storage_dir", saved)
        plugin._storage_dir = CHECKOUT_STORAGE
        self.assertEqual(plugin.data_dir(), "")

    def test_real_install_layouts_resolve_as_before(self):
        with tempfile.TemporaryDirectory() as data:
            os.makedirs(os.path.join(data, "system"))
            plugins = os.path.join(data, "orca_plugins")
            local = os.path.join(plugins, "kobracontrol_any", "__whl_extracted__", "kobracontrol", "plugin.py")
            cloud = os.path.join(plugins, "_subscribed", "u", "k", "__whl_extracted__", "kobracontrol", "plugin.py")
            for storage in (os.path.join(plugins, "plugin_data", "kobracontrol_any"),
                            os.path.join(plugins, "plugin_data", "_subscribed", "u", "k"), local, cloud):
                self.assertEqual(peers.data_root(storage), data)
                self.assertEqual(spooler_bridge.data_dir(storage), os.path.join(data, "spooler"))


class NothingWrittenNextToTheCheckout(PluginCase):
    def test_the_spooler_link_writes_nothing_outside(self):
        parent = _outside_parent()
        before = _snapshot(parent) if parent else None
        plugin._storage_dir = CHECKOUT_STORAGE
        self.assertIsNone(plugin.start_link())
        self.assertTrue(self.logged("no OrcaSlicer data folder found"))
        plugin.stop_link()
        if parent:
            self.assertEqual(_snapshot(parent), before)


class MeshJoinsWithNoDataFolder(test_wizard.Base):
    """The mesh presence file goes to <data>/kobracontrol: a storage folder under an orca_plugins folder with no
    system/ next to it (a checkout) gives the mesh no data folder, so nothing is written above orca_plugins."""

    def test_no_presence_next_to_a_checkout(self):
        os.rmdir(os.path.join(self.data, "system"))
        self.register()
        self.assertEqual(plugin._mesh.root, "")
        self.assertIsNone(plugin.start_link())
        self.assertEqual(os.listdir(self.data), ["orca_plugins"])


if __name__ == "__main__":
    unittest.main()
