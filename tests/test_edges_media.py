"""Edge cases for the media and transport modules (mqtt.py, fmp4.py, camera.py, cloud.py, jobs.py) found in the
December 2026 review: malformed MQTT logins, dropped and stalled sockets, odd SPS headers and FLV framing, broken
camera callbacks, stalled relay connections, failing HTTPS and token searches, and print-job edge paths.
No printer, no ffmpeg and no Anycubic server is contacted: sockets, HTTP and processes are fakes.
Run: python3 -m unittest tests/test_edges_media.py -v"""

import copy
import io
import json
import os
import posixpath
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import bridge  # noqa: E402
import camera  # noqa: E402
import cloud  # noqa: E402
import connection  # noqa: E402
import fmp4  # noqa: E402
import jobs  # noqa: E402
import kobra  # noqa: E402
import mqtt  # noqa: E402
from test_camera import PipeTracker  # noqa: E402
from test_cloud import ACCESS, PRINTER, FakeApi, jwt  # noqa: E402
from test_fmp4 import SAMPLE  # noqa: E402


# ---------------------------------------------------------------------------------------------------------------- mqtt
class MqttOffline(unittest.TestCase):
    """Client paths driven with mock sockets, no broker."""

    def make(self, **kw):
        self.closes, self.messages = [], []
        c = mqtt.Client("h", 1, "x", on_close=self.closes.append,
                        on_message=lambda t, p: self.messages.append((t, p)), **kw)
        c._sock, c._open = mock.Mock(), True
        c._last_in = c._last_out = time.monotonic()
        return c

    def test_repr_names_host_port_and_id(self):
        self.assertEqual(repr(mqtt.Client("10.0.0.2", 9883, "kc")), "<mqtt.Client 10.0.0.2:9883 id=kc>")

    def test_connect_after_close_is_refused(self):
        c = mqtt.Client("h", 1, "x")
        c.close()
        c.close()   # twice: no error
        with self.assertRaises(mqtt.MqttError) as e:
            c.connect()
        self.assertIn("client is closed", str(e.exception))

    def connect_with(self, raw):
        c = mqtt.Client("h", 1, "x", timeout=1)
        with mock.patch.object(mqtt, "_dial", return_value=raw):
            c.connect()
        return c

    def test_plain_oserror_during_login_names_the_handshake(self):
        raw = mock.Mock()
        raw.sendall.side_effect = OSError(22, "Invalid argument")
        c = mqtt.Client("h", 1, "x")
        with mock.patch.object(mqtt, "_dial", return_value=raw):
            with self.assertRaises(mqtt.MqttError) as e:
                c.connect()
        self.assertIn("MQTT handshake with h:1 failed", str(e.exception))
        raw.close.assert_called()
        self.assertIsNone(c._sock)
        self.assertFalse(c.connected)

    def test_unexpected_exception_during_login_propagates_and_closes(self):
        raw = mock.Mock()
        raw.sendall.side_effect = RuntimeError("bug")
        c = mqtt.Client("h", 1, "x")
        with mock.patch.object(mqtt, "_dial", return_value=raw):
            with self.assertRaises(RuntimeError):
                c.connect()
        raw.close.assert_called()
        self.assertFalse(c.connected)

    def test_connack_deadline_reached_without_reading(self):
        c, sock = mqtt.Client("h", 1, "x", timeout=0), mock.Mock()
        with self.assertRaises(mqtt.MqttError) as e:
            c._await_connack(sock)
        self.assertIn("did not answer the MQTT login", str(e.exception))
        sock.recv.assert_not_called()

    def test_eof_during_login_blames_the_login(self):
        c, sock = mqtt.Client("h", 1, "x", timeout=2), mock.Mock()
        sock.recv.return_value = b""
        with self.assertRaises(mqtt.MqttError) as e:
            c._await_connack(sock)
        self.assertEqual(str(e.exception), mqtt.tr(mqtt.CLOSED_IN_LOGIN))

    def test_first_packet_not_connack_is_a_protocol_error(self):
        for first in (mqtt.packet(mqtt.SUBACK << 4, b"\x00\x01\x00"), mqtt.packet(mqtt.CONNACK << 4, b"\x00")):
            c, sock = mqtt.Client("h", 1, "x", timeout=2), mock.Mock()
            sock.recv.return_value = first
            with self.assertRaises(mqtt.MqttError) as e:
                c._await_connack(sock)
            self.assertIn("expected CONNACK", str(e.exception))

    def test_packets_after_connack_stay_for_the_reader(self):
        pub = mqtt.packet(mqtt.PUBLISH << 4, b"\x00\x01t" + b"hi")
        c, sock = mqtt.Client("h", 1, "x", timeout=2), mock.Mock()
        sock.recv.return_value = mqtt.packet(mqtt.CONNACK << 4, b"\x00\x00") + pub
        c._await_connack(sock)
        self.assertEqual(bytes(c._buf), pub)

    def test_subscribe_without_suback_times_out_and_forgets_the_waiter(self):
        c = self.make()
        with self.assertRaises(mqtt.MqttError) as e:
            c.subscribe("anycubic/#", timeout=0.01)
        self.assertIn("no SUBACK for anycubic/#", str(e.exception))
        self.assertEqual(c._acks, {})
        self.assertEqual(c._sock.sendall.call_args[0][0][0], mqtt.SUBSCRIBE << 4 | 2)

    def test_suback_for_an_unknown_packet_id_is_ignored(self):
        c = self.make()
        waiter = c._acks[1] = [threading.Event(), None]
        c._dispatch(mqtt.SUBACK, 0, b"\x00\x09\x00")
        self.assertFalse(waiter[0].is_set())
        self.assertIsNone(waiter[1])

    def test_close_while_io_lock_is_held_skips_disconnect_but_shuts_down(self):
        c = self.make()
        t = threading.Thread(target=lambda: None)
        t.start()
        t.join()
        c._thread = t
        c._io.acquire()
        try:
            c.close()
        finally:
            c._io.release()
        c._sock.sendall.assert_not_called()
        c._sock.shutdown.assert_called_once_with(socket.SHUT_RDWR)
        self.assertFalse(c.connected)

    def test_failed_write_with_failing_shutdown_still_reports(self):
        c = self.make()
        c._sock.sendall.side_effect = BrokenPipeError("pipe")
        c._sock.shutdown.side_effect = OSError("not connected")
        with self.assertRaises(mqtt.MqttError) as e:
            c.publish("t", "x")
        self.assertIn("send failed", str(e.exception))
        self.assertFalse(c.connected)

    def test_reader_oserror_releases_waiters_and_reports_once(self):
        c = self.make()
        waiter = c._acks[7] = [threading.Event(), None]
        c._recv = mock.Mock(side_effect=ConnectionResetError("reset by peer"))
        c._sock.close.side_effect = OSError("bad fd")
        c._run()
        self.assertTrue(waiter[0].is_set())
        self.assertEqual(len(self.closes), 1)
        self.assertIn("connection lost", self.closes[0])
        self.assertIn("reset by peer", self.closes[0])
        self.assertFalse(c.connected)

    def test_reader_end_after_close_reports_closed(self):
        c = self.make()
        c._closing = True
        c._run()
        self.assertEqual(self.closes, ["closed"])

    def test_tls_pending_bytes_are_read_without_select(self):
        c = self.make()
        c._sock.pending.return_value = 3   # a Mock cannot be registered with a selector: reaching recv proves the skip
        c._sock.recv.return_value = b"abc"
        self.assertEqual(c._recv(), b"abc")

    def test_partial_tls_record_timeout_is_not_an_error(self):
        c = self.make()
        c._sock.pending.return_value = 1
        c._sock.recv.side_effect = TimeoutError
        self.assertIsNone(c._recv())

    def test_publish_topic_with_invalid_utf8_is_replaced_not_raised(self):
        topic, payload = mqtt.parse_publish(0, b"\x00\x02\xff\xfe" + "é".encode())
        self.assertEqual(topic, "��")
        self.assertEqual(payload, "é".encode())

    def test_unicode_string_length_counts_bytes(self):
        self.assertEqual(mqtt._s("é"), b"\x00\x02\xc3\xa9")
        with self.assertRaises(mqtt.MqttError):
            mqtt._s("é" * 40000)


# ---------------------------------------------------------------------------------------------------------------- fmp4
class BitWriter:
    def __init__(self):
        self.bits = []

    def u(self, value, n):
        self.bits += [(value >> (n - 1 - i)) & 1 for i in range(n)]
        return self

    def ue(self, value):
        x = value + 1
        n = x.bit_length()
        return self.u(0, n - 1).u(x, n)

    def se(self, value):
        return self.ue(2 * value - 1 if value > 0 else -2 * value)

    def nal(self):
        bits = self.bits + [1] + [0] * (-(len(self.bits) + 1) % 8)   # rbsp_stop_one_bit, then zero padding
        return b"\x67" + bytes(int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8))


def baseline_sps(w_mbs=80, h_units=45, crop=None, profile=66):
    w = BitWriter().u(profile, 8).u(0, 8).u(30, 8).ue(0)
    if profile in fmp4.HIGH_PROFILES:
        w.ue(1).ue(0).ue(0).u(0, 1).u(0, 1)       # 4:2:0, 8 bit, no scaling matrix
    w.ue(0).ue(2).ue(1).u(0, 1).ue(w_mbs - 1).ue(h_units - 1).u(1, 1).u(1, 1)
    if crop:
        w.u(1, 1)
        for v in crop:
            w.ue(v)
    else:
        w.u(0, 1)
    return w.nal()


def flv(*tags, offset=9):
    head = b"FLV\x01\x01" + offset.to_bytes(4, "big") + bytes(offset - 9) + bytes(4)
    return head + b"".join(tags)


def tag(kind, ts, body):
    return (bytes([kind]) + len(body).to_bytes(3, "big") + (ts & 0xFFFFFF).to_bytes(3, "big") + bytes([ts >> 24])
            + bytes(3) + body + (11 + len(body)).to_bytes(4, "big"))


def avcc(sps, version=1):
    return bytes([version, sps[1], sps[2], sps[3], 0xFF, 0xE1]) + len(sps).to_bytes(2, "big") + sps + b"\x01\x00\x02\x68\xce"


def config_tag(sps, ts=0, version=1):
    return tag(9, ts, b"\x17\x00\x00\x00\x00" + avcc(sps, version))


def frame_tag(ts, key, data=b"\x00\x00\x00\x02\x65\x88"):
    return tag(9, ts, bytes([0x17 if key else 0x27, 1, 0, 0, 0]) + data)


class FlvFraming(unittest.TestCase):
    def test_header_waits_for_nine_bytes(self):
        r = fmp4.FlvReader()
        self.assertEqual(r.feed(b"FLV\x01"), [])
        self.assertFalse(r.header)

    def test_header_with_padding_waits_for_all_of_it(self):
        data = flv(tag(18, 0, b"meta"), offset=20)
        r = fmp4.FlvReader()
        self.assertEqual(r.feed(data[:15]), [])     # 9 header bytes known, 24 needed
        self.assertFalse(r.header)
        self.assertEqual(r.feed(data[15:]), [(18, 0, b"meta")])

    def test_extended_timestamp_byte_is_the_high_byte(self):
        r = fmp4.FlvReader()
        ts = 0x01ABCDEF   # past 4.6 hours of uptime the extension byte is in use
        self.assertEqual(r.feed(flv(tag(9, ts, b"x" * 5))), [(9, ts, b"x" * 5)])

    def test_audio_script_and_short_video_tags_are_skipped(self):
        rem = fmp4.Remuxer()
        self.assertEqual(rem.feed(flv(tag(8, 0, b"\xaf\x01audio"), tag(18, 0, b"onMetaData"), tag(9, 0, b"\x17\x01"))), [])


class SpsParsing(unittest.TestCase):
    def test_bits_exp_golomb_signed_values(self):
        b = fmp4.Bits(bytes([0b01001100]))   # ue 1 -> se +1, ue 2 -> se -1
        self.assertEqual((b.se(), b.se()), (1, -1))

    def test_more_than_31_leading_zeros_is_a_bad_sps(self):
        with self.assertRaises(fmp4.FlvError):
            fmp4.Bits(bytes(8)).ue()

    def test_reading_past_the_end_gives_zero_bits(self):
        self.assertEqual(fmp4.Bits(b"").u(8), 0)

    def test_baseline_1080p_uses_bottom_cropping(self):
        self.assertEqual(fmp4.sps_size(baseline_sps(120, 68, crop=(0, 0, 0, 4))), (1920, 1080))

    def test_high_profile_420_without_scaling(self):
        self.assertEqual(fmp4.sps_size(baseline_sps(80, 45, profile=100)), (1280, 720))

    def test_high_444_interlaced_with_scaling_lists_and_poc_type_1(self):
        w = BitWriter().u(244, 8).u(0, 8).u(40, 8).ue(0)
        w.ue(3).u(0, 1).ue(0).ue(0).u(0, 1).u(1, 1)     # 4:4:4, separate_colour_plane 0, scaling matrix present
        for i in range(12):
            if i == 0:
                w.u(1, 1).se(-8)                         # next scale 0 at once: the rest of the list is implied
            elif i == 1:
                w.u(1, 1)
                for _ in range(16):
                    w.se(0)
            elif i == 6:
                w.u(1, 1).se(5)
                for _ in range(63):
                    w.se(0)
            else:
                w.u(0, 1)
        w.ue(0).ue(1).u(0, 1).se(1).se(-1).ue(2).se(3).se(-2)   # pic_order_cnt_type 1 with a 2-frame cycle
        w.ue(1).u(0, 1).ue(39).ue(14).u(0, 1).u(0, 1).u(1, 1)   # 640 wide, 15 map units, field coded
        w.u(1, 1).ue(1).ue(1).ue(2).ue(0)                        # crop 1+1 px across, 2 units (x2 rows) on top
        self.assertEqual(fmp4.sps_size(w.nal()), (638, 476))


class RemuxEdges(unittest.TestCase):
    def test_the_same_sequence_header_twice_gives_one_init(self):
        sps = baseline_sps()
        events = fmp4.Remuxer().feed(flv(config_tag(sps), config_tag(sps, 40)))
        self.assertEqual([e[0] for e in events], ["init"])
        self.assertEqual(events[0][1], "avc1.42001e")

    def test_bad_avc_configuration_version_is_refused(self):
        with self.assertRaises(fmp4.FlvError):
            fmp4.Remuxer().feed(flv(config_tag(baseline_sps(), version=0)))

    def test_frames_before_any_config_are_dropped(self):
        rem = fmp4.Remuxer()
        self.assertEqual(rem.feed(flv(frame_tag(0, True), frame_tag(100, True))), [])
        self.assertIsNone(rem.pending)

    def test_new_config_mid_stream_drops_the_pending_frame(self):
        rem = fmp4.Remuxer()
        rem.feed(flv(config_tag(baseline_sps()), frame_tag(0, True)))
        events = rem.feed(config_tag(baseline_sps(120, 68, crop=(0, 0, 0, 4)), 50) + frame_tag(100, True))
        self.assertEqual([e[0] for e in events], ["init"])   # the old pending frame never reaches the new decoder
        self.assertEqual(rem.pending[0], 100)

    def test_unbelievable_gap_gets_the_default_duration(self):
        rem = fmp4.Remuxer()
        events = rem.feed(flv(config_tag(baseline_sps()), frame_tag(0, True), frame_tag(60000, False)))
        media = [e for e in events if e[0] == "media"]
        self.assertEqual(len(media), 1)
        self.assertEqual(rem.next_dts, fmp4.DEFAULT_DURATION)

# -------------------------------------------------------------------------------------------------------------- camera
class FakeProc:
    def __init__(self, kill_error=None, wait_error=None):
        self.kill_error, self.wait_error, self.calls = kill_error, wait_error, []

    def poll(self):
        return 0

    def kill(self):
        self.calls.append("kill")
        if self.kill_error:
            raise self.kill_error

    def wait(self, timeout=None):
        self.calls.append("wait")
        if self.wait_error:
            raise self.wait_error


class CameraEdges(unittest.TestCase):
    def make(self, **kw):
        self.logs, self.errors, self.frames = [], [], []
        opts = dict(get_url=lambda: "rtsp://127.0.0.1:1/live", on_frame=self.frames.append, ffmpeg_path="",
                    on_error=lambda r, t: self.errors.append((r, t)), popen=mock.Mock(side_effect=AssertionError),
                    backoff=(0.01, 0.02), log=self.logs.append)
        cam = camera.Camera(**{**opts, **kw})
        self.addCleanup(cam.close)
        return cam

    def test_set_ffmpeg_none_means_search(self):
        cam = self.make()
        cam.set_ffmpeg("/opt/ffmpeg")
        self.assertEqual(cam.ffmpeg_path, "/opt/ffmpeg")
        cam.set_ffmpeg(None)
        self.assertEqual(cam.ffmpeg_path, "")

    def test_fail_without_on_error_only_remembers(self):
        cam = self.make(on_error=None)
        cam._fail("failed", "x")
        self.assertEqual(cam._last_error, ("failed", "x"))

    def test_raising_on_error_is_logged_and_reported_once(self):
        calls = []

        def boom(reason, text):
            calls.append(reason)
            raise RuntimeError("ui gone")
        cam = self.make(on_error=boom)
        cam._fail("no_stream", "t")
        cam._fail("no_stream", "t")   # same reason and text: not again
        self.assertEqual(calls, ["no_stream"])
        self.assertTrue(any("on_error raised" in m and "ui gone" in m for m in self.logs))

    def test_kill_tolerates_a_dead_or_stuck_process(self):
        proc = FakeProc(kill_error=ProcessLookupError(3, "no such process"),
                        wait_error=subprocess.TimeoutExpired("ffmpeg", 5))
        camera.Camera._kill(proc)
        self.assertEqual(proc.calls, ["kill", "wait"])
        camera.Camera._kill(None)   # nothing running: no error

    def test_wait_oserror_is_tolerated(self):
        proc = FakeProc(wait_error=OSError("ECHILD"))
        camera.Camera._kill(proc)
        self.assertEqual(proc.calls, ["kill", "wait"])

    def test_idle_camera_ends_before_looking_for_ffmpeg(self):
        cam = self.make(clock=lambda: 1000.0, idle_s=15.0)
        with mock.patch.object(camera, "find_ffmpeg", side_effect=AssertionError("looked up")):
            cam._run()
        self.assertTrue(cam._stop.is_set())
        cam.popen.assert_not_called()

    def test_ffmpeg_that_cannot_start_closes_every_pipe(self):
        """The four pipe ends _session makes are each closed by it (PipeTracker: the camera's own descriptors)."""
        cam = self.make(popen=mock.Mock(side_effect=PermissionError(13, "Permission denied")))
        with PipeTracker() as pipes:
            got, text, changed = cam._session(["ffmpeg"], "rtsp://h/x", threading.Event())
            self.assertEqual(len(pipes.made), 4)
            self.assertEqual(pipes.open(), [])
        self.assertEqual((got, changed), (False, False))
        self.assertIn("Permission denied", text)

    def test_close_error_on_read_ends_is_swallowed(self):
        real, reads, closed = os, [], []

        class OsProxy:
            def __getattr__(self, name):
                return getattr(real, name)

            def pipe(self):
                r, w = real.pipe()
                reads.append(r)
                return r, w

            def close(self, fd):
                real.close(fd)
                closed.append(fd)
                if fd in reads:
                    raise OSError(9, "Bad file descriptor")
        proc = FakeProc()
        cam = self.make(popen=lambda *a, **k: proc)
        cam._touched = time.monotonic()
        with mock.patch.object(camera, "os", OsProxy()):
            got, text, changed = cam._session(["ffmpeg"], "rtsp://h/x", threading.Event())
        self.assertEqual((got, text, changed), (False, "", False))
        self.assertTrue(set(reads) <= set(closed))
        self.assertIsNone(cam._proc)
        self.assertIn("kill", proc.calls)

    def test_stderr_tail_is_the_last_non_empty_line(self):
        def popen(cmd, stdin, stdout, stderr, **kw):
            self.assertEqual(kw, camera.NO_WINDOW)   # Windows: creationflags, so ffmpeg opens no console window
            os.write(stderr, b"first\nlast line \xff\n\n")
            return FakeProc()
        cam = self.make(popen=popen)
        cam._touched = time.monotonic()
        got, text, _ = cam._session(["ffmpeg"], "rtsp://h/x", threading.Event())
        self.assertFalse(got)
        self.assertEqual(text, "last line �")

    def test_raising_on_frame_is_logged_and_the_sender_goes_on(self):
        cam = self.make(clock=lambda: 1000.0)

        def boom(frame):
            cam._stop.set()
            raise RuntimeError("page gone")
        cam.on_frame = boom
        cam._latest = b"\xff\xd8x\xff\xd9"
        cam._send()
        self.assertTrue(any("on_frame raised" in m for m in self.logs))
        self.assertTrue(cam._awaiting)
        self.assertIsNone(cam._latest)

    def test_join_from_its_own_thread_does_not_self_join(self):
        cam = self.make()
        cam._threads = [threading.current_thread()]
        cam._join()   # joining the current thread would raise RuntimeError
        self.assertEqual(cam._threads, [])
        self.assertTrue(cam._stop.is_set())

    def test_start_after_close_starts_nothing(self):
        cam = self.make()
        cam.close()
        cam.start()
        self.assertEqual(cam._threads, [])


def fake_http(status=200, chunks=(), on_init=None, on_connect=None, on_request=None, on_read=None):
    """An http.client.HTTPConnection stand-in; `made` collects the instances."""
    made = []

    class Conn:
        def __init__(self, host, port, timeout=None):
            if on_init:
                on_init()
            self.host, self.port, self.timeout = host, port, timeout
            self.sock, self.requests, self.reads, self.closed = None, [], 0, False
            made.append(self)

        def connect(self):
            self.sock = mock.Mock()
            if on_connect:
                on_connect()

        def request(self, method, path):
            self.requests.append((method, path))
            if on_request:
                on_request()

        def getresponse(self):
            left = list(chunks)

            def read1(n):
                self.reads += 1
                if on_read:
                    on_read()
                return left.pop(0) if left else b""
            return types.SimpleNamespace(status=status, read1=read1)

        def close(self):
            self.closed = True
    return Conn, made


class RelayEdges(unittest.TestCase):
    URL = "http://127.0.0.1:18088/flv?token=abc"

    def make(self, connect, **kw):
        self.logs, self.videos = [], []
        relay = camera.Relay(lambda: self.URL, self.videos.append, connect=connect, log=self.logs.append, **kw)
        relay._touched = relay.clock()
        self.stop = relay._stop
        self.addCleanup(relay.close)
        return relay

    def test_an_old_session_answering_late_keeps_the_new_ones_init(self):
        """Review r2 (Gemini): after a quick stop/start the old connection's answer cleared the init segment the new
        connection had already set, so a player that attached again got none."""
        box = {}

        def newer_took_over():
            box["relay"]._sgen += 1
            box["relay"]._init = "new init"
        conn, _ = fake_http(on_request=newer_took_over)
        relay = box["relay"] = self.make(conn)
        relay._session(self.URL, self.stop)
        self.assertEqual(relay._init, "new init")

    def test_http_error_status_is_a_failure_with_the_status(self):
        conn, made = fake_http(status=404)
        relay = self.make(conn)
        self.assertEqual(relay._session(self.URL, self.stop), (False, "failed", "HTTP 404", False))
        self.assertEqual((made[0].host, made[0].port, made[0].timeout), ("127.0.0.1", 18088, camera.STALL_S))
        self.assertEqual(made[0].requests, [("GET", "/flv?token=abc")])
        self.assertTrue(made[0].closed)
        self.assertEqual(self.videos, [])

    def test_connection_refused_at_construction(self):
        def refuse():
            raise ConnectionRefusedError(61, "Connection refused")
        conn, made = fake_http(on_init=refuse)
        relay = self.make(conn)
        got, reason, error, changed = relay._session(self.URL, self.stop)
        self.assertEqual((got, reason, changed), (False, "failed", False))
        self.assertIn("Connection refused", error)
        self.assertEqual(made, [])

    def test_stop_during_connect_sends_no_request(self):
        conn, made = fake_http(on_connect=lambda: (self.stop.set(), time.sleep(0.3)))
        relay = self.make(conn)
        self.assertFalse(relay._session(self.URL, self.stop)[0])
        self.assertEqual(made[0].requests, [])
        self.assertTrue(made[0].closed)

    def test_stop_during_request_reads_nothing_and_unblocks_the_socket(self):
        conn, made = fake_http(chunks=[SAMPLE], on_request=lambda: (self.stop.set(), time.sleep(0.3)))
        relay = self.make(conn)
        self.assertFalse(relay._session(self.URL, self.stop)[0])
        self.assertEqual(made[0].reads, 0)
        made[0].sock.shutdown.assert_called_with(socket.SHUT_RDWR)

    def test_stop_during_a_read_delivers_nothing_from_it(self):
        conn, made = fake_http(chunks=[SAMPLE], on_read=lambda: (self.stop.set(), time.sleep(0.3)))
        relay = self.make(conn)
        got = relay._session(self.URL, self.stop)[0]
        self.assertFalse(got)
        self.assertEqual(self.videos, [])

    def test_shutdown_error_on_a_dead_socket_is_ignored(self):
        def stall():
            made[0].sock.shutdown.side_effect = OSError("not connected")
            self.stop.set()
            time.sleep(0.3)
        conn, made = fake_http(on_request=stall)
        relay = self.make(conn)
        self.assertFalse(relay._session(self.URL, self.stop)[0])

    def test_idle_session_stops_itself(self):
        conn, made = fake_http(on_connect=lambda: time.sleep(0.3))
        relay = self.make(conn, idle_s=15.0)
        relay._touched = relay.clock() - 100
        got, _, _, changed = relay._session(self.URL, self.stop)
        self.assertTrue(self.stop.is_set())
        self.assertEqual((got, changed), (False, False))

    def test_idle_relay_never_connects(self):
        conn, made = fake_http()
        relay = self.make(conn, clock=lambda: 1000.0)
        relay._touched = 0.0
        relay._run()
        self.assertEqual(made, [])
        self.assertTrue(self.stop.is_set())

    def test_raising_on_video_is_logged(self):
        relay = self.make(fake_http()[0])
        relay.on_frame = mock.Mock(side_effect=RuntimeError("player gone"))
        relay._emit(("init", "avc1.640028", b"init"))
        self.assertTrue(any("on_video raised" in m and "player gone" in m for m in self.logs))
        self.assertEqual(relay._init, {"codec": "avc1.640028", "init": b"init"})

    def test_resend_init_after_stop_sends_nothing(self):
        relay = self.make(fake_http()[0])
        relay._init = {"codec": "c", "init": b"i"}
        relay.stop()
        relay.resend_init()
        self.assertEqual(self.videos, [])

    def test_https_or_empty_url_is_no_stream(self):
        urls = iter(["https://h/x", "http://"])
        errors = []
        conn, made = fake_http()
        relay = camera.Relay(lambda: next(urls, None), lambda m: None, on_error=lambda r, t: errors.append(r),
                             connect=conn, log=lambda m: None)
        self.addCleanup(relay.close)
        relay._touched = relay.clock()
        threading.Timer(0.8, relay._stop.set).start()
        relay._run()
        self.assertEqual(errors[:1], ["no_stream"])
        self.assertEqual(made, [])

# --------------------------------------------------------------------------------------------------------------- cloud
class CloudParsing(unittest.TestCase):
    def test_jwt_claims_of_garbage_is_empty(self):
        for token in (None, 5, "nodots", "a.!!!.c", "a.%s.c" % "W10", "a.éé.c"):   # W10 = "[]"
            self.assertEqual(cloud.jwt_claims(token), {}, token)

    def test_obj_of_broken_json_string_is_empty(self):
        self.assertEqual(cloud._obj("{not json"), {})
        self.assertEqual(cloud._obj('{"a": 1}'), {"a": 1})
        self.assertEqual(cloud._obj("[1]"), {})

    def test_linux_folders_follow_xdg(self):
        with mock.patch.object(cloud, "os", types.SimpleNamespace(path=posixpath)):
            dirs = cloud.slicer_dirs("linux", {"HOME": "/home/u", "XDG_CONFIG_HOME": "/cfg"})
            self.assertEqual(dirs, ["/cfg/AnycubicSlicerNext", "/cfg/Anycubic Slicer Next",
                                    "/" "home/u/.local/share/AnycubicSlicerNext", "/" "home/u/.local/share/Anycubic Slicer Next"])
            self.assertEqual(cloud.slicer_dirs("linux", {"HOME": "/h"})[0], "/h/.config/AnycubicSlicerNext")

    def test_der_int_refuses_a_non_integer(self):
        with self.assertRaises(ValueError):
            cloud._der_int(b"\x30\x01\x00", 0)

    def test_rsa_message_too_long(self):
        with self.assertRaises(ValueError):
            cloud.rsa_encrypt(b"x" * 250)

    def test_rsa_padding_never_contains_zero_bytes(self):
        p, q, e = 2 ** 61 - 1, 2 ** 89 - 1, 65537   # two Mersenne primes: a 150-bit toy key
        n, d = p * q, pow(e, -1, (p - 1) * (q - 1))
        rolls = iter([bytes(16), b"\x00\x05" * 8, b"\x07" * 16])   # all zero first, then half zero
        out = cloud.rsa_encrypt(b"k", key=(n, e), random=lambda k: next(rolls)[:k])
        k = (n.bit_length() + 7) // 8
        em = pow(int.from_bytes(out, "big"), d, n).to_bytes(k, "big")
        self.assertEqual(em[:2], b"\x00\x02")
        ps, sep, message = em[2:].partition(b"\x00")
        self.assertEqual((sep, message), (b"\x00", b"k"))
        self.assertEqual(len(ps), k - 1 - 3)
        self.assertNotIn(0, ps)

    def test_tls_context_survives_an_openssl_without_seclevel(self):
        with mock.patch.object(ssl.SSLContext, "set_ciphers", side_effect=ssl.SSLError("no cipher match")):
            ctx = cloud.tls_context()
        self.assertEqual(ctx.minimum_version, ssl.TLSVersion.TLSv1_2)
        self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)

    def test_box_report_keeps_the_head_model_and_drops_boxes_without_ids(self):
        report = cloud.box_report({"multi_color_box": [{"id": "x"}, {"id": 0, "model_id": 40001}], "head_tools_model": 3})
        self.assertEqual(report["data"], {"multi_color_box": [{"id": 0, "model_id": 40001}], "head_tools_model": 3})
        self.assertIsNone(cloud.box_report({"multi_color_box": "nope"}))


class TokenStoreEdges(unittest.TestCase):
    def test_save_without_a_folder_writes_in_place(self):
        with mock.patch.object(cloud.certs, "_write_private") as write, mock.patch.object(cloud.os, "makedirs") as mk:
            cloud.TokenStore("cloud.json").save({"token": "t"})
        mk.assert_not_called()
        write.assert_called_once_with("cloud.json", '{"token": "t"}')

    def test_clear_of_a_missing_file_is_quiet_and_load_of_junk_is_empty(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        store = cloud.TokenStore(os.path.join(folder, "cloud.json"))
        store.clear()
        for content in ("not json", "[1, 2]", '{"token": 5, "email": "é@x"}'):
            with open(store.path, "w", encoding="utf-8") as f:
                f.write(content)
            self.assertEqual(store.load(), {"email": "é@x"} if "email" in content else {})


class TokenSearch(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)

    def write(self, rel, text="x"):
        path = os.path.normpath(os.path.join(self.dir, rel))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def test_depth_bound(self):
        self.write("r/top.log")
        self.write("r/a/one.log")
        self.write("r/a/b/two.log")
        self.write("r/a/b/c/three.log")
        with mock.patch.object(cloud, "TOKEN_MAX_DEPTH", 2):
            found = cloud._token_files([os.path.join(self.dir, "r")], [], time.monotonic() + 10)
        self.assertEqual(sorted(os.path.basename(f) for f in found), ["one.log", "top.log", "two.log"])

    def test_scan_bound_stops_every_root(self):
        for root in ("r1", "r2"):
            for i in range(3):
                self.write("%s/f%d.log" % (root, i))
        with mock.patch.object(cloud, "TOKEN_SCAN", 2):
            found = cloud._token_files([os.path.join(self.dir, "r1"), os.path.join(self.dir, "r2")], [], time.monotonic() + 10)
        self.assertEqual(len(found), 2)
        self.assertTrue(all(os.sep + "r1" + os.sep in f for f in found))

    def test_deadline_already_past_finds_nothing(self):
        self.write("r/a.log")
        self.assertEqual(cloud._token_files([os.path.join(self.dir, "r")], [], time.monotonic() - 1), [])

    def test_stat_errors_skip_the_file_and_denials_are_noted(self):
        denied_path, gone_path = self.write("r/denied.log"), self.write("r/gone.log")
        ok = self.write("r/ok.log")
        real_stat = os.stat
        errors = []

        def stat(path, *a, **k):
            if path == denied_path:
                errors.append(path)
                raise PermissionError(13, "denied", path)
            if path == gone_path:
                errors.append(path)
                raise FileNotFoundError(2, "gone", path)
            return real_stat(path, *a, **k)
        denied = []
        with mock.patch.object(cloud.os, "stat", stat):
            found = cloud._token_files([os.path.join(self.dir, "r")], denied, time.monotonic() + 10)
        self.assertEqual(found, [ok])
        self.assertEqual(denied, [denied_path])
        self.assertCountEqual(errors, [denied_path, gone_path])

    def test_walk_refused_by_the_audit_hook(self):
        denied = []
        with mock.patch.object(cloud.os, "walk", side_effect=PermissionError("audit")):
            self.assertEqual(cloud._token_files(["/nowhere"], denied, time.monotonic() + 10), [])
        self.assertEqual(denied, ["/nowhere"])

    @unittest.skipIf(os.name == "nt" or os.geteuid() == 0, "needs POSIX permissions as a normal user")
    def test_unreadable_folder_and_file_are_reported_as_denied(self):
        self.write("r/locked/inside.log")
        locked = os.path.join(self.dir, "r", "locked")
        unreadable = self.write("r/token.log", "id_token=" + ACCESS)
        os.chmod(locked, 0)
        os.chmod(unreadable, 0)
        self.addCleanup(os.chmod, locked, 0o700)
        with self.assertRaises(PermissionError) as e:
            cloud.find_slicer_token([os.path.join(self.dir, "r")], now=0)
        self.assertIn(str(e.exception), (locked, unreadable))

    def test_exp_that_is_not_a_number_is_skipped(self):
        good = jwt({"exp": 4102444800, "email": "a@b"})
        self.write("r/a.log", "id_token=%s id_token=%s id_token=%s" % (jwt({"exp": "soon"}), jwt({"exp": [1]}), good))
        self.assertEqual(cloud.find_slicer_token([os.path.join(self.dir, "r")], now=0), good)
        self.write("r/a.log", "id_token=" + jwt({"exp": "soon"}))
        self.assertEqual(cloud.find_slicer_token([os.path.join(self.dir, "r")], now=0), "")

    def test_read_error_skips_the_file(self):
        path = self.write("r/a.log", "id_token=" + ACCESS)
        with mock.patch.object(cloud, "_tokens_in", side_effect=IsADirectoryError(21, "is a directory", path)):
            self.assertEqual(cloud.find_slicer_token([os.path.join(self.dir, "r")], now=0), "")

    def test_time_bound_reached_before_reading(self):
        path = self.write("r/a.log", "id_token=" + ACCESS)

        def slow(dirs, denied, deadline):
            time.sleep(0.1)
            return [path]
        with mock.patch.object(cloud, "_token_files", slow):
            self.assertEqual(cloud.find_slicer_token([os.path.join(self.dir, "r")], now=0, seconds=0.05), "")


class FakeHTTPS:
    """http.client.HTTPSConnection stand-in; class attributes pick the failure."""
    made, error, status = [], None, 201

    def __init__(self, host, port, timeout=None, context=None):
        self.host, self.port, self.timeout, self.context = host, port, timeout, context
        self.headers, self.sent, self.closed, self.request_args = {}, [], False, None
        FakeHTTPS.made.append(self)

    def request(self, method, path, body=None, headers=None):
        if self.error:
            raise self.error
        self.request_args = (method, path, body, headers)

    def putrequest(self, method, path, skip_accept_encoding=False):
        self.request_args = (method, path, skip_accept_encoding)

    def putheader(self, k, v):
        self.headers[k] = v

    def endheaders(self):
        pass

    def send(self, chunk):
        self.sent.append(chunk)

    def getresponse(self):
        return types.SimpleNamespace(status=self.status, read=lambda n: b'{"code":1}'[:n])

    def close(self):
        self.closed = True


class HttpsEdges(unittest.TestCase):
    def setUp(self):
        FakeHTTPS.made, FakeHTTPS.error, FakeHTTPS.status = [], None, 201
        patcher = mock.patch("http.client.HTTPSConnection", FakeHTTPS)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_plain_request(self):
        self.assertEqual(cloud.https("GET", "h.example", "/x", {"A": "1"}), (201, b'{"code":1}'))
        conn = FakeHTTPS.made[0]
        self.assertEqual((conn.port, conn.timeout, conn.request_args), (443, 30, ("GET", "/x", None, {"A": "1"})))
        self.assertTrue(conn.closed)

    def test_streamed_body_in_pieces_with_progress(self):
        data, progress = os.urandom(150000), []
        status, _ = cloud.https("PUT", "s3", "/f", {"T": "x"}, io.BytesIO(data), 600, len(data),
                                lambda a, b: progress.append((a, b)))
        conn = FakeHTTPS.made[0]
        self.assertEqual(status, 201)
        self.assertEqual(b"".join(conn.sent), data)
        self.assertEqual([len(c) for c in conn.sent], [65536, 65536, 18928])
        self.assertEqual(progress, [(65536, 150000), (131072, 150000), (150000, 150000)])
        self.assertEqual(conn.headers, {"T": "x", "Content-Length": "150000"})
        self.assertTrue(conn.request_args[2])
        self.assertTrue(conn.closed)

    def test_cancel_stops_before_sending(self):
        with self.assertRaises(kobra.Cancelled):
            cloud.https("PUT", "s3", "/f", {}, io.BytesIO(b"abc"), size=3, cancelled=lambda: True)
        self.assertEqual(FakeHTTPS.made[0].sent, [])
        self.assertTrue(FakeHTTPS.made[0].closed)

    def test_short_file_is_refused(self):
        with self.assertRaises(cloud.CloudError) as e:
            cloud.https("PUT", "s3", "/f", {}, io.BytesIO(b"abc"), size=10)
        self.assertIn("ended before its size", str(e.exception))
        self.assertTrue(FakeHTTPS.made[0].closed)

    def test_network_failures_become_cloud_errors(self):
        import http.client
        for error, code in ((PermissionError("audit"), "denied"), (socket.timeout("timed out"), "unreachable"),
                            (ssl.SSLCertVerificationError("bad cert"), "unreachable"),
                            (http.client.RemoteDisconnected("gone"), "unreachable")):
            FakeHTTPS.error = error
            with self.assertRaises(cloud.CloudError) as e:
                cloud.https("GET", "h.example", "/x", {})
            self.assertEqual(e.exception.code, code, error)
            self.assertIn("h.example" if code == "denied" else "not reachable", str(e.exception))
            self.assertTrue(FakeHTTPS.made[-1].closed)


class AccountEdges(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.api, self.logs, self.sleeps = FakeApi(), [], []
        self.account = cloud.Account(os.path.join(self.dir, "cloud.json"), self.logs.append, http=self.api,
                                     sleep=self.sleeps.append)
        self.account.sign_in(ACCESS)

    def test_answer_without_json_object(self):
        for raw in (b"<html>bad gateway</html>", b"[1]", b"\xff\xfe"):
            self.account.http = lambda *a: (502, raw)
            with self.assertRaises(cloud.CloudError) as e:
                self.account.printers()
            self.assertIn("HTTP 502 without JSON", str(e.exception))

    def test_sign_in_without_session_token(self):
        for data in ({"token": ""}, {"token": 5}, "{broken", None):
            self.api.answers["/v3/public/loginWithAccessToken"] = {"code": 1, "data": data}
            with self.assertRaises(cloud.CloudError) as e:
                self.account.sign_in(ACCESS)
            self.assertIn("returned no session", str(e.exception))

    def test_sign_in_data_as_a_json_string(self):
        self.api.answers["/v3/public/loginWithAccessToken"] = {"code": 1, "data": json.dumps({"token": "wb2"})}
        self.assertEqual(self.account.sign_in("Bearer " + ACCESS), "someone@example.com")   # e-mail from the JWT
        self.assertEqual(self.account._data["token"], "wb2")

    def test_renew_without_a_stored_sign_in(self):
        fresh = cloud.Account(os.path.join(self.dir, "none.json"), http=self.api)
        self.assertFalse(fresh.renew())
        self.assertEqual(self.api.calls[-1]["path"], "/v3/public/loginWithAccessToken")   # only setUp's sign-in

    def test_renew_refused_is_logged_without_the_token(self):
        self.api.answers["/v3/public/loginWithAccessToken"] = {"code": 0, "msg": "expired"}
        self.assertFalse(self.account.renew())
        self.assertTrue(any("not renewed" in m and "expired" in m for m in self.logs))
        self.assertFalse([m for m in self.logs if ACCESS in m])

    def test_lock_without_https_address_uploads_nothing(self):
        self.api.answers["/v2/cloud_storage/lockStorageSpace"] = {"code": 1, "data": {"id": 77, "preSignUrl": "http://s3/x"}}
        with self.assertRaises(cloud.CloudError) as e:
            self.account.upload("a.gcode", io.BytesIO(b"G28"), 3)
        self.assertIn("no upload address", str(e.exception))
        self.assertEqual(self.api.puts, [])

    def test_upload_from_a_path_closes_the_file(self):
        path = os.path.join(self.dir, "plate é.gcode")
        with open(path, "wb") as f:
            f.write(b"G28\nG1 X1\n")
        opened = []

        def spy(*a, **k):
            opened.append(open(*a, **k))
            return opened[-1]
        with mock.patch.object(cloud, "open", spy, create=True):
            self.assertEqual(self.account.upload("p.gcode", path, 10), 101639520)
        self.assertEqual(self.api.puts[0]["data"], b"G28\nG1 X1\n")
        self.assertTrue(opened[0].closed)
        self.api.put_status = 500
        with mock.patch.object(cloud, "open", spy, create=True):
            with self.assertRaises(cloud.CloudError):
                self.account.upload("p.gcode", path, 10)
        self.assertTrue(opened[1].closed)

    def test_claim_without_file_id_deletes_the_object(self):
        self.api.answers["/v2/profile/newUploadFile"] = {"code": 1, "data": {}}
        with self.assertRaises(cloud.CloudError) as e:
            self.account.upload("a.gcode", io.BytesIO(b"G28"), 3)
        self.assertIn("no file id", str(e.exception))
        self.assertEqual(self.api.calls[-1]["body"], {"id": 77, "is_delete_cos": 1})

    def test_unlock_failure_does_not_fail_a_finished_upload(self):
        self.api.answers["/v2/cloud_storage/unlockStorageSpace"] = {"code": 0, "msg": "busy"}
        self.assertEqual(self.account.upload("a.gcode", io.BytesIO(b"G28"), 3), 101639520)
        self.assertTrue(any("not unlocked" in m for m in self.logs))

    def test_no_file_found_retries_then_gives_up(self):
        tries = []
        self.api.send_order = lambda b: tries.append(b) or {"code": 0, "msg": "No file found"}
        with self.assertRaises(cloud.CloudError):
            self.account.start_print(52074, 5)
        self.assertEqual(len(tries), cloud.NO_FILE_TRIES)
        self.assertEqual(self.sleeps, [cloud.NO_FILE_WAIT] * (cloud.NO_FILE_TRIES - 1))

    def test_other_order_errors_are_not_retried(self):
        tries = []
        self.api.send_order = lambda b: tries.append(b) or {"code": 0, "msg": "printer busy"}
        with self.assertRaises(cloud.CloudError):
            self.account.start_print(52074, 5)
        self.assertEqual((len(tries), self.sleeps), (1, []))

    def test_pause_of_a_job_that_is_not_printing_is_refused(self):
        self.api.projects = [{"id": 8, "printer_id": 52074, "print_status": 4, "pause": 0}]
        with self.assertRaises(cloud.CloudError) as e:
            self.account.control(52074, "pause")
        self.assertIn("not possible", str(e.exception))
        self.assertNotIn("/work/operation/sendOrder", self.api.paths())

    def test_mqtt_credentials_need_a_sign_in(self):
        self.account.sign_out()
        with self.assertRaises(cloud.CloudError) as e:
            self.account.mqtt_credentials(PRINTER)
        self.assertEqual(e.exception.code, "signed_out")


class CloudPrinterEdges(unittest.TestCase):
    def setUp(self):
        self.conn, self.inner = mock.Mock(printer_id="52074"), mock.Mock()
        self.printer = cloud.CloudPrinter(self.conn, self.inner)

    def test_connect_close_and_query_go_to_the_session_and_poll(self):
        self.printer.connect(False)
        self.inner.connect.assert_called_once_with(False)
        self.printer.query_info()
        self.conn.poll_now.assert_called_once_with()
        self.printer.close()
        self.inner.close.assert_called_once_with()
        self.assertEqual(self.printer.tls_fingerprint, "")

    def test_print_of_a_file_not_uploaded_here_is_refused(self):
        with self.assertRaises(cloud.CloudError) as e:
            self.printer.start_print({"filename": "other.gcode"})
        self.assertIn("other.gcode", str(e.exception))
        self.conn.account.start_print.assert_not_called()

    def test_resume_and_stop_are_orders_followed_by_a_poll(self):
        self.assertEqual(self.printer.resume_print("9"), {"state": "done", "code": 200})
        self.printer.stop_print("9")
        self.assertEqual(self.conn.account.control.call_args_list,
                         [mock.call("52074", action, "9", owner=self.conn.account.identity) for action in ("resume", "stop")])
        self.assertEqual(self.conn.poll_now.call_count, 2)

    def test_dunder_lookups_are_not_turned_into_refusals(self):
        with self.assertRaises(AttributeError):
            self.printer.__custom_protocol__
        self.assertIsInstance(copy.copy(self.printer), cloud.CloudPrinter)
        with self.assertRaises(cloud.CloudError):
            self.printer.move_axis(1, 1, 10)   # a kobra.Printer command with no cloud order
        with self.assertRaises(AttributeError):
            self.printer.send_gcode   # not a printer command at all


class CloudConnectionOpen(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.api, self.logs = FakeApi(), []
        self.account = cloud.Account(os.path.join(self.dir, "cloud.json"), http=self.api, sleep=lambda s: None)
        self.account.sign_in(ACCESS)
        self.conn = cloud.CloudConnection("cloud:52074", self.account, log=self.logs.append, tls=lambda: None)
        patcher = mock.patch.object(cloud.cloudlink, "LinkedPrinter")
        self.Printer = patcher.start()
        self.addCleanup(patcher.stop)
        self.inner = self.Printer.return_value

    def test_offline_printer_fails_before_any_broker_login(self):
        self.api.printers[0]["device_status"] = 2
        with mock.patch.object(self.account, "renew") as renew:
            self.assertFalse(self.conn._open())
        self.Printer.assert_not_called()
        renew.assert_not_called()
        self.assertIn("offline on Anycubic Cloud", self.conn.error)

    def test_broker_refusal_renews_the_token(self):
        self.inner.connect.side_effect = kobra.KobraError("not authorised", code=5)
        with mock.patch.object(self.account, "renew", return_value=True):
            self.assertFalse(self.conn._open())
        self.inner.close.assert_called_once_with()
        self.assertTrue(any("session renewed" in m for m in self.logs))

    def test_broker_refusal_with_renewal_refused_waits_for_a_new_sign_in(self):
        self.inner.connect.side_effect = kobra.KobraError("not authorised", code=4)
        with mock.patch.object(self.account, "renew", return_value=False):
            self.assertFalse(self.conn._open())
        self.assertFalse(any("session renewed" in m for m in self.logs))
        self.assertIn("Sign in again under Settings > Anycubic Cloud", self.conn.error)
        self.assertTrue(self.conn.held, "no retry on a timer: only a new sign-in (or Retry) tries again")
        self.assertFalse(self.conn.offline, "the account needs the user: said, not a calm offline state")

    def test_other_broker_errors_do_not_renew(self):
        self.inner.connect.side_effect = OSError("network down")
        with mock.patch.object(self.account, "renew") as renew:
            self.assertFalse(self.conn._open())
        renew.assert_not_called()

    def test_stopped_while_connecting_closes_the_session(self):
        self.conn._stop.set()
        self.assertFalse(self.conn._open())
        self.inner.close.assert_called_once_with()
        self.assertIsNone(self.conn.printer)
        self.assertFalse(self.conn.connected)

    def test_successful_open_replaces_the_old_printer(self):
        old = mock.Mock()
        self.conn.printer = old
        self.assertTrue(self.conn._open())
        old.close.assert_called_once_with()
        self.assertIs(self.Printer.call_args.args[1], self.account.links[(cloud.MQTT_HOST, cloud.MQTT_PORT)],
                      "the printer's MQTT is a channel on the account's one session")
        self.assertIsInstance(self.conn.printer, cloud.CloudPrinter)
        self.assertEqual(self.conn.error, "")

    def test_poll_is_throttled(self):
        self.conn._rest_at = time.monotonic() + 100
        before = len(self.api.calls)
        self.conn._poll()
        self.assertEqual(len(self.api.calls), before)

    def test_offline_initial_poll_closes_the_session(self):
        printer = self.conn.printer = mock.Mock()
        self.api.printers[0]["device_status"] = 2
        self.assertFalse(self.conn._poll(initial=True))
        printer.close.assert_called_once_with()
        self.assertTrue(self.conn.offline)
        self.assertIn("offline on Anycubic Cloud", self.conn.error)
        self.assertTrue(any("status not read" in m for m in self.logs))

    def test_transient_initial_poll_error_keeps_the_session(self):
        printer = self.conn.printer = mock.Mock()
        self.api.answers["/work/printer/getPrinters"] = {"code": 0, "msg": "try later"}
        self.conn._poll(initial=True)
        printer.close.assert_not_called()
        self.assertEqual(self.conn.error, "")
        self.assertTrue(any("status not read" in m for m in self.logs))

    def test_poll_without_ace_answer_still_reports_status(self):
        self.api.answers["/v2/printer/info?id=52074"] = {"code": 0, "msg": "nope"}
        self.conn._poll()
        self.assertEqual(self.conn.view()["printer_name"], "Shop K2")
        self.assertTrue(any("ACE not read" in m for m in self.logs))

    def test_no_certificate_is_pinned(self):
        self.conn.server_cert = "pinned"
        self.conn._note_certificate("ab:cd")
        self.assertIsNone(self.conn.server_cert)

# ---------------------------------------------------------------------------------------------------------------- jobs
def sliced(path, members):
    import zipfile
    with zipfile.ZipFile(path, "w") as z:
        for name, data in members.items():
            z.writestr(name, data)
    return path


SLICE_INFO = """<?xml version="1.0"?><config>
<plate><metadata key="index" value="2"/><filament id="1" used_g="1.5"/></plate>
<plate><metadata key="index" value="1"/><filament id="1" used_g="3.25"/><filament id="x" used_g="1"/>
<filament id="3" used_g="bad"/><filament id="4"/></plate></config>"""


class PlateSource(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)

    def file(self, name, data):
        path = os.path.join(self.dir, name)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def read(self, path, plate=1):
        with jobs.plate_source(path, plate) as (src, size, weights):
            return src.read(), size, weights

    def test_read_denied_by_orcaslicer_says_which_folder_to_allow(self):
        path = os.path.join(self.dir, "a.3mf")
        with mock.patch.object(jobs, "open", side_effect=PermissionError(13, "audit"), create=True):
            with self.assertRaises(kobra.KobraError) as e:
                self.read(path)
        self.assertEqual(e.exception.code, "denied")
        self.assertIn(os.path.join(self.dir, "*"), str(e.exception))

    def test_missing_file_names_the_os_reason(self):
        with self.assertRaises(kobra.KobraError) as e:
            self.read(os.path.join(self.dir, "gone.gcode"))
        self.assertIn("cannot read the sliced file", str(e.exception))
        self.assertIsNone(e.exception.code)

    def test_damaged_archive_is_never_sent_as_gcode(self):
        for name, data in (("a.gcode", b"PK\x03\x04broken"), ("b.3mf", b"G28\n"), ("c.3MF", b"")):
            with self.assertRaises(kobra.KobraError) as e:
                self.read(self.file(name, data))
            self.assertIn("damaged", str(e.exception))

    def test_plain_gcode_over_the_limit(self):
        path = self.file("big.gcode", b"G28\nG1 X1\n")
        with mock.patch.object(jobs, "GCODE_MAX", 4):
            with self.assertRaises(kobra.KobraError) as e:
                self.read(path)
        self.assertIn("larger than 1 GB", str(e.exception))

    def test_plate_member_over_the_limit_is_refused_before_reading(self):
        path = sliced(os.path.join(self.dir, "a.3mf"), {"Metadata/plate_1.gcode": "G28\n" * 10})
        with mock.patch.object(jobs, "GCODE_MAX", 8):
            with self.assertRaises(kobra.KobraError) as e:
                self.read(path)
        self.assertIn("larger than 1 GB", str(e.exception))

    def test_odd_plate_indexes_fall_back_to_plate_one(self):
        path = sliced(os.path.join(self.dir, "a.3mf"), {"Metadata/plate_1.gcode": "G28\n"})
        for plate in (0, -2, "abc", None, "", "1.5"):
            self.assertEqual(self.read(path, plate)[0], b"G28\n", plate)

    def test_weights_of_the_chosen_plate_skip_bad_entries(self):
        path = sliced(os.path.join(self.dir, "a.3mf"), {"Metadata/plate_1.gcode": "G28\n", "Metadata/plate_2.gcode": "G1\n",
                                                        "Metadata/slice_info.config": SLICE_INFO})
        self.assertEqual(self.read(path, 1)[2], {0: 3.25, 3: 0.0})
        self.assertEqual(self.read(path, 2)[2], {0: 1.5})

    def test_weights_absent_when_slice_info_is_broken_huge_or_for_another_plate(self):
        for info in ("<config><plate>", "<config/>", SLICE_INFO.replace('value="1"', 'value="9"')):
            path = sliced(os.path.join(self.dir, "a.3mf"), {"Metadata/plate_1.gcode": "G28\n", "Metadata/slice_info.config": info})
            self.assertEqual(self.read(path)[2], {}, info)
        path = sliced(os.path.join(self.dir, "a.3mf"), {"Metadata/plate_1.gcode": "G28\n", "Metadata/slice_info.config": SLICE_INFO})
        with mock.patch.object(jobs, "SLICE_INFO_MAX", 10):
            self.assertEqual(self.read(path)[2], {})


DATA = {"state": "idle", "connected": True, "can": {"print": True}, "filename": "", "slots": [], "mode": "single"}


class Svc(jobs.JobsMixin):
    """The service surface JobsMixin uses, recorded."""

    def __init__(self, conn, data=None):
        self.conn, self.data = conn, dict(DATA, **(data or {}))
        self.lock, self.logs, self.notices, self.printed, self.remembered = threading.Lock(), [], [], [], []
        self.target, self.bridge_pending = None, {}

    def connection(self, host):
        return self.conn

    def _data(self, conn):
        return self.data

    def log(self, text):
        self.logs.append(text)

    def _notice(self, text):
        self.notices.append(text)

    def _conn(self):
        return self.conn

    def _printer(self):
        return self.conn.printer

    def job_options(self, host):
        return {"printer": "P"}

    def remember_job(self, filename, used, filaments, host=None, options=None):
        self.remembered.append((filename, filaments))

    def cmd_file_print(self, name, **task):
        self.printed.append((name, task))
        return {"started": name}


def printer_conn(connected=True, url="http://10.0.0.5:18910/upload", host="10.0.0.5"):
    conn = mock.Mock(connected=connected, no_certificate=False, error="", host=host)
    conn.view.return_value = {"upload_url": url, "features": {}}
    conn.start_lock = threading.Lock()
    del conn.printer.uploaded   # LAN printers have no temporary cloud upload API
    return conn


class JobsEdges(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.gcode = os.path.join(self.dir, "plate.gcode")
        with open(self.gcode, "wb") as f:
            f.write(b"G28\nG1 X10\n")

    def test_ready_gives_up_with_the_connection_error_or_a_default(self):
        conn = printer_conn(connected=False)
        with self.assertRaises(kobra.KobraError) as e:
            Svc(conn).ready("10.0.0.5", timeout=0)
        self.assertIn("10.0.0.5 did not answer", str(e.exception))
        conn.retry.assert_called_once_with()
        conn.wait_connected.assert_called_once_with(0)
        conn.error, conn.no_certificate = "no certificate saved", True
        with self.assertRaises(connection.NoCertificate) as e:
            Svc(conn).ready("10.0.0.5", timeout=0)
        self.assertEqual(str(e.exception), "no certificate saved")

    def test_connected_without_printer_is_not_ready(self):
        conn = printer_conn()
        conn.printer = None
        with self.assertRaises(kobra.KobraError):
            Svc(conn).ready("h")
        conn.retry.assert_not_called()

    def test_upload_asks_for_the_address_once_then_refuses(self):
        conn = printer_conn(url="")
        with self.assertRaises(kobra.KobraError) as e:
            Svc(conn)._upload(conn, "a.gcode", io.BytesIO(b""), 0, None, None)
        self.assertIn("upload address", str(e.exception))
        conn.printer.query_info.assert_called_once_with()
        conn.printer.upload.assert_not_called()
        conn.view.side_effect = [{"upload_url": ""}, {"upload_url": "http://u"}]
        Svc(conn)._upload(conn, "a.gcode", "src", 3, None, None)
        conn.printer.upload.assert_called_once_with("a.gcode", "src", "http://u", size=3, progress=None, cancelled=None)

    def test_check_gcode_never_fails(self):
        svc = Svc(printer_conn())
        self.assertEqual(svc.check_gcode(os.path.join(self.dir, "gone.gcode")), [])
        self.assertTrue(any("G-code not checked" in m for m in svc.logs))
        warnings = svc.check_gcode(self.gcode)
        self.assertTrue(all(isinstance(w, str) for w in warnings))
        self.assertEqual([m for m in svc.logs if "G-code check: " in m], ["kobracontrol: G-code check: " + w for w in warnings])

    def test_cancel_after_upload_starts_nothing(self):
        conn = printer_conn()
        svc = Svc(conn)
        svc._job_mapping = mock.Mock(return_value=([], {}))
        stages = []
        with self.assertRaises(kobra.Cancelled):
            svc.print_job("h", self.gcode, cancelled=lambda: True, stage=stages.append)
        self.assertEqual(stages, ["upload"])
        conn.printer.upload.assert_called_once()
        conn.printer.start_print.assert_not_called()

    def test_auto_feed_failure_without_notice_is_only_logged(self):
        svc = Svc(printer_conn())
        svc.call = mock.Mock(side_effect=kobra.KobraError("ACE offline"))
        svc._set_auto_feed("h", 1)
        svc.call.assert_called_once_with("h", "assist", option="autoFeed", on=True)
        self.assertTrue(any("ACE offline" in m for m in svc.logs))

    def test_job_mapping_refuses_a_disconnected_printer(self):
        conn = printer_conn()
        conn.error = "printer dropped"
        with self.assertRaises(kobra.KobraError) as e:
            Svc(conn, {"connected": False})._job_mapping(conn, [], [])
        self.assertEqual(str(e.exception), "printer dropped")

    def test_usage_tracking_failure_never_fails_the_print(self):
        svc = Svc(printer_conn())
        svc.remember_job = mock.Mock(side_effect=OSError("disk full"))
        svc._remember("h", "a.gcode", {0: 1}, {0: 2.0})
        self.assertTrue(any("usage not tracked" in m and "disk full" in m for m in svc.logs))
        svc.remember_job = mock.Mock()
        svc._remember("h", "a.gcode", {}, {0: 0.0, 1: None})
        svc.remember_job.assert_not_called()


class BridgeJobs(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.gcode = os.path.join(self.dir, "plate.gcode")
        with open(self.gcode, "wb") as f:
            f.write(b"G28\nG1 X10\n")
        self.conn = printer_conn()
        self.svc = Svc(self.conn)
        self.svc.target = types.SimpleNamespace(host="10.0.0.5")

    def upload(self, start=True, name="part.gcode", task=None):
        return self.svc.bridge_upload(self.gcode, name, 1, start, task)

    def test_no_printer_selected(self):
        self.svc.target = None
        with self.assertRaises(bridge.Refused) as e:
            self.upload()
        self.assertEqual(e.exception.status, 503)
        self.svc.target = types.SimpleNamespace(host="")
        with self.assertRaises(bridge.Refused):
            self.upload()

    def test_busy_printer_refuses_a_print_but_takes_a_plain_upload(self):
        self.svc.data.update(state="printing", filename="other.gcode", can={"print": False})
        with self.assertRaises(bridge.Refused) as e:
            self.upload()
        self.assertEqual(e.exception.status, 409)
        self.conn.printer.upload.assert_not_called()
        self.assertEqual(self.upload(start=False), {"name": "part.gcode"})
        self.assertEqual(self.svc.bridge_pending, {})

    def test_the_file_being_printed_is_never_overwritten(self):
        self.svc.data.update(state="paused", filename="part.gcode", can={"print": False})
        with self.assertRaises(bridge.Refused) as e:
            self.upload(start=False, name="part.gcode.3mf")
        self.assertEqual(e.exception.status, 409)
        self.conn.printer.upload.assert_not_called()

    def test_printer_not_answering_is_a_bad_gateway(self):
        self.conn.connected = False
        with self.assertRaises(bridge.Refused) as e:
            self.upload()
        self.assertEqual(e.exception.status, 502)

    def test_upload_and_print_waits_for_start(self):
        answer = self.upload(task={"timelapse": 1, "bogus": True})
        self.assertTrue(answer["pending"])
        pending = self.svc.bridge_pending["10.0.0.5"]
        self.assertEqual((pending["name"], pending["size"]), ("part.gcode", 11))
        self.assertEqual(pending["task"], {"auto_leveling": False, "vibration_compensation": False,
                                           "flow_calibration": False, "timelapse": True})
        self.assertEqual(len(pending["id"]), 16)
        self.assertEqual(self.svc.notices, [answer["message"]])
        self.assertEqual(self.svc.bridge_pending_for("10.0.0.5"), {"id": pending["id"], "name": "part.gcode", "at": pending["at"]})

    def pend(self, at=None, size=11):
        self.svc.bridge_pending = {"10.0.0.5": {"id": "abc", "name": "part.gcode", "size": size, "host": "10.0.0.5",
                                                "task": {"timelapse": True}, "at": time.time() if at is None else at}}

    def test_pending_print_expires(self):
        self.pend(at=time.time() - jobs.PENDING_TTL - 1)
        self.assertIsNone(self.svc.bridge_pending_for("10.0.0.5"))
        self.assertEqual(self.svc.bridge_pending, {})
        self.pend(at=time.time() - jobs.PENDING_TTL - 1)
        with self.assertRaises(kobra.KobraError) as e:
            self.svc.cmd_bridge_start("abc")
        self.assertEqual(str(e.exception), jobs.tr(jobs.GONE))
        self.assertEqual(self.svc.printed, [])

    def test_start_with_a_stale_id_is_gone_and_keeps_the_pending_one(self):
        self.pend()
        with self.assertRaises(kobra.KobraError):
            self.svc.cmd_bridge_start("old")
        self.assertIn("10.0.0.5", self.svc.bridge_pending)

    def test_start_refuses_a_deleted_or_replaced_file(self):
        for listing in ([], [{"filename": "part.gcode", "size": 12}]):
            self.pend()
            self.conn.printer.list_files.return_value = listing
            with self.assertRaises(kobra.KobraError) as e:
                self.svc.cmd_bridge_start("abc")
            self.assertIn("not the file OrcaSlicer sent", str(e.exception))
            self.assertEqual(self.svc.bridge_pending, {})
        self.assertEqual(self.svc.printed, [])

    def test_start_prints_the_file_with_its_options(self):
        for size in (11, 0, 10.6):   # 0: the printer did not report a size; 10.6 rounds to the sent size
            self.pend()
            item = self.svc.bridge_pending["10.0.0.5"]
            self.conn.printer.list_files.return_value = [{"filename": "x.gcode"}, {"filename": "part.gcode", "size": size}]
            self.assertEqual(self.svc.cmd_bridge_start("abc"), {"started": "part.gcode"})
            self.assertEqual(self.svc.bridge_pending, {})
            self.assertIs(self.svc.printed[-1][1]["pending"], item)
            self.assertEqual(self.svc.printed[-1], ("part.gcode", {"timelapse": True, "pending": item}))
        self.assertEqual(len(self.svc.printed), 3)

    def test_cancel_forgets_only_that_print(self):
        self.pend()
        self.assertEqual(self.svc.cmd_bridge_cancel("other"), {"cancelled": True})
        self.assertIn("10.0.0.5", self.svc.bridge_pending)
        self.svc.cmd_bridge_cancel("abc")
        self.assertEqual(self.svc.bridge_pending, {})


if __name__ == "__main__":
    unittest.main()
