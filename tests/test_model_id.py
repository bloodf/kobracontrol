"""The model_id Kobra Control announces to OrcaSlicer's Device tab. OrcaSlicer 2.5.x profiles name each Anycubic model
by its name ("Anycubic Kobra X"); OrcaSlicer main (2.6) renamed them (OrcaSlicer#18146, "anycubic-anycubic-kobra-x"),
and the Device tab matches exactly, so the old id showed the printer as Unknown there. Profiles written in the 2.5.3
and 2.6 shapes; no OrcaSlicer run. The ids below were read from OrcaSlicer's v2.5.3 tag and its main branch."""

import json
import os
import shutil
import sys
import tempfile
import threading
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import test_plugin  # noqa: E402  (its fake orca: one per process, plugin is imported once)
import modelid  # noqa: E402
import plugin  # noqa: E402

orca = test_plugin.orca
import profiles  # noqa: E402

IDS_26 = {"Anycubic Kobra X": "anycubic-anycubic-kobra-x", "Anycubic Kobra 3": "anycubic-anycubic-kobra-3",
          "Anycubic Kobra 3 V2": "anycubic-anycubic-kobra-3-v2", "Anycubic Kobra 3 Max": "anycubic-anycubic-kobra-3-max",
          "Anycubic Kobra 3 Max V2": "anycubic-anycubic-kobra-3-max-v2",
          "Anycubic Kobra S1": "anycubic-anycubic-kobra-s1", "Anycubic Kobra S1 Max": "anycubic-anycubic-kobra-s1-max",
          "Anycubic Kobra 2 Pro": "anycubic-anycubic-kobra-2-pro", "Anycubic Kobra 2 Plus": "anycubic-anycubic-kobra-2-plus",
          "Anycubic Kobra 2 Max": "anycubic-anycubic-kobra-2-max"}


def folder(test, profiles_by_name=None, raw=None):
    d = tempfile.mkdtemp()
    test.addCleanup(shutil.rmtree, d, ignore_errors=True)
    for name, body in (profiles_by_name or {}).items():
        path = os.path.join(d, modelid.profile_path(name))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(raw if raw is not None else json.dumps(body))
    return d


def machine(name, model_id):
    return {"type": "machine_model", "name": name, "model_id": model_id}


class ModelId(unittest.TestCase):
    def test_every_model_with_a_profile_in_both_shapes(self):
        self.assertEqual(set(IDS_26), set(modelid.WITH_PROFILE))
        for name, new in IDS_26.items():
            with self.subTest(name=name):
                self.assertEqual(modelid.renamed(name), new)
                self.assertEqual(modelid.model_id(name, [folder(self, {name: machine(name, name)})], "2.6.0"), name)
                self.assertEqual(modelid.model_id(name, [folder(self, {name: machine(name, new)})], "2.5.3"), new)
                self.assertEqual(modelid.model_id(name, (), "2.5.3"), name)
                self.assertEqual(modelid.model_id(name, (), "2.6.0-dev"), new)
                self.assertEqual(modelid.model_id(name, (), "3.0"), new)
                self.assertEqual(modelid.model_id(name), name)   # nothing known: the 2.5 id, as before

    def test_every_table_model_with_a_profile_is_covered(self):
        names = {p["name"] for p in profiles.PROFILES.values()}
        self.assertEqual(names - set(modelid.WITH_PROFILE), {"Anycubic Kobra 4"})   # the one with no OrcaSlicer profile

    def test_a_model_without_a_profile_keeps_its_name(self):
        """The Kobra 4 has no OrcaSlicer machine profile on 2.5.3 or main: sent as before, whatever the version."""
        for version in ("2.5.3", "2.6.0", ""):
            self.assertEqual(modelid.model_id("Anycubic Kobra 4", [folder(self)], version), "Anycubic Kobra 4")

    def test_a_printer_reported_name_never_leaves_the_profile_folder(self):
        """Review round 3: a model name from the printer ("../../secret") was joined into the profile path, so any
        .json up to 256 KiB could be read. Only the models with an OrcaSlicer profile are looked up."""
        d = folder(self)
        os.makedirs(os.path.join(d, modelid.VENDOR, "machine"))
        with open(os.path.join(d, "secret.json"), "w", encoding="utf-8") as f:
            json.dump({"model_id": "LEAKED"}, f)
        with mock.patch.object(modelid, "profile_model_id", wraps=modelid.profile_model_id) as read:
            for name in ("../../secret", "Anycubic Kobra 4", "Anycubic Kobra X/../../../secret"):
                with self.subTest(name=name):
                    self.assertEqual(modelid.model_id(name, [d], "2.6.0"), name)
            self.assertEqual(read.call_count, 0)

    def test_loaded_profile_before_the_bundled_one(self):
        name = "Anycubic Kobra X"
        loaded, bundled = folder(self, {name: machine(name, IDS_26[name])}), folder(self, {name: machine(name, name)})
        self.assertEqual(modelid.model_id(name, [loaded, bundled]), IDS_26[name])
        self.assertEqual(modelid.model_id(name, [folder(self), bundled], "2.6.0"), name)   # bundled one, then version

    def test_unusable_profiles_fall_through(self):
        name = "Anycubic Kobra X"
        for raw in ("{nope", "[]", json.dumps({"model_id": 3}), json.dumps({"model_id": "x/../y"}),
                    json.dumps({"model_id": ""}), json.dumps({"model_id": "x" * 300})):
            with self.subTest(raw=raw[:20]):
                self.assertEqual(modelid.model_id(name, [folder(self, {name: {}}, raw=raw)], "2.6.1"), IDS_26[name])
        big = folder(self, {name: {}}, raw=json.dumps({"model_id": "a", "pad": "x" * modelid.MAX_PROFILE}))
        self.assertEqual(modelid.model_id(name, [big], "2.5.3"), name)


class PluginModelId(unittest.TestCase):
    def setUp(self):
        self.addCleanup(self.reset)
        self.reset()
        self.data = folder(self)

    @staticmethod
    def reset():
        plugin._model_ids.clear()
        plugin._orca_app_version, plugin._app_version_tried = "", False

    def kobra_view(self, mode_id="20030"):
        return {"mode_id": mode_id}

    def test_data_dir_from_the_package(self):
        package = os.path.join(self.data, "orca_plugins", "_subscribed", "u", "k", "__whl_extracted__", "kobracontrol",
                               "kobracontrol", "plugin.py")
        os.makedirs(os.path.join(self.data, "system"))
        with mock.patch.object(plugin, "__file__", package):
            self.assertEqual(plugin.data_dir(), self.data)
            self.assertNotIn(os.path.join(self.data, "system"), plugin.model_profile_dirs())   # no vendor folder yet
            os.makedirs(os.path.join(self.data, "system", "Anycubic"))
            self.assertEqual(plugin.model_profile_dirs()[0], os.path.join(self.data, "system"))

    def test_the_loaded_profile_wins_and_is_cached(self):
        name = "Anycubic Kobra X"
        system = os.path.join(self.data, "system")
        path = os.path.join(system, modelid.profile_path(name))
        os.makedirs(os.path.dirname(path))
        with open(path, "w", encoding="utf-8") as f:
            json.dump(machine(name, IDS_26[name]), f)
        with mock.patch.object(plugin, "model_profile_dirs", return_value=[system]):
            self.assertEqual(plugin.model_id_of(self.kobra_view()), IDS_26[name])
        self.assertEqual(plugin.model_id_of(self.kobra_view()), IDS_26[name])   # cached

    def test_by_version_on_the_ui_thread(self):
        with mock.patch.object(plugin, "model_profile_dirs", return_value=[]), \
                mock.patch.object(orca.host, "app_info", create=True, return_value={"version": "2.6.0"}):
            self.assertEqual(plugin.model_id_of(self.kobra_view("20025")), IDS_26["Anycubic Kobra S1"])
            self.assertEqual(plugin.model_id_of(self.kobra_view("20028")), "Anycubic Kobra 4")

    def test_a_worker_before_the_version_sends_the_old_id_and_does_not_cache(self):
        out = []
        with mock.patch.object(plugin, "model_profile_dirs", return_value=[]):
            t = threading.Thread(target=lambda: out.append(plugin.model_id_of(self.kobra_view())))
            t.start()
            t.join()
        self.assertEqual(out, ["Anycubic Kobra X"])
        self.assertEqual(plugin._model_ids, {})

    def test_the_version_is_read_at_load_so_a_worker_announces_the_26_id(self):
        """Review round 3: on OrcaSlicer 2.6 with no readable profile, an announce from a worker thread before any
        UI-thread lookup sent the 2.5 id, which 2.6's Device tab does not match. The plugin's load callbacks run on
        the UI thread, so they read the version first (as U1 Control's on_load does)."""
        for make in (plugin.KobraAgent, plugin.KobraControlPage):
            with self.subTest(cap=make.__name__):
                self.reset()
                out = []
                with mock.patch.object(plugin, "model_profile_dirs", return_value=[]), \
                        mock.patch.object(orca.host, "app_info", create=True, return_value={"version": "2.6.0"}), \
                        mock.patch.object(plugin, "_use"), mock.patch.object(plugin, "_storage", return_value=""), \
                        mock.patch.object(plugin, "sync_language"):
                    make().on_load()
                    t = threading.Thread(target=lambda: out.append(plugin.model_id_of(self.kobra_view())))
                    t.start()
                    t.join()
                self.assertEqual(out, [IDS_26["Anycubic Kobra X"]])

    def test_no_app_info_keeps_the_25_id(self):
        with mock.patch.object(plugin, "model_profile_dirs", return_value=[]), \
                mock.patch.object(orca.host, "app_info", create=True, side_effect=AttributeError("no app_info")):
            self.assertEqual(plugin.model_id_of(self.kobra_view()), "Anycubic Kobra X")

    def test_agent_announces_the_model_id(self):
        plugin._model_ids["Anycubic Kobra X"] = IDS_26["Anycubic Kobra X"]
        agent = plugin.KobraAgent()
        sent = []
        agent._cb["ssdp"] = sent.append
        with mock.patch.object(plugin, "_service", types.SimpleNamespace(view_for=lambda h: {"mode_id": "20030"})):
            agent._announce("dev", "192.0.2.5")
        self.assertEqual(json.loads(sent[0])["dev_type"], IDS_26["Anycubic Kobra X"])
        self.assertEqual(json.loads(sent[0])["dev_name"], "Anycubic Kobra X")   # the name stays a name
        detect = types.SimpleNamespace()
        with mock.patch.object(plugin, "service", return_value=types.SimpleNamespace(view_for=lambda h: {"mode_id": "20030"})):
            agent.bind_detect("192.0.2.5", "", detect)
        self.assertEqual(detect.model_id, IDS_26["Anycubic Kobra X"])

    def test_a_data_folder_without_system_asks_for_nothing(self):
        """u1control#196: a data folder taken from a repository path has no system/: no grant under it, at load or
        in the job grants."""
        package = os.path.join(self.data, "orca_plugins", "kobracontrol", "__whl_extracted__", "kobracontrol",
                               "kobracontrol", "plugin.py")
        with mock.patch.object(plugin, "__file__", package), mock.patch.object(plugin, "resources_dir", return_value=""):
            self.assertEqual(plugin.data_dir(), "")   # not OrcaSlicer's data folder
            self.assertEqual(plugin.model_profile_grants(), [])
            orca.permissions.clear()
            plugin._storage_dir, plugin._store = tempfile.mkdtemp(), None
            self.addCleanup(shutil.rmtree, plugin._storage_dir, True)
            plugin.KobraControl().register_capabilities()
        grants = orca.permissions[-1]["fs_read"] + plugin.job_read_grants()
        self.assertEqual([g for g in grants if g.startswith(self.data)], [])

    def test_profiles_are_asked_for_at_load(self):
        with mock.patch.object(plugin, "model_profile_dirs", return_value=["/d/system"]):
            grants = plugin.model_profile_grants()
        self.assertIn(os.path.join("/d/system", "Anycubic", "machine", "Anycubic Kobra X.json"), grants)
        self.assertEqual(len(grants), len(modelid.WITH_PROFILE))


if __name__ == "__main__":
    unittest.main()
