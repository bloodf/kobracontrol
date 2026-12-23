"""Kobra Control in OrcaSlicer's Device tab (printer agents off: the tab loads the printer preset's host URL, the upload
bridge): the bridge serves the page at GET / and carries its messages (pagehost.py) into the tab's own handler, with
replies routed to the page that asked. Same-origin and loopback only, the API key OrcaSlicer adds to the page's fetch().
What needs OrcaSlicer's UI thread says it works in the Kobra Control tab. The last test loads the page in headless
Chrome through a real bridge. Fake orca host, FakeKobra on 127.0.0.1.
Run: python3 -m unittest tests/test_device_tab.py -v"""

import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import test_plugin  # noqa: E402  (installs the fake orca module first)
from test_service import wait  # noqa: E402
import plugin  # noqa: E402
import bridge  # noqa: E402
import pagehost  # noqa: E402

orca = test_plugin.orca
NODE = os.environ.get("NODE") or shutil.which("node")
SID = "0123456789abcdef0123456789abcdef"
TAB_ONLY = "This works in the Kobra Control tab."


class DeviceTab(test_plugin.Base):
    def setUp(self):
        super().setUp()
        self.addCleanup(plugin.stop_bridge)
        self.port = test_plugin.free_port()
        plugin.get_store().update({"bridge_enabled": True, "bridge_port": self.port, "host": self.fake.host})
        self.page = plugin.KobraControlPage()
        self.page.posted = []
        self.page.on_load()
        self.addCleanup(self.page.on_unload)
        self.key = plugin.bridge_key(create=False)
        self.assertTrue(plugin._bridge and self.key)

    def request(self, method, path, body=None, key=None, headers=None, host=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=40)
        origin = "http://127.0.0.1:%d" % self.port
        h = {"Host": host or "127.0.0.1:%d" % self.port, "Origin": origin, "Referer": origin + "/",
             "Sec-Fetch-Site": "same-origin", "X-Orca-Session": SID, "Content-Type": "application/json",
             "X-Api-Key": self.key if key is None else key}
        h.update(headers or {})
        conn.request(method, path, body=None if body is None else json.dumps(body), headers={k: v for k, v in h.items() if v is not None})
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, data, resp

    def send(self, message):
        self.assertEqual(self.request("POST", "/orca/message", message)[0], 204)

    def reply(self, msg_id, timeout=15):
        """The page's reply with this id, from its polls (other messages are kept in self.got)."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            status, data, _ = self.request("POST", "/orca/poll", {})
            self.assertEqual(status, 200)
            self.got.extend(json.loads(data)["messages"])
            found = [m for m in self.got if m.get("type") == "reply" and m.get("id") == msg_id]
            if found:
                return found[0]
        self.fail("no reply %r" % msg_id)

    got = None

    def run(self, result=None):
        self.got = []
        return super().run(result)

    def test_get_serves_the_page_with_a_strict_csp(self):
        status, data, resp = self.request("GET", "/", key="", headers={"Origin": None, "Referer": None, "Sec-Fetch-Site": "none"})
        self.assertEqual(status, 200)
        self.assertIn(b'id="kobra-boot"', data)
        self.assertNotIn(b"__BOOT__", data)
        self.assertNotIn(self.key.encode(), data)   # the page itself holds no key
        csp = resp.getheader("Content-Security-Policy")
        nonce = re.search(r"script-src 'nonce-([\w-]+)';", csp).group(1)
        self.assertEqual(csp, (pagehost.CSP % nonce).replace("connect-src 'self'", "connect-src 'self' " + " ".join(bridge.CLOUD_CAMERA_CONNECT), 1))
        self.assertIn(('<script nonce="%s" type="module"' % nonce).encode(), data)
        for part in ("default-src 'none'", "connect-src 'self'", "frame-ancestors 'none'"):
            self.assertIn(part, csp)

    def test_page_and_channel_are_never_cached(self):
        """GitHub #214: the page (one file, everything inline) and its channel are never kept by the web view, so a
        reload or an update always gets the plugin's current page."""
        _, _, page = self.request("GET", "/", key="", headers={"Origin": None, "Referer": None, "Sec-Fetch-Site": "none"})
        plugin._bridge.pages.channel.push({"type": "notice", "text": "x"})
        _, _, poll = self.request("POST", "/orca/poll", {})
        _, _, message = self.request("POST", "/orca/message", {"type": "lease"})
        for resp in (page, poll, message):
            self.assertEqual(resp.getheader("Cache-Control"), "no-store")
            self.assertIsNone(resp.getheader("ETag"))
            self.assertIsNone(resp.getheader("Last-Modified"))

    def test_a_message_whose_handler_fails_is_answered_as_failed(self):
        """ui-foundation 5.22.5 (pagehost): a message whose handler raised was answered 204, so the Device tab's page
        took it as delivered and waited for a reply that never came. Kobra's bridge now answers 500."""
        real = plugin.KobraControlPage.handle

        def handle(page, data, browser=False):
            if isinstance(data, dict) and data.get("type") == "boom":
                raise RuntimeError("a bug in the handler")
            return real(page, data, browser=browser)
        with mock.patch.object(plugin.KobraControlPage, "handle", handle):
            status, data, _ = self.request("POST", "/orca/message", {"type": "boom", "id": 7})
        self.assertEqual((status, json.loads(data)), (500, {"error": "failed"}))

    def test_a_device_tab_config_keeps_the_bridge_key_in_the_tab(self):
        """KBR-002: a config the Device tab asked for reaches the tab too, with the key the tab shows in Settings."""
        self.page.posted.clear()
        self.send({"type": "config", "id": 5})
        self.reply(5)
        self.assertEqual([m for m in self.got if m.get("type") == "config"][-1]["bridge"]["key"], "")   # never the page's
        configs = [m for m in self.page.posted if m.get("type") == "config"]
        self.assertTrue(configs)
        self.assertEqual(configs[-1]["bridge"]["key"], self.key)

    def test_hello_connects_and_the_reply_reaches_only_this_page(self):
        self.send({"type": "hello", "id": 1})
        reply = self.reply(1)
        self.assertEqual(reply["result"]["address"], "127.0.0.1")
        self.assertTrue(any(m.get("type") == "config" for m in self.got))
        self.assertFalse([m for m in self.page.posted if m.get("type") == "reply"])   # not the tab's
        wait(lambda: any(m.get("type") == "status" for m in self.page.posted))    # status is for both
        self.got.clear()
        self.page.on_message({"type": "cmd", "id": 1, "cmd": "noop_unknown"})       # the tab's own id 1
        wait(lambda: [m for m in self.page.posted if m.get("type") == "reply" and m.get("id") == 1])
        status, data, _ = self.request("POST", "/orca/poll", {})
        self.assertFalse([m for m in json.loads(data)["messages"] if m.get("type") == "reply"])

    def test_browser_hello_reads_no_preset_without_a_way_to_the_ui_thread(self):
        plugin._queue_on_main = None   # printer agents off
        with mock.patch.object(orca.host, "preset_bundle", side_effect=AssertionError("preset read off the UI thread")) as bundle, \
                mock.patch.object(orca.host, "selected_printer", side_effect=AssertionError("host call off the UI thread"), create=True):
            self.send({"type": "hello", "id": 2})
            self.assertEqual(self.reply(2)["result"]["address"], "127.0.0.1")   # Settings' address
            self.send({"type": "check_requirements"})
            self.send({"type": "save_settings", "id": 3, "settings": {"camera_enabled": False}})
            self.assertEqual(self.reply(3)["result"], {"saved": True})
        bundle.assert_not_called()

    def test_what_needs_orcaslicer_says_it_works_in_the_tab(self):
        plugin._queue_on_main = None
        old_key = self.key
        for n, message in enumerate([{"type": "sync_project"}, {"type": "allow_now", "what": "printer"},
                                     {"type": "allow_hosts", "hosts": ["192.0.2.10"]}, {"type": "bridge_new_key"},
                                     {"type": "save_settings", "settings": {"bridge_port": self.port + 1}},
                                     {"type": "save_settings", "settings": {"bridge_enabled": False}},
                                     {"type": "save_settings", "settings": {"ffmpeg_path": "/bin/sh"}},
                                     {"type": "save_settings", "settings": {"camera_url": "http://203.0.113.9/stream"}}], start=10):
            self.send({**message, "id": n})
            self.assertEqual(self.reply(n).get("error"), TAB_ONLY, message)
        self.assertEqual(plugin.bridge_key(create=False), old_key)
        self.assertEqual(plugin.get_store().effective()["bridge_port"], self.port)
        self.assertEqual(plugin.get_store().effective()["camera_url"], "")
        self.send({"type": "preset_matches", "id": 20})   # the slot cards just show no preset line
        self.assertEqual(self.reply(20).get("error"), TAB_ONLY)

    def test_the_device_tab_cannot_set_a_camera_stream_through_the_printer_list(self):
        plugin._queue_on_main = None
        shop = {"id": "a", "name": "KX", "host": "127.0.0.1", "cloud": ""}
        self.send({"type": "save_settings", "id": 40, "settings": {
            "printers": [dict(shop, camera_url="http://203.0.113.9/stream")], "active_printer": "a"}})
        self.assertEqual(self.reply(40)["result"], {"saved": True})   # the list is saved; its camera URL is not
        self.assertEqual(plugin.get_store().effective()["camera_url"], "")
        self.assertFalse(any(p.get("camera_url") for p in plugin.get_store().effective()["printers"]))
        mine = "http://127.0.0.1:8080/?action=stream"   # set in the tab: the Device tab may keep it on a printer
        plugin.get_store().update({"camera_url": mine})
        guard = plugin.settings.printer_guard(plugin.get_store().effective(), full=True)
        self.send({"type": "save_settings", "id": 41, "printer_guard": guard, "settings": {
            "printers": [dict(shop, camera_url=mine)], "active_printer": "a"}})
        self.assertEqual(self.reply(41)["result"], {"saved": True})
        self.assertEqual(plugin.get_store().effective()["camera_url"], mine)
        secret = "rtsp://admin:s3cret@127.0.0.1/live"   # the Device tab is shown the URL without its password
        plugin.get_store().update({"camera_url": secret})
        self.got.clear()
        self.send({"type": "hello", "id": 42})
        self.reply(42)
        config = [m for m in self.got if m.get("type") == "config"][-1]["settings"]
        self.assertEqual(config["camera_url"], "rtsp://[hidden]@127.0.0.1/live")
        self.assertNotIn("s3cret", json.dumps(config))
        guard = [m for m in self.got if m.get("type") == "config"][-1]["printers_guard"]
        self.send({"type": "save_settings", "id": 43, "printer_guard": guard, "settings": {   # and saving that list back keeps the real one
            "printers": [dict(shop, camera_url=config["camera_url"])], "active_printer": "a"}})
        self.assertEqual(self.reply(43).get("result"), {"saved": True}, self.reply(43))
        self.assertEqual(plugin.get_store().effective()["camera_url"], secret)

    def test_the_device_tab_never_gets_the_spoolman_password_and_saving_keeps_it(self):
        plugin._queue_on_main = None
        secret = "http://admin:s3cret@127.0.0.1:9"   # discard port: refused at once
        plugin.get_store().update({"spoolman_url": secret})
        self.got.clear()
        self.send({"type": "hello", "id": 50})
        self.reply(50)
        message = [m for m in self.got if m.get("type") == "config"][-1]
        self.assertEqual(message["settings"]["spoolman_url"], "http://[hidden]@127.0.0.1:9")
        self.assertEqual(message["located"]["spoolman_url"], "http://[hidden]@127.0.0.1:9")
        self.assertNotIn("s3cret", json.dumps(message))
        self.assertNotIn("s3cret", json.dumps(plugin.webaccess.outbound(message)))
        self.send({"type": "save_settings", "id": 51, "settings": {   # the URL as shown, with another change
            "spoolman_url": message["settings"]["spoolman_url"], "camera_enabled": False}})
        self.assertEqual(self.reply(51).get("result"), {"saved": True}, self.reply(51))
        self.assertEqual(plugin.get_store().effective()["spoolman_url"], secret)
        self.send({"type": "save_settings", "id": 52, "settings": {"spoolman_url": "http://[hidden]@127.0.0.1:10"}})
        self.assertTrue(self.reply(52).get("error"))   # an edited address must be typed with its password again
        self.assertEqual(plugin.get_store().effective()["spoolman_url"], secret)
        tab = plugin.KobraControlPage()._config_message()   # the tab's own Settings keep it, to edit
        self.assertEqual(tab["settings"]["spoolman_url"], secret)
        self.assertEqual(tab["located"]["spoolman_url"], "http://[hidden]@127.0.0.1:9")

    def test_with_printer_agents_on_reads_go_through_queue_on_main(self):
        queued = []
        plugin._queue_on_main = lambda task: (queued.append(1), task())
        self.send({"type": "preset_matches", "id": 30})
        self.assertIn("matches", self.reply(30)["result"])
        self.assertTrue(queued)
        self.send({"type": "allow_now", "id": 31, "what": "printer"})   # OrcaSlicer's permission dialogs: its tab only
        self.assertEqual(self.reply(31).get("error"), TAB_ONLY)

    def test_no_message_reaches_the_host_from_the_bridge(self):
        """Every kind the page sends, from the Device tab with printer agents off: no host call on a bridge thread."""
        plugin._queue_on_main = None
        calls = []

        def refuse(name):
            def call(*a, **k):
                if threading.current_thread() is not threading.main_thread():
                    calls.append(name)
                raise RuntimeError("host call")
            return call
        kinds = [{"type": "hello"}, {"type": "check_requirements"}, {"type": "lease", "camera": False}, {"type": "frame_ack"},
                 {"type": "video_ack"}, {"type": "cmd", "cmd": "status"}, {"type": "allow_hosts", "hosts": []},
                 {"type": "allow_now", "what": "printer"}, {"type": "bridge_new_key"}, {"type": "ui_language", "value": "de"},
                 {"type": "dashboard", "value": {}}, {"type": "preset_matches"}, {"type": "preset_pick", "slot": 0, "name": "x"},
                 {"type": "sync_project"}, {"type": "spoolman_refresh", "value": 30},
                 {"type": "save_settings", "settings": {"printer_name": "KX", "active_printer": ""}}]
        with mock.patch.object(orca.host, "preset_bundle", refuse("preset_bundle")), \
                mock.patch.object(orca.host, "selected_printer", refuse("selected_printer"), create=True), \
                mock.patch.object(orca.host, "app_language", refuse("app_language"), create=True), \
                mock.patch.object(orca.host, "app_info", refuse("app_info")), \
                mock.patch.object(orca.host.preset, "bundles", mock.Mock(list_ids=refuse("bundles.list_ids")), create=True):
            for n, message in enumerate(kinds, start=40):
                self.send({**message, "id": n})
            for n in range(40, 40 + len(kinds)):
                if kinds[n - 40]["type"] in ("lease", "frame_ack", "video_ack", "dashboard", "ui_language", "spoolman_refresh", "check_requirements"):
                    continue   # no reply
                self.reply(n)
            time.sleep(0.5)   # the worker threads the messages started
        self.assertEqual(calls, [])

    def test_foreign_pages_and_names_are_refused(self):
        for case in ({"host": "evil.example:%d" % self.port}, {"headers": {"Origin": "https://evil.example"}},
                     {"headers": {"Referer": "https://evil.example/"}}, {"headers": {"Sec-Fetch-Site": "cross-site"}}):
            for method, path in (("GET", "/"), ("POST", "/orca/message"), ("POST", "/orca/poll")):
                status, data, _ = self.request(method, path, {"type": "bridge_new_key", "id": 1}, **case)
                self.assertEqual(status, 403, (case, path))
                self.assertNotIn(b"kobra-boot", data)
        self.assertEqual(self.request("POST", "/orca/message", {"type": "lease"}, key="")[0], 401)
        self.assertEqual(self.request("POST", "/orca/message", {"type": "lease"}, key="wrong")[0], 403)
        self.assertEqual(self.request("GET", "/api/version", headers={"Origin": None, "Referer": None, "Sec-Fetch-Site": None})[0], 200)

    def test_upload_api_unchanged_for_web_pages(self):   # the OctoPrint API still refuses anything a browser sends
        status, _, _ = self.request("GET", "/api/version")   # same-origin headers, right key
        self.assertEqual(status, 403)

    def test_a_waiting_poll_does_not_hold_up_orcaslicer(self):
        done = []
        t = threading.Thread(target=lambda: done.append(self.request("POST", "/orca/poll", {})[0]), daemon=True)
        t.start()
        time.sleep(0.3)
        started = time.monotonic()
        status, _, _ = self.request("GET", "/api/version", headers={"Origin": None, "Referer": None, "Sec-Fetch-Site": None})
        self.assertEqual(status, 200)
        self.assertLess(time.monotonic() - started, 2)
        plugin._bridge.pages.channel.push({"type": "notice", "text": "x"})
        t.join(10)
        self.assertEqual(done, [200])

    def test_page_in_headless_chrome_through_the_bridge(self):
        """The built page from GET /, OrcaSlicer's own fetch() wrapper with the key: the dashboard connects to the
        printer, Sync to project says it works in the Kobra Control tab; without the key it says where it works."""
        if not NODE:
            self.fail("Node.js is needed for the page test: put node on PATH or set NODE")
        url = "http://127.0.0.1:%d/" % self.port
        proc = subprocess.run([NODE, os.path.join("tests", "page", "device.mjs"), url, self.key], capture_output=True,
                              text=True, timeout=180, cwd=os.path.join(ROOT, "ui"))
        self.assertEqual(proc.returncode, 0, proc.stdout[-3000:] + proc.stderr[-3000:])
        out = json.loads(proc.stdout.strip().splitlines()[-1])
        page = out["withKey"]
        self.assertEqual((page["orca"], page["link"], page["syncDisabled"], page["refused"]), ("object", "Connected", True, False))
        self.assertEqual(page["syncTitle"], "Works only in the Kobra Control tab.")
        self.assertIn("Device tab", page["note"])
        self.assertEqual(page["bridge"], {"key": "", "printerKeys": False})   # no key of any kind to see or copy
        self.assertEqual(page["rehello"], 1)   # GitHub #214: back from offline, the page says hello again
        self.assertEqual((page["violations"], page["errors"], page["rejections"]), ([], [], []))
        bare = out["withoutKey"]
        self.assertIn("only works in OrcaSlicer", bare["refused"])
        self.assertEqual((bare["violations"], bare["errors"]), ([], []))


if __name__ == "__main__":
    unittest.main()
