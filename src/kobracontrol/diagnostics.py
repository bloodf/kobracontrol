"""Save diagnostics (Settings > Help): one plain-text report a tester can send without Python or log hunting. Free of
the `orca` module.

  report(facts, lan, lines)   the text: plugin and system, the printer and how it is reached, what the LAN search
                              found and why each address was not used, the last kobracontrol log lines
  mask(text)                  tokens, keys, passwords, e-mail and MAC addresses, serials and other long ids, UUIDs,
                              cloud printer ids, IPv4 and IPv6 addresses and the host names in links and host=/Host:
                              values replaced (by a stable [ip-N] / [host-N], so the report still tells them apart)
  lan_check(search, probe)    the read-only LAN search: SSDP, then GET /info at each sender (the same as Find printers)
  save(folder, text)          kobracontrol-diagnostics-<time>.txt in `folder`, written as a fresh file

The report is masked as a whole before it is written; nothing in it is sent anywhere."""

import json
import os
import platform
import re
import threading
import time
from collections import deque

LOG_LINES = 300                  # kept in memory by plugin.log, the newest LOG_IN_REPORT go into a report
LOG_IN_REPORT = 200
FOLDER = "diagnostics"           # under the plugin's storage folder (no sandbox-denied name: certs.py)

_JWT = re.compile(r"eyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_MAC = re.compile(r"\b[0-9A-Fa-f]{2}(?:[:-][0-9A-Fa-f]{2}){5}\b")
_IP = re.compile(r"\b(?:25[0-5]|2[0-4]\d|1?\d?\d)(?:\.(?:25[0-5]|2[0-4]\d|1?\d?\d)){3}\b")
_CLOUD_ID = re.compile(r"\bcloud:\d+")
_SECRET_KV = re.compile(r"(?i)\b(\w*(?:token|password|passwd|pwd|secret|key)\w*|sign|nonce|access_code|username|cn|did|usn)"
                        r"([\"']?\s*[:=]\s*)(\"(?:[^\"\\\n]|\\.)*\"|'(?:[^'\\\n]|\\.)*'|[^\s\"',;&}]+)")
# also api_key, access_token, appSecret, apiKey; a quoted value up to its closing quote (it may hold spaces)
_UUID = re.compile(r"\b[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}\b")
_URL_HOST = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://(?:\[hidden\]@)?)([a-z0-9-]+(?:\.[a-z0-9-]+)*)")
_HOST_KV = re.compile(r"(?i)\b(host(?:name)?[\"']?\s*[:=]\s*[\"']?)([a-z0-9-]+(?:\.[a-z0-9-]+)*)")
_IPV6 = re.compile(r"(?<![\w:])(?:(?:[0-9A-Fa-f]{1,4}:){7}[0-9A-Fa-f]{1,4}"
                   r"|(?:[0-9A-Fa-f]{1,4}:){0,6}[0-9A-Fa-f]{0,4}::(?:[0-9A-Fa-f]{1,4}:){0,6}[0-9A-Fa-f]{0,4})"
                   r"(?:%[\w.-]+)?(?![\w:])")   # full, or shortened with ::; a time (12:34:56) is neither
_BEARER = re.compile(r"(?i)\b((?:bearer|basic|digest)\s+)[^\s\"',;&}]+")
# A token inside an address: the LAN upload URL's ?s=, the camera stream's /live/<token>, a sign-in's code=/state=
_URL_SECRET = re.compile(r"([?&](?:s|code|state)=|/live/)[^\s\"',;&}/?#]+")
_LONG_ID = re.compile(r"\b(?=[A-Za-z0-9]*\d)(?=[A-Za-z0-9]*[A-Za-z])[A-Za-z0-9]{12,}\b")   # keys, serials, device ids
_VERSION_LABEL = re.compile(r"(?i)(firmware|version)\"?\s*[:=]?\s*\"?$")
_HOME = re.compile(r"(?i)([A-Z]:[\\/]Users[\\/])[^\\/\r\n\"']+|(/Users/|/home/)[^\\/\s]+")   # Windows names may hold spaces
_USERINFO = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^/\s\"']+@")   # http://name:password@host, to the last @


def hide_userinfo(text):
    """text with the name and password in each URL replaced (http://[hidden]@host); nothing else changes."""
    return _USERINFO.sub(lambda m: m.group(1) + "[hidden]@", str(text))


def mask(text):
    """text with every secret and identifier replaced. A dotted quad right after "firmware" or "version" (and a colon)
    is a version (2.6.9.6), not an address, and stays."""
    ips, hosts = {}, {}
    text = _JWT.sub("[token]", str(text))
    text = hide_userinfo(text)
    text = _EMAIL.sub("[email]", text)
    text = _MAC.sub("[mac]", text)
    text = _UUID.sub("[id]", text)
    text = _CLOUD_ID.sub("cloud:[id]", text)
    text = _SECRET_KV.sub(lambda m: m.group(1) + m.group(2) + _quoted(m.group(3), "[hidden]"), text)
    text = _BEARER.sub(lambda m: m.group(1) + "[hidden]", text)
    text = _URL_SECRET.sub(lambda m: m.group(1) + "[hidden]", text)

    def host(m):   # a name (a letter in it), not an IPv4 address, which keeps its own [ip-N] below
        name = m.group(2)
        if name.lower() == "localhost" or not re.search(r"[A-Za-z]", name) or _IPV6.fullmatch(name):
            return m.group(0)
        return m.group(1) + hosts.setdefault(name.lower(), "[host-%d]" % (len(hosts) + 1))
    text = _URL_HOST.sub(host, text)
    text = _HOST_KV.sub(host, text)
    text = _LONG_ID.sub("[id]", text)
    text = _HOME.sub(lambda m: (m.group(1) or m.group(2)) + "[user]", text)

    def ipv6(m):
        if m.group(0).count(":") < 2 or not re.search(r"[0-9A-Fa-f]", m.group(0)):
            return m.group(0)
        return ips.setdefault(m.group(0), "[ip-%d]" % (len(ips) + 1))
    text = _IPV6.sub(ipv6, text)

    def ip(m):
        if _VERSION_LABEL.search(text, max(0, m.start() - 40), m.start()):   # "Firmware:   2.6.9.6", "version 2.6.9.6": a version
            return m.group(0)
        return ips.setdefault(m.group(0), "[ip-%d]" % (len(ips) + 1))
    return _IP.sub(ip, text)


def _quoted(value, replacement):
    """replacement inside value's quotes, if it had any."""
    return value[0] + replacement + value[0] if value[:1] in "\"'" and len(value) > 1 else replacement


class LogTail:
    """The newest kobracontrol log lines, for the report (OrcaSlicer's own log is hard to find on some systems)."""

    def __init__(self, size=LOG_LINES):
        self._lines = deque(maxlen=size)

    def add(self, line):
        self._lines.append(time.strftime("%H:%M:%S ") + str(line))

    def lines(self, n=LOG_IN_REPORT):
        return list(self._lines)[-n:]


def lan_check(search, probe, extra=()):
    """[(address, result)] of a read-only LAN search: the SSDP senders and `extra` addresses (the preset's), each asked
    GET /info. result: "LAN mode, <model>" or why it is not usable (Anycubic Cloud mode, no LAN token, no answer)."""
    out, seen = [], set()
    try:
        found = [ip for ip, _ in search()]
    except OSError as e:
        return [("search", "the network search could not run (%s)" % e)]
    if not found:
        out.append(("search", "no Anycubic printer answered the network search (SSDP)"))
    for ip in list(extra) + found:
        if not ip or ip in seen:
            continue
        seen.add(ip)
        try:
            info = probe(ip)
            out.append((ip, "LAN mode on, %s" % (info.get("model") or info.get("name") or "Anycubic printer")))
        except Exception as e:   # KobraError (cloud mode, no token, refused) or anything the network raises
            out.append((ip, "%s%s" % ("[cloud mode] " if getattr(e, "code", None) == "cloud_mode" else "", e)))
    return out


RAW_KEPT, RAW_CHARS = 40, 2000   # the raw printer reports kept for a report (Settings > Diagnostics, off by default)
# what an unknown model's support needs: slots, Print Assist, its cloud print options
RAW_TYPES = ("multiColorBox/", "properties/", "info/", "printOptions/")


class RawReports:
    """The newest raw MQTT reports of the RAW_TYPES, only while `enabled`: RAW_KEPT of them, each cut to RAW_CHARS.
    They go into the report, which save() masks as a whole."""

    def __init__(self):
        self.enabled, self._items, self._lock = False, deque(maxlen=RAW_KEPT), threading.Lock()

    def note(self, suffix, payload):
        if not self.enabled or not str(suffix).startswith(RAW_TYPES):
            return
        try:
            text = json.dumps(payload, separators=(",", ":"), default=str)
        except (TypeError, ValueError):
            text = repr(payload)
        with self._lock:
            self._items.append("%s %s %s" % (time.strftime("%H:%M:%S"), suffix, text[:RAW_CHARS]))

    def lines(self):
        with self._lock:
            return list(self._items)

    def clear(self):
        with self._lock:
            self._items.clear()


def report(facts, lan, lines, raw=None):
    """The report text (unmasked: save() masks it). facts: [(label, value)]; lan: lan_check(); lines: log lines;
    raw: RawReports.lines() when that option is on."""
    head = [("Kobra Control diagnostics", time.strftime("%Y-%m-%d %H:%M:%S %z")),
            ("System", "%s %s (%s), Python %s" % (platform.system(), platform.release(), platform.machine(),
                                                   platform.python_version()))]
    width = max(len(k) for k, _ in head + list(facts)) + 2
    text = ["%-*s%s" % (width, k + ":", v) for k, v in head + list(facts)]
    text += ["", "LAN check (read only: SSDP search, then GET /info at each address):"]
    text += ["  %s: %s" % (ip, result) for ip, result in lan] or ["  (not run)"]
    text += ["", "Last kobracontrol log lines:"] + (["  " + line for line in lines] or ["  (none yet)"])
    if raw is not None:
        text += ["", "Raw printer reports (slots, Print Assist, info; newest last):"] + (
            ["  " + line for line in raw] or ["  (none yet: keep Kobra Control connected a minute, then save again)"])
    return "\n".join(text) + "\n"


def save(folder, text, now=None):
    """Write the masked text to a new file in folder (made if missing) -> its path."""
    os.makedirs(folder, exist_ok=True)
    stem = os.path.join(folder, "kobracontrol-diagnostics-%s" % time.strftime("%Y%m%d-%H%M%S", time.localtime(now)))
    for n in range(100):
        path = stem + ("-%d" % n if n else "") + ".txt"
        try:
            with open(path, "x", encoding="utf-8", newline="\n") as f:   # never over an earlier report
                f.write(mask(text))
            return path
        except FileExistsError:
            continue
    raise FileExistsError(stem)
