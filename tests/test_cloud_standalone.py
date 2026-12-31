"""Browser sign-in through restart with fake REST, storage and a loopback MQTT broker only."""
import contextlib
import faulthandler
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
from unittest import mock

if sys.argv[1:2] == ["--resume"]:   # the fresh process: stuck anywhere (imports, the cycle, its exit), it ends at 30 s
    faulthandler.dump_traceback_later(30, exit=True)   # with every thread's stack, before the parent's 35 s run out

ROOT =Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src" / "kobracontrol"), str(ROOT / "tests")]

import cloud  # noqa: E402
import guide  # noqa: E402
import service  # noqa: E402
import settings  # noqa: E402
from fake_kobra import FakeKobra  # noqa: E402
from test_cloud import ACCESS, PRINTER, WORKBENCH, FakeApi  # noqa: E402
from test_cloud_browser import CODE, OAUTH, REFRESH, granted  # noqa: E402
from test_service import FakeCamera, FakeSpoolman, wait  # noqa: E402


@contextlib.contextmanager
def offline_service(root):
    api, events, logs = FakeApi(), [], []
    api.printers.insert(0, {**PRINTER, "id": 99, "key": "other-printer", "name": "Other"})
    with mock.patch.object(cloud, "slicer_dirs", side_effect=AssertionError("vendor folder lookup")) as dirs, \
            mock.patch.object(cloud, "find_slicer_token", side_effect=AssertionError("vendor log import")) as find:
        svc = service.Service(events.append, logs.append, cert_dir=str(root), tls=lambda: None,
                              camera_factory=FakeCamera, relay_factory=FakeCamera, spoolman_factory=FakeSpoolman)
        svc.cloud = cloud.Account(root / "cloud.json", logs.append, http=api, sleep=lambda _: None)
        svc.open_url = mock.Mock()
        try:
            yield svc, api, events
        finally:
            svc.close()
        dirs.assert_not_called()
        find.assert_not_called()
        for secret in (ACCESS, WORKBENCH, CODE, REFRESH):
            if secret in repr(events) or secret in repr(logs):
                raise AssertionError("a sign-in secret escaped the account")


class Standalone(unittest.TestCase):
    def test_the_fake_printer_starts_without_a_host_name_lookup(self):
        # http.server looks up the bound host (socket.getfqdn); a reverse lookup of 127.0.0.1 that hangs on a macOS
        # runner used the fresh process's 30 s before its cycle began.
        with mock.patch("socket.getfqdn", side_effect=AssertionError("reverse lookup of the loopback host")):
            FakeKobra().start().stop()

    def test_browser_selection_then_a_fresh_process_runs_the_selected_printer(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            with offline_service(root) as (svc, api, _):
                api.answers[OAUTH] = granted(access_token=ACCESS)
                store = settings.Store(str(root / "settings.json"))
                wizard = guide.actions(store, search=lambda: [], account=svc)
                wizard["save_connection"]({"values": {"how": guide.CLOUD}})
                self.assertFalse(wizard["sign_in"]({"values": {"token": ""}})["ok"])
                svc.open_url.assert_called_once()
                url = urllib.parse.urlsplit(svc.open_url.call_args.args[0])
                self.assertEqual((url.scheme, url.hostname), ("https", cloud.AUTH_HOST))
                state = urllib.parse.parse_qs(url.query)["state"][0]
                redirect = "https://login/?code=%s&state=%s" % (CODE, state)
                self.assertTrue(wizard["sign_in"]({"values": {"token": redirect}})["ok"])
                rows = wizard["find_printers"]({})["data"]["items"]
                self.assertEqual([p["id"] for p in rows], ["cloud:99", "cloud:52074"])
                self.assertTrue(wizard["use_printer"]({"item": rows[1]})["ok"])
                self.assertEqual(store.effective()["cloud_printer"], "52074")
                self.assertEqual(api.paths().count(OAUTH), 1)
                self.assertEqual(api.paths().count("/v3/public/loginWithAccessToken"), 1)

            # An isolated interpreter with an empty home cannot rely on any other slicer's process or folders.
            home = root / "empty-home"
            home.mkdir()
            env = {k: os.environ[k] for k in ("SystemRoot", "SYSTEMROOT", "TEMP", "TMP") if k in os.environ}
            env.update({k: str(home) for k in ("HOME", "APPDATA", "LOCALAPPDATA", "USERPROFILE", "XDG_CONFIG_HOME")})
            proc = subprocess.run([sys.executable, "-I", str(Path(__file__).resolve()), "--resume", d],
                                  env=env, capture_output=True, text=True, timeout=35)
            self.assertEqual(proc.returncode, 0, proc.stderr[-6000:])
            self.assertIn("standalone cycle complete", proc.stdout)
            self.assertFalse((root / "cloud.json").exists())

    def resume(self, root):
        cfg = settings.Store(str(root / "settings.json")).effective()
        self.assertTrue(cfg["cloud_enabled"])
        self.assertEqual(cfg["cloud_printer"], "52074")
        host = "cloud:" + cfg["cloud_printer"]
        with contextlib.ExitStack() as stack:
            fake = FakeKobra().start()
            stack.callback(fake.stop)
            fake.mode_id, fake.device_id = "20021", PRINTER["key"]
            fake.username, fake.password = "user|pcf|someone@example.com|x", "pw"
            def login(token, email):
                self.assertEqual((token, email), (WORKBENCH, "someone@example.com"))
                return "pcf_test", fake.username, fake.password
            stack.enter_context(mock.patch.object(cloud, "mqtt_login", login))
            svc, api, events = stack.enter_context(offline_service(root))
            self.assertTrue(svc.cmd_cloud_state()["signed_in"])
            svc.cloud_connection = lambda h: cloud.CloudConnection(h, svc.cloud, lambda _: None, tls=lambda: None,
                                                                   mqtt_host=fake.host, mqtt_port=fake.mqtt_port)
            orders = []
            api.send_order = lambda b: orders.append(b) or {"code": 1}
            api.answers["/work/index/files"] = {"code": 1, "data": [
                {"id": 11, "old_filename": "plate.gcode", "size": 4, "time": 9}]}
            svc.set_target(service.Target(host))
            conn = svc.connections[host]
            wait(lambda: conn.connected)
            self.assertEqual(fake.client_ids, ["pcf_test"])
            self.assertEqual(conn.view()["printer_name"], PRINTER["name"])
            self.assertTrue(any(PRINTER["key"] in topic for topic in fake.subscriptions))

            def command(cmd, **args):
                rid = "test-%d-%s" % (len(events), cmd)
                svc.submit(rid, cmd, args, svc.generation)
                return wait(lambda: next((e for e in events if e.get("type") == "reply" and e["id"] == rid), None))

            self.assertEqual(command("files")["result"]["files"][0]["name"], "plate.gcode")
            part = root / "plate.gcode"
            part.write_bytes(b"G28\n")
            self.assertTrue(svc.bridge_upload(str(part), part.name, 1, True, {})["pending"])
            self.assertEqual([p["data"] for p in api.puts], [part.read_bytes()])
            self.assertIn("error", command("bridge_start", id="obsolete"))
            self.assertEqual(orders, [], "upload alone must not start a print")
            pending = svc.bridge_pending_for(host)
            self.assertEqual(command("bridge_start", id=pending["id"])["result"], {"started": part.name})
            self.assertEqual(orders[0]["data"]["file_id"], 101639520, "the new upload, not the older listed file")
            self.assertIn("error", command("bridge_start", id=pending["id"]))

            api.projects = [{"id": 8, "printer_id": 52074, "print_status": 1, "pause": 0, "gcode_name": part.name}]
            fake.report("print/report", {"type": "print", "action": "start", "state": "printing",
                                          "data": {"taskid": "8", "filename": part.name, "progress": 12}})
            wait(lambda: conn.view()["progress"] == 12)
            data, _ = service.status_data(conn.view())
            self.assertFalse(data["can"]["heat"] or data["can"]["dry"])
            self.assertIn("error", command("stop", job_id="previous-run"))
            for action in ("pause", "resume", "stop"):
                api.projects[0]["pause"] = int(action == "resume")
                conn.poll_now()
                self.assertIn("result", command(action, job_id=conn.view()["job_id"]))
            self.assertEqual([(b["printer_id"], b["order_id"]) for b in orders], [(52074, i) for i in (1, 2, 3, 4)])
            self.assertEqual([b["project_id"] for b in orders[1:]], [8, 8, 8])
            self.assertNotIn("/v3/public/loginWithAccessToken", api.paths())
            self.assertNotIn(OAUTH, api.paths())
            self.assertEqual(fake.requests, [])
            svc.open_url.assert_not_called()
            svc.cmd_cloud_sign_out()
            wait(lambda: fake.disconnects == 1)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--resume":
        Standalone().resume(Path(sys.argv[2]))
        print("standalone cycle complete")
    else:
        unittest.main()
