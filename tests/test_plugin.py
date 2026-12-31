"""plugin.py with a fake `orca` module, against FakeKobra on 127.0.0.1. Run: python3 -m unittest tests/test_plugin.py -v"""

import json
import re
import types
import os
import sys
import shutil
import tempfile
import threading
import time
import types
import unittest
import urllib.parse
import zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import audit_guard  # noqa: E402
import fake_orca  # noqa: E402
from fake_kobra import HOLDER_BOX, FakeKobra, make_tls_files  # noqa: E402
import test_service  # noqa: E402
from test_cloud import ACCESS, FakeApi  # noqa: E402
from test_cloud_box import ACE_PRO, HOLDER, HOME, KOBRA_X, home, live  # noqa: E402
from test_cloud_print_options import option_list  # noqa: E402
from test_service import ACE0, FakeCamera, make_3mf, wait  # noqa: E402

orca = fake_orca.install_orca(preset={"name": "Anycubic Kobra X 0.4 nozzle", "printer_model": "Anycubic Kobra X",
                                      "print_host": "http://127.0.0.1:18910"},
                              filament_names=["Generic PLA @System"],
                              filament_meta={"Generic PLA @System": {"filament_id": "OGFL99"}})
import ace  # noqa: E402
import certs  # noqa: E402
import cloud  # noqa: E402
import i18n  # noqa: E402
import kobra  # noqa: E402
import plugin  # noqa: E402
import service  # noqa: E402

plugin.GUIDE_AFTER_INSTALL = False   # tests/test_wizard.py turns the after-install guide on where it tests it

pa = orca.printer_agent
real_read_json = plugin.spooler_bridge.read_json


def isolate(test):
    """Module state a test may change: the grants, the refused addresses, queue_on_main and the last preset hints."""
    saved = (set(plugin._granted), set(plugin._refused), plugin._queue_on_main, plugin._last_hints)

    def restore():
        plugin._granted.clear()
        plugin._granted.update(saved[0])
        plugin._refused.clear()
        plugin._refused.update(saved[1])
        plugin._queue_on_main, plugin._last_hints = saved[2], saved[3]
    test.addCleanup(restore)


class FakeSvc:
    """Just enough of Service for the page's hello / save_settings: records the order of the calls."""

    def __init__(self, refuse=False):
        self.calls, self.refuse, self.target = [], refuse, None
        self.raw_reports = plugin.diagnostics.RawReports()

    def _ask_orcaslicer(self, host):
        self.calls.append(("ask", host))
        if self.refuse:
            raise PermissionError("denied")

    def set_target(self, target, retry=False):
        self.calls.append(("set_target", target.preset_host))

    def touch(self, **kw):
        pass

    def submit(self, *a):
        pass


class Base(unittest.TestCase):
    state = "free"

    def setUp(self):
        isolate(self)
        self.fake = FakeKobra().start()
        self.addCleanup(self.fake.stop)
        self.addCleanup(i18n.set_language, "en")   # a test that picks a language must not leave it to the next
        f = self.fake
        f.reply("info", "query", {"printerName": "KX", "version": "2.1.0", "project": {"state": self.state, "taskid": "9"},
                                  "urls": {"fileUploadurl": f.upload_url, "rtspUrl": "rtsp://127.0.0.1:1/live"}})
        f.reply("print", "query", {"taskid": "9"}, state=self.state)
        f.reply("multiColorBox", "getInfo", {"multi_color_box": [ACE0]})
        f.print_start = "ok"
        self.tmp = tempfile.mkdtemp()
        plugin._storage_dir, plugin._store = self.tmp, None
        # Tests of the print path outside ShowDialog print without the print setup window (its default answer is Cancel).
        plugin.get_store().update({"print_dialog": False})
        self.published = []
        plugin._service = service.Service(self.published.append, lambda m: None, cert_dir=self.tmp, tls=lambda: None,
                                          http_port=f.http_port, mqtt_port=f.mqtt_port, camera_factory=FakeCamera)
        self.addCleanup(self.close_service)
        self.agent = plugin.KobraAgent()
        self.events = {"connect": [], "message": [], "ssdp": [], "queued": 0}
        self.agent.set_on_local_connect_fn(lambda *a: self.events["connect"].append(a))
        self.agent.set_on_local_message_fn(lambda dev, msg: self.events["message"].append(json.loads(msg)))
        self.agent.set_on_ssdp_msg_fn(lambda msg: self.events["ssdp"].append(json.loads(msg)))
        self.agent.set_queue_on_main_fn(self.queue)
        self.addCleanup(self.agent.disconnect_printer)

    def close_service(self):
        svc, plugin._service = plugin._service, None
        if svc:
            svc.close()

    def queue(self, task):
        self.events["queued"] += 1
        task()

    def connect(self):
        params = pa.PrinterConnectionParams(dev_id="127.0.0.1", host=self.fake.host, password="1234")
        started = time.monotonic()
        self.assertEqual(self.agent.connect_printer(params), 0)
        self.assertLess(time.monotonic() - started, 0.5)   # UI thread: returns at once
        wait(lambda: self.events["connect"])
        msg = wait(lambda: next((m for m in self.events["message"] if m.get("print", {}).get("ams", {}).get("ams")), None))
        self.wait_state(kobra.normalise(self.state))
        return msg

    def wait_state(self, state, timeout=15):
        """Until the plugin's view of the fake printer is `state` with every connect query answered: a print or a
        refusal then depends on what the printer said, never on how fast this machine is."""
        def ready():
            view = plugin._service.view_for(self.fake.host) if plugin._service else None
            return view if view and view["connected"] and view["state"] == state and view["multi_color_box"] else None
        return wait(ready, timeout)

    def sent(self, type_, action):
        return [r["msg"] for r in self.fake.requests if isinstance(r["msg"], dict)
                and (r["msg"].get("type"), r["msg"].get("action")) == (type_, action)]


class Registration(unittest.TestCase):
    def setUp(self):
        isolate(self)
        plugin._granted.clear()
        plugin._refused.clear()

    def test_capabilities_and_permissions(self):
        orca.registered.clear()
        orca.permissions.clear()
        plugin._storage_dir, plugin._store = tempfile.mkdtemp(), None
        plugin.KobraControl().register_capabilities()
        self.assertEqual(orca.registered, [plugin.KobraAgent, plugin.KobraControlPage, plugin.KobraPrintSetup,
                                           plugin.CheckConnection, plugin.SyncSlotsToProject, plugin.FindCertificate,
                                           plugin.SetUpKobraControl])
        perms = orca.permissions[-1]
        self.assertTrue(perms["threading"])
        self.assertTrue(perms["tools"])   # project colours and slot count where OrcaSlicer has orca.host.tools
        # Not the preset's 127.0.0.1: plugins load while OrcaSlicer's UI thread still loads the presets
        self.assertEqual(perms["network"], ["http://239.255.255.250"])   # the SSDP group only
        self.assertEqual(perms["fs_read"], plugin.job_read_grants())   # no Anycubic Slicer Next folder by default
        self.assertNotIn("fs_readwrite", perms)   # L7: the plugin writes no downloads

    def test_nothing_is_written_before_the_permissions_are_asked_for(self):
        """OrcaSlicer refuses every write a plugin makes before request_permissions, outside its storage folder. On a
        fresh process tempfile.gettempdir() writes a probe file into each temp folder candidate, so calling it from
        register_capabilities made U1 Control fail to activate ("No usable temporary directory found"). A real audit
        hook, a reset tempfile cache, and an environment whose temp folder is writable: nothing may be written."""
        import tempfile as tf
        storage = os.path.realpath(tempfile.mkdtemp())
        plugin._storage_dir, plugin._store = storage, None
        writes, state = [], {"asked": False, "on": True}

        def hook(event, args):
            if not state["on"] or state["asked"]:
                return
            path, write = None, False
            if event == "open" and args and isinstance(args[0], (str, bytes, os.PathLike)):
                mode, flags = args[1], args[2] if len(args) > 2 else 0
                path = os.fsdecode(args[0])
                write = (isinstance(mode, str) and any(c in mode for c in "wax+")) or (
                    mode is None and isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT))
            elif event in ("os.mkdir", "tempfile.mkstemp", "tempfile.mkdtemp"):
                path, write = os.fsdecode(args[0]) if args and args[0] else "?", True
            if write and not os.path.realpath(path).startswith(storage + os.sep):
                writes.append((event, path))
        sys.addaudithook(hook)   # hooks can't be removed: switched off below

        def ask(**kw):
            state["asked"] = True
            orca.permissions.append(kw)
        saved = tf.tempdir
        tf.tempdir = None   # a fresh process: gettempdir() would probe the candidates with writes
        try:
            with mock.patch.object(orca, "request_permissions", ask):
                plugin.KobraControl().register_capabilities()
        finally:
            state["on"] = False
            tf.tempdir = saved
        self.assertTrue(state["asked"])
        self.assertEqual(writes, [])

    def test_temp_base_reads_the_environment(self):
        self.assertEqual(plugin.temp_base({"TMPDIR": "/var/folders/x/T/"}, nt=False), "/var/folders/x/T")
        self.assertEqual(plugin.temp_base({"TEMP": "/scratch"}, nt=False), "/scratch")
        self.assertEqual(plugin.temp_base({}, nt=False), "/tmp")
        self.assertEqual(plugin.temp_base({"TMP": "C:\\Users\\a\\AppData\\Local\\Temp\\"}, nt=True), "C:\\Users\\a\\AppData\\Local\\Temp")
        self.assertEqual(plugin.temp_base({"USERPROFILE": "C:\\Users\\a"}, nt=True), "C:\\Users\\a")
        self.assertEqual(plugin.temp_base({}, nt=True), "C:\\Windows\\Temp")
        self.assertEqual(plugin.temp_base({"TMPDIR": "/"}, nt=False), "/")

    def test_orcaslicer_without_the_tools_permission_still_loads(self):
        """OrcaSlicer 2.5 has no `tools` permission: request_permissions raises TypeError for it."""
        plugin._storage_dir, plugin._store = tempfile.mkdtemp(), None

        def strict(**kw):
            if "tools" in kw:
                raise TypeError("unexpected keyword argument 'tools'")
            orca.permissions.append(kw)
        orca.permissions.clear()
        with mock.patch.object(orca, "request_permissions", strict):
            plugin.KobraControl().register_capabilities()
        self.assertEqual(len(orca.permissions), 1)
        self.assertNotIn("tools", orca.permissions[0])
        self.assertTrue(orca.permissions[0]["threading"])

    def test_old_config_with_ofd_enabled_loads_and_asks_for_no_ofd(self):
        """The Open Filament Database left Kobra Control (Spooler's Add spool has it): a settings.json saved with
        ofd_enabled on still loads, the key is ignored and its origin is never asked for."""
        plugin._storage_dir, plugin._store = tempfile.mkdtemp(), None
        with open(os.path.join(plugin._storage_dir, "settings.json"), "w", encoding="utf-8") as f:
            json.dump({"ofd_enabled": True, "host": "192.168.1.9"}, f)
        st = plugin.get_store().effective()
        self.assertEqual(st["host"], "192.168.1.9")
        self.assertNotIn("ofd_enabled", st)
        orca.permissions.clear()
        plugin.KobraControl().register_capabilities()
        self.assertFalse([o for o in orca.permissions[-1]["network"] if "openfilamentdatabase" in o])

    def test_load_time_hosts_are_valid_urls(self):
        """Neon review #12: an IPv6 printer address was asked for as "http://fd00::5" (not a URL) and a cloud printer
        ("cloud:<id>") as "http://cloud:12345" (host "cloud", port 12345). IPv6 is bracketed; a cloud printer is never
        a LAN host (its hosts are asked for with the cloud)."""
        plugin._storage_dir, plugin._store = tempfile.mkdtemp(), None
        with mock.patch.object(plugin.settings, "WRITES_ALLOWED", True):
            plugin.get_store().update({"host": "[fd00::5]:18910"})
        with mock.patch.object(plugin.locate.Addresses, "hosts", return_value=["cloud:12345", "192.168.1.7"]):
            self.assertNotIn("cloud:12345", plugin.known_hosts())
            orca.permissions.clear()
            plugin.KobraControl().register_capabilities()
        network = orca.permissions[-1]["network"]
        self.assertIn("http://[fd00::5]", network)
        self.assertIn("http://192.168.1.7", network)
        for url in network:
            with self.subTest(url=url):
                parts = urllib.parse.urlsplit(url)
                self.assertTrue(parts.hostname and parts.hostname != "cloud")
                parts.port   # raises on "http://fd00::5"

    def test_spoolman_is_asked_for_at_load(self):
        """Orca Cloud report 2026-11-24: Spoolman (Spooler's, at localhost:7912) was never in the load-time request,
        and its reads run on worker threads, where OrcaSlicer only refuses: "audit permission required". The origin in
        use is remembered and asked for, as scheme://host, at the next load."""
        plugin._storage_dir, plugin._store = tempfile.mkdtemp(), None
        self.assertEqual(plugin.permission_origin("HTTP://LocalHost:7912/api"), "http://localhost")
        self.assertEqual(plugin.permission_origin("https://[fd00::5]:7912"), "https://[fd00::5]")
        self.assertEqual(plugin.permission_origin(""), "")
        plugin.remember_spoolman("http://localhost:7912")
        plugin.remember_spoolman("http://localhost:7913")   # same host: one grant
        plugin.get_store().update({"spoolman_url": "http://192.168.1.9:7912"})
        orca.permissions.clear()
        plugin.KobraControl().register_capabilities()
        self.assertEqual(orca.permissions[-1]["network"],
                         ["http://239.255.255.250", "http://192.168.1.9", "http://localhost"])

    def test_a_camera_stream_on_another_host_is_asked_for_at_load(self):
        """A user-set stream (go2rtc, a proxy) is not the printer: its host is in the load-time network request,
        as scheme://host. An rtsp URL is not: ffmpeg is matched by its command line."""
        plugin._storage_dir, plugin._store = tempfile.mkdtemp(), None
        url = "https://camera-proxy.example/webcam/?action=stream"
        plugin.get_store().update({"printers": [
            {"id": "a", "name": "Shop", "host": "10.42.20.240", "cloud": "", "camera_url": url},
            {"id": "b", "name": "Other", "host": "192.0.2.9", "cloud": "",
             "camera_url": "http://cam.example:8080/?action=stream"}], "active_printer": "a"})
        self.assertEqual(plugin.camera_origins(plugin.get_store().effective()),
                         ["https://camera-proxy.example", "http://cam.example"])
        self.assertEqual(plugin.permission_origin("rtsp://10.42.20.240/live"), "")
        orca.permissions.clear()
        plugin.KobraControl().register_capabilities()
        network = orca.permissions[-1]["network"]
        self.assertIn("https://camera-proxy.example", network)
        self.assertIn("http://cam.example", network)
        self.assertIn("http://10.42.20.240", network)

    def test_register_capabilities_reads_no_preset(self):
        """Plugins load on a thread of their own while OrcaSlicer's UI thread loads the presets: reading them then
        races it. Only the plugin's own storage folder and files are read."""
        touched = []

        class Host:
            plugin = orca.host.plugin

            def __getattr__(self, name):
                touched.append(name)
                raise AssertionError("orca.host.%s read at load" % name)
        folder = tempfile.mkdtemp()
        with open(os.path.join(folder, plugin.ADDRESSES_FILE), "w", encoding="utf-8") as f:
            json.dump({"printers": {"Anycubic Kobra X 0.4 nozzle": {"ip": "192.168.1.30"}}}, f)
        plugin._storage_dir, plugin._store = folder, None
        orca.permissions.clear()
        with mock.patch.object(orca, "host", Host()):
            plugin.KobraControl().register_capabilities()
        self.assertEqual(touched, [])
        self.assertEqual(orca.permissions[-1]["network"], ["http://192.168.1.30", "http://239.255.255.250"])

    def test_preset_address_is_granted_on_the_ui_thread(self):
        """connect_printer and the page's hello ask OrcaSlicer about the preset's address (the audited event) once;
        a refusal is logged, nothing raised."""
        svc = FakeSvc()
        plugin.grant_on_ui_thread(svc, "192.168.1.77")
        plugin.grant_on_ui_thread(svc, "192.168.1.77")
        plugin.grant_on_ui_thread(svc, "printer.example.com")   # not a numeric LAN address: no lookup on the UI thread
        self.assertEqual(svc.calls, [("ask", "192.168.1.77")])
        self.assertIn("192.168.1.77", plugin._granted)
        plugin.grant_on_ui_thread(FakeSvc(refuse=True), "192.168.1.78")
        self.assertNotIn("192.168.1.78", plugin._granted)

    def page_with(self, svc):
        page = plugin.KobraControlPage()
        page.posted = []
        page.post_message = page.posted.append
        self.enterContext(mock.patch.object(plugin, "service", lambda publish=None: svc))
        return page

    def test_slot_presets_never_fetch_the_open_filament_database(self):
        """preset_matches (sent whenever what a slot holds changes) and a slot card's Change read local presets only: no
        Open Filament Database index or preset is fetched, also with an old ofd_enabled in settings.json, and an "ofd"
        an old page might still send is not installed."""
        plugin._storage_dir, plugin._store = tempfile.mkdtemp(), None
        with open(os.path.join(plugin._storage_dir, "settings.json"), "w", encoding="utf-8") as f:
            json.dump({"ofd_enabled": True}, f)
        slot = {"global_index": 0, "status": 5, "type": "PLA", "color": [255, 0, 0], "sku": "", "rfid": None, "brand": "", "spool_id": None}
        svc = types.SimpleNamespace(lock=threading.Lock(), target=types.SimpleNamespace(host="10.0.0.5"), spools=[], bindings={},
                                    view_for=lambda host: object())
        page = plugin.KobraControlPage()
        page.posted = []
        page.post_message = page.posted.append
        fm = plugin.spooler_bridge.filmatch   # the slim filmatch (ui-foundation 5.27.0) has no OFD part at all
        for gone in ("_ofd_get", "ofd_index", "ofd_preset", "install_bundle", "OFD_ORIGIN"):
            self.assertFalse(hasattr(fm, gone), gone)
        with mock.patch.object(plugin, "status_data", return_value=({"slots": [slot]}, None)):
            page._slot_matches(svc, "preset_matches", {"id": 1}, [], "Anycubic Kobra X", [])
            page._slot_matches(svc, "preset_pick", {"id": 2, "slot": 0, "name": "Generic PLA", "ofd": "f667", "inherits": "Generic PLA @System"},
                               [], "Anycubic Kobra X", [])
        replies = [m for m in page.posted if m.get("type") == "reply"]
        self.assertEqual([r.get("error") for r in replies], [None, None])
        first, picked = (r["result"]["matches"][0] for r in replies)
        self.assertEqual((first["name"], first["source"]), ("Generic PLA", "generic"))
        self.assertEqual((picked["name"], picked["source"]), ("Generic PLA", "remembered"))
        self.assertFalse(any("ofd" in r["result"]["matches"][0] for r in replies))

    def test_hello_and_save_ask_before_the_target_is_set(self):
        """The preset's address must be granted before set_target starts locating and connecting on worker threads."""
        svc = FakeSvc()
        page = self.page_with(svc)
        page.on_message({"type": "hello", "id": 1})
        self.assertEqual(svc.calls, [("ask", "127.0.0.1"), ("set_target", "127.0.0.1")])
        plugin._granted.discard("127.0.0.1")
        svc.calls.clear()
        page.on_message({"type": "save_settings", "id": 2, "settings": {}})
        self.assertEqual(svc.calls, [("ask", "127.0.0.1"), ("set_target", "127.0.0.1")])

    def test_save_and_hello_ask_for_the_settings_address(self):
        """Neon review #3: a printer address typed in Settings (one printer, no saved printers) was never asked for on
        Save, so its connection was refused until a restart declared it at load."""
        svc = FakeSvc()
        page = self.page_with(svc)
        with mock.patch.object(plugin.locate, "lan_address", return_value=True):
            page.on_message({"type": "save_settings", "id": 1, "settings": {"host": "192.168.1.60"}})
            self.assertIn(("ask", "192.168.1.60"), svc.calls)
            self.assertLess(svc.calls.index(("ask", "192.168.1.60")), [c[0] for c in svc.calls].index("set_target"))
            plugin._granted.discard("192.168.1.60")
            svc.calls.clear()
            page.on_message({"type": "hello", "id": 2})
            self.assertIn(("ask", "192.168.1.60"), svc.calls)

    def test_refused_address_is_asked_again_only_on_a_user_action(self):
        """A No in OrcaSlicer's dialog is not followed by another dialog on every hello or selection change; Save
        and connecting the Device tab ask again."""
        svc = FakeSvc(refuse=True)
        page = self.page_with(svc)
        page.on_message({"type": "hello", "id": 1})
        page.on_message({"type": "hello", "id": 2})
        self.assertEqual([c for c in svc.calls if c[0] == "ask"], [("ask", "127.0.0.1")])
        page.on_message({"type": "save_settings", "id": 3, "settings": {}})
        self.assertEqual([c for c in svc.calls if c[0] == "ask"], [("ask", "127.0.0.1")] * 2)
        svc.refuse = False
        plugin.grant_on_ui_thread(svc, "127.0.0.1", user=True)   # connect_printer
        self.assertIn("127.0.0.1", plugin._granted)
        self.assertNotIn("127.0.0.1", plugin._refused)

    def test_retry_asks_about_a_refused_address_again(self):
        """Retry is a user action too: after a No the tab's Retry asks OrcaSlicer again on the UI thread, where its
        dialog shows inline. A Yes given meanwhile in a dialog OrcaSlicer queued passes without another dialog."""
        svc = FakeSvc(refuse=True)
        page = self.page_with(svc)
        page.on_message({"type": "hello", "id": 1})
        page.on_message({"type": "hello", "id": 2, "retry": True})
        self.assertEqual([c for c in svc.calls if c[0] == "ask"], [("ask", "127.0.0.1")] * 2)
        self.assertIn("127.0.0.1", plugin._refused)
        svc.refuse = False
        page.on_message({"type": "hello", "id": 3, "retry": True})
        self.assertIn("127.0.0.1", plugin._granted)
        self.assertNotIn("127.0.0.1", plugin._refused)

    def test_check_script_reads_presets_on_the_ui_thread(self):
        """Check Kobra X connection runs on a script worker: it has the UI thread read the preset (queue_on_main)
        and ask about its address there, and never reads presets itself."""
        ui = []

        def queue(task):   # OrcaSlicer runs it later on the UI thread
            t = threading.Thread(target=task, name="ui")
            ui.append(t)
            t.start()
        readers = []
        real = plugin.preset_hints

        def hints():
            readers.append(threading.current_thread().name)
            return real()
        svc = FakeSvc()
        self.enterContext(mock.patch.object(plugin, "preset_hints", hints))
        plugin._queue_on_main = queue
        self.assertEqual(run_off_main(lambda: plugin.preset_hints_from_worker(svc))[0], "127.0.0.1")
        self.assertEqual(readers, ["ui"])
        self.assertEqual(svc.calls, [("ask", "127.0.0.1")])
        plugin._queue_on_main = None   # no queue: the hints the tab last read, presets untouched
        plugin._last_hints = ("192.168.1.9", "KX", "")
        self.assertEqual(run_off_main(lambda: plugin.preset_hints_from_worker(svc)), ("192.168.1.9", "KX", ""))
        self.assertEqual(readers, ["ui"])

        late = []
        plugin._queue_on_main = late.append   # a UI thread that does not answer in time
        with mock.patch.object(plugin, "UI_WAIT", 0.05):
            self.assertEqual(run_off_main(lambda: plugin.preset_hints_from_worker(svc)), ("192.168.1.9", "KX", ""))
        late[0]()   # the UI thread gets to it after the script gave up: no preset read, no dialog
        self.assertEqual(readers, ["ui"])
        self.assertEqual(svc.calls, [("ask", "127.0.0.1")])

    def test_raising_queued_callback_is_caught(self):
        """A callback queued to OrcaSlicer's UI thread that raises must not escape: OnExceptionInMainLoop would end
        OrcaSlicer."""
        agent, queued, logged = plugin.KobraAgent(), [], []
        agent.set_queue_on_main_fn(queued.append)

        def boom(*args):
            raise RuntimeError("host gone")
        agent.set_on_printer_connected_fn(boom)
        agent._emit("printer_connected", "dev")
        with mock.patch.object(plugin, "log", logged.append):
            queued[0]()   # what OrcaSlicer's CallAfter runs later: must return normally
        self.assertEqual(len(logged), 1)
        self.assertIn("printer_connected", logged[0])
        self.assertIn("host gone", logged[0])

    def test_agent_info(self):
        info = plugin.KobraAgent().get_agent_info()
        self.assertEqual((info.id, info.version), ("kobracontrol", plugin.VERSION))
        self.assertEqual(plugin.KobraAgent().request_bind_ticket(), (0, ""))
        self.assertEqual(plugin.KobraAgent().get_filament_sync_mode(), pa.FilamentSyncMode.Subscription)

    def test_host_of(self):
        for raw, want in (("http://192.168.1.5:18910/x", "192.168.1.5"), ("192.168.1.5", "192.168.1.5"),
                          (' "https://kx.lan" ', "kx.lan"), ("", "")):
            self.assertEqual(plugin.host_of(raw), want)


class StorageRefusedAtRegister(unittest.TestCase):
    """OrcaSlicer 2.5.3 runs register_capabilities with no plugin context: plugin.storage() raises "must be called
    from a plugin callback" (PluginHost.cpp) and orca.base has no get_config. U1 Control then read no settings at
    load, so neither its printers nor http://127.0.0.1 for its bridge were asked for, and the bridge failed later
    with "socket.__new__ without permission"."""

    REFUSED = RuntimeError("plugin.storage() must be called from a plugin callback")

    def setUp(self):
        isolate(self)
        plugin._granted.clear()
        saved = (plugin._storage_dir, plugin._store, plugin._bridge, plugin._bridge_error)
        self.addCleanup(self._restore, saved)
        plugin._storage_dir, plugin._store = None, None
        self.data = os.path.realpath(tempfile.mkdtemp())
        os.makedirs(os.path.join(self.data, "system"))   # OrcaSlicer's data folder always holds it
        self.addCleanup(shutil.rmtree, self.data, True)

    @staticmethod
    def _restore(saved):
        plugin.stop_bridge()
        plugin._storage_dir, plugin._store, plugin._bridge, plugin._bridge_error = saved

    def _install(self, rel, key_dir):
        """A wheel extracted under <data>/orca_plugins/<rel>, settings saved in plugin_data/<key_dir>."""
        package = os.path.join(self.data, "orca_plugins", *rel, "__whl_extracted__", "kobracontrol", "kobracontrol",
                               "plugin.py")
        folder = os.path.join(self.data, "orca_plugins", "plugin_data", *key_dir)
        os.makedirs(folder)
        with open(os.path.join(folder, "settings.json"), "w", encoding="utf-8") as f:
            json.dump({"host": "192.168.1.9", "bridge_enabled": True}, f)
        return package, folder

    def _register(self, package):
        orca.permissions.clear()
        with mock.patch.object(orca.host.plugin, "storage", side_effect=self.REFUSED), \
                mock.patch.object(plugin, "__file__", package):
            plugin.KobraControl().register_capabilities()
        return orca.permissions[-1]["network"]

    def test_cloud_install_asks_for_saved_printer_and_bridge(self):
        package, folder = self._install(["_subscribed", "user-1", "uuid-1"], ["_subscribed", "user-1", "uuid-1"])
        self.assertEqual(plugin.storage_from_package(package), folder)
        network = self._register(package)
        self.assertIn("http://192.168.1.9", network)
        self.assertIn("http://127.0.0.1", network)

    def test_local_install_asks_for_saved_printer_and_bridge(self):
        package, folder = self._install(["kobracontrol-0.24.2-py3-none-any.whl"], ["kobracontrol-0.24.2-py3-none-any"])
        self.assertEqual(plugin.storage_from_package(package), folder)
        network = self._register(package)
        self.assertIn("http://192.168.1.9", network)
        self.assertIn("http://127.0.0.1", network)

    def test_a_new_install_before_its_folder_exists(self):
        """Neon review #6: OrcaSlicer makes plugin_data/<key> on the first plugin.storage() answer, which
        register_capabilities can't get. A new install found no folder, so it never offered the guide and joined the
        mesh with no data folder for the whole session. The folder is derived without requiring it to exist."""
        package = os.path.join(self.data, "orca_plugins", "kobracontrol-0.25.4-py3-none-any.whl", "__whl_extracted__",
                               "kobracontrol", "kobracontrol", "plugin.py")
        folder = os.path.join(self.data, "orca_plugins", "plugin_data", "kobracontrol-0.25.4-py3-none-any")
        self.assertEqual(plugin.storage_from_package(package), folder)
        saved = (plugin._fresh, plugin._mesh)
        self.addCleanup(lambda: (setattr(plugin, "_fresh", saved[0]), setattr(plugin, "_mesh", saved[1])))
        self.addCleanup(plugin.leave_mesh)
        self._register(package)
        self.assertTrue(plugin._fresh)
        self.assertEqual(plugin._mesh.root, self.data)
        self.assertFalse(os.path.exists(os.path.join(folder, "settings.json")))   # nothing written before a save

    def test_a_new_install_key_keeps_the_saved_printers(self):
        """Orca Cloud comment 56708fd0: printers re-added after every update. A wheel saved under another file name
        gets a new storage folder; it takes the earlier install's settings at load, and is no new install."""
        self._install(["kobracontrol_any.whl"], ["kobracontrol_any"])   # saved a printer and the bridge
        old = os.path.join(self.data, "orca_plugins", "plugin_data", "kobracontrol_any")
        open(os.path.join(old, "kobracontrol-icon.png"), "wb").close()
        package = os.path.join(self.data, "orca_plugins", "kobracontrol_any (1).whl", "__whl_extracted__",
                               "kobracontrol", "kobracontrol", "plugin.py")
        folder = os.path.join(self.data, "orca_plugins", "plugin_data", "kobracontrol_any (1)")
        saved = (plugin._fresh, plugin._mesh)
        self.addCleanup(lambda: (setattr(plugin, "_fresh", saved[0]), setattr(plugin, "_mesh", saved[1])))
        self.addCleanup(plugin.leave_mesh)
        self._register(package)
        self.assertFalse(plugin._fresh)
        self.assertTrue(os.path.exists(os.path.join(folder, "settings.json")))
        self.assertTrue(plugin.get_store().effective()["bridge_enabled"])

    def test_no_folder_known_still_loads(self):
        network = self._register(os.path.join(self.data, "elsewhere", "kobracontrol", "plugin.py"))
        self.assertEqual(network, ["http://239.255.255.250"])
        self.assertEqual(plugin.storage_from_package(os.path.join(self.data, "elsewhere", "plugin.py")), "")

    def test_capability_without_get_config(self):
        with mock.patch.object(orca.host.plugin, "storage", side_effect=self.REFUSED), \
                mock.patch.object(plugin, "__file__", os.path.join(self.data, "plugin.py")):
            self.assertFalse(plugin.get_store(object()).effective()["bridge_enabled"])

    def test_denied_socket_reports_the_reason(self):
        plugin._storage_dir = self.data
        plugin.get_store().update({"bridge_enabled": True})
        denied = PermissionError('Plugin attempted audited operation "socket.__new__" without permission: '
                                 'audit permission required')
        with mock.patch("socket.socket", side_effect=denied):
            plugin.sync_bridge()
        state = plugin.bridge_state()
        self.assertFalse(state["running"])
        self.assertIn(str(state["port"]), state["error"])
        self.assertIn("audit permission required", state["error"])


class Agent(Base):
    def test_connect_pushes_status_with_trays(self):
        msg = self.connect()["print"]
        self.assertEqual(self.events["connect"][0], (0, "127.0.0.1", "0"))
        self.assertGreater(self.events["queued"], 0)
        self.assertEqual(msg["gcode_state"], "IDLE")
        self.assertTrue(msg["sdcard"])
        tray = msg["ams"]["ams"][0]["tray"][0]
        self.assertEqual((tray["tray_type"], tray["tray_info_idx"]), ("PLA", "OFDSrzZ8"))   # Generic PLA @System
        self.assertEqual(msg["ams"]["ams"][0]["tray"][1]["tray_info_idx"], "OFYPdQJh")   # Generic PETG @System

    def test_linked_slot_reports_its_spooler_preset_id(self):
        """OrcaSlicer's sync from AMS matches presets on tray_info_idx: a slot linked to a Spoolman spool carries the
        SPL id of the spool's standalone Spooler preset (from profiles.json); the others the Generic id of their
        material. The links come from Spoolman at connect, without the tab."""
        name = "_local/spooler/Acme PLA Red @Anycubic Kobra X"
        mine = {"name": name, "bundle_id": "spooler", "vendor": "Acme", "colour": "#FF0000"}
        profiles = {"version": 1, "filaments": {"9": {"Anycubic Kobra X": name}}, "ids": {name: "SPL0123456789"}}
        spool = {"id": 5, "filament_id": 9, "vendor": "Acme", "material": "PLA", "colour": "#FE0101"}
        targets = []

        def links_for(target):
            targets.append(target.name)
            return [spool], {0: 5}
        with mock.patch.object(plugin, "filament_catalog", return_value=([mine], "Anycubic Kobra X")), \
                mock.patch.object(plugin.spooler_bridge, "read_json", return_value=profiles), \
                mock.patch.object(plugin._service, "links_for", side_effect=links_for):
            self.connect()
            wait(lambda: self.agent._links[1])
            self.events["message"].clear()
            self.agent._dirty.set()
            msg = wait(lambda: next((m for m in self.events["message"] if m.get("print", {}).get("ams", {}).get("ams")), None))
        self.assertTrue(targets)
        trays = msg["print"]["ams"]["ams"][0]["tray"]
        self.assertEqual((trays[0]["tray_type"], trays[0]["tray_info_idx"]), ("PLA", "SPL0123456789"))
        self.assertEqual(trays[1]["tray_info_idx"], "OFYPdQJh")   # PETG, not linked: Generic PETG
        svc = plugin._service
        with svc.lock:   # the tab showing this printer wins: its links are up to date
            svc.target = service.Target(self.fake.host)
            svc.spools, svc.bindings = [spool], {1: 5}
        self.assertEqual(list(self.agent._bound_spools()), [1])
        with svc.lock:   # another printer in the tab: the agent's own links
            svc.target = service.Target("10.9.9.9")
        self.assertEqual(list(self.agent._bound_spools()), [0])

    def linked_trays(self, users, spool, users_error=None, spooler_type=""):
        """Connect with slot 0 linked to `spool`, the user presets `users` and Spooler's preset for the spool (its
        filament_type spooler_type); the trays of the next status push."""
        name = "_local/spooler/Acme PLA Red @Anycubic Kobra X"
        mine = {"name": name, "bundle_id": "spooler", "vendor": "Acme", "colour": "#FF0000", "type": spooler_type}
        profiles = {"version": 1, "filaments": {"9": {"Anycubic Kobra X": name}}, "ids": {name: "SPL0123456789"}}
        spool = {"id": 5, "filament_id": 9, "vendor": "Acme", "material": "PLA", "colour": "#FE0101", **spool}
        with mock.patch.object(plugin, "filament_catalog", return_value=([mine], "Anycubic Kobra X")), \
                mock.patch.object(plugin, "user_presets", return_value=users, side_effect=users_error), \
                mock.patch.object(plugin.spooler_bridge, "read_json", wraps=lambda folder, file: (
                    profiles if file == plugin.spooler_bridge.PROFILES_FILE else real_read_json(folder, file))), \
                mock.patch.object(plugin._service, "links_for", return_value=([spool], {0: 5})):
            self.connect()
            wait(lambda: self.agent._links[1])
            self.events["message"].clear()
            self.agent._dirty.set()
            msg = wait(lambda: next((m for m in self.events["message"] if m.get("print", {}).get("ams", {}).get("ams")), None))
        return msg["print"]["ams"]["ams"][0]["tray"]

    def user_preset(self, name, inherits="", filament_id="P1234567", filament_type=None):
        path = os.path.join(self.tmp, name + ".json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"name": name, "inherits": inherits, "filament_id": filament_id,
                       **({"filament_type": filament_type} if filament_type is not None else {})}, f)
        return {"name": name, "compatible": True, "file": path, "inherits": inherits}

    def test_slot_reports_the_preset_picked_by_hand(self):
        """A preset picked on a slot card (matches.json) wins over Spooler's preset of the slot's spool; the spool's own
        link in Spoolman still wins over it."""
        path = os.path.join(self.tmp, "matches.json")
        plugin.spooler_bridge.filmatch.remember(path, {"spool:5": "My PLA"}, "Anycubic Kobra X")
        with mock.patch.object(plugin.spooler_bridge, "match_paths", return_value=([path], path)):
            trays = self.linked_trays([self.user_preset("My PLA", filament_id="P7654321")], {})
            self.assertEqual(trays[0]["tray_info_idx"], "P7654321")
            self.assertEqual(trays[1]["tray_info_idx"], "OFYPdQJh")   # nothing picked: Generic PETG
            trays = self.linked_trays([self.user_preset("My PLA", filament_id="P7654321"), self.user_preset("Linked PLA")],
                                      {"orca_preset": "Linked PLA"})
            self.assertEqual(trays[0]["tray_info_idx"], "P1234567")

    def test_linked_spool_material_wins_over_the_aces_pla(self):
        """The ACE reports PLA for a spool it has no tag for: a slot linked to a PETG spool goes out as PETG with the
        Generic PETG id (OrcaSlicer's sync then loads Generic PETG, not Generic PLA)."""
        trays = self.linked_trays([], {"filament_id": 99, "material": "PETG"})
        self.assertEqual((trays[0]["tray_type"], trays[0]["tray_info_idx"]), ("PETG", "OFYPdQJh"))

    def test_user_presets_get_orcaslicers_own_types(self):
        """A slot reported with a user preset's id: OrcaSlicer takes its type from tray_type (setting_id_to_type) and
        greys the tray out unless it equals the slice's filament_type. An RFID-tagged PLA Matte spool linked to a Spoolman
        spool named "Metal Grey" goes out as PLA, the type of every PLA Matte preset; OrcaSlicer's own PA6-CF and PET
        stay themselves."""
        rfid = {"index": 0, "status": 5, "type": "PLA Matte", "color": [255, 0, 0], "sku": "AHPLMT-101", "edit_status": 0}
        for slot, spool, want in ((rfid, {"name": "Metal Grey"}, "PLA"),
                                  ({**rfid, "type": "PA6-CF", "sku": None}, {"material": "PA6-CF"}, "PA6-CF"),
                                  ({**rfid, "type": "PET", "sku": None}, {"material": "PET"}, "PET")):
            with self.subTest(slot=slot["type"]):
                self.fake.reply("multiColorBox", "getInfo", {"multi_color_box": [dict(ACE0, slots=[slot] + ACE0["slots"][1:])]})
                trays = self.linked_trays([self.user_preset("My PLA")], {"orca_preset": "My PLA", **spool})
                self.assertEqual((trays[0]["tray_type"], trays[0]["tray_info_idx"]), (want, "P1234567"))
                self.assertEqual(trays[1]["tray_type"], "PETG")

    def test_a_preset_typed_as_its_variant_keeps_its_type(self):
        """GitHub #247 regression: Goofoo's PLA Silk and PETG HF system presets type filament_type literally "PLA Silk"
        and "PETG HF", and a Spooler or standalone user preset made from them keeps it. With such a preset's id
        OrcaSlicer compares tray_type to the slice's "PLA Silk" exactly, so the tray goes out with the preset's own
        type, read with its id (Spooler's catalog, the user preset's file), not the bare PLA or PETG."""
        trays = self.linked_trays([], {}, spooler_type="PLA Silk")
        self.assertEqual((trays[0]["tray_type"], trays[0]["tray_info_idx"]), ("PLA Silk", "SPL0123456789"))
        hf = self.user_preset("My PETG HF", filament_type=["PETG HF"])
        trays = self.linked_trays([hf], {"material": "PETG", "orca_preset": "My PETG HF"}, spooler_type="PLA Silk")
        self.assertEqual((trays[0]["tray_type"], trays[0]["tray_info_idx"]), ("PETG HF", "P1234567"))
        self.assertEqual(trays[1]["tray_type"], "PETG")   # not linked: the Generic PETG id, OrcaSlicer's own type

    def test_a_preset_of_another_type_never_replaces_the_slots(self):
        """Only a preset OrcaSlicer reads as the slot's own type gives tray_type: Generic and Anycubic PLA Matte are
        typed "PLA", a PLA-CF or PET preset on a PLA or PETG slot is another filament, and an inheriting preset gives
        neither id nor type (its parent's id loads the parent)."""
        cases = (({"filament_type": ["PLA"]}, "PLA Matte", ("PLA", "P1234567")),
                 ({"filament_type": ["PLA-CF"]}, "PLA", ("PLA", "P1234567")),
                 ({"filament_type": "PET"}, "PETG", ("PETG", "P1234567")),
                 ({"filament_type": ["PLA Silk"], "inherits": "Generic PLA @System", "filament_id": "OFDSrzZ8"}, "PLA",
                  ("PLA", "SPL0123456789")))
        for preset, material, want in cases:
            with self.subTest(material=material, want=want):
                trays = self.linked_trays([self.user_preset("My PLA", **preset)], {"material": material, "orca_preset": "My PLA"})
                self.assertEqual((trays[0]["tray_type"], trays[0]["tray_info_idx"]), want)

    def test_slot_linked_to_a_standalone_user_preset_reports_its_id(self):
        """orca_filament_preset names a standalone user preset: its own filament_id, so sync from AMS loads it."""
        trays = self.linked_trays([self.user_preset("My PLA")], {"orca_preset": "my pla"})
        self.assertEqual(trays[0]["tray_info_idx"], "P1234567")
        self.assertEqual(trays[1]["tray_info_idx"], "OFYPdQJh")   # not linked: Generic PETG
        self.assertEqual([m for m in self.published if m.get("type") == "notice"], [])

    def test_slot_linked_to_an_inheriting_user_preset_keeps_the_usual_id(self):
        """A preset that inherits carries its parent's id and sync would load the parent: the Spooler id stays."""
        trays = self.linked_trays([self.user_preset("My PLA", inherits="Generic PLA @System", filament_id="OFDSrzZ8")],
                                  {"orca_preset": "My PLA"})
        self.assertEqual(trays[0]["tray_info_idx"], "SPL0123456789")

    def test_unknown_linked_preset_keeps_the_usual_id_and_says_so_once(self):
        plugin._preset_notices.clear()
        self.addCleanup(plugin._preset_notices.clear)
        trays = self.linked_trays([self.user_preset("My PLA") | {"compatible": False}], {"orca_preset": "My PLA"})
        self.assertEqual(trays[0]["tray_info_idx"], "SPL0123456789")
        self.agent._dirty.set()
        time.sleep(1.2)   # more pushes, the same name: no second notice
        notices = [m["text"] for m in self.published if m.get("type") == "notice"]
        self.assertEqual(len(notices), 1)
        self.assertIn('"My PLA"', notices[0])

    def test_ambiguous_linked_preset_says_so(self):
        plugin._preset_notices.clear()
        self.addCleanup(plugin._preset_notices.clear)
        trays = self.linked_trays([self.user_preset("My PLA"), self.user_preset("my pla")], {"orca_preset": "MY PLA"})
        self.assertEqual(trays[0]["tray_info_idx"], "SPL0123456789")
        notices = [m["text"] for m in self.published if m.get("type") == "notice"]
        self.assertEqual(len(notices), 1)
        self.assertIn("several", notices[0])

    def test_unreadable_user_presets_keep_the_usual_ids(self):
        plugin._user_presets_failed = False
        self.addCleanup(setattr, plugin, "_user_presets_failed", False)
        trays = self.linked_trays([], {"orca_preset": "My PLA"}, users_error=RuntimeError("boom"))
        self.assertEqual((trays[0]["tray_info_idx"], trays[1]["tray_info_idx"]), ("SPL0123456789", "OFYPdQJh"))

    def test_a_fixed_link_that_breaks_again_warns_again(self):
        plugin._preset_notices.clear()
        self.addCleanup(plugin._preset_notices.clear)
        spool = {"orca_preset": "My PLA"}
        self.agent._user_presets = []
        self.agent._linked_id(spool)
        self.agent._user_presets = [self.user_preset("My PLA")]
        self.assertEqual(self.agent._linked_id(spool), "P1234567")
        self.agent._user_presets = []
        self.agent._linked_id(spool)
        self.assertEqual(len([m for m in self.published if m.get("type") == "notice"]), 2)

    def test_missing_or_bad_preset_file_keeps_the_usual_id_and_logs_once(self):
        preset = self.user_preset("My PLA")
        self.agent._user_presets = [preset]
        spool = {"orca_preset": "My PLA"}
        logged = []
        with mock.patch.object(plugin, "log", side_effect=logged.append):
            self.assertEqual(self.agent._linked_id(spool), "P1234567")
            os.remove(preset["file"])   # gone between refreshes
            self.assertEqual([self.agent._linked_id(spool) for _ in range(3)], ["", "", ""])
            self.assertEqual(len(logged), 1)
            with open(preset["file"], "w", encoding="utf-8") as f:
                f.write("{not json")
            os.utime(preset["file"], ns=(10**18, 10**18))   # a new version whatever the timestamp resolution
            self.assertEqual([self.agent._linked_id(spool) for _ in range(3)], ["", "", ""])
            self.assertEqual(len(logged), 2)

    def test_deleted_preset_file_drops_the_cached_id(self):
        """A file read once and then deleted gives "", even when nothing else about the preset changed."""
        preset = self.user_preset("My PLA")
        self.agent._user_presets = [preset]
        spool = {"orca_preset": "My PLA"}
        with mock.patch.object(plugin, "log"):
            self.assertEqual(self.agent._linked_id(spool), "P1234567")
            os.remove(preset["file"])
            self.assertEqual(self.agent._linked_id(spool), "")

    def test_rewrite_with_the_same_mtime_is_read_again(self):
        """A rewrite inside one timestamp tick (coarse clocks, Windows) still counts as a new version: size is in the key."""
        preset = self.user_preset("My PLA")
        self.agent._user_presets = [preset]
        spool = {"orca_preset": "My PLA"}
        before = os.stat(preset["file"]).st_mtime_ns
        with mock.patch.object(plugin, "log"):
            self.assertEqual(self.agent._linked_id(spool), "P1234567")
            with open(preset["file"], "w", encoding="utf-8") as f:
                f.write("{not json")
            os.utime(preset["file"], ns=(before, before))
            self.assertEqual(self.agent._linked_id(spool), "")

    def test_preset_file_read_once_per_version(self):
        preset = self.user_preset("My PLA")
        self.agent._user_presets = [preset]
        spool = {"orca_preset": "My PLA"}
        with mock.patch.object(plugin.spooler_bridge, "standalone_preset", wraps=plugin.spooler_bridge.standalone_preset) as read:
            self.assertEqual([self.agent._linked_id(spool) for _ in range(3)], ["P1234567"] * 3)
            self.assertEqual(read.call_count, 1)
            with open(preset["file"], "w", encoding="utf-8") as f:
                json.dump({"name": "My PLA", "filament_id": "P7654321"}, f)
            os.utime(preset["file"], (time.time() + 5, time.time() + 5))
            self.assertEqual(self.agent._linked_id(spool), "P7654321")
            self.assertEqual(read.call_count, 2)

    def test_unreadable_user_presets_leave_the_catalog_working(self):
        """user_presets() raising must not stop the Spooler catalog: no linked presets, logged once."""
        plugin._user_presets_failed = False
        self.addCleanup(setattr, plugin, "_user_presets_failed", False)
        logged = []
        with mock.patch.object(plugin, "user_presets", side_effect=RuntimeError("boom")), \
                mock.patch.object(plugin, "filament_catalog", return_value=([{"name": "x"}], "Anycubic Kobra X")), \
                mock.patch.object(plugin, "log", side_effect=logged.append), \
                mock.patch.object(plugin._service, "links_for", return_value=([], {})):
            self.agent._refresh_catalog()
            self.agent._refresh_catalog()
        self.assertEqual(self.agent._catalog[0], [{"name": "x"}])
        self.assertEqual(self.agent._user_presets, [])
        self.assertEqual(len([m for m in logged if "own filament presets" in m]), 1)

    def test_user_presets_are_read_only_through_queue_on_main(self):
        """Presets are read on the UI thread only: the push thread queues the catalog read, never does it itself."""
        threads = []

        def users():
            threads.append(threading.current_thread())
            return []
        with mock.patch.object(plugin, "user_presets", side_effect=users), \
                mock.patch.object(plugin, "filament_catalog", return_value=([], "Anycubic Kobra X")):
            queued = []
            self.agent.set_queue_on_main_fn(queued.append)
            self.agent._catalog_at = 0.0
            self.agent._preferred()
            self.assertEqual(threads, [])
            self.assertEqual(len(queued), 1)
            with mock.patch.object(plugin, "filament_catalog", side_effect=RuntimeError("boom")):
                queued[0]()   # nothing escapes a queued call
        self.assertIsNone(self.agent._user_presets)

    def test_the_catalog_is_read_again_after_the_clock_went_back(self):
        """A wall clock set back (by hand or a large NTP step) must not stop the tray presets refreshing."""
        queued = []
        self.agent.set_queue_on_main_fn(queued.append)
        self.agent._catalog_at = time.time() + 3600
        self.agent._preferred()
        self.assertEqual(len(queued), 1)

    def test_user_presets_lists_own_compatible_and_incompatible_presets(self):
        meta = {"Generic PLA @System": {}, "_local/spooler/X": {"is_user": True},
                "My PLA": {"is_user": True, "file": "/u/My PLA.json", "inherits": '"Generic PLA @System"'},
                "My PETG": {"is_user": True, "is_compatible": False}}
        names = list(meta)
        fake = fake_orca.install_orca(filament_names=names, filament_meta=meta)
        sys.modules["orca"] = orca
        with mock.patch.object(plugin.orca.host, "preset_bundle", fake.host.preset_bundle):
            found = plugin.user_presets()
        self.assertEqual(found, [{"name": "My PLA", "compatible": True, "file": "/u/My PLA.json",
                                  "inherits": "Generic PLA @System"},
                                 {"name": "My PETG", "compatible": False, "file": "", "inherits": ""}])

    def test_links_for_reads_spoolman_without_touching_the_tab(self):
        svc = plugin._service
        target = service.Target("", name="Anycubic Kobra X", spoolman_url="http://sm")
        raw = [{"id": 5, "location": "Anycubic Kobra X S2", "filament": {"id": 9, "material": "PLA"}}]
        fake = mock.Mock(spools=lambda: raw)
        with mock.patch.object(svc, "_spoolman", return_value=fake):
            spools, bindings = svc.links_for(target)
        self.assertEqual(([s["id"] for s in spools], bindings), ([5], {1: 5}))
        self.assertEqual((svc.spools, svc.bindings), ([], {}))
        self.assertEqual(svc.links_for(service.Target("", spoolman_url="")), ([], {}))

    def test_filament_catalog_reads_compatible_spooler_presets(self):
        presets = {"Generic PLA @System": dict(is_system=True),
                   "_local/spooler/Y @Other": dict(bundle_id="spooler", is_compatible=False),
                   "_local/spooler/X @Anycubic Kobra X": dict(bundle_id="spooler", filament_vendor='"SUNLU"',
                                                              default_filament_colour='"#112233"', filament_type='"PLA Silk"'),
                   "My own PLA": dict()}

        class P:
            def __init__(self, name):
                meta = presets[name]
                self.name, self.bundle_id = name, meta.get("bundle_id", "")
                self.is_system, self.is_compatible = meta.get("is_system", False), meta.get("is_compatible", True)

            def config_value(self, key):
                return presets[self.name].get(key)

        names = list(presets)
        printer = mock.Mock(config_value=lambda k: {"printer_model": "Anycubic Kobra X"}.get(k))
        printer.name = "Anycubic Kobra X 0.4 nozzle"
        bundle = mock.Mock(current_printer_preset=lambda: printer,
                           filaments=mock.Mock(size=lambda: len(names), preset=lambda i: P(names[i])))
        with mock.patch.object(orca.host, "preset_bundle", return_value=bundle):
            found, label = plugin.filament_catalog()
        self.assertEqual(found, [{"name": "_local/spooler/X @Anycubic Kobra X", "bundle_id": "spooler",
                                  "vendor": "SUNLU", "colour": "#112233", "type": "PLA Silk"}])
        self.assertEqual(label, "Anycubic Kobra X")

    def test_filament_catalog_is_for_the_connected_kobra_not_the_selected_printer(self):
        """Regression: with a Snapmaker U1 selected in OrcaSlicer, its Spooler presets (compatible with the U1) must not be
        offered for the Kobra X's slots; the label is the Kobra's model, so nothing reads as "made for this printer"."""
        presets = {"_local/spooler/3D Procer PLA Marrom terra @Snapmaker U1": dict(compatible_printers='"Snapmaker U1 (0.4 nozzle)"'),
                   "_local/spooler/eSUN PLA @Snapmaker U1": dict(),
                   "_local/spooler/eSUN PLA @Anycubic Kobra X": dict(is_compatible=False,
                                                                     compatible_printers='"Anycubic Kobra X 0.4 nozzle"'),
                   "_local/spooler/Any PLA": dict(is_compatible=False)}

        class P:
            def __init__(self, name):
                self.name, self.bundle_id = name, "spooler"
                self.is_compatible = presets[name].get("is_compatible", True)

            def config_value(self, key):
                return presets[self.name].get(key)

        names = list(presets)
        printer = mock.Mock(config_value=lambda k: {"printer_model": "Snapmaker U1"}.get(k))
        printer.name = "Snapmaker U1 (0.4 nozzle)"
        bundle = mock.Mock(current_printer_preset=lambda: printer,
                           filaments=mock.Mock(size=lambda: len(names), preset=lambda i: P(names[i])))
        with mock.patch.object(orca.host, "preset_bundle", return_value=bundle), \
                mock.patch.object(plugin, "_connected_model", return_value="Anycubic Kobra X"):
            found, label = plugin.filament_catalog()
        self.assertEqual([p["name"] for p in found], ["_local/spooler/eSUN PLA @Anycubic Kobra X", "_local/spooler/Any PLA"])
        self.assertEqual(label, "Anycubic Kobra X")
        ctx = plugin.spooler_bridge.match_context(found, label, [], {}, [], {})
        match = plugin.spooler_bridge.slot_match(ctx, {"global_index": 0, "type": "PLA", "color": [120, 60, 30]},
                                                 {"id": 7, "vendor": "3D Procer", "material": "PLA", "colour": "#783C1E"})
        self.assertEqual((match["name"], match["source"]), ("Generic PLA", "generic"))
        self.assertNotIn(["printer", ""], [r for c in match["candidates"] for r in c["reasons"]])

    def test_connected_model_names_the_kobra(self):
        svc = mock.Mock(lock=threading.Lock(), target=mock.Mock(host="10.0.0.2"), view_for=lambda h: {"mode_id": "20030"})
        with mock.patch.object(plugin, "_service", svc):
            self.assertEqual(plugin._connected_model(), "Anycubic Kobra X")
        with mock.patch.object(plugin, "_service", None):
            self.assertEqual(plugin._connected_model(), "")

    def test_status_push_survives_a_failing_sample(self):
        """One status sample that raises must not end the Device tab's pusher thread for the rest of the session."""
        self.connect()
        real, calls = plugin.bambu.push_status, []

        def flaky(*a, **kw):
            calls.append(1)
            if len(calls) == 1:
                raise ValueError("bad sample")
            return real(*a, **kw)
        plugin.bambu.push_status = flaky
        self.addCleanup(setattr, plugin.bambu, "push_status", real)
        self.events["message"].clear()
        self.agent._dirty.set()
        wait(lambda: calls)
        self.agent._dirty.set()
        wait(lambda: self.events["message"])
        self.assertTrue(self.agent._pusher.is_alive())

    def test_device_tab_unload_with_nothing_loaded_is_refused(self):
        self.connect()
        unload = {"print": {"command": "ams_change_filament", "ams_id": 255, "slot_id": 255, "target": 255}}
        self.assertEqual(self.agent.send_message_to_printer("127.0.0.1", json.dumps(unload), 0, 0), plugin.ERR_INVALID_HANDLE)
        time.sleep(0.2)
        self.assertFalse(self.sent("multiColorBox", "feedFilament"))

    def test_start_camera_with_no_printer(self):
        """command_start_camera never starts a capture thread for a session that has just gone."""
        self.connect()
        conn = plugin._service.connections["127.0.0.1"]
        errors = []
        old = threading.excepthook
        threading.excepthook = lambda args: errors.append(args.exc_value)
        self.addCleanup(setattr, threading, "excepthook", old)

        class Swapped:
            connected, printer, host = True, None, "127.0.0.1"

            def view(self):
                return conn.view()
        plugin._service.connections["127.0.0.1"] = Swapped()
        self.addCleanup(plugin._service.connections.__setitem__, "127.0.0.1", conn)
        self.assertEqual(self.agent.command_start_camera("127.0.0.1"), plugin.ERR_CONNECT)
        time.sleep(0.2)
        self.assertEqual(errors, [])

    def test_print_a_file_on_the_printer(self):
        """start_sdcard_print: the file already on the printer, with both print options and a finished stage."""
        self.connect()
        self.fake.reply("file", "listLocal", {"records": [{"filename": "a.gcode", "size": 1, "timestamp": 1}]}, code=200)
        stages = []
        params = pa.PrintParams(dst_file="/a.gcode", task_bed_leveling=True, task_vibration_cali=True)
        self.assertEqual(self.agent.start_sdcard_print(params, lambda *a: stages.append(a), lambda: False), 0)
        start = wait(lambda: self.sent("print", "start"))[0]["data"]
        self.assertEqual(start["filename"], "a.gcode")
        self.assertEqual((start["task_settings"]["auto_leveling"], start["task_settings"]["vibration_compensation"]), (1, 1))
        self.assertEqual(stages[-1][0], plugin.STAGE_FINISHED)

    def test_orca_print_options(self):
        """OrcaSlicer's Print dialog never sends vibration compensation (SelectMachine.cpp passes false): the Kobra
        Control setting is the default. Its Flow Dynamics Calibration and Timelapse start "on" for a printer it has no
        saved choice for, so with the default settings (both off, untested on the printer) neither is sent."""
        self.connect()
        params = pa.PrintParams(project_name="cube", filename=make_3mf(self.tmp), ams_mapping="[0]", task_flow_cali=True,
                                task_record_timelapse=True)
        self.assertEqual(self.agent.start_local_print(params, None, lambda: False), 0)
        task = wait(lambda: self.sent("print", "start"))[0]["data"]["task_settings"]
        self.assertEqual((task["vibration_compensation"], task["flow_calibration"], task["timelapse"]["status"]), (1, 0, 0))

    def test_orca_print_options_opted_in(self):
        self.connect()
        plugin.get_store().update({"flow_calibration": True, "timelapse": True})
        params = pa.PrintParams(project_name="cube", filename=make_3mf(self.tmp), ams_mapping="[0]", task_flow_cali=True,
                                task_record_timelapse=True)
        self.assertEqual(self.agent.start_local_print(params, None, lambda: False), 0)
        task = wait(lambda: self.sent("print", "start"))[0]["data"]["task_settings"]
        self.assertEqual((task["flow_calibration"], task["timelapse"]), (1, {"status": 1, "count": 0, "type": 64}))

    def test_job_task(self):
        params = pa.PrintParams(task_bed_leveling=True, task_record_timelapse=True, task_flow_cali=True)
        self.assertEqual(plugin.job_task(params, {"vibration_compensation": True}),
                         {"auto_leveling": True, "vibration_compensation": True, "flow_calibration": False, "timelapse": False})
        self.assertEqual(plugin.job_task(params, plugin.settings.DEFAULTS),   # defaults: the untested options stay off
                         {"auto_leveling": True, "vibration_compensation": True, "flow_calibration": False, "timelapse": False})
        both = {"flow_calibration": True, "timelapse": True}
        self.assertEqual({k: plugin.job_task(params, both)[k] for k in both}, both)
        self.assertEqual({k: plugin.job_task(pa.PrintParams(), both)[k] for k in both}, {k: False for k in both})   # dialog off

    def test_job_task_auto_leveling_needs_dialog_and_setting(self):
        on, off = pa.PrintParams(task_bed_leveling=True), pa.PrintParams(task_bed_leveling=False)
        self.assertTrue(plugin.job_task(on, plugin.settings.DEFAULTS)["auto_leveling"])     # default: unchanged
        self.assertFalse(plugin.job_task(on, {"auto_leveling": False})["auto_leveling"])     # setting off wins
        self.assertFalse(plugin.job_task(off, {"auto_leveling": True})["auto_leveling"])     # dialog off wins

    def test_orca_print_without_auto_leveling_setting(self):
        self.connect()
        plugin.get_store().update({"auto_leveling": False})
        params = pa.PrintParams(project_name="cube", filename=make_3mf(self.tmp), ams_mapping="[0]", task_bed_leveling=True)
        self.assertEqual(self.agent.start_local_print(params, None, lambda: False), 0)
        self.assertEqual(wait(lambda: self.sent("print", "start"))[0]["data"]["task_settings"]["auto_leveling"], 0)
        self.assertFalse(plugin.job_task(params, {})["vibration_compensation"])
        self.assertFalse(plugin.job_task(params, {"vibration_compensation": False})["vibration_compensation"])
        self.assertTrue(plugin.job_task(pa.PrintParams(task_vibration_cali=True), {"vibration_compensation": False})["vibration_compensation"])

    def test_status_shows_flow_dynamics_calibration(self):
        msg = self.connect()["print"]
        self.assertEqual(msg["home_flag"] >> 16 & 1, 1)

    def test_switching_printer_releases_the_old_connection(self):
        """connect_printer for another address closes the session to the previous one (disconnect_printer does)."""
        self.connect()
        params = pa.PrinterConnectionParams(dev_id="other", host="127.0.0.2", password="")
        self.assertEqual(self.agent.connect_printer(params), 0)
        wait(lambda: "127.0.0.1" not in plugin._service.connections)
        self.assertIn("127.0.0.2", plugin._service.connections)

    def test_discovery_announces_the_printer(self):
        self.connect()
        self.assertTrue(self.agent.start_discovery(True, False))
        self.assertEqual(self.events["ssdp"][-1]["dev_ip"], "127.0.0.1")
        detect = pa.DetectResult()
        self.assertEqual(self.agent.bind_detect("127.0.0.1", "", detect), 0)
        self.assertEqual((detect.dev_id, detect.dev_name, detect.version), ("127.0.0.1", "KX", "2.1.0"))

    def test_discovery_before_connect_announces_the_presets_printer_at_once(self):
        """OrcaSlicer 2.5's select_machine() runs right after start_discovery() and looks only among this agent's
        machines: the preset's printer is announced first, synchronously, under the dev_id select_machine() uses
        (host:printhost_port), so an entry another agent saved for that address (an OctoPrint physical printer)
        moves to kobracontrol, and Print finds the printer."""
        bundle = orca.host.preset_bundle()
        preset = bundle.current_printer_preset()
        old, old_full = type(preset).config_value, bundle.full_config_value
        values = {"printer_agent": "kobracontrol", "print_host": "http://192.0.2.88/", "printhost_port": "8080"}
        type(preset).config_value = lambda self, key: values.get(key)
        bundle.full_config_value = lambda key: values.get(key)
        try:
            self.assertTrue(self.agent.start_discovery(True, False))
            values.update(printhost_port="", print_host="")   # no print host: the printer the tab found
            plugin._service.set_target(service.Target("192.0.2.7"))
            self.agent.start_discovery(True, False)
        finally:
            type(preset).config_value, bundle.full_config_value = old, old_full
        self.assertEqual([(m["dev_id"], m["dev_ip"]) for m in self.events["ssdp"]],
                         [("192.0.2.88:8080", "192.0.2.88"), ("192.0.2.7", "192.0.2.7")])
        self.assertEqual(self.events["queued"], 0)   # not queued: select_machine() must already see it
        self.assertEqual(plugin.dev_id_from_address("https://192.0.2.88:7125/x", ""), "192.0.2.88:7125")

    def test_discovery_before_the_printer_answers_announces_the_presets_model(self):
        """Before the printer answers, the announced dev_type is the preset's printer_model, not MODEL (the Kobra X):
        OrcaSlicer's printer sync compares it with the preset's model and else switches to a Kobra X preset."""
        bundle = orca.host.preset_bundle()
        preset = bundle.current_printer_preset()
        old, old_full = type(preset).config_value, bundle.full_config_value
        values = {"printer_agent": "kobracontrol", "print_host": "192.0.2.88", "printer_model": "Anycubic Kobra S1"}
        type(preset).config_value = lambda self, key: values.get(key)
        bundle.full_config_value = lambda key: values.get(key)
        try:
            self.agent.start_discovery(True, False)
        finally:
            type(preset).config_value, bundle.full_config_value = old, old_full
        self.assertEqual(self.events["ssdp"][-1]["dev_type"], "Anycubic Kobra S1")
        detect = pa.DetectResult()
        self.agent.bind_detect("192.0.2.88", "", detect)
        self.assertEqual(detect.model_id, "Anycubic Kobra S1")

    def test_status_carries_the_presets_nozzle_and_the_printers_model(self):
        """The printer reports no nozzle: the push carries the preset's nozzle diameter (read on the UI thread at
        connect) and the printer's own model, so OrcaSlicer's printer sync keeps the kobracontrol preset."""
        bundle = orca.host.preset_bundle()
        preset = bundle.current_printer_preset()
        old, old_full = type(preset).config_value, bundle.full_config_value
        values = {"printer_agent": "kobracontrol", "printer_model": "Anycubic Kobra S1", "nozzle_diameter": "0.6,0.6"}
        type(preset).config_value = lambda self, key: values.get(key)
        bundle.full_config_value = lambda key: values.get(key)
        try:
            msg = self.connect()
        finally:
            type(preset).config_value, bundle.full_config_value = old, old_full
        self.assertEqual(msg["print"]["nozzle_diameter"], "0.6")
        self.assertEqual(msg["print"]["printer_type"], plugin.model_of(plugin._service.view_for(self.fake.host)))

    def test_nozzle_diameter_of_a_preset_value(self):
        for value, want in (("0.4", 0.4), ("0.6,0.6", 0.6), ('"0.8"', 0.8), (0.2, 0.2), ([0.4], 0.4),
                            ("", 0.0), (None, 0.0), ("nan", 0.0), ("abc", 0.0), ("-1", 0.0), ([], 0.0)):
            self.assertEqual(plugin.nozzle_diameter_of(value), want, value)

    def test_discovery_after_preset_switch_announces_the_new_presets_printer(self):
        """GitHub #82: connected to one printer, selecting another preset announces that preset's printer (its
        print host), not the one connected first, so select_machine() finds it and connects the agent there."""
        self.connect()
        bundle = orca.host.preset_bundle()
        preset = bundle.current_printer_preset()
        old, old_full = type(preset).config_value, bundle.full_config_value
        values = {"printer_agent": "kobracontrol", "print_host": "192.0.2.74", "printhost_port": ""}
        type(preset).config_value = lambda self, key: values.get(key)
        bundle.full_config_value = lambda key: values.get(key)
        try:
            self.agent.start_discovery(True, False)
            values.update(print_host="")   # a preset without a print host: the printer the agent is connected to
            self.agent.start_discovery(True, False)
        finally:
            type(preset).config_value, bundle.full_config_value = old, old_full
        self.assertEqual([(m["dev_id"], m["dev_ip"]) for m in self.events["ssdp"][-2:]],
                         [("192.0.2.74", "192.0.2.74"), (self.agent.dev_id, "127.0.0.1")])

    def test_replies_and_codes(self):
        self.connect()
        send = self.agent.send_message_to_printer
        self.assertEqual(send("127.0.0.1", json.dumps({"info": {"command": "get_version"}}), 0, 0), 0)
        self.assertEqual(self.events["message"][-1]["info"]["module"][0]["sw_ver"], "2.1.0")
        self.assertEqual(send("127.0.0.1", json.dumps({"system": {"command": "get_access_code"}}), 0, 0), 0)
        self.assertEqual(self.events["message"][-1]["system"]["access_code"], "1234")
        self.assertEqual(send("127.0.0.1", json.dumps({"print": {"command": "skip_objects", "obj_list": [1]}}), 0, 0), -7010)
        self.assertEqual(send("127.0.0.1", "{bad", 0, 0), -19)
        self.assertEqual(send("127.0.0.1", json.dumps({"print": {"command": "pause"}}), 0, 0), -1)   # idle
        time.sleep(0.2)
        self.assertFalse(self.sent("print", "pause"))

    def test_gcode_commands(self):
        self.connect()
        cmd = {"print": {"command": "gcode_line", "param": "M104 S210\n", "sequence_id": "5"}}
        self.assertEqual(self.agent.send_message_to_printer("127.0.0.1", json.dumps(cmd), 0, 0), 0)
        self.assertEqual(wait(lambda: self.sent("tempature", "set"))[0]["data"]["target_nozzle_temp"], 210)
        reply = wait(lambda: next((m for m in self.events["message"] if m.get("print", {}).get("command") == "gcode_line"), None))
        self.assertEqual((reply["print"]["sequence_id"], reply["print"]["result"]), ("5", "success"))
        light = {"system": {"command": "ledctrl", "led_node": "chamber_light", "led_mode": "on"}}
        self.assertEqual(self.agent.send_message_to_printer("127.0.0.1", json.dumps(light), 0, 0), 0)
        wait(lambda: self.sent("light", "control"))
        setting = {"print": {"command": "ams_filament_setting", "ams_id": 0, "slot_id": 2, "tray_color": "112233FF",
                             "tray_type": "ABS"}}
        self.assertEqual(self.agent.send_message_to_printer("127.0.0.1", json.dumps(setting), 0, 0), 0)
        info = wait(lambda: self.sent("multiColorBox", "setInfo"))[0]["data"]["multi_color_box"][0]
        self.assertEqual((info["id"], info["slots"][0]["index"], info["slots"][0]["type"]), (0, 2, "ABS"))

    def test_verify_job_does_not_upload(self):
        self.connect()
        params = pa.PrintParams(project_name="verify_job", filename=make_3mf(self.tmp), dev_ip="127.0.0.1")
        self.assertEqual(self.agent.start_send_gcode_to_sdcard(params, None, None, None), 0)
        self.assertEqual(self.fake.uploads, [])

    def test_a_job_goes_to_the_printer_it_names(self):
        """OrcaSlicer's Multi-device tab names each printer in PrintParams.dev_ip: the connected printer must not get
        another printer's job."""
        self.connect()
        params = pa.PrintParams(project_name="cube", filename=make_3mf(self.tmp), plate_index=1, dev_ip="127.0.0.9")
        self.assertNotEqual(self.agent.start_send_gcode_to_sdcard(params, None, lambda: False, None), 0)   # unreachable
        self.assertEqual(self.fake.uploads, [])
        params = pa.PrintParams(project_name="cube", filename=make_3mf(self.tmp), plate_index=1, dev_ip="127.0.0.1")
        self.assertEqual(self.agent.start_send_gcode_to_sdcard(params, None, lambda: False, None), 0)
        self.assertEqual(self.fake.uploads[0]["filename"], "cube.gcode")

    def test_send_uploads_only(self):
        self.connect()
        stages = []
        params = pa.PrintParams(project_name="cube", filename=make_3mf(self.tmp), plate_index=1)
        self.assertEqual(self.agent.start_send_gcode_to_sdcard(params, lambda *a: stages.append(a), lambda: False, None), 0)
        self.assertEqual(self.fake.uploads[0]["filename"], "cube.gcode")
        self.assertEqual(stages[-1][0], plugin.STAGE_FINISHED)
        time.sleep(0.2)
        self.assertFalse(self.sent("print", "start"))

    def test_print_with_tray_mapping(self):
        self.connect()
        stages = []
        params = pa.PrintParams(project_name="cube", filename=make_3mf(self.tmp), plate_index=1, ams_mapping="[3, -1]",
                                ams_mapping_info=json.dumps([{"ams": 3, "sourceColor": "#00FF00", "filamentType": "PLA"},
                                                             {"ams": -1}]),
                                task_bed_leveling=True)
        self.assertEqual(self.agent.start_local_print(params, lambda *a: stages.append(a), lambda: False), 0)
        start = wait(lambda: self.sent("print", "start"))[0]["data"]
        self.assertEqual([(m["paint_index"], m["ams_index"]) for m in start["ams_settings"]["ams_box_mapping"]], [(0, 3)])
        self.assertEqual(start["task_settings"]["auto_leveling"], 1)
        self.assertEqual([s[0] for s in stages][0], plugin.STAGE_CREATE)
        self.assertIn(plugin.STAGE_UPLOAD, [s[0] for s in stages])
        self.assertEqual(stages[-1][0], plugin.STAGE_FINISHED)

    def test_cancelled_print(self):
        self.connect()
        params = pa.PrintParams(project_name="cube", filename=make_3mf(self.tmp), ams_mapping="[0]")
        self.assertEqual(self.agent.start_local_print(params, None, lambda: True), plugin.ERR_CANCELED)
        self.assertEqual(self.fake.uploads, [])

    def test_camera_mode_follows_url_scheme(self):   # the real Kobra X: http://<ip>:18088/live/<token>
        self.connect()
        for url, mode in (("http://127.0.0.1:18088/live/tok", pa.CameraStreamMode.HTTP),
                          ("https://127.0.0.1/live", pa.CameraStreamMode.HTTPS),
                          ("rtsp://127.0.0.1/live", pa.CameraStreamMode.RTSP),
                          ("ftp://127.0.0.1/x", pa.CameraStreamMode.None_)):
            self.fake.report("info/report", {"type": "info", "action": "update", "state": "success",
                                             "data": {"urls": {"rtspUrl": url}}})
            wait(lambda: plugin._service.view_for(self.fake.host)["camera_url"] == url)
            self.assertEqual(self.agent.get_camera_stream_mode(), mode, url)

    def test_foreign_camera_host_is_not_handed_to_orca(self):   # M2
        self.connect()
        self.fake.report("info/report", {"type": "info", "action": "update", "state": "success",
                                         "data": {"urls": {"rtspUrl": "rtsp://203.0.113.9/live"}}})
        wait(lambda: plugin._service.view_for(self.fake.host)["camera_url"].startswith("rtsp://203"))
        self.assertEqual(self.agent.get_camera_url(), "")
        self.assertEqual(self.agent.get_camera_stream_mode(), pa.CameraStreamMode.None_)

    def test_camera(self):
        self.connect()
        self.assertEqual(self.agent.get_camera_stream_mode(), pa.CameraStreamMode.RTSP)
        self.assertEqual(self.agent.get_camera_url(), "rtsp://127.0.0.1:1/live")
        time.sleep(0.2)
        self.assertFalse(self.sent("video", "startCapture"))
        self.assertEqual(self.agent.command_start_camera("127.0.0.1"), 0)
        wait(lambda: self.sent("video", "startCapture"))

    def test_disconnect_is_fast(self):
        self.connect()
        started = time.monotonic()
        self.assertEqual(self.agent.disconnect_printer(), 0)
        self.assertLess(time.monotonic() - started, 0.5)


class SevenSources(Base):
    """The spool holder's 3 positions (box -1) and the ACE's 4 slots reach OrcaSlicer as 7 trays in two 4-tray units,
    and a print maps each chosen tray to its own print slot: holder position n -> n, ACE slot n -> 4 + n."""

    def setUp(self):
        super().setUp()
        self.fake.reply("multiColorBox", "getInfo", {"head_tools_model": 1, "multi_color_box": [HOLDER_BOX, ACE0]})

    def test_trays_reported(self):
        ams = self.connect()["print"]["ams"]
        self.assertEqual([(u["id"], u["display_name"], len(u["tray"])) for u in ams["ams"]],
                         [("0", "ACE 1", 4), ("1", "Spool holder", 4)])
        self.assertEqual([t["tray_type"] for t in ams["ams"][1]["tray"]], ["PLA", "", "PETG", ""])
        self.assertEqual(ams["tray_exist_bits"], "5B")   # 7 sources: ACE slots 1, 2, 4 and holder 1, 3 hold filament

    def test_print_maps_holder_and_ace(self):
        self.connect()
        params = pa.PrintParams(project_name="cube", filename=make_3mf(self.tmp), plate_index=1, ams_mapping="[6, 1]",
                                ams_mapping_info=json.dumps([{"ams": 6, "sourceColor": "#262626", "filamentType": "PETG"},
                                                             {"ams": 1, "sourceColor": "#0000FF", "filamentType": "PETG"}]))
        self.assertEqual(self.agent.start_local_print(params, None, lambda: False), 0)
        start = wait(lambda: self.sent("print", "start"))[0]["data"]
        self.assertEqual([(m["paint_index"], m["ams_index"]) for m in start["ams_settings"]["ams_box_mapping"]],
                         [(0, 2), (1, 5)])

    def test_tpu_on_the_holder_prints_from_the_external_spool(self):
        """#132: TPU on the spool holder is OrcaSlicer's external spool (vt_tray), so its print dialog can send it;
        the dialog then says ams_mapping -1 and ams_mapping2 {"ams_id": 255}, which prints from that holder slot."""
        tpu = dict(HOLDER_BOX["slots"][2], type="TPU 95A")
        head = dict(HOLDER_BOX, slots=[HOLDER_BOX["slots"][0], HOLDER_BOX["slots"][1], tpu])
        self.fake.reply("multiColorBox", "getInfo", {"head_tools_model": 1, "multi_color_box": [head, ACE0]})
        msg = self.connect()["print"]
        self.assertEqual((msg["vt_tray"]["id"], msg["vt_tray"]["tray_type"]), ("255", "TPU"))
        self.assertEqual([t["tray_type"] for t in msg["ams"]["ams"][1]["tray"]], ["PLA", "", "", ""])
        params = pa.PrintParams(project_name="cube", filename=make_3mf(self.tmp), plate_index=1, ams_mapping="[-1, 1]",
                                ams_mapping2=json.dumps([{"ams_id": 255, "slot_id": 0}, {"ams_id": 0, "slot_id": 1}]),
                                ams_mapping_info=json.dumps([{"ams": 255, "sourceColor": "#262626", "filamentType": "TPU"},
                                                             {"ams": 1, "sourceColor": "#0000FF", "filamentType": "PETG"}]))
        self.assertEqual(self.agent.start_local_print(params, None, lambda: False), 0)
        start = wait(lambda: self.sent("print", "start"))[0]["data"]
        self.assertEqual([(m["paint_index"], m["ams_index"]) for m in start["ams_settings"]["ams_box_mapping"]],
                         [(0, 2), (1, 5)])   # holder position 2; ACE slot 1

    def test_the_external_spool_gone_is_no_tray(self):   # no TPU on the holder any more: as an unmapped filament
        self.connect()
        self.assertEqual(self.agent._external_trays(self.fake.host, [plugin.bambu.VIRTUAL_TRAY, 1]), [-1, 1])
        self.assertEqual(plugin.job_filaments(pa.PrintParams(ams_mapping="[-1, 3]", ams_mapping2=json.dumps(
            [{"ams_id": 255, "slot_id": 0}, {"ams_id": 0, "slot_id": 3}])))[0], [plugin.bambu.VIRTUAL_TRAY, 3])

    def test_several_filaments_on_the_external_spool_are_no_choice(self):
        """Orca Cloud comment 5726fb87: OrcaSlicer's Send print job window showed only "Ext" for a multicolour plate
        and the print failed on the printer. One external spool can't print several filaments: such a choice is no
        choice, so Kobra print setup starts from its own colour match and a print without it uses the loaded slots."""
        ext = {"ams_id": 255, "slot_id": 0}
        params = pa.PrintParams(ams_mapping="[-1, -1, 2]", ams_mapping2=json.dumps([ext, ext, {"ams_id": 0, "slot_id": 2}]))
        self.assertEqual(plugin.job_filaments(params)[0], [-1, -1, 2])

    def test_all_seven_sources_keep_their_own_preset_and_print_slot(self):
        """Holder (3) + ACE (4), all loaded, reported shuffled: every tray is its own source with its own spool's
        Spooler preset id, and its tray id prints from that source's slot. profiles.json is read by the push thread,
        so a UI queue that never runs (or runs late) can't leave Generic ids."""
        def slot(i, color, kind):
            return {"index": i, "status": 5, "type": kind, "color": list(color), "brand_name": "public"}
        ace_colors = {0: (250, 0, 0), 1: (0, 250, 0), 2: (0, 0, 250), 3: (250, 250, 0)}
        holder_colors = {0: (10, 20, 30), 1: (40, 50, 60), 2: (70, 80, 90)}
        box = dict(ACE0, loaded_slot=-1, slots=[slot(i, ace_colors[i], "PLA") for i in (3, 1, 0, 2)])
        head = dict(HOLDER_BOX, slots=[slot(i, holder_colors[i], "PETG") for i in (2, 0, 1)])
        boxes = [box, head]   # ACE first, every slot list reversed or rotated
        self.fake.reply("multiColorBox", "getInfo", {"head_tools_model": 1, "multi_color_box": boxes})
        label, spools, bindings, presets, want = "Anycubic Kobra X", [], {}, [], {}
        profiles = {"version": 1, "filaments": {}, "ids": {}}
        sources = [(ace_colors[i], i) for i in range(4)] + [(holder_colors[i], 4 + i) for i in range(3)]
        for n, (color, g) in enumerate(sources):
            hexcolor = "#%02X%02X%02X" % color
            name = "_local/spooler/Spool %d @%s" % (n, label)
            presets.append({"name": name, "bundle_id": "spooler", "vendor": "Acme", "colour": hexcolor})
            profiles["filaments"][str(100 + n)] = {label: name}
            profiles["ids"][name] = "SPL%07d" % n
            spools.append({"id": 50 + n, "filament_id": 100 + n, "vendor": "Acme", "material": "PLA", "colour": hexcolor})
            bindings[g] = 50 + n
            want[color] = "SPL%07d" % n
        with mock.patch.object(plugin, "filament_catalog", return_value=(presets, label)), \
                mock.patch.object(plugin.spooler_bridge, "read_json", wraps=lambda folder, file: (
                    profiles if file == plugin.spooler_bridge.PROFILES_FILE else real_read_json(folder, file))), \
                mock.patch.object(plugin._service, "links_for", return_value=(spools, bindings)):
            self.connect()
            wait(lambda: self.agent._links[1])
            held, real_refresh = [], self.agent._refresh_catalog
            self.agent._refresh_catalog = lambda: held.append(1)   # queued, but the UI thread has not run the read
            self.agent._profiles, self.agent._catalog_at = {}, 0.0
            self.events["message"].clear()
            self.agent._dirty.set()
            msg = wait(lambda: next((m for m in self.events["message"] if m.get("print", {}).get("ams", {}).get("ams")), None))
            self.assertTrue(held)
            ams = msg["print"]["ams"]
            self.agent._refresh_catalog = real_refresh
            real_refresh()   # the UI read runs late: the ids stay (profiles.json is not part of it)
            self.assertEqual(self.agent._profiles, profiles)
        self.assertEqual(ams["tray_exist_bits"], "7F")
        self.assertEqual([(u["id"], u["display_name"]) for u in ams["ams"]], [("0", "ACE 1"), ("1", "Spool holder")])
        slots = ace.aggregate_slots(boxes, "ace_hub")[0]
        seen = {}
        for unit in ams["ams"]:
            for t in unit["tray"]:
                if t.get("tray_slot_placeholder"):
                    continue
                tray = int(unit["id"]) * 4 + int(t["id"])
                src = ace.slot_for_tray(tray, slots)
                color = tuple(int(t["tray_color"][i:i + 2], 16) for i in (0, 2, 4))
                self.assertEqual(tuple(src["color"]), color)   # the tray shows its own slot, not a neighbour's
                self.assertEqual(t["tray_info_idx"], want[color])
                self.assertEqual(bindings[src["global_index"]], 50 + int(want[color][3:]))   # binding follows the source
                seen[tray] = ace.slot_to_print_ams_index(src, "ace_hub")
        self.assertEqual(seen, {0: 4, 1: 5, 2: 6, 3: 7, 4: 0, 5: 1, 6: 2})
        # the consumer side: the trays OrcaSlicer picks (ACE slot 4 = tray 3, holder 2 = tray 5) print from those sources
        params = pa.PrintParams(project_name="cube", filename=make_3mf(self.tmp), plate_index=1, ams_mapping="[3, 5]",
                                ams_mapping_info=json.dumps([{"ams": 3, "sourceColor": "#FAFA00", "filamentType": "PLA"},
                                                             {"ams": 5, "sourceColor": "#28323C", "filamentType": "PETG"}]))
        self.assertEqual(self.agent.start_local_print(params, None, lambda: False), 0)
        start = wait(lambda: self.sent("print", "start"))[0]["data"]
        self.assertEqual([(m["paint_index"], m["ams_index"]) for m in start["ams_settings"]["ams_box_mapping"]],
                         [(0, 7), (1, 1)])


class AgentWhilePrinting(Base):
    state = "printing"

    def test_print_refused_and_error_reported(self):
        self.connect()
        stages = []
        params = pa.PrintParams(project_name="cube", filename=make_3mf(self.tmp), ams_mapping="[0]")
        code = self.agent.start_local_print(params, lambda *a: stages.append(a), lambda: False)
        self.assertEqual(code, plugin.ERR_LP_PUBLISH)
        self.assertEqual(stages[-1][0], plugin.STAGE_ERROR)
        self.assertIn("printing", stages[-1][2])
        self.assertEqual(self.fake.uploads, [])

    def test_device_tab_jog_refused(self):
        self.connect()
        jog = {"print": {"command": "gcode_line", "param": "G91 \nG1 X10.0 F3000\nG90 \n"}}
        self.assertEqual(self.agent.send_message_to_printer("127.0.0.1", json.dumps(jog), 0, 0), -1)
        self.assertEqual(self.connect()["print"]["gcode_state"], "RUNNING")


class ShowDialog:
    """Kobra Control's own print dialog after OrcaSlicer's Print (plugin.ask_print)."""

    def setUp(self):
        super().setUp()
        plugin.get_store().update({"print_dialog": True})

    def test_unpatched_window_cancels(self):
        """The fake window's default answer is Cancel: a test that forgets to answer can't print by accident."""
        self.connect()
        params = pa.PrintParams(project_name="cube", filename=make_3mf(self.tmp), ams_mapping="[0]")
        self.assertEqual(self.agent.start_local_print(params, None, lambda: False), plugin.ERR_CANCELED)
        self.assertEqual(self.fake.uploads, [])

    def show(self, answer, params=None, cancel=lambda: False):
        """Print with the dialog answering `answer` (a callable gets the page data); returns (code, page data, stages)."""
        seen, stages = {}, []

        def create_window(html, title="", width=0, height=0, on_message=None, on_close=None, on_submit=None, style=None):
            text = re.search(r'id="kobra-boot">(.*?)</script>', html, re.S).group(1)
            seen["boot"] = json.loads(text)
            seen["title"] = title
            data = seen["boot"]["data"]
            return fake_orca.FakeWindow(on_message, on_submit, answer(data) if callable(answer) else answer)

        params = params or pa.PrintParams(project_name="cube", filename=make_3mf(self.tmp), ams_mapping="[0]",
                                          ams_mapping_info='[{"sourceColor": "#FF0000FF", "filamentType": "PLA"}]',
                                          task_bed_leveling=True)
        with mock.patch.object(orca.host.ui, "create_window", create_window):
            code = self.agent.start_local_print(params, lambda *a: stages.append(a), cancel)
        return code, seen.get("boot", {}).get("data"), stages


class PrintDialog(ShowDialog, Base):
    def test_variant_presets_match_rfid_slots_and_print_with_orcaslicers_types(self):
        """Generic PLA Matte and Generic PLA High Speed are filament_type "PLA" in the slice and in ams_mapping_info: the
        dialog matches them to the RFID PLA Matte slot and an untyped slot with no variant warning, and the printer gets
        the slot's own type, or OrcaSlicer's "PLA" for the untyped slot."""
        slots = [{"index": 0, "status": 5, "type": "PLA Matte", "color": [16, 16, 16], "sku": "AHPLMT-101", "edit_status": 0},
                 {"index": 1, "status": 5, "type": "", "color": [255, 255, 255]}] + ACE0["slots"][2:]
        self.fake.reply("multiColorBox", "getInfo", {"multi_color_box": [dict(ACE0, slots=slots)]})
        self.connect()
        path = make_3mf(self.tmp)
        with zipfile.ZipFile(path, "a") as z:
            z.writestr("Metadata/project_settings.config", json.dumps({
                "filament_ids": ["OFmY0l6t", "OFmpMwxS"],
                "filament_settings_id": ["Generic PLA Matte @System", "Generic PLA High Speed @System"],
                "filament_type": ["PLA", "PLA"]}))
        params = pa.PrintParams(project_name="cube", filename=path, plate_index=1, ams_mapping="[0, 1]",
                                ams_mapping_info=json.dumps([
                                    {"ams": 0, "sourceColor": "#101010", "filamentType": "PLA", "filamentId": "OFmY0l6t"},
                                    {"ams": 1, "sourceColor": "#FFFFFF", "filamentType": "PLA", "filamentId": "OFmpMwxS"}]))
        code, data, _ = self.show(lambda d: {"trays": {"0": d["slots"][0]["tray"], "1": d["slots"][1]["tray"]}}, params)
        self.assertEqual(code, 0)
        self.assertEqual([f["type"] for f in data["filaments"]], ["PLA Matte", "PLA High Speed"])
        self.assertEqual([s["type"] for s in data["slots"][:2]], ["PLA Matte", ""])
        start = wait(lambda: self.sent("print", "start"))[0]["data"]
        self.assertEqual([(m["paint_index"], m["ams_index"], m["material_type"]) for m in start["ams_settings"]["ams_box_mapping"]],
                         [(0, 0, "PLA Matte"), (1, 1, "PLA")])

    def test_dialog_shows_the_job_slots_and_options(self):
        self.connect()
        code, data, stages = self.show({})
        self.assertEqual(code, 0)
        self.assertEqual(data["printer"]["host"], self.fake.host)
        self.assertEqual([(f["index"], f["type"], f["colour"]) for f in data["filaments"]], [(0, "PLA", "#FF0000")])
        self.assertEqual([s["type"] for s in data["slots"]], ["PLA", "PETG", "", "PLA"])
        self.assertEqual(data["trays"], {"0": data["slots"][0]["tray"]})
        self.assertEqual({o["key"]: o["lock"] for o in data["options"]}["timelapse"], "setting")
        self.assertIs(data["auto_feed"], True)
        self.assertEqual(stages[0][0], plugin.STAGE_CREATE)
        wait(lambda: self.sent("print", "start"))

    def test_chosen_slot_and_options_are_sent(self):
        self.connect()
        code, _, _ = self.show(lambda d: {"trays": {"0": d["slots"][3]["tray"]},
                                          "options": {"auto_leveling": False, "vibration_compensation": False},
                                          "remember": True})
        self.assertEqual(code, 0)
        start = wait(lambda: self.sent("print", "start"))[0]["data"]
        self.assertEqual([m["ams_index"] for m in start["ams_settings"]["ams_box_mapping"]], [3])
        self.assertEqual((start["task_settings"]["auto_leveling"], start["task_settings"]["vibration_compensation"]), (0, 0))
        memory = plugin.get_store().effective()["print_memory"][self.fake.host]
        self.assertEqual(memory["auto_leveling"], False)   # the next dialog starts from it (test_printsetup)

    def test_refused_send_remembers_nothing(self):
        self.connect()
        code, _, _ = self.show(lambda d: {"trays": {"0": d["slots"][2]["tray"]}, "options": {"auto_leveling": False},
                                          "remember": False, "auto_feed": False})
        self.assertEqual(code, plugin.ERR_LP_PUBLISH)
        self.assertEqual(plugin.get_store().effective()["print_memory"], {})
        self.assertTrue(plugin.get_store().effective()["remember_print_options"])
        self.assertEqual(self.sent("multiColorBox", "setAutoFeed"), [])   # nothing reached the printer

    def test_cancel_sends_nothing(self):
        self.connect()
        before = len(self.fake.requests)
        code, _, _ = self.show({"cancelled": True, "auto_feed": False})
        self.assertEqual(code, plugin.ERR_CANCELED)
        self.assertEqual((self.fake.uploads, self.sent("print", "start"), self.sent("multiColorBox", "setAutoFeed")), ([], [], []))
        writes = [r["msg"] for r in self.fake.requests[before:] if isinstance(r["msg"], dict)
                  and (r["msg"].get("type"), r["msg"].get("action")) not in test_service.READ_ONLY]
        self.assertEqual(writes, [])
        self.assertEqual(plugin.get_store().effective()["print_memory"], {})

    def silent(self, open_for, ready=True):
        """A window that never answers: ready (or not), open for `open_for` checks of is_open()."""
        calls, closed = [0], []

        def create_window(html, on_message=None, on_submit=None, **kw):
            if ready:
                on_message({"ready": True})

            def is_open():
                calls[0] += 1
                return calls[0] <= open_for
            return types.SimpleNamespace(is_open=is_open, post=lambda d: None, close=lambda: closed.append(1))
        return create_window, closed

    def print_with(self, create_window):
        stages = []
        params = pa.PrintParams(project_name="cube", filename=make_3mf(self.tmp), ams_mapping="[0]")
        with mock.patch.object(orca.host.ui, "create_window", create_window):
            code = self.agent.start_local_print(params, lambda *a: stages.append(a), lambda: False)
        return code, stages

    def test_window_closed_by_the_system_sends_nothing(self):
        self.connect()
        create_window, _ = self.silent(open_for=1)
        self.assertEqual(self.print_with(create_window)[0], plugin.ERR_CANCELED)
        self.assertEqual(self.fake.uploads, [])

    def test_window_that_never_shows_times_out(self):
        self.connect()
        create_window, closed = self.silent(open_for=10 ** 6, ready=False)
        with mock.patch.object(plugin, "DIALOG_READY", 0.3):
            code, stages = self.print_with(create_window)
        self.assertEqual((code, closed, self.fake.uploads), (plugin.ERR_LP_PUBLISH, [1], []))
        self.assertIn("didn't open", stages[-1][2])

    def test_window_left_open_times_out(self):
        self.connect()
        create_window, closed = self.silent(open_for=10 ** 6)
        with mock.patch.object(plugin, "DIALOG_TIMEOUT", 0.3):
            code, stages = self.print_with(create_window)
        self.assertEqual((code, closed, self.fake.uploads), (plugin.ERR_LP_PUBLISH, [1], []))
        self.assertIn("timed out", stages[-1][2])

    def test_unload_closes_an_open_window(self):
        self.connect()
        create_window, closed = self.silent(open_for=10 ** 6)

        def unload_while_open(*a, **kw):
            w = create_window(*a, **kw)
            threading.Timer(0.3, self.agent.on_unload).start()
            return w
        self.assertEqual((self.print_with(unload_while_open)[0], closed), (plugin.ERR_CANCELED, [1]))
        self.assertEqual(plugin._open_dialogs, set())

    def test_refresh_after_a_failed_read_unlocks_start(self):
        """A read fails (the window shows the printer offline), the next one succeeds with the same slots: the
        window is told the printer can print again."""
        self.connect()
        posted, real, calls = [], plugin.service().print_snapshot, [0]

        def flaky(host):
            calls[0] += 1
            if calls[0] == 2:
                raise kobra.KobraError("no answer")
            return real(host)

        def create_window(html, on_message=None, on_submit=None, **kw):
            on_message({"ready": True})
            w = types.SimpleNamespace(is_open=lambda: True, close=lambda: None, post=posted.append)

            def answer():
                wait(lambda: any(p.get("can_print") for p in posted[1:]) if posted else False, 10)
                on_submit({"cancelled": True})
            threading.Thread(target=answer, daemon=True).start()
            return w
        with mock.patch.object(plugin, "DIALOG_REFRESH", 0.1), mock.patch.object(plugin.service(), "print_snapshot", flaky):
            self.assertEqual(self.print_with(create_window)[0], plugin.ERR_CANCELED)
        self.assertEqual((posted[0]["state"], posted[0]["can_print"]), ("offline", False))
        self.assertTrue(posted[1]["can_print"])

    def test_job_cancelled_in_orcaslicer_closes_the_dialog(self):
        self.connect()
        windows, created = [], []

        def create_window(html, on_message=None, on_submit=None, **kw):
            created.append(1)
            w = types.SimpleNamespace(open=True, is_open=lambda: True, post=lambda d: None)
            w.close = lambda: windows.append("closed")
            on_message({"ready": True})
            return w
        params = pa.PrintParams(project_name="cube", filename=make_3mf(self.tmp), ams_mapping="[0]")
        with mock.patch.object(orca.host.ui, "create_window", create_window):
            code = self.agent.start_local_print(params, None, lambda: bool(created))
        self.assertEqual((code, windows, self.fake.uploads), (plugin.ERR_CANCELED, ["closed"], []))

    def test_other_material_refused(self):
        self.connect()
        petg = lambda d: {"trays": {"0": d["slots"][1]["tray"]}, "acknowledged": ["material:0:%d" % d["slots"][1]["tray"]]}
        code, _, stages = self.show(petg)
        self.assertEqual(code, plugin.ERR_LP_PUBLISH)
        self.assertIn("another material", stages[-1][2])
        self.assertEqual(self.sent("print", "start"), [])
        self.assertEqual(self.fake.uploads, [])

    def test_same_family_variant_needs_use_anyway(self):
        self.connect()
        params = pa.PrintParams(project_name="cube", filename=make_3mf(self.tmp), ams_mapping="[0]",
                                ams_mapping_info='[{"sourceColor": "#FF0000FF", "filamentType": "PLA Silk"}]')
        code, _, stages = self.show({}, params)
        self.assertEqual(code, plugin.ERR_LP_PUBLISH)
        self.assertIn("not confirmed", stages[-1][2])
        code, _, _ = self.show(lambda d: {"acknowledged": ["variant:0:%d" % d["slots"][0]["tray"]]}, params)
        self.assertEqual(code, 0)

    def test_task_name_from_the_dialog_names_the_file(self):
        self.connect()
        self.assertEqual(self.show({"name": "Desk tidy v2"})[0], 0)
        self.assertEqual(self.fake.uploads[0]["filename"], "Desk tidy v2.gcode")

    def test_settings_link_reaches_the_tab(self):
        self.connect()
        windows = []

        def create_window(html, on_message=None, on_submit=None, **kw):
            on_message({"ready": True})
            on_message({"open_settings": True})
            w = fake_orca.FakeWindow(lambda m: None, on_submit, {"cancelled": True})
            windows.append(w)
            return w
        params = pa.PrintParams(project_name="cube", filename=make_3mf(self.tmp), ams_mapping="[0]")
        with mock.patch.object(orca.host.ui, "create_window", create_window):
            self.assertEqual(self.agent.start_local_print(params, None, lambda: False), plugin.ERR_CANCELED)
        self.assertIn({"type": "show_tab", "tab": "settings"}, self.published)

    def test_setting_off_still_refuses_another_material(self):
        self.connect()
        plugin.get_store().update({"print_dialog": False})
        params = pa.PrintParams(project_name="cube", filename=make_3mf(self.tmp), ams_mapping="[0]",
                                ams_mapping_info='[{"sourceColor": "#FF0000FF", "filamentType": "PETG"}]')
        code, data, stages = self.show({}, params)
        self.assertEqual((code, data, self.fake.uploads), (plugin.ERR_LP_PUBLISH, None, []))
        self.assertIn("another material", stages[-1][2])
        self.assertEqual(self.sent("print", "start"), [])

    def test_empty_slot_refused(self):
        self.connect()
        code, _, stages = self.show(lambda d: {"trays": {"0": d["slots"][2]["tray"]}})
        self.assertEqual(code, plugin.ERR_LP_PUBLISH)
        self.assertEqual(self.fake.uploads, [])

    def test_auto_feed_change_is_applied_before_the_print(self):
        self.connect()
        self.assertEqual(self.show({"auto_feed": False})[0], 0)
        self.assertEqual(wait(lambda: self.sent("multiColorBox", "setAutoFeed"))[0]["data"]["multi_color_box"][0]["auto_feed"], 0)

    def test_setting_off_skips_the_dialog(self):
        self.connect()
        plugin.get_store().update({"print_dialog": False})
        code, data, _ = self.show({"cancelled": True})
        self.assertEqual((code, data), (0, None))


class PrintDialogWhilePrinting(ShowDialog, Base):
    state = "printing"

    def test_busy_printer_shown_and_refused(self):
        """The dialog says the printer is busy (Print stays off there); an answer anyway is refused, nothing sent."""
        self.connect()
        code, data, stages = self.show({})
        self.assertEqual((data["printer"]["state"], data["printer"]["can_print"]), ("printing", False))
        self.assertEqual((code, self.fake.uploads), (plugin.ERR_LP_PUBLISH, []))
        self.assertIn("printing", stages[-1][2])
        self.assertEqual(plugin.get_store().effective()["print_memory"], {})


class Page(Base):
    def page(self):
        page = plugin.KobraControlPage()
        page.posted = []
        return page

    def test_hello_connects_and_sends_config(self):
        page = self.page()
        page.on_message({"type": "hello", "id": 1})
        reply = wait(lambda: next((m for m in page.posted if m.get("type") == "reply" and m.get("id") == 1), None))
        self.assertEqual(reply["result"]["address"], "127.0.0.1")
        config = next(m for m in page.posted if m["type"] == "config")
        self.assertEqual(config["limits"], {"nozzle_max": 300, "bed_max": 100})   # before a printer answers (profiles.FAMILY_LIMITS)
        self.assertEqual(config["certificate"], {"found": True, "source": "bundled"})   # the bundled certificate
        self.assertEqual(config["version"], plugin.VERSION)
        self.assertEqual(set(config["located"]), {"address", "source", "preset_host", "preset_agent", "other_agent", "spoolman_url",
                                                  "spoolman_source"})

    def test_check_again_sends_the_config_and_every_requirement(self):
        """Settings' "Check again" re-reads the certificate and Spooler (config) and checks ffmpeg on its own thread."""
        page = self.page()
        with mock.patch.object(service.requirements, "check_ffmpeg", return_value=service.requirements.item("ffmpeg", "ok", "/opt/bin/ffmpeg")), \
                mock.patch.object(service.requirements, "check_anycubic_slicer", return_value=service.requirements.item("anycubic_slicer", "missing")):
            page.on_message({"type": "check_requirements"})
            msg = wait(lambda: [m for m in page.posted if m.get("type") == "requirements" and not m["checking"]])[-1]
        config = next(m for m in page.posted if m["type"] == "config")
        self.assertNotIn("ffmpeg", config)   # never looked up on the UI thread
        items = {i["id"]: i for i in msg["items"]}
        self.assertEqual(items["ffmpeg"]["details"], "/opt/bin/ffmpeg")
        self.assertEqual(items["certificate"], {"id": "certificate", "state": "ok", "details": "bundled"})
        self.assertEqual(items["spooler"]["id"], "spooler")

    def fake_service(self, host="", spoolman_url=""):
        """A stand-in service: these tests never start a connection or a network search."""
        conn = types.SimpleNamespace(retried=0)
        conn.retry = lambda: setattr(conn, "retried", conn.retried + 1)
        svc = types.SimpleNamespace(target=service.Target(host, spoolman_url=spoolman_url), connections={host: conn},
                                    _ask_orcaslicer=mock.Mock())
        return svc, conn

    def test_allow_now_asks_orcaslicer_for_spoolman_host_wide_without_a_request(self):
        """Check everything's Allow for Spoolman: the audited urllib.Request event for the bare scheme://host, raised on
        the UI thread (OrcaSlicer shows its dialog inline and saves a Yes host-wide), no network I/O."""
        page = self.page()
        svc, _ = self.fake_service(spoolman_url="http://localhost:7912")
        with mock.patch.object(plugin, "service", return_value=svc), mock.patch("sys.audit") as audit, \
                mock.patch("urllib.request.urlopen", side_effect=AssertionError("I/O")):
            page.on_message({"type": "allow_now", "id": 4, "what": "spoolman"})
        audit.assert_called_once_with("urllib.Request", "http://localhost", None, {}, "GET")
        self.assertEqual(page.posted[-1], {"type": "reply", "id": 4, "result": {"allowed": True}})
        self.assertIn("http://localhost", plugin.get_store().effective()["spoolman_origins"])
        with mock.patch.object(plugin, "service", return_value=svc), \
                mock.patch("sys.audit", side_effect=PermissionError("audit permission required")):
            page.on_message({"type": "allow_now", "id": 5, "what": "spoolman"})
        self.assertEqual(page.posted[-1]["result"], {"allowed": False})

    def test_allow_now_printer_asks_for_the_lan_address_only(self):
        page = self.page()
        svc, _ = self.fake_service("8.8.8.8")   # not a LAN address: never asked about
        with mock.patch.object(plugin, "service", return_value=svc):
            page.on_message({"type": "allow_now", "id": 6, "what": "printer"})
        svc._ask_orcaslicer.assert_not_called()
        self.assertEqual(page.posted[-1]["result"], {"allowed": False})
        svc, conn = self.fake_service("192.0.2.50")
        with mock.patch.object(plugin, "service", return_value=svc), mock.patch.object(plugin.locate, "lan_address", return_value=True):
            page.on_message({"type": "allow_now", "id": 7, "what": "printer"})
            page.on_message({"type": "allow_now", "id": 8, "what": "anything"})
        svc._ask_orcaslicer.assert_called_once_with("192.0.2.50")
        self.assertEqual(conn.retried, 1)   # tried again now with the new grant
        self.assertEqual([m["result"] for m in page.posted[-2:]], [{"allowed": True}, {"allowed": False}])

    def test_allow_hosts_is_answered_on_the_calling_thread(self):
        page = self.page()
        page.on_message({"type": "allow_hosts", "id": 9, "hosts": ["8.8.8.8"]})   # not a pending LAN printer
        self.assertEqual(page.posted[-1], {"type": "reply", "id": 9, "result": {"allowed": [], "refused": []}})

    def test_moonraker_preset_is_a_hint_parsed_to_its_bare_host(self):
        """The owner's preset: printer_agent moonraker, print_host http://192.0.2.41:7125 (Kobralink)."""
        preset = orca.host.preset_bundle().current_printer_preset()
        old = type(preset).config_value
        values = {"printer_model": "Anycubic Kobra X", "printer_agent": "moonraker", "print_host": "http://192.0.2.41:7125"}
        type(preset).config_value = lambda self, key: values.get(key)
        try:
            self.assertEqual(plugin.preset_hints()[0::2], ("192.0.2.41", "moonraker"))
            target = plugin._target()
            self.assertEqual((target.host, target.preset_host, target.preset_agent), ("", "192.0.2.41", "moonraker"))
        finally:
            type(preset).config_value = old

    def test_octoprint_physical_printer_reaches_the_page(self):
        """A Kobra X preset set up as an OctoPrint physical printer (a Kobra X has no OctoPrint server): the page's
        config says so, so the Dashboard can explain how to print through the kobracontrol agent instead."""
        preset = orca.host.preset_bundle().current_printer_preset()
        old = type(preset).config_value
        values = {"printer_model": "Anycubic Kobra X", "host_type": "octoprint", "print_host": "192.0.2.88"}
        type(preset).config_value = lambda self, key: values.get(key)
        try:
            plugin._target()   # the tab reads the preset on the UI thread
            config = self.page()._config_message()
        finally:
            type(preset).config_value = old
        self.assertEqual(config["setup"], {"kobra": True, "agent": "", "host_type": "octoprint", "host": "192.0.2.88", "bridged": False})

    def test_only_retry_hello_asks_for_a_retry(self):
        """The page says hello on open and on selection changes; only its Retry button may cut the backoff short."""
        page = self.page()
        svc = plugin.service(page.post_message)
        with mock.patch.object(svc, "submit") as submit:
            page.on_message({"type": "hello", "id": 1})
            page.on_message({"type": "hello", "id": 2, "retry": True})
            page.on_message({"type": "hello", "id": 3, "retry": "yes"})
        self.assertEqual([c.args[1:3] for c in submit.call_args_list],
                         [("connect", {"retry": False}), ("connect", {"retry": True}), ("connect", {"retry": False})])

    def test_certificate_state_matches_the_one_in_use(self):
        """A saved pair that does not load is not used (connection.tls_from falls back to the bundled one), so the
        page must not call it "saved"."""
        folder = plugin.cert_dir()
        os.makedirs(folder, exist_ok=True)
        for path in certs.paths(folder):
            with open(path, "w") as f:
                f.write("not a pem")
        self.assertEqual(plugin.certificate_state(), {"found": True, "source": "bundled"})

    def test_hello_without_kobra_preset(self):
        preset = orca.host.preset_bundle().current_printer_preset()
        old = type(preset).name, type(preset).config_value
        type(preset).name = "Bambu Lab X1C"
        type(preset).config_value = lambda self, key: {"printer_model": "Bambu Lab X1 Carbon"}.get(key)
        try:
            page = self.page()
            page.on_message({"type": "hello", "id": 2})   # no Kobra X preset: the network search finds none
            reply = wait(lambda: next((m for m in page.posted if m.get("id") == 2), None), 15)
            self.assertTrue(reply["no_target"])
            self.assertIn("No Anycubic printer answered the network search", reply["error"])
            plugin.get_store().update({"host": "http://127.0.0.1:1234"})
            self.assertEqual(plugin._target().host, "127.0.0.1")   # the host setting overrides the preset
        finally:
            type(preset).name, type(preset).config_value = old

    def test_commands_and_settings(self):
        page = self.page()
        page.on_message({"type": "hello", "id": 1})
        wait(lambda: any(m.get("id") == 1 for m in page.posted))
        page.on_message({"type": "cmd", "id": 3, "cmd": "set_fan", "args": {"pct": 40},
                         "gen": plugin._service.generation})
        wait(lambda: self.sent("fan", "setSpeed"))
        page.on_message({"type": "save_settings", "id": 4, "settings": {"printer_name": "Lab KX", "bogus": 1}})
        self.assertTrue(page.posted[-1]["result"]["saved"])
        self.assertEqual(plugin.get_store().effective()["printer_name"], "Lab KX")
        page.on_message({"type": "save_settings", "id": 5, "settings": {"printer_name": "Other", "spoolman_url": "ftp://x"}})
        self.assertIn("spoolman_url", page.posted[-1]["error"])   # not "saved": nothing was stored
        self.assertEqual(plugin.get_store().effective()["printer_name"], "Lab KX")
        page.on_message({"type": "ui_language", "value": "pt-BR"})
        self.assertEqual(plugin.get_store().effective()["ui_language"], "pt-BR")
        self.assertIn('"pref": "pt-BR"', page.get_ui())

    def test_saving_a_camera_stream_asks_about_its_host(self):
        page = self.page()
        url = "https://camera-proxy.example/webcam/?action=stream"
        with mock.patch.object(plugin.sys, "audit") as audit:
            page.on_message({"type": "save_settings", "id": 9, "settings": {"camera_url": url}})
        self.assertTrue(page.posted[-1]["result"]["saved"])
        self.assertEqual(plugin.get_store().effective()["camera_url"], url)
        self.assertEqual(plugin._target().camera_url, url)
        audit.assert_any_call("urllib.Request", "https://camera-proxy.example", None, {}, "GET")
        with mock.patch.object(plugin.sys, "audit") as audit:   # unchanged: not asked again
            page.on_message({"type": "save_settings", "id": 10, "settings": {"camera_url": url}})
        self.assertNotIn(mock.call("urllib.Request", "https://camera-proxy.example", None, {}, "GET"),
                         audit.call_args_list)
        page.on_message({"type": "save_settings", "id": 11, "settings": {"camera_url": "file:///etc/passwd"}})
        self.assertIn("camera_url", page.posted[-1]["error"])
        self.assertEqual(plugin.get_store().effective()["camera_url"], url)

    def test_time_lapse_commands(self):
        """The page lists the videos and deletes one by name: {type: cmd, cmd: videos | video_delete, args, gen}."""
        name = "benchy-20261116215053_8.mp4"
        video = {"createTime": 1794838471, "duration": 6, "fileKey": "f" * 32, "fileSize": 109048, "file_image": "b_6.jpg",
                 "filename": name, "main_file_name": "benchy"}
        self.fake.reply("file", "listVideo", {"records": [video]})
        self.fake.reply("file", "deleteVideo", None, state="success")
        page = self.page()
        page.on_message({"type": "hello", "id": 1})
        wait(lambda: any(m.get("id") == 1 for m in page.posted))
        gen = plugin._service.generation

        def answer(rid, cmd, args, gen=gen):
            page.on_message({"type": "cmd", "id": rid, "cmd": cmd, "args": args, "gen": gen})
            return wait(lambda: next((m for m in page.posted if m.get("type") == "reply" and m.get("id") == rid), None))
        self.assertEqual(answer(2, "videos", {}), {"type": "reply", "id": 2, "result": {"videos": [
            {"filename": name, "name": "benchy", "created": 1794838471, "duration": 6, "size": 109048, "empty": False}]}})
        self.assertEqual(answer(3, "video_delete", {"name": name}), {"type": "reply", "id": 3, "result": {"deleted": name}})
        self.assertEqual([m["data"] for m in self.sent("file", "deleteVideo")], [{"path": "/", "filename": name}])
        self.assertEqual(set(answer(4, "video_delete", {"name": "../benchy.mp4"})), {"type", "id", "error"})
        # a delete asked for the printer that was selected before is dropped
        self.assertIn("selected printer changed", answer(5, "video_delete", {"name": name}, gen + 1)["error"])
        self.assertEqual(len(self.sent("file", "deleteVideo")), 1)


class Requirements(Base):
    """Settings > Requirements: checked lazily after the page opens, cached, Check again, printer agent detection."""

    def setUp(self):
        super().setUp()
        self.runs = []
        for name, fn in (("check_ffmpeg", lambda s: self.runs.append(s) or service.requirements.item("ffmpeg", "missing")),
                         ("check_anycubic_slicer", lambda: service.requirements.item("anycubic_slicer", "missing"))):
            p = mock.patch.object(service.requirements, name, side_effect=fn)
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(setattr, plugin, "_agent_seen", False)
        plugin._agent_seen = False   # Base made a KobraAgent; these tests start from "not detected"

    def page(self):
        page = plugin.KobraControlPage()
        page.posted = []
        return page

    def done(self, page, n=1):
        return wait(lambda: [m for m in page.posted if m.get("type") == "requirements" and not m["checking"]][n - 1:])[-1]

    def test_hello_checks_once_then_check_again_checks_again(self):
        page = self.page()
        page.on_message({"type": "hello", "id": 1})
        msg = self.done(page)
        self.assertEqual({i["id"]: i["state"] for i in msg["items"]},
                         {"ffmpeg": "missing", "anycubic_slicer": "missing", "printer_agents": "missing", "spoolman": "missing",
                          "certificate": "ok", "spooler": "missing"})
        page.on_message({"type": "hello", "id": 2})                 # cached
        self.assertEqual(self.runs, [""])
        page.on_message({"type": "check_requirements"})
        wait(lambda: len(self.runs) == 2)
        page.on_message({"type": "save_settings", "id": 3, "settings": {"printer_name": "Bench"}})   # any save checks again
        wait(lambda: len(self.runs) == 3)
        page.on_message({"type": "save_settings", "id": 4, "settings": {"ffmpeg_path": "/opt/ffmpeg"}})
        wait(lambda: len(self.runs) == 4)
        self.assertEqual(self.runs, ["", "", "", "/opt/ffmpeg"])

    def test_agent_detected_when_orca_made_one(self):
        plugin.KobraAgent()
        page = self.page()
        page.on_message({"type": "check_requirements"})
        items = {i["id"]: i["state"] for i in self.done(page)["items"]}
        self.assertEqual(items["printer_agents"], "ok")

    def test_agent_detected_from_the_selected_printer(self):
        for selected, want in (({"agent": "kobracontrol", "connection": "lan"}, True),
                               (type("Sel", (), {"agent": "kobracontrol"})(), True),
                               ({"agent": "moonraker"}, False), (None, False)):
            plugin._agent_seen = False
            with mock.patch.object(orca.host, "selected_printer", create=True, return_value=selected):
                self.assertEqual(plugin.note_agent(), want, selected)
        plugin._agent_seen = False
        with mock.patch.object(orca.host, "selected_printer", create=True, side_effect=RuntimeError("not on this host")):
            self.assertFalse(plugin.note_agent())
        self.assertFalse(hasattr(orca.host, "selected_printer"))   # a host without the call: "not detected"
        self.assertFalse(plugin.note_agent())

    def test_nothing_checked_at_registration(self):
        plugin._storage_dir, plugin._store = tempfile.mkdtemp(), None
        plugin.KobraControl().register_capabilities()
        plugin.KobraControlPage(), plugin.KobraAgent(), plugin.CheckConnection()   # nor on capability construction
        plugin.service()   # nor when the service starts: only a page asking checks
        time.sleep(0.2)
        self.assertEqual(self.runs, [])


class Language(Base):
    """The plugin's own texts (Print dialog progress, errors, script results) follow Settings, then OrcaSlicer."""

    def host_language(self, code):   # ORG-001: OrcaSlicer 2.5 says its language in app_info()
        self.addCleanup(orca.app_facts.update, dict(orca.app_facts))
        orca.app_facts["language"] = code

    def test_follows_orcaslicer_then_the_settings_choice(self):
        self.host_language("de_DE")
        plugin.sync_language()
        self.assertEqual(i18n.language(), "de")
        self.assertEqual(plugin.tr("Print started"), i18n.CATALOGUES["de"]["Print started"])
        self.host_language("zh_TW")
        plugin.sync_language()
        self.assertEqual(i18n.language(), "zh-CN")
        self.host_language("pl_PL")
        plugin.sync_language()
        self.assertEqual(i18n.language(), "pl")
        self.assertEqual(plugin.tr("Print started"), i18n.CATALOGUES["pl"]["Print started"])
        self.host_language("ru_RU")
        plugin.sync_language()
        self.assertEqual(i18n.language(), "ru")
        self.assertEqual(plugin.tr("Print started"), i18n.CATALOGUES["ru"]["Print started"])
        plugin.get_store().update({"ui_language": "es"})
        self.addCleanup(plugin.get_store().update, {"ui_language": "auto"})
        plugin.sync_language()
        self.assertEqual(i18n.language(), "es")

    def test_back_to_auto_leaves_the_choice_also_when_orcaslicer_is_not_asked(self):
        """Review r2 (Gemini): Settings back to "auto" from the Device tab (OrcaSlicer's language not read there) kept
        the plugin's texts in the language just turned off."""
        self.enterContext(mock.patch.object(plugin, "_host_lang", None))   # the tab never opened: never read
        plugin.get_store().update({"ui_language": "de"})
        self.addCleanup(plugin.get_store().update, {"ui_language": "auto"})
        plugin.sync_language(False)
        self.assertEqual(i18n.language(), "de")
        plugin.get_store().update({"ui_language": "auto"})
        plugin.sync_language(False)
        self.assertEqual(i18n.language(), "en")

    def test_unknown_language_reads_english(self):
        self.host_language("ja_JP")
        plugin.sync_language()
        self.assertEqual(i18n.language(), "en")
        self.assertEqual(plugin.tr("Print started"), "Print started")

    def test_agent_texts_in_the_host_language(self):
        self.host_language("es_ES")
        self.connect()   # connect_printer reads the language: OrcaSlicer runs the agent before any page
        self.assertEqual(i18n.language(), "es")
        self.assertEqual(self.agent.get_agent_info().description,
                         i18n.CATALOGUES["es"]["Anycubic Kobra X, Kobra 3 and Kobra S1 printers over the LAN (MQTT), by kobracontrol"])


class OneSession(Base):
    def test_agent_page_and_script_share_one_mqtt_session(self):
        self.connect()
        page = plugin.KobraControlPage()
        page.posted = []
        page.on_message({"type": "hello", "id": 1})
        wait(lambda: any(m.get("id") == 1 and "result" in m for m in page.posted))
        self.assertEqual(plugin.CheckConnection().execute().status, "success")
        params = pa.PrintParams(project_name="verify_job", filename=make_3mf(self.tmp))
        self.assertEqual(self.agent.start_send_gcode_to_sdcard(params, None, None, None), 0)
        self.assertEqual(len(self.fake.client_ids), 1)
        self.assertEqual(len(self.fake.ctrl_calls), 1)
        self.assertEqual(len(plugin._service.connections), 1)


class Scripts(Base):
    def test_check_connection(self):
        result = plugin.CheckConnection().execute()
        self.assertEqual(result.status, "success")
        self.assertIn("KX at 127.0.0.1", result.message)

    def test_find_certificate_reports_nothing_found(self):
        empty = tempfile.mkdtemp()
        old = certs.default_locations
        certs.default_locations = lambda: [empty]
        try:
            result = plugin.FindCertificate().execute()
        finally:
            certs.default_locations = old
        self.assertEqual(result.status, "skipped")


class GcodeChecks(Base):
    """Read-only G-code checks: an OrcaSlicer notification and a pointer to it in the Print dialog's last line,
    never a refusal, and the file goes to the printer as it is."""

    def gcode_3mf(self, name):
        with open(os.path.join(ROOT, "tests", "fixtures", "gcode", name), "rb") as f:
            gcode = f.read()
        path = os.path.join(self.tmp, "job.gcode.3mf")
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("Metadata/plate_1.gcode", gcode)
        return path, gcode

    def setUp(self):
        super().setUp()
        orca.notifications.clear()

    def test_print_warns_without_config_block_and_sends_the_file_unchanged(self):
        self.connect()
        stages = []
        path, gcode = self.gcode_3mf("no_config_block.gcode")
        params = pa.PrintParams(project_name="cube", filename=path, plate_index=1, ams_mapping="[0]",
                                ams_mapping_info=json.dumps([{"ams": 0, "sourceColor": "#FF0000", "filamentType": "PLA"}]))
        self.assertEqual(self.agent.start_local_print(params, lambda *a: stages.append(a), lambda: False), 0)
        self.assertEqual(self.fake.uploads[0]["data"], gcode)
        self.assertEqual(stages[-1][:2], (plugin.STAGE_FINISHED, 100))
        self.assertEqual(stages[-1][2], "Print started G-code warning: see the notification.")
        wait(lambda: orca.notifications)
        self.assertEqual(len(orca.notifications), 1)
        self.assertIn("Skip G-code config block", orca.notifications[0])

    def test_good_file_prints_without_warning(self):
        self.connect()
        stages = []
        path, _ = self.gcode_3mf("good.gcode")
        params = pa.PrintParams(project_name="cube", filename=path, plate_index=1, ams_mapping="[0]",
                                ams_mapping_info=json.dumps([{"ams": 0, "sourceColor": "#FF0000", "filamentType": "PLA"}]))
        self.assertEqual(self.agent.start_local_print(params, lambda *a: stages.append(a), lambda: False), 0)
        self.assertEqual(stages[-1][2], "Print started")
        time.sleep(0.1)
        self.assertEqual(orca.notifications, [])

    def test_send_warns_without_thumbnail(self):
        self.connect()
        stages = []
        path, gcode = self.gcode_3mf("no_thumbnail.gcode")
        params = pa.PrintParams(project_name="cube", filename=path, plate_index=1)
        self.assertEqual(self.agent.start_send_gcode_to_sdcard(params, lambda *a: stages.append(a), lambda: False, None), 0)
        self.assertEqual(self.fake.uploads[0]["data"], gcode)
        self.assertEqual(stages[-1][2], "File uploaded G-code warning: see the notification.")
        self.assertIn("G-code thumbnails", wait(lambda: orca.notifications)[0])

    def bundle(self, name="Anycubic Kobra X 0.4 nozzle", **values):
        preset = types.SimpleNamespace(name=name, config_value=lambda k: {
            "printer_model": "Anycubic Kobra X", "print_host": "http://127.0.0.1:18910", **values}.get(k))
        return types.SimpleNamespace(current_printer_preset=lambda: preset, full_config_value=lambda k: None)

    def test_connection_check_names_the_preset_setting(self):
        bundle = self.bundle(gcode_skip_config_block="1", thumbnails="300x300/JPG")
        with mock.patch.object(orca.host, "preset_bundle", lambda: bundle):
            result = plugin.CheckConnection().execute()
        self.assertEqual(result.status, "success")
        self.assertIn("KX at 127.0.0.1", result.message)
        self.assertIn("Skip G-code config block is on in this printer preset", result.message)
        self.assertIn("(G-code thumbnails: 300x300/JPG)", result.message)

    def test_connection_check_quiet_for_a_good_preset_or_another_printer(self):
        for bundle in (self.bundle(gcode_skip_config_block="0", thumbnails="32x32/PNG, 300x300/PNG"),
                       self.bundle("Other printer", printer_model="Other", gcode_skip_config_block="1")):
            with mock.patch.object(orca.host, "preset_bundle", lambda: bundle):
                self.assertEqual(plugin.preset_gcode_warnings(), [])

    def test_preset_read_goes_through_the_ui_thread(self):
        """The script's worker never reads the preset: queue_on_main runs the read on the UI thread; without a queue
        or an answer in time the check is skipped and the preset left alone."""
        readers = []
        bundle = self.bundle(gcode_skip_config_block="1", thumbnails="300x300/PNG")

        def read():
            readers.append(threading.current_thread().name)
            return bundle

        def queue(task):   # OrcaSlicer runs it later on the UI thread
            threading.Thread(target=task, name="ui").start()
        self.enterContext(mock.patch.object(orca.host, "preset_bundle", read))
        plugin._queue_on_main = queue
        found = run_off_main(plugin.preset_gcode_warnings)
        self.assertEqual(len(found), 1)
        self.assertIn("Skip G-code config block", found[0])
        self.assertEqual(readers, ["ui"])

        plugin._queue_on_main = None
        self.assertEqual(run_off_main(plugin.preset_gcode_warnings), [])
        late = []
        plugin._queue_on_main = late.append   # a UI thread that does not answer in time
        with mock.patch.object(plugin, "UI_WAIT", 0.05):
            self.assertEqual(run_off_main(plugin.preset_gcode_warnings), [])
        late[0]()   # it gets to it after the worker gave up: no read
        self.assertEqual(readers, ["ui"])

    def test_cancel_after_the_check_sends_nothing(self):
        self.connect()
        path, _ = self.gcode_3mf("good.gcode")
        params = pa.PrintParams(project_name="cube", filename=path, plate_index=1)
        calls = []
        self.assertEqual(self.agent.start_send_gcode_to_sdcard(params, None, lambda: calls.append(1) or True, None),
                         plugin.ERR_CANCELED)
        self.assertEqual(self.fake.uploads, [])




class PushingNoop(Base):
    def test_pushing_start_and_stop_succeed(self):   # M7
        self.connect()
        for name in ("start", "stop"):
            self.assertEqual(self.agent.send_message_to_printer("127.0.0.1", json.dumps({"pushing": {"command": name}}),
                                                                0, 0), 0)


class UnloadCycles(Base):
    """M5: disable/enable never leaks a service or its threads; one capability unloading leaves the other's."""

    def test_cycles_return_to_baseline(self):
        self.close_service()
        plugin._service_options = {"tls": lambda: None, "http_port": self.fake.http_port,
                                   "mqtt_port": self.fake.mqtt_port, "camera_factory": FakeCamera}
        self.addCleanup(setattr, plugin, "_service_options", {})
        time.sleep(0.5)
        baseline = threading.active_count()
        for _ in range(3):
            page, agent = plugin.KobraControlPage(), plugin.KobraAgent()
            page.posted = []
            page.on_load()
            agent.on_load()
            agent.connect_printer(pa.PrinterConnectionParams(dev_id="127.0.0.1", host=self.fake.host))
            wait(lambda: plugin._service.connections[self.fake.host].connected)
            page.on_unload()
            self.assertIsNotNone(plugin._service)   # the agent still uses it
            self.assertTrue(plugin._service.connections[self.fake.host].connected)
            agent.disconnect_printer()
            agent.on_unload()
            self.assertIsNone(plugin._service)
            time.sleep(0.3)
            self.assertIsNone(plugin._service)   # the release thread did not create a new one
        wait(lambda: threading.active_count() <= baseline + 1, 10)

    def test_a_late_links_read_starts_no_service(self):
        """The agent's links thread let go only after unload called the lazy plugin.service(): a new service, with
        its threads, that nothing closed (this class's rare failure)."""
        self.close_service()
        plugin._service_options = {"tls": lambda: None, "http_port": self.fake.http_port,
                                   "mqtt_port": self.fake.mqtt_port, "camera_factory": FakeCamera}
        self.addCleanup(setattr, plugin, "_service_options", {})
        self.addCleanup(self.close_service)
        page, agent = plugin.KobraControlPage(), plugin.KobraAgent()
        page.posted = []
        go, read = threading.Event(), agent._load_links
        agent._load_links = lambda *a: (go.wait(10), read(*a))
        page.on_load()
        agent.on_load()
        agent.connect_printer(pa.PrinterConnectionParams(dev_id="127.0.0.1", host=self.fake.host))
        wait(lambda: plugin._service.connections[self.fake.host].connected)
        held = [t for t in threading.enumerate() if t.name == "kobracontrol-links"]
        page.on_unload()
        agent.disconnect_printer()
        agent.on_unload()
        go.set()
        for t in held:
            t.join(10)
        self.assertTrue(held)
        self.assertIsNone(plugin._service)


def run_off_main(fn):
    box = {}
    t = threading.Thread(target=lambda: box.setdefault("value", fn()), name="orca-job")
    t.start()
    t.join(30)
    return box.get("value")


class Guarded(Base):
    """C1-C3 under tests/audit_guard.py: OrcaSlicer's permission model for plugin threads."""

    def setUp(self):
        super().setUp()
        orca.permissions.clear()
        self.slicer = tempfile.mkdtemp(prefix="anycubic-")
        self.old_locations = plugin.certs.default_locations
        plugin.certs.default_locations = lambda: [self.slicer]
        self.addCleanup(setattr, plugin.certs, "default_locations", self.old_locations)
        plugin.KobraControl().register_capabilities()
        self.perms = orca.permissions[-1]
        # the preset's printer is no longer declared at load: model the Yes OrcaSlicer saved for it on the UI thread
        audit_guard.enable({**self.perms, "network_socket": ["127.0.0.1"]}, self.tmp)
        self.addCleanup(audit_guard.disable)

    def ungranted_dir(self, prefix):
        """A folder no grant covers on any OS. Not under the system temp folder: on Windows OrcaSlicer's job
        folder is that temp folder itself (plugin.slicer_temp_root), so the plugin is granted all of it."""
        folder = tempfile.mkdtemp(prefix=prefix, dir=ROOT)
        self.addCleanup(shutil.rmtree, folder, True)
        root = os.path.realpath(plugin.slicer_temp_root())
        self.assertFalse(os.path.realpath(folder).startswith(root.rstrip(os.sep) + os.sep))
        return folder

    def job_dir(self):
        root = plugin.slicer_temp_root()
        os.makedirs(root, exist_ok=True)
        folder = tempfile.mkdtemp(prefix="kobracontrol-test-", dir=root)   # unique: overlapping runs never share it
        self.addCleanup(shutil.rmtree, folder, True)
        return folder

    def test_slicer_temp_root(self):
        if os.name != "nt":
            self.assertEqual(plugin.slicer_temp_root(), os.path.join(tempfile.gettempdir(), "orcaslicer_%d" % os.getuid()))
        self.assertIn(os.path.realpath(plugin.slicer_temp_root()) + "/*", self.perms["fs_read"])

    def test_print_from_orca_temp_dir(self):   # C1 + C2
        self.connect()   # waits until the printer is known to be idle (state, not time)
        params = pa.PrintParams(project_name="cube", filename=make_3mf(self.job_dir()), ams_mapping="[0]")
        stages = []
        code = run_off_main(lambda: self.agent.start_local_print(params, lambda *a: stages.append(a), lambda: False))
        self.assertEqual((code, audit_guard.denials()), (0, []), stages[-1:])
        self.assertEqual(self.fake.uploads[0]["data"], test_service.GCODE)
        self.assertEqual(len(self.sent("print", "start")), 1)

    def test_connect_waits_for_the_printer_state(self):
        """The helper every print test relies on: it returns only once the printer reported idle."""
        self.fake.replies[("info", "query")]["data"]["project"] = None
        delay = threading.Event()
        real = self.fake.replies[("info", "query")]

        def slow(msg):   # the first info answer comes late, as on a loaded machine
            delay.wait(1.0)
            return real
        self.fake.replies[("info", "query")] = slow
        self.connect()
        self.assertEqual(plugin._service.view_for(self.fake.host)["state"], "idle")

    def test_send_from_orca_temp_dir(self):
        self.connect()
        params = pa.PrintParams(project_name="cube", filename=make_3mf(self.job_dir()))
        self.assertEqual(run_off_main(lambda: self.agent.start_send_gcode_to_sdcard(params, None, lambda: False, None)), 0)
        self.assertEqual(audit_guard.denials(), [])

    def test_denied_read_is_reported_plainly(self):   # C1: never "not a zip"
        self.connect()
        stages = []
        params = pa.PrintParams(project_name="cube", filename=make_3mf(self.ungranted_dir("job-")), ams_mapping="[0]")
        code = run_off_main(lambda: self.agent.start_local_print(params, lambda *a: stages.append(a), lambda: False))
        self.assertNotEqual(code, 0)
        self.assertIn("did not let kobracontrol read the sliced file", stages[-1][2])
        self.assertIn("Plugins > Permissions", stages[-1][2])
        self.assertEqual(self.fake.uploads, [])

    def write_slicer(self):
        tls = make_tls_files(tempfile.mkdtemp(prefix="pems-"))
        with open(os.path.join(self.slicer, "libcloud_mqtt.dylib"), "wb") as f:
            for part in (tls.server_cert, tls.client_key, tls.client_cert):
                with open(part, "rb") as src:
                    f.write(os.urandom(300) + src.read())

    def grant_slicer(self):
        """What the user's Yes in OrcaSlicer's prompt amounts to: a read grant for the slicer's folder."""
        audit_guard.enable({**self.perms, "fs_read": self.perms["fs_read"] + [os.path.realpath(self.slicer) + "/*"]},
                           self.tmp)

    @unittest.skipUnless(shutil.which("openssl"), "openssl CLI needed")
    def test_find_certificate_page_command(self):   # C3
        self.slicer = self.ungranted_dir("anycubic-")   # on Windows the system temp folder is granted (job folder)
        self.write_slicer()
        published = []
        plugin._service.publish = published.append
        plugin._service.submit("f", "find_certificate", {})   # nothing granted at load: refused, and says so
        reply = wait(lambda: next((m for m in published if m.get("id") == "f"), None), 20)
        self.assertIn("OrcaSlicer did not let kobracontrol read", reply.get("error", ""))
        self.grant_slicer()
        plugin._service.submit("f2", "find_certificate", {})
        reply = wait(lambda: next((m for m in published if m.get("id") == "f2"), None), 20)
        self.assertTrue(reply.get("result", {}).get("found"), reply)
        self.assertEqual(audit_guard.denials(), [])

    @unittest.skipUnless(shutil.which("openssl"), "openssl CLI needed")
    def test_find_certificate_script(self):   # C3
        self.write_slicer()
        self.grant_slicer()
        result = run_off_main(lambda: plugin.FindCertificate().execute())
        self.assertEqual(result.status, "success", result.message)
        self.assertEqual(audit_guard.denials(), [])

    def test_find_certificate_ungranted_path(self):   # C3
        outside = self.ungranted_dir("elsewhere-")
        published = []
        plugin._service.publish = published.append
        plugin._service.submit("g", "find_certificate", {"path": outside})
        reply = wait(lambda: next((m for m in published if m.get("id") == "g"), None), 20)
        self.assertIn(outside, reply["error"])
        self.assertIn("Plugins > Permissions", reply["error"])

    def test_connect_to_granted_host(self):
        page = plugin.KobraControlPage()
        page.posted = []
        run_off_main(lambda: page.on_message({"type": "hello", "id": 1}))
        reply = wait(lambda: next((m for m in page.posted if m.get("id") == 1), None))
        self.assertIn("result", reply)
        self.assertEqual(audit_guard.denials(), [])


def free_port():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class AddOns(Base):
    """Settings switch the upload bridge on and off; it is off by default."""

    def setUp(self):
        super().setUp()
        self.addCleanup(plugin.stop_bridge)
        self.page = plugin.KobraControlPage()
        self.page.posted = []

    def config(self):
        return [m for m in self.page.posted if m.get("type") == "config"][-1]

    def save(self, **values):
        self.page.on_message({"type": "save_settings", "id": 5, "settings": values})
        return self.config()

    def test_off_by_default(self):
        self.page.on_load()
        self.addCleanup(self.page.on_unload)
        self.assertIsNone(plugin._bridge)
        self.page.on_message({"type": "hello", "id": 1})
        state = self.config()["bridge"]
        self.assertEqual((state["enabled"], state["running"], state["host"], state["key"]), (False, False, "127.0.0.1", ""))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, plugin.bridge.KEY_FILE)))   # no key made while off

    def test_bridge_switch_starts_and_stops_the_server(self):
        port = free_port()
        state = self.save(bridge_enabled=True, bridge_port=port)["bridge"]
        self.assertEqual((state["running"], state["port"], state["error"]), (True, port, ""))
        self.assertEqual(plugin._bridge.server.server_address, ("127.0.0.1", port))
        key_file = os.path.join(self.tmp, plugin.bridge.KEY_FILE)
        if os.name == "posix":
            self.assertEqual(os.stat(key_file).st_mode & 0o777, 0o600)
        self.assertNotIn(state["key"], json.dumps(plugin.get_store().raw()))   # not in settings.json
        running = plugin._bridge
        self.assertFalse(self.save(bridge_enabled=False)["bridge"]["running"])
        wait(lambda: running.server is None)

    def test_new_key_replaces_the_old_one(self):
        self.page.on_message({"type": "hello", "id": 1})
        old = self.config()["bridge"]["key"]
        self.page.on_message({"type": "bridge_new_key", "id": 6})
        self.assertNotEqual(self.config()["bridge"]["key"], old)
        self.assertEqual(plugin.bridge_key(), self.config()["bridge"]["key"])

    def test_port_in_use_is_reported(self):
        import socket
        with socket.socket() as busy:
            busy.bind(("127.0.0.1", 0))
            busy.listen()
            state = self.save(bridge_enabled=True, bridge_port=busy.getsockname()[1])["bridge"]
        self.assertFalse(state["running"])
        self.assertIn("could not be opened", state["error"])

    def test_quick_restart_binds_again_from_a_worker(self):
        """Off and on while the old bridge still holds the port: the UI thread never waits; a worker binds once the
        old one has let go and the page gets a new config."""
        port = free_port()
        self.save(bridge_enabled=True, bridge_port=port)
        old = plugin._bridge
        release = threading.Event()
        real_stop = old.stop
        old.stop = lambda: (release.wait(5), real_stop())   # an upload in progress keeps the port a little longer
        self.save(bridge_enabled=False)
        started = time.monotonic()
        state = self.save(bridge_enabled=True, bridge_port=port)["bridge"]
        self.assertLess(time.monotonic() - started, 0.5)   # the UI thread did not join the stopping thread
        self.assertFalse(state["running"])
        self.assertIn("waiting for the previous bridge", state["error"])
        posted = len(self.page.posted)
        release.set()
        # other threads (the Requirements check a save starts) post too: wait for the worker's own config, the one
        # that says the bridge runs, rather than for any new message
        wait(lambda: plugin._bridge is not None, 20)
        running = wait(lambda: next((m for m in self.page.posted[posted:] if m.get("type") == "config"
                                     and m["bridge"]["running"]), None), 20)
        self.assertEqual(running["bridge"]["error"], "")

    def test_turned_off_while_the_worker_binds_leaves_no_bridge(self):
        """Neon review #19: the retry worker checked "no bridge, still wanted" and then bound, unlocked, while the UI
        thread could turn the bridge off in between: it saw no bridge to stop, and the worker's bridge kept running
        with Settings off. Starting, stopping and the worker's bind are one step each now."""
        port = free_port()
        stopping = threading.Thread(target=lambda: None)
        stopping.port = port
        stopping.start()
        binding, release, made = threading.Event(), threading.Event(), []
        real_make = plugin._make_bridge

        def slow_make(p, folder):
            binding.set()
            release.wait(5)
            made.append(real_make(p, folder))
            return made[-1]
        plugin.get_store().update({"bridge_enabled": True, "bridge_port": port})
        with mock.patch.object(plugin, "_make_bridge", slow_make):
            worker = threading.Thread(target=plugin._retry_bridge, args=(stopping, port, self.tmp, None))
            worker.start()
            self.assertTrue(binding.wait(5))
            plugin.get_store().update({"bridge_enabled": False})
            off = threading.Thread(target=plugin.sync_bridge)
            off.start()
            off.join(0.3)
            release.set()
            worker.join(5)
            off.join(5)
        self.assertIsNone(plugin._bridge)
        wait(lambda: made and made[0].server is None)

    def test_unload_stops_the_bridge(self):
        self.save(bridge_enabled=True, bridge_port=free_port())
        running = plugin._bridge
        self.page.on_load()
        self.page.on_unload()
        self.assertIsNone(plugin._bridge)
        wait(lambda: running.server is None)

    def test_load_asks_for_loopback_only_when_on(self):
        with mock.patch.object(plugin, "known_hosts", return_value=["192.168.1.5"]):
            orca.permissions.clear()
            plugin.KobraControl().register_capabilities()
            self.assertNotIn("http://127.0.0.1", orca.permissions[-1]["network"])
            plugin.get_store().update({"bridge_enabled": True})
            plugin.KobraControl().register_capabilities()
            self.assertIn("http://127.0.0.1", orca.permissions[-1]["network"])

    def test_upload_with_no_target_reads_presets_on_the_ui_thread(self):
        """The bridge's thread never reads presets itself: with no printer selected yet it has the UI thread do it
        (queue_on_main), as the Check script does."""
        readers, real = [], plugin.preset_hints

        def hints():
            readers.append(threading.current_thread().name)
            return real()

        def queue(task):
            threading.Thread(target=task, name="ui").start()
        self.enterContext(mock.patch.object(plugin, "preset_hints", hints))
        self.addCleanup(setattr, plugin, "_queue_on_main", plugin._queue_on_main)
        plugin._queue_on_main = queue
        self.fake.reply("file", "listLocal", {"records": []}, code=200)
        path = os.path.join(self.tmp, "up.part")
        with open(path, "wb") as f:
            f.write(b"G90\nM83\nG1 X1\n")
        plugin._service.target = None
        result = run_off_main(lambda: plugin._bridge_upload(path, "cube.gcode", 1, False))
        self.assertEqual(result, {"name": "cube.gcode"})
        self.assertTrue(readers)
        self.assertEqual(set(readers), {"ui"})
        self.assertEqual(self.fake.uploads[-1]["filename"], "cube.gcode")


class PrintPageSize(unittest.TestCase):
    def boot(self, html):
        return json.loads(re.search(r'id="kobra-boot">(.*?)</script>', html, re.S).group(1))["data"]

    def test_plate_image_left_out_when_page_too_big_for_webview2(self):
        big = {"job": {"name": "cube", "thumbnail": "A" * (1024 * 1024)}, "slots": []}
        with mock.patch.object(plugin, "log") as log:
            html = plugin.page_html("auto", "print", big)
        self.assertLessEqual(len(html.encode("utf-8")), plugin.WEBVIEW_PAGE_LIMIT)
        self.assertEqual(self.boot(html), {"job": {"name": "cube", "thumbnail": ""}, "slots": []})
        self.assertIn("plate image is left out", log.call_args[0][0])
        fits = {"job": {"name": "cube", "thumbnail": "A" * (200 * 1024)}, "slots": []}   # a plate image that fits stays
        self.assertEqual(self.boot(plugin.page_html("auto", "print", fits)), fits)
        small = {"job": {"name": "cube", "thumbnail": "QUJD"}, "slots": []}
        self.assertEqual(self.boot(plugin.page_html("auto", "print", small)), small)


class ServiceRawReports(unittest.TestCase):
    """Save diagnostics' "Add raw printer reports" over Anycubic Cloud (GitHub #235): the service's RawReports reach the
    CloudConnection it makes, and turning the option on later still adds the print options read once per session."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.api = FakeApi()
        self.api.printers = [dict(KOBRA_X)]
        self.api.answers[cloud.PRINT_OPTIONS_PATH] = option_list((20030, ["auto_leveling"]))
        self.api.answers[HOME] = home(HOLDER, ACE_PRO, has_multi_color_box=1)

        def no_fetch(host, port=18910):
            raise kobra.KobraError("no network in this test")
        self.svc = service.Service(lambda m: None, lambda m: None, cert_dir=self.dir, tls=lambda: None, http_port=1,
                                   mqtt_port=1, fetch=no_fetch, camera_factory=FakeCamera, relay_factory=FakeCamera,
                                   spoolman_factory=test_service.FakeSpoolman, search=lambda: [], **test_service.MORE_READERS)
        self.addCleanup(self.svc.close)
        self.svc.cloud = cloud.Account(os.path.join(self.dir, "cloud.json"), http=self.api, sleep=lambda s: None)
        self.svc.cloud.sign_in(ACCESS)
        self.svc.diag_dir = os.path.join(self.dir, "diag")
        os.mkdir(self.svc.diag_dir)

    def connect(self):
        with mock.patch.object(cloud.CloudConnection, "start"):   # polled by hand: no thread, no broker
            conn = self.svc.connection("cloud:52074")
        conn.state.set_model("20030", "")
        conn.printer = mock.Mock()
        return conn

    def raw(self):
        return [line.split(" ", 2)[1] for line in self.svc.raw_reports.lines()]

    def test_the_cloud_connection_records_into_the_service(self):
        plugin.set_raw_reports(self.svc, True)
        conn = self.connect()
        self.assertIs(conn.raw_reports, self.svc.raw_reports)
        conn._poll(initial=True)
        conn._report("multiColorBox/report", live(HOLDER, ACE_PRO))
        self.assertEqual([t for t in self.raw() if t != "info/report"],
                         ["printOptions/cloud", "multiColorBox/cloud", "multiColorBox/report"])
        text = self.svc.cmd_diagnostics()["text"]
        raw = text.split("Raw printer reports", 1)[1]
        for suffix in ("printOptions/cloud", "multiColorBox/cloud", "multiColorBox/report"):
            self.assertIn(suffix, raw)
        self.assertNotIn("(none yet", raw)

    def test_turning_it_on_later_replays_the_print_options_once(self):
        conn = self.connect()
        conn._poll_options()
        self.assertEqual(self.svc.raw_reports.lines(), [], "off by default")
        plugin.set_raw_reports(self.svc, True)
        self.assertEqual(self.raw(), ["printOptions/cloud"])
        self.assertIn('"machine_type":20030,"listed":true,"options":["auto_leveling"]', self.svc.raw_reports.lines()[0])
        plugin.set_raw_reports(self.svc, True)   # already on: nothing again
        self.assertEqual(self.raw(), ["printOptions/cloud"])
        plugin.set_raw_reports(self.svc, False)
        self.assertEqual(self.svc.raw_reports.lines(), [])
        plugin.set_raw_reports(self.svc, True)
        self.assertEqual(self.raw(), ["printOptions/cloud"])

    def test_a_failed_read_is_replayed_too_and_a_new_session_forgets_it(self):
        self.api.answers[cloud.PRINT_OPTIONS_PATH] = {"code": 0, "msg": "busy"}
        conn = self.connect()
        conn._poll_options()
        plugin.set_raw_reports(self.svc, True)
        self.assertIn('"error"', self.svc.raw_reports.lines()[0])
        conn._last_options_report = None   # what _open() does for a new session
        plugin.set_raw_reports(self.svc, False)
        plugin.set_raw_reports(self.svc, True)
        self.assertEqual(self.svc.raw_reports.lines(), [])


if __name__ == "__main__":
    unittest.main()
