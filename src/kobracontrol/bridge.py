"""Upload-and-Print bridge (opt-in, off by default): a minimal OctoPrint-compatible HTTP server on 127.0.0.1 only,
so OrcaSlicer's OctoPrint host type can Upload and Upload-and-Print to the Kobra X through this plugin. Free of the
`orca` module.

OrcaSlicer's client (src/slic3r/Utils/OctoPrint.cpp): GET /api/version must answer JSON with "api" and a "text"
starting with "OctoPrint"; POST /api/files/local is multipart/form-data with the fields "print" ("true"/"false"),
"path", "plateindex" (optional) and the "file" part; both send the key in the X-Api-Key header. A failed request's
body is shown to the user, so refusals say why in plain words.

Each saved printer also has a key of its own (printer_key), worked out from the bridge's: a printer preset holding it
always reaches that printer. The bridge's own key reaches the printer in use.

Guards: bound to 127.0.0.1 (never all interfaces); every request needs a key (compared in constant time) and a
Host header naming 127.0.0.1 or localhost (DNS rebinding); no CORS headers, so a web page can't send the key;
at most CONNECTIONS_MAX connections and one upload at a time, a request budget per minute and a lockout after
repeated wrong keys; uploads capped at UPLOAD_MAX. The log names files and outcomes only, never the key or headers.

OrcaSlicer's Device tab (printer agents off) opens the preset's host URL, this server: GET / is the Kobra Control
page, and its messages use /orca/message and /orca/poll (pagehost.py, shared with U1 Control: same-origin only, the
key OrcaSlicer adds to the page's fetch()). Those paths are not counted in the request budget: the page talks
often."""

import base64
import collections
import glob
import hashlib
import hmac
import http.server
import json
import os
import re
import secrets
import socket
import socketserver
import sys
import tempfile
import threading
import time

import filelock
from filmatch import _replace   # os.replace retried while Windows refuses it to a reader
import pagehost
from i18n import tr

HOST = "127.0.0.1"
DEFAULT_PORT = 8765
KEY_FILE = "bridge_key.txt"
UPLOAD_MAX = 1024 ** 3          # the G-code limit of a print job (jobs.GCODE_MAX)
FIELD_MAX = 1024                # bytes of a form field other than the file
REQUESTS_PER_MINUTE = 30
WRONG_KEYS_PER_MINUTE = 5
SOCKET_TIMEOUT = 30.0           # s per read once the request is admitted
HEADER_TIMEOUT = 5.0            # s per read before that
HEADER_DEADLINE = 10.0          # s for the request line and all headers together
DRAIN_MAX = 64 * 1024           # bytes of a refused request's body read before answering
PARTS_MAX = 16
VERSION = {"api": "0.1", "server": "1.0.0", "text": "OctoPrint 1.0.0 (Kobra Control bridge)"}
CHUNK = 64 * 1024
STALE_PART_S = 3600.0          # an upload's temp file older than this was left by a crash
CONNECTIONS_MAX = 8            # the page's long poll holds one; OrcaSlicer's requests and a reload the others
# The cloud camera (cloud_camera.py): the Agora SDK in the page reaches Agora's access points and edge gateways (any port)
# over HTTPS and WSS, added to the page's connect-src (PageHost connect_src, webaccess). The picture itself is WebRTC,
# which CSP does not govern. SDK 4.25.0 added realtimemesh.com and sdrtnsvc.com to its access point lists.
CLOUD_CAMERA_CONNECT = tuple("%s://*.%s:*" % (scheme, domain)
                             for domain in ("agora.io", "sd-rtn.com", "rtesvc.com", "rtnsvc.com", "realtimemesh.com", "sdrtnsvc.com")
                             for scheme in ("https", "wss"))
# Printers without Agora: Amazon Kinesis Video (ui/src/core/kinesis.ts), its control plane and signalling endpoints. A CSP
# wildcard is the leftmost label only, so the regions are listed instead of opening all of amazonaws.com.
CLOUD_CAMERA_CONNECT += tuple(url % region for region in (
    "us-east-1", "us-east-2", "us-west-2", "ca-central-1", "sa-east-1", "eu-west-1", "eu-west-2", "eu-west-3", "eu-central-1",
    "ap-south-1", "ap-southeast-1", "ap-southeast-2", "ap-northeast-1", "ap-northeast-2")
    for url in ("https://kinesisvideo.%s.amazonaws.com", "https://*.kinesisvideo.%s.amazonaws.com", "wss://*.kinesisvideo.%s.amazonaws.com"))


class Refused(Exception):
    """An upload refused with an HTTP status and a message for the user."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


# ---------------------------------------------------------------------- the key

def new_key():
    return secrets.token_urlsafe(24)


def read_key(folder, missing=""):
    """The saved key; `missing` when there is no usable key file (none, or one holding something else than a key:
    a new key is made then), "" when it can't be read right now (a transient error: kept). A BOM an editor saved in
    front of the key is dropped."""
    try:
        with open(os.path.join(folder, KEY_FILE), encoding="utf-8-sig") as f:
            key = f.read().strip()
    except FileNotFoundError:
        return missing
    except ValueError:   # not text: no key
        return missing
    except OSError:
        return ""
    return key if re.fullmatch(r"[\w-]{20,}", key, re.ASCII) else missing


def write_key(folder, key):
    """The key in its own file, readable by the user only (0600; created that way, never widened)."""
    fd, tmp = tempfile.mkstemp(prefix="bridge_key-", dir=folder)   # created 0600
    try:
        try:   # os.write, not os.fdopen: a file object on a descriptor is an audited "open" without a path
            os.write(fd, key.encode("ascii"))
        finally:
            os.close(fd)
        _replace(tmp, os.path.join(folder, KEY_FILE))   # a reader sees the old key or the new one, never an empty file
    except BaseException:
        os.remove(tmp)
        raise
    return key


def key_for(folder):
    """The saved key, a new saved one when there is no key file ("" when it is there but unreadable: kept). Looked at
    again under the folder's lock before writing, so two OrcaSlicer windows starting together share one key."""
    key = read_key(folder, missing=None)
    if key is not None:
        return key
    with filelock.locked(os.path.join(folder, KEY_FILE)):
        key = read_key(folder, missing=None)
        return write_key(folder, new_key()) if key is None else key


def printer_key(master_key, printer_id):
    """The key of one saved printer: the same for its id until the bridge's own key is replaced, and no way back to that
    one. "" without a usable key or id. Never stored."""
    if not (master_key and master_key.isascii() and printer_id and printer_id.isascii() and printer_id.isalnum()):
        return ""
    digest = hmac.new(master_key.encode("ascii"), ("printer:" + printer_id).encode("ascii"), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


# ---------------------------------------------------------------------- multipart, streamed

class _Body:
    """The request body: at most `length` bytes of rfile, with bytes pushed back."""

    def __init__(self, rfile, length):
        self.rfile, self.left, self.back, self.at = rfile, length, b"", 0

    def push(self, data):
        self.back, self.at = data + self.back[self.at:], 0

    def read(self, n):
        if self.at < len(self.back):
            out = self.back[self.at:self.at + n]
            self.at += len(out)
            return out
        data = self.rfile.read(min(n, self.left)) if self.left > 0 else b""
        self.left -= len(data)
        return data

    def readline(self, limit):
        out = b""
        while not out.endswith(b"\n") and len(out) < limit:
            data = self.read(1)
            if not data:
                break
            out += data
        return out


def _disposition(headers):
    text = headers.get("content-disposition", "")
    name = re.search(r'\bname="([^"]*)"', text)
    filename = re.search(r'\bfilename="([^"]*)"', text)
    return (name.group(1) if name else ""), (filename.group(1) if filename else None)


def _part_headers(body):
    headers = {}
    for _ in range(16):
        line = body.readline(FIELD_MAX)
        if line in (b"\r\n", b"\n"):
            return headers
        if not line.endswith(b"\n"):
            break
        key, _, value = line.decode("utf-8", "replace").partition(":")
        headers[key.strip().lower()] = value.strip()
    raise Refused(400, tr("malformed upload"))


def _copy_part(body, delim, sink, cap):
    """Copy the part's data to sink up to the delimiter; returns the bytes written."""
    buf, written = b"", 0
    while True:
        chunk = body.read(CHUNK)
        if not chunk:
            raise Refused(400, tr("the upload ended early"))
        buf += chunk
        i = buf.find(delim)
        if i >= 0:
            written += i
            if written > cap:
                raise Refused(413, tr("the upload is too large"))
            sink(buf[:i])
            body.push(buf[i + len(delim):])
            return written
        keep = len(buf) - len(delim) + 1
        if keep > 0:
            written += keep
            if written > cap:
                raise Refused(413, tr("the upload is too large"))
            sink(buf[:keep])
            buf = buf[keep:]


def parse_upload(rfile, length, boundary, open_file):
    """(fields, filename) of a multipart body; the "file" part streams to open_file(), a writable binary file."""
    body = _Body(rfile, length)
    marker = b"--" + boundary
    if body.readline(len(marker) + 4).rstrip(b"\r\n") != marker:
        raise Refused(400, tr("malformed upload"))
    fields, filename, delim = {}, None, b"\r\n" + marker
    for _ in range(PARTS_MAX):
        name, part_file = _disposition(_part_headers(body))
        if name == "file" and part_file is not None and filename is None:
            filename, out = part_file, open_file()
            _copy_part(body, delim, out.write, UPLOAD_MAX)
        else:
            value = []
            _copy_part(body, delim, value.append, FIELD_MAX)
            fields[name] = b"".join(value).decode("utf-8", "replace")
        tail = body.read(2)
        if len(tail) == 1:   # the delimiter ended 1 byte before a chunk boundary: the second byte is in the next read
            tail += body.read(1)
        if tail == b"--":
            return fields, filename
        if tail != b"\r\n":
            break
    raise Refused(400, tr("malformed upload"))


# ---------------------------------------------------------------------- the server

class _Limiter:
    def __init__(self, clock=time.monotonic):
        self.clock, self.requests, self.wrong = clock, collections.deque(), collections.deque()
        self.lock = threading.Lock()

    def _recent(self, events):
        while events and self.clock() - events[0] > 60.0:
            events.popleft()
        return events

    def allow(self):
        with self.lock:
            if len(self._recent(self.wrong)) >= WRONG_KEYS_PER_MINUTE or len(self._recent(self.requests)) >= REQUESTS_PER_MINUTE:
                return False
            self.requests.append(self.clock())
            return True

    def locked(self):
        """Too many wrong keys this minute."""
        with self.lock:
            return len(self._recent(self.wrong)) >= WRONG_KEYS_PER_MINUTE

    def wrong_key(self):
        with self.lock:
            self.wrong.append(self.clock())


class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    allow_reuse_address = os.name != "nt"   # on Windows SO_REUSEADDR would let another program take the port
    daemon_threads = True
    block_on_close = False

    def __init__(self, *args, **kwargs):
        self.slots = threading.BoundedSemaphore(CONNECTIONS_MAX)
        super().__init__(*args, **kwargs)

    def process_request(self, request, client_address):   # a connection over the cap is closed at once
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    log = print

    def handle_error(self, request, client_address):   # one line in the plugin log, not a traceback on stderr
        self.log("kobracontrol: upload bridge request ended early: %r" % (sys.exc_info()[1],))

    def server_bind(self):   # HTTPServer's own also looks up the host name (socket.getfqdn): not needed here
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = HOST, self.server_address[1]


class Bridge:
    """The server. on_upload(path, filename, plate_index, start) stores the file on the printer and returns a
    message for OrcaSlicer, or raises Refused. key() returns the current key. start() binds on the caller's
    thread (OrcaSlicer asks for the network permission there) and serves on a thread of its own. page() and
    on_message(message) serve the page in OrcaSlicer's Device tab (pagehost.PageHost; self.pages.channel.push()
    sends to it); without them GET / is a 404. resolve_key(given) says whose key a request brought: ("master", None),
    ("printer", {"id", "name"}), ("invalid", None), or ("unavailable", None) while the bridge's own key can't be read;
    on_upload then also gets printer_id (None for the bridge's own key). Without it only key() is accepted."""

    def __init__(self, port, key, on_upload, work_dir, log=print, page=None, on_message=None, resolve_key=None):
        self.port, self.key, self.on_upload, self.work_dir, self.log = port, key, on_upload, work_dir, log
        self.resolve_key = resolve_key
        self.limiter = _Limiter()
        self.pages = pagehost.PageHost(page, on_message, key, self.limiter, log, CLOUD_CAMERA_CONNECT) if page is not None else None
        self.uploading = threading.Lock()
        self.server = None
        self.thread = None

    def whose_key(self, given):
        """resolve_key(given), or the same answer from key() alone."""
        if self.resolve_key is not None:
            return self.resolve_key(given)
        expected = (self.key() or "").encode()
        if not expected:
            return "unavailable", None
        return ("master" if hmac.compare_digest(given.encode(), expected) else "invalid"), None

    def start(self):
        for stale in glob.glob(os.path.join(glob.escape(self.work_dir), "bridge-*.part")):   # left by a crash
            try:
                if time.time() - os.path.getmtime(stale) > STALE_PART_S:   # not a bridge restarted mid-upload
                    os.remove(stale)
            except OSError:
                pass
        bridge = self

        class Handler(_Handler):
            owner = bridge
        self.server = _Server((HOST, self.port), Handler)   # a thread per connection, at most CONNECTIONS_MAX
        self.server.log = self.log
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, name="kobracontrol-bridge", daemon=True)
        self.thread.start()
        self.log("kobracontrol: upload bridge listening on %s:%d" % (HOST, self.port))
        return self

    def stop(self):
        server, self.server = self.server, None
        if server is None:
            return
        if self.pages is not None:
            self.pages.channel.close()   # a waiting poll answers now
        server.shutdown()
        server.server_close()
        self.log("kobracontrol: upload bridge stopped")


class _Handler(http.server.BaseHTTPRequestHandler):
    owner = None
    _printer = None   # {"id", "name"} of the saved printer whose own key the request brought; None: the bridge's key
    timeout = HEADER_TIMEOUT
    server_version = "KobraControlBridge"
    sys_version = ""

    def log_message(self, fmt, *args):   # the default logs every request line and address to stderr
        pass

    def setup(self):
        super().setup()
        # one deadline for the whole request line and headers: a client sending a byte every few seconds can't hold
        # the only slot; cancelled once the request is admitted
        self._deadline = threading.Timer(HEADER_DEADLINE, self._expire)
        self._deadline.daemon = True
        self._deadline.start()

    def _expire(self):
        try:
            self.connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def finish(self):
        self._deadline.cancel()
        super().finish()

    def _drain(self):
        """Read (and drop) up to DRAIN_MAX of a refused request's body, so the client reads the answer instead of a
        connection reset."""
        try:
            left = min(int(self.headers.get("Content-Length") or 0), DRAIN_MAX)
            while left > 0:
                data = self.rfile.read(min(left, CHUNK))
                if not data:
                    break
                left -= len(data)
        except (OSError, ValueError):
            pass

    def _answer(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def _refuse(self, status, message):
        if self.command == "POST" and not getattr(self, "_reading", False):
            self._drain()
        self._answer(status, {"error": message})

    def _admitted(self, served):
        """Host, path, rate and key checks for every request; answers the refusal itself. served: the path is one this
        bridge answers. A path it doesn't serve (OrcaSlicer's printer agents poll a preset's print host, for example
        Moonraker's GET /server/info, with printer agents off too) is a 404 before the budget and the key, and counts
        for nothing; so is a request without a key (401). Only a key that is present and wrong counts towards the
        lockout."""
        owner = self.owner
        if self.headers.get("Origin") or self.headers.get("Sec-Fetch-Site"):   # a browser; OrcaSlicer sends neither
            self._refuse(403, tr("requests from web pages are not accepted"))
            return False
        host = (self.headers.get("Host") or "").strip().lower()
        if host not in ("%s:%d" % (HOST, owner.port), "localhost:%d" % owner.port):
            self._refuse(403, tr("use http://127.0.0.1:%d as the OctoPrint host") % owner.port)
            return False
        if not served:
            self._refuse(404, tr("not found"))
            return False
        if owner.limiter.locked():
            self._refuse(429, tr("locked for a minute after several wrong API keys; check the key in the printer preset, then try again"))
            return False
        if not owner.limiter.allow():
            self._refuse(429, tr("too many requests; wait a minute"))
            return False
        given = self.headers.get("X-Api-Key") or ""
        if not given:
            self._refuse(401, tr("API key missing: copy it from Kobra Control > Settings > Upload bridge"))
            return False
        whose, self._printer = owner.whose_key(given)
        if whose == "unavailable":   # the plugin's own key can't be read right now: not the client's fault
            self._refuse(503, tr("the upload bridge's API key can't be read; try again, or make a new one in Kobra Control > Settings > Upload bridge"))
            return False
        if whose == "invalid":
            owner.limiter.wrong_key()
            self._refuse(403, tr("invalid API key: copy it from Kobra Control > Settings > Upload bridge"))
            return False
        self._deadline.cancel()
        self.connection.settimeout(SOCKET_TIMEOUT)
        return True

    def _page(self):
        """The Device tab's page and its messages: True when this request was one (pagehost answered it)."""
        pages = self.owner.pages
        if pages is None or not pages.handles(self.command, self.path):
            return False
        self._deadline.cancel()
        self.connection.settimeout(SOCKET_TIMEOUT)
        self._page_key()
        pages.handle(self, self.owner.port)
        return True

    def _page_key(self):
        """pagehost.py (shared, not edited here) knows the bridge's own key only: a page message with a saved printer's
        key goes on with that one. Any other request stays as it came, so pagehost refuses and counts it as always."""
        owner, given = self.owner, self.headers.get("X-Api-Key") or ""
        if owner.resolve_key is None or not given or self._path() == pagehost.PAGE_PATH or owner.limiter.locked():
            return
        expected = (owner.key() or "") if owner.resolve_key(given)[0] == "printer" else ""
        if expected:
            del self.headers["X-Api-Key"]
            self.headers["X-Api-Key"] = expected

    def _path(self):
        return self.path.split("?", 1)[0]

    def do_GET(self):
        if self._page() or not self._admitted(self._path() == "/api/version"):
            return
        self._answer(200, {**VERSION, "text": "OctoPrint 1.0.0 (Kobra Control bridge — %s)" % self._printer["name"]}
                     if self._printer else VERSION)   # OrcaSlicer checks that the text starts with "OctoPrint"

    def do_POST(self):
        if self._page() or not self._admitted(self._path() == "/api/files/local"):
            return
        try:
            with self.owner.uploading:
                self._answer(201, self._upload())
        except Refused as e:
            self.owner.log("kobracontrol: upload bridge refused an upload (%d): %s" % (e.status, e))
            self._refuse(e.status, str(e))
        except Exception as e:   # never leave OrcaSlicer without an answer; details to the log
            self.owner.log("kobracontrol: upload bridge failed: %r" % e)
            self._refuse(500, tr("upload failed: %s") % tr("see the OrcaSlicer log"))

    def _upload(self):
        owner = self.owner
        try:
            length = int(self.headers.get("Content-Length") or -1)
        except ValueError:
            length = -1
        if length < 0:
            raise Refused(411, tr("the upload needs a Content-Length"))
        if length > UPLOAD_MAX + 64 * 1024:
            raise Refused(413, tr("the upload is too large"))
        m = re.match(r'multipart/form-data;.*\bboundary="?([^";]{1,70})"?', self.headers.get("Content-Type") or "", re.I)
        if not m:
            raise Refused(415, tr("expected multipart/form-data"))
        fd, path = tempfile.mkstemp(prefix="bridge-", suffix=".part", dir=owner.work_dir)
        os.close(fd)   # reopened by path: os.fdopen would be an audited "open" without a path OrcaSlicer can show
        self._reading = True   # the body is being read: a refusal from here on can't drain what is left
        try:
            with open(path, "wb") as out:
                fields, filename = parse_upload(self.rfile, length, m.group(1).encode(), lambda: out)
            if not filename:
                raise Refused(400, tr("the upload has no file"))
            start = fields.get("print", "").strip().lower() == "true"
            plate = fields.get("plateindex", "").strip()
            plate = plate if re.fullmatch(r"[0-9]{1,3}", plate) else ""
            owner.log("kobracontrol: upload bridge received %r (%d bytes, print %s)" % (filename, os.path.getsize(path),
                                                                                      "asked" if start else "no"))
            routed = {} if owner.resolve_key is None else {"printer_id": self._printer["id"] if self._printer else None}
            result = owner.on_upload(path, os.path.basename(filename.replace("\\", "/")),
                                     int(plate) if plate else 1, start, **routed)
        finally:
            try:
                os.remove(path)
            except OSError as e:   # the file is on the printer: a leftover .part never fails it (start() sweeps it)
                owner.log("kobracontrol: upload bridge could not remove %s: %s" % (os.path.basename(path), e))
        return {"done": True, "files": {"local": {"name": result["name"], "origin": "local"}}, **result}
