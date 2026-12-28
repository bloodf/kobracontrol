"""Web access (opt-in, off by default): the Kobra Control page in any browser, on this computer, the LAN or through a
VPN such as Tailscale, while OrcaSlicer runs. Free of the `orca` module.

The page is the same compiled app.html; its browser transport (the foundation's installBrowserHost, pagehost.py's
/orca/message and /orca/poll) is unchanged. What this module adds is who may use it:

- An access token (secrets.token_urlsafe(32)), made when the user asks in the Kobra Control tab and shown there once;
  only its SHA-256 is kept (TOKEN_FILE, 0600). A new token signs every browser out.
- GET / without a session is a sign-in page without scripts; POST /login checks the token (constant time, a lockout
  after repeated wrong tokens), sets an HttpOnly, SameSite=Strict session cookie and goes back to /. POST /logout ends
  the session. Sessions live in memory: SESSION_S at most, SESSIONS_MAX at once, all gone when the server stops.
- Host: an IP literal the server answers on, localhost, or a name from Settings (web_hosts): a web site's own name
  resolving to this computer (DNS rebinding) is refused before anything else. Every POST needs an Origin (or
  Sec-Fetch-Site: same-origin) of this very host; channel bodies are JSON only, which a plain form can't send. No CORS.
- The signed-in browser is a remote role, below OrcaSlicer's own tab: `allowed()` lets through monitoring and the
  printer controls the page offers; settings, the language, permissions, certificates, the cloud account, diagnostics,
  the G-code console, renaming the printer and its Print Assist switches stay in OrcaSlicer. `outbound()` passes it
  only status-like messages, its own replies and a config cut down to what the page shows.
The log names refusals by reason only, never the token, the cookie or headers."""

import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import tempfile
import threading
import time
import urllib.parse

import bridge
import i18n
import pagehost
from filmatch import _replace
from i18n import lazy, tr

TOKEN_FILE = "web_access.json"
COOKIE = "kc_session"
SESSION_S = 7 * 24 * 3600
SESSIONS_MAX = 16
FORM_MAX = 4096
REPLY_PREFIX = "webaccess:"   # this server's page replies, apart from the Device tab's (pagehost.REPLY_PREFIX)
POLLS = 4                     # long polls waiting at once: pagehost's channel keeps 4 pages
PER_CLIENT = 3                # connections not signed in yet, at once, from one address (bridge's cap is 8 in all)
LIMITERS_MAX = 256            # addresses whose wrong tokens are counted
LOOPBACK = "127.0.0.1"
ANY = "0.0.0.0"

# ---------------------------------------------------------------------- the remote role

# Page messages a remote browser may send. "cmd" is checked against COMMANDS as well.
KINDS = frozenset(("hello", "lease", "fleet", "config", "frame_ack", "video_ack", "video_reset", "video_error", "cmd",
                   "preset_matches"))
# Service commands: monitoring and the printer controls the page offers. Not: console (typed G-code), assist and rename
# (the printer's own settings), find_certificate, printers_found (a network search), checkup, diagnostics and its
# folder, open_link, cloud_* except the camera (the account), search_printer / choose_printer (which printer this computer uses).
COMMANDS = frozenset((
    "connect", "pause", "resume", "stop", "set_temp", "set_fan", "set_light", "set_speed", "move", "home", "motors_off",
    "objects", "skip_objects", "slot_set", "slot_feed", "slot_retract", "auto_feed", "dry_start", "dry_stop", "device",
    "files", "file_details", "file_print", "file_delete", "bridge_start", "bridge_cancel", "videos", "video_delete",
    "spools", "spools_cache", "bind", "unbind", "remember_tag", "stock", "stock_assign", "usage", "usage_ack",
    "usage_retry", "cloud_camera", "cloud_camera_sdk"))   # a viewing ticket for the selected printer, never the sign-in
# Plugin messages a remote browser receives (plus its own replies and a cut-down config).
OUTBOUND = frozenset(("status", "offline", "frame", "video", "camera_error", "notice", "selection_changed",
                      "printers_changed"))
# Settings the page reads to show the dashboard and the print options; no addresses, URLs, ports or paths.
SAFE_SETTINGS = ("printer_name", "ui_language", "camera_enabled", "auto_leveling", "vibration_compensation",
                 "flow_calibration", "timelapse", "print_dialog", "remember_print_options", "print_memory", "dashboard",
                 "spoolman_auto", "spoolman_report_usage", "spoolman_tag_field", "spoolman_refresh_s", "cloud_enabled",
                 "active_printer", "spooler_hint_dismissed", "setup_hint_dismissed")


def allowed(message):
    """Whether a remote browser may send this page message. The Printers tab's Open (fleet with use) changes the
    printer this computer uses: OrcaSlicer's."""
    if not isinstance(message, dict) or message.get("type") not in KINDS:
        return False
    if message["type"] == "fleet" and message.get("use") is not None:
        return False
    return message["type"] != "cmd" or message.get("cmd") in COMMANDS


def role():
    """The remote role as the page reads it (boot data): its controls whose messages are not in here are off, so
    the page and allowed() go by one table."""
    return {"kinds": sorted(KINDS), "commands": sorted(COMMANDS)}


def remote_config(message):
    """A config message for a remote browser: the settings the page shows, saved printers by name, no secrets."""
    cfg = message.get("settings") if isinstance(message.get("settings"), dict) else {}
    settings = {k: cfg[k] for k in SAFE_SETTINGS if k in cfg}
    settings["console_enabled"] = False
    settings["printers"] = [{"id": p.get("id", ""), "name": p.get("name", ""), "cloud": p.get("cloud", "")}
                            for p in cfg.get("printers") or () if isinstance(p, dict)]
    cert = message.get("certificate") if isinstance(message.get("certificate"), dict) else {}
    spooler = message.get("spooler") if isinstance(message.get("spooler"), dict) else {}
    located = message.get("located") if isinstance(message.get("located"), dict) else {}
    return {"type": "config", "settings": settings, "certificate": {"found": bool(cert.get("found"))},
            "spooler": {"installed": bool(spooler.get("installed")), "dismissed": True},
            "version": message.get("version", ""), "limits": message.get("limits") or {}, "located": None,
            "agent_id": message.get("agent_id", ""), "setup": {}, "remote": True,
            "spoolman_set": bool(cfg.get("spoolman_url") or located.get("spoolman_url"))}   # whether, never where


def outbound(message):
    """The message as a remote browser gets it, or None when it is not for it."""
    if not isinstance(message, dict):
        return None
    kind = message.get("type")
    if kind == "config":
        return remote_config(message)
    if kind == "reply":
        rid = message.get("id")
        return message if isinstance(rid, str) and rid.startswith(REPLY_PREFIX) else None
    return message if kind in OUTBOUND else None


def _ip(text):
    try:
        return ipaddress.ip_address(text)
    except ValueError:
        return None


# ---------------------------------------------------------------------- the token

def _digest(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def has_token(folder):
    return bool(_stored(folder))


def _stored(folder):
    try:
        with open(os.path.join(folder, TOKEN_FILE), encoding="utf-8") as f:
            data = json.loads(f.read())
    except (OSError, ValueError):
        return ""
    value = data.get("sha256") if isinstance(data, dict) else None
    return value if isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) else ""


def new_token(folder):
    """A fresh token: its digest saved (0600, moved into place), the token itself returned once."""
    token = secrets.token_urlsafe(32)
    fd, tmp = tempfile.mkstemp(prefix="web_access-", dir=folder)   # created 0600
    try:
        try:   # os.write: a file object on a descriptor is an audited "open" without a path
            os.write(fd, json.dumps({"sha256": _digest(token), "created": int(time.time())}).encode("ascii"))
        finally:
            os.close(fd)
        _replace(tmp, os.path.join(folder, TOKEN_FILE))
    except BaseException:
        os.remove(tmp)
        raise
    return token


# ---------------------------------------------------------------------- the server

class _Channel(pagehost.Channel):
    """pagehost's channel with this server's own reply prefix, so a reply finds the right server's page."""

    def incoming(self, sid, message):
        message = super().incoming(sid, message)
        if isinstance(message, dict):   # the plugin leases per page session (plugin.page_name)
            message = {**message, "page_session": sid}
        if isinstance(message, dict) and isinstance(message.get("id"), str) and message["id"].startswith(pagehost.REPLY_PREFIX):
            message = {**message, "id": REPLY_PREFIX + message["id"][len(pagehost.REPLY_PREFIX):]}
        return message

    def push(self, message):
        """Queue an outbound() message: True when it was a reply to this server's page (nowhere else to go)."""
        rid = message.get("id") if isinstance(message, dict) and message.get("type") == "reply" else None
        if rid is not None:
            if not (isinstance(rid, str) and rid.startswith(REPLY_PREFIX)):
                return False
            super().push({**message, "id": pagehost.REPLY_PREFIX + rid[len(REPLY_PREFIX):]})
            return True
        super().push(message)
        return False


class _Server(bridge._Server):
    """The bridge's server (at most CONNECTIONS_MAX connections), at most PER_CLIENT of them not signed in yet from one
    address: a device that only opens connections can't take every slot from a signed-in browser, and two such devices
    still leave one. A signed-in request gives its address slot back (release), so several tabs never hit the cap.
    Behind a local proxy or tunnel every client is 127.0.0.1; X-Forwarded-For is never trusted."""

    def __init__(self, *args, **kwargs):
        self.clients, self.owner, self.clients_lock = {}, {}, threading.Lock()   # address -> count, request -> address
        super().__init__(*args, **kwargs)

    def process_request(self, request, client_address):
        ip = client_address[0] if client_address else ""
        with self.clients_lock:
            if self.clients.get(ip, 0) >= PER_CLIENT:
                refused = True
            else:
                refused = False
                self.clients[ip] = self.clients.get(ip, 0) + 1
                self.owner[request] = ip
        if refused:
            bridge.socketserver.TCPServer.shutdown_request(self, request)   # closed at once, never counted
            return
        super().process_request(request, client_address)

    def shutdown_request(self, request):   # every counted request ends here (its thread, or the bridge's own cap)
        super().shutdown_request(request)
        self.release(request)

    def release(self, request):
        """The request no longer counts for its address (signed in, or closed); a second call does nothing."""
        with self.clients_lock:
            ip = self.owner.pop(request, None)
            if ip is not None:
                left = self.clients.get(ip, 0) - 1
                if left > 0:
                    self.clients[ip] = left
                else:
                    self.clients.pop(ip, None)

    def server_bind(self):
        bridge.socketserver.TCPServer.server_bind(self)   # no getfqdn lookup
        self.server_name, self.server_port = self.server_address[0], self.server_address[1]


class WebAccess:
    """The server. page(): the page's HTML. on_message(message): a remote page's message that allowed() passed, ids
    rewritten (answer with push()). folder: where TOKEN_FILE is. hosts(): Settings' extra host names. start() binds on
    the caller's thread (OrcaSlicer asks for the network permission there) and serves on a thread of its own."""

    def __init__(self, bind, port, folder, page, on_message, refuse, hosts=lambda: [], log=print, clock=time.monotonic):
        self.bind, self.port, self.folder, self.page, self.on_message, self.refuse = bind, port, folder, page, on_message, refuse
        self.hosts, self.log, self.clock = hosts, log, clock
        self.channel = _Channel(clock)
        self.polls = threading.BoundedSemaphore(POLLS)
        self.limiters = {}   # client address -> bridge._Limiter: wrong tokens counted per address
        self.sessions = {}   # session id -> expiry (monotonic)
        self.lock = threading.Lock()
        self.server = self.thread = None

    # sessions -----------------------------------------------------------------------------------------------------

    def limiter(self, ip=""):
        """The sign-in limiter of one client address: a device sending wrong tokens locks only itself out."""
        with self.lock:
            limiter = self.limiters.get(ip)
            if limiter is None:
                if len(self.limiters) >= LIMITERS_MAX:   # ponytail: the oldest address forgotten; enough for a home LAN
                    del self.limiters[next(iter(self.limiters))]
                limiter = self.limiters[ip] = bridge._Limiter(self.clock)
            return limiter

    def sign_in(self, token, ip=""):
        """A new session id for the right token, else None (counted towards that address's lockout)."""
        stored = _stored(self.folder)
        if not stored or not hmac.compare_digest(_digest(token).encode(), stored.encode()):
            self.limiter(ip).wrong_key()
            return None
        sid = secrets.token_urlsafe(32)
        with self.lock:
            now = self.clock()
            self.sessions = {k: v for k, v in self.sessions.items() if v > now}
            while len(self.sessions) >= SESSIONS_MAX:   # the oldest sign-in goes
                del self.sessions[min(self.sessions, key=self.sessions.get)]
            self.sessions[sid] = now + SESSION_S
        return sid

    def valid(self, sid):
        if not sid:
            return False
        with self.lock:
            expiry = next((v for k, v in self.sessions.items() if hmac.compare_digest(k.encode(), sid.encode())), None)
        return expiry is not None and expiry > self.clock()

    def sign_out(self, sid=None):
        """End one session, or every session (a new token)."""
        with self.lock:
            if sid is None:
                self.sessions = {}
            else:
                self.sessions.pop(sid, None)

    def push(self, message):
        """A plugin message for the remote pages, through outbound(); True when it was one of their replies."""
        out = outbound(message)
        return out is not None and self.channel.push(out)

    # host and origin ----------------------------------------------------------------------------------------------

    def host_ok(self, host):
        """The Host header names this server by an address it answers on, localhost, or a Settings name."""
        host = (host or "").strip().lower()
        m = re.fullmatch(r"(\[[0-9a-f:.]+\]|[^:\[\]]+)(?::(\d{1,5}))?", host)
        if not m:
            return False
        name = m.group(1).strip("[]")
        ip = _ip(name)
        if ip is not None:
            if ip.version != 4 or ip.is_unspecified or ip.is_multicast or str(ip) == "255.255.255.255":
                return False
            return self.bind == ANY or str(ip) in (self.bind, LOOPBACK)
        return name == "localhost" or name in (self.hosts() or [])

    def proxy_origin(self, origin):
        """https://<a Settings host name>[:port]: the page through a TLS proxy (tailscale serve, Caddy, nginx), which
        may send its own Host. Only names the user listed, never an address (KBR-004)."""
        m = re.fullmatch(r"https://([^:/\[\]]+)(?::\d{1,5})?", (origin or "").strip().lower())
        return bool(m) and _ip(m.group(1)) is None and m.group(1) in (self.hosts() or [])

    # lifecycle ----------------------------------------------------------------------------------------------------

    def start(self):
        owner = self

        class Handler(_Handler):
            web = owner
        self.server = _Server((self.bind, self.port), Handler)
        self.server.log = self.log
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, name="kobracontrol-web", daemon=True)
        self.thread.start()
        self.log("kobracontrol: web access listening on %s:%d" % (self.bind, self.port))
        return self

    def stop(self):
        server, self.server = self.server, None
        if server is None:
            return
        self.sign_out()
        self.channel.close()
        server.shutdown()
        server.server_close()
        self.log("kobracontrol: web access stopped")


LOGIN_CSP = ("default-src 'none'; style-src 'unsafe-inline'; img-src data:; form-action 'self'; base-uri 'none'; "
             "frame-ancestors 'none'")
LOGIN_HTML = """<!DOCTYPE html>
<html lang="%(lang)s"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Kobra Control</title>
<style>
:root { color-scheme: light dark; font-family: system-ui, sans-serif; }
body { display: grid; place-items: center; min-height: 100vh; margin: 0; background: Canvas; color: CanvasText; }
form { display: grid; gap: .75rem; width: min(22rem, 90vw); padding: 1.5rem; border: 1px solid GrayText; border-radius: .75rem; }
h1 { font-size: 1.25rem; margin: 0; } p { margin: 0; font-size: .9rem; } .err { color: #c0392b; }
input, button { font: inherit; padding: .5rem .6rem; border-radius: .4rem; }
button { cursor: pointer; }
</style></head>
<body>%(body)s</body></html>"""
LOGIN_FORM = """<form method="post" action="/login">
<h1>Kobra Control</h1>
<p>%(help)s</p>%(error)s
<label for="token">%(label)s</label>
<input id="token" name="token" type="password" autocomplete="current-password" required autofocus maxlength="200">
<button type="submit">%(button)s</button>
</form>"""
# A browser refused by its Host or Origin (an address that is not allowed, a proxy's own name): where to fix it, never
# the name it sent.
REFUSED_BODY = '<form><h1>Kobra Control</h1><p class="err" role="alert">%(refused)s</p></form>'
LOGIN_TEXT = {"help": lazy("Enter the access token from Kobra Control > Settings > Web access in OrcaSlicer."),
              "label": lazy("Access token"), "button": lazy("Sign in"), "wrong": lazy("That token is not right."),
              "locked": lazy("Too many wrong tokens: wait a minute, then try again."),
              "none": lazy("No access token yet: create one in Kobra Control > Settings > Web access in OrcaSlicer."),
              "refused": lazy("This address is not allowed. Add the name you use under Kobra Control > Settings > Web access > Host names in OrcaSlicer.")}


def _html(text):
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


class _Handler(bridge._Handler):
    web = None
    server_version = "KobraControlWeb"

    def _send(self, status, body=b"", ctype="application/json", csp=None, headers=()):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(status)
        if body:
            self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for name, value in headers:
            self.send_header(name, value)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        if csp:
            self.send_header("Content-Security-Policy", csp)
        self.send_header("Connection", "close")
        self.end_headers()
        if body:
            self.wfile.write(body)
        self.close_connection = True

    def _refused(self, status, reason):
        self.web.log("kobracontrol: web access refused a request (%s)" % reason)
        if self.command == "POST":
            self._drain()
        if reason in ("host", "origin", "site") and (self.command == "GET" or self.path.split("?", 1)[0] == "/login"):
            return self._page(status, REFUSED_BODY, "")   # a browser navigating, or the sign-in form: say where to fix it
        self._send(status, {"error": "refused"})

    def _session(self):
        for part in (self.headers.get("Cookie") or "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == COOKIE:
                return value
        return ""

    def _checks(self, post):
        """Host, then (POST) same-origin; True when the request may go on (else answered)."""
        host = self.headers.get("Host") or ""
        if not self.web.host_ok(host):
            self._refused(403, "host")
            return False
        origin = self.headers.get("Origin")
        site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if origin is not None and origin.strip().lower() != "http://" + host.strip().lower() \
                and not self.web.proxy_origin(origin):
            self._refused(403, "origin")
            return False
        if post and origin is None and site != "same-origin":
            self._refused(403, "origin")
            return False
        if post and site and site != "same-origin":   # a link from elsewhere may open the page (no cookie: SameSite=Strict)
            self._refused(403, "site")
            return False
        return True

    def _admit(self):
        """A signed-in request: the whole-request deadline ends (a long poll waits, the page is large). Before this,
        a client that is not signed in has HEADER_DEADLINE for everything, sign-in included."""
        self._deadline.cancel()
        self.connection.settimeout(bridge.SOCKET_TIMEOUT)
        self.server.release(self.request)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if not self._checks(False):
            return
        if path != "/":
            return self._send(404, {"error": "not found"})
        if not self.web.valid(self._session()):
            return self._login_page()
        self._admit()
        html, csp = pagehost.page_with_nonce(self.web.page(), bridge.CLOUD_CAMERA_CONNECT)
        self._send(200, html.encode("utf-8"), "text/html; charset=utf-8", csp)

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if not self._checks(True):
            return
        if path == "/login":
            return self._login()
        if path == "/logout":
            self._drain()
            self.web.sign_out(self._session())
            return self._send(204, headers=[("Set-Cookie", self._cookie("", 0))])
        if path not in (pagehost.MESSAGE_PATH, pagehost.POLL_PATH):
            return self._refused(404, "path")
        if not self.web.valid(self._session()):
            return self._refused(401, "session")
        self._admit()
        sid = (self.headers.get("X-Orca-Session") or "").strip()
        if not pagehost.SESSION_RE.fullmatch(sid):
            return self._refused(400, "page session")
        message = pagehost.PageHost._body(self)
        if message is None:
            return self._send(400, {"error": "body"})
        if path == pagehost.POLL_PATH:
            if not self.web.polls.acquire(blocking=False):
                return self._send(503, {"error": "busy"})
            ack = message.get("ack") if isinstance(message, dict) else None   # a lost answer comes again (pagehost)
            try:
                seq, messages = self.web.channel.batch(sid, ack=ack if isinstance(ack, int) and not isinstance(ack, bool) else None)
            finally:
                self.web.polls.release()
            return self._send(200, {"messages": messages, "seq": seq})
        message = self.web.channel.incoming(sid, message)
        try:
            if allowed(message):
                self.web.on_message(message)
            else:
                self.web.refuse(message)
        except Exception as e:   # the plugin's own bug: a failure status, so the page answers it
            self.web.log("kobracontrol: web access message failed: %r" % (e,))
            return self._send(500, {"error": "failed"})
        self._send(204)

    def _cookie(self, value, max_age):
        # Secure only behind an https proxy (an allowed proxy Origin); plain http on the LAN would drop the cookie.
        secure = "; Secure" if (self.headers.get("Origin") or "").strip().lower().startswith("https://") else ""
        return "%s=%s; Path=/; HttpOnly; SameSite=Strict; Max-Age=%d%s" % (COOKIE, value, max_age, secure)

    def _login_page(self, status=200, error=""):
        self._page(status, LOGIN_FORM, error)

    def _page(self, status, form, error):
        text = {k: _html(tr(v)) for k, v in LOGIN_TEXT.items()}
        body = form % {**text, "error": '<p class="err" role="alert">%s</p>' % text[error] if error else ""}
        html = LOGIN_HTML % {"lang": i18n.language(), "body": body}
        self._send(status, html.encode("utf-8"), "text/html; charset=utf-8", LOGIN_CSP)

    def _login(self):
        web, ip = self.web, self.client_address[0] if self.client_address else ""
        limiter = web.limiter(ip)
        if limiter.locked() or not limiter.allow():
            self._drain()
            return self._login_page(429, "locked")
        try:
            length = int(self.headers.get("Content-Length") or -1)
        except ValueError:
            length = -1
        ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ctype != "application/x-www-form-urlencoded" or not 0 <= length <= FORM_MAX:
            self._drain()
            return self._send(400, {"error": "form"})
        form = urllib.parse.parse_qs(self.rfile.read(length).decode("utf-8", "replace"), max_num_fields=4)
        token = (form.get("token") or [""])[0].strip()
        if not _stored(web.folder):
            return self._login_page(503, "none")
        sid = web.sign_in(token, ip) if token else None
        if sid is None:
            if not token:
                limiter.wrong_key()
            web.log("kobracontrol: web access sign-in refused")
            return self._login_page(403, "wrong")
        web.log("kobracontrol: web access sign-in")
        self._send(303, headers=[("Location", "/"), ("Set-Cookie", self._cookie(sid, SESSION_S))])
