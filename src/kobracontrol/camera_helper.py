"""The cloud camera inside OrcaSlicer on Linux, whose web view has no WebRTC. Free of the `orca` module.

A small service on the user's computer (helper/kobra_kamera.py) receives the picture in a hidden browser and serves it as
MJPEG on 127.0.0.1. Its address, with its secret, is set as the camera stream URL in Settings; camera.MjpegRelay reads it
like any other MJPEG stream. The one difference is here: each connection first hands the service a fresh viewing ticket
(cloud_camera.py), which makes it start the browser. The ticket goes to this computer only."""

import http.client
import json
import re

PATH = re.compile(r"/([\w-]{32,})/kobra-cloud\.mjpeg")
START_S = 50.0     # the answer comes with the first picture: the browser starts, the printer starts streaming


def connector(ticket):
    """MjpegRelay's `connect`, with `ticket()` -> cloud_camera's answer for the selected printer."""

    class Connection(http.client.HTTPConnection):
        helper = False

        def request(self, method, url, *args, **kwargs):
            found = PATH.fullmatch(url) if self.host == "127.0.0.1" else None
            if found:
                self.helper = True
                self._hand_over(found.group(1))
                self.sock.settimeout(START_S)   # a frozen picture afterwards: the service ends the stream itself
            super().request(method, url, *args, **kwargs)

        def _hand_over(self, secret):
            try:
                answer = ticket()
            except Exception as e:   # signed out, the printer offline, ...: said in the camera card, tried again
                raise OSError(str(e)) from None
            if answer.get("kind") not in ("agora", "kvs"):
                raise OSError("this printer has no Anycubic Cloud camera")
            conn = http.client.HTTPConnection(self.host, self.port, timeout=15)
            try:
                conn.request("POST", "/%s/ticket" % secret, json.dumps(answer), {"Content-Type": "application/json"})
                self._check(conn.getresponse(), 204)
            finally:
                conn.close()

        def getresponse(self):
            resp = super().getresponse()
            if self.helper:
                self._check(resp, 200)
            return resp

        @staticmethod
        def _check(resp, wanted):
            if resp.status != wanted:
                text = resp.read(300).decode("utf-8", "replace").strip()
                raise OSError("Kobra Kamera: %s" % (text or "HTTP %d" % resp.status))

    return Connection
