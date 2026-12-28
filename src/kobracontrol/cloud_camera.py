"""The Anycubic Cloud camera of a cloud printer ("cloud:<id>"). Free of the `orca` module.

The plugin only asks Anycubic Cloud for a viewing ticket; the page plays the picture itself with the Agora Web SDK
(agora-rtc-sdk-ng, MIT, shipped unmodified next to the page as SDK_FILE and handed to the page on its first cloud
camera start). What is sent, reimplemented from how Anycubic Slicer Next behaves (no Anycubic code copied):
  the printers list entry's `features` ([{name, value}]; GET /v5/printer/home?printer_id=<id> data.printer.features
  only when the entry has none): shengwang_rdt_support on = Agora, off = AWS KVS
  POST /work/operation/sendOrder             {"order_id": 1001, "printer_id": <id>, "shengwang_rtc_support": true}:
                                             the cloud tells the printer to stream and answers with the channel:
                                             data.shengwang {appid, channel, rtc_token, client_uid, uid (the printer's
                                             own Agora uid: the publisher), encryption_*}; data.token {region, tmpSecretId, tmpSecretKey, sessionToken}
                                             is AWS's
Nothing goes over MQTT: no start, and never a stopCapture (it would cut every other viewer of the account; the printer
stops by itself when its last viewer leaves). Stopping is the page leaving the channel.

Printers without shengwang_rdt_support stream through AWS Kinesis Video Streams (kind "kvs", ui/src/core/kinesis.ts): the
same order without shengwang_rtc_support, and the channel is named after the printer's `key`. The answer decides: an
Agora channel is played over Agora whatever the feature said. Tokens and keys go to the page only, never into a log."""

import os
import pkgutil
import threading

import cloud
import kobra
from i18n import lazy, tr

ORDER = 1001
FEATURE = "shengwang_rdt_support"
CAMERA_FUNCTION = 22            # type_function_ids holds it when the printer has a camera module
SDK_FILE = "agora-rtc.min.js"
SDK_PART = 256 * 1024           # characters per message: the SDK (about 1 MB) goes over the page channel in parts
NO_CHANNEL = lazy("Anycubic Cloud sent no camera channel for this printer")

_sdk = None
_sdk_lock = threading.Lock()


def features(raw):
    """data.features of /v5/printer/home, a list of {name, value} or an object -> {name: bool}."""
    if isinstance(raw, list):
        return {i["name"]: bool(i.get("value")) for i in raw if isinstance(i, dict) and isinstance(i.get("name"), str)}
    if isinstance(raw, dict):
        return {str(k): bool(v) for k, v in raw.items()}
    return {}


def _ids(v):
    if isinstance(v, str):
        v = v.split(",")
    return {str(i).strip() for i in v} if isinstance(v, (list, tuple)) else None


def has_camera(entry):
    """False only when the printers list says so: has_camera 0, or type_function_ids without the camera module. A Kobra X
    entry has no has_camera at all: absent counts as a camera."""
    if str(entry.get("has_camera")) == "0":
        return False
    ids = _ids(entry.get("type_function_ids"))
    return ids is None or str(CAMERA_FUNCTION) in ids


def agora_ticket(data):
    """What the page needs from sendOrder 1001's data to join the printer's Agora channel."""
    data = cloud._obj(data)
    sw = cloud._obj(data.get("shengwang"))
    if not sw.get("appid") or not sw.get("channel"):
        raise cloud.CloudError(tr(NO_CHANNEL))
    salt = sw.get("encryption_kdf_salt") or ""
    return {"kind": "agora", "appid": str(sw["appid"]), "channel": str(sw["channel"]),
            "token": str(sw.get("rtc_token") or "") or None, "uid": sw.get("client_uid") or None,
            # the printer's uid: shengwang.uid on a Kobra X (live check 2026-12-07); shengwang_device.uid as Anycubic's
            # app also reads it, when a reply carries one
            "printer_uid": cloud._obj(data.get("shengwang_device")).get("uid") or sw.get("uid") or None,
            "encryption": {"mode": str(sw.get("encryption_mode") or "").lower().replace("_", "-"),
                           "key": str(sw.get("encryption_key") or ""), "salt": salt if isinstance(salt, str) else ""}}


def kvs_ticket(data, key):
    """What the page needs from sendOrder 1001's data to watch over Amazon Kinesis Video: temporary credentials."""
    token = cloud._obj(cloud._obj(data).get("token"))
    ticket = {"kind": "kvs", "region": token.get("region"), "channel": key, "access_key": token.get("tmpSecretId"),
              "secret_key": token.get("tmpSecretKey"), "session_token": token.get("sessionToken")}
    if not all(isinstance(v, str) and v for v in ticket.values()):
        raise cloud.CloudError(tr(NO_CHANNEL))
    return ticket


def sdk_text():
    """The SDK's text, read once: from the package (the wheel), or src/kobracontrol/ui during development."""
    global _sdk
    with _sdk_lock:
        if _sdk is None:
            if __package__:
                data = pkgutil.get_data(__package__, SDK_FILE)
                if data is None:
                    raise kobra.KobraError("%s is missing from the kobracontrol package" % SDK_FILE)
            else:
                with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui", SDK_FILE), "rb") as f:
                    data = f.read()
            _sdk = data.decode("utf-8")
        return _sdk


class CloudCameraMixin:
    """Service commands: cloud_camera (a ticket for the selected cloud printer) and cloud_camera_sdk (the SDK)."""

    def cmd_cloud_camera_sdk(self, part=0):
        text = sdk_text()
        parts = max(1, -(-len(text) // SDK_PART))
        if not isinstance(part, int) or isinstance(part, bool) or not 0 <= part < parts:
            raise ValueError("no such part")
        return {"text": text[part * SDK_PART:(part + 1) * SDK_PART], "parts": parts}

    def cmd_cloud_camera(self):
        """{"kind": "agora" or "kvs", ...} to play; "lan" (not a cloud printer) or "none" (no camera) with nothing sent."""
        generation = self.generation
        conn = self._conn()
        if not isinstance(conn, cloud.CloudConnection):
            return {"kind": "lan"}
        account, pid, owner = conn.account, conn.printer_id, conn._owner

        def check_target(_attempt=0):
            account._session(owner)
            if not self._current(generation) or self._conn() is not conn or conn._stop.is_set():
                raise cloud.CloudError(tr("the selected printer changed; nothing was sent to it"))

        key = [None]   # the printer's, from the entry read last

        def camera_kind():
            check_target()
            entry = account._fresh(pid)   # also: on the account and online
            check_target()
            if not has_camera(entry):
                return "none"
            key[0] = entry.get("key")
            found = entry.get("features")
            if not isinstance(found, (list, dict)):
                home = account.call("GET", "/v5/printer/home?printer_id=%d" % int(pid),
                                    owner=owner, before_send=check_target)
                check_target()
                found = cloud._obj(cloud._obj(home.get("data")).get("printer")).get("features")
            return "agora" if features(found).get(FEATURE) else "kvs"

        def before_capture(attempt):
            if attempt and camera_kind() != kind:
                raise cloud.CloudError(tr(NO_CHANNEL))
            check_target()

        kind = camera_kind()
        if kind == "none":
            return {"kind": kind}
        body = {"order_id": ORDER, "printer_id": int(pid)}
        if kind == "agora":
            body["shengwang_rtc_support"] = True
        answer = account.call("POST", cloud.SEND_ORDER, body, owner=owner, before_send=before_capture)
        check_target()   # a late ticket must not be handed to the next viewer
        data = cloud._obj(answer.get("data"))
        if kind == "agora" or cloud._obj(data.get("shengwang")).get("channel"):
            return agora_ticket(data)
        return kvs_ticket(data, str(key[0] or ""))
