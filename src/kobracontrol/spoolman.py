"""Spoolman integration, one spool per ACE / print-head slot (`ace` `global_index`). Free of the `orca` module.

Transport: Spoolman's REST API at the configured URL (the Kobra X has no Moonraker to proxy it).

Binding slot -> spool: the spool's `location` is "<printer name> S<n>" (n = global_index + 1), so the binding
lives in Spoolman and every client sees it.
"""

import base64
import http.client
import json
import re
import socket
import urllib.error
import urllib.parse
import urllib.request

from filmatch import DELTA_E_NEAR, colour_distance, delta_e, norm_colour  # noqa: F401  (shared with Spooler and U1 Control)
from filmatch import material_base as material_family  # noqa: F401
from i18n import lazy, tr

MAX_SLOTS = 32                  # slot numbers above this in a location are not ours
MODEL_NAME = "Anycubic Kobra X"  # the printer model: the name Spooler links with when it doesn't know a renamed one
LOCATION_MAX = 64
MAX_BODY = 8 * 1024 * 1024      # a Spoolman answer larger than this is refused
PRESET_FIELD = "orca_filament_preset"   # extra field (spool, else filament): an OrcaSlicer filament preset's name
TAG_FIELD_NAME = "Kobra Control tag"     # the name a spool tag field gets when Kobra Control registers it
TAG_MAX = 64


class SpoolmanError(RuntimeError):
    """kind: "unreachable", "not_found", "rejected", "answer" or "setup"; user_reason() turns it into page text.
    maybe_applied: a write that failed this way may still have been applied (a timeout or dropped connection after
    sending, a server error), as Spooler's rfid.maybe_applied; a refusal (4xx), a refused connection or an unknown host
    means it certainly wasn't."""

    def __init__(self, text, kind="setup", maybe_applied=False):
        super().__init__(text)
        self.kind = kind
        self.maybe_applied = maybe_applied


REASONS = {
    "unreachable": lazy("Spoolman did not answer"),
    "not_found": lazy("Spoolman no longer has that spool"),
    "rejected": lazy("Spoolman refused the change"),
    "answer": lazy("Spoolman's answer could not be read"),
    "setup": lazy("Spoolman is not set up in Kobra Control"),
    "field_type": lazy("the tag field in Spoolman is not a Text field: pick another key or change it in Spoolman"),
}


def user_reason(error):
    """A short sentence for the page about why a Spoolman call failed: never the address, status code or raw error
    (those go to the log)."""
    kind = getattr(error, "kind", "unreachable" if isinstance(error, OSError) else "answer")
    return tr(REASONS.get(kind, REASONS["answer"]))


def clean_url(url, strict=True):
    """One spelling of a Spoolman address: "box:7912" -> "http://box:7912", scheme and host lower-cased, no
    trailing slash; a user name and password (http://user:pass@box) stay as typed. Only http and https with a host
    are accepted; "" stays "". Anything else raises SpoolmanError (strict) or returns None."""
    text = str(url or "").strip().rstrip("/")
    if not text:
        return ""
    # "file:x", "javascript:x" keep their scheme and fail below; "box:7912" and "[fd00::5]:7912" are a host and port
    if "://" not in text and (":" not in text or text.startswith("[") or re.match(r"[^:/]+:\d+(/|$)", text)):
        text = "http://" + text
    try:
        if re.search(r"[\x00-\x20\x7f]", text):   # urlsplit drops tabs and line breaks silently
            raise ValueError(text)
        parts = urllib.parse.urlsplit(text)
        host, port = parts.hostname, parts.port   # an out-of-range or non-numeric port raises here
    except ValueError:
        host, port = None, None
    if not host or parts.scheme.lower() not in ("http", "https"):
        if strict:
            raise SpoolmanError(tr("the Spoolman address must be an http:// or https:// URL with a host"))
        return None
    netloc = ("[%s]" % host if ":" in host else host) + (":%d" % port if port else "")
    if parts.username or parts.password:   # an empty "@" is dropped
        netloc = parts.netloc.rpartition("@")[0] + "@" + netloc
    return "%s://%s%s" % (parts.scheme.lower(), netloc, parts.path.rstrip("/"))


def split_auth(url: str) -> tuple[str, dict]:
    """(address without user name and password, {"Authorization": ...} for them or {}): urllib can't
    open an address that holds them, so they go as HTTP basic auth."""
    parts = urllib.parse.urlsplit(url)
    if parts.username is None:
        return url, {}
    pair = f"{urllib.parse.unquote(parts.username)}:{urllib.parse.unquote(parts.password or '')}"
    netloc = parts.netloc.rpartition("@")[2]
    return (urllib.parse.urlunsplit(parts._replace(netloc=netloc)),
            {"Authorization": "Basic " + base64.b64encode(pair.encode("utf-8")).decode("ascii")})


class _SameHost(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only to the same scheme, host and port, with no user name or password in it: Spoolman has no
    reason to send us elsewhere, and the Authorization header goes along (never to http:// after https://)."""

    PORTS = {"http": 80, "https": 443}

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old, new = urllib.parse.urlsplit(req.full_url), urllib.parse.urlsplit(newurl)
        try:
            same = (new.scheme.lower() == old.scheme.lower() in self.PORTS and new.username is None
                    and (new.hostname or "") == (old.hostname or "")
                    and (new.port or self.PORTS[new.scheme.lower()]) == (old.port or self.PORTS[old.scheme.lower()]))
        except ValueError:   # a bad port
            same = False
        if not same:
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _opener():
    """HTTP and HTTPS only (no file:, ftp:, data:), never via a proxy (LAN only), same-host redirects only."""
    opener = urllib.request.OpenerDirector()
    for handler in (urllib.request.ProxyHandler({}), urllib.request.HTTPHandler(), urllib.request.HTTPSHandler(),
                    _SameHost(), urllib.request.HTTPDefaultErrorHandler(), urllib.request.HTTPErrorProcessor()):
        opener.add_handler(handler)
    return opener


class Spoolman:
    def __init__(self, url="", timeout=5.0, opener=None):
        self.url, self.auth = split_auth(clean_url(url))
        self.timeout = timeout
        self._open = (opener or _opener()).open

    def connect(self):
        if not self.url:
            raise SpoolmanError(tr("no address set: enter one under Settings, or use Spooler with Spoolman"))
        self.call("GET", "/v1/health")
        return {"via": "direct"}

    def call(self, method, path, query=None, body=None):
        url = self.url + "/api" + path + ("?" + urllib.parse.urlencode(query) if query else "")
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, method=method,
                                     headers={"Content-Type": "application/json", "Accept": "application/json", **self.auth})
        try:
            with self._open(req, timeout=self.timeout) as resp:
                raw = resp.read(MAX_BODY + 1)
        except urllib.error.HTTPError as e:
            e.close()
            raise SpoolmanError(tr("Spoolman said HTTP %d") % e.code,
                                "not_found" if e.code == 404 else "rejected", e.code >= 500) from None
        except (OSError, ValueError, http.client.HTTPException) as e:   # HTTPException: a reply cut off or garbled
            reason = getattr(e, "reason", e)
            raise SpoolmanError(tr("can't reach Spoolman at %s (%s)") % (self.url, reason), "unreachable",
                                not isinstance(reason, (ConnectionRefusedError, socket.gaierror, ValueError))) from None
        written = method != "GET"   # a 2xx answer that can't be read: the write was applied
        if len(raw) > MAX_BODY:
            raise SpoolmanError(tr("Spoolman's answer is too large"), "answer", written)
        try:
            return json.loads(raw.decode("utf-8")) if raw else None
        except ValueError:
            raise SpoolmanError(tr("Spoolman sent an answer that is not JSON"), "answer", written) from None

    # ------------------------------------------------------------------ api

    def spools(self):
        return self.call("GET", "/v1/spool", {"allow_archived": "false", "sort": "last_used:desc"}) or []

    def set_location(self, spool_id, location):
        return self.call("PATCH", "/v1/spool/%d" % int(spool_id), body={"location": location[:LOCATION_MAX]})

    def used_weight(self, spool_id):
        """The spool's used weight in grams, as Spoolman keeps it (PUT /use adds to it)."""
        value = (self.call("GET", "/v1/spool/%d" % int(spool_id)) or {}).get("used_weight")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise SpoolmanError(tr(REASONS["answer"]), "answer")
        return float(value)

    def use_weight(self, spool_id, grams):
        return self.call("PUT", "/v1/spool/%d/use" % int(spool_id), body={"use_weight": round(float(grams), 2)})

    def remember_tag(self, spool_id, field, tag, before_write=None):
        """Write a slot's tag into the spool's `field` extra. Spoolman refuses an extra field that is not registered,
        so a missing one is registered first as a Text field; the spool's other extras go along unchanged (older
        Spoolman releases replace the whole extra dict on a PATCH), each value JSON-encoded as Spoolman keeps them."""
        def field_types(fields, written=False):
            if not isinstance(fields, list) or any(not isinstance(f, dict) or not isinstance(f.get("key"), str)
                                                   or not f["key"].strip() for f in fields):
                raise SpoolmanError(tr(REASONS["answer"]), "answer", written)
            return [f.get("field_type", "text") for f in fields if f["key"] == field]

        types = field_types(self.call("GET", "/v1/field/spool"))
        for kind in types:
            if kind != "text":
                raise SpoolmanError(tr("the Spoolman spool field %s is of type %s, not Text") % (field, kind),
                                    "field_type")
        if not types:
            if before_write:
                before_write(None)
            registered = self.call("POST", "/v1/field/spool/" + field,
                                   body={"name": TAG_FIELD_NAME, "field_type": "text"})
            # The field key is in the URL, so an echo of the POST body can omit it.
            if isinstance(registered, dict) and ("key" in registered or "field_type" in registered):
                registered = [{"key": field, **registered}]
            if registered not in (None, {}, []):
                types = field_types(registered, written=True)
                if not types or any(kind != "text" for kind in types):
                    raise SpoolmanError(tr(REASONS["answer"]), "answer", True)

        sid = int(spool_id)
        path = "/v1/spool/%d" % sid

        def valid_spool(spool):
            if not isinstance(spool, dict):
                return False
            returned_id = spool.get("id", sid)
            if isinstance(returned_id, bool) or not isinstance(returned_id, int) or returned_id != sid:
                return False
            extra = spool.get("extra")
            return extra is None or (isinstance(extra, dict)
                                     and all(isinstance(v, str) for k, v in extra.items() if k != field))

        # An explicit null means no extras. A missing or partially readable map is unsafe to replace.
        spool = self.call("GET", path)
        if not valid_spool(spool) or "extra" not in spool:
            raise SpoolmanError(tr(REASONS["answer"]), "answer")
        if before_write:
            before_write(spool)
        extra = spool["extra"] or {}

        # A successful PATCH need not echo the tag. If it does, it must identify the same tag.
        updated = self.call("PATCH", path, body={"extra": {**extra, field: json.dumps(tag)}})
        if (not valid_spool(updated) or (updated and "id" not in updated and "extra" not in updated)
                or (field in (updated.get("extra") or {}) and tag_key(_extra_text(updated, field)) != tag_key(tag))):
            raise SpoolmanError(tr(REASONS["answer"]), "answer", True)
        return updated


# ---------------------------------------------------------------------- colours and materials

def slot_colour(slot):
    """'#RRGGBB' of an `ace` slot (its `color` is [r, g, b]; a `colour` hex string is taken as is), or None."""
    if norm_colour(slot.get("colour")):
        return norm_colour(slot["colour"])
    rgb = slot.get("color")
    if isinstance(rgb, (list, tuple)) and len(rgb) >= 3 and all(isinstance(v, int) and not isinstance(v, bool) for v in rgb[:3]):
        return "#%02X%02X%02X" % tuple(max(0, min(255, v)) for v in rgb[:3])
    return None


# ---------------------------------------------------------------------- matching

def _weight(v):
    """A positive weight in grams, or None (Spoolman leaves these empty when unknown)."""
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 else None


def _extra_text(item, key=PRESET_FIELD):
    """The `key` extra of a Spoolman spool or filament, or "". Spoolman keeps extra values JSON-encoded
    ("\"My PLA\""); a value that isn't JSON is taken as written."""
    extra = (item or {}).get("extra")
    raw = extra.get(key) if isinstance(extra, dict) else None
    if not isinstance(raw, str):
        return ""
    try:
        value = json.loads(raw)
    except ValueError:
        value = raw
    return value.strip() if isinstance(value, str) else ""


def _extras(item):
    """{key: text} of a spool's text extras, decoded; empty ones left out."""
    extra = (item or {}).get("extra")
    keys = [k for k in extra if isinstance(k, str)] if isinstance(extra, dict) else []
    return {k: v for k, v in ((k, _extra_text(item, k)) for k in keys) if v}


def linked_preset(spool):
    """The OrcaSlicer filament preset a Spoolman spool names: the spool's own field, else its filament's; "" for none."""
    return _extra_text(spool) or _extra_text(spool.get("filament"))


def active_rows(spools):
    return [s for s in spools if isinstance(s, dict) and not s.get("archived")
            and type(s.get("id")) is int and s["id"] > 0]


def active_by_id(spools, *, strict=False):
    """Index raw or flattened rows. Hide conflicts on display, refuse automatic writes on an ambiguous list."""
    rows = {}
    for row in active_rows(spools):
        sid = row["id"]
        if sid in rows:
            if strict:
                raise SpoolmanError(tr(REASONS["answer"]), "answer")
            rows[sid] = None
        else:
            rows[sid] = row
    return {sid: row for sid, row in rows.items() if row is not None}


def spool_view(spool):
    """Flatten a Spoolman spool for the UI and for matching."""
    f = spool.get("filament") or {}
    colours = f.get("multi_color_hexes")
    colours = [norm_colour(c) for c in colours.split(",")] if isinstance(colours, str) else []
    return {
        "id": spool.get("id"),
        "filament_id": f.get("id"),
        "name": f.get("name") or "",
        "vendor": (f.get("vendor") or {}).get("name") or "Generic",
        "material": f.get("material") or "",
        "colour": norm_colour(f.get("color_hex")) or (colours[0] if colours else None),
        "colours": [c for c in colours if c],
        "remaining": spool.get("remaining_weight"),
        "initial": _weight(spool.get("initial_weight")) or _weight(f.get("weight")),
        "location": spool.get("location") or "",
        "last_used": spool.get("last_used") or "",
        "archived": bool(spool.get("archived")),
        "extruder_temp": f.get("settings_extruder_temp"),
        "bed_temp": f.get("settings_bed_temp"),
        "orca_preset": linked_preset(spool),
        "extra": _extras(spool),
    }


def _empty(remaining):
    return isinstance(remaining, (int, float)) and not isinstance(remaining, bool) and remaining <= 0


def tag_key(text):
    return " ".join(str(text or "").split()).lower()


def spool_for_tag(spools, field, tag):
    """The one unarchived, not empty spool whose `field` extra holds the slot's tag (case and spacing ignored), else
    None: no spool has it, or several do (a factory tag's SKU is the same on every spool of that product, so it names
    no spool). An empty spool's tag is left over from a refill or a factory SKU remembered once: it names nothing."""
    key = tag_key(tag)
    if not (field and key):
        return None
    hits = [sp for sp in spools if not sp.get("archived") and not _empty(sp.get("remaining"))
            and tag_key((sp.get("extra") or {}).get(field)) == key]
    return hits[0] if len(hits) == 1 else None


def slot_fields(spool):
    """What to write to a slot (the `slot_set` command's type and colour) for a spool view."""
    return {"type": spool["material"], "colour": spool["colour"] or "#FFFFFF"}


def match_score(slot, spool):
    """Lower is better; None = incompatible material. slot: an `ace` slot dict."""
    if not slot.get("type") or not spool.get("material"):
        return None
    if material_family(slot["type"]) != material_family(spool["material"]):
        return None
    score = delta_e(slot_colour(slot), spool.get("colour"))
    if slot["type"].upper() != spool["material"].upper():
        score += OTHER_SPELLING
    return score


OTHER_SPELLING = 50 * DELTA_E_NEAR / 120   # 6.25: the redmean +50 on the delta_e scale (foundation 5.22 notes)
KEEP_LINK = 60 * DELTA_E_NEAR / 120   # 7.5: a linked spool scoring below this stays linked (was redmean 60)


def best_spool(slot, spools, exclude=(), max_score=DELTA_E_NEAR):
    """Closest compatible spool for a slot, or None when nothing is close enough."""
    ranked = sorted((s for s in ((match_score(slot, sp), sp) for sp in spools if sp["id"] not in exclude)
                     if s[0] is not None), key=lambda x: x[0])
    return ranked[0][1] if ranked and ranked[0][0] <= max_score else None


def _location_key(text):
    return " ".join(str(text or "").split()).lower()


def location_for(printer_name, slot):
    """Spoolman location that binds slot `slot` (0-based) of this printer: "<printer name> S<n>"."""
    return ("%s S%d" % (" ".join(str(printer_name or "").split()), slot + 1))[:LOCATION_MAX]


def _split(location):
    """(printer name key, slot number) of a location "<printer name> S<n>", or None."""
    m = re.fullmatch(r"(.*)\s+s(\d+)", _location_key(location))
    return (m.group(1), int(m.group(2))) if m else None


def _name_score(name, printer_name, others=()):
    """2 for this printer's own name, 1 for the model name Spooler writes when it doesn't know a renamed printer,
    unless that name is another saved printer's (others): then it is that printer's link, never this one's."""
    if name == _location_key(printer_name):
        return 2
    if name in {_location_key(o) for o in others}:
        return 0
    return 1 if name == _location_key(MODEL_NAME) else 0


def location_score(location, printer_name, slot, others=()):
    """2 when a Spoolman location is exactly "<printer name> S<n>" for 0-based `slot`, 1 when it is
    "<printer model> S<n>" (a renamed printer, linked from Spooler) and no other saved printer has that name, else 0."""
    found = _split(location)
    return _name_score(found[0], printer_name, others) if found and found[1] == slot + 1 else 0


def slot_location(location):
    """The location as written when it links the spool to a printer slot ("<printer name> S<n>"), else ""."""
    return " ".join(str(location or "").split()) if _split(location) else ""


def on_other_printer(location, others):
    """The location is a slot of another saved printer ("<one of others> S<n>")."""
    found = _split(location)
    return bool(found) and found[0] in {_location_key(o) for o in others}


def bindings_from_locations(spools, printer_name, others=()):
    """{slot: spool_id} from spool locations like "Anycubic Kobra X S2" (1-based in the UI). Archived spools
    never bind; this printer's own name beats the model name; between equals the one used last wins. others: the
    other saved printers' names, whose links never bind here."""
    rows = active_rows(spools)
    unique = active_by_id(rows)
    found = {}
    for sp in rows:
        loc = _split(sp.get("location"))
        score = _name_score(loc[0], printer_name, others) if loc else 0
        if not score or not 1 <= loc[1] <= MAX_SLOTS:
            continue
        # Rank before filtering. An ambiguous winner or tie cannot promote a different spool.
        sid = sp["id"]
        found.setdefault(loc[1] - 1, []).append((score, str(sp.get("last_used") or ""), sid not in unique, sid))
    return {slot: sid for slot, items in found.items() if (sid := max(items)[-1]) in unique}


def slot_changed(old, new):
    """The slot's filament data changed (loaded spool swapped, colour or type edited, emptied)."""
    keys = ("type", "color", "colour", "status", "tag")
    return any((old or {}).get(k) != (new or {}).get(k) for k in keys)
