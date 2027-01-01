"""The camera's 30 fps paths besides Relay (test_fmp4.py): the MP4 splitter and the fragment batches, FfmpegRelay (a
fake ffmpeg, and the real one when installed), MjpegRelay over HTTP and the 30 fps pacing it shares with Camera."""
import http.server
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import camera  # noqa: E402
import fmp4  # noqa: E402
from test_camera import PipeTracker, process_exists  # noqa: E402
from test_fmp4 import SAMPLE, boxes, frames, stop_during_a_held_flush, wait  # noqa: E402

EVENTS = fmp4.Remuxer().feed(SAMPLE)
CODEC, INIT = EVENTS[0][1], EVENTS[0][2]
MEDIA = [e[1] for e in EVENTS[1:]]


def fragment(tfhd_flags=0, tfhd=b"", trun_flags=0, trun=b""):
    """A moof+mdat whose sample flags sit wherever the test puts them."""
    traf = fmp4.box(b"traf", fmp4.full(b"tfhd", 0, tfhd_flags, struct.pack(">I", 1), tfhd),
                    fmp4.full(b"trun", 0, trun_flags, struct.pack(">I", 1), trun))
    return fmp4.box(b"moof", fmp4.full(b"mfhd", 0, 0, bytes(4)), traf) + fmp4.box(b"mdat", b"x")


class Splitter(unittest.TestCase):
    def test_the_stream_comes_back_as_it_was_cut(self):
        self.assertEqual(fmp4.Mp4FragmentSplitter().feed(INIT + b"".join(MEDIA)), EVENTS)

    def test_chunking_does_not_matter(self):
        data = INIT + b"".join(MEDIA[:12])
        for step in (1, 7, 1000, 65536):
            split, got = fmp4.Mp4FragmentSplitter(), []
            for i in range(0, len(data), step):
                got += split.feed(data[i:i + step])
            self.assertEqual(got, EVENTS[:13], step)

    def test_a_fragment_waits_for_its_last_byte(self):
        split = fmp4.Mp4FragmentSplitter()
        split.feed(INIT)
        self.assertEqual(split.feed(MEDIA[0][:-1]), [])
        self.assertEqual(split.feed(MEDIA[0][-1:]), [("media", MEDIA[0], True)])

    def test_another_codec_or_container_is_unsupported(self):
        for name, data in (("hevc", INIT.replace(b"avc1\0", b"hvc1\0").replace(b"avcC", b"hvcC")),
                           ("mjpeg", INIT.replace(b"avc1\0", b"mp4v\0").replace(b"avcC", b"esds")),
                           ("no avcC", INIT.replace(b"avcC", b"free")), ("no video", INIT.replace(b"trak", b"free")),
                           ("flv", SAMPLE), ("html", b"<html>not a camera</html>")):
            with self.subTest(name), self.assertRaises(fmp4.Unsupported):
                fmp4.Mp4FragmentSplitter().feed(data)

    def test_a_broken_stream_is_an_error_not_a_crash(self):
        ftyp = INIT[:struct.unpack(">I", INIT[:4])[0]]
        big = struct.pack(">I", fmp4.MAX_BOX + 1) + b"mdat"
        moof = MEDIA[0][:struct.unpack(">I", MEDIA[0][:4])[0]]
        cut = fmp4.box(b"moof", fmp4.box(b"traf", fmp4.box(b"tfhd"), fmp4.box(b"trun", bytes(3))))
        mdat = fmp4.box(b"mdat", b"x")
        for name, data in (("too large", INIT + big), ("size 0", INIT + bytes(4) + b"mdat"),
                           ("size 1", ftyp + b"\0\0\0\1moov"), ("data first", INIT + mdat),
                           ("moov cut", ftyp + fmp4.box(b"moov", b"\0\0\1\0trak")),
                           ("no samples", INIT + fmp4.box(b"moof") + mdat), ("flags cut", INIT + cut + mdat),
                           ("same header twice", INIT + moof + mdat + mdat)):
            with self.subTest(name):
                with self.assertRaises(fmp4.FlvError) as raised:
                    fmp4.Mp4FragmentSplitter().feed(data)
                self.assertNotIsInstance(raised.exception, fmp4.Unsupported)

    def test_the_keyframe_flag_wherever_the_muxer_puts_it(self):
        def u(*n):
            return struct.pack(">%dI" % len(n), *n)
        sync, delta = fmp4.SYNC, fmp4.NON_SYNC
        for name, seg, key in (
                ("first sample", fragment(0x20, u(delta), 0x5, u(0, sync)), True),
                ("first sample, no offset", fragment(0x20, u(sync), 0x4, u(delta)), False),
                ("per sample", fragment(0, b"", 0xF01, u(0, 33, 1, sync, 0)), True),
                ("per sample, flags only", fragment(0, b"", 0x400, u(delta)), False),
                ("default", fragment(0x20, u(delta), 0x1, u(0)), False),
                ("default after the other fields", fragment(0x3B, u(0, 0, 1, 33, 9, sync), 0x1, u(0)), True),
                ("none named: trex says keyframe", fragment(), True)):
            with self.subTest(name):
                self.assertIs(fmp4.Mp4FragmentSplitter().feed(INIT + seg)[1][2], key)
        trex = INIT.index(b"trex") + 4 + 20
        init = INIT[:trex] + u(delta) + INIT[trex + 4:]
        self.assertIs(fmp4.Mp4FragmentSplitter().feed(init + fragment())[1][2], False)


class Batches(unittest.TestCase):
    def setUp(self):
        self.now, self.sent = 0.0, []
        self.batch = fmp4.FragmentBatch(self.sent.append, lambda: self.now)

    def play(self, fps, count, gop):
        for n in range(count):
            self.now = n / fps
            self.batch.add(("media", b"K" if n % gop == 0 else b"d", n % gop == 0))

    def test_thirty_frames_a_second_are_about_fifteen_messages(self):
        self.play(30, 300, 30)
        self.assertEqual(sum(len(e[1]) for e in self.sent) + len(self.batch.held), 300)   # nothing lost
        self.assertTrue(140 <= len(self.sent) <= 170, len(self.sent))

    def test_a_key_message_starts_with_the_keyframe_and_no_other_holds_one(self):
        for gop in (1, 2, 3, 5, 7, 30):
            self.setUp()
            self.play(30, 120, gop)
            for _, data, key in self.sent:
                self.assertEqual(data.startswith(b"K"), key, gop)
                self.assertNotIn(b"K", data[1:], gop)

    def test_the_first_frame_and_a_slow_stream_are_not_held(self):
        self.play(10, 30, 10)
        self.assertEqual([e[1] for e in self.sent if b"K" not in e[1]], [b"d"] * 27)   # one message a frame
        self.assertEqual(self.batch.held, [])

    def test_a_burst_is_cut_at_the_frame_limit(self):
        self.batch.add(("media", b"K", True))
        for _ in range(10):
            self.batch.add(("media", b"d", False))
        self.assertEqual([len(e[1]) for e in self.sent], [1, 4, 4])
        self.batch.flush()
        self.batch.flush()
        self.assertEqual([len(e[1]) for e in self.sent], [1, 4, 4, 2])

    def test_a_new_stream_drops_what_was_held_of_the_old_one(self):
        self.batch.add(("media", b"K", True))
        self.batch.add(("media", b"d", False))
        self.batch.add(("init", "c", b"i"))
        self.batch.add(("media", b"K", True))
        self.assertEqual([e[1] for e in self.sent], [b"K", "c", b"K"])


class Cadence(unittest.TestCase):
    def durations(self, stamps):
        remux, events = fmp4.Remuxer(), []
        for n, ts in enumerate(stamps):
            remux._frame((ts, 0, n == 0, b"f"), events)
        return [struct.unpack(">I", e[1][e[1].index(b"trun") + 16:][:4])[0] for e in events]

    def test_a_jump_keeps_the_streams_own_cadence(self):
        self.assertEqual(self.durations([0, 40, 80, 90000, 90040]), [40, 40, 40, 40])
        self.assertEqual(self.durations([0, 100, 200, 10, 110]), [100, 100, 100, 100])

    def test_a_jump_at_the_start_is_thirty_fps(self):
        self.assertEqual(self.durations([0, 90000]), [33])
        self.assertEqual(fmp4.DEFAULT_DURATION, 33)

    def test_the_remembered_cadence_is_bounded(self):
        self.assertEqual(self.durations([0, 1, 1, 4001, 4001]), [1, 16, 4000, 1000])


# A fake ffmpeg that copies the sample as fragmented MP4; the last part of the URL picks what goes wrong.
FAKE_FFMPEG = r'''
import os, sys, time
mode = sys.argv[sys.argv.index("-i") + 1].rpartition("/")[2]
pids = os.environ["FAKE_PIDS"]
with open(pids, "a") as f:
    f.write("%d\n" % os.getpid())
with open(os.environ["FAKE_MP4"], "rb") as f:
    data = f.read()
if mode == "dead" or mode == "once" and os.path.exists(pids + ".played"):
    sys.exit(1)
if mode == "silent":
    time.sleep(60)
if mode == "hevc":
    data = data.replace(b"avc1\0", b"hvc1\0").replace(b"avcC", b"hvcC")
if mode == "init":
    data = data[:data.index(b"moof") - 4]
out = sys.stdout.buffer
for i in range(0, len(data), 5000):
    out.write(data[i:i + 5000]); out.flush()
if mode in ("init", "once"):
    open(pids + ".played", "w").close()
    sys.exit(0)
time.sleep(60)
'''


class FfmpegRelayTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="cam-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        script, self.exe, self.pids, mp4 = (os.path.join(self.dir, n) for n in ("fake.py", "ffmpeg", "pids", "mp4"))
        for path, data in ((script, FAKE_FFMPEG.encode()), (self.exe, b"#!/bin/sh\n"), (mp4, INIT + b"".join(MEDIA))):
            with open(path, "wb") as f:
                f.write(data)
        os.chmod(self.exe, 0o755)
        env = dict(os.environ, FAKE_PIDS=self.pids, FAKE_MP4=mp4)
        self.commands, self.launched = [], []

        def popen(cmd, **kw):
            self.commands.append(cmd)
            self.launched.append(kw)
            return subprocess.Popen([sys.executable, script, *cmd[1:]], env=env, **kw)
        self.popen, self.parts, self.errors, self.url = popen, [], [], "rtsp://192.0.2.10/live"

    def make(self, **kw):
        def on_video(part):
            self.parts.append(part)
            if "data" in part:
                relay.ack()
        opts = dict(ffmpeg_path=self.exe, on_error=lambda r, t: self.errors.append((r, t)), popen=self.popen,
                    backoff=(0.05, 0.1), log=lambda *a: None)
        relay = camera.FfmpegRelay(lambda: self.url, on_video, **{**opts, **kw})
        self.addCleanup(relay.close)
        return relay

    def alive(self):
        try:
            with open(self.pids) as f:
                return [int(p) for p in f.read().split() if process_exists(int(p))]
        except FileNotFoundError:
            return []

    def ended(self, relay):
        wait(lambda: not any(t.is_alive() for t in relay._threads))

    def test_the_copied_stream_reaches_the_player(self):
        relay = self.make()
        relay.start()
        wait(lambda: frames(self.parts) >= 30)
        self.assertEqual(self.parts[0], {"codec": CODEC, "init": INIT})
        self.assertIs(self.parts[1]["key"], True)
        self.assertEqual(self.errors, [])
        self.assertEqual(self.commands, [camera.argv_fmp4(self.url, self.exe)])
        relay.resend_init()   # a player that attached late
        self.assertEqual(self.parts[-1], self.parts[0])

    def test_stop_and_close_leave_no_process_thread_or_pipe(self):
        with PipeTracker() as pipes:
            relay = self.make()
            for _ in range(3):
                relay.start()
                wait(lambda: self.parts and self.alive())
                relay.stop()
                self.assertEqual(self.alive(), [])
                self.parts.clear()
            relay.close()
            relay.start()   # closed: stays closed
            self.assertEqual(len(self.commands), 3)
            self.assertGreaterEqual(len(pipes.made), 6)   # subprocess makes its own as well
            self.assertEqual(pipes.open(), [])
        self.assertEqual([t.name for t in threading.enumerate() if t.name.startswith("kobracontrol-camera")], [])

    def test_no_file_object_on_a_pipe(self):
        """As Camera: subprocess.PIPE would "open" a descriptor, which OrcaSlicer can only ask about without a target."""
        seen, on = [], [True]

        def hook(event, args):
            if on[0] and event == "open" and isinstance(args[0], int):
                seen.append(args)
        sys.addaudithook(hook)   # hooks can't be removed: switched off below
        try:
            relay = self.make()
            relay.start()
            wait(lambda: self.parts)
            relay.close()
        finally:
            on[0] = False
        self.assertEqual(seen, [])
        self.assertNotIn(subprocess.PIPE, self.launched[0].values())

    def test_what_it_cannot_copy_is_unsupported_and_ends_it(self):
        for mode in ("hevc", "dead", "init"):
            with self.subTest(mode):
                self.errors.clear()
                self.commands.clear()
                self.url = "rtsp://192.0.2.10/" + mode
                relay = self.make()
                relay.start()
                wait(lambda: self.errors)
                self.ended(relay)
                self.assertEqual([r for r, _ in self.errors], ["unsupported"])
                self.assertEqual(len(self.commands), 1)   # ffmpeg is not started again and again
                self.assertEqual(self.alive(), [])

    def test_an_ffmpeg_that_copies_nothing_is_given_up_on(self):
        self.url = "rtsp://192.0.2.10/silent"
        with mock.patch.object(camera, "START_S", 0.3):
            self.make().start()
            wait(lambda: self.errors)
        self.assertEqual(self.errors[0][0], "unsupported")
        wait(lambda: self.alive() == [])

    def test_a_stream_that_played_is_retried_when_it_drops(self):
        self.url = "rtsp://192.0.2.10/once"
        self.make().start()
        wait(lambda: len(self.commands) >= 4)
        self.assertTrue(self.parts)
        self.assertEqual([r for r, _ in self.errors], ["failed"])   # away for now, not unsupported

    def test_stop_during_a_held_flush_sends_no_keyframe_after_it(self):
        def make(on_video, clock):
            relay = camera.FfmpegRelay(lambda: self.url, on_video, ffmpeg_path=self.exe, popen=self.popen,
                                       log=lambda *a: None, clock=clock)
            self.addCleanup(relay.close)
            return relay
        stop_during_a_held_flush(self, make, "Mp4FragmentSplitter")

    def test_ffmpeg_missing_or_refused(self):
        with mock.patch.object(camera, "find_ffmpeg", return_value=None):
            relay = self.make()
            relay.start()
            wait(lambda: self.errors)
            self.ended(relay)
        self.assertEqual([r for r, _ in self.errors], ["no_ffmpeg"])
        self.errors.clear()
        with PipeTracker() as pipes:
            relay = self.make(popen=mock.Mock(side_effect=PermissionError(13, "Permission denied")))
            relay.start()
            wait(lambda: self.errors)
            self.ended(relay)
            self.assertEqual(self.errors[0][0], "unsupported")
            self.assertEqual((len(pipes.made), pipes.open()), (2, []))

    def test_no_stream_until_there_is_an_address_and_a_new_one_starts_over(self):
        self.url = ""
        self.make().start()
        wait(lambda: self.errors)
        self.assertEqual((self.errors[0][0], self.commands), ("no_stream", []))
        self.url = "rtsp://192.0.2.10/a"
        wait(lambda: self.parts)
        self.url = "rtsp://192.0.2.10/b"
        wait(lambda: len([p for p in self.parts if "init" in p]) == 2)
        wait(lambda: len(self.alive()) == 1)

    def test_nobody_watching_ends_it(self):
        relay = self.make(idle_s=0.5)
        relay.start()
        wait(lambda: self.parts)
        self.ended(relay)
        self.assertEqual(self.alive(), [])

    def test_the_command_line(self):
        for url in ("rtsp://192.0.2.10/live", "https://cam.example/live.flv", "http://u:p@192.0.2.10/live.flv"):
            copy, pictures = camera.argv_fmp4(url, "/x/ffmpeg"), camera.argv(url, "/x/ffmpeg")
            upto = copy.index("-an")
            self.assertEqual(copy[:upto], pictures[:upto])   # the same protocols and low-latency input
            self.assertEqual(copy[copy.index("-c:v") + 1], "copy")
            self.assertEqual(copy[copy.index("-f") + 1], "mp4")
            self.assertEqual(copy[-1], "pipe:1")
            self.assertEqual(set(copy[copy.index("-movflags") + 1].split("+")),
                             {"frag_keyframe", "empty_moov", "default_base_moof", "omit_tfhd_offset", "frag_every_frame"})
        with self.assertRaises(ValueError):
            camera.argv_fmp4("ftp://192.0.2.10/x")

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not installed")
    def test_the_real_ffmpeg_copies_a_kobra_x_stream_frame_by_frame(self):
        flv = os.path.join(self.dir, "x.flv")
        with open(flv, "wb") as f:
            f.write(SAMPLE)
        copy = camera.argv_fmp4("http://h/x.flv", shutil.which("ffmpeg"))
        cmd = [copy[0], "-nostdin", "-v", "error", "-i", flv, *copy[copy.index("-an"):]]   # a file, not a live stream
        out = subprocess.run(cmd, capture_output=True, timeout=60)
        events = fmp4.Mp4FragmentSplitter().feed(out.stdout)
        self.assertEqual(events[0][:2], ("init", CODEC), out.stderr)
        self.assertEqual([e[2] for e in events[1:]], [n % 10 == 0 for n in range(36)])   # one a frame, not one a GOP
        for _, data, _ in events[1:]:
            self.assertEqual([k for k, _ in boxes(data)], [b"moof", b"mdat"])


PADDING = b"x" * 30000


class Mjpeg(http.server.BaseHTTPRequestHandler):
    """/?action=stream&fps=N as mjpg-streamer answers; /html, /bare and /text: not MJPEG; /drop: ends after 3 pictures."""
    hits = []

    def do_GET(self):
        Mjpeg.hits.append(self.path)
        kind = {"/html": "text/html", "/bare": ""}.get(self.path, "multipart/x-mixed-replace;boundary=boundarydonotcross")
        self.send_response(503 if self.path == "/busy" else 200)
        if kind:
            self.send_header("Content-Type", kind)
        self.end_headers()
        try:
            if self.path in ("/html", "/bare", "/busy"):
                self.wfile.write(b"<html>no camera</html>")
            elif self.path == "/text":
                while True:
                    self.wfile.write(b"not a picture " * 5000)
            else:
                self.pictures(3 if self.path == "/drop" else 10 ** 6)
        except OSError:
            pass

    def pictures(self, count):
        fps = float(self.path.rpartition("fps=")[2]) if "fps=" in self.path else 30.0
        began = time.monotonic()
        for n in range(count):
            jpeg = b"\xff\xd8%06d%s\xff\xd9" % (n, PADDING)
            self.wfile.write(b"--boundarydonotcross\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n%s\r\n"
                             % (len(jpeg), jpeg))
            # Paced without a timer, as a camera's own clock: a sleep that wakes late (macOS CI) would send two pictures
            # at once, the relay rightly keeps the newer, and the test would measure this fake instead of the relay.
            while time.monotonic() < began + (n + 1) / fps:
                time.sleep(0)   # only yields

    def log_message(self, *a):
        pass


def rate(times):
    return (len(times) - 1) / (times[-1] - times[0])


class MjpegRelayTests(unittest.TestCase):
    def setUp(self):
        Mjpeg.hits = []
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Mjpeg)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.base = "http://127.0.0.1:%d" % server.server_port
        self.url, self.frames, self.times, self.errors, self.auto_ack = "", [], [], [], True

        def on_frame(jpeg):
            self.frames.append(jpeg)
            self.times.append(time.monotonic())
            if self.auto_ack:
                self.relay.ack()
        self.relay = camera.MjpegRelay(lambda: self.url, on_frame, lambda r, t: self.errors.append((r, t)),
                                       backoff=(0.1, 0.2), log=lambda *a: None)
        self.addCleanup(self.relay.close)

    def open(self, path):
        self.url = self.base + path
        self.relay.start()

    def test_thirty_pictures_a_second_without_ffmpeg(self):
        with mock.patch.object(camera.subprocess, "Popen", side_effect=AssertionError("ffmpeg")):
            self.open("/?action=stream&fps=30")
            wait(lambda: len(self.times) > 75)
        self.assertGreater(rate(self.times[10:75]), 25)   # 30 on an idle machine; a loaded runner gets some room
        for jpeg in self.frames:
            self.assertEqual((jpeg[:2], jpeg[-2:], len(jpeg)), (b"\xff\xd8", b"\xff\xd9", 30010))
        self.assertEqual((self.errors, Mjpeg.hits), ([], ["/?action=stream&fps=30"]))

    def test_a_faster_camera_is_held_to_thirty(self):
        self.open("/?action=stream&fps=120")
        wait(lambda: len(self.times) > 60)
        self.assertLess(rate(self.times[5:60]), 32)

    def test_the_next_picture_waits_for_the_ack_and_is_the_newest(self):
        self.auto_ack = False
        self.open("/?action=stream&fps=60")
        wait(lambda: self.frames)
        time.sleep(0.8)
        self.assertEqual(len(self.frames), 1)
        self.relay.ack()
        wait(lambda: len(self.frames) == 2)
        self.assertGreater(int(self.frames[1][2:8]), 15)   # not the second picture of the backlog

    def test_an_answer_that_is_not_mjpeg_is_unsupported(self):
        for path in ("/html", "/bare", "/text"):
            with self.subTest(path):
                self.errors.clear()
                self.open(path)
                wait(lambda: self.errors)
                self.assertEqual(self.errors[0][0], "unsupported")
                self.relay.stop()
        self.assertEqual(self.frames, [])

    def test_a_server_error_is_a_failure_to_retry_not_another_format(self):
        self.open("/busy")
        wait(lambda: len(Mjpeg.hits) >= 2)
        self.assertEqual(self.errors, [("failed", "HTTP 503")])

    def test_it_reconnects_when_the_stream_drops(self):
        self.open("/drop")
        wait(lambda: len(Mjpeg.hits) >= 2)
        self.assertTrue(self.frames)
        self.assertEqual(self.errors, [])

    def test_stop_ends_the_connection_and_its_threads(self):
        self.open("/?action=stream")
        wait(lambda: self.frames)
        began = time.monotonic()
        self.relay.stop()
        self.assertLess(time.monotonic() - began, 0.1)   # never waits on the network
        wait(lambda: not [t for t in threading.enumerate() if t.name.startswith("kobracontrol-camera")])
        count = len(self.frames)
        time.sleep(0.2)
        self.assertEqual(len(self.frames), count)
        self.relay.start()
        wait(lambda: len(self.frames) > count)


if __name__ == "__main__":
    unittest.main()
