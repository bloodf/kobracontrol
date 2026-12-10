"""Offline is a state, not an error, and one MQTT session per Anycubic account (cloudlink.py). FakeKobra is the broker;
FakeApi the cloud's REST side. Nothing here reaches Anycubic or a printer."""

import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import cloud  # noqa: E402
import cloudlink  # noqa: E402
import connection  # noqa: E402
import kobra  # noqa: E402
import mqtt  # noqa: E402
import service  # noqa: E402
from fake_kobra import FakeKobra  # noqa: E402
from test_cloud import ACCESS, PRINTER, FakeApi  # noqa: E402
from test_service import FakeCamera, FakeSpoolman, wait  # noqa: E402


def creds(device, mode="20021"):
    return kobra.Credentials("127.0.0.1", "u", "p", device, mode)


def closed_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class AccountLinkTests(unittest.TestCase):
    """Two printers of one account on one broker session."""

    def setUp(self):
        self.fake = FakeKobra().start()
        self.addCleanup(self.fake.stop)
        self.login = ("pcf_a", self.fake.username, self.fake.password)
        self.link = cloudlink.AccountLink(lambda: self.login, self.fake.host, self.fake.mqtt_port, lambda: None,
                                          log=lambda m: None)

    def printer(self, device):
        reports, drops = [], []
        p = cloudlink.LinkedPrinter(creds(device), self.link, on_report=lambda s, d: reports.append(d),
                                    on_disconnect=drops.append)
        p.connect()
        self.addCleanup(p.close)
        return p, reports, drops

    def test_one_session_for_every_printer_and_messages_go_to_their_printer(self):
        a, ra, _ = self.printer("devA")
        b, rb, _ = self.printer("devB")
        self.assertEqual(self.fake.client_ids, ["pcf_a"], "one broker login for the account")
        self.assertEqual(sorted(self.fake.subscriptions), ["anycubic/anycubicCloud/v1/printer/public/20021/devA/#",
                                                            "anycubic/anycubicCloud/v1/printer/public/20021/devB/#"])
        self.fake.publish_raw("anycubic/anycubicCloud/v1/printer/public/20021/devB/info/report", b'{"type":"info","n":1}')
        wait(lambda: rb)
        time.sleep(0.1)
        self.assertEqual(ra, [], "printer A never sees printer B's reports")

    def test_the_last_printer_to_let_go_ends_the_session(self):
        a, _, _ = self.printer("devA")
        b, _, _ = self.printer("devB")
        a.close()
        self.assertTrue(b.connected and self.link.connected, "B keeps the session")
        b.close()
        wait(lambda: self.fake.disconnects == 1)
        self.assertFalse(self.link.connected)
        wait(lambda: not [t for t in threading.enumerate() if t.name == "kobracontrol-mqtt"])

    def test_a_broker_drop_reaches_every_printer_and_they_resubscribe_on_the_new_session(self):
        a, _, da = self.printer("devA")
        b, _, db = self.printer("devB")
        self.fake.drop_clients()
        wait(lambda: da and db)
        self.fake.subscriptions.clear()
        a.connect()
        b.connect()
        self.assertEqual(self.fake.client_ids, ["pcf_a", "pcf_a"], "one new login, shared again")
        self.assertEqual(len(self.fake.subscriptions), 2)

    def test_a_refused_login_is_not_sent_again_until_the_token_changes(self):
        self.fake.connack_code = 5
        for _ in range(3):
            with self.assertRaises(kobra.KobraError) as e:
                cloudlink.LinkedPrinter(creds("devA"), self.link).connect()
            self.assertEqual(e.exception.code, 5)
        self.assertEqual(len(self.fake.client_ids), 1, "asked once")
        self.fake.connack_code = None
        self.login = ("pcf_b", self.fake.username, self.fake.password)   # a renewed token logs in with its own id
        self.printer("devA")
        self.assertEqual(self.fake.client_ids, ["pcf_a", "pcf_b"])

    def test_a_new_token_or_account_gets_a_session_of_its_own(self):
        a, _, da = self.printer("devA")
        self.login = ("pcf_other", self.fake.username, self.fake.password)   # renewed, or another account signed in
        self.printer("devB")
        self.assertEqual(self.fake.client_ids, ["pcf_a", "pcf_other"])
        wait(lambda: da, timeout=4)   # A hears its old session end and reconnects onto the new one
        a.connect()
        self.assertEqual(self.fake.client_ids, ["pcf_a", "pcf_other"], "A joins it: no third login")


class LinkBackoffTests(unittest.TestCase):
    def test_an_unreachable_broker_is_quiet_and_tried_again_with_a_growing_jittered_delay(self):
        now = [100.0]
        dials = []

        class Client(mqtt.Client):
            def connect(self):
                dials.append(now[0])
                super().connect()
        link = cloudlink.AccountLink(lambda: ("pcf_a", "u", "p"), "127.0.0.1", closed_port(), lambda: None,
                                     log=lambda m: None, client=Client, clock=lambda: now[0], jitter=lambda: 0.0)
        for _ in range(3):   # three printers asking at once: one dial
            with self.assertRaises(mqtt.MqttError) as e:
                link.attach(lambda t, p: None)
            self.assertEqual(e.exception.code, "unreachable", "a state: the printer card says Offline")
        self.assertEqual(dials, [100.0])
        waits = []
        for _ in range(8):
            now[0] = link._not_before
            with self.assertRaises(mqtt.MqttError):
                link.attach(lambda t, p: None)
            waits.append(round(dials[-1] - dials[-2], 2))
        self.assertEqual(waits, [1.6, 3.2, 6.4, 12.8, 25.6, 48.0, 48.0, 48.0], "doubled, capped, 0.8-1.0 of the delay")

    def test_connection_backoff_has_jitter(self):
        c = connection.Connection("192.0.2.10", tls=lambda: None)
        with mock.patch.object(connection.random, "random", return_value=0.0), \
                mock.patch.object(c._retry, "wait") as waited:
            c._backoff([10.0])
        self.assertAlmostEqual(waited.call_args.args[0], 8.0)


class CloudOffline(unittest.TestCase):
    """A cloud printer that is off, comes and goes: shown calmly, never as an error to dismiss."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.fake = FakeKobra().start()
        self.addCleanup(self.fake.stop)
        self.fake.mode_id, self.fake.device_id = "20021", PRINTER["key"]
        self.fake.username, self.fake.password = "user|pcf|someone@example.com|x", "pw"
        patcher = mock.patch.object(cloud, "mqtt_login", lambda token, email, key="": ("pcf_x", self.fake.username, self.fake.password))
        patcher.start()
        self.addCleanup(patcher.stop)
        for name, value in (("RETRY_FIRST", 0.05), ("RETRY_MAX", 0.2)):
            p = mock.patch.object(connection, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.api = FakeApi()
        self.account = cloud.Account(os.path.join(self.dir, "cloud.json"), http=self.api, sleep=lambda s: None)
        self.account.sign_in(ACCESS)
        self.published = []
        self.svc = service.Service(self.published.append, lambda m: None, cert_dir=self.dir, tls=lambda: None,
                                   camera_factory=FakeCamera, relay_factory=FakeCamera, spoolman_factory=FakeSpoolman)
        self.addCleanup(self.svc.close)
        self.svc.cloud = self.account
        self.svc.cloud_connection = lambda host: cloud.CloudConnection(host, self.account, lambda m: None, tls=lambda: None,
                                                                       mqtt_host=self.fake.host, mqtt_port=self.fake.mqtt_port)

    def start(self):
        self.svc.set_target(service.Target("cloud:52074"))
        self.conn = self.svc.connections["cloud:52074"]
        return self.conn

    def offline_messages(self):
        return [m for m in self.published if m.get("type") == "offline"]

    def test_offline_at_start_is_a_quiet_state_with_no_broker_login(self):
        self.api.printers[0]["device_status"] = 2
        conn = self.start()
        wait(lambda: conn.failures >= 2)
        self.assertTrue(conn.offline and not conn.held)
        self.assertEqual(self.fake.client_ids, [], "nothing asked of the broker for a printer that is off")
        msg = service.offline_message(conn, conn.host)
        self.assertTrue(msg["quiet"])
        reply = self.hello()
        self.assertTrue(reply.get("offline"), reply)

    def hello(self):
        self.svc.submit("h", "connect", {})
        return wait(lambda: next((m for m in self.published if m.get("type") == "reply" and m.get("id") == "h"), None))

    def test_goes_offline_mid_session_and_comes_back_silently(self):
        conn = self.start()
        wait(lambda: conn.connected)
        seen = conn.last_seen
        self.assertGreater(seen, 0)
        self.api.printers[0]["device_status"] = 2
        conn.poll_now()
        wait(lambda: not conn.connected)
        self.assertTrue(conn.offline, conn.error)
        self.api.printers[0]["device_status"] = 1
        wait(lambda: conn.connected)
        self.assertFalse(conn.offline)
        self.assertEqual(conn.error, "")

    def test_the_brokers_offline_report_is_presence(self):
        conn = self.start()
        wait(lambda: conn.connected)
        self.api.printers[0]["device_status"] = 2   # the REST side agrees, so the loop waits quietly
        self.fake.report("lastWill/report", {"type": "lastWill", "action": "onlineReport", "state": "offline"})
        wait(lambda: not conn.connected)
        self.assertTrue(conn.offline)
        self.assertIn("offline on Anycubic Cloud", conn.error)

    def test_a_broker_drop_after_a_stable_session_is_quiet(self):
        conn = self.start()
        wait(lambda: conn.connected)
        conn._opened_at -= connection.STABLE_AFTER
        self.fake.drop_clients()
        wait(lambda: not conn.connected)
        self.assertTrue(conn.offline)
        wait(lambda: conn.connected)

    def test_the_broker_out_of_reach_while_the_printer_is_online_is_said(self):
        self.svc.cloud_connection = lambda host: cloud.CloudConnection(host, self.account, lambda m: None, tls=lambda: None,
                                                                       mqtt_host="127.0.0.1", mqtt_port=closed_port())
        conn = self.start()
        wait(lambda: conn.failures >= 1)
        self.assertFalse(conn.offline, "a firewall on the broker's port is not the printer being off: " + conn.error)

    def test_an_ended_sign_in_waits_for_the_user_and_says_so_once(self):
        logs = []
        self.svc.cloud_connection = lambda host: cloud.CloudConnection(host, self.account, logs.append, tls=lambda: None,
                                                                       mqtt_host=self.fake.host, mqtt_port=self.fake.mqtt_port)
        self.fake.connack_code = 5
        with mock.patch.object(self.account, "renew", return_value=False):
            conn = self.start()
            wait(lambda: conn.held)
            time.sleep(0.5)
        self.assertFalse(conn.offline)
        self.assertIn("Sign in again", conn.error)
        self.assertEqual(len(self.fake.client_ids), 1, "no login again on a timer")
        self.assertEqual(sum("Sign in again" in line for line in logs), 1, "said once")
        self.fake.connack_code = None
        self.svc.cmd_cloud_sign_in(ACCESS)   # a new sign-in tries again at once
        wait(lambda: conn.connected)

    def test_signing_out_ends_the_account_session_cleanly(self):
        conn = self.start()
        wait(lambda: conn.connected)
        self.svc.cmd_cloud_sign_out()
        wait(lambda: self.fake.disconnects == 1)
        wait(lambda: not [t for t in threading.enumerate() if t.name in ("kobracontrol-mqtt", "kobracontrol-link")])


class LanAsleep(unittest.TestCase):
    """The same rule on the LAN: a printer that is off is a state; something else answering is not."""

    def test_no_answer_is_asleep_a_refusal_is_not(self):
        self.assertTrue(connection.asleep(kobra.KobraError("printer not reachable at 192.0.2.10 (timed out)", code="unreachable")))
        self.assertFalse(connection.asleep(kobra.KobraError("printer not reachable ([Errno 61] Connection refused)",
                                                           code="unreachable")))
        self.assertFalse(connection.asleep(kobra.KobraError("denied", code="denied")))

    def test_a_lan_printer_that_is_off_is_quiet(self):
        port = closed_port()

        def fetch(host, port):
            raise kobra.KobraError("printer not reachable at %s for /info (timed out)" % host, code="unreachable")
        c = connection.Connection("127.0.0.1", tls=lambda: None, fetch=fetch, http_port=port)
        with mock.patch.object(connection.rinkhals, "probe", return_value=None):
            self.assertFalse(c._open())
        self.assertTrue(c.offline)
        self.assertTrue(service.offline_message(c, c.host)["quiet"])

    def test_a_drop_right_after_opening_stays_loud(self):
        c = connection.Connection("192.0.2.10", tls=lambda: None)
        c._opened_at = time.monotonic()
        c._dropped("closed")
        self.assertFalse(c.offline, "another app may hold the printer: that is said")
        c._opened_at = time.monotonic() - connection.STABLE_AFTER
        c._dropped("closed")
        self.assertTrue(c.offline)


if __name__ == "__main__":
    unittest.main()
