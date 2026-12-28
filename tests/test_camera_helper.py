"""The camera helper (helper/kobra_kamera.py) and the plugin's side of it (camera_helper.py). The whole path runs in a real
hidden Chrome with a drawn picture in place of Agora: nothing reaches Anycubic, Agora or AWS.
Run: python3 -m unittest tests/test_camera_helper.py -v"""

import http.client
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import camera  # noqa: E402
import camera_helper  # noqa: E402
import connection  # noqa: E402

CHROME = shutil.which("google-chrome") or shutil.which("chromium")
SECRET = "s" * 32
TICKET = {"kind": "agora", "appid": "a", "channel": "c", "token": "SECRET-TOKEN", "uid": 1, "printer_uid": 9,
          "encryption": {"mode": "", "key": "", "salt": ""}}
SDK = """window.AgoraRTC = { setLogLevel() {}, disableLogUpload() {}, createClient() { const on = {}; return {
  on(n, f) { on[n] = f; }, removeAllListeners() {}, leave: async () => {}, setEncryptionConfig() {}, subscribe: async () => {},
  async join(a, c, token) { if (token !== 'SECRET-TOKEN') throw new Error('ticket');
    const v = document.createElement('canvas'); v.width = 1920; v.height = 1080; const g = v.getContext('2d'); let n = 0;
    setInterval(() => { g.fillStyle = 'hsl(' + n++ * 7 % 360 + ' 80% 50%)'; g.fillRect(0, 0, 1920, 1080); }, 50);
    const track = v.captureStream(20).getVideoTracks()[0];
    setTimeout(() => on['user-published']({uid: 9, videoTrack: {getMediaStreamTrack: () => track}}, 'video'), 100); } }; } };"""


def load():
    if not os.path.exists(os.path.join(ROOT, "ui", "node_modules", "vite")):
        raise unittest.SkipTest("ui/node_modules missing: npm ci in ui/")
    subprocess.run(["node", os.path.join(ROOT, "scripts", "build_helper.mjs")], check=True, capture_output=True)
    spec = importlib.util.spec_from_file_location("kobra_kamera", os.path.join(ROOT, "dist", "kobra-kamera.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@unittest.skipUnless(CHROME and shutil.which("node") and sys.platform == "linux", "needs Chrome, Node and Linux")
class Helper(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kk = load()

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.chrome = os.path.join(self.dir, "chrome")   # root in CI: Chrome refuses its own sandbox there
        with open(self.chrome, "w") as f:
            f.write('#!/bin/sh\nexec %s --no-sandbox "$@"\n' % CHROME)
        os.chmod(self.chrome, 0o755)
        old, self.kk.HOME = self.kk.HOME, self.dir
        self.addCleanup(setattr, self.kk, "HOME", old)
        self.logs, log = [], self.kk.log
        self.kk.log = self.logs.append
        self.addCleanup(setattr, self.kk, "log", log)

    def server(self):
        server = self.kk.Server(SECRET, self.chrome, 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.addCleanup(lambda: server.end(server.session, ""))
        return server

    def relay(self, server, ticket=lambda: TICKET):
        frames, errors = [], []
        url = "http://127.0.0.1:%d/%s/%s" % (server.server_address[1], SECRET, self.kk.STREAM)
        self.assertTrue(connection.is_mjpeg_url(connection.clean_camera_url(url)), "Settings takes it, no ffmpeg")
        relay = camera.MjpegRelay(lambda: url, lambda j: (frames.append(j), relay.ack()), lambda *e: errors.append(e),
                                  connect=camera_helper.connector(ticket), log=self.logs.append)
        self.addCleanup(relay.close)
        return relay, frames, errors

    def wait(self, what, seconds=40):
        end = time.monotonic() + seconds
        while not what():
            self.assertLess(time.monotonic(), end, self.logs)
            time.sleep(0.05)

    def test_the_browser_check(self):
        self.assertEqual(self.kk.try_browser(self.chrome), "")

    def test_picture_from_the_hidden_browser_to_the_plugin_and_off_again(self):
        server = self.server()
        server.pages["agora.js"] = (SDK.encode(), "text/javascript")
        relay, frames, errors = self.relay(server)
        relay.start()
        self.wait(lambda: len(frames) > 15 or errors)
        self.assertEqual(errors, [])
        self.assertEqual((frames[-1][:2], frames[-1][-2:]), (b"\xff\xd8", b"\xff\xd9"))
        self.assertGreater(len(set(frames)), 1, "it moves")
        began, n = time.monotonic(), len(frames)
        while len(frames) < n + 30:
            self.assertLess(time.monotonic(), began + 15)
            relay.start()   # renewed by the page's lease
            time.sleep(0.1)
        print("\n%.1f pictures/s, %d kB each" % (30 / (time.monotonic() - began), len(frames[-1]) // 1000))
        session = server.session
        relay.stop()
        self.wait(lambda: session.ended, 15)
        self.wait(lambda: not os.path.exists(session.profile), 10)
        self.assertFalse(subprocess.run(["pgrep", "-f", "--", session.key], capture_output=True).stdout, "no browser left")
        self.assertFalse([line for line in self.logs if SECRET in line or "SECRET-TOKEN" in line or session.key in line])

    def test_errors_reach_the_camera_card(self):
        server = self.server()
        server.pages["agora.js"] = (b"", "text/javascript")
        relay, frames, errors = self.relay(server)
        relay.start()
        self.wait(lambda: errors)
        self.assertIn("Kobra Kamera: sdk", errors[0][1])

        def refused():
            raise ValueError("the printer is offline")
        relay, frames, errors = self.relay(server, refused)
        relay.start()
        self.wait(lambda: errors)
        self.assertEqual(errors[0][1], "the printer is offline")

    def test_the_plugins_service_hands_over_its_own_ticket(self):
        import test_cloud_camera
        case = test_cloud_camera.Command()
        case.setUp()
        self.addCleanup(case.doCleanups)
        server, got = self.server(), []
        server.start = lambda ticket: got.append(json.loads(ticket))
        relay = camera.MjpegRelay(None, None, connect=camera_helper.connector(case.svc.cmd_cloud_camera))
        conn = relay.connect("127.0.0.1", server.server_address[1], timeout=5)
        conn.connect()
        conn.request("GET", "/%s/%s" % (SECRET, self.kk.STREAM))
        self.assertEqual((got[0]["kind"], got[0]["channel"]), ("agora", "ch1"))
        with self.assertRaisesRegex(OSError, "no camera session"):
            conn.getresponse()
        conn.close()

    def test_only_the_secret_and_this_address(self):
        server = self.server()
        port = server.server_address[1]
        for path, headers in (("/%s/ticket" % ("x" * 32), {}), ("/%s/ticket" % SECRET, {"Host": "evil.example:%d" % port}),
                              ("/%s/ticket" % SECRET, {"Origin": "https://evil.example"}), ("/r/x/frame", {})):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("POST", path, json.dumps(TICKET), headers)
            self.assertEqual(conn.getresponse().status, 404, path)
            conn.close()
        self.assertIsNone(server.session)

    def test_config_is_private(self):
        path = os.path.join(self.dir, "c", "config.json")
        old, self.kk.CONFIG = self.kk.CONFIG, path
        self.addCleanup(setattr, self.kk, "CONFIG", old)
        self.kk.write_config({"secret": SECRET, "port": 1, "browser": "x"})
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(self.kk.read_config()["secret"], SECRET)


if __name__ == "__main__":
    unittest.main()
