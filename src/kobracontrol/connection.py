"""One printer address: its MQTT session, its `kobra.State` and the loop that keeps both alive. Free of the
`orca` module. The printer agent and the Kobra Control tab share one Connection per address (service.py).

The loop runs on its own thread: load the saved client certificate, recover the MQTT credentials from the
printer (kept in memory only, never logged), connect, then ask for a read-only snapshot (info/query,
print/query, multiColorBox/getInfo) and keep polling info/query and multiColorBox/getInfo (and print/query during
a print), as Kobralink's pollLoop and KX-Bridge's poll tick do. Nothing else is ever sent on its own: every other command is the user's.
When the session drops it reconnects with a growing delay, recovering the credentials again each time.
"""

import ipaddress
import os
import random
import socket
import threading
import time
import urllib.parse

import certs
import diagnostics
import kobra
import mqtt
import profiles
import rinkhals
import settings
from i18n import lazy, tr

POLL_EVERY = 5.0                # s between read-only polls while connected
RETRY_FIRST, RETRY_MAX = 2.0, 60.0
STABLE_AFTER = 30.0             # s a session must stay up before the retry delay starts again from RETRY_FIRST
CONNECT_QUERIES = (("info", "query"), ("print", "query"), ("multiColorBox", "getInfo"))
LAN_RECHECK = 60.0              # s between looks at Anycubic's /info while on Rinkhals with LAN mode on
HELD_AFTER = 3                  # refused MQTT logins in a row on a one-client printer before retrying stops
HELD = lazy("The %s at %s takes one app at a time over the LAN, and another app holds it now (Anycubic Slicer Next, "
            "Home Assistant, Kobralink or another OrcaSlicer). Close that app, then press Try now. Kobra Control "
            "does not keep retrying on its own.")


class NoCertificate(kobra.KobraError):
    """No usable saved Anycubic Slicer client certificate: the page offers Find certificate."""
    no_certificate = True


def tls_from(cert_dir):
    """The default `tls` factory: an ssl.SSLContext from the certificate saved in cert_dir, or the
    one bundled with the plugin when none has been saved."""
    def load():
        if cert_dir:
            try:
                certs.load(cert_dir)
                return certs.context(*certs.paths(cert_dir))
            except certs.CertError:
                pass
        shipped = certs.bundled()
        if shipped:
            try:
                return certs.context(*shipped)
            except certs.CertError as e:   # the loop would show it as "unexpected answer from the printer"
                raise NoCertificate(tr("the bundled Anycubic Slicer certificate does not load (%s): run Find Anycubic "
                                    "certificate (needs Anycubic Slicer Next installed)") % e) from None
        raise NoCertificate(tr("no Anycubic Slicer certificate: run Find Anycubic certificate "
                            "(needs Anycubic Slicer Next installed)"))
    return load


def _explain(host, error, origin="", http=False):
    """The error to show. code "denied" (kobra: OrcaSlicer's audit refused the connection) says what to do; a
    refused /info (http) means something else answers at this address. origin: where the address came from."""
    if getattr(error, "code", None) == "denied" or isinstance(error, PermissionError):
        return tr("OrcaSlicer has not let kobracontrol reach %s yet. Allow kobracontrol to reach %s in the dialog "
                "OrcaSlicer just showed, then press Try now. If you answered No, Kobra Control does not ask again on "
                "its own: press Try now when you want the dialog again. If no dialog appeared, restart OrcaSlicer once so "
                "the saved address is granted when the plugin loads.") % (host, host)
    text = str(error)
    if http and refused(text):
        return tr("Something answers at %s, but it is not an Anycubic printer in LAN mode: port 18910 refused the connection. "
                "Check that %s is the printer itself (not a bridge such as Kobralink or Moonraker) and that LAN mode "
                "is on at the printer.%s") % (host, host, tr(" The address comes from %s.") % tr(origin) if origin else "")
    return text


def shown_error(conn):
    """conn.error for a place with no Try now button (the first-run offer of another printer, a Printers tab card):
    OrcaSlicer's refusal in one line, without _explain's instruction to press it."""
    if getattr(conn, "denied", False):
        return tr("OrcaSlicer has not let kobracontrol reach %s.") % conn.host
    return conn.error


def asleep(error):
    """True when the printer simply did not answer (off, asleep, out of reach): no route, no answer in time. Not a
    refused port (something else answers there), not OrcaSlicer's refusal."""
    return getattr(error, "code", None) == "unreachable" and not refused(str(error))


def refused(text):
    """True for a connection refused at once (errno 61 macOS, 111 Linux, 10061 Windows)."""
    text = text.lower()
    return "refused" in text or any("errno %d]" % n in text for n in (61, 111, 10061))


class Connection:
    def __init__(self, host, tls, log=print, http_port=18910, mqtt_port=9883, fetch=kobra.fetch_credentials,
                 model="", pins=None, refused=None):
        self.host, self.tls, self.log, self.fetch, self.pins = host, tls, log, fetch, pins
        # Addresses refused in OrcaSlicer's permission dialog this session (plugin._refused), or None: such an address
        # is not tried at all, since every refused attempt off OrcaSlicer's UI thread queues another dialog. A Yes on
        # the UI thread (Retry, Allow, Save) takes the address out, and Retry then tries it again.
        self.refused = refused
        self.server_cert = None   # {"fingerprint", "changed_from"} of the printer's TLS certificate, None without TLS
        self.http_port, self.mqtt_port = http_port, mqtt_port
        self.state = kobra.State(model)
        self.printer = None
        self.error, self.no_certificate = "", False
        self.failures = 0                   # failed attempts so far: lets a waiter return at the next failure
        # The printer is off, asleep or out of reach for now (or the network blipped): a state the page shows calmly,
        # not an error; the loop keeps trying quietly. False for anything the user has to act on.
        self.offline = False
        self.last_seen = 0.0                # time.time() the printer last answered, 0 = never in this session
        self.http_failed = False            # the last attempt failed at the HTTP step (/info, /ctrl), before MQTT
        self.denied = False                 # the last attempt was refused by OrcaSlicer's permission audit
        self.next_try = 0.0                 # time.time() of the next automatic attempt while waiting, else 0
        self.origin = ""                    # where the address came from, for the error text (service sets it)
        # A remembered printer's certificate fingerprint (service sets it): a session that presents another one is
        # closed at once and `mismatch` holds what it presented; "" = nothing to compare with (first contact).
        self.expect_fp, self.mismatch = "", ""
        # The printer's /info identity when known (service sets it): the certificate pin is kept per printer, so it
        # follows the printer to a new address and a known identity at a new address must show the same certificate.
        self.identity = ""
        self._fresh = False                 # retry(): start the delay again from RETRY_FIRST
        # A one-client printer (profiles.py single_client) refused HELD_AFTER logins in a row: another app holds it,
        # so the loop waits for the user's Retry instead of retrying on a timer.
        self.held, self._refusals = False, 0
        self.firmware_name = ""
        # "rinkhals" once the printer answered through Rinkhals' Moonraker instead of Anycubic's LAN mode (_to_rinkhals)
        self.transport = ""
        self._lan_checked = 0.0             # time.monotonic() of the last such look (_lan_back)
        self._listeners = []
        self._lock = threading.Lock()
        self._drops = 0   # sessions dropped (_dropped, the reader thread): _open sees one in its last moment
        self._wake = threading.Event()      # ends the poll wait: a drop, a retry or stop
        self._retry = threading.Event()     # ends a backoff wait: only a retry (the user's) or stop
        self._opened_at = None
        self.start_lock = threading.Lock()  # "check idle + print/start" runs for one job at a time
        self._stop = threading.Event()
        self._connected = threading.Event()
        self._thread = None

    # -- lifecycle -------------------------------------------------------------------------------------
    def start(self):
        """Start the loop thread, or start it again if it ever ended (it should not: see _loop)."""
        with self._lock:
            if (self._thread is None or not self._thread.is_alive()) and not self._stop.is_set():
                self._thread = threading.Thread(target=self._loop, name="kobracontrol-link", daemon=True)
                self._thread.start()
        return self

    def stop(self):
        self._stop.set()
        self._wake.set()
        self._retry.set()
        printer = self.printer
        if printer:
            printer.close()
        thread = self._thread
        if thread and thread is not threading.current_thread():
            thread.join(3)

    def retry(self):
        """Try again now (the user pressed Retry or Save, or a certificate was just saved); the retry delay
        starts again from RETRY_FIRST."""
        self.start()
        if not self.connected:   # while connected a set flag would skip the backoff after the next drop
            self.transport = ""  # the next attempt asks Anycubic's LAN mode first again
            self._fresh = True
            self._retry.set()
        self._wake.set()

    def wait_connected(self, timeout):
        return self._connected.wait(timeout)

    def wait_attempt(self, timeout, failures=None):
        """Wait until connected or an attempt fails after `failures` (the count read before a retry(); default
        now), at most timeout; returns `connected`."""
        failures = self.failures if failures is None else failures
        return bool(wait_until(lambda: self.connected or self.failures != failures, timeout) and self.connected)

    @property
    def connected(self):
        printer = self.printer
        return bool(printer and printer.connected and self.state.connected)

    def add_listener(self, fn):
        with self._lock:
            if fn not in self._listeners:
                self._listeners.append(fn)

    def remove_listener(self, fn):
        with self._lock:
            if fn in self._listeners:
                self._listeners.remove(fn)

    @property
    def listeners(self):
        with self._lock:
            return list(self._listeners)

    def _notify(self):
        for fn in self.listeners:
            try:
                fn(self)
            except Exception as e:   # one consumer must not starve the other
                self.log("kobracontrol: status listener failed: %r" % e)

    # -- loop --------------------------------------------------------------------------------------
    def _loop(self):
        delay = [RETRY_FIRST]
        while not self._stop.is_set():
            try:
                self._step(delay)
            except Exception as e:   # never let the loop die: pause and stop must stay reachable
                self.log("kobracontrol: %s: connection loop error %s: %s" % (self.host, type(e).__name__, e))
                self._backoff(delay)
        printer = self.printer
        if printer:   # stop() read no printer yet while _open was finishing (its join gave up): not left open
            printer.close()

    def _backoff(self, delay):
        """Wait delay[0], less up to a fifth at random so printers and windows that failed together do not retry
        together (cut short only by retry() or stop()), then double it up to RETRY_MAX."""
        wait = delay[0] * (0.8 + 0.2 * random.random())
        self.next_try = 0.0 if self.held else time.time() + wait
        self._retry.wait(None if self.held else wait)
        self._retry.clear()
        self.next_try = 0.0
        if self._fresh:
            self._fresh, delay[0] = False, RETRY_FIRST
            self.held, self._refusals = False, 0
        else:
            delay[0] = min(delay[0] * 2, RETRY_MAX)

    def _step(self, delay):
        """One turn: reconnect with backoff when not connected, else wait and poll."""
        if not self.connected:
            if self._opened_at is not None:   # a session just ended: never reconnect at once
                stable = time.monotonic() - self._opened_at >= STABLE_AFTER
                self._opened_at = None
                if stable:
                    delay[0] = RETRY_FIRST
                self._backoff(delay)
                if self._stop.is_set():
                    return
            if not self._open():
                self._backoff(delay)
            return
        self._wake.wait(POLL_EVERY)
        self._wake.clear()
        if not self._stop.is_set() and self.connected:
            self._poll()

    def _open(self):
        old, self.printer, printer = self.printer, None, None
        if old:
            old.close()
        self.http_failed, self.denied = False, False
        try:
            if self.refused is not None and self.host in self.refused:
                raise PermissionError("refused in OrcaSlicer's permission dialog this session")
            if self.transport:
                printer = self._rinkhals_printer()
            else:
                ssl_context = self.tls()
                self.http_failed = True
                creds = self.fetch(self.host, port=self.http_port)
                self.http_failed = False
                profile = profiles.get(creds.mode_id)
                self.state.set_model(creds.mode_id, profile["name"] if profile else creds.model)
                printer = kobra.Printer(creds, ssl_context=ssl_context, mqtt_port=self.mqtt_port, http_port=self.http_port,
                                        on_report=self._report, on_disconnect=self._dropped)
            if self._stop.is_set():   # stop() came while the LAN or Moonraker step waited (its join gave up): no session
                return False
            printer.connect()
        except kobra.KobraError as e:
            if printer:
                printer.close()
            if self._to_rinkhals(e):
                return self._open()
            if self._one_client_refused(e):
                return False
            self.transport = ""   # Moonraker did not answer either: the next attempt asks the LAN first again
            self.denied = getattr(e, "code", None) == "denied"
            self.held = self.held or self.denied   # OrcaSlicer's refusal: only the user's Retry tries again (_backoff)
            self._fail(_explain(self.host, e, self.origin, self.http_failed), getattr(e, "no_certificate", False),
                       offline=asleep(e))
            return False
        except OSError as e:   # e.g. the plugin sandbox refusing a socket before kobra wraps it
            if printer:
                printer.close()
            if self._to_rinkhals(e):
                return self._open()
            self.transport = ""
            self.denied = isinstance(e, PermissionError)
            self.held = self.held or self.denied
            self._fail(_explain(self.host, e, self.origin, self.http_failed), False, offline=asleep(e))
            return False
        except Exception as e:   # anything else a hostile or broken answer can raise (RecursionError, ...)
            if printer:
                printer.close()
            self._fail(tr("unexpected answer from the printer (%s: %s)") % (type(e).__name__, e), False)
            return False
        if self._stop.is_set():
            printer.close()
            return False
        if self.expect_fp and printer.tls_fingerprint != self.expect_fp:
            printer.close()
            self.mismatch = printer.tls_fingerprint or "none"
            self._stop.set()   # never retried: the service offers this printer as a choice instead
            self._fail(tr("A different Anycubic printer answered at %s: its certificate is not the one of the printer Kobra Control "
                       "knows. It was not used.") % self.host, False)
            return False
        try:
            self._note_certificate(printer.tls_fingerprint)
            self.printer = printer
            self._poll(initial=True)   # the first snapshot, before anyone sees the printer as connected
        except BaseException:   # whatever it was, the open session is not left behind (a one-client printer stays free)
            self.printer = None
            printer.close()
            raise
        drops = self._drops
        if not printer.connected:
            if self._one_client_refused(None):
                return False
            self._fail(tr("the printer closed the session right after it opened; another app connected to the printer may "
                       "be the cause"), False)
            return False
        self.state.connected = True
        if self._drops != drops or not printer.connected:   # dropped on the reader thread meanwhile: _dropped said so
            self.state.connected = False
            return False
        self._refusals = 0
        self._opened_at = time.monotonic()
        self.error, self.no_certificate, self.denied, self.offline = "", False, False, False
        self.last_seen = time.time()
        self._connected.set()
        self.log("kobracontrol: connected to %s" % self.host)
        self._notify()
        return True

    rinkhals_port = rinkhals.PORT

    def _to_rinkhals(self, error):
        """True when the LAN step failed (refused, cloud mode, no answer) and Rinkhals' Moonraker answers at the address:
        the loop uses it from now on. Never for a printer whose certificate is pinned (expect_fp) or remembered from an
        earlier LAN session (pins): that one is known by its LAN session, Moonraker has nothing to compare, and its LAN
        error is the one to show. Never after stop() either (its join gives up while the LAN step still waits): no pin
        read, no probe and no new attempt once the connection is stopped."""
        if self._stop.is_set() or self.transport or not self.http_failed or self.expect_fp \
                or isinstance(error, PermissionError) or getattr(error, "code", None) == "denied" or self._pinned() \
                or rinkhals.probe(self.host, self.rinkhals_port) is None or self._stop.is_set():
            return False
        self.transport, self.http_failed, self._lan_checked = "rinkhals", False, time.monotonic()
        self.log("kobracontrol: %s: Anycubic's LAN mode does not answer; using Rinkhals' Moonraker on port %d"
                 % (self.host, self.rinkhals_port))
        return True

    def _pin_key(self):
        return "id:" + self.identity if self.identity else self.host

    def _pinned(self):
        return bool(self.pins and self.pins.get(self._pin_key()))

    def _lan_back(self):
        """On Rinkhals with LAN mode on, Anycubic's /info is asked every LAN_RECHECK s: True once it answers in LAN
        mode (with its token), so the loop goes back to the LAN session."""
        if self.transport != "rinkhals" or not getattr(self.printer, "lan_mode", False) \
                or time.monotonic() - self._lan_checked < LAN_RECHECK:
            return False
        self._lan_checked = time.monotonic()
        try:
            info = kobra._http_json(self.host, self.http_port, "/info", rinkhals.PROBE_TIMEOUT, "/info")
            kobra.check_lan_mode(self.host, info)
        except kobra.KobraError:
            return False
        token = info.get("token") if isinstance(info, dict) else None
        return isinstance(token, str) and len(token) >= 32

    def _rinkhals_printer(self):
        mode_id = rinkhals.model_code(self.host, self.http_port)
        profile = profiles.get(mode_id)
        # an unknown model stays read-only (service.read_only): nothing to clamp its temperatures to
        self.state.set_model(mode_id or "rinkhals", profile["name"] if profile else "Rinkhals")
        return rinkhals.MoonrakerPrinter(self.host, self.rinkhals_port, on_report=self._report, on_disconnect=self._dropped)

    def _one_client_refused(self, error):
        """A one-client printer refused the MQTT login (after /ctrl answered): count it, and after HELD_AFTER in a
        row say that another app holds the printer and stop retrying on a timer. True when the failure was reported."""
        profile = profiles.get(self.state.view().get("mode_id"))
        if error is not None and getattr(error, "code", None) not in (4, 5, mqtt.CLOSED):   # a timeout, TLS, ...: not
            self._refusals = 0   # another app; the count starts again and the timed retries go on (KBR-009)
            return False
        if self.http_failed or self.transport or not (profile and profile["single_client"]):
            return False
        self._refusals += 1
        if self._refusals < HELD_AFTER:
            return False
        self.held = True
        self._fail(tr(HELD) % (profile["name"], self.host), False)
        return True

    def _note_certificate(self, fingerprint):
        """Remember the printer's TLS certificate; a different one than last time is logged and shown, never
        refused (the printer's certificate is self-signed and cannot be verified). The warning stays for this
        session's reconnects until yet another certificate appears."""
        if not fingerprint:
            self.server_cert = None
            return
        previous = None
        if self.pins:
            try:
                previous = self.pins.check(self._pin_key(), fingerprint)
            except OSError as e:
                self.log("kobracontrol: %s: the printer's certificate could not be remembered (%s)" % (self.host, e))
        if previous is None and self.server_cert and self.server_cert["fingerprint"] == fingerprint:
            previous = self.server_cert["changed_from"] or None
        self.server_cert = {"fingerprint": fingerprint, "changed_from": previous or ""}
        if previous:
            self.log("kobracontrol: %s: the printer's TLS certificate changed since the last connection (was %s, now "
                     "%s). If the printer was not reset or updated, another device may be answering in its place."
                     % (self.host, previous, fingerprint))

    def _poll(self, initial=False):
        printer = self.printer
        if not printer:
            return
        queries = CONNECT_QUERIES if initial else CONNECT_QUERIES[:1]
        for type_, action in queries:
            printer.request(type_, action, timeout=5)
        if initial:
            return
        if self.state.view()["state"] in ("printing", "paused"):
            printer.query_print()
        # The ACE and the spool holder, every poll as both references ask: an answer to the first getInfo alone
        # left a Kobra X on firmware 1.1.5.1 with no slots although its ACE held 4 spools. Not waited for:
        # multiColorBox/report updates the state whenever it comes.
        printer.send("multiColorBox", "getInfo")
        if self._lan_back():
            self.log("kobracontrol: %s: Anycubic's LAN mode answers again; leaving Rinkhals' Moonraker" % self.host)
            self.transport, self._opened_at = "", None   # reconnect at once, over the LAN
            self.state.connected = False
            self._connected.clear()
            printer.close()
            self._wake.set()

    def _fail(self, error, no_certificate, offline=False):
        changed = error != self.error
        self.error, self.no_certificate, self.offline = error, no_certificate, offline
        self.failures += 1
        self.state.connected = False
        self._connected.clear()
        if changed:
            self.log("kobracontrol: %s: %s" % (self.host, error))
        self._notify()

    def _report(self, suffix, payload):
        if self.raw_reports is not None:
            self.raw_reports.note(suffix, payload)
        self.state.apply(suffix, payload)
        self.last_seen = time.time()
        self._notify()

    def _dropped(self, reason):
        self._drops += 1
        self.state.connected = False
        self._connected.clear()
        opened = self._opened_at
        short = opened is not None and time.monotonic() - opened < STABLE_AFTER
        if short:
            error = tr("the printer closed the session soon after it opened (%s); another app connected to the printer may "
                     "be the cause. Retrying with a growing delay") % (reason or tr("closed"))
        else:
            error = tr("connection to the printer lost (%s); reconnecting") % (reason or tr("closed"))
        self.error, self.offline = error, not short   # a drop after a stable session: switched off, or a blip
        self.log("kobracontrol: %s: %s" % (self.host, error))
        self._notify()
        self._wake.set()

    raw_reports = None   # diagnostics.RawReports, set by the service: raw reports for Save diagnostics when on
    holders = None   # holder.Holders, set by the service: the spool holder material kept for a printer with no box

    def view(self):
        view = self.state.view()
        creds = getattr(self.printer, "creds", None)
        held = self.holders.get(creds.device_id) if self.holders is not None and creds is not None else None
        view = {**view, "holder": held} if held else view
        if self.transport:
            view = {**view, "transport": self.transport, "lan_mode": bool(getattr(self.printer, "lan_mode", False))}
        return view

    def __repr__(self):
        return "Connection(%r, connected=%r)" % (self.host, self.connected)


def wait_until(predicate, timeout, step=0.05):
    """Poll predicate() until it is true or timeout passes; returns its last value."""
    deadline = time.monotonic() + timeout
    while True:
        value = predicate()
        if value or time.monotonic() >= deadline:
            return value
        time.sleep(step)


STREAM_SCHEMES = ("http", "https", "rtsp")
CAMERA_URL_MAX = 1024
RESOLVE_TIMEOUT = 2.0          # s a name lookup may take; a hang is "not the printer", never an open stream
_RESOLVE_TTL, _RESOLVE_FAIL_TTL = 60.0, 15.0
_resolve_cache = {}            # hostname -> (expires, frozenset of ipaddress or None)
_resolve_lock = threading.Lock()
_resolving = {}                # hostname -> the lookup thread running for it


class _Pending:
    """resolve_host(timeout=0) before the first answer: not known yet. Falsy, and never equal to a real answer
    (an empty frozenset is one shared object in CPython, so it can't be the marker)."""
    __slots__ = ()

    def __bool__(self):
        return False

    def __iter__(self):
        return iter(())


PENDING = _Pending()


def clean_camera_url(value):
    """A stream the user typed (http, https or rtsp), "" when blank, None when it is not a stream URL.
    The printer's own announcement is not cleaned here: camera_url_for checks that one against the printer."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return ""
    if len(text) > CAMERA_URL_MAX or any(ord(c) <= 32 or ord(c) == 127 or c in "\\\"'<>`" for c in text):
        return None
    try:
        parts = urllib.parse.urlsplit(text)
        host, _ = parts.hostname, parts.port   # an out-of-range or non-numeric port raises here
    except ValueError:
        return None
    if parts.scheme.lower() not in STREAM_SCHEMES or not host:
        return None
    return text


def public_url(text):
    """text with the user name and password of each URL in it hidden, for the page and the log (ffmpeg keeps them)."""
    return diagnostics.hide_userinfo(text or "")


def _literal_ip(host):
    try:
        return ipaddress.ip_address(str(host or "").strip("[]"))
    except ValueError:
        return None


def _plain_ip(ip):
    """IPv4, or the IPv4 inside an IPv4-mapped IPv6 address, so those two spellings compare equal."""
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        return ip.ipv4_mapped
    return ip


def _same_ip(a, b):
    return _plain_ip(a) == _plain_ip(b)


def _lookup(key, getaddrinfo):
    """Thread body: look key up and remember the answer (None when the lookup fails). getaddrinfo has no timeout of
    its own and the process-wide socket timeout must not change, so callers wait on this thread instead."""
    found = None
    try:
        infos = getaddrinfo(key, None, type=socket.SOCK_STREAM)
        found = frozenset(ip for ip in (_literal_ip(i[4][0]) for i in infos if len(i) > 4 and i[4]) if ip is not None)
    except Exception:   # any failure is "not the printer"; the name is looked up again after _RESOLVE_FAIL_TTL
        found = None
    finally:
        with _resolve_lock:
            _resolve_cache[key] = (time.monotonic() + (_RESOLVE_FAIL_TTL if found is None else _RESOLVE_TTL), found)
            _resolving.pop(key, None)


def resolve_host(host, timeout=RESOLVE_TIMEOUT, getaddrinfo=socket.getaddrinfo):
    """IPs for host, or None when the lookup fails, runs out of time or is not answered yet. A literal IP is itself,
    with no lookup. Answers are cached (the camera asks every tenth of a second) and one lookup per name runs at a
    time. timeout=0 never waits (OrcaSlicer's UI thread): it gets the last answer, even an expired one, while the
    name is looked up again, and PENDING before the first answer."""
    key = str(host or "").strip().lower().rstrip(".")
    ip = _literal_ip(key)
    if ip is not None:
        return frozenset((ip,))
    if not key:
        return None
    with _resolve_lock:
        hit = _resolve_cache.get(key)
        if hit and hit[0] > time.monotonic():
            return hit[1]
        thread = _resolving.get(key)
        if thread is None:
            thread = threading.Thread(target=_lookup, args=(key, getaddrinfo), name="kobracontrol-camera-dns", daemon=True)
            try:
                thread.start()
            except RuntimeError:   # no thread to be had: not the printer, asked again on a later call
                return None
            _resolving[key] = thread
    if timeout <= 0:
        return hit[1] if hit else PENDING
    thread.join(timeout)
    with _resolve_lock:
        fresh = _resolve_cache.get(key)
        if fresh and fresh[0] > time.monotonic():
            return fresh[1]
        _resolve_cache[key] = (time.monotonic() + _RESOLVE_FAIL_TTL, None)   # waited the whole time: a failure for a while
    return None


def same_printer_host(stream_host, printer_host, resolve=None):
    """True when the stream is on the printer: the same host spelling (ignoring case), the same literal IP
    in another spelling, or a literal IP the printer's hostname resolves to. A name the printer announced is
    never looked up: that name is the printer's choice, and opening it would follow wherever it points.
    PENDING (falsy) while the printer's name is not answered yet."""
    stream = (stream_host or "").strip().lower().rstrip(".")
    printer = str(printer_host or "").strip().lower().rstrip(".")
    if not stream or not printer:
        return False
    if stream == printer:
        return True
    sip, pip = _literal_ip(stream), _literal_ip(printer)
    if sip is not None and pip is not None:
        return _same_ip(sip, pip)
    if sip is None or pip is not None:
        return False
    plain = _plain_ip(sip)
    if plain.is_loopback or plain.is_unspecified or plain.is_multicast:   # never this computer's own services
        return False
    lookup = resolve or resolve_host
    try:
        found = lookup(printer)
    except Exception:
        return False
    if found is PENDING:
        return PENDING
    if not found:
        return False
    for item in found:
        ip = item if isinstance(item, (ipaddress.IPv4Address, ipaddress.IPv6Address)) else _literal_ip(item)
        if ip is not None and _same_ip(sip, ip):
            return True
    return False


def mjpeg_shape(url):
    """True when the URL names an MJPEG stream (mjpg-streamer's action=stream, a .mjpeg or .mjpg path), whatever its
    scheme or login: pictures, never H.264 to copy."""
    text = (url or "").strip().lower()
    try:
        return "action=stream" in text or urllib.parse.urlsplit(text).path.endswith((".mjpeg", ".mjpg"))
    except ValueError:
        return False


def _has_login(text):
    try:
        return "@" in urllib.parse.urlsplit(text).netloc
    except ValueError:   # "http://[hidden]@host" (public_url) among them
        return True


def is_mjpeg_url(url):
    """True for an MJPEG stream camera.MjpegRelay reads itself: plain HTTP, no user name or password.
    ui/src/core/stream.ts matches this."""
    text = (url or "").strip().lower()
    return text.startswith("http://") and mjpeg_shape(text) and not _has_login(text)


def stream_needs_ffmpeg(url):
    """True when only ffmpeg can open this stream: RTSP, HTTPS, or a user name and password (the plugin's own readers
    send none). "" does not: with no URL, Relay says there is no stream, and ffmpeg is not required for that.
    ui/src/core/stream.ts matches this."""
    text = (url or "").strip().lower()
    return bool(text) and (text.startswith(("rtsp://", "https://")) or _has_login(text))


def relay_candidate(url):
    """Relay reads HTTP FLV, and "" (it then reports no stream). MJPEG has its own reader, the rest goes to ffmpeg."""
    return not stream_needs_ffmpeg(url) and not is_mjpeg_url(url)


def camera_override(target, host):
    """The stream URL the user set for this printer (Settings > Camera), or "". The printer in use keeps the
    one on the target; another saved printer keeps the one stored with it."""
    if target is None:
        return ""
    own = getattr(target, "camera_url", "") or ""
    if not host or getattr(target, "host", None) == host:
        return own
    key = settings.host_key(host)
    for printer in getattr(target, "saved", ()) or ():
        if printer.get("host") and settings.host_key(printer["host"]) == key:
            return printer.get("camera_url") or ""
    return ""


def camera_url_for(view, host, log=None, logged=None, override="", resolve=None):
    """The stream to open, or "". A user-set override (Settings > Camera: Rinkhals mjpg-streamer, go2rtc, a
    proxy) is used as given, because the user chose that host. Anything else is the printer's own URL, and
    only when that URL's host is the printer. The printer's URL goes to ffmpeg (or to OrcaSlicer's viewer),
    so a stream the printer announces elsewhere is never opened. The override plays whatever the printer's state
    or transport: it is a camera the printer does not serve (KBR-014)."""
    custom = clean_camera_url(override) if isinstance(override, str) else ""
    if custom:
        return custom
    if not view or not view.get("connected"):
        return ""
    url = view.get("camera_url") or ""
    try:
        parts = urllib.parse.urlsplit(url)
        same = (bool(url) and parts.scheme.lower() in STREAM_SCHEMES   # never file:// or smb:// on the printer's name
                and same_printer_host(parts.hostname, host, resolve))
    except ValueError:
        same = False
    if same is PENDING:   # the printer's name is not answered yet: not opened now, and not a refusal
        return ""
    if url and not same:
        if log and (logged is None or url not in logged):   # `logged`: the caller's set, one line per URL
            if logged is not None:
                logged.add(url)
            log("kobracontrol: camera stream %s is not on the printer (%s); not opened" % (url, host))
        return ""
    return url


DENIED_PATH = lazy("OrcaSlicer did not let kobracontrol read %s. Allow it in OrcaSlicer's permission dialog (Plugins > "
               "Permissions), then press Find certificate again.")


def find_and_save_certificate(cert_dir, path=None):
    """Find the Anycubic Slicer client certificate (in `path`, else the default install folders, which the plugin
    holds tree grants for) and save it in cert_dir. Key matching writes its candidates under cert_dir (the plugin
    storage folder), never through tempfile, which OrcaSlicer denies off the main thread."""
    if not cert_dir:
        raise certs.CertError(tr("no storage folder to keep the certificate in"))
    if path:
        real = os.path.realpath(str(path))
        if not os.path.exists(real):
            raise ValueError(tr("%s does not exist") % path)
        try:   # a read OrcaSlicer denies off the main thread must say so, not "nothing found"
            if os.path.isdir(real):
                os.listdir(real)
            else:
                open(real, "rb").close()
        except PermissionError:
            raise certs.CertError(tr(DENIED_PATH) % path) from None
        where = [real]
    else:
        where = certs.default_locations()
    os.makedirs(cert_dir, 0o700, exist_ok=True)
    found = certs.find(where, workdir=cert_dir)
    certs.save(cert_dir, found.cert_pem, found.key_pem)
    return found
