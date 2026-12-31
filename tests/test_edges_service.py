"""Edge cases for the service side of Kobra Control (December 2026 review): connection loop failures, locating races,
service commands with bad input, Spoolman follow-up, diagnostics, the cloud commands, and the small pure helpers of
settings, printsetup, peers, locate, bambu, spoolman, certs, ace, kobra, files, spooler_bridge, stockview and usage.
No printer or network is contacted: printers and connections are fakes, sockets stay on 127.0.0.1.
Run: python3 -m unittest tests/test_edges_service.py -v"""

import base64
import io
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from types import SimpleNamespace
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import ace  # noqa: E402
import bambu  # noqa: E402
import certs  # noqa: E402
import checkup  # noqa: E402
import cloud  # noqa: E402
import connection  # noqa: E402
import filelock  # noqa: E402
import files  # noqa: E402
import kobra  # noqa: E402
import locate  # noqa: E402
import locating  # noqa: E402
import mqtt  # noqa: E402
import peers  # noqa: E402
import printsetup  # noqa: E402
import service  # noqa: E402
import settings  # noqa: E402
import spooler_bridge as sb  # noqa: E402
import spoolman as sm  # noqa: E402
import stockview  # noqa: E402
import usage  # noqa: E402
import test_service as ts  # noqa: E402  (fakes only: FakeCamera, ACE0, wait)

HOST = "192.0.2.7"
CREDS = kobra.Credentials(HOST, "user", "pass", "dev1", "20030", "Anycubic Kobra X")


def _tmpdir(case):
    d = tempfile.mkdtemp(prefix="kc-edges-svc-")
    case.addCleanup(shutil.rmtree, d, ignore_errors=True)
    return d


# ---------------------------------------------------------------------------------------------- fakes

class FakePrinter:
    """kobra.Printer as Connection._open uses it."""
    fingerprint = "fp-1"
    drop_after_poll = False
    connect_error = None

    def __init__(self, creds, **kw):
        self.creds, self.kw = creds, kw
        self.connected, self.closed, self.requests = False, False, []
        self.tls_fingerprint = self.fingerprint

    def connect(self):
        if self.connect_error is not None:
            raise self.connect_error
        self.connected = True

    def close(self):
        self.closed, self.connected = True, False

    def request(self, type_, action, timeout=5):
        self.requests.append((type_, action))
        if self.drop_after_poll:
            self.connected = False

    def send(self, type_, action):
        self.requests.append(("send", type_, action))

    def query_print(self):
        self.requests.append(("query_print",))


def fetch_ok(host, port=18910):
    return CREDS


def new_conn(case, fetch=fetch_ok, **kw):
    logs = []
    conn = connection.Connection(HOST, lambda: None, logs.append, fetch=fetch, **kw)
    case.addCleanup(conn.stop)
    return conn, logs


def base_view(**kw):
    """A connected, idle Kobra X view as kobra.State.view() shapes it."""
    v = kobra.State("").view()
    v.update(connected=True, state="idle", kobra_state="free", mode_id="20030", model="Anycubic Kobra X")
    v.update(kw)
    return v


class FakeConn:
    """connection.Connection as Service reads it: a fixed view, a printer, listeners."""

    def __init__(self, host=HOST, view=None, printer=None, connected=True):
        self.host, self._view, self.printer, self._connected = host, view or base_view(), printer, connected
        self.error, self.server_cert, self.no_certificate, self.next_try = "", None, False, 0.0
        self.mismatch, self.http_failed, self.failures = "", False, 0
        self.start_lock, self._listeners, self.stopped, self.retried = threading.Lock(), [], 0, 0

    @property
    def connected(self):
        return self._connected

    def view(self):
        return {**self._view, "connected": self._connected}

    @property
    def listeners(self):
        return list(self._listeners)

    def add_listener(self, fn):
        if fn not in self._listeners:
            self._listeners.append(fn)

    def remove_listener(self, fn):
        if fn in self._listeners:
            self._listeners.remove(fn)

    def start(self):
        return self

    def stop(self):
        self.stopped += 1

    def retry(self):
        self.retried += 1

    def wait_attempt(self, timeout, failures=None):
        return self._connected


class FakeSm:
    """spoolman.Spoolman: a class-level list of raw spools and a record of the calls."""
    spools_data, calls, fail = [], [], None

    def __init__(self, url):
        self.url = url

    def connect(self):
        if FakeSm.fail == "connect":
            raise sm.SpoolmanError("can't reach Spoolman", "unreachable")
        return {"via": "direct"}

    def spools(self):
        if FakeSm.fail == "spools":
            raise sm.SpoolmanError("can't reach Spoolman", "unreachable")
        return [dict(s) for s in FakeSm.spools_data]

    def set_location(self, sid, loc):
        if FakeSm.fail == "set_location":
            raise sm.SpoolmanError("Spoolman said HTTP 500", "rejected")
        FakeSm.calls.append((sid, loc))
        for s in FakeSm.spools_data:
            if s["id"] == sid:
                s["location"] = loc


def raw_spool(sid, material="PLA", colour="FF0000", location="", name="Red"):
    return {"id": sid, "location": location, "filament": {"id": sid, "name": name, "material": material,
                                                          "color_hex": colour, "vendor": {"name": "V"}}}


def bare_service(case, **kw):
    """A Service with no printer: fakes for the camera and Spoolman, nothing ever fetched from the network."""
    FakeSm.spools_data, FakeSm.calls, FakeSm.fail = [], [], None
    published, logs = [], []

    def no_fetch(host, port=18910):
        raise kobra.KobraError("no network in this test")
    args = dict(cert_dir=_tmpdir(case), tls=lambda: None, http_port=1, mqtt_port=1, fetch=no_fetch,
                camera_factory=ts.FakeCamera, relay_factory=ts.FakeCamera, spoolman_factory=FakeSm, **ts.MORE_READERS,
                search=lambda: [])
    args.update(kw)
    svc = service.Service(published.append, logs.append, **args)
    case.addCleanup(svc.close)
    return svc, published, logs


def attach(svc, conn, **target_kw):
    """Make conn the selected printer's connection without starting a real one."""
    target = service.Target(conn.host, **target_kw)
    target.spooler_origin, target.spooler_books = svc._spooler_origin, svc._spooler_books
    with svc.lock:
        svc.connections[conn.host] = conn
        svc.target = target
        svc.generation += 1
    return target


def ace_view(**kw):
    return base_view(multi_color_box=[json.loads(json.dumps(ts.ACE0))], **kw)


# ---------------------------------------------------------------------------------------------- connection.py

class TlsFactory(unittest.TestCase):
    def test_saved_certificate_is_used_when_it_loads(self):
        with mock.patch.object(certs, "load"), mock.patch.object(certs, "paths", return_value=("c", "k")), \
                mock.patch.object(certs, "context", return_value="ctx") as context:
            self.assertEqual(connection.tls_from("/saved")(), "ctx")
        context.assert_called_once_with("c", "k")

    def test_no_folder_and_no_bundled_certificate_asks_for_find_certificate(self):
        with mock.patch.object(certs, "bundled", return_value=None):
            with self.assertRaises(connection.NoCertificate) as cm:
                connection.tls_from("")()
        self.assertTrue(cm.exception.no_certificate)
        self.assertIn("Find Anycubic certificate", str(cm.exception))

    def test_damaged_bundled_certificate_says_it_does_not_load(self):
        with mock.patch.object(certs, "load", side_effect=certs.CertError("bad")), \
                mock.patch.object(certs, "bundled", return_value=("c", "k")), \
                mock.patch.object(certs, "context", side_effect=certs.CertError("PEM lib")):
            with self.assertRaises(connection.NoCertificate) as cm:
                connection.tls_from("/saved")()
        self.assertIn("does not load (PEM lib)", str(cm.exception))


class ConnectionListeners(unittest.TestCase):
    def test_listener_added_twice_is_called_once_and_removing_an_unknown_one_is_harmless(self):
        conn, _ = new_conn(self)
        calls = []
        fn = calls.append
        conn.add_listener(fn)
        conn.add_listener(fn)
        conn.remove_listener(print)
        conn._notify()
        self.assertEqual(calls, [conn])

    def test_a_failing_listener_is_logged_and_does_not_starve_the_next(self):
        conn, logs = new_conn(self)
        seen = []

        def broken(c):
            raise RuntimeError("listener boom")
        conn.add_listener(broken)
        conn.add_listener(seen.append)
        conn._notify()
        self.assertEqual(seen, [conn])
        self.assertTrue(any("status listener failed" in line and "listener boom" in line for line in logs))

    def test_repr_names_host_and_state(self):
        conn, _ = new_conn(self)
        self.assertEqual(repr(conn), "Connection('%s', connected=False)" % HOST)


class ConnectionLoop(unittest.TestCase):
    def test_loop_survives_an_unexpected_error_and_backs_off(self):
        conn, logs = new_conn(self)
        backoffs = []

        def step(delay):
            raise RuntimeError("step boom")

        def backoff(delay):
            backoffs.append(delay[0])
            conn._stop.set()
        conn._step, conn._backoff = step, backoff
        conn._loop()
        self.assertEqual(backoffs, [connection.RETRY_FIRST])
        self.assertTrue(any("connection loop error RuntimeError: step boom" in line for line in logs))

    def test_session_that_stayed_up_long_restarts_the_delay_from_the_first_step(self):
        conn, _ = new_conn(self)
        conn._opened_at = time.monotonic() - connection.STABLE_AFTER - 1
        seen = []
        conn._backoff = lambda delay: seen.append(delay[0])
        conn._open = lambda: True
        delay = [connection.RETRY_MAX]
        conn._step(delay)
        self.assertEqual(seen, [connection.RETRY_FIRST])
        self.assertIsNone(conn._opened_at)

    def test_poll_without_a_printer_sends_nothing(self):
        conn, _ = new_conn(self)
        self.assertIsNone(conn._poll())

    def test_drop_after_a_stable_session_says_reconnecting(self):
        conn, logs = new_conn(self)
        conn._opened_at = time.monotonic() - connection.STABLE_AFTER - 5
        conn._dropped(None)
        self.assertIn("connection to the printer lost (closed); reconnecting", conn.error)
        self.assertTrue(conn._wake.is_set())


class ConnectionOpen(unittest.TestCase):
    def open_with(self, printer_cls, fetch=fetch_ok, **kw):
        conn, logs = new_conn(self, fetch=fetch, **kw)
        with mock.patch.object(kobra, "Printer", printer_cls):
            ok = conn._open()
        return conn, logs, ok

    def test_socket_error_on_connect_closes_the_session_and_reports_it(self):
        class P(FakePrinter):
            connect_error = ConnectionResetError(54, "Connection reset by peer")
        made = []
        cls = lambda *a, **k: made.append(P(*a, **k)) or made[-1]  # noqa: E731
        conn, _, ok = self.open_with(cls)
        self.assertFalse(ok)
        self.assertTrue(made[0].closed)
        self.assertFalse(conn.denied)
        self.assertIn("Connection reset by peer", conn.error)
        self.assertEqual(conn.failures, 1)

    def test_socket_error_before_any_session_is_an_http_failure(self):
        def fetch(host, port=18910):
            raise ConnectionRefusedError(61, "Connection refused")
        conn, _, ok = self.open_with(FakePrinter, fetch=fetch)
        self.assertFalse(ok)
        self.assertTrue(conn.http_failed)
        self.assertIn("not an Anycubic printer in LAN mode", conn.error)

    def test_sandbox_refusing_the_socket_is_reported_as_denied(self):
        class P(FakePrinter):
            connect_error = PermissionError(1, "Operation not permitted")
        conn, _, ok = self.open_with(P)
        self.assertFalse(ok)
        self.assertTrue(conn.denied)
        self.assertIn("has not let kobracontrol reach %s" % HOST, conn.error)

    def test_hostile_answer_raising_anything_else_closes_the_session(self):
        class P(FakePrinter):
            connect_error = RecursionError("maximum recursion depth exceeded")
        made = []
        cls = lambda *a, **k: made.append(P(*a, **k)) or made[-1]  # noqa: E731
        conn, _, ok = self.open_with(cls)
        self.assertFalse(ok)
        self.assertTrue(made[0].closed)
        self.assertIn("unexpected answer from the printer (RecursionError", conn.error)

    def test_session_closed_right_after_opening_is_reported(self):
        class P(FakePrinter):
            drop_after_poll = True
        conn, _, ok = self.open_with(P)
        self.assertFalse(ok)
        self.assertIn("closed the session right after it opened", conn.error)
        self.assertFalse(conn.held)

    def test_one_client_printer_dropping_us_three_times_is_held_for_the_user(self):
        class P(FakePrinter):
            drop_after_poll = True
        k3 = kobra.Credentials(HOST, "u", "p", "dev", "20024", "Anycubic Kobra 3")
        conn, _ = new_conn(self, fetch=lambda host, port=18910: k3)
        with mock.patch.object(kobra, "Printer", P):
            results = [conn._open() for _ in range(connection.HELD_AFTER)]
        self.assertEqual(results, [False] * connection.HELD_AFTER)
        self.assertTrue(conn.held)
        self.assertIn("takes one app at a time", conn.error)
        self.assertIn("Anycubic Kobra 3", conn.error)

    def test_only_refused_logins_count_toward_held(self):
        """KBR-009: timeouts and other MQTT failures on a one-client printer keep the timed retries; only a refused
        login (CONNACK 4/5, closed during the login) counts, and any other failure starts the count again."""
        k3 = kobra.Credentials(HOST, "u", "p", "dev", "20024", "Anycubic Kobra 3")
        conn, _ = new_conn(self, fetch=lambda host, port=18910: k3)
        timeout = kobra.KobraError("MQTT 10.0.0.1:9883: the printer did not answer the MQTT login within 10 s")
        refused = kobra.KobraError("MQTT 10.0.0.1:9883: the printer refused the MQTT login (code 5)", code=5)

        def attempt(error):
            class P(FakePrinter):
                connect_error = error
            with mock.patch.object(kobra, "Printer", P):
                return conn._open()
        for _ in range(connection.HELD_AFTER + 1):
            attempt(timeout)
        self.assertFalse(conn.held)
        self.assertNotIn("takes one app at a time", conn.error)
        for error in [refused] * (connection.HELD_AFTER - 1) + [timeout] + [refused] * (connection.HELD_AFTER - 1):
            attempt(error)
        self.assertFalse(conn.held)   # the timeout in between started the count again
        attempt(refused)
        self.assertTrue(conn.held)
        conn2, _ = new_conn(self, fetch=lambda host, port=18910: k3)
        closed = kobra.KobraError("MQTT: " + mqtt.tr(mqtt.CLOSED_IN_LOGIN), code=mqtt.CLOSED)
        with mock.patch.object(kobra, "Printer", type("P", (FakePrinter,), {"connect_error": closed})):
            for _ in range(connection.HELD_AFTER):
                conn2._open()
        self.assertTrue(conn2.held)

    def test_successful_open_logs_and_notifies(self):
        conn, logs, ok = self.open_with(FakePrinter)
        self.assertTrue(ok)
        self.assertTrue(conn.connected)
        self.assertEqual(conn.server_cert, {"fingerprint": "fp-1", "changed_from": ""})
        self.assertIn("kobracontrol: connected to %s" % HOST, logs)


class OrcaRefusalWaitsForTheUser(unittest.TestCase):
    """OrcaSlicer's permission audit refused the printer's address. OrcaSlicer keeps no No and queues a new dialog for
    every refused attempt off its UI thread, so after a refusal nothing asks again until the user acts (Retry, Allow,
    Save): no timer, and no attempt at all while the plugin knows the address was refused this session."""

    def setUp(self):
        for obj, name, value in ((connection, "RETRY_FIRST", 0.01), (connection, "RETRY_MAX", 0.02),
                                 (connection.rinkhals, "probe", lambda host, port: None)):   # no network
            p = mock.patch.object(obj, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_a_refusal_waits_for_retry_and_retry_tries_once(self):
        calls = []

        def fetch(host, port=18910):
            calls.append(host)
            raise PermissionError("audit: socket.getaddrinfo refused")
        conn, _ = new_conn(self, fetch=fetch)
        conn.start()
        self.assertTrue(ts.wait(lambda: conn.failures == 1, 5))
        time.sleep(0.4)   # 20 retry periods or more
        self.assertEqual(len(calls), 1)
        self.assertTrue(conn.denied)
        self.assertTrue(conn.held)
        self.assertEqual(conn.next_try, 0.0)   # the page shows no countdown
        self.assertIn("has not let kobracontrol reach %s" % HOST, conn.error)
        conn.retry()   # the user's Retry: exactly one attempt, then it waits again
        self.assertTrue(ts.wait(lambda: conn.failures == 2, 5))
        time.sleep(0.4)
        self.assertEqual(len(calls), 2)

    def test_retry_after_a_yes_connects(self):
        answers = [PermissionError("audit: refused")]

        def fetch(host, port=18910):
            if answers:
                raise answers.pop()
            return CREDS
        conn, _ = new_conn(self, fetch=fetch)
        with mock.patch.object(kobra, "Printer", FakePrinter):
            conn.start()
            self.assertTrue(ts.wait(lambda: conn.failures == 1, 5))
            conn.retry()
            self.assertTrue(ts.wait(lambda: conn.connected, 5))
        self.assertFalse(conn.denied)
        self.assertEqual(conn.error, "")

    def test_an_offline_printer_is_still_retried_on_a_timer(self):
        calls = []

        def fetch(host, port=18910):
            calls.append(host)
            raise kobra.KobraError("timed out", code="unreachable")
        conn, _ = new_conn(self, fetch=fetch)
        conn.start()
        self.assertTrue(ts.wait(lambda: len(calls) >= 4, 5))
        self.assertFalse(conn.held)
        self.assertFalse(conn.denied)

    def test_an_address_refused_this_session_is_not_tried(self):
        calls, refused = [], {HOST}
        conn, _ = new_conn(self, fetch=lambda host, port=18910: calls.append(host) or CREDS, refused=refused)
        with mock.patch.object(kobra, "Printer", FakePrinter):
            conn.start()
            self.assertTrue(ts.wait(lambda: conn.failures == 1, 5))
            self.assertEqual(calls, [])   # no lookup, so no dialog queued by OrcaSlicer
            self.assertTrue(conn.denied)
            self.assertTrue(conn.held)
            self.assertIn("has not let kobracontrol reach %s" % HOST, conn.error)
            conn.retry()   # Retry while still refused: no lookup either
            self.assertTrue(ts.wait(lambda: conn.failures == 2, 5))
            self.assertEqual(calls, [])
            refused.discard(HOST)   # Yes in a dialog shown on the UI thread
            conn.retry()
            self.assertTrue(ts.wait(lambda: conn.connected, 5))
        self.assertEqual(calls, [HOST])

    def test_save_onto_a_printer_whose_connection_waits_since_the_refusal_tries_it_again(self):
        """Save picks a printer whose connection waits since a No (the printer agent's, say) and OrcaSlicer's dialog got
        a Yes this time: it tries again now, not only at the next Retry. A target change without Save does not."""
        refused = {HOST}
        svc, _, _ = bare_service(self, refused=refused)
        conn = svc.connection(HOST)
        conn.add_listener(lambda c: None)   # the printer agent's: the connection stays while the tab looks elsewhere
        self.assertTrue(ts.wait(lambda: conn.failures == 1 and conn.held, 5))
        refused.discard(HOST)   # Yes on the UI thread
        svc.set_target(service.Target(HOST))
        time.sleep(0.2)
        self.assertEqual(conn.failures, 1)
        svc.set_target(service.Target("10.0.0.5"))
        svc.set_target(service.Target(HOST), retry=True)
        self.assertTrue(ts.wait(lambda: conn.failures >= 2, 5))   # no network here: tried, not refused
        self.assertFalse(conn.denied)
        self.assertIs(svc.connections[HOST], conn)

    def test_the_service_hands_its_refused_addresses_to_new_connections(self):
        refused = {HOST}
        svc, _, _ = bare_service(self, refused=refused)
        conn = svc.connection(HOST)
        self.assertIs(conn.refused, refused)
        self.assertTrue(ts.wait(lambda: conn.failures >= 1, 5))
        self.assertTrue(conn.denied)   # not "no network in this test": never fetched


class StopEndsTheLanStep(unittest.TestCase):
    """stop() gives up on its join after 3 s while the LAN step may still wait for the printer: whatever that step
    then returns, the stopped connection opens no session, tries nothing again and leaves nothing open."""

    def setUp(self):
        for obj, name, value in ((connection, "RETRY_FIRST", 0.01), (connection, "RETRY_MAX", 0.02),
                                 (connection.rinkhals, "probe", lambda host, port: None)):   # no network
            p = mock.patch.object(obj, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.printers = []
        test = self

        class Recording(FakePrinter):
            def __init__(self, creds, **kw):
                super().__init__(creds, **kw)
                self.connects = 0
                test.printers.append(self)

            def connect(self):
                self.connects += 1
                if test.on_connect:
                    test.on_connect()
                super().connect()
        self.on_connect = None
        p = mock.patch.object(kobra, "Printer", Recording)
        p.start()
        self.addCleanup(p.stop)

    def run_loop(self, conn):
        conn.start()
        conn._thread.join(5)
        self.assertFalse(conn._thread.is_alive())

    def test_a_lan_answer_after_stop_connects_nothing(self):
        gate, calls = threading.Event(), []

        def fetch(host, port=18910):
            calls.append(host)
            gate.wait(5)
            return CREDS
        conn, _ = new_conn(self, fetch=fetch)
        conn.start()
        self.assertTrue(ts.wait(lambda: calls, 5))
        stopper = threading.Thread(target=conn.stop)   # its join waits for the LAN step, as in a printer switch
        stopper.start()
        self.assertTrue(ts.wait(conn._stop.is_set, 5))
        gate.set()
        stopper.join(5)
        conn._thread.join(5)
        self.assertFalse(conn._thread.is_alive())
        self.assertEqual([p.connects for p in self.printers], [0] * len(self.printers))
        self.assertFalse(conn.connected)
        self.assertIsNone(conn.printer)
        conn.retry()   # a late Retry after stop never starts another attempt
        time.sleep(0.1)
        self.assertEqual(len(calls), 1)

    def test_without_stop_the_same_answer_connects(self):   # control case
        conn, _ = new_conn(self)
        conn.start()
        self.assertTrue(ts.wait(lambda: conn.connected, 5))
        self.assertEqual([p.connects for p in self.printers], [1])

    def test_stop_during_connect_leaves_no_session(self):
        conn, _ = new_conn(self)
        self.on_connect = conn.stop   # on the loop thread: no join, as when stop()'s join already gave up
        self.run_loop(conn)
        self.assertEqual([(p.connects, p.closed) for p in self.printers], [(1, True)])
        self.assertFalse(conn.connected)

    def test_stop_after_the_last_look_leaves_no_session(self):
        """stop() reads no printer while _open notes the certificate (self.printer not set yet): the loop closes it."""
        pins = mock.Mock()
        conn, _ = new_conn(self, pins=pins)
        pins.check.side_effect = lambda key, fingerprint: conn.stop()
        self.run_loop(conn)
        self.assertEqual([(p.connects, p.closed) for p in self.printers], [(1, True)])
        self.assertFalse(conn.connected)

    def test_an_offline_answer_after_stop_tries_nothing_more(self):
        calls = []
        conn = None

        def fetch(host, port=18910):
            calls.append(host)
            conn.stop()   # stop while the request waits, then the printer does not answer
            raise kobra.KobraError("timed out", code="unreachable")
        conn, _ = new_conn(self, fetch=fetch)
        self.run_loop(conn)
        conn.retry()
        time.sleep(0.1)
        self.assertEqual((len(calls), self.printers), (1, []))


class ConnectionCertificateNote(unittest.TestCase):
    def test_pins_that_cannot_be_written_are_logged_and_the_certificate_still_noted(self):
        pins = mock.Mock()
        pins.check.side_effect = PermissionError(13, "Permission denied")
        conn, logs = new_conn(self, pins=pins)
        conn._note_certificate("fp-a")
        self.assertEqual(conn.server_cert, {"fingerprint": "fp-a", "changed_from": ""})
        self.assertTrue(any("could not be remembered" in line for line in logs))

    def test_reconnect_with_the_same_certificate_keeps_the_change_warning(self):
        conn, logs = new_conn(self)
        conn.server_cert = {"fingerprint": "fp-new", "changed_from": "fp-old"}
        conn._note_certificate("fp-new")
        self.assertEqual(conn.server_cert, {"fingerprint": "fp-new", "changed_from": "fp-old"})
        self.assertTrue(any("was fp-old, now fp-new" in line for line in logs))

    def test_no_fingerprint_clears_the_note(self):
        conn, _ = new_conn(self)
        conn.server_cert = {"fingerprint": "x", "changed_from": ""}
        conn._note_certificate("")
        self.assertIsNone(conn.server_cert)


class CameraUrl(unittest.TestCase):
    def test_malformed_stream_url_is_never_opened(self):
        logs = []
        view = {"connected": True, "camera_url": "http://[::1/live"}
        self.assertEqual(connection.camera_url_for(view, HOST, logs.append), "")
        self.assertEqual(connection.camera_url_for(view, HOST, logs.append), "")
        self.assertEqual(len(logs), 2)   # no `logged` set: each refusal is logged

    def test_stream_on_the_printer_is_returned_case_insensitively(self):
        view = {"connected": True, "camera_url": "http://PRINTER.local:8080/flv"}
        self.assertEqual(connection.camera_url_for(view, "printer.LOCAL"), "http://PRINTER.local:8080/flv")

    def test_only_stream_schemes_are_returned(self):
        """Review r4 (Gemini): file:// or smb:// on the printer's own address went to OrcaSlicer's player."""
        for url in ("file://%s/etc/passwd" % HOST, "smb://%s/share" % HOST):
            self.assertEqual(connection.camera_url_for({"connected": True, "camera_url": url}, HOST), "")
        self.assertTrue(connection.camera_url_for({"connected": True, "camera_url": "rtsp://%s/s" % HOST}, HOST))

    def test_offline_view_has_no_stream(self):
        self.assertEqual(connection.camera_url_for({"connected": False, "camera_url": "http://h/x"}, "h"), "")


class FindCertificate(unittest.TestCase):
    def test_no_storage_folder(self):
        with self.assertRaises(certs.CertError):
            connection.find_and_save_certificate("")

    def test_missing_path(self):
        with self.assertRaises(ValueError):
            connection.find_and_save_certificate(_tmpdir(self), os.path.join(_tmpdir(self), "nope"))

    def test_denied_file_says_to_allow_it(self):
        d = _tmpdir(self)
        path = os.path.join(d, "lib.dll")
        open(path, "wb").close()
        with mock.patch.object(connection, "open", create=True, side_effect=PermissionError(1, "denied")):
            with self.assertRaises(certs.CertError) as cm:
                connection.find_and_save_certificate(d, path)
        self.assertIn("did not let kobracontrol read", str(cm.exception))

    def test_denied_folder_says_to_allow_it(self):
        d = _tmpdir(self)
        with mock.patch.object(os, "listdir", side_effect=PermissionError(1, "denied")):
            with self.assertRaises(certs.CertError):
                connection.find_and_save_certificate(d, d)

    def test_default_locations_are_searched_and_the_find_is_saved(self):
        d = os.path.join(_tmpdir(self), "store")
        found = SimpleNamespace(cert_pem="C", key_pem="K", source="/Applications/x")
        with mock.patch.object(certs, "default_locations", return_value=["/a"]), \
                mock.patch.object(certs, "find", return_value=found) as find, \
                mock.patch.object(certs, "save") as save:
            self.assertIs(connection.find_and_save_certificate(d), found)
        find.assert_called_once_with(["/a"], workdir=d)
        save.assert_called_once_with(d, "C", "K")
        self.assertTrue(os.path.isdir(d))
        if os.name != "nt":
            self.assertEqual(os.stat(d).st_mode & 0o777, 0o700)


# ---------------------------------------------------------------------------------------------- locating.py

class LocHost(locating.LocatingMixin):
    def __init__(self, probe=None, search=lambda: [], granted=None, addresses_path=None):
        self.lock, self.http_port, self.closed = threading.RLock(), 18910, False
        self.target, self.generation, self.connections, self.pins = None, 1, {}, None
        self.logs, self.published, self.released, self.notices, self.conns = [], [], [], [], []
        self.resets, self.cameras_stopped = 0, 0
        self.ledger = usage.Ledger()
        self._init_locating(addresses_path, search, probe, granted)

    def log(self, text):
        self.logs.append(text)

    def publish(self, msg):
        self.published.append(msg)

    def connection(self, host, **kw):
        self.conns.append((host, kw))

    def release(self, host):
        self.released.append(host)

    def stop_cameras(self):
        self.cameras_stopped += 1

    def _reset_printer_state(self):
        self.resets += 1

    def _notice(self, text, gen=None):
        self.notices.append(text)


def kx_info(ip, ident="SN1", name="KX"):
    return {"ip": ip, "name": name, "model": "Anycubic Kobra X", "id": ident}


class Locating(unittest.TestCase):
    def test_closed_service_starts_no_locate_thread(self):
        h = LocHost()
        h.closed = True
        h._start_locate(h.generation)
        self.assertEqual(h._locators, [])

    def test_locate_without_a_target_or_with_an_address_in_settings_searches_nothing(self):
        searched = []
        h = LocHost(search=lambda: searched.append(1) or [])
        h._locate(h.generation)                 # nothing selected
        h.target = service.Target("10.0.0.5")   # the address set in Settings is used as given
        h._locate(h.generation)
        h.target = service.Target("")
        h._locate(h.generation - 1)             # an older selection
        self.assertEqual((searched, h.conns, h.locate_error), ([], [], None))

    def test_search_result_for_an_older_printer_is_not_shown(self):
        h = LocHost()
        h.target = service.Target("", preset_host="")

        def search():
            h.generation += 1   # the user picked another printer while the search ran
            return [("10.0.0.9", {})]
        h.search = search
        h.probe = lambda ip: (_ for _ in ()).throw(kobra.KobraError("not a printer"))
        h._locate(1)
        self.assertIsNone(h.locate_error)
        self.assertIn("10.0.0.9", h._rejected)

    def test_unreadable_pin_store_leaves_no_pin_to_enforce(self):
        h = LocHost()
        h.pins = mock.Mock()
        h.pins.get.side_effect = OSError("disk gone")
        h.target = service.Target("")
        h._use_address(1, locate.Found("10.0.0.5", "discovered", identity="SN1"))
        self.assertEqual(h.conns, [("10.0.0.5", {"origin": locating.ORIGIN_TEXT["discovered"], "expect_fp": "",
                                                 "identity": "SN1"})])

    def test_address_found_for_an_older_selection_is_dropped(self):
        h = LocHost()
        h.target = service.Target("")
        h._use_address(0, locate.Found("10.0.0.5", "discovered"))
        self.assertEqual(h.conns, [])
        self.assertEqual(h.target.host, "")

    def test_allow_keeps_going_when_the_permission_check_fails_for_another_reason(self):
        h = LocHost(probe=lambda ip: (_ for _ in ()).throw(kobra.KobraError("no /info")))
        h.target = service.Target("")
        h.locate_error = locate.NotFound("offer", [{"ip": "192.168.1.20"}, {"ip": "192.168.1.21"}])
        asked = []

        def ask(host):
            asked.append(host)
            raise (OSError("no route") if host.endswith("20") else PermissionError("refused"))
        h._ask_orcaslicer = ask
        out = h.allow(["192.168.1.20", "192.168.1.21", "8.8.8.8"], user=True)
        h._join_locators(2.0)
        self.assertEqual(out, {"allowed": ["192.168.1.20"], "refused": ["192.168.1.21"]})
        self.assertEqual(asked, ["192.168.1.20", "192.168.1.21"])   # 8.8.8.8 was never offered: not asked
        self.assertIn("192.168.1.21", h._rejected)
        self.assertIsInstance(h.locate_error, locate.NotFound)    # the adopt's probe failed: said so
        self.assertIn("no /info", str(h.locate_error))

    def test_allow_without_a_click_asks_nothing(self):
        h = LocHost()
        h.locate_error = locate.NotFound("offer", [{"ip": "192.168.1.20"}])
        self.assertEqual(h.allow(["192.168.1.20"]), {"allowed": [], "refused": []})
        self.assertEqual(h.allow("192.168.1.20", user=True), {"allowed": [], "refused": []})   # not a list

    def test_failed_adopt_for_an_older_selection_sets_no_error(self):
        h = LocHost(probe=lambda ip: (_ for _ in ()).throw(kobra.KobraError("gone")))
        h.target = service.Target("")
        h._adopt(0, "10.0.0.5")
        self.assertIsNone(h.locate_error)

    def test_adopt_for_an_older_selection_uses_nothing(self):
        h = LocHost(probe=lambda ip: kx_info(ip))
        h.target = service.Target("")
        h._adopt(0, "10.0.0.5")
        self.assertEqual(h.conns, [])

    def test_address_that_cannot_be_remembered_is_logged(self):
        h = LocHost()
        h.addresses = mock.Mock()
        h.addresses.put.side_effect = PermissionError(13, "read-only")
        h._record("preset", "10.0.0.5", "SN1", "fp")
        self.assertTrue(any("was not remembered" in line for line in h.logs))

    def test_printer_lost_during_a_tracked_print_is_not_searched_for(self):
        h = LocHost()
        h.target = service.Target("", preset_key="p", preset_agent="kobracontrol")
        h.target.host = "10.0.0.5"
        h.ledger.add(usage.Job("10.0.0.5", "a.gcode", {0: 1.0}))
        h.located_at = time.monotonic() - locating.RELOCATE_EVERY - 1
        h._start_locate = mock.Mock()
        h._relocate_if_lost(SimpleNamespace(host="10.0.0.5"))
        h._start_locate.assert_not_called()
        self.assertTrue(any("was printing when it stopped answering" in n for n in h.notices))

    def test_wait_located_without_a_target(self):
        with self.assertRaises(kobra.KobraError):
            LocHost().wait_located(0)

    def test_wait_located_times_out_while_still_searching(self):
        h = LocHost()
        h.target = service.Target("")
        with self.assertRaises(kobra.KobraError) as cm:
            h.wait_located(0)
        self.assertIn("still searching", str(cm.exception))

    def test_search_again_without_a_target(self):
        with self.assertRaises(kobra.KobraError):
            LocHost().cmd_search_printer()

    def test_search_again_with_an_address_in_settings_keeps_it(self):
        h = LocHost()
        h.target = service.Target("10.0.0.5")
        self.assertEqual(h.cmd_search_printer(), {"address": "10.0.0.5", "source": "override"})

    def test_search_again_finding_nothing_else_keeps_the_printer_in_use(self):
        h = LocHost(probe=lambda ip: (_ for _ in ()).throw(kobra.KobraError("no")))
        h.target = service.Target("", preset_host="10.0.0.5")
        h.target.host, h.target.source = "10.0.0.5", "preset"
        self.assertEqual(h.cmd_search_printer(), {"address": "10.0.0.5", "source": "preset"})
        self.assertIsNone(h.locate_error)

    def test_search_again_finding_the_printer_moved_answers_its_new_address(self):
        """Review r4 (Gemini): the move counted a new generation and the answer was address ""."""
        h = LocHost()
        h.target = service.Target("", preset_host="10.0.0.5")
        h.target.host, h.target.source = "10.0.0.5", "preset"

        def moved(gen, search_only=False):
            h.generation += 1
            h.target.host = "10.0.0.6"
        h._locate = moved
        self.assertEqual(h.cmd_search_printer()["address"], "10.0.0.6")

    def test_choosing_an_offered_printer_that_does_not_answer_raises(self):
        h = LocHost(probe=lambda ip: (_ for _ in ()).throw(kobra.KobraError("gone")))
        h.target = service.Target("")
        h.locate_error = locate.NotFound("offer", [{"ip": "10.0.0.5"}])
        with self.assertRaises(locate.NotFound) as cm:
            h.cmd_choose_printer("10.0.0.5")
        self.assertIn("gone", str(cm.exception))

    def test_joining_locators_skips_the_calling_thread(self):
        h = LocHost()
        h._locators.append(threading.current_thread())
        h._join_locators(0.01)   # joining the current thread would raise RuntimeError


# ---------------------------------------------------------------------------------------------- service.py

class ServiceLifecycle(unittest.TestCase):
    def test_close_releases_the_usage_owner_while_the_service_is_still_referenced(self):
        path = os.path.join(_tmpdir(self), "ledger.json")
        svc, _, _ = bare_service(self, ledger_path=path)
        owner = svc.ledger.store.owner_path(svc.ledger.owner)
        self.assertTrue(filelock.alive(owner))
        svc.close()
        svc.close()
        self.assertFalse(svc.tracker.is_alive())
        self.assertFalse(filelock.alive(owner))

    def test_slow_booking_keeps_its_owner_until_the_tracker_exits(self):
        entered, release = threading.Event(), threading.Event()
        calls = []

        class SlowSpoolman(FakeSm):
            def use_weight(self, sid, grams):
                calls.append((sid, grams))
                entered.set()
                if not release.wait(10):
                    raise AssertionError("booking was not released")

        path = os.path.join(_tmpdir(self), "ledger.json")
        svc, _, _ = bare_service(self, ledger_path=path, spoolman_factory=SlowSpoolman)
        owner = svc.ledger.store.owner_path(svc.ledger.owner)
        self.addCleanup(release.set)
        job = usage.Job(HOST, "part.gcode", {0: 2.0}, {0: 7}, spoolman_url="http://example.invalid")
        svc.ledger.add(job)
        svc.ledger.observe(HOST, "printing", job.path)
        attach(svc, FakeConn(view=base_view(state="finished", filename=job.path)))
        svc._changed.set()
        self.assertTrue(entered.wait(3))
        try:
            svc.close()   # its bounded join returns before the in-flight use finishes
            self.assertTrue(svc.tracker.is_alive())
            self.assertTrue(filelock.alive(owner))
            peer, _, _ = bare_service(self, ledger_path=path)
            self.assertEqual(peer.ledger.unconfirmed, [])
            self.assertEqual(peer.ledger.pending(), [])
        finally:
            release.set()
            svc.tracker.join(3)
        self.assertFalse(svc.tracker.is_alive())
        self.assertEqual(calls, [(7, 2.0)])
        self.assertEqual(svc.ledger.unconfirmed, [])
        self.assertFalse(filelock.alive(owner))

    def test_unreadable_ledger_is_set_aside_and_logged_at_start(self):
        d = _tmpdir(self)
        path = os.path.join(d, "ledger.json")
        with open(path, "w") as f:
            f.write("{not json")
        _, _, logs = bare_service(self, ledger_path=path)
        self.assertTrue(any("print ledger was unreadable" in line for line in logs))
        self.assertEqual(len([n for n in os.listdir(d) if n.startswith("ledger.json.bad-")]), 1)

    def test_no_connection_after_close(self):
        svc, _, _ = bare_service(self)
        svc.close()
        svc.close()   # twice is fine
        with self.assertRaises(kobra.KobraError):
            svc.connection(HOST)
        svc.set_target(service.Target(HOST))
        self.assertIsNone(svc.target)

    def test_cloud_printer_needs_the_cloud_turned_on(self):
        svc, _, _ = bare_service(self)
        with self.assertRaises(kobra.KobraError) as cm:
            svc.connection(cloud.HOST_PREFIX + "42")
        self.assertIn("Anycubic Cloud is off", str(cm.exception))

    def test_cloud_printer_gets_a_cloud_connection(self):
        svc, _, _ = bare_service(self)
        svc.cloud = object()
        fake = FakeConn(cloud.HOST_PREFIX + "42")
        svc.cloud_connection = lambda host: fake
        self.assertIs(svc.connection(cloud.HOST_PREFIX + "42"), fake)
        self.assertEqual(fake.listeners, [svc._on_change])
        self.assertIs(svc.connections[cloud.HOST_PREFIX + "42"], fake)

    def test_cloud_connection_factory_builds_a_cloud_connection(self):
        svc, _, _ = bare_service(self)
        with mock.patch.object(cloud, "CloudConnection", return_value="cc") as cc:
            self.assertEqual(svc.cloud_connection("cloud:1"), "cc")
        cc.assert_called_once_with("cloud:1", None, svc.log)

    def test_clear_target_without_one_changes_nothing(self):
        svc, _, _ = bare_service(self)
        gen = svc.generation
        svc.clear_target()
        self.assertEqual(svc.generation, gen)

    def test_clear_target_drops_the_file_details_of_that_printer(self):
        svc, _, _ = bare_service(self)
        attach(svc, FakeConn())
        svc._details = {"a.gcode": {"x": 1}}
        svc.clear_target()
        self.assertEqual(svc._details, {})
        self.assertIsNone(svc.target)

    def test_spooler_lookups_survive_a_broken_presence_file(self):
        svc, _, _ = bare_service(self)
        self.assertFalse(svc._spooler_books())
        self.assertEqual(svc._spooler_origin(), "")
        svc.peers = mock.Mock()
        svc.peers.spooler.side_effect = ValueError("bad json")
        self.assertFalse(svc._spooler_books())
        self.assertEqual(svc._spooler_origin(), "")

    def test_spooler_booking_turns_usage_off_only_for_the_same_spoolman(self):
        t = service.Target(HOST, spoolman_url="http://box:7912", spoolman_report_usage=False)
        self.assertFalse(t.spoolman_report_usage)   # the setting is off
        t = service.Target(HOST, spoolman_url="http://BOX:7912/")
        t.spooler_origin, t.spooler_books = (lambda: "http://box:7912"), (lambda: True)
        self.assertFalse(t.spoolman_report_usage)
        t.spooler_origin = lambda: "http://other:7912"
        self.assertTrue(t.spoolman_report_usage)

    def test_touch_asks_for_stock_and_leaves_the_camera_as_is(self):
        svc, _, _ = bare_service(self)
        svc.peers = mock.Mock()
        svc.touch(camera=True)
        svc.touch(stock=True)
        svc.peers.want_stock.assert_called_once_with(False)
        self.assertTrue(svc.camera_on)
        self.assertGreater(svc.lease_until, time.monotonic())
        svc.touch(hidden=True)
        self.assertEqual(svc.lease_until, 0.0)

    def test_frame_ack_reaches_the_camera(self):
        svc, _, _ = bare_service(self)
        svc.ack_frame()
        svc.video_ack()
        self.assertIn("ack", svc.camera.calls)
        self.assertIn("ack", svc.relay.calls)


class OpenFolder(unittest.TestCase):
    def test_missing_folder(self):
        with self.assertRaises(ValueError):
            service.open_folder("")
        with self.assertRaises(ValueError):
            service.open_folder(os.path.join(_tmpdir(self), "nope"))

    def test_windows_uses_startfile(self):
        d = _tmpdir(self)
        with mock.patch.object(sys, "platform", "win32"), \
                mock.patch.object(os, "startfile", create=True) as startfile:
            service.open_folder(d)
        startfile.assert_called_once_with(d)

    def test_macos_and_linux_use_their_openers(self):
        d = _tmpdir(self)
        for platform, opener in (("darwin", "open"), ("linux", "xdg-open")):
            with mock.patch.object(sys, "platform", platform), \
                    mock.patch.object(service.subprocess, "Popen") as popen:
                service.open_folder(d)
            self.assertEqual(popen.call_args[0][0], [opener, d])


class ServiceRun(unittest.TestCase):
    def reply(self, published, rid):
        return ts.wait(lambda: next((m for m in published if m.get("id") == rid), None), 5)

    def test_unexpected_error_in_a_command_is_logged_and_answered(self):
        svc, published, logs = bare_service(self)

        def explode():
            raise RuntimeError("kaboom")
        svc.cmd_explode = explode
        svc.submit("r1", "explode", {})
        self.assertEqual(self.reply(published, "r1")["error"], "explode failed: kaboom")
        self.assertTrue(any("explode failed: kaboom" in line and "Traceback" in line for line in logs))

    def test_close_from_a_command_on_the_worker_thread_does_not_join_itself(self):
        svc, published, logs = bare_service(self)

        def shutdown():
            svc.close()
            return "closed"
        svc.cmd_shutdown = shutdown
        svc.submit("r3", "shutdown", {})
        self.assertEqual(self.reply(published, "r3")["result"], "closed")
        self.assertTrue(svc.closed)
        svc.worker.join(2)
        self.assertFalse(svc.worker.is_alive())
        self.assertFalse(any("failed" in line for line in logs))

    def test_command_names_that_are_not_identifiers_are_unknown(self):
        svc, published, _ = bare_service(self)
        svc.submit("r2", "../etc", "not a dict")
        self.assertEqual(self.reply(published, "r2")["error"], "unknown command ../etc")

    def test_context_of_a_printer_no_longer_selected_is_stale(self):
        svc, _, _ = bare_service(self)
        conn = FakeConn()
        t = attach(svc, conn)
        with svc._bound((svc.generation - 1, conn, t, False)):
            with self.assertRaises(kobra.KobraError) as cm:
                svc._ctx()
        self.assertEqual(str(cm.exception), service.tr(service.STALE))
        with svc._bound((svc.generation, None, t, True)):
            with self.assertRaises(kobra.KobraError):
                svc._ctx()

    def test_notice_for_an_older_printer_is_dropped(self):
        svc, published, _ = bare_service(self)
        svc._notice("old", svc.generation - 1)
        svc._notice("now", svc.generation)
        self.assertEqual([m["text"] for m in published if m.get("type") == "notice"], ["now"])

    def test_no_result_is_an_error_unless_the_next_status_tells(self):
        svc, _, _ = bare_service(self)
        with self.assertRaises(kobra.NoResult):
            svc._answer({"ack": True}, "the thing")
        self.assertEqual(svc._answer({"ack": True}, "the thing", True), {"confirmed": False})


class ServiceCommands(unittest.TestCase):
    def setUp(self):
        self.svc, self.published, self.logs = bare_service(self)
        self.printer = mock.Mock()
        self.conn = FakeConn(view=ace_view(), printer=self.printer)
        self.target = attach(self.svc, self.conn)

    def call(self, cmd, **args):
        return self.svc.call(HOST, cmd, **args)

    def test_printer_not_connected_says_why(self):
        self.conn._connected = False
        self.conn.error = "no route to host"
        with self.assertRaises(kobra.KobraError) as cm:
            self.call("motors_off")
        self.assertEqual(str(cm.exception), "no route to host")
        with self.assertRaises(kobra.KobraError) as cm:
            self.svc.call(HOST, "set_light", on=True)
        self.assertEqual(str(cm.exception), "no route to host")

    def test_an_infinite_move_is_refused_not_clamped(self):
        """Neon review #9: "inf" passed the NaN check and was clamped to a real 50 mm jog."""
        for distance in (float("inf"), "-inf", "nan"):
            with self.subTest(distance=distance), self.assertRaises(ValueError):
                self.call("move", axis="x", distance=distance)
        self.printer.move_axis.assert_not_called()

    def test_cloud_printer_refuses_moves(self):
        self.conn._view = ace_view(transport="cloud")
        with self.assertRaises(kobra.KobraError) as cm:
            self.call("move", axis="x", distance=1)
        self.assertEqual(str(cm.exception), service.tr(cloud.NOT_ON_CLOUD))

    def test_resume_a_paused_print(self):
        self.conn._view = ace_view(state="paused", task_id="77")
        self.printer.resume_print.return_value = {"state": "done", "code": 200}
        self.assertEqual(self.call("resume"), {"confirmed": True})
        self.printer.resume_print.assert_called_once_with("77")

    def test_temperature_needs_a_value(self):
        with self.assertRaises(ValueError):
            self.call("set_temp")
        self.printer.set_idle_temperature.assert_not_called()

    def test_temperatures_are_clamped_to_the_model(self):
        self.printer.set_idle_temperature.return_value = True
        self.assertEqual(self.call("set_temp", nozzle=999, bed=-5), {"nozzle": 320, "bed": 0})

    def test_auto_feed_assist_without_an_ace(self):
        self.conn._view = base_view()
        with self.assertRaises(kobra.KobraError) as cm:
            self.call("assist", option="autoFeed", on=True)
        self.assertIn("no ACE", str(cm.exception))

    def test_unknown_home_axes(self):
        with self.assertRaises(ValueError):
            self.call("home", axes="x")
        self.printer.move_axis.assert_not_called()

    def test_motors_off_reports_a_dropped_connection(self):
        self.printer.disable_steppers.return_value = False
        with self.assertRaises(kobra.KobraError) as cm:
            self.call("motors_off")
        self.assertIn("nothing was sent", str(cm.exception))
        self.printer.disable_steppers.return_value = True
        self.assertTrue(self.call("motors_off"))

    def test_skip_objects_needs_names(self):
        for names in (None, [], [""], ["a", 3], "a"):
            with self.assertRaises(ValueError):
                self.call("skip_objects", names=names)
        self.printer.skip_objects.assert_not_called()

    def test_an_object_named_none_can_be_skipped_and_skipped_ones_are_not_sent_again(self):
        """KBR-044: None (no name) is dropped before str(); an object really named "None" stays; names already
        skipped are left out of the request."""
        self.conn._view = ace_view(state="printing", filename="a.gcode", job_id="run-1", skipped_objects=["A"])
        self.printer.file_details.return_value = {"objects_skip_parts": ["None", None, "", "A", {"name": None}]}
        self.assertEqual(self.call("objects")["objects"], ["None", "A"])
        self.printer.skip_objects.return_value = {"state": "done", "code": 200}
        with mock.patch.object(service.kobra, "check_reply"):
            self.call("skip_objects", names=["None", "A"])
            self.printer.skip_objects.assert_called_once_with(["None"])
            self.printer.skip_objects.reset_mock()
            self.assertEqual(self.call("skip_objects", names=["A"]), {"confirmed": True})
        self.printer.skip_objects.assert_not_called()

    def test_slot_edits_check_slot_material_and_colour(self):
        for slot, typ, colour in ((True, "PLA", "#FF0000"), ("1", "PLA", "#FF0000"), (99, "PLA", "#FF0000"),
                                  (0, "PLA!", "#FF0000"), (0, "", "#FF0000"), (0, "X" * 21, "#FF0000"),
                                  (0, "PLA", "red"), (0, "PLA", "#FF00")):
            with self.assertRaises(ValueError, msg=(slot, typ, colour)):
                self.call("slot_set", slot=slot, type=typ, colour=colour)
        self.printer.set_ams_slot_info.assert_not_called()
        self.printer.set_ams_slot_info.return_value = True
        self.assertTrue(self.call("slot_set", slot=1, type=" petg ", colour="00ff00"))
        self.printer.set_ams_slot_info.assert_called_once_with(0, 1, "PETG", [0, 255, 0])

    def test_retract_unloads_the_loaded_slot_whatever_slot_was_asked(self):
        view = ace_view()
        view["multi_color_box"][0]["loaded_slot"] = 1
        self.conn._view = view
        self.printer.feed_filament.return_value = True
        self.assertTrue(self.call("slot_retract", slot=3))
        self.printer.feed_filament.assert_called_once_with(0, 1, 2)

    def test_connect_retry_after_a_failed_search_searches_again(self):
        target = service.Target("", preset_host="10.0.0.5")
        with self.svc.lock:
            self.svc.target = target
            self.svc.locate_error = locate.NotFound("nothing")
        self.svc._start_locate = mock.Mock()
        self.svc.wait_located = mock.Mock(side_effect=kobra.KobraError("still searching"))
        with self.assertRaises(kobra.KobraError):
            self.svc.cmd_connect(retry=True)
        self.svc._start_locate.assert_called_once_with(self.svc.generation)
        self.assertIsNone(self.svc.locate_error)


class ServiceMonitor(unittest.TestCase):
    def test_status_for_a_printer_without_connection_or_selection_is_not_sent(self):
        svc, published, _ = bare_service(self)
        svc._push_status(service.Target("10.9.9.9"), svc.generation)
        conn = FakeConn()
        t = attach(svc, conn)
        svc._push_status(t, svc.generation - 1)
        self.assertEqual([m for m in published if m.get("type") in ("status", "offline")], [])

    def test_video_error_refuses_the_stream_once(self):
        svc, _, logs = bare_service(self)
        conn = FakeConn(view=base_view(camera_url="http://%s:8080/flv" % HOST))
        attach(svc, conn)
        svc.video_error()
        svc.video_error()
        self.assertEqual(len([line for line in logs if "the page could not play the stream" in line]), 1)
        self.assertTrue(svc._refused("http://%s:8080/flv" % HOST))

    def test_a_stuck_player_refuses_the_stream_once_for_the_camera_session(self):
        svc, _, logs = bare_service(self)
        conn = FakeConn(view=base_view(camera_url="http://%s:8080/flv" % HOST))
        attach(svc, conn)
        svc.touch(camera=True, mse=True)
        svc.video_error(stuck=True)
        svc.video_error(stuck=True)
        svc._on_frame(b"\xff\xd8jpeg")
        svc._on_frame(b"\xff\xd8jpeg")
        self.assertEqual([line for line in logs if "could not play" in line],
                         ["kobracontrol camera: the page could not play the stream; not using the built-in player or "
                          "ffmpeg's H.264 copy for 60 s",
                          "kobracontrol camera: ffmpeg shows the stream the page could not play; not using the built-in "
                          "player or ffmpeg's H.264 copy for this camera session"])

    def test_frame_is_published_as_a_data_url(self):
        svc, published, _ = bare_service(self)
        svc._on_frame(b"\xff\xd8jpeg")
        self.assertEqual(published[-1], {"type": "frame",
                                         "image": "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8jpeg").decode()})

    def test_relay_errors_other_than_unsupported_reach_the_page(self):
        svc, published, _ = bare_service(self)
        svc.requirements.mark_missing = mock.Mock()
        svc._on_relay_error("broken", "stream ended")
        svc.requirements.mark_missing.assert_not_called()
        self.assertEqual(published[-1], {"type": "camera_error", "reason": "broken", "error": "stream ended"})
        svc._on_camera_error("no_ffmpeg", "ffmpeg gone")
        svc.requirements.mark_missing.assert_called_once_with("ffmpeg")

    def test_feed_ack_without_a_session_sends_nothing_and_is_not_repeated(self):
        svc, _, _ = bare_service(self)
        view = base_view(multi_color_box=[{"id": 0, "feed_status": {"current_status": 10, "slot_index": 1}}])
        conn = FakeConn(view=view, printer=None)
        with mock.patch.object(service, "FEED_ACK_DELAY", 0.0):
            svc._feed_ack(conn, view)
            self.assertTrue(svc._feed_acks[HOST][0]["sent"])
            conn.printer = mock.Mock()
            svc._feed_ack(conn, view)   # the same event: already handled
        conn.printer.feed_filament.assert_not_called()

    def test_tracker_retries_pending_bookings_once_a_minute(self):
        offset = [0.0]
        real = time.monotonic
        fake_time = SimpleNamespace(monotonic=lambda: real() + offset[0], time=time.time, sleep=time.sleep)
        patcher = mock.patch.object(service, "time", fake_time)
        patcher.start()
        self.addCleanup(patcher.stop)
        svc, _, _ = bare_service(self)
        called = threading.Event()
        svc.retry_due = called.set
        offset[0] = 120.0
        svc._changed.set()
        self.assertTrue(called.wait(5))


class ServiceFollowSlots(unittest.TestCase):
    """spoolman_auto: a slot whose filament changed gets the closest spool."""

    def setUp(self):
        self.svc, self.published, self.logs = bare_service(self)
        self.conn = FakeConn(view=ace_view())
        self.target = attach(self.svc, self.conn, spoolman_url="http://sm.invalid")
        self.slot = {"global_index": 0, "status": 5, "type": "PLA", "color": [255, 0, 0]}
        self.svc._changed_slots = lambda conn: ({0: self.slot}, [0], set())
        self.other = FakeConn(host="10.0.0.99", view=ace_view())
        self.svc.connections[self.other.host] = self.other

    def notices(self):
        return [m["text"] for m in self.published if m.get("type") == "notice"]

    def test_another_printers_slot_moves_the_link_from_the_old_spool(self):
        FakeSm.spools_data = [raw_spool(1, "PETG", "0000FF", location="Anycubic Kobra X S1"), raw_spool(2)]
        self.svc._follow_one(self.svc.generation, self.other, self.target, False)
        self.assertEqual(FakeSm.calls, [(2, "Anycubic Kobra X S1"), (1, "")])
        self.assertEqual(self.notices(), ["Anycubic Kobra X: S1 now uses the Spoolman spool V Red"])

    def test_slot_already_linked_to_a_matching_spool_is_kept(self):
        FakeSm.spools_data = [raw_spool(1, location="Anycubic Kobra X S1"), raw_spool(2)]
        self.svc._follow_one(self.svc.generation, self.other, self.target, False)
        self.assertEqual(FakeSm.calls, [])

    def test_a_slot_that_changed_colour_moves_to_the_matching_spool(self):
        """Review round 3: the keep-the-link cutoff stayed 60 (redmean) after match_score moved to delta_e, so a slot
        changed from blue to red PLA (delta_e 52.9) kept its blue spool though a red one was there."""
        FakeSm.spools_data = [raw_spool(1, colour="0000FF", location="Anycubic Kobra X S1", name="Blue"), raw_spool(2)]
        self.svc._follow_one(self.svc.generation, self.other, self.target, False)
        self.assertEqual(FakeSm.calls, [(2, "Anycubic Kobra X S1"), (1, "")])

    def test_spoolman_down_is_a_notice_not_a_crash(self):
        FakeSm.fail = "spools"
        self.svc._follow_one(self.svc.generation, self.other, self.target, False)
        self.assertEqual(self.notices(), ["Anycubic Kobra X: Spoolman: " + sm.user_reason(sm.SpoolmanError("x", "unreachable"))])
        self.assertTrue(any("auto-link on 10.0.0.99 failed" in line for line in self.logs))

    def test_selected_printer_binds_through_the_tab(self):
        FakeSm.spools_data = [raw_spool(5)]
        self.svc._follow_one(self.svc.generation, self.conn, self.target, True)
        self.assertEqual(self.svc.bindings, {0: 5})
        self.assertEqual(FakeSm.calls, [(5, "Anycubic Kobra X S1")])


class ServiceSpoolman(unittest.TestCase):
    def setUp(self):
        self.svc, self.published, self.logs = bare_service(self)
        self.conn = FakeConn(view=ace_view())
        self.target = attach(self.svc, self.conn, spoolman_url="http://sm.invalid")

    def bound(self, gen=None):
        return self.svc._bound((self.svc.generation if gen is None else gen, self.conn, self.target, True))

    def test_relink_with_spoolman_down_moves_nothing(self):
        FakeSm.fail = "connect"
        self.assertEqual(self.svc.relink_renamed("http://sm.invalid", {"Old": "New"}), 0)
        self.assertTrue(any("not moved to the new printer name" in line for line in self.logs))

    def test_relink_moves_the_renamed_printers_links(self):
        FakeSm.spools_data = [raw_spool(3, location="Old S2"), raw_spool(4, location="Other S1")]
        self.assertEqual(self.svc.relink_renamed("http://sm.invalid", {"Old": "New", "Same": "same"}), 1)
        self.assertEqual(FakeSm.calls, [(3, "New S2")])

    def test_relink_without_an_address_or_a_real_rename(self):
        self.assertEqual(self.svc.relink_renamed("", {"Old": "New"}), 0)
        self.assertEqual(self.svc.relink_renamed("http://x", {"A": " a "}), 0)

    def test_list_read_for_a_printer_no_longer_selected_is_dropped(self):
        FakeSm.spools_data = [raw_spool(1)]
        real = FakeSm.spools

        def spools(this):
            self.svc.generation += 1
            return real(this)
        with mock.patch.object(FakeSm, "spools", spools), self.bound():
            with self.assertRaises(kobra.KobraError):
                self.svc.cmd_spools()
        self.assertEqual(self.svc.spools, [])

    def test_spoolman_address_changed_during_a_read_never_keeps_the_old_servers_ids(self):
        """Review r3 (GPT): a slow read from server A answered after Settings saved server B's address (same printer,
        same generation) and its ids stood for B's spools; a link then wrote A's spool id on B."""
        lists = {"http://a.invalid": [raw_spool(1, name="A one")], "http://b.invalid": [raw_spool(2, name="B two")]}
        new = service.Target(self.conn.host, spoolman_url="http://b.invalid")
        new.spooler_origin, new.spooler_books = self.svc._spooler_origin, self.svc._spooler_books
        self.target = attach(self.svc, self.conn, spoolman_url="http://a.invalid")
        self.svc.spools = [sm.spool_view(raw_spool(1))]

        def spools(this):
            if this.url == "http://a.invalid":
                with self.svc.lock:   # Settings > Spoolman saved meanwhile: the same printer, another server
                    self.svc.target = new
            return [dict(x) for x in lists[this.url]]
        with mock.patch.object(FakeSm, "spools", spools), self.bound():
            out = self.svc.cmd_spools()
        self.assertEqual([x["id"] for x in out["spools"]], [2])
        self.assertEqual([x["id"] for x in self.svc.spools], [2])
        self.svc.target = self.target
        self.svc.spools = [sm.spool_view(raw_spool(1))]
        self.svc.set_target(new)   # Save itself drops the old server's list: a link re-reads the new one first
        self.assertEqual(self.svc.spools, [])

    def test_a_bind_or_unbind_that_ends_after_a_server_change_leaves_the_new_list_alone(self):
        """Review r5 (Codex): a slow bind on server A ended after Settings saved server B and B's list was read; it
        wrote A's locations into B's list and kept that list as A's."""
        new = service.Target(self.conn.host, spoolman_url="http://b.invalid")
        new.spooler_origin, new.spooler_books = self.svc._spooler_origin, self.svc._spooler_books
        b_list = [sm.spool_view(raw_spool(2, location="Anycubic Kobra X S4", name="B two"))]
        real = FakeSm.set_location
        for call in (lambda: self.svc.cmd_bind(0, 2), lambda: self.svc.cmd_unbind(0)):
            with self.subTest(call=call):
                self.target = attach(self.svc, self.conn, spoolman_url="http://a.invalid")
                FakeSm.spools_data = [raw_spool(2, location="Anycubic Kobra X S1")]
                self.svc.spools, self.svc.bindings = [sm.spool_view(raw_spool(2, location="Anycubic Kobra X S1"))], {0: 2}
                self.svc._spool_cache = None

                def set_location(this, sid, loc):
                    with self.svc.lock:   # Settings > Spoolman saved meanwhile, and B's list read
                        self.svc.target, self.svc.spools = new, list(b_list)
                    return real(this, sid, loc)
                with mock.patch.object(FakeSm, "set_location", set_location), self.bound():
                    call()
                self.assertEqual(self.svc.spools, b_list)
                self.assertNotEqual((self.svc._spool_cache or {}).get("spools"), b_list)

    def test_a_bind_or_unbind_begun_before_a_server_change_sends_nothing(self):
        """Review r6 (AGY): Settings saved server B (same printer, same generation) while a bind on server A connected,
        or before an unbind took the lock; it then read B's links, wrote A's spool id into them and unlinked B's spool
        id on server A."""
        new = service.Target(self.conn.host, spoolman_url="http://b.invalid")
        new.spooler_origin, new.spooler_books = self.svc._spooler_origin, self.svc._spooler_books
        b_list = [sm.spool_view(raw_spool(99, location="Anycubic Kobra X S1", name="B"))]

        def switch():
            with self.svc.lock:   # Settings > Spoolman saved meanwhile, and B's list read
                self.svc.target, self.svc.spools, self.svc.bindings = new, list(b_list), {0: 99}
        real_sm, real_ctx = self.svc._spoolman, self.svc._ctx

        def spoolman(target):
            out = real_sm(target)
            switch()
            return out

        def ctx():
            out = real_ctx()
            switch()
            return out
        for name, hook, call in (("bind", ("_spoolman", spoolman), lambda: self.svc.cmd_bind(0, 5)),
                                 ("unbind", ("_ctx", ctx), lambda: self.svc.cmd_unbind(0))):
            with self.subTest(name):
                self.target = attach(self.svc, self.conn, spoolman_url="http://a.invalid")
                FakeSm.calls = []
                self.svc.spools = [sm.spool_view(raw_spool(5)), sm.spool_view(raw_spool(7, location="Anycubic Kobra X S1"))]
                self.svc.bindings = {0: 7}
                with mock.patch.object(self.svc, hook[0], hook[1]), self.bound():
                    with self.assertRaises(kobra.KobraError):
                        call()
                self.assertEqual(FakeSm.calls, [])
                self.assertEqual(self.svc.bindings, {0: 99})
                self.assertEqual(self.svc._binds, 0)

    def test_list_read_during_a_bind_keeps_the_binds_links(self):
        FakeSm.spools_data = [raw_spool(1, location="Anycubic Kobra X S3")]
        self.svc.bindings = {0: 9}
        self.svc._binds = 1
        with self.bound():
            out = self.svc.cmd_spools()
        self.assertEqual(out["bindings"], {"0": 9})

    def test_links_for_the_agent(self):
        FakeSm.spools_data = [raw_spool(1, location="Anycubic Kobra X S2")]
        spools, links = self.svc.links_for(service.Target(HOST, spoolman_url="http://sm.invalid"))
        self.assertEqual([s["id"] for s in spools], [1])
        self.assertEqual(links, {1: 1})
        self.assertEqual(self.svc.links_for(service.Target(HOST)), ([], {}))

    def test_bind_rejects_odd_slots_and_spools(self):
        for slot, sid in ((True, 1), (-1, 1), ("0", 1), (0, 0), (0, True), (0, "1")):
            with self.assertRaises(ValueError, msg=(slot, sid)), self.bound():
                self.svc.cmd_bind(slot, sid)
        with self.assertRaises(ValueError) as cm, self.bound():
            self.svc.cmd_bind(0, 404)
        self.assertIn("not found", str(cm.exception))

    def test_bind_unlinks_every_other_spool_on_the_slot(self):
        FakeSm.spools_data = [raw_spool(1, location="Anycubic Kobra X S1"), raw_spool(2)]
        with self.bound():
            self.svc.cmd_spools()
            out = self.svc.cmd_bind(0, 2)
        self.assertEqual(out["bindings"], {"0": 2})
        self.assertTrue(out["link_token"])
        self.assertEqual(FakeSm.calls, [(2, "Anycubic Kobra X S1"), (1, "")])

    def test_undo_rechecks_the_link_on_the_server_and_rejects_stale_receipts(self):
        FakeSm.spools_data = [raw_spool(2), raw_spool(5)]
        with self.bound():
            token = self.svc.cmd_bind(0, 2)["link_token"]
            self.assertNotIn("sm.invalid", token)
            FakeSm.calls.clear()
            FakeSm.spools_data[0]["location"] = ""
            FakeSm.spools_data[1]["location"] = "Anycubic Kobra X S1"
            with self.assertRaises(ValueError):
                self.svc.cmd_unbind(0, link_token=token)
            self.assertEqual(FakeSm.calls, [])
            self.svc.cmd_spools()
            current = self.svc.cmd_unbind(0)["link_token"]
            FakeSm.calls.clear()
            FakeSm.spools_data[1]["location"] = "Other Kobra S4"
            with self.assertRaises(ValueError):
                self.svc.cmd_bind(0, 5, link_token=current)
            self.assertEqual(FakeSm.calls, [])
            FakeSm.spools_data[1]["location"] = ""
            self.svc.cmd_bind(0, 5, link_token=current)
            self.assertEqual(FakeSm.calls, [(5, "Anycubic Kobra X S1")])
            with self.assertRaises(ValueError):
                self.svc.cmd_unbind(0, link_token=token)
            self.assertEqual(len(FakeSm.calls), 1)

    def test_undo_expires_for_another_inherited_server_or_printer(self):
        FakeSm.spools_data = [raw_spool(5)]
        self.target.own_spoolman_url = ""
        self.target.spooler_origin = lambda: "http://a.invalid:8000"
        with self.bound():
            token = self.svc.cmd_bind(0, 5)["link_token"]
            self.target.spooler_origin = lambda: "http://a.invalid:8001"
            with self.assertRaises(ValueError):
                self.svc.cmd_unbind(0, link_token=token)
        self.target = attach(self.svc, self.conn, spoolman_url="http://a.invalid:8000")
        with self.bound(), self.assertRaises(ValueError):
            self.svc.cmd_unbind(0, link_token=token)
        self.assertEqual(FakeSm.calls, [(5, "Anycubic Kobra X S1")])

    def test_undo_a_replacement_restores_only_the_previous_spool(self):
        FakeSm.spools_data = [raw_spool(2), raw_spool(5, location="Anycubic Kobra X S1")]
        with self.bound():
            token = self.svc.cmd_bind(0, 2)["link_token"]
            FakeSm.calls.clear()
            with self.assertRaises(ValueError):
                self.svc.cmd_unbind(0, link_token=token)
            self.svc.cmd_bind(0, 5, link_token=token)
            self.assertEqual(FakeSm.calls, [(5, "Anycubic Kobra X S1"), (2, "")])

    def test_a_failed_bind_keeps_a_bind_made_meanwhile(self):
        """Neon review #11: a refused bind put back the whole links dict it saw first, wiping another slot's link made
        while it waited on Spoolman. Only its own slot is put back."""
        FakeSm.spools_data = [raw_spool(1), raw_spool(2), raw_spool(3, location="Anycubic Kobra X S1")]
        with self.bound():
            self.svc.cmd_spools()
        real = FakeSm.set_location

        def set_location(this, sid, loc):
            if sid == 1:   # while slot 0's bind waits on Spoolman, slot 1 is linked; then Spoolman refuses slot 0's
                FakeSm.set_location = real
                with self.bound():
                    self.svc.cmd_bind(1, 2)
                raise sm.SpoolmanError("Spoolman said HTTP 500", "rejected")
            return real(this, sid, loc)
        FakeSm.set_location = set_location
        self.addCleanup(setattr, FakeSm, "set_location", real)
        with self.assertRaises(sm.SpoolmanError), self.bound():
            self.svc.cmd_bind(0, 1)
        self.assertEqual(self.svc.bindings, {0: 3, 1: 2})

    def test_failed_bind_for_an_older_selection_leaves_the_links_alone(self):
        FakeSm.spools_data = [raw_spool(2)]
        with self.bound():
            self.svc.cmd_spools()
        self.svc.bindings = {3: 7}
        with self.bound(gen=self.svc.generation - 1):   # review r6: begun for an older selection, nothing is sent
            with self.assertRaises(kobra.KobraError):
                self.svc.cmd_bind(0, 2)
        self.assertEqual((FakeSm.calls, self.svc.bindings, self.svc._binds), ([], {3: 7}, 0))

        def set_location(this, sid, loc):   # the selection changes while Spoolman answers, then it refuses
            self.svc.generation += 1
            self.svc.bindings = {3: 7}
            raise sm.SpoolmanError("Spoolman said HTTP 500", "rejected")
        with mock.patch.object(FakeSm, "set_location", set_location), self.bound():
            with self.assertRaises(sm.SpoolmanError):
                self.svc.cmd_bind(0, 2)
        self.assertEqual(self.svc.bindings, {3: 7})
        self.assertEqual(self.svc._binds, 0)

    def test_unbind_of_an_empty_slot_writes_nothing(self):
        with self.bound():
            self.assertEqual(self.svc.cmd_unbind(2), {"bindings": {}})
        self.assertEqual(FakeSm.calls, [])

    def test_failed_unbind_restores_the_link(self):
        self.svc.bindings = {0: 5}
        FakeSm.fail = "set_location"
        with self.bound():
            with self.assertRaises(sm.SpoolmanError):
                self.svc.cmd_unbind(0)
        self.assertEqual(self.svc.bindings, {0: 5})

    def test_failed_unbind_for_an_older_selection_does_not_restore(self):
        self.svc.bindings = {0: 5}
        with self.bound(gen=self.svc.generation - 1):   # review r6: begun for an older selection, nothing is sent
            with self.assertRaises(kobra.KobraError):
                self.svc.cmd_unbind(0)
        self.assertEqual((FakeSm.calls, self.svc.bindings, self.svc._binds), ([], {0: 5}, 0))

        def set_location(this, sid, loc):   # the selection changes while Spoolman answers, then it refuses
            self.svc.generation += 1
            self.svc.bindings = {1: 8}
            raise sm.SpoolmanError("Spoolman said HTTP 500", "rejected")
        with mock.patch.object(FakeSm, "set_location", set_location), self.bound():
            with self.assertRaises(sm.SpoolmanError):
                self.svc.cmd_unbind(0)
        self.assertEqual(self.svc.bindings, {1: 8})   # the new selection's links, the old one's not put back
        self.assertEqual(self.svc._binds, 0)


class FakeAccount:
    def __init__(self, signed_in=True, printers=None, error=None):
        self.signed_in, self.email, self._printers, self.error = signed_in, "a@b.c", printers or [], error
        self.tokens, self.signed_out, self.expires = [], False, 0

    def login_url(self):
        return "https://uc.makeronline.com/login/oauth/authorize?state=s"

    def printers(self):
        if self.error:
            raise self.error
        return self._printers

    def sign_in(self, token):
        self.tokens.append(token)
        return self.email

    def sign_out(self):
        self.signed_out = True


class ServiceCloud(unittest.TestCase):
    def test_cloud_commands_need_the_cloud_on(self):
        svc, _, _ = bare_service(self)
        for cmd in (svc.cmd_cloud_find, svc.cmd_cloud_sign_out, svc.cmd_cloud_printers):
            with self.assertRaises(kobra.KobraError):
                cmd()
        with mock.patch.object(cloud, "slicer_dirs", side_effect=AssertionError("unexpected vendor lookup")):
            self.assertEqual(svc.cmd_cloud_state(), {"enabled": False, "signed_in": False, "expired": False, "email": "",
                                                     "can_import": False, "login_url": "", "expires": 0})

    def test_find_sign_in_from_the_slicer_logs(self):
        svc, _, _ = bare_service(self)
        svc.cloud = FakeAccount()
        with mock.patch.object(cloud, "find_slicer_token", side_effect=PermissionError("denied")):
            with self.assertRaises(kobra.KobraError) as cm:
                svc.cmd_cloud_find()
        self.assertIn("did not allow reading", str(cm.exception))
        with mock.patch.object(cloud, "find_slicer_token", return_value=""):
            with self.assertRaises(kobra.KobraError) as cm:
                svc.cmd_cloud_find()
        self.assertIn("No Anycubic sign-in was found", str(cm.exception))
        with mock.patch.object(cloud, "find_slicer_token", return_value="tok"):
            self.assertEqual(svc.cmd_cloud_find(), {"email": "a@b.c"})
        self.assertEqual(svc.cmd_cloud_sign_in(token="t2"), {"email": "a@b.c"})
        self.assertEqual(svc.cloud.tokens, ["tok", "t2"])
        self.assertEqual(svc.cmd_cloud_sign_out(), {})
        self.assertTrue(svc.cloud.signed_out)
        with mock.patch.object(cloud, "slicer_dirs", side_effect=AssertionError("unexpected vendor lookup")):
            self.assertEqual(svc.cmd_cloud_state(), {"enabled": True, "signed_in": True, "expired": False, "email": "a@b.c",
                                                     "can_import": True, "login_url": "https://uc.makeronline.com/login/oauth/authorize?state=s",
                                                     "expires": 0})

    def test_cloud_printer_list_names_models_and_flags(self):
        svc, _, _ = bare_service(self)
        svc.cloud = FakeAccount(printers=[
            {"id": 42, "name": "Shop", "machine_type": "20030", "device_status": 1, "is_printing": 2},
            {"id": None, "name": None, "machine_type": "99999", "device_status": "0", "is_printing": "1"}])
        self.assertEqual(svc.cmd_cloud_printers(), [
            {"id": "42", "name": "Shop", "model": "Anycubic Kobra X", "online": True, "printing": True},
            {"id": "", "name": "", "model": "99999", "online": False, "printing": False}])

    def test_found_printers_survive_a_failed_search_and_a_failed_cloud(self):
        d = _tmpdir(self)

        def search():
            raise OSError("multicast refused")
        svc, _, logs = bare_service(self, addresses_path=os.path.join(d, "addresses.json"), search=search)
        svc.addresses.put("p", "10.0.0.12", "SN12", "ab12")
        svc.addresses.put("q", "10.0.0.8", "SN8", "ab08")
        attach(svc, FakeConn(host="10.0.0.8"))
        svc.cloud = FakeAccount(error=kobra.KobraError("cloud down"))
        self.assertEqual(sorted(svc.cmd_printers_found(), key=lambda p: p["host"]),
                         [{"host": "10.0.0.12", "name": "", "cloud": ""}, {"host": "10.0.0.8", "name": "", "cloud": ""}])
        self.assertEqual(svc.cmd_printers_found()[0]["host"], "10.0.0.8")   # the one in use first
        self.assertTrue(any("printer search failed (multicast refused)" in line for line in logs))
        self.assertTrue(any("cloud printer list failed (cloud down)" in line for line in logs))

    def test_found_printers_leave_out_a_cloud_printer_in_use(self):
        svc, _, _ = bare_service(self)
        svc.cloud = FakeAccount(signed_in=False)
        attach(svc, FakeConn(host=cloud.HOST_PREFIX + "9"))
        self.assertEqual(svc.cmd_printers_found(), [])

    def test_found_printers_list_cloud_ones_by_id(self):
        svc, _, _ = bare_service(self, search=lambda: [("10.0.0.3", {}), ("10.0.0.3", {})])
        svc.cloud = FakeAccount(printers=[{"id": 7, "name": "", "machine_type": "20024"}])
        self.assertEqual(svc.cmd_printers_found(), [{"host": "10.0.0.3", "name": "", "cloud": ""},
                                                    {"host": "", "name": "Anycubic Kobra 3", "cloud": "7"}])

    def test_checkup_reports_a_cloud_list_failure(self):
        svc = SimpleNamespace(cloud=FakeAccount(), cmd_cloud_printers=mock.Mock(side_effect=PermissionError("no")))
        self.assertEqual(checkup.cloud_check(svc), [checkup.result("cloud", checkup.FAIL, "denied", "no")])
        svc.cmd_cloud_printers.side_effect = kobra.KobraError("timeout")
        self.assertEqual(checkup.cloud_check(svc)[0]["reason"], "unreachable")


class ServiceCertificate(unittest.TestCase):
    def test_found_certificate_retries_every_connection(self):
        svc, _, _ = bare_service(self)
        a, b = FakeConn(host="10.0.0.1"), FakeConn(host="10.0.0.2")
        svc.connections.update({a.host: a, b.host: b})
        found = SimpleNamespace(source="/Applications/AnycubicSlicerNext.app")
        with mock.patch.object(service, "find_and_save_certificate", return_value=found) as find:
            self.assertEqual(svc.cmd_find_certificate(path="/x"), {"found": True, "source": found.source})
        find.assert_called_once_with(svc.cert_dir, "/x")
        self.assertEqual((a.retried, b.retried), (1, 1))

    def test_certificate_not_found_retries_nothing(self):
        svc, _, _ = bare_service(self)
        a = FakeConn()
        svc.connections[a.host] = a
        with mock.patch.object(service, "find_and_save_certificate", side_effect=certs.CertError("none")):
            with self.assertRaises(certs.CertError):
                svc.cmd_find_certificate()
        self.assertEqual(a.retried, 0)


class ServiceDiagnostics(unittest.TestCase):
    def test_no_folder_no_report(self):
        svc, _, _ = bare_service(self)
        with self.assertRaises(kobra.KobraError):
            svc.cmd_diagnostics()

    def test_report_asks_only_granted_addresses(self):
        svc, _, logs = bare_service(self, search=lambda: [("10.0.0.9", {}), ("10.0.0.10", {})],
                                    probe=lambda ip: {"model": "Anycubic Kobra X", "name": "KX"}, granted={"10.0.0.10"})
        svc.diag_dir = _tmpdir(self)
        conn = FakeConn(view=ace_view())
        conn.error = "the last error"
        attach(svc, conn, preset_host="10.0.0.11")
        out = svc.cmd_diagnostics()
        self.assertTrue(out["path"].startswith(svc.diag_dir))
        lan = out["text"].split("LAN check", 1)[1]   # addresses are masked in the saved report
        self.assertEqual(lan.count(": not asked: OrcaSlicer has not allowed this address yet"), 2)   # .9 and the preset's .11
        self.assertEqual(lan.count(": LAN mode on, Anycubic Kobra X"), 1)                            # .10, granted
        self.assertNotIn("10.0.0.", out["text"])
        self.assertIn("box 0: model ?, 4 slots", out["text"])
        self.assertRegex(out["text"], r"Upload address: +(yes|no)\n")   # what scripts/probe.py also says
        self.assertRegex(out["text"], r"Camera: +(yes|no)\n")
        self.assertTrue(any("diagnostics saved to" in line for line in logs))

    def test_report_without_a_printer(self):
        svc, _, _ = bare_service(self)
        svc.diag_dir = _tmpdir(self)
        text = svc.cmd_diagnostics()["text"]
        self.assertIn("none located", text)
        self.assertIn("none reported", text)

    def test_unwritable_folder_is_said_plainly(self):
        svc, _, _ = bare_service(self)
        blocker = os.path.join(_tmpdir(self), "file")
        open(blocker, "w").close()
        svc.diag_dir = blocker
        with self.assertRaises(kobra.KobraError) as cm:
            svc.cmd_diagnostics()
        self.assertIn("could not be saved", str(cm.exception))

    def test_folder_that_cannot_be_opened(self):
        svc, _, logs = bare_service(self)
        svc.open_folder = mock.Mock(side_effect=OSError("sandbox"))
        with self.assertRaises(kobra.KobraError):
            svc.cmd_open_diagnostics()
        self.assertTrue(any("diagnostics folder not opened (sandbox)" in line for line in logs))
        svc.open_folder = mock.Mock()
        self.assertEqual(svc.cmd_open_diagnostics(), {})


# ---------------------------------------------------------------------------------------------- settings.py

def layout(items=None, name="Main"):
    return {"name": name, "items": items if items is not None else [{"id": "temps", "x": 0, "y": 0, "w": 4, "h": 3}]}


class Dashboard(unittest.TestCase):
    def test_valid_dashboard_is_kept_and_names_cut(self):
        value = {"v": 1, "active": 1, "layouts": [layout(), layout([{"id": "cam", "x": 1, "y": 2, "w": 3, "h": 4,
                                                                       "cfg": {"zoom": 1.5, "on": True}}], "N" * 50)]}
        clean = settings.clean_dashboard(value)
        self.assertEqual(clean["active"], 1)
        self.assertEqual(clean["layouts"][1]["name"], "N" * 40)
        self.assertEqual(clean["layouts"][1]["items"][0]["cfg"], {"zoom": 1.5, "on": True})

    def test_out_of_range_active_layout_falls_back_to_the_first(self):
        for active in (5, -1, True, "0", None):
            self.assertEqual(settings.clean_dashboard({"v": 1, "active": active, "layouts": [layout()]})["active"], 0)

    def test_malformed_dashboards_are_refused(self):
        bad = [None, [], {"v": 2, "layouts": [layout()]}, {"v": 1}, {"v": 1, "layouts": []},
               {"v": 1, "layouts": [layout()] * 13}, {"v": 1, "layouts": ["x"]}, {"v": 1, "layouts": [{"name": 1, "items": []}]},
               {"v": 1, "layouts": [layout([{"id": "a", "x": 0, "y": 0, "w": 1, "h": 1}] * 41)]},
               {"v": 1, "layouts": [layout(["item"])]},
               {"v": 1, "layouts": [layout([{"id": "", "x": 0, "y": 0, "w": 1, "h": 1}])]},
               {"v": 1, "layouts": [layout([{"id": "a" * 41, "x": 0, "y": 0, "w": 1, "h": 1}])]},
               {"v": 1, "layouts": [layout([{"id": "a", "x": True, "y": 0, "w": 1, "h": 1}])]},
               {"v": 1, "layouts": [layout([{"id": "a", "x": 0, "y": 0, "w": 1, "h": 201}])]},
               {"v": 1, "layouts": [layout([{"id": "a", "x": 0.5, "y": 0, "w": 1, "h": 1}])]},
               {"v": 1, "layouts": [layout([{"id": "a", "x": 0, "y": 0, "w": 1, "h": 1, "cfg": []}])]},
               {"v": 1, "layouts": [layout([{"id": "a", "x": 0, "y": 0, "w": 1, "h": 1, "cfg": {"k": [1]}}])]},
               {"v": 1, "layouts": [layout([{"id": "a", "x": 0, "y": 0, "w": 1, "h": 1, "cfg": {1: "v"}}])]}]
        for value in bad:
            self.assertIsNone(settings.clean_dashboard(value), value)

    def test_dashboard_over_the_size_limit_is_refused(self):
        big = {"v": 1, "layouts": [layout([{"id": "w%d" % i, "x": 0, "y": 0, "w": 1, "h": 1,
                                            "cfg": {"t": "é" * 400}} for i in range(40)])]}
        self.assertIsNone(settings.clean_dashboard(big))


class SettingsValues(unittest.TestCase):
    def test_host_key_spellings(self):
        self.assertEqual(settings.host_key("[FE80::1]:18910"), "fe80::1")
        self.assertEqual(settings.host_key(' "HTTP://192.0.2.5:80/x" '), "192.0.2.5")
        self.assertEqual(settings.host_key("fe80::1"), "fe80::1")   # bare IPv6: no port to take off
        self.assertEqual(settings.host_key(None), "")

    def test_invalid_values_are_named(self):
        changes = {"spoolman_refresh_s": 5, "bridge_port": 80, "ui_language": "xx", "dashboard": {"v": 9},
                   "active_printer": "a" * 41, "cloud_printer": "12ab", "camera_enabled": "yes", "unknown": 1}
        self.assertEqual(settings.invalid(changes), sorted(k for k in changes if k != "unknown"))
        self.assertEqual(settings.invalid({"spoolman_refresh_s": 0, "bridge_port": 1024, "cloud_printer": "",
                                           "active_printer": "p1", "ui_language": "auto"}), [])

    def test_spoolman_origins_keep_the_last_few_http_ones(self):
        value = ["ftp://x", 3, "http://a", "https://b", "http://" + "c" * 200, "http://d", "http://e", "http://f"]
        self.assertEqual(settings._clean("spoolman_origins", value), ["https://b", "http://d", "http://e", "http://f"])

    def test_text_values_are_trimmed(self):
        self.assertEqual(settings._clean("ffmpeg_path", "  /usr/bin/ffmpeg \n"), "/usr/bin/ffmpeg")
        self.assertEqual(settings._clean("printer_name", "  Shop\t  X "), "Shop X")
        self.assertEqual(settings._clean("printer_name", "   "), settings.DEFAULT_PRINTER_NAME)


class PipelineStrings(unittest.TestCase):
    def test_round_trip_of_awkward_entries(self):
        values = ["plain", "with space", 'quo"te', "semi;colon", "back\\slash", "new\nline", "cr\rx", "tab\tx", "été"]
        self.assertEqual(settings.parse_strings(settings.serialize_strings(values)), values)

    def test_one_empty_entry_is_quoted_and_survives(self):
        self.assertEqual(settings.serialize_strings([""]), '""')
        self.assertEqual(settings.parse_strings('""'), [""])

    def test_blank_and_list_values(self):
        self.assertEqual(settings.parse_strings(None), [])
        self.assertEqual(settings.parse_strings("  "), [])
        self.assertEqual(settings.parse_strings(("a", 1)), ["a", "1"])
        self.assertEqual(settings.parse_strings('"unterminated\\'), ["unterminated\\"])

    def test_with_pipeline_adds_once(self):
        self.assertEqual(settings.with_pipeline("a;;b", "kobra"), "a;b;kobra")
        self.assertIsNone(settings.with_pipeline("a;kobra", "kobra"))
        self.assertEqual(settings.with_pipeline("", "kobra control"), '"kobra control"')


# ---------------------------------------------------------------------------------------------- printsetup.py

def write_gcode(folder, text, name="a.gcode"):
    path = os.path.join(folder, name)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return path


GCODE_HEAD = """; thumbnail begin 2x2 12
; iVBORw0KGgo=
; thumbnail end
; thumbnail begin 4x4 20
; iVBORw0KGgoAAAANSUhE
; thumbnail end
"""
GCODE_STATS = """; estimated printing time (normal mode) = 1d 2h 3m 4s
; filament used [mm] = 1000.0, 0, 500
; filament used [g] = 3.5, 0, bad
; filament_type = PLA;PETG;ABS
; filament_colour = #FF0000;#00FF00
"""


class GcodeSummary(unittest.TestCase):
    def test_header_and_statistics_are_read(self):
        out = printsetup.gcode_summary(write_gcode(_tmpdir(self), GCODE_HEAD + "G1 X1\n" + GCODE_STATS))
        self.assertEqual(out["thumbnail"], "iVBORw0KGgoAAAANSUhE")   # the largest preview
        self.assertEqual(out["seconds"], 86400 + 7200 + 180 + 4)
        self.assertEqual(out["grams"], 3.5)
        self.assertAlmostEqual(out["metres"], 1.5)
        self.assertEqual(out["filaments"], {0: {"type": "PLA", "colour": "#FF0000", "grams": 3.5}})

    def test_statistics_at_the_end_of_a_large_file_are_found(self):
        filler = ";" + "x" * 1000 + "\n"
        text = GCODE_HEAD + filler * ((printsetup.GCODE_HEAD + printsetup.GCODE_TAIL) // len(filler) + 50) + GCODE_STATS
        out = printsetup.gcode_summary(write_gcode(_tmpdir(self), text))
        self.assertEqual(out["seconds"], 93784)
        self.assertEqual(out["grams"], 3.5)

    def test_without_weights_every_typed_filament_is_listed(self):
        out = printsetup.gcode_summary(write_gcode(_tmpdir(self), "; filament_type = PLA;PETG\n"))
        self.assertEqual(out["filaments"], {0: {"type": "PLA", "colour": "", "grams": 0.0},
                                            1: {"type": "PETG", "colour": "", "grams": 0.0}})

    def test_missing_file_gives_empty_values(self):
        self.assertEqual(printsetup.gcode_summary(os.path.join(_tmpdir(self), "none.gcode")),
                         {"thumbnail": "", "seconds": 0, "grams": 0.0, "metres": 0.0, "filaments": {}, "virtual": []})

    def test_oversized_preview_is_left_out(self):
        pic = "; thumbnail begin 9x9 1\n" + ("; " + "A" * 76 + "\n") * (printsetup.THUMB_MAX // 57 + 10) + "; thumbnail end\n"
        self.assertEqual(printsetup.gcode_summary(write_gcode(_tmpdir(self), pic))["thumbnail"], "")


class SetupLine(unittest.TestCase):
    def test_round_trip_with_unicode(self):
        d = _tmpdir(self)
        choice = {"slots": {"0": 3}, "name": "café ☃"}
        path = write_gcode(d, "G1 X1\n" + printsetup.setup_line(choice))
        self.assertEqual(printsetup.read_setup(path), choice)

    def test_missing_unmarked_damaged_and_non_object_lines(self):
        d = _tmpdir(self)
        self.assertIsNone(printsetup.read_setup(os.path.join(d, "none.gcode")))
        self.assertIsNone(printsetup.read_setup(write_gcode(d, "G1 X1\n", "a.gcode")))
        self.assertIsNone(printsetup.read_setup(write_gcode(d, printsetup.SETUP_MARK + "{broken\n", "b.gcode")))
        self.assertIsNone(printsetup.read_setup(write_gcode(d, printsetup.SETUP_MARK + "[1, 2]\n", "c.gcode")))

    def test_only_the_tail_is_read(self):
        d = _tmpdir(self)
        text = printsetup.setup_line({"old": True}) + "x" * (printsetup.SETUP_TAIL + 10)
        self.assertIsNone(printsetup.read_setup(write_gcode(d, text)))


class PlateSummary(unittest.TestCase):
    def make_3mf(self, config, png=b"\x89PNG"):
        path = os.path.join(_tmpdir(self), "p.3mf")
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("Metadata/plate_2.png", png)
            z.writestr("Metadata/slice_info.config", config)
        return path

    def test_other_plates_and_filaments_without_ids_are_skipped(self):
        config = ("<config><plate><metadata key='index' value='1'/><metadata key='weight' value='9'/></plate>"
                  "<plate><metadata key='index' value='2'/><metadata key='prediction' value='-5'/>"
                  "<metadata key='weight' value='nan-ish'/>"
                  "<filament id='0' type='PLA' used_g='1'/><filament id='2' type='PETG' color='#00FF00' used_g='2.5' used_m='0.8'/>"
                  "</plate></config>")
        out = printsetup.plate_summary(self.make_3mf(config), "2")
        self.assertEqual(out["seconds"], 0)
        self.assertEqual(out["grams"], 0.0)
        self.assertEqual(out["filaments"], {1: {"type": "PETG", "colour": "#00FF00", "grams": 2.5}})
        self.assertEqual(out["metres"], 0.8)
        self.assertEqual(out["thumbnail"], base64.b64encode(b"\x89PNG").decode())

    def test_oversized_or_missing_picture_and_no_plates(self):
        path = os.path.join(_tmpdir(self), "p.3mf")
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("Metadata/plate_1.png", b"x" * (printsetup.THUMB_MAX + 1))
            z.writestr("Metadata/slice_info.config", "<config/>")
        out = printsetup.plate_summary(path)
        self.assertEqual((out["thumbnail"], out["filaments"]), ("", {}))
        path2 = os.path.join(_tmpdir(self), "q.3mf")
        with zipfile.ZipFile(path2, "w") as z:
            z.writestr("3D/model.model", "<model/>")
        self.assertEqual(printsetup.plate_summary(path2)["thumbnail"], "")

    def test_plate_not_in_the_file_leaves_values_empty(self):
        out = printsetup.plate_summary(self.make_3mf("<config><plate><metadata key='index' value='1'/></plate></config>"), 0)
        self.assertEqual((out["seconds"], out["filaments"], out["thumbnail"]), (0, {}, ""))

    def test_damaged_xml_is_ignored(self):
        self.assertEqual(printsetup.plate_summary(self.make_3mf("<config><plate>"), 2)["filaments"], {})

    def test_missing_file_gives_empty_values(self):
        self.assertEqual(printsetup.plate_summary(os.path.join(_tmpdir(self), "none.3mf")),
                         {"thumbnail": "", "seconds": 0, "grams": 0.0, "metres": 0.0, "filaments": {}, "virtual": []})


# ---------------------------------------------------------------------------------------------- peers.py

class PeersFiles(unittest.TestCase):
    def test_read_json_without_a_path(self):
        self.assertEqual(peers.read_json(""), (None, "missing"))

    def test_read_json_of_a_list_and_of_bad_bytes(self):
        d = _tmpdir(self)
        p = os.path.join(d, "a.json")
        with open(p, "w") as f:
            f.write("[1]")
        self.assertEqual(peers.read_json(p), (None, "not an object"))
        with open(p, "wb") as f:
            f.write(b"\xff\xfe{")
        self.assertEqual(peers.read_json(p), (None, "unreadable"))

    def test_failed_replace_removes_the_temporary_file(self):
        d = _tmpdir(self)
        with mock.patch.object(peers.os, "replace", side_effect=PermissionError(13, "denied")):
            with self.assertRaises(PermissionError):
                peers.write_json(os.path.join(d, "p.json"), {"a": 1})
        self.assertEqual(os.listdir(d), [])

    def test_failed_replace_and_failed_cleanup_still_raise_the_first_error(self):
        d = _tmpdir(self)
        with mock.patch.object(peers.os, "replace", side_effect=OSError(28, "No space left")), \
                mock.patch.object(peers.os, "remove", side_effect=OSError(2, "gone")):
            with self.assertRaises(OSError) as cm:
                peers.write_json(os.path.join(d, "p.json"), {"a": 1})
        self.assertEqual(cm.exception.errno, 28)

    def test_unknown_presence_state_is_incompatible(self):
        doc = {"schema": peers.SCHEMA, "plugin": peers.SPOOLER, "version": 1, "ts": 100.0, "session": "s", "pid": 7,
               "state": "starting"}
        self.assertEqual(peers.peer_status(doc, now=100.0, pid=7), ("incompatible", "state 'starting'"))

    def test_stock_without_a_whole_origin_is_an_error(self):
        for gen, session in ((True, "s"), ("3", "s"), (3, ""), (3, None)):
            doc = {"schema": peers.STOCK_SCHEMA, "version": 1, "session": session, "origin": {"gen": gen}}
            self.assertEqual(peers.parse_stock(doc, {"session": "s"})["code"], "no_origin")


class PeersPresence(unittest.TestCase):
    def test_presence_without_a_data_folder_writes_nothing(self):
        p = peers.Presence("")
        self.assertFalse(p.write())
        p.start()
        self.assertIsNone(p._thread)
        p.stop()   # no thread to join

    def test_presence_started_twice_runs_one_thread(self):
        d = _tmpdir(self)
        p = peers.Presence(d, heartbeat=60)
        p.start()
        first = p._thread
        p.start()
        self.assertIs(p._thread, first)
        p.stop()
        self.assertIsNone(p._thread)
        self.assertEqual(peers.read_json(p.path)[0]["state"], "stopped")

    def test_same_printer_again_is_not_published_again(self):
        link = peers.SpoolerLink(_tmpdir(self))
        link.presence.poke = mock.Mock()
        link.set_printer("10.0.0.5", "Shop")
        link.set_printer("10.0.0.5", "Shop")
        self.assertEqual(link.presence.poke.call_count, 1)
        link.set_printer("", "Shop")
        self.assertEqual(link.presence.printer, {})

    def test_print_history_that_cannot_be_written_is_logged(self):
        logs = []
        link = peers.SpoolerLink(_tmpdir(self), log=logs.append)
        with mock.patch.object(peers, "write_json", side_effect=OSError(30, "Read-only file system")):
            link.note_print({"id": "j1", "spoolman": "HTTP://Box:7912/"})
        self.assertTrue(any("Spooler's history won't show this print" in line for line in logs))

    def test_print_history_skips_an_entry_already_listed(self):
        d = _tmpdir(self)
        link = peers.SpoolerLink(d)
        link.note_print({"id": "j1", "spoolman": "http://Box:7912/"})
        link.note_print({"id": "j1", "spoolman": "http://other"})
        doc, _ = peers.read_json(peers.peer_file(d, peers.SELF, peers.PRINTS_FILE))
        self.assertEqual(doc["prints"], [{"id": "j1", "spoolman": "http://box:7912"}])


# ---------------------------------------------------------------------------------------------- locate.py

class LocateNetworkHelpers(unittest.TestCase):
    def test_local_address_of_an_unroutable_target_is_none(self):
        self.assertEqual(locate.local_addresses(("256.256.256.256", 1)), [])

    def test_local_address_of_loopback(self):
        self.assertEqual(locate.local_addresses(("127.0.0.1", 9)), ["127.0.0.1"])

    def test_search_skips_a_bad_interface_and_ends_at_its_deadline(self):
        with mock.patch.object(locate, "SEND_GAP", 0.0):
            started = time.monotonic()
            self.assertEqual(locate.search(timeout=0, addr=("127.0.0.1", 9), interfaces=["not-an-ip"]), [])
        self.assertLess(time.monotonic() - started, 2.0)

    def test_multicast_search_looks_up_the_local_route(self):
        with mock.patch.object(locate, "local_addresses", return_value=["10.0.0.2"]) as la, \
                mock.patch.object(locate, "_search_once", return_value=[]) as once:
            self.assertEqual(locate.search(addr=(locate.SSDP_GROUP, 1900)), [])
        la.assert_called_once_with((locate.SSDP_GROUP, 1900))
        self.assertEqual([c.args[3] for c in once.call_args_list], [["10.0.0.2"]] * len(locate.SEARCH_TARGETS))

    def test_offer_text_names_the_preset_only_when_it_differs(self):
        found = {"ip": "10.0.0.5", "name": "", "model": ""}
        self.assertNotIn("preset points", locate._found_offer(found, "10.0.0.5"))
        self.assertIn("preset points to 10.0.0.6", locate._found_offer(found, "10.0.0.6"))
        self.assertIn("an Anycubic printer at 10.0.0.5", locate._found_offer(found, ""))


class LocateCloudMode(unittest.TestCase):
    def cloud(self, ip):
        raise kobra.KobraError("%s is in Anycubic Cloud mode" % ip, code="cloud_mode")

    def test_preset_printer_in_cloud_mode_says_so(self):
        with self.assertRaises(locate.NotFound) as cm:
            locate.locate("", "10.0.0.5", probe=self.cloud, search=lambda: [])
        self.assertIn("10.0.0.5 is in Anycubic Cloud mode", str(cm.exception))

    def test_searched_printer_in_cloud_mode_says_so_and_denied_ones_are_not_rejected(self):
        def probe(ip):
            if ip == "10.0.0.7":
                raise kobra.KobraError("denied", code="denied")
            return self.cloud(ip)
        with self.assertRaises(locate.NotFound) as cm:
            locate.locate("", "", probe=probe, search=lambda: [("10.0.0.6", {}), ("10.0.0.7", {})])
        self.assertIn("10.0.0.6 is in Anycubic Cloud mode", str(cm.exception))
        self.assertEqual(cm.exception.rejected, ["10.0.0.6"])

    def test_search_that_cannot_run_is_named(self):
        def search():
            raise OSError("Network is unreachable")
        with self.assertRaises(locate.NotFound) as cm:
            locate.locate("", "", probe=self.cloud, search=search)
        self.assertIn("could not run (Network is unreachable)", str(cm.exception))


# ---------------------------------------------------------------------------------------------- bambu.py

def bambu_slot(index, pos=0, box_id=0, status=5, typ="PLA", color=(255, 0, 0)):
    return {"index": index, "box_pos": pos, "box_id": box_id, "status": status, "type": typ, "color": list(color)}


class BambuEdges(unittest.TestCase):
    def test_malformed_slots_never_break_the_ams_push(self):
        block = bambu.ams_block([bambu_slot(7), bambu_slot(-1), bambu_slot(0, pos=-1), bambu_slot(2)])
        self.assertEqual(len(block["ams"]), 1)
        trays = block["ams"][0]["tray"]
        self.assertEqual([t.get("tray_type") for t in trays], ["", "", "PLA", ""])

    def test_relative_move_with_another_axis_or_word_is_not_a_move(self):
        for line in ("G1 E5", "G1 X1 Y2", "G1 Xabc"):
            self.assertEqual(bambu.parse_command(json.dumps({"print": {"command": "gcode_line",
                                                                       "param": "G91\n%s\nG90" % line}}))["kind"],
                             "unsupported")

    def test_numbers_from_strings_and_booleans(self):
        self.assertIsNone(bambu._num(True))
        self.assertEqual(bambu._num("42.5"), 42.5)
        self.assertIsNone(bambu._num("hot"))
        self.assertIsNone(bambu._num(None))

    def test_bed_temperature_given_as_text(self):
        cmd = bambu.parse_command(json.dumps({"print": {"command": "set_bed_temp", "temp": "60"}}))
        self.assertEqual((cmd["kind"], cmd["bed"]), ("set_temp", 60.0))
        self.assertEqual(bambu.parse_command(json.dumps({"print": {"command": "set_bed_temp", "temp": True}}))["kind"],
                         "unsupported")

    def test_change_filament_out_of_range_is_unsupported(self):
        for ams, slot in ((16, 0), (0, 4), (-1, 0), (None, 1)):
            cmd = bambu.parse_command(json.dumps({"print": {"command": "ams_change_filament", "ams_id": ams,
                                                            "slot_id": slot}}))
            self.assertEqual(cmd["kind"], "unsupported", (ams, slot))

    def test_unknown_info_and_system_commands(self):
        for msg in ({"info": {"command": "get_module"}}, {"system": {"command": "ledctrl", "led_node": "x"}},
                    {"pushing": {"command": "other", "sequence_id": 5}}):
            self.assertEqual(bambu.parse_command(json.dumps(msg))["kind"], "unsupported", msg)
        self.assertEqual(bambu.parse_command(json.dumps({"print": {"command": 5}}))["kind"], "invalid")
        self.assertEqual(bambu.parse_command(None)["kind"], "invalid")


# ---------------------------------------------------------------------------------------------- spoolman.py

class FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class SpoolmanEdges(unittest.TestCase):
    def test_answer_that_is_not_json(self):
        client = sm.Spoolman("http://127.0.0.1:1", opener=SimpleNamespace(open=lambda req, timeout: FakeResp(b"<html>")))
        with self.assertRaises(sm.SpoolmanError) as cm:
            client.spools()
        self.assertIn("not JSON", str(cm.exception))

    def test_answer_that_is_not_utf8(self):
        client = sm.Spoolman("http://127.0.0.1:1", opener=SimpleNamespace(open=lambda req, timeout: FakeResp(b"\xff\xfe")))
        with self.assertRaises(sm.SpoolmanError):
            client.spools()

    def test_empty_answer_is_an_empty_list(self):
        client = sm.Spoolman("http://127.0.0.1:1", opener=SimpleNamespace(open=lambda req, timeout: FakeResp(b"")))
        self.assertEqual(client.spools(), [])

    def test_redirect_on_the_same_host_is_followed(self):
        import urllib.request
        handler = sm._SameHost()
        req = urllib.request.Request("http://box:7912/api/v1/spool")
        new = handler.redirect_request(req, None, 302, "Found", {}, "http://BOX:7912/api/v1/spool/")
        self.assertEqual(new.full_url, "http://BOX:7912/api/v1/spool/")
        self.assertIsNone(handler.redirect_request(req, None, 302, "Found", {}, "http://evil:7912/"))
        self.assertIsNone(handler.redirect_request(req, None, 302, "Found", {}, "file:///etc/passwd"))

    def test_slot_colour_from_odd_values(self):
        self.assertEqual(sm.slot_colour({"color": [300, -5, 10]}), "#FF000A")
        for rgb in ([1, 2], [1.0, 2, 3], [True, 0, 0], "red", None):
            self.assertIsNone(sm.slot_colour({"color": rgb}), rgb)

    def test_same_family_other_material_scores_worse(self):
        slot = {"type": "PLA", "color": [255, 0, 0]}
        exact = sm.match_score(slot, {"material": "pla", "colour": "#FF0000"})
        near = sm.match_score(slot, {"material": "PLA Matte", "colour": "#FF0000"})
        self.assertEqual(exact, 0)
        self.assertEqual(near, exact + sm.OTHER_SPELLING)   # +50 on the old redmean scale, x 15/120
        self.assertEqual(sm.OTHER_SPELLING, 6.25)


# ---------------------------------------------------------------------------------------------- certs.py

class CertsEdges(unittest.TestCase):
    @unittest.skipUnless(hasattr(os, "mkfifo"), "FIFOs are POSIX only")
    def test_special_files_are_not_scanned(self):
        d = _tmpdir(self)
        fifo = os.path.join(d, "pipe")
        os.mkfifo(fifo)
        denied = []
        self.assertEqual(list(certs._files([fifo, os.path.join(d, "missing")], denied)), [])
        self.assertEqual(denied, [])

    def test_folder_whose_walk_is_refused_is_denied(self):
        d = _tmpdir(self)
        denied = []
        with mock.patch.object(certs, "_walk", side_effect=PermissionError("audit")):
            self.assertEqual(list(certs._files([d], denied)), [])
        self.assertEqual(denied, [d])

    def test_walk_error_that_is_not_a_refusal_is_ignored(self):
        denied = []
        self.assertEqual(list(certs._walk(os.path.join(_tmpdir(self), "gone"), denied)), [])
        self.assertEqual(denied, [])

    def test_file_that_vanishes_while_scanning_is_skipped(self):
        d = _tmpdir(self)
        p = os.path.join(d, "lib.dll")
        with open(p, "wb") as f:
            f.write(b"x")
        with mock.patch.object(certs.os.path, "getsize", side_effect=FileNotFoundError(2, "gone")):
            self.assertEqual(certs._scan([p]), ({}, {}, 0))

    def test_certificate_body_that_is_not_base64(self):
        self.assertFalse(certs._is_anycubic("-----BEGIN CERTIFICATE-----\nQUJ\n-----END CERTIFICATE-----"))   # bad padding

    def test_removing_a_missing_file_is_quiet(self):
        certs._remove_quietly(os.path.join(_tmpdir(self), "none"))

    def test_failed_rename_leaves_no_temporary_file(self):
        d = _tmpdir(self)
        with mock.patch.object(certs.os, "replace", side_effect=OSError(18, "cross-device")):
            with self.assertRaises(OSError):
                certs._write_private(os.path.join(d, "pins.json"), "{}")
        self.assertEqual(os.listdir(d), [])


# ---------------------------------------------------------------------------------------------- ace.py

class AceEdges(unittest.TestCase):
    def test_non_finite_numbers_fall_back(self):
        self.assertEqual(ace._num(float("inf"), 7), 7)
        self.assertEqual(ace._num("nan", -1), -1)
        self.assertEqual(ace._num("1e999"), 0)
        self.assertEqual(ace._num("2.0"), 2)

    def test_hex_colour_with_bad_digits(self):
        self.assertIsNone(ace._parse_hex("#GGHHII"))
        self.assertEqual(ace._parse_hex("ff000080"), [255, 0, 0, 128])

    def test_assignment_with_a_non_numeric_slot_is_invalid(self):
        slots, _ = ace.aggregate_slots([ts.ACE0], "ace_direct")
        out = ace.build_assigned_ams_box_mapping([{"slot_index": "x"}, {"color": [1, 2, 3, 255]}, {"slot_index": None}],
                                                 [], slots, "ace_direct")
        self.assertEqual((out["mapping"], out["invalid"]), ([], 3))

    def test_ace_hub_mode_without_a_head_box(self):
        slots, loaded = ace.aggregate_slots([dict(ts.ACE0, loaded_slot=2)], "ace_hub")
        self.assertEqual([s["global_index"] for s in slots], [0, 1, 2, 3])
        self.assertEqual(loaded, 2)

    def test_box_without_drying_info_is_not_listed(self):
        out = ace.aggregate_drying_state({}, [{"id": 0}, {"id": -1, "drying_status": {"status": 1}}])
        self.assertEqual(out.get("units", []), [])

    def test_dry_presets_with_text_values_keep_the_defaults(self):
        defaults = ace.default_ace_dry_presets()
        out = ace.sanitize_ace_dry_presets({"pla": {"temp": "hot", "duration_sec": "long"}})
        self.assertEqual(out["pla"]["temp"], defaults["pla"]["temp"])
        self.assertEqual(out["pla"]["duration_sec"], defaults["pla"]["duration_sec"])


# ---------------------------------------------------------------------------------------------- kobra.py

class KobraEdges(unittest.TestCase):
    def test_start_outcome_of_a_non_report(self):
        self.assertIsNone(kobra._start_outcome(None))
        self.assertIsNone(kobra._start_outcome(["start"]))

    def test_cloud_mode_info_is_refused(self):
        with self.assertRaises(kobra.KobraError) as cm:
            kobra.check_lan_mode(HOST, {"ctrlType": "Cloud"})
        self.assertEqual(cm.exception.code, "cloud_mode")
        kobra.check_lan_mode(HOST, {"ctrlType": "lan"})
        kobra.check_lan_mode(HOST, ["not", "a", "dict"])

    def test_numbers_that_are_not_finite(self):
        self.assertEqual(kobra._num("1e999", -1), -1)
        self.assertEqual(kobra._num(object(), -2), -2)
        self.assertEqual(kobra._num("3.5"), 3.5)

    def test_failed_capture_report_keeps_the_camera_state(self):
        st = kobra.State("")
        st.apply("video/report", {"action": "startCapture", "state": "done"})
        st.apply("video/report", {"action": "stopCapture", "state": "failed"})
        self.assertTrue(st.view()["camera_active"])

    def test_publish_failing_on_a_live_session_returns_false(self):
        p = kobra.Printer(CREDS)
        p._client = SimpleNamespace(connected=True, publish=mock.Mock(side_effect=kobra.mqtt.MqttError("broken pipe")))
        self.assertFalse(p._publish("slicer", "info", "query", None))
        p._client = SimpleNamespace(connected=False)
        self.assertFalse(p._publish("slicer", "info", "query", None))

    def test_start_report_past_checking_ends_the_watch_at_once(self):
        p = kobra.Printer(CREDS)
        p.request = lambda *a, **k: {"type": "print", "action": "start", "state": "hotbed_heating", "code": 200}
        started = time.monotonic()
        self.assertEqual(p.start_print({"taskid": "1"})["state"], "hotbed_heating")
        self.assertLess(time.monotonic() - started, kobra.START_WATCH / 2)

    def test_upload_refused_by_the_sandbox_says_denied(self):
        d = _tmpdir(self)
        src = os.path.join(d, "a.gcode")
        with open(src, "wb") as f:
            f.write(b"G1\n")
        p = kobra.Printer(CREDS)
        conn = mock.Mock()
        conn.putrequest.side_effect = PermissionError(1, "Operation not permitted")
        with mock.patch.object(kobra.http.client, "HTTPConnection", return_value=conn):
            with self.assertRaises(kobra.KobraError) as cm:
                p.upload("a.gcode", src, "http://%s:18910/gcode_upload?s=tok" % HOST)
        self.assertEqual(cm.exception.code, "denied")
        conn.close.assert_called()


# ---------------------------------------------------------------------------------------------- files / stockview / checkup

class SmallMixins(unittest.TestCase):
    def test_file_colour_from_odd_values(self):
        self.assertEqual(files._hex(["a", "b", "c"]), "")
        self.assertEqual(files._hex([float("nan"), 0, 0]), "")
        self.assertEqual(files._hex([1e400, 0, 0]), "")
        self.assertEqual(files._hex([999, -1, 16]), "#FF0010")
        self.assertEqual(files._hex([1, 2]), "")

    def test_stock_wanted_without_spooler_is_a_no_op(self):
        host = stockview.StockMixin()
        host.want_stock(True)   # peers is None outside OrcaSlicer
        host.links_changed()
        host.tell_printer(SimpleNamespace(host="h", name="n"))
        self.assertIsNone(host.peers)


# ---------------------------------------------------------------------------------------------- spooler_bridge.py

class SpoolerBridgeEdges(unittest.TestCase):
    LABEL = "Anycubic Kobra X"

    def test_published_profile_missing_from_the_presets_falls_back_to_the_colour(self):
        presets = [{"name": sb.NAME_PREFIX + "Generic PLA Red", "vendor": "Generic", "colour": "#FF0000",
                    "bundle_id": sb.BUNDLE_ID}]
        profiles = {"version": 1, "filaments": {"7": {self.LABEL.lower(): "Deleted PLA Blue"}}}
        spool = {"filament_id": 7, "vendor": "Generic", "material": "PLA", "colour": "#FE0000"}
        self.assertEqual(sb.preset_for_spool(presets, spool, profiles, self.LABEL), sb.NAME_PREFIX + "Generic PLA Red")

    def test_cached_id_of_a_vanished_file_is_read_once(self):
        logs = []
        preset = {"name": "Gone", "file": os.path.join(_tmpdir(self), "gone.json"), "inherits": ""}
        cache = {}
        self.assertEqual(sb.cached_standalone_id(preset, cache, logs.append), "")
        self.assertEqual(sb.cached_standalone_id(preset, cache, logs.append), "")
        self.assertEqual(list(cache), [(preset["file"], None, None, None)])
        self.assertEqual(len(logs), 1)

    def test_cached_id_of_a_preset_without_a_file(self):
        self.assertEqual(sb.cached_standalone_id({"name": "x", "file": None}, {}), "")

    def test_spools_own_orcaslicer_preset_wins(self):
        d = _tmpdir(self)
        user = os.path.join(d, "Polymaker PLA.json")
        with open(user, "w", encoding="utf-8") as f:
            json.dump({"name": "Polymaker PLA", "inherits": "", "filament_id": "P1234567"}, f)
        users = [{"name": "Polymaker PLA", "compatible": True, "file": user, "inherits": ""}]
        ctx = sb.match_context([], self.LABEL, users, {}, sb.load_stores([os.path.join(d, "m.json")]), {})
        slot = {"global_index": 0, "type": "PLA", "color": [255, 0, 0], "sku": "", "rfid": None, "brand": ""}
        spool = {"id": 5, "vendor": "Polymaker", "material": "PLA", "orca_preset": "polymaker pla"}
        m = sb.slot_match(ctx, slot, spool)
        self.assertEqual((m["name"], m["id"], m["source"]), ("Polymaker PLA", "P1234567", "linked"))


# ---------------------------------------------------------------------------------------------- usage.py

class UsageHost(usage.UsageMixin):
    def __init__(self, ledger, target=None):
        self.lock, self.ledger, self.target, self.bindings = threading.RLock(), ledger, target, {}
        self.logs, self.notices = [], []
        self.spoolman_factory = FakeSm

    def log(self, text):
        self.logs.append(text)

    def _notice(self, text):
        self.notices.append(text)


class UsageEdges(unittest.TestCase):
    def setUp(self):
        FakeSm.spools_data, FakeSm.calls, FakeSm.fail = [], [], None
        self.folder = _tmpdir(self)
        self.path = os.path.join(self.folder, "ledger.json")

    def test_damaged_ledger_that_cannot_be_moved_aside_is_not_used(self):
        with open(self.path, "w") as f:
            f.write("{")
        with mock.patch.object(usage.os, "replace", side_effect=PermissionError(13, "denied")):
            jobs, unconfirmed, notice, _ = usage.LedgerStore(self.path).load()
        self.assertEqual((jobs, unconfirmed), ([], []))
        self.assertIn("could not be moved aside", notice)
        with open(self.path) as f:
            self.assertEqual(f.read(), "{")   # never overwritten

    def test_failed_save_removes_its_temporary_file(self):
        store = usage.LedgerStore(self.path)
        with mock.patch.object(usage.os, "replace", side_effect=OSError(28, "No space left on device")):
            with self.assertRaises(OSError) as cm:
                store.save([], [])
        self.assertEqual(cm.exception.errno, 28)
        self.assertEqual(os.listdir(self.folder), [])

    def test_failed_save_whose_cleanup_fails_too_raises_the_first_error(self):
        store = usage.LedgerStore(self.path)
        with mock.patch.object(usage.os, "replace", side_effect=OSError(28, "No space left on device")), \
                mock.patch.object(usage.os, "remove", side_effect=OSError(2, "gone")):
            with self.assertRaises(OSError) as cm:
                store.save([], [])
        self.assertEqual(cm.exception.errno, 28)
        self.assertFalse(os.path.exists(self.path))

    def test_restored_job_with_nothing_left_to_book_is_dropped(self):
        job = usage.Job(HOST, "a.gcode", {0: 2.0})
        job.sending = {0: 2.0}   # OrcaSlicer closed mid-call: listed as unconfirmed, nothing left
        usage.LedgerStore(self.path).save([job], [])
        ledger = usage.Ledger(usage.LedgerStore(self.path))
        self.assertEqual(ledger.pending(), [])
        self.assertEqual([u["grams"] for u in ledger.unconfirmed], [2.0])

    def test_ledger_keeps_only_the_newest_jobs(self):
        ledger = usage.Ledger()
        with mock.patch.object(usage, "MAX_JOBS", 2):
            for i, created in enumerate((300.0, 100.0, 200.0)):
                ledger.add(usage.Job(HOST, "f%d.gcode" % i, {0: 1.0}, now=created))
        self.assertEqual(sorted(j.path for j in ledger.pending()), ["f0.gcode", "f2.gcode"])

    def test_failure_before_printing_is_not_a_failed_job(self):
        ledger = usage.Ledger()
        job = usage.Job(HOST, "a.gcode", {0: 1.0})
        ledger.add(job)
        self.assertEqual(ledger.observe(HOST, "cancelled", "a.gcode"), [])
        self.assertTrue(job.saw_other)
        self.assertEqual(ledger.observe(HOST, "printing", "a.gcode"), [])
        self.assertEqual([o for _, o in ledger.observe(HOST, "error", "a.gcode")], ["failed"])

    def test_spooler_booking_the_print_is_logged_and_nothing_is_tracked(self):
        target = SimpleNamespace(ident=HOST, name="KX", spoolman_url="http://sm", spoolman_report_usage=False,
                                 own_report_usage=True, saved=())
        host = UsageHost(usage.Ledger(), target)
        self.assertIsNone(host.remember_job("a.gcode", {0: 0}, [{"index": 0, "weight": 1.0}]))
        self.assertTrue(any("Spooler books it" in line for line in host.logs))

    def test_ledger_that_cannot_be_saved_is_noticed_when_a_job_is_sent(self):
        target = SimpleNamespace(ident=HOST, name="KX", spoolman_url="http://sm", spoolman_report_usage=True, saved=())
        store = mock.Mock()
        store.load.return_value = ([], [], "", [])
        store.save.side_effect = OSError(30, "Read-only file system")
        host = UsageHost(usage.Ledger(store), target)
        self.assertIsNotNone(host.remember_job("a.gcode", {0: 0}, [{"index": 0, "weight": 1.0}]))
        self.assertTrue(any("can't save the print ledger" in n for n in host.notices))

    def test_observe_without_a_selected_printer_does_nothing(self):
        host = UsageHost(usage.Ledger())
        host._usage_observe({"state": "printing", "filename": "a"})
        self.assertEqual(host.ledger.seen, {})

    def test_unknown_outcome_changes_nothing(self):
        host = UsageHost(usage.Ledger())
        host._settle(usage.Job(HOST, "a.gcode", {0: 1.0}), None)
        self.assertEqual((host.notices, host.ledger.unconfirmed), ([], []))

    def test_expired_job_is_noticed(self):
        host = UsageHost(usage.Ledger())
        job = usage.Job(HOST, "old.gcode", {0: 1.0}, now=time.time() - usage.JOB_TTL - 10)
        host.ledger.add(job)
        host.track(HOST, {"state": "idle", "filename": ""})
        self.assertEqual(host.notices, ["kobracontrol stopped waiting for old.gcode to finish; its filament use was not recorded."])
        self.assertEqual(host.ledger.pending(), [])

    def test_failed_last_slot_is_not_retried(self):
        host = UsageHost(usage.Ledger())
        job = usage.Job(HOST, "a.gcode", {0: 1.5}, bindings={0: 9}, spoolman_url="http://sm")

        class Failing(FakeSm):
            def use_weight(self, sid, grams):
                raise sm.SpoolmanError("timed out", "unreachable")
        host.spoolman_factory = Failing
        host._book(job)
        self.assertIsNone(job.retry_at)
        self.assertEqual([u["grams"] for u in host.ledger.unconfirmed], [1.5])
        self.assertTrue(any("may not have recorded 1.5 g from S1" in n for n in host.notices))


if __name__ == "__main__":
    unittest.main()
