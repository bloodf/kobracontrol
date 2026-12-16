"""The Kobra Control tab's camera: ffmpeg turns the printer's RTSP (or HTTP-FLV) stream into MJPEG on its
stdout (a pipe read with os.read, never a file object on a descriptor), split here into JPEG frames. Free of the `orca` module. Ported in spirit from Kobralink's
camera.ts and KX-Bridge's camera.py (both GPL-3.0): the same low-latency input flags, restart with
backoff, and a restart when the printer rotates the stream token (`State.view()["camera_url_rev"]`).

    cam = Camera(get_url, on_frame, ffmpeg_path, on_error)
    cam.start()   # while the tab wants the camera; call again to renew (it stops itself after idle_s)
    cam.ack()     # the page showed the last frame; only then is the next one handed over
    cam.stop() / cam.close()

on_frame(jpeg_bytes) gets the LATEST frame, at most MAX_FPS per second, never before the previous one was
acknowledged (ACK_TIMEOUT s later it goes on anyway, a lost ack must not freeze the picture).
on_error(reason, text): "no_ffmpeg", "no_flv", "bad_input", "no_stream" or "failed" with a sanitized diagnostic.
Called again only when the reason or text changes. "no_ffmpeg" ends the reader:
it is reported once, not looked up again every second (the service marks ffmpeg missing and stops asking).

Relay is the default without ffmpeg: it reads the printer's HTTP-FLV itself and hands fragmented MP4 to the
page's own player (fmp4.py). Same start/stop/close; on_video({"codec", "init"}) then on_video({"data"}); its
on_error adds "unsupported" (the stream is not FLV/H.264: use ffmpeg instead).
"""

import http.client
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.parse

import diagnostics
import fmp4
from i18n import tr

MAX_FPS = 5.0
# Windows: ffmpeg is a console program; started from OrcaSlicer (a GUI app) it would flash a console window each time
NO_WINDOW = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
ACK_TIMEOUT = 5.0
EXTRA_DIRS = ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin")   # a GUI app's PATH often lacks Homebrew
MAX_FRAME = 4 * 1024 * 1024
SOI, EOI = b"\xff\xd8", b"\xff\xd9"
POLL = 0.1


def argv(url, ffmpeg="ffmpeg"):
    """The exact command line (a list, never a shell string; OrcaSlicer matches it verbatim)."""
    if not isinstance(url, str) or not url.lower().startswith(("rtsp://", "http://", "https://")) \
            or "://" in url and not url.split("://", 1)[1]:
        raise ValueError(tr("not a camera stream URL"))
    base = ["-fflags", "nobuffer", "-flags", "low_delay", "-timeout", "10000000"]
    # Only the stream's own protocols: a redirect or a playlist in the stream never opens file:, pipe: or concat:
    if url.lower().startswith("rtsp://"):
        base += ["-protocol_whitelist", "rtsp,rtp,tcp,udp",
                 "-probesize", "32", "-analyzeduration", "0", "-rtsp_transport", "tcp"]
    else:
        base += ["-protocol_whitelist", "http,https,tcp,tls",
                 "-use_wallclock_as_timestamps", "1", "-probesize", "500000", "-analyzeduration", "500000"]
    return [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "warning", *base, "-i", url, "-an",
            "-vf", "fps=10,scale=640:-2", "-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", "5",
            "-flush_packets", "1", "pipe:1"]


def find_ffmpeg(setting=""):
    """The ffmpeg to run: the settings path, else PATH, else the usual install folders; None when none works."""
    name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    candidates = [setting] if setting else []
    candidates.append(shutil.which("ffmpeg"))
    candidates += [os.path.join(d, name) for d in EXTRA_DIRS]
    return next((c for c in candidates if c and os.path.isfile(c) and os.access(c, os.X_OK)), None)


_FLV = r"""['"]?(?:live_?)?flv\b['"]?"""
_NO_FLV = re.compile(r"(?:unknown|unsupported) input format[: ]+" + _FLV + r"|" +
                     r"(?:" + _FLV + r" demuxer|demuxer[: ]+" + _FLV + r") (?:is )?(?:not found|disabled|unavailable)", re.I)
_BAD_INPUT = re.compile(r"invalid data found when processing input|demuxer not found|unknown input format", re.I)


def missing_flv(text):
    """Only an explicit demuxer diagnostic establishes this. A bad or truncated stream can also fail to open."""
    return bool(_NO_FLV.search(text))


SNAPSHOT_S = 8.0   # s one picture may take: ffmpeg is killed after that


def snapshot(url, ffmpeg, timeout=SNAPSHOT_S, popen=subprocess.Popen):
    """One JPEG from the stream (ffmpeg stops after the first frame), or None (no stream URL, ffmpeg not started or no
    frame in time). Pipes as Camera._session makes them, each closed on every path."""
    try:
        cmd = argv(url, ffmpeg)
    except ValueError:
        return None
    cmd[-1:-1] = ["-frames:v", "1"]
    out_r, out_w = os.pipe()
    try:
        proc = popen(cmd, stdin=subprocess.DEVNULL, stdout=out_w, stderr=subprocess.DEVNULL, **NO_WINDOW)
    except BaseException as e:   # the read end too, whatever the launch raised
        os.close(out_r)
        if isinstance(e, OSError):
            return None
        raise
    finally:
        os.close(out_w)
    killer = threading.Timer(timeout, Camera._kill, (proc,))
    killer.daemon = True
    killer.start()
    data = b""
    try:
        for chunk in iter(lambda: os.read(out_r, 65536), b""):
            data += chunk
            if len(data) > MAX_FRAME:
                break
    except OSError:
        data = b""
    finally:
        killer.cancel()
        os.close(out_r)
        Camera._kill(proc)
    frames = FrameSplitter().feed(data)
    return frames[0] if frames else None


class FrameSplitter:
    """Cuts a byte stream into JPEGs at SOI/EOI markers; bytes before the first SOI are dropped."""

    def __init__(self, limit=MAX_FRAME):
        self.buf, self.limit = b"", limit

    def feed(self, chunk):
        self.buf += chunk
        frames = []
        while True:
            start = self.buf.find(SOI)
            if start < 0:
                self.buf = self.buf[-1:] if self.buf.endswith(SOI[:1]) else b""
                return frames
            end = self.buf.find(EOI, start + 2)
            if end < 0:
                self.buf = self.buf[start:] if len(self.buf) - start <= self.limit else b""
                return frames
            frames.append(self.buf[start:end + 2])
            self.buf = self.buf[end + 2:]


class Camera:
    def __init__(self, get_url, on_frame, ffmpeg_path="", on_error=None, popen=subprocess.Popen,
                 backoff=(2.0, 60.0), idle_s=15.0, log=print, clock=time.monotonic):
        self.get_url, self.on_frame, self.on_error = get_url, on_frame, on_error
        self.ffmpeg_path, self.popen, self.backoff, self.idle_s = ffmpeg_path, popen, backoff, idle_s
        self.log, self.clock = log, clock
        self._lock = threading.Lock()          # start / stop
        self._cond = threading.Condition()     # latest frame, ack state
        self._stop = threading.Event()
        self._threads = []
        self._proc = None
        self._closed = False
        self._touched = 0.0
        self._latest = None
        self._awaiting, self._sent_at = False, 0.0
        self._last_error = None

    def set_ffmpeg(self, path):
        self.ffmpeg_path = path or ""

    # ---- called by the service ----------------------------------------------------------------
    def start(self):
        with self._lock:
            if self._closed:
                return
            self._touched = self.clock()
            if self._threads and not self._stop.is_set() and all(t.is_alive() for t in self._threads):
                return
            self._join()
            self._stop = threading.Event()
            self._last_error = None
            self._threads = [threading.Thread(target=f, name="kobracontrol-camera-" + n, daemon=True)
                             for n, f in (("run", self._run), ("send", self._send))]
            for t in self._threads:
                t.start()

    def ack(self):
        with self._cond:
            self._awaiting = False
            self._cond.notify_all()
        self._touched = self.clock()

    def stop(self):
        with self._lock:
            self._join()

    def close(self):
        with self._lock:
            self._closed = True
            self._join()

    def _join(self):
        self._stop.set()
        with self._cond:
            self._cond.notify_all()
        for t in self._threads:
            if t is not threading.current_thread():
                t.join(5)
        self._threads = []
        self._kill(self._proc)
        with self._cond:
            self._latest, self._awaiting = None, False

    # ---- worker threads -----------------------------------------------------------------------
    def _fail(self, reason, text=""):
        if (reason, text) != self._last_error:
            self._last_error = (reason, text)
            if self.on_error:
                try:
                    self.on_error(reason, text)
                except Exception as e:  # a broken callback must not kill the camera
                    self.log("kobracontrol camera: on_error raised %r" % (e,))

    @staticmethod
    def _kill(proc):
        if proc is None:
            return
        try:
            proc.kill()
        except OSError:
            pass
        try:
            proc.wait(5)
        except (subprocess.TimeoutExpired, OSError):
            pass

    def _run(self):
        stop, fails = self._stop, 0
        try:
            while not stop.is_set():
                if self.clock() - self._touched > self.idle_s:
                    return
                setting = self.ffmpeg_path
                exe = find_ffmpeg(setting)
                if exe is None:
                    self._fail("no_ffmpeg", tr("ffmpeg was not found"))
                    return
                url = self.get_url()
                try:
                    cmd = argv(url, exe)
                except ValueError:
                    self._fail("no_stream", tr("the printer has not announced a camera stream"))
                    stop.wait(0.5)
                    continue
                got, text, changed = self._session(cmd, url, stop)
                if stop.is_set():
                    return
                if got:
                    fails = 0
                if changed:
                    fails = 0
                    continue
                if not got and missing_flv(text):
                    self._fail("no_flv", tr("This ffmpeg build cannot read FLV input."))
                    # An unchanged, incompatible executable cannot recover by relaunching on every lease.
                    while not stop.wait(0.5) and setting == self.ffmpeg_path and self.get_url() == url:
                        if self.clock() - self._touched > self.idle_s:
                            return
                    fails = 0
                    continue
                if not got and _BAD_INPUT.search(text):
                    self._fail("bad_input", tr("ffmpeg could not read the camera stream."))
                else:
                    self._fail("failed", text or tr("ffmpeg ended"))
                fails += 1
                stop.wait(min(self.backoff[0] * 2 ** (fails - 1), self.backoff[1]))
        finally:
            stop.set()
            with self._cond:
                self._cond.notify_all()

    def _session(self, cmd, url, stop):
        """Run one ffmpeg until it ends, the URL changes or we stop. (got_frame, last stderr line, url_changed)

        Its stdout and stderr are pipes made here (os.pipe) and read with os.read: subprocess.PIPE would wrap them in
        file objects opened on a descriptor, an audited "open" without a path that OrcaSlicer can only show as a
        prompt with no target (a No there broke the camera)."""
        out_r, out_w = os.pipe()
        try:
            err_r, err_w = os.pipe()
        except BaseException:
            os.close(out_r)
            os.close(out_w)
            raise
        try:
            proc = self.popen(cmd, stdin=subprocess.DEVNULL, stdout=out_w, stderr=err_w, **NO_WINDOW)
        except BaseException as e:   # the read ends too, whatever the launch raised
            for fd in (out_r, err_r):
                os.close(fd)
            if isinstance(e, OSError):
                return False, str(e), False
            raise
        finally:
            for fd in (out_w, err_w):   # the child has its copies: EOF comes when ffmpeg ends
                os.close(fd)
        self._proc = proc
        with self._cond:
            self._latest = None
        tail, got = [""], [False]

        def drain():
            def remember(raw):
                line = "".join(c for c in raw.decode("utf-8", "replace") if c.isprintable()).strip()
                if not line or missing_flv(tail[0]):
                    return
                # Generic exit lines follow input errors. Keep the latter, without camera URLs or query strings.
                line = re.sub(r"\S+://\S+", "[stream]", line)
                if missing_flv(line) or _BAD_INPUT.search(line) or not _BAD_INPUT.search(tail[0]):
                    tail[0] = line

            rest = b""
            try:
                for chunk in iter(lambda: os.read(err_r, 4096), b""):
                    *lines, rest = (rest + chunk).split(b"\n")
                    rest = rest[-4096:]
                    for line in lines:
                        remember(line)
            except OSError:   # closed under it after a join timed out: the session is over anyway
                pass
            remember(rest)

        def read():
            splitter = FrameSplitter()
            while True:
                try:
                    chunk = os.read(out_r, 65536)
                except OSError:
                    return
                if not chunk:
                    return
                for frame in splitter.feed(chunk)[-1:]:   # only the newest of a burst matters
                    got[0] = True
                    with self._cond:
                        self._latest = frame
                        self._cond.notify_all()

        workers = [threading.Thread(target=f, daemon=True, name="kobracontrol-camera-io") for f in (drain, read)]
        for w in workers:
            w.start()
        changed = False
        while not stop.is_set() and proc.poll() is None:
            if self.clock() - self._touched > self.idle_s:
                stop.set()
            elif self.get_url() != url:
                changed = True
                break
            stop.wait(POLL)
        self._kill(proc)
        for w in workers:
            w.join(2)
        for fd in (out_r, err_r):   # after the readers ended: a closed pipe under a reader would raise
            try:
                os.close(fd)
            except OSError:
                pass
        self._proc = None
        if got[0]:
            self._last_error = None
        return got[0], diagnostics.mask(tail[0])[:512], changed

    def _send(self):
        stop = self._stop
        while not stop.is_set():
            with self._cond:
                now = self.clock()
                due = self._sent_at + 1.0 / MAX_FPS
                held = self._awaiting and now - self._sent_at < ACK_TIMEOUT
                if self._latest is None or held or now < due:
                    wait = POLL if self._latest is None or held else due - now
                    self._cond.wait(min(wait, POLL))
                    continue
                frame, self._latest = self._latest, None
                self._awaiting, self._sent_at = True, now
            try:
                self.on_frame(frame)
            except Exception as e:
                self.log("kobracontrol camera: on_frame raised %r" % (e,))


STALL_S = 10.0   # no bytes for this long: the stream is dead, reconnect
RECONNECT_S = 0.5
STEADY_S = 5.0   # a connection that played this long resets the backoff; a shorter one counts as a failure
MAX_UNACKED = 30   # fragments the page has not acknowledged (3 s at 10 fps): drop to the next keyframe


class Relay(Camera):
    """The printer's HTTP-FLV stream remuxed to fragmented MP4 for the page's player: no ffmpeg involved.
    Reconnects when the stream drops, starts over when the printer rotates the stream token (a new URL), and
    sends nothing before the first keyframe. resend_init(): a page player that (re)attached gets the current
    stream's init segment again (it then skips fragments up to the next keyframe). ack(): the page took a
    fragment; while MAX_UNACKED are outstanding, fragments are dropped up to the next keyframe. stop() and close()
    return at once (the threads wind down on their own), so the UI thread never waits on the network."""

    def __init__(self, get_url, on_video, on_error=None, connect=http.client.HTTPConnection, backoff=(2.0, 60.0),
                 idle_s=15.0, log=print, clock=time.monotonic):
        super().__init__(get_url, on_video, "", on_error, backoff=backoff, idle_s=idle_s, log=log, clock=clock)
        self.connect = connect
        self._init = None   # the current stream's init message, for a player that attaches later
        self._unacked, self._skipping, self._acked_at = 0, False, 0.0
        self._sgen = 0   # the current connection; fragments of an older one are dropped

    def resend_init(self):
        init = self._init
        if init is not None and not self._stop.is_set():
            with self._cond:   # a new player: acks owed by the old one will never come
                self._unacked, self._skipping = 0, False
            self._deliver(init)

    def ack(self):
        with self._cond:
            self._unacked = max(0, self._unacked - 1)
            self._acked_at = self.clock()
        self._touched = self.clock()

    def _join(self):   # never waits: the old threads see their stop event and end within a poll
        self._stop.set()
        self._threads = []

    def _send(self):   # Camera's frame pacing is not needed: every fragment goes out, the decoder needs them all
        self._stop.wait()

    def _run(self):
        stop, fails = self._stop, 0
        try:
            while not stop.is_set():
                if self.clock() - self._touched > self.idle_s:
                    return
                url = self.get_url()
                if not isinstance(url, str) or not url.lower().startswith("http://") or not url[7:]:
                    self._fail("no_stream", tr("the printer has not announced a camera stream"))
                    stop.wait(0.5)
                    continue
                began = self.clock()
                got, reason, text, changed = self._session(url, stop)
                if stop.is_set():
                    return
                if changed or got and self.clock() - began >= STEADY_S:   # it played: reconnect at once
                    fails = 0
                    stop.wait(0 if changed else RECONNECT_S)
                    continue
                if not got:   # a stream that plays a moment and drops backs off quietly, without an error
                    self._fail(reason, text or tr("the camera stream ended"))
                fails += 1
                stop.wait(min(self.backoff[0] * 2 ** (fails - 1), self.backoff[1]))
        finally:
            stop.set()

    def _session(self, url, stop):
        """Read one connection until it ends, the URL changes or we stop. (got, reason, error text, url_changed)"""
        parts = urllib.parse.urlsplit(url)
        done = threading.Event()
        box = {"sock": None, "got": False, "reason": "failed", "error": ""}
        self._sgen += 1
        gen = self._sgen

        def pump():
            conn = None
            try:
                conn = self.connect(parts.hostname, parts.port or 80, timeout=STALL_S)
                conn.connect()
                box["sock"] = conn.sock
                if done.is_set():
                    return
                conn.request("GET", (parts.path or "/") + ("?" + parts.query if parts.query else ""))
                resp = conn.getresponse()
                if resp.status not in (200, 206):
                    raise fmp4.FlvError("HTTP %d" % resp.status)
                remux = fmp4.Remuxer()
                if done.is_set() or gen != self._sgen:   # a newer connection took over: its init segment stays
                    return
                self._init = None
                while not done.is_set():
                    chunk = resp.read1(65536)
                    if not chunk:
                        return
                    for event in remux.feed(chunk):
                        if done.is_set():
                            return
                        if not box["got"]:
                            box["got"], self._last_error = True, None
                        if gen != self._sgen:   # a newer connection took over
                            return
                        self._emit(event)
            except fmp4.Unsupported as e:
                box.update(reason="unsupported", error=str(e))
            except (OSError, ValueError, struct.error, http.client.HTTPException) as e:   # FlvError is a ValueError
                box["error"] = str(e) or type(e).__name__
            finally:
                if conn is not None:
                    conn.close()

        worker = threading.Thread(target=pump, daemon=True, name="kobracontrol-camera-relay")
        worker.start()
        changed = False
        while not stop.is_set() and worker.is_alive():
            if self.clock() - self._touched > self.idle_s:
                stop.set()
            elif self.get_url() != url:
                changed = True
                break
            stop.wait(POLL)
        done.set()
        if box["sock"] is not None:
            try:
                box["sock"].shutdown(socket.SHUT_RDWR)   # unblocks a read waiting on a silent printer
            except OSError:
                pass
        worker.join(2)
        return box["got"], box["reason"], box["error"], changed

    def _emit(self, event):
        if event[0] == "init":
            message = self._init = {"codec": event[1], "init": event[2]}
            with self._cond:
                self._unacked, self._skipping = 0, False
        else:
            with self._cond:   # a page that falls behind: skip to a keyframe rather than queue without end
                if self._unacked and self.clock() - self._acked_at > ACK_TIMEOUT:
                    self._unacked = 0   # acks lost (a reloaded page): never freeze the picture on them
                if self._unacked >= MAX_UNACKED or self._skipping and not event[2]:
                    self._skipping = True
                    return
                self._skipping = False
                if not self._unacked:
                    self._acked_at = self.clock()   # the clock for ACK_TIMEOUT starts at the first unacked one
                self._unacked += 1
            message = {"data": event[1], "key": event[2]}
        self._deliver(message)

    def _deliver(self, message):
        try:
            self.on_frame(message)
        except Exception as e:
            self.log("kobracontrol camera: on_video raised %r" % (e,))
