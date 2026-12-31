import os
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol")]

import camera  # noqa: E402

# A fake "ffmpeg": reads the URL after -i; ?mode=... picks what it does. Frames are b"\xff\xd8F<n>\xff\xd9"
# written in odd-sized chunks, preceded by garbage, so the splitter has to find the markers.
FAKE = r'''
import os, sys, time
url = sys.argv[sys.argv.index("-i") + 1]
mode = url.split("mode=")[1].split("&")[0] if "mode=" in url else "frames"
with open(os.environ["FAKE_PIDS"], "a") as f:
    f.write("%d %s\n" % (os.getpid(), url))
out = sys.stdout.buffer
def frame(n): return b"\xff\xd8F%d\xff\xd9" % n
def emit(data, step=3):
    for i in range(0, len(data), step):
        out.write(data[i:i + step]); out.flush()
if mode == "die":
    sys.stderr.write("boom: Server returned 404\n"); sys.exit(1)
if mode == "no_flv":
    sys.stderr.write("Unknown input format: 'flv'\nError opening " + url + "\nError opening input files: Invalid argument\n")
    sys.exit(1)
if mode == "bad_input":
    sys.stderr.write(url + ": Invalid data found when processing input\n"); sys.exit(1)
out.write(b"garbage"); out.flush()
if mode == "burst":
    for n in range(30):
        emit(frame(n)); time.sleep(0.01)
    with open(os.environ["FAKE_PIDS"] + ".done", "w") as f:   # every frame of the burst is written
        f.write("%d\n" % os.getpid())
else:
    n = 0
    while True:   # flood: as fast as the pipe takes them, so no timer of this fake sets the rate
        emit(frame(n)); n += 1; mode == "flood" or time.sleep(0.02)
time.sleep(60)
'''


def _kernel32():
    """kernel32 with the signatures these tests call. Without argtypes/restype ctypes passes and returns C int,
    and a HANDLE is pointer-sized: GetCurrentProcess's pseudo-handle (-1) comes back as a 64-bit value that
    overflows the int argument (Windows CI: "ctypes.ArgumentError: int too long to convert")."""
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    for name, args, res in (("GetCurrentProcess", [], wintypes.HANDLE),
                            ("GetProcessHandleCount", [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)], wintypes.BOOL),
                            ("OpenProcess", [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], wintypes.HANDLE),
                            ("GetExitCodeProcess", [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)], wintypes.BOOL),
                            ("CloseHandle", [wintypes.HANDLE], wintypes.BOOL)):
        fn = getattr(k, name)
        fn.argtypes, fn.restype = args, res
    return k


class PipeTracker:
    """Patches camera.os.pipe and camera.os.close: the pipe ends the camera makes and which of them it closed. Tracks
    the camera's own descriptors, never the process's open file count, which other tests' threads change meanwhile
    (a publish run failed on 11 != 12). Ends still open at exit are closed, so a leak fails the test only."""

    def __enter__(self):
        self.made, self.closed = [], []
        real_pipe, real_close = os.pipe, os.close
        self._real_close = real_close

        def pipe():
            ends = real_pipe()
            self.made.extend(ends)
            return ends

        def close(fd):
            if fd in self.made:
                self.closed.append(fd)
            real_close(fd)
        self._patches = [mock.patch.object(camera.os, "pipe", pipe), mock.patch.object(camera.os, "close", close)]
        for p in self._patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in self._patches:
            p.stop()
        for fd in self.open():
            try:
                self._real_close(fd)
            except OSError:
                pass

    def open(self):
        return sorted(set(self.made) - set(self.closed))


def process_exists(pid):
    """POSIX: os.kill(pid, 0), where an exited but unreaped child (a zombie) still exists, so a camera that kills
    without wait() is caught. Windows has no zombies and no signal 0: os.kill(pid, 0) there is CTRL_C_EVENT,
    delivered to every process on the console, the test runner included (CI run 43670339285 ended in
    KeyboardInterrupt), and an exited pid raises OSError, not ProcessLookupError. So ask the kernel instead."""
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        return True
    import ctypes
    from ctypes import wintypes
    kernel32 = _kernel32()
    handle = kernel32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False                                     # no such process (any more)
    try:
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            raise ctypes.WinError(ctypes.get_last_error())
        return code.value == 259                         # STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def wait_for(cond, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="cam-")
        self.script = os.path.join(self.dir, "fake_ffmpeg.py")
        with open(self.script, "w") as f:
            f.write(FAKE)
        self.exe = os.path.join(self.dir, "ffmpeg")
        with open(self.exe, "w") as f:
            f.write("#!/bin/sh\n")
        os.chmod(self.exe, os.stat(self.exe).st_mode | stat.S_IXUSR)
        self.pids = os.path.join(self.dir, "pids")
        env = dict(os.environ, FAKE_PIDS=self.pids)
        self.spawned = 0

        def popen(argv, **kw):
            self.spawned += 1
            return subprocess.Popen([sys.executable, self.script, *argv[1:]], env=env, **kw)
        self.popen = popen
        self.frames, self.errors, self.url = [], [], "rtsp://127.0.0.1:1/live?mode=frames"
        self.cams = []

    def tearDown(self):
        for c in self.cams:
            c.close()

    def make(self, **kw):
        opts = dict(get_url=lambda: self.url, on_frame=self.frames.append, ffmpeg_path=self.exe,
                    on_error=lambda reason, text: self.errors.append((reason, text)), popen=self.popen,
                    backoff=(0.05, 0.2), log=lambda m: None)
        cam = camera.Camera(**{**opts, **kw})
        self.cams.append(cam)
        return cam

    def pid_lines(self):
        with open(self.pids) as f:
            return f.read().split("\n")

    def pids_alive(self):
        try:
            lines = self.pid_lines()
        except OSError:
            return []
        return [int(line.split()[0]) for line in lines if line and process_exists(int(line.split()[0]))]


class ArgvTests(unittest.TestCase):
    def test_deterministic_list_without_shell_and_url_after_dash_i(self):
        url = "rtsp://192.168.1.5:554/live?token=abc"
        a = camera.argv(url, "/x/ffmpeg")
        self.assertEqual(a, camera.argv(url, "/x/ffmpeg"))
        self.assertIsInstance(a, list)
        self.assertEqual(a[0], "/x/ffmpeg")
        self.assertEqual(a[a.index("-i") + 1], url)
        self.assertIn("mjpeg", a)
        self.assertEqual(a[-1], "pipe:1")
        self.assertEqual(camera.argv(url)[0], "ffmpeg")
        self.assertTrue(all(isinstance(x, str) for x in a))

    def test_thirty_fps_at_up_to_hd_width(self):
        a = camera.argv("rtsp://h/x", "f")
        self.assertEqual(a[a.index("-vf") + 1], "fps=30,scale='min(1280,iw)':-2")
        self.assertEqual(camera.MAX_FPS, 30.0)

    def test_rtsp_uses_tcp_and_http_does_not(self):
        rtsp = camera.argv("rtsp://h/x", "f")
        http = camera.argv("http://h/x.flv", "f")
        self.assertIn("-rtsp_transport", rtsp)
        self.assertNotIn("-rtsp_transport", http)
        self.assertIn("-use_wallclock_as_timestamps", http)
        self.assertIn("nobuffer", rtsp)

    def test_ffmpeg_may_open_only_the_streams_own_protocols(self):
        """A redirect or a playlist in the stream can't make ffmpeg read a file, a pipe or a concat list."""
        for url, allowed in (("http://h/x.flv", "http,https,tcp,tls"), ("https://h/?action=stream", "http,https,tcp,tls"),
                             ("rtsp://h/live", "rtsp,rtp,tcp,udp")):
            a = camera.argv(url, "f")
            self.assertEqual(a[a.index("-protocol_whitelist") + 1], allowed, url)
            self.assertLess(a.index("-protocol_whitelist"), a.index("-i"), url)

    def test_url_must_be_rtsp_or_http(self):
        for bad in ("", "-i evil", "file:///etc/passwd", "ftp://h/x", None, "rtsp://"):
            with self.assertRaises(ValueError, msg=bad):
                camera.argv(bad, "f")


class FindTests(Base):
    def test_setting_then_path_then_none(self):
        self.assertEqual(camera.find_ffmpeg(self.exe), self.exe)
        with mock.patch.object(camera, "EXTRA_DIRS", ()), mock.patch.object(camera.shutil, "which", return_value=self.exe):
            self.assertEqual(camera.find_ffmpeg(os.path.join(self.dir, "missing")), self.exe)
            self.assertEqual(camera.find_ffmpeg(""), self.exe)
        with mock.patch.object(camera, "EXTRA_DIRS", ()), mock.patch.object(camera.shutil, "which", return_value=None):
            self.assertIsNone(camera.find_ffmpeg(""))

    def test_frame_splitter_handles_split_markers_and_garbage(self):
        sp = camera.FrameSplitter()
        data = b"junk\xff\xd8AB\xff\xd9\xff\xd8CD\xff\xd9\xff\xd8EF"
        out = []
        for i in range(len(data)):
            out += sp.feed(data[i:i + 1])
        self.assertEqual(out, [b"\xff\xd8AB\xff\xd9", b"\xff\xd8CD\xff\xd9"])
        self.assertEqual(sp.feed(b"\xff\xd9"), [b"\xff\xd8EF\xff\xd9"])

    def test_frame_splitter_searches_each_byte_once(self):
        """A large picture in many small reads; its end marker may fall across two of them."""
        sp, frame, out = camera.FrameSplitter(), b"\xff\xd8" + b"\xff\x00" * 50000 + b"\xff\xd9", []
        for i in range(0, len(frame) * 2, 1001):
            out += sp.feed((frame * 2)[i:i + 1001])
        self.assertEqual(out, [frame, frame])
        sp.feed(frame[:60000])
        self.assertEqual(sp.scanned, 59999)

    def test_frame_splitter_drops_a_runaway_frame(self):
        sp = camera.FrameSplitter(limit=100)
        self.assertEqual(sp.feed(b"\xff\xd8" + b"x" * 500), [])
        self.assertEqual(sp.feed(b"\xff\xd8ok\xff\xd9"), [b"\xff\xd8ok\xff\xd9"])


class RunTests(Base):
    def test_frames_arrive_whole_and_only_after_ack(self):
        self.url = "rtsp://127.0.0.1:1/live?mode=burst"
        cam = self.make()
        cam.start()
        self.assertTrue(wait_for(lambda: len(self.frames) == 1))
        # The burst's end is waited for, never assumed after a fixed sleep: on a slow runner the fake was still
        # writing (frame 23 was the latest at the ack, CI run 43670339285, macOS). Then the reader must hold the
        # last frame: only that makes "the latest" frame 29.
        self.assertTrue(wait_for(lambda: os.path.exists(self.pids + ".done"), 10))
        self.assertTrue(wait_for(lambda: cam._latest == b"\xff\xd8F29\xff\xd9"))
        time.sleep(0.3)                                   # well past the 0.2 s frame interval: still held for the ack
        self.assertEqual(len(self.frames), 1)
        self.assertTrue(self.frames[0].startswith(b"\xff\xd8F") and self.frames[0].endswith(b"\xff\xd9"))
        cam.ack()
        self.assertTrue(wait_for(lambda: len(self.frames) == 2))
        self.assertEqual(self.frames[1], b"\xff\xd8F29\xff\xd9")   # the latest, not the oldest
        time.sleep(0.4)
        self.assertEqual(len(self.frames), 2)

    def test_about_thirty_frames_a_second_and_no_more(self):
        """The fake writes far more than 30 a second, unpaced: a sleep-paced one that wakes late (macOS CI) sends its
        frames in bursts, of which the camera rightly keeps only the newest, and the test then measured the fake."""
        self.url = "rtsp://127.0.0.1:1/live?mode=flood"
        times = []
        cam = self.make(on_frame=lambda f: (times.append(time.monotonic()), cam.ack()))
        cam.start()
        self.assertTrue(wait_for(lambda: len(times) > 75, 15))
        rate = 65 / (times[75] - times[10])
        self.assertGreater(rate, 22)   # 30 on an idle machine; a loaded runner gets some room
        self.assertLess(rate, 32)

    def test_waking_late_does_not_lower_the_rate(self):
        """Every wait overshoots by 4 ms: still 30 frames a second, and no burst after a pause."""
        now, sent, waits = [1000.0], [], []
        cam = self.make(clock=lambda: now[0])

        def on_frame(frame):
            sent.append(now[0])
            cam._awaiting, cam._latest = False, b"next"
            if len(sent) == 100:
                now[0] += 2.0    # no picture for a while
            elif len(sent) == 110:
                cam._stop.set()

        def late(seconds):
            waits.append(seconds)
            now[0] += seconds + 0.004
        cam.on_frame, cam._latest = on_frame, b"first"
        with mock.patch.object(cam._cond, "wait", late):
            cam._send()
        self.assertAlmostEqual(99 / (sent[99] - sent[0]), 30.0, delta=0.5)
        self.assertGreater(min(b - a for a, b in zip(sent, sent[1:])), 0.49 / camera.MAX_FPS)
        self.assertGreaterEqual(min(waits), 0.002)
        self.assertLessEqual(max(waits), 0.05)

    def test_no_stream_reason_then_starts_when_url_appears(self):
        self.url = ""
        cam = self.make()
        cam.start()
        self.assertTrue(wait_for(lambda: self.errors))
        self.assertEqual(self.errors[0][0], "no_stream")
        self.assertEqual(self.spawned, 0)
        self.url = "rtsp://127.0.0.1:1/live?mode=frames"
        self.assertTrue(wait_for(lambda: self.frames))

    def test_bad_scheme_is_no_stream_and_spawns_nothing(self):
        self.url = "file:///etc/passwd"
        cam = self.make()
        cam.start()
        self.assertTrue(wait_for(lambda: self.errors))
        self.assertEqual(self.errors[0][0], "no_stream")
        self.assertEqual(self.spawned, 0)

    def test_no_ffmpeg_reason(self):
        with mock.patch.object(camera, "EXTRA_DIRS", ()), mock.patch.object(camera.shutil, "which", return_value=None):
            cam = self.make(ffmpeg_path="")
            cam.start()
            self.assertTrue(wait_for(lambda: self.errors))
        self.assertEqual(self.errors[0][0], "no_ffmpeg")
        self.assertEqual(self.spawned, 0)

    def test_no_ffmpeg_ends_the_reader_instead_of_looking_every_second(self):
        looked = []
        with mock.patch.object(camera, "find_ffmpeg", side_effect=lambda s: looked.append(s)):
            cam = self.make(ffmpeg_path="/gone/ffmpeg")
            cam.start()
            self.assertTrue(wait_for(lambda: self.errors))
            self.assertTrue(wait_for(lambda: not any(t.is_alive() for t in cam._threads)))
            time.sleep(1.3)
        self.assertEqual(looked, ["/gone/ffmpeg"])   # one lookup, not one per second
        self.assertEqual(self.errors, [("no_ffmpeg", "ffmpeg was not found")])

    def test_failure_reports_failed_with_stderr_and_restarts_with_backoff(self):
        self.url = "rtsp://127.0.0.1:1/live?mode=die"
        cam = self.make()
        cam.start()
        self.assertTrue(wait_for(lambda: self.spawned >= 3))
        self.assertEqual(self.errors[0][0], "failed")
        self.assertIn("404", self.errors[0][1])
        cam.close()
        self.assertEqual(self.pids_alive(), [])

    def test_an_incompatible_ffmpeg_is_diagnosed_once_and_the_new_stream_can_recover(self):
        self.url = "http://user:fakepass@127.0.0.1:1/live/abc?mode=no_flv&token=synthetic"
        cam = self.make()
        cam.start()
        self.assertTrue(wait_for(lambda: self.errors))
        self.assertEqual(self.errors[0][0], "no_flv")
        for word in ("fakepass", "http://", "synthetic", "127.0.0.1"):
            self.assertNotIn(word, str(self.errors))
        for _ in range(5):
            time.sleep(0.1)
            cam.start()  # the visible page keeps renewing its lease
        self.assertEqual(self.spawned, 1)
        self.url = "http://127.0.0.1:1/live?mode=frames"
        self.assertTrue(wait_for(lambda: self.frames))
        self.assertEqual(self.spawned, 2)

    def test_an_invalid_stream_does_not_prove_that_flv_is_unsupported(self):
        self.url = "http://127.0.0.1:1/secret?mode=bad_input"
        cam = self.make()
        cam.start()
        self.assertTrue(wait_for(lambda: self.spawned >= 2))
        self.assertEqual(self.errors[0][0], "bad_input")
        self.assertNotIn("secret", str(self.errors))

    def test_only_explicit_missing_flv_input_is_a_permanent_diagnosis(self):
        for line in ("[in#0 @ 0x123] Unknown input format: 'flv'", "FLV demuxer not found",
                     "Demuxer flv is disabled", "Unknown input format: live_flv"):
            self.assertTrue(camera.missing_flv(line), line)
        for line in ("[flv @ 0x123] Failed to decode frame", "Unknown input format: rtsp",
                     "Invalid data found when processing input", "Demuxer not found", "input.flv: Connection refused"):
            self.assertFalse(camera.missing_flv(line), line)

    def test_url_change_restarts_on_the_new_url_and_kills_the_old_process(self):
        cam = self.make()
        cam.start()
        self.assertTrue(wait_for(lambda: self.frames))
        self.url = "rtsp://127.0.0.1:1/live?mode=frames&token=2"
        n = len(self.frames)
        cam.ack()
        self.assertTrue(wait_for(lambda: self.spawned == 2))
        self.assertTrue(wait_for(lambda: len(self.pids_alive()) == 1))
        self.assertTrue(wait_for(lambda: len(self.frames) > n or (cam.ack() or False)))
        self.assertIn("token=2", self.pid_lines()[1])

    def test_close_reaps_the_process_and_silences_callbacks(self):
        cam = self.make()
        cam.start()
        self.assertTrue(wait_for(lambda: self.frames))
        cam.close()
        self.assertEqual(self.pids_alive(), [])
        n = len(self.frames)
        cam.ack()
        cam.start()                                       # closed: stays closed
        time.sleep(0.3)
        self.assertEqual(len(self.frames), n)
        self.assertEqual(self.spawned, 1)
        self.assertEqual([t for t in threading.enumerate() if t.name.startswith("kobracontrol-camera")], [])

    def test_pipes_are_closed_on_every_restart_and_stop(self):
        self.url = "rtsp://127.0.0.1:1/live?mode=die"
        with PipeTracker() as pipes:
            cam = self.make()
            cam.start()
            self.assertTrue(wait_for(lambda: self.spawned >= 6, 10))
            procs_seen = self.spawned
            cam.stop()
            self.assertGreater(procs_seen, 5)
            self.assertGreaterEqual(len(pipes.made), 4 * procs_seen)
            self.assertEqual(pipes.open(), [])            # 5+ restarts leaked nothing
            self.url = "rtsp://127.0.0.1:1/live?mode=frames"
            for _ in range(3):                            # start/stop cycles with a live ffmpeg
                cam.start()
                self.assertTrue(wait_for(lambda: self.frames))
                cam.stop()
            cam.close()
            self.assertEqual(pipes.open(), [])

    def test_stdout_and_stderr_are_closed_after_a_session(self):
        fds = []

        def popen(argv, **kw):
            fds.extend([kw["stdout"], kw["stderr"]])
            return self.popen(argv, **kw)
        real_pipe, ends = os.pipe, []

        def pipe():
            ends.append(real_pipe())
            return ends[-1]
        cam = self.make(popen=popen)
        with mock.patch.object(camera.os, "pipe", pipe):
            cam.start()
            self.assertTrue(wait_for(lambda: self.frames))
            cam.close()
        self.assertTrue(fds and ends)
        for fd in [f for pair in ends for f in pair]:   # both ends of both pipes, in this process
            with self.assertRaises(OSError):
                os.fstat(fd)

    def test_no_open_without_a_path(self):
        """OrcaSlicer audits every "open": one on a descriptor (subprocess.PIPE's file objects) has no target to
        show, so its prompt says nothing useful and a No broke the camera. A real audit hook records them."""
        seen, on = [], [True]

        def hook(event, args):
            if on[0] and event == "open" and isinstance(args[0], int):
                seen.append(args)
        sys.addaudithook(hook)   # hooks can't be removed: switched off below
        try:
            cam = self.make()
            cam.start()
            self.assertTrue(wait_for(lambda: self.frames))
            cam.close()
        finally:
            on[0] = False
        self.assertEqual(seen, [])

    def test_stop_then_start_again(self):
        cam = self.make()
        cam.start()
        self.assertTrue(wait_for(lambda: self.frames))
        cam.stop()
        self.assertEqual(self.pids_alive(), [])
        n = len(self.frames)
        cam.start()
        self.assertTrue(wait_for(lambda: len(self.frames) > n))
        self.assertEqual(self.spawned, 2)

    def test_idle_stops_the_process_and_start_resumes(self):
        cam = self.make(idle_s=0.4)
        cam.start()
        self.assertTrue(wait_for(lambda: self.frames))
        self.assertTrue(wait_for(lambda: self.pids_alive() == [], 3))
        n = len(self.frames)
        cam.start()
        cam.ack()
        self.assertTrue(wait_for(lambda: len(self.frames) > n))

    def test_start_twice_runs_one_process(self):
        cam = self.make()
        cam.start()
        cam.start()
        self.assertTrue(wait_for(lambda: self.frames))
        self.assertEqual(self.spawned, 1)


if __name__ == "__main__":
    unittest.main()
