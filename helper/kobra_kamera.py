#!/usr/bin/env python3
"""Kobra Kamera: Anycubic's cloud camera inside OrcaSlicer on Linux, for the Kobra Control plugin.

OrcaSlicer's web view on Linux has no WebRTC, so a browser that has it receives the picture: this small service starts
a hidden Chrome or Chromium only while somebody watches, and serves its pictures as MJPEG on 127.0.0.1. The plugin
(src/kobracontrol/camera_helper.py) hands over a fresh viewing ticket each time and shows the stream.

    python3 kobra-kamera.py install      set up as a user service (no root) and print the address for Kobra Control
    python3 kobra-kamera.py url          print that address again
    python3 kobra-kamera.py test         check again which browser works
    python3 kobra-kamera.py uninstall    remove everything

Tickets and pictures stay in memory; nothing about them is logged. License: GPL-3.0-only. Contains the Agora Web SDK
(agora-rtc-sdk-ng, MIT, unmodified). The hidden-browser idea is from stighelge/anycubic-linux-camera (MIT)."""

import base64
import http.server
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
import zlib

RECEIVER = "@RECEIVER@"
SDK = "@SDK@"

HOME = os.path.expanduser("~")
CONFIG = os.path.join(HOME, ".config", "kobra-kamera", "config.json")
PROGRAM = os.path.join(HOME, ".local", "share", "kobra-kamera", "kobra-kamera.py")
UNIT = os.path.join(HOME, ".config", "systemd", "user", "kobra-kamera.service")
PORT = 8781
STREAM = "kobra-cloud.mjpeg"   # camera_helper.PATH knows the plugin's side by this name
START_S, STALE_S, UNWATCHED_S = 38.0, 10.0, 6.0
FRAME_MAX = 4 * 1024 * 1024
NATIVE = ("google-chrome-stable", "google-chrome", "chromium", "brave-browser", "vivaldi-stable", "microsoft-edge-stable",
          "chromium-browser")
FLATPAKS = ("com.google.Chrome", "org.chromium.Chromium", "com.google.ChromeDev", "com.brave.Browser",
            "com.microsoft.Edge", "com.vivaldi.Vivaldi", "io.github.ungoogled_software.ungoogled_chromium")
FLAGS = ("--headless=new", "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--disable-sync",
         "--mute-audio", "--disable-background-networking", "--disable-background-timer-throttling",
         "--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows",
         "--autoplay-policy=no-user-gesture-required", "--password-store=basic", "--window-size=640,400")


def log(text):
    print(text, flush=True)


# ---------------------------------------------------------------------- the browser

def browsers():
    """What is installed, best first: a command name, or "flatpak:<id>"."""
    found = [name for name in NATIVE if shutil.which(name)]
    if shutil.which("flatpak"):
        try:
            out = subprocess.run(["flatpak", "list", "--app", "--columns=application"], capture_output=True, text=True, timeout=20).stdout
        except (OSError, subprocess.TimeoutExpired):
            out = ""
        have = set(out.split())
        found += ["flatpak:" + app for app in FLATPAKS if app in have]
    return found


def command(browser, url):
    """(argv, profile folder): a folder of its own, one the sandboxed browser may write to."""
    if browser.startswith("flatpak:"):
        app = browser[8:]
        profile = os.path.join(HOME, ".var", "app", app, "cache", "kobra-kamera")
        start = ["flatpak", "run", "--die-with-parent", app]
    else:
        path = os.path.realpath(shutil.which(browser) or browser)
        snap = "/snap" in path or browser == "chromium-browser"
        profile = os.path.join(HOME, "snap", "chromium", "common", "kobra-kamera") if snap else os.path.join(HOME, ".cache", "kobra-kamera")
        start = [browser]
    # The shell stays as the parent: --die-with-parent then ends the sandbox when the group is stopped (its real
    # parent would be a short-lived thread of this program).
    return ["/bin/sh", "-c", '"$@"; exit 0', "kobra-kamera", *start, *FLAGS, "--user-data-dir=" + profile, url], profile


class Session:
    """One start of the hidden browser: its key, the ticket it takes once, the newest picture."""

    def __init__(self, ticket=None):
        self.key, self.ticket = secrets.token_urlsafe(24), ticket
        self.frame, self.seq, self.error, self.ended = b"", 0, "", False
        self.began = self.updated = self.watched = time.monotonic()
        self.viewers = 0
        self.proc = self.profile = None

    def launch(self, browser, port):
        argv, self.profile = command(browser, "http://127.0.0.1:%d/r/%s/%s" % (port, self.key, "" if self.ticket else "#test"))
        shutil.rmtree(self.profile, ignore_errors=True)
        os.makedirs(self.profile, mode=0o700, exist_ok=True)
        self.proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     start_new_session=True)

    def kill(self):
        if self.proc is not None:
            for sig, wait in ((signal.SIGTERM, 3), (signal.SIGKILL, 3)):
                try:
                    os.killpg(self.proc.pid, sig)
                    self.proc.wait(wait)
                except ProcessLookupError:
                    break
                except subprocess.TimeoutExpired:
                    continue
            try:   # the browser's own processes outlive the shell for a moment
                os.killpg(self.proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            self.proc.wait()
        if self.profile:
            shutil.rmtree(self.profile, ignore_errors=True)

    def over(self, now):
        """Why this session ends now, or None."""
        if self.error:
            return self.error
        if self.proc is not None and self.proc.poll() is not None:
            return "the hidden browser closed"
        if self.seq and now - self.updated > STALE_S:
            return "the picture stopped"
        if not self.seq and now - self.began > START_S:
            return "no picture came from the printer"
        if not self.viewers and now - self.watched > UNWATCHED_S:
            return "nobody is watching"
        return None


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, secret, browser, port=PORT):
        super().__init__(("127.0.0.1", port), Handler)
        self.secret, self.browser = secret, browser
        self.cond, self.session, self.starting = threading.Condition(), None, threading.Lock()
        self.pages = {"": (unpack(RECEIVER), "text/html; charset=utf-8"), "agora.js": (unpack(SDK), "text/javascript; charset=utf-8")}
        threading.Thread(target=self.watch, daemon=True).start()

    def handle_error(self, request, client_address):
        pass   # a viewer that left

    def start(self, ticket):
        with self.starting:   # one browser at a time: the older one is gone before the next uses the profile
            self.end(self.session, "")
            session = Session(ticket)
            session.launch(self.browser, self.server_address[1])
            with self.cond:
                self.session = session
            log("camera: starting" if ticket else "test: starting")
            return session

    def end(self, session, why):
        with self.cond:
            if session is None or session.ended:
                return
            session.ended, session.error, session.ticket, session.frame = True, session.error or why, None, b""
            self.cond.notify_all()
        log("camera: ended" + (" (%s)" % why if why else ""))
        session.kill()

    def watch(self):
        while True:
            time.sleep(0.5)
            session = self.session
            if session is not None and not session.ended:
                why = session.over(time.monotonic())
                if why:
                    with self.starting:
                        self.end(session, why)


def unpack(text):
    return zlib.decompress(base64.b64decode(text)) if not text.startswith("@") else b""


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 60

    def log_message(self, *args):
        pass   # requests carry the keys

    def answer(self, status, body=b"", kind="text/plain; charset=utf-8"):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def route(self):
        """("plugin", rest) for the plugin's secret, ("page", session, rest) for the hidden browser's key, else None."""
        me = "127.0.0.1:%d" % self.server.server_address[1]
        if self.headers.get("Host") != me:   # another site's name pointing here (DNS rebinding)
            return None
        origin, parts = self.headers.get("Origin"), self.path.split("?", 1)[0].split("/")[1:]
        if len(parts) == 2 and origin is None and secrets.compare_digest(parts[0].encode(), self.server.secret.encode()):
            return "plugin", parts[1]
        session = self.server.session
        if len(parts) == 3 and parts[0] == "r" and origin in (None, "http://" + me) and session is not None \
                and secrets.compare_digest(parts[1].encode(), session.key.encode()):
            return "page", session, parts[2]
        return None

    def do_GET(self):
        to = self.route()
        if to and to[0] == "page" and to[2] in self.server.pages:
            return self.answer(200, *self.server.pages[to[2]])
        if to == ("plugin", STREAM):
            return self.stream()
        self.answer(404)

    def do_POST(self):
        try:
            size = int(self.headers.get("Content-Length", ""))
        except ValueError:
            size = -1
        to = self.route()
        if to is None or not 0 <= size <= FRAME_MAX:
            self.close_connection = True
            return self.answer(404 if to is None else 400)
        body = self.rfile.read(size)
        if to == ("plugin", "ticket"):
            try:
                ticket = json.loads(body)
                if not isinstance(ticket, dict) or ticket.get("kind") not in ("agora", "kvs"):
                    raise ValueError
            except ValueError:
                return self.answer(400, b"not a viewing ticket")
            try:
                self.server.start(body)
            except OSError:
                return self.answer(503, b"the hidden browser did not start; run: kobra-kamera.py test")
            return self.answer(204)
        if to[0] != "page":
            return self.answer(404)
        self.page(to[1], to[2], body)

    def page(self, session, what, body):
        cond = self.server.cond
        with cond:
            if session.ended:
                status, out = 410, b""
            elif what == "ticket" and session.ticket:   # once
                status, out, session.ticket = 200, session.ticket, None
            elif what == "frame" and body[:2] == b"\xff\xd8":
                if not session.seq:
                    log("camera: playing")
                session.frame, session.updated, session.seq = body, time.monotonic(), session.seq + 1
                cond.notify_all()
                status, out = 204, b""
            elif what == "error":
                session.error = re.sub(r"[^ -~]", " ", body.decode("utf-8", "replace"))[:200] or "failed"
                status, out = 204, b""
            else:
                status, out = 404, b""
        self.answer(status, out, "application/json" if what == "ticket" else "text/plain")

    def stream(self):
        """The newest picture each time, never a queue. The answer waits for the first one, so a failure has its reason."""
        self.close_connection = True
        cond, session = self.server.cond, self.server.session
        if session is None or session.ended:
            return self.answer(409, b"no camera session")
        with cond:
            session.viewers += 1
            cond.wait_for(lambda: session.seq or session.ended, START_S + 5)
        try:
            if session.ended or not session.seq:
                return self.answer(502, (session.error or "no picture").encode())
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=kobra")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            last = 0
            while True:
                with cond:
                    cond.wait_for(lambda: session.seq != last or session.ended, 5)
                    if session.ended:
                        return
                    if session.seq == last:
                        continue
                    last, frame = session.seq, session.frame
                self.wfile.write(b"--kobra\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(frame) + frame + b"\r\n")
        except OSError:
            pass   # the viewer left
        finally:
            with cond:
                session.viewers -= 1
                session.watched = time.monotonic()


# ---------------------------------------------------------------------- setting up

def read_config():
    try:
        with open(CONFIG, encoding="utf-8") as f:
            data = json.load(f)
        return data if re.fullmatch(r"[\w-]{32,}", str(data.get("secret"))) else {}
    except (OSError, ValueError, AttributeError):
        return {}


def write_config(data):
    os.makedirs(os.path.dirname(CONFIG), mode=0o700, exist_ok=True)
    with open(os.open(CONFIG, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump(data, f)


def address(config):
    return "http://127.0.0.1:%d/%s/%s" % (config["port"], config["secret"], STREAM)


def try_browser(browser):
    """"" when this browser delivers pictures and can play the camera's video, else why not."""
    server = Server(secrets.token_urlsafe(24), browser, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        session = server.start(None)
        session.viewers = 1
        with server.cond:
            server.cond.wait_for(lambda: session.seq > 3 or session.error, 25)
        return "" if session.seq > 3 else session.error or "no picture"
    except OSError as e:
        return str(e)
    finally:
        server.end(server.session, "")
        server.shutdown()
        server.server_close()


def pick_browser():
    global log
    keep, log = log, lambda text: None
    try:
        for browser in browsers():
            print("  %s ... " % browser.replace("flatpak:", "Flatpak "), end="", flush=True)
            why = try_browser(browser)
            print(why or "OK")
            if not why:
                return browser
    finally:
        log = keep
    return None


def systemctl(*args):
    return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True)


def copy(text):
    for argv in (["wl-copy", text], ["qdbus", "org.kde.klipper", "/klipper", "setClipboardContents", text],
                 ["qdbus6", "org.kde.klipper", "/klipper", "setClipboardContents", text]):
        if shutil.which(argv[0]):
            try:
                if subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5).returncode == 0:
                    return True
            except (OSError, subprocess.TimeoutExpired):
                pass
    return False


def install():
    if os.geteuid() == 0:
        return "Bitte ohne sudo starten."
    if not shutil.which("systemctl"):
        return "systemd wurde nicht gefunden."
    systemctl("stop", "kobra-kamera.service")
    print("Suche einen passenden Browser:")
    browser = pick_browser()
    if browser is None:
        return "Kein passender Browser gefunden. Installiere Google Chrome oder Chromium und starte das hier noch mal."
    config = {"secret": secrets.token_urlsafe(24), "port": PORT, **read_config(), "browser": browser}
    write_config(config)
    os.makedirs(os.path.dirname(PROGRAM), exist_ok=True)
    if os.path.realpath(__file__) != os.path.realpath(PROGRAM):
        shutil.copyfile(__file__, PROGRAM)
    os.makedirs(os.path.dirname(UNIT), exist_ok=True)
    with open(UNIT, "w", encoding="utf-8") as f:
        f.write("[Unit]\nDescription=Kobra Kamera (Cloud-Kamera fuer OrcaSlicer)\n\n[Service]\n"
                "ExecStart=/usr/bin/env python3 %h/.local/share/kobra-kamera/kobra-kamera.py serve\n"
                "Restart=on-failure\nRestartSec=5\n\n[Install]\nWantedBy=default.target\n")
    systemctl("daemon-reload")
    done = systemctl("enable", "kobra-kamera.service")
    done = done if done.returncode else systemctl("restart", "kobra-kamera.service")
    if done.returncode:
        return "Der Dienst startet nicht: " + done.stderr.strip()
    time.sleep(1.5)
    if systemctl("is-active", "kobra-kamera.service").stdout.strip() != "active":
        return "Der Dienst startet nicht. Details: journalctl --user -u kobra-kamera -n 20"
    copied = copy(address(config))
    print("\nFertig. Diese Adresse in Kobra Control bei \"Kamerastream-URL\" eintragen%s:\n\n%s\n"
          % (" (schon in der Zwischenablage)" if copied else "", address(config)))
    return None


def uninstall():
    systemctl("disable", "--now", "kobra-kamera.service")
    for path in (UNIT, PROGRAM, CONFIG):
        if os.path.exists(path):
            os.remove(path)
    for path in (PROGRAM, CONFIG):
        try:
            os.rmdir(os.path.dirname(path))
        except OSError:
            pass
    systemctl("daemon-reload")
    print("Entfernt. Die Kamerastream-URL in Kobra Control bitte auch leeren.")


def serve():
    config = read_config()
    if not config:
        return "Noch nicht eingerichtet: kobra-kamera.py install"
    server = Server(config["secret"], config["browser"], config["port"])
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown).start())
    log("ready")
    try:
        server.serve_forever()
    finally:
        server.end(server.session, "")
    return None


def main():
    what = sys.argv[1] if len(sys.argv) > 1 else ""
    if what in ("install", "test"):
        return install()   # test: the same checks, the address stays
    if what == "uninstall":
        return uninstall()
    if what == "serve":
        return serve()
    if what == "url":
        config = read_config()
        return print(address(config)) if config else "Noch nicht eingerichtet: kobra-kamera.py install"
    return __doc__


if __name__ == "__main__":
    sys.exit(main())
