"""A user-set camera stream, and a printer reached by name whose camera is announced on its IP.
The printer's own URL is still refused when it names anywhere else. No network: lookups are injected.
Run: python3 -m unittest tests/test_camera_url.py -v"""

import ipaddress
import json
import os
import sys
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol")]

import connection  # noqa: E402
import service  # noqa: E402

PRINTER = "MaschinMitDruck"
IP = "10.42.20.240"
FLV = "http://%s:18088/flv" % IP
MJPEG = "http://%s:8080/?action=stream" % IP
HTTPS = "https://camera-proxy.example/webcam/?action=stream"
GO2RTC = "http://127.0.0.1:1984/api/stream.mjpeg?src=cam"


def view(url, connected=True):
    return {"connected": connected, "camera_url": url}


def ips(*hosts):
    return frozenset(ipaddress.ip_address(h) for h in hosts)


class CleanCameraUrl(unittest.TestCase):
    def test_a_bad_port_or_a_control_character_is_not_a_stream_url(self):
        for bad in ("http://h:99999/x", "http://h:port/x", "http://h/x\x7f", "rtsp://h/\x00", "-i http://h/x", "rtsp://u:p'w@h/x"):
            self.assertIsNone(connection.clean_camera_url(bad), repr(bad))

    def test_credentials_are_hidden_where_the_stream_is_shown(self):
        self.assertEqual(connection.public_url("rtsp://admin:p@ss@10.0.0.5:554/live"), "rtsp://[hidden]@10.0.0.5:554/live")
        self.assertEqual(connection.public_url("http://10.0.0.5/x?a=b"), "http://10.0.0.5/x?a=b")
        self.assertEqual(connection.public_url(""), "")

    def test_blank_is_empty_and_only_stream_schemes_pass(self):
        self.assertEqual(connection.clean_camera_url(""), "")
        self.assertEqual(connection.clean_camera_url("  "), "")
        self.assertEqual(connection.clean_camera_url("  %s  " % HTTPS), HTTPS)
        self.assertEqual(connection.clean_camera_url(MJPEG), MJPEG)
        self.assertEqual(connection.clean_camera_url("rtsp://10.0.0.8/live"), "rtsp://10.0.0.8/live")
        self.assertEqual(connection.clean_camera_url("http://user:secret@10.0.0.8/?action=stream"),
                         "http://user:secret@10.0.0.8/?action=stream")
        for bad in (None, 3, "file:///etc/passwd", "smb://printer/share", "ftp://cam/x", "http://",
                    "javascript:alert(1)", "http://cam/x\nY", "http://[::1/flv", " " * 5 + "not a url"):
            self.assertIsNone(connection.clean_camera_url(bad), bad)
        self.assertIsNone(connection.clean_camera_url("http://cam/" + ("a" * connection.CAMERA_URL_MAX)))


class Override(unittest.TestCase):
    def test_a_user_set_stream_replaces_the_printers_and_blank_does_not(self):
        announced = view(FLV)
        self.assertEqual(connection.camera_url_for(announced, PRINTER, override="", resolve=lambda host: None), "")
        self.assertEqual(connection.camera_url_for(announced, PRINTER, override=MJPEG), MJPEG)
        self.assertEqual(connection.camera_url_for(announced, PRINTER, override="  " + HTTPS + " \t"), HTTPS)
        self.assertEqual(connection.camera_url_for(announced, PRINTER, override=GO2RTC), GO2RTC)
        self.assertEqual(connection.camera_url_for(view("rtsp://203.0.113.9/live"), "127.0.0.1", override=MJPEG), MJPEG)

    def test_an_unusable_override_falls_back_to_the_printers_own_stream(self):
        own = "http://printer.local:18088/flv"
        self.assertEqual(connection.camera_url_for(view(own), "printer.local", override="file:///etc/passwd"), own)
        self.assertEqual(connection.camera_url_for(view(own), "printer.local", override=""), own)
        self.assertEqual(connection.camera_url_for(view("http://203.0.113.9/x"), "printer.local",
                                                   override="javascript:alert(1)", resolve=lambda host: None), "")   # no real DNS

    def test_an_override_is_opened_while_the_printer_is_offline(self):
        """KBR-014 (owner decision): a Settings stream is its own camera; the printer's own stream still waits."""
        self.assertEqual(connection.camera_url_for(view(FLV, connected=False), PRINTER, override=MJPEG), MJPEG)
        self.assertEqual(connection.camera_url_for(None, PRINTER, override=HTTPS), HTTPS)
        self.assertEqual(connection.camera_url_for(view(FLV, connected=False), PRINTER, override=""), "")

    def test_an_override_does_not_resolve_anything(self):
        def boom(host):
            raise AssertionError(host)
        self.assertEqual(connection.camera_url_for(view("http://203.0.113.9/x"), PRINTER, override=HTTPS, resolve=boom), HTTPS)


class HostnameAndIp(unittest.TestCase):
    def test_an_announced_ip_the_printer_name_resolves_to_is_the_printer(self):
        def resolve(host):
            self.assertEqual(host, PRINTER.lower())
            return ips(IP)
        self.assertEqual(connection.camera_url_for(view(FLV), PRINTER, resolve=resolve), FLV)
        self.assertEqual(connection.camera_url_for(view("http://%s:18088/live/token" % IP), "maschinmitdruck",
                                                   resolve=resolve), "http://%s:18088/live/token" % IP)

    def test_the_same_spelling_never_looks_up(self):
        def boom(host):
            raise AssertionError(host)
        url = "http://PRINTER.local:8080/flv"
        self.assertEqual(connection.camera_url_for(view(url), "printer.LOCAL", resolve=boom), url)

    def test_another_spelling_of_the_same_literal_ip_matches_without_dns(self):
        def boom(host):
            raise AssertionError(host)
        url = "http://[fe80:0:0:0:0:0:0:1]/flv"
        self.assertEqual(connection.camera_url_for(view(url), "FE80::1", resolve=boom), url)
        mapped = "http://[::ffff:10.42.20.240]/flv"
        self.assertEqual(connection.camera_url_for(view(mapped), "10.42.20.240", resolve=boom), mapped)

    def test_a_third_party_host_is_still_refused(self):
        logs = []
        asked = []

        def resolve(host):
            asked.append(host)
            return ips(IP)   # even a name that happens to point at the printer is not the printer's announcement
        for url in ("http://203.0.113.9/live", "http://169.254.169.254/latest/meta-data",
                    "rtsp://evil.example/live", "http://not-the-printer.local/flv"):
            self.assertEqual(connection.camera_url_for(view(url), PRINTER, logs.append, resolve=resolve), "", url)
        self.assertEqual(asked, [PRINTER.lower(), PRINTER.lower()])   # the two announced IPs; the names were not looked up
        self.assertNotIn("evil.example", asked)
        self.assertNotIn("not-the-printer.local", asked)
        self.assertEqual(len(logs), 4)
        self.assertTrue(all("not opened" in line for line in logs))
        self.assertIn("203.0.113.9", logs[0])
        self.assertIn("evil.example", logs[2])

    def test_a_name_resolving_to_loopback_or_a_non_host_address_does_not_open_it(self):
        """A printer can't point the camera at this computer's own services (or 0.0.0.0, multicast) through its name."""
        for announced in ("127.0.0.1", "0.0.0.0", "224.0.0.251", "::1"):
            url = "http://%s/flv" % ("[%s]" % announced if ":" in announced else announced)
            self.assertEqual(connection.camera_url_for(view(url), PRINTER, resolve=lambda host, a=announced: ips(a, IP)),
                             "", url)

    def test_a_lookup_that_fails_or_hangs_does_not_open_the_stream(self):
        url = view(FLV)
        for found in (None, (), frozenset()):
            self.assertEqual(connection.camera_url_for(url, PRINTER, resolve=lambda host, found=found: found), "")
        def broken(host):
            raise OSError("dns")
        self.assertEqual(connection.camera_url_for(url, PRINTER, resolve=broken), "")

    def test_only_stream_schemes_on_the_printer_are_returned(self):
        for url in ("file://%s/etc/passwd" % IP, "smb://%s/share" % IP):
            self.assertEqual(connection.camera_url_for(view(url), PRINTER, resolve=lambda host: ips(IP)), "")

    def test_resolve_host_uses_the_lookup_and_caches_it(self):
        connection._resolve_cache.clear()
        calls = []

        def getaddrinfo(host, port, type=0):
            calls.append(host)
            return [(2, 1, 6, "", (IP, 0))]
        self.assertEqual(connection.resolve_host(PRINTER, getaddrinfo=getaddrinfo), ips(IP))
        self.assertEqual(connection.resolve_host(PRINTER, getaddrinfo=getaddrinfo), ips(IP))
        self.assertEqual(calls, [PRINTER.lower()])
        self.assertEqual(connection.resolve_host(IP, getaddrinfo=lambda *a: (_ for _ in ()).throw(AssertionError("lookup"))),
                         ips(IP))

    def test_a_lookup_error_or_timeout_is_cached_as_a_failure(self):
        connection._resolve_cache.clear()
        calls = []

        def getaddrinfo(host, port, type=0):
            calls.append(host)
            raise OSError("no name")
        self.assertIsNone(connection.resolve_host("no-such.invalid", getaddrinfo=getaddrinfo))
        self.assertIsNone(connection.resolve_host("no-such.invalid", getaddrinfo=getaddrinfo))
        self.assertEqual(calls, ["no-such.invalid"])
        connection._resolve_cache.clear()
        calls.clear()

        gate = threading.Event()

        def hang(host, port, type=0):
            calls.append(host)
            gate.wait(5)
            return []
        started = time.monotonic()
        self.assertIsNone(connection.resolve_host("slow.invalid", timeout=0.05, getaddrinfo=hang))
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertIsNone(connection.resolve_host("slow.invalid", timeout=0.05, getaddrinfo=hang))
        self.assertEqual(calls, ["slow.invalid"])   # the timeout is remembered; the camera tick does not wait again
        gate.set()   # no lookup thread outlives the test (test_camera checks for leftover threads)
        lookup = connection._resolving.get("slow.invalid")
        if lookup is not None:
            lookup.join(5)
        connection._resolve_cache.clear()


class TheUiThreadNeverWaitsForDns(unittest.TestCase):
    def test_without_waiting_the_answer_is_there_once_the_lookup_is_done(self):
        connection._resolve_cache.clear()
        gate = threading.Event()

        def getaddrinfo(host, port, type=0):
            gate.wait(5)
            return [(2, 1, 6, "", (IP, 0))]
        started = time.monotonic()
        self.assertIs(connection.resolve_host("ui.invalid", timeout=0, getaddrinfo=getaddrinfo), connection.PENDING)
        self.assertLess(time.monotonic() - started, 0.5)
        gate.set()
        deadline = time.monotonic() + 5
        while connection.resolve_host("ui.invalid", timeout=0, getaddrinfo=getaddrinfo) is connection.PENDING \
                and time.monotonic() < deadline:   # not answered yet is not remembered as a failure
            time.sleep(0.02)
        self.assertEqual(connection.resolve_host("ui.invalid", timeout=0, getaddrinfo=getaddrinfo), ips(IP))
        connection._resolve_cache.clear()

    def test_without_waiting_an_expired_answer_stands_while_it_is_looked_up_again(self):
        connection._resolve_cache.clear()
        connection._resolve_cache["stale.invalid"] = (time.monotonic() - 1, ips(IP))
        gate = threading.Event()

        def getaddrinfo(host, port, type=0):
            gate.wait(5)
            return [(2, 1, 6, "", ("192.0.2.7", 0))]
        self.assertEqual(connection.resolve_host("stale.invalid", timeout=0, getaddrinfo=getaddrinfo), ips(IP))
        gate.set()
        lookup = connection._resolving.get("stale.invalid")
        if lookup is not None:
            lookup.join(5)
        self.assertEqual(connection.resolve_host("stale.invalid", timeout=0, getaddrinfo=getaddrinfo), ips("192.0.2.7"))
        connection._resolve_cache.clear()

    def test_a_lookup_that_crashes_or_cannot_start_is_tried_again(self):
        connection._resolve_cache.clear()

        def crash(host, port, type=0):
            raise RuntimeError("resolver bug")
        self.assertIsNone(connection.resolve_host("crash.invalid", getaddrinfo=crash))
        self.assertNotIn("crash.invalid", connection._resolving)
        connection._resolve_cache.clear()
        with mock.patch.object(connection.threading.Thread, "start", side_effect=RuntimeError("can't start new thread")):
            self.assertIsNone(connection.resolve_host("nostart.invalid", getaddrinfo=crash))
        self.assertNotIn("nostart.invalid", connection._resolving)
        good = lambda host, port, type=0: [(2, 1, 6, "", (IP, 0))]
        connection._resolve_cache.clear()
        self.assertEqual(connection.resolve_host("nostart.invalid", getaddrinfo=good), ips(IP))
        connection._resolve_cache.clear()

    def test_a_lookup_not_answered_yet_is_not_logged_as_a_refusal(self):
        """The printer agent never waits: until the name is answered its stream is "", without a false log line,
        and the URL is not marked refused, so a real refusal later is still logged."""
        connection._resolve_cache.clear()
        gate = threading.Event()

        def getaddrinfo(host, port, type=0):
            gate.wait(5)
            return [(2, 1, 6, "", (IP, 0))]
        resolve = lambda name: connection.resolve_host(name, timeout=0, getaddrinfo=getaddrinfo)
        self.assertIs(resolve("pending.invalid"), connection.PENDING)
        self.assertIsNot(frozenset(), connection.PENDING)   # a real empty answer is a refusal, not "not yet"
        empty = []
        self.assertEqual(connection.camera_url_for(view(FLV), PRINTER, empty.append, set(),
                                                   resolve=lambda name: frozenset()), "")
        self.assertEqual(len(empty), 1)
        logs, refused = [], set()
        self.assertEqual(connection.camera_url_for(view(FLV), "pending.invalid", logs.append, refused, resolve=resolve), "")
        self.assertEqual((logs, refused), ([], set()))
        gate.set()
        lookup = connection._resolving.get("pending.invalid")
        if lookup is not None:
            lookup.join(5)
        self.assertEqual(connection.camera_url_for(view(FLV), "pending.invalid", logs.append, refused, resolve=resolve), FLV)
        self.assertEqual(connection.resolve_host("pending.invalid", timeout=0.5, getaddrinfo=getaddrinfo), ips(IP))
        connection._resolve_cache.clear()

    def test_one_lookup_per_name_at_a_time(self):
        connection._resolve_cache.clear()
        gate, calls = threading.Event(), []

        def getaddrinfo(host, port, type=0):
            calls.append(host)
            gate.wait(5)
            return [(2, 1, 6, "", (IP, 0))]
        workers = [threading.Thread(target=connection.resolve_host, args=("once.invalid",),
                                    kwargs={"getaddrinfo": getaddrinfo}) for _ in range(3)]
        for w in workers:
            w.start()
        time.sleep(0.2)
        gate.set()
        for w in workers:
            w.join(5)
        self.assertEqual(calls, ["once.invalid"])
        connection._resolve_cache.clear()


class WhichPlayer(unittest.TestCase):
    def test_the_rules_the_page_shares(self):
        """ui/tests/unit/stream.test.ts checks ui/src/core/stream.ts against the same cases."""
        with open(os.path.join(ROOT, "ui", "tests", "unit", "stream-cases.json"), encoding="utf-8") as f:
            cases = json.load(f)
        self.assertGreater(len(cases), 10)
        for case in cases:
            with self.subTest(case["url"]):
                self.assertIs(connection.stream_needs_ffmpeg(case["url"]), case["ffmpeg"])
                self.assertIs(connection.is_mjpeg_url(case["url"]), case["mjpeg"])
                # exactly one of the three ways to read it
                self.assertIs(connection.relay_candidate(case["url"]), not case["ffmpeg"] and not case["mjpeg"])

    def test_an_mjpeg_address_is_known_whatever_its_scheme_or_login(self):
        for url in (MJPEG, HTTPS, GO2RTC, "http://u:p@cam/x.MJPG", "http://[hidden]@10.0.0.8/?action=stream"):
            self.assertTrue(connection.mjpeg_shape(url), url)
        for url in ("", None, "rtsp://10.0.0.8/live", "https://cam/live.flv", "http://[::1/x.mjpg"):
            self.assertFalse(connection.mjpeg_shape(url), url)


class SavedPrinterStream(unittest.TestCase):
    def test_the_printer_in_use_and_another_saved_printer(self):
        shop = "http://10.0.0.5:8080/?action=stream"
        desk = "https://cam.example/w/?action=stream"
        target = service.Target("10.0.0.5", camera_url=shop, saved=[
            {"id": "a", "name": "Shop", "host": "10.0.0.5", "cloud": "", "camera_url": shop},
            {"id": "b", "name": "Desk", "host": "10.0.0.6", "cloud": "", "camera_url": desk}])
        self.assertEqual(connection.camera_override(target, "10.0.0.5"), shop)
        self.assertEqual(connection.camera_override(target, "10.0.0.6"), desk)
        self.assertEqual(connection.camera_override(target, "10.0.0.7"), "")
        self.assertEqual(connection.camera_override(None, "10.0.0.5"), "")


class ResolveDoesNotBlockTheCallerPastTheTimeout(unittest.TestCase):
    def test_the_lookup_thread_is_not_the_caller(self):
        connection._resolve_cache.clear()
        seen = []

        def getaddrinfo(host, port, type=0):
            seen.append(threading.current_thread().name)
            return [(2, 1, 6, "", ("192.0.2.10", 0))]
        connection.resolve_host("threaded.invalid", getaddrinfo=getaddrinfo)
        self.assertEqual(seen, ["kobracontrol-camera-dns"])
        connection._resolve_cache.clear()


if __name__ == "__main__":
    unittest.main()
