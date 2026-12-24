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
from test_cloud import ACCESS, PRINTER, FakeApi, jwt  # noqa: E402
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
        self.assertEqual(sorted(self.fake.subscriptions), ["anycubic/anycubicCloud/v1/+/public/20021/devA/#",
                                                            "anycubic/anycubicCloud/v1/+/public/20021/devB/#"])
        self.fake.publish_raw("anycubic/anycubicCloud/v1/printer/public/20021/devB/info/report", b'{"type":"info","n":1}')
        wait(lambda: rb)
        time.sleep(0.1)
        self.assertEqual(ra, [], "printer A never sees printer B's reports")

    def test_the_last_printer_to_let_go_ends_the_session(self):
        a, _, _ = self.printer("devA")
        b, _, _ = self.printer("devB")
        a.close()
        self.assertTrue(b.connected and self.link.connected, "B keeps the session")
        wait(lambda: self.fake.unsubscriptions == ["anycubic/anycubicCloud/v1/+/public/20021/devA/#"])
        b.close()
        wait(lambda: self.fake.disconnects == 1)
        self.assertEqual(len(self.fake.unsubscriptions), 1, "the last one disconnects instead")
        self.assertFalse(self.link.connected)
        wait(lambda: not [t for t in threading.enumerate() if t.name == "kobracontrol-mqtt"])

    def test_a_topic_another_printer_still_holds_is_kept(self):
        a, _, _ = self.printer("devA")
        a2, ra2, _ = self.printer("devA")   # the same printer again (cloud switched off and on, the old one still closing)
        a.close()
        time.sleep(0.2)
        self.assertEqual(self.fake.unsubscriptions, [])
        self.assertTrue(a2.connected)

    def test_a_subscribe_racing_the_unsubscribe_is_sent_again(self):
        a, _, _ = self.printer("devA")
        client = a._client.client
        unsubscribe, late = client.unsubscribe, []

        def racing(topic):   # the same printer subscribes again while A's UNSUBSCRIBE is on its way
            if not late:
                late.append(self.printer("devA")[0])
            unsubscribe(topic)
        client.unsubscribe = racing
        self.printer("devB")
        a.close()
        topic = "anycubic/anycubicCloud/v1/+/public/20021/devA/#"
        wait(lambda: self.fake.unsubscriptions == [topic] and self.fake.subscriptions.count(topic) == 3)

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

    def test_orcaslicers_refusal_of_the_broker_waits_for_retry(self):
        """A PermissionError from OrcaSlicer's audit on the broker socket: parked ("denied"), not offline, not redialled
        on a timer; Retry dials again."""
        self.svc.cloud_connection = lambda host: cloud.CloudConnection(host, self.account, lambda m: None, tls=lambda: None,
                                                                       mqtt_host=self.fake.host, mqtt_port=self.fake.mqtt_port)
        dials = []

        def refused(host, port, timeout):
            dials.append(host)
            raise PermissionError("audit permission required")
        with mock.patch.object(mqtt, "_dial", refused):
            conn = self.start()
            wait(lambda: conn.held)
            time.sleep(0.5)
            self.assertEqual(len(dials), 1, "no dial again on a timer")
        self.assertFalse(conn.offline)
        self.assertIn("audit permission required", conn.error)
        conn.retry()
        wait(lambda: conn.connected)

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

    def test_a_broker_that_refuses_even_a_renewed_sign_in_asks_for_a_new_one_once(self):
        # Orca Cloud report (Kobra 4 Combo, 0.30.0): CONNACK 5 on every try. One renewal, then a held state that
        # says "sign in again" once: no retry loop, no repeating message.
        logs = []
        self.svc.cloud_connection = lambda host: cloud.CloudConnection(host, self.account, logs.append, tls=lambda: None,
                                                                       mqtt_host=self.fake.host, mqtt_port=self.fake.mqtt_port)
        self.fake.connack_code = 5
        with mock.patch.object(cloud, "mqtt_login", lambda token, email: ("pcf_" + token, self.fake.username, "pw")):
            conn = self.start()
            wait(lambda: conn.held)
            time.sleep(0.5)
        self.assertLessEqual(len(self.fake.client_ids), 2, "the first token and one renewal, nothing on a timer")
        self.assertIn("did not accept this sign-in for the printer's live status (code 5). Sign in again", conn.error)
        state = self.svc.cmd_cloud_state()
        self.assertTrue(state["expired"])
        self.assertFalse(state["signed_in"], "the UI must offer sign-in again after a second broker refusal")
        self.assertFalse(conn.offline)
        self.assertEqual(sum("Sign in again" in line for line in logs), 1, "said once")
        self.assertFalse([m for m in self.published if m.get("type") == "offline" and not m.get("quiet")][1:],
                         "no repeating alert")

    def test_a_renewal_that_never_reached_anycubic_is_retried_not_held(self):
        # the broker refused, the renewal hit a network blip: no "sign in again", the backoff tries again
        self.fake.connack_code = 5
        http = self.account.http

        def offline(method, host, path, *a, **k):
            if path.endswith("/v3/public/loginWithAccessToken"):
                raise cloud.CloudError("Anycubic Cloud not reachable (timed out)", code="unreachable")
            return http(method, host, path, *a, **k)
        self.account.http = offline
        conn = self.start()
        wait(lambda: len(self.fake.client_ids) >= 1 and conn.error)
        time.sleep(0.3)
        self.assertFalse(conn.held)
        self.assertFalse(self.account.expired)
        self.account.http = http
        self.fake.connack_code = None
        with mock.patch.object(cloud, "mqtt_login", lambda token, email: ("pcf_" + token, self.fake.username, "pw")):
            wait(lambda: conn.connected, timeout=6)

    def test_another_window_signs_out_then_signs_back_in_without_manual_retry(self):
        conn = self.start()
        wait(lambda: conn.connected)
        peer = cloud.Account(self.account.store.path, http=self.api)
        printer = conn.printer
        conn.cloud_files["old.gcode"] = 17
        conn.cloud_uploads["old.gcode"] = (18, time.monotonic())
        peer.sign_out()
        conn.poll_now()
        wait(lambda: conn.held and not conn.connected, timeout=4)
        wait(lambda: self.fake.disconnects == 1)
        self.assertEqual(self.fake.client_ids, ["pcf_x"])
        peer.sign_in(ACCESS)
        wait(lambda: conn.connected, timeout=5)
        self.assertEqual(self.fake.client_ids, ["pcf_x", "pcf_x"])
        self.assertEqual((conn.cloud_uploads, conn.cloud_files), ({}, {}))
        before = self.api.paths()
        with self.assertRaises(cloud.CloudError):
            printer.delete_files(["old.gcode"])
        self.assertEqual(self.api.paths(), before)

    def test_a_peer_replaces_the_sign_in_while_the_first_status_request_is_in_flight(self):
        peer = cloud.Account(self.account.store.path, http=self.api)
        current = self.api.answers["/work/printer/getPrinters"]
        def replace(_):
            self.api.answers["/work/printer/getPrinters"] = current
            peer.sign_in(jwt({"email": "someone@example.com", "exp": 4102444799}))
            return {"code": 1, "data": []}   # the stale account had no printer
        self.api.answers["/work/printer/getPrinters"] = replace
        conn = self.start()
        wait(lambda: conn.connected, timeout=4)
        self.assertFalse(conn.held)
        self.assertEqual(self.fake.client_ids, ["pcf_x"])
        self.assertIs(conn._owner, self.account.identity)
        self.assertNotIn("/work/operation/sendOrder", self.api.paths())

    def test_a_successful_manual_retry_clears_the_broker_refusal(self):
        self.fake.connack_code = 5
        conn = self.start()
        wait(lambda: conn.held)
        self.assertTrue(self.account.expired)
        self.fake.connack_code = None
        conn.retry()
        wait(lambda: conn.connected)
        self.assertTrue(self.svc.cmd_cloud_state()["signed_in"])
        self.assertFalse(self.account.expired)

    def test_a_network_failure_renewing_the_first_rest_call_reconnects_on_its_own(self):
        http = self.account.http
        down = threading.Event()
        def fail_first(method, host, path, *args, **kwargs):
            if not down.is_set():
                if path.endswith("/getPrinters"):
                    return 200, b'{"code":10001}'
                if path.endswith("/loginWithAccessToken"):
                    down.set()
                    raise cloud.CloudError("temporarily offline", code="unreachable")
            return http(method, host, path, *args, **kwargs)
        self.account.http = fail_first
        conn = self.start()
        self.assertTrue(down.wait(3))
        wait(lambda: conn.connected, timeout=4)
        self.assertFalse(conn.held)
        self.assertFalse(self.account.expired)
        self.assertEqual(len(self.fake.client_ids), 1)

    def test_a_definitive_refusal_during_the_first_poll_never_shows_connected(self):
        def first(_):
            self.api.answers["/work/printer/getPrinters"] = {"code": cloud.INVALID_TOKEN}
            return {"code": 1, "data": self.api.printers}
        self.api.answers["/work/printer/getPrinters"] = first
        self.api.answers["/v3/public/loginWithAccessToken"] = {"code": 0, "msg": "expired"}
        conn = self.start()
        wait(lambda: conn.held or conn.connected, timeout=3)
        self.assertTrue(conn.held)
        self.assertFalse(conn.connected)
        self.assertTrue(self.account.expired)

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



class ReviewR4Cloud(unittest.TestCase):
    """Round-4 review findings on the cloud side (C1, A9)."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.api = FakeApi()
        self.account = cloud.Account(os.path.join(self.dir, "cloud.json"), http=self.api, sleep=lambda s: None)
        self.account.sign_in(ACCESS)

    def test_a_long_print_behind_many_newer_jobs_is_still_found(self):
        # C1: the account's newest PROJECTS jobs all ended on other printers; this one still prints
        old = {"id": 8, "printer_id": 52074, "print_status": 1, "pause": 0, "progress": 40}
        self.api.projects = [{"id": 1000 + i, "printer_id": 9, "print_status": 2} for i in range(cloud.PROJECTS)] + [old]
        self.api.answers["/work/project/getProjects?page=1&limit=%d&print_status=1" % cloud.PROJECTS] = {"code": 1, "data": [old]}
        self.api.printers[0]["is_printing"] = cloud.BUSY
        entry = self.account._fresh(52074)
        self.assertEqual(self.account.active_project(52074, entry)["id"], 8)
        self.assertEqual(cloud.info_report(entry, None)["data"]["state"], "busy", "busy even when no job is found")
        with self.assertRaises(cloud.CloudError) as e:
            self.account.start_print(52074, 1)
        self.assertIn("already printing", str(e.exception))
        self.assertNotIn("/work/operation/sendOrder", self.api.paths())
        self.account.control(52074, "pause")   # the job is found, so pause reaches it
        self.assertEqual(self.api.calls[-1]["body"]["project_id"], 8)

    def test_a_print_from_the_printers_own_files_blocks_feed_and_asks_once(self):
        # No account job does not mean idle. Keep the backoff for printer-local jobs.
        self.api.printers[0]["is_printing"] = cloud.BUSY
        self.api.answers["/work/project/getProjects?page=1&limit=%d&print_status=1" % cloud.PROJECTS] = {"code": 1, "data": []}
        with self.assertRaises(cloud.CloudError):
            self.account.order(52074, cloud.FEED_ORDER, {})
        with self.assertRaises(cloud.CloudError):
            self.account.start_print(52074, 1)
        self.account.active_project(52074, self.account._fresh(52074))
        self.assertEqual(sum("print_status=" in p for p in self.api.paths()), 1)
        self.assertNotIn("/work/operation/sendOrder", self.api.paths())
        self.api.printers[0]["is_printing"] = 1
        self.assertTrue(self.account.order(52074, cloud.FEED_ORDER, {}))
        self.assertEqual(self.api.calls[-1]["body"]["order_id"], cloud.FEED_ORDER)

    def test_an_idle_printer_asks_nothing_more(self):
        self.account.active_project(52074, self.account._fresh(52074))
        self.assertFalse(any("print_status=" in p for p in self.api.paths()))

    def test_a_renewal_that_fails_after_a_new_sign_in_leaves_the_new_count_alone(self):
        # A9: the stale renewal rolled its count back over the fresh sign-in's
        real = self.account._exchange

        def exchange(token, gen):
            self.account._exchange = real
            self.account.sign_in(ACCESS)   # the user signs in while the renewal is on its way
            return real(token, gen)
        self.account._exchange = exchange
        self.account._renewals = (self.account.clock(),) * (cloud.RENEW_LIMIT - 1)   # renewals of the old sign-in
        self.assertFalse(self.account.renew())
        self.assertEqual(self.account._renewals, (), "the new sign-in starts with every renewal")

    def test_the_token_the_broker_refused_is_read_after_the_status_check_renewed_it(self):
        conn = cloud.CloudConnection("cloud:52074", self.account, lambda m: None, tls=lambda: None)
        seen = []
        real = self.account._fresh

        def fresh(pid):
            entry = real(pid)
            self.account._data = {**self.account._data, "token": "renewed"}   # _fresh renewed the session
            return entry

        class Refused:
            def __init__(self, *a, **k):
                self.connected = False

            def connect(self):
                raise kobra.KobraError("not authorised", code=5)

            def close(self):
                pass
        with mock.patch.object(self.account, "_fresh", fresh), mock.patch.object(cloud.cloudlink, "LinkedPrinter", Refused), \
                mock.patch.object(self.account, "_renew_after", lambda token: seen.append(token) or False):
            conn._open()
        self.assertEqual(seen, ["renewed"])


if __name__ == "__main__":
    unittest.main()
