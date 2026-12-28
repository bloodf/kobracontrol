"""Web access (webaccess.py, GitHub #206): the Kobra Control page in any browser while OrcaSlicer runs. Sign-in with the
access token, the session cookie, Host / Origin checks (DNS rebinding, CSRF), headers, the remote role (what a browser
may send and what it is sent), and the plugin glue: Settings, the token shown once, replies routed to the page that
asked. No real printer: FakeKobra on 127.0.0.1.
Run: python3 -m unittest tests/test_webaccess.py -v"""

import http.client
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.parse
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import test_plugin  # noqa: E402  (installs the fake orca module first)
from test_service import wait  # noqa: E402
import bridge  # noqa: E402
import pagehost  # noqa: E402
import plugin  # noqa: E402
import settings  # noqa: E402
import webaccess  # noqa: E402

SID = "0123456789abcdef0123456789abcdef"
NODE = os.environ.get("NODE") or shutil.which("node")
PAGE = '<!DOCTYPE html><html><body><script type="module">boot()</script></body></html>'


class Client:
    """Requests as a browser on http://<host> sends them: Origin and Sec-Fetch-Site of that host, its cookie."""

    def __init__(self, port, host=None):
        self.port, self.host, self.cookie = port, "127.0.0.1:%d" % port if host is None else host, ""

    def request(self, method, path, body=None, headers=None, ctype="application/json"):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=40)
        h = {"Host": self.host, "Origin": "http://" + self.host, "Sec-Fetch-Site": "same-origin", "X-Orca-Session": SID,
             "Content-Type": ctype, "Cookie": "%s=%s" % (webaccess.COOKIE, self.cookie) if self.cookie else None}
        h.update(headers or {})
        data = body if isinstance(body, (bytes, type(None))) else (
            urllib.parse.urlencode(body).encode() if ctype.startswith("application/x-www") else json.dumps(body).encode())
        conn.request(method, path, body=data, headers={k: v for k, v in h.items() if v is not None})
        resp = conn.getresponse()
        out = resp.read()
        conn.close()
        return resp.status, out, resp

    def login(self, token):
        status, data, resp = self.request("POST", "/login", {"token": token}, ctype="application/x-www-form-urlencoded")
        m = re.match(r"%s=([^;]*);" % webaccess.COOKIE, resp.getheader("Set-Cookie") or "")
        if status == 303 and m:
            self.cookie = m.group(1)
        return status, data, resp


class Server(unittest.TestCase):
    """webaccess.WebAccess on its own: a fake page and message handler."""

    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.token = webaccess.new_token(self.folder)
        self.messages, self.refused, self.logged = [], [], []
        self.hosts = []
        self.web = webaccess.WebAccess("127.0.0.1", 0, self.folder, lambda: PAGE, self.messages.append,
                                       self.refused.append, hosts=lambda: self.hosts, log=self.logged.append).start()
        self.addCleanup(self.web.stop)
        self.c = Client(self.web.port)

    # the token -----------------------------------------------------------------------------------------------------

    def test_only_the_tokens_digest_is_stored_and_privately(self):
        path = os.path.join(self.folder, webaccess.TOKEN_FILE)
        with open(path) as f:
            text = f.read()
        self.assertNotIn(self.token, text)
        self.assertGreaterEqual(len(self.token), 40)
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertTrue(webaccess.has_token(self.folder))
        self.assertFalse(webaccess.has_token(tempfile.mkdtemp()))

    def test_a_new_token_replaces_the_old_one(self):
        new = webaccess.new_token(self.folder)
        self.assertNotEqual(new, self.token)
        self.assertEqual(self.c.login(self.token)[0], 403)
        self.assertEqual(self.c.login(new)[0], 303)

    # sign-in ---------------------------------------------------------------------------------------------------------

    def test_without_a_session_the_page_is_the_sign_in_form_without_scripts(self):
        status, data, resp = self.c.request("GET", "/", headers={"Origin": None, "Sec-Fetch-Site": "none"})
        self.assertEqual(status, 200)
        self.assertIn(b'action="/login"', data)
        self.assertNotIn(b"<script", data)
        self.assertNotIn(b"boot()", data)
        csp = resp.getheader("Content-Security-Policy")
        self.assertIn("default-src 'none'", csp)
        self.assertIn("form-action 'self'", csp)
        self.assertNotIn("script-src", csp)

    def test_sign_in_sets_a_strict_http_only_cookie_and_serves_the_page(self):
        status, _, resp = self.c.login(self.token)
        self.assertEqual((status, resp.getheader("Location")), (303, "/"))
        cookie = resp.getheader("Set-Cookie")
        for part in ("HttpOnly", "SameSite=Strict", "Path=/"):
            self.assertIn(part, cookie)
        self.assertNotIn(self.token, cookie)
        status, data, resp = self.c.request("GET", "/", headers={"Origin": None, "Sec-Fetch-Site": "same-origin"})
        self.assertEqual(status, 200)
        nonce = re.search(r"script-src 'nonce-([\w-]+)';", resp.getheader("Content-Security-Policy")).group(1)
        self.assertEqual(resp.getheader("Content-Security-Policy"), (pagehost.CSP % nonce).replace("connect-src 'self'", "connect-src 'self' " + " ".join(bridge.CLOUD_CAMERA_CONNECT), 1))
        self.assertIn(('<script nonce="%s"' % nonce).encode(), data)

    def test_a_wrong_token_is_refused_and_counted_then_locked(self):
        for _ in range(5):
            self.assertEqual(self.c.login("x" * 43)[0], 403)
        status, data, _ = self.c.login(self.token)   # right, but locked for the minute
        self.assertEqual(status, 429)
        self.assertFalse(self.c.cookie)

    def test_wrong_tokens_lock_out_only_their_own_address(self):
        for _ in range(5):
            self.web.sign_in("x" * 43, ip="192.0.2.66")
        self.assertTrue(self.web.limiter("192.0.2.66").locked())
        self.assertEqual(self.c.login(self.token)[0], 303)   # 127.0.0.1 is not locked by another device

    def test_a_client_not_signed_in_has_the_header_deadline_for_the_whole_request(self):
        import socket
        with mock.patch.object(webaccess.bridge, "HEADER_DEADLINE", 0.5):
            s = socket.create_connection(("127.0.0.1", self.web.port), timeout=10)
            self.addCleanup(s.close)
            s.sendall(b"POST /login HTTP/1.1\r\nHost: 127.0.0.1\r\nOrigin: http://127.0.0.1\r\n"
                      b"Content-Type: application/x-www-form-urlencoded\r\nContent-Length: 4000\r\n\r\ntoken=")
            start = time.monotonic()
            data = s.recv(4096)   # the server cuts it short instead of waiting for 4000 bytes
            self.assertLess(time.monotonic() - start, 5)
            self.assertNotIn(b"303", data)

    def test_at_most_per_client_connections_from_one_address(self):
        import socket
        held = [socket.create_connection(("127.0.0.1", self.web.port), timeout=10) for _ in range(webaccess.PER_CLIENT)]
        for c in held:
            self.addCleanup(c.close)
        wait(lambda: sum(self.web.server.clients.values()) == webaccess.PER_CLIENT)
        extra = socket.create_connection(("127.0.0.1", self.web.port), timeout=10)
        self.addCleanup(extra.close)
        self.assertEqual(extra.recv(10), b"")   # closed at once
        for c in held:
            c.close()
        wait(lambda: not self.web.server.clients)   # every slot given back
        self.assertEqual(self.c.request("GET", "/", headers={"Origin": None})[0], 200)

    def test_one_slot_stays_free_for_other_addresses(self):
        self.assertLess(webaccess.PER_CLIENT * 2, webaccess.bridge.CONNECTIONS_MAX)

    def test_signed_in_tabs_are_not_held_to_the_per_address_cap(self):
        """Several tabs of one signed-in browser: a long poll each plus messages, more than PER_CLIENT at once. The cap
        is for connections that are not signed in yet; once admitted a request gives its slot back."""
        import threading
        self.c.login(self.token)
        tabs = webaccess.PER_CLIENT + 1
        results = []

        def poll(n):
            status, data, _ = self.c.request("POST", "/orca/poll", {}, headers={"X-Orca-Session": "%032x" % (n + 1)})
            results.append(status)
        threads = [threading.Thread(target=poll, args=(n,)) for n in range(min(tabs, webaccess.POLLS))]
        # A burst of unverified connections is deliberately capped. Admit each tab first, then keep
        # all its polls open at once while the same signed-in client sends further messages.
        for count, thread in enumerate(threads, 1):
            thread.start()
            wait(lambda: len(self.web.channel._sessions) == count)
        self.assertEqual(len(self.web.channel._sessions), len(threads))
        for n in range(tabs):   # messages from the tabs while their polls wait
            self.assertEqual(self.c.request("POST", "/orca/message", {"type": "lease"},
                                            headers={"X-Orca-Session": "%032x" % (n + 1)})[0], 204)
        self.web.push({"type": "status", "data": {}})
        for t in threads:
            t.join(15)
        self.assertEqual(results, [200] * len(threads))
        self.assertFalse(self.web.server.clients)

    def test_an_empty_token_counts_as_wrong(self):
        for _ in range(5):
            self.c.login("")
        self.assertEqual(self.c.login(self.token)[0], 429)

    def test_no_token_yet_refuses_every_sign_in(self):
        os.remove(os.path.join(self.folder, webaccess.TOKEN_FILE))
        status, data, _ = self.c.login(self.token)
        self.assertEqual(status, 503)
        self.assertIn(b"No access token yet", data)

    def test_sign_in_needs_a_form_and_this_origin(self):
        status, *_ = self.c.request("POST", "/login", {"token": self.token})   # JSON, not a form
        self.assertEqual(status, 400)
        status, *_ = self.c.request("POST", "/login", {"token": self.token}, ctype="application/x-www-form-urlencoded",
                                    headers={"Origin": "http://evil.example"})
        self.assertEqual(status, 403)
        status, *_ = self.c.request("POST", "/login", {"token": self.token}, ctype="application/x-www-form-urlencoded",
                                    headers={"Origin": None, "Sec-Fetch-Site": None})
        self.assertEqual(status, 403)

    def test_sign_out_ends_the_session(self):
        self.c.login(self.token)
        status, _, resp = self.c.request("POST", "/logout", b"", ctype="text/plain")
        self.assertEqual(status, 204)
        self.assertIn("Max-Age=0", resp.getheader("Set-Cookie"))
        self.assertEqual(self.c.request("POST", "/orca/poll", {})[0], 401)

    def test_a_new_token_signs_every_browser_out(self):
        self.c.login(self.token)
        self.web.sign_out()
        self.assertEqual(self.c.request("POST", "/orca/message", {"type": "hello"})[0], 401)

    def test_sessions_expire(self):
        now = [1000.0]
        self.web.clock = lambda: now[0]
        sid = self.web.sign_in(self.token)
        self.assertTrue(self.web.valid(sid))
        now[0] += webaccess.SESSION_S + 1
        self.assertFalse(self.web.valid(sid))
        self.assertFalse(self.web.valid(""))
        self.assertFalse(self.web.valid("forged"))

    def test_at_most_sessions_max_and_the_oldest_goes(self):
        now = [0.0]
        self.web.clock = lambda: now[0]
        first = self.web.sign_in(self.token)
        for _ in range(webaccess.SESSIONS_MAX):
            now[0] += 1
            self.web.sign_in(self.token)
        self.assertFalse(self.web.valid(first))
        self.assertEqual(len(self.web.sessions), webaccess.SESSIONS_MAX)

    # host, origin, headers ------------------------------------------------------------------------------------------

    def test_dns_rebinding_host_names_are_refused_before_sign_in(self):
        for host in ("evil.example:%d" % self.web.port, "evil.example", "127.0.0.1.evil.example", "", "[::1]:80"):
            status, *_ = Client(self.web.port, host).request("GET", "/", headers={"Origin": None, "Sec-Fetch-Site": "none"})
            self.assertEqual(status, 403, host)
        for host in ("127.0.0.1:%d" % self.web.port, "localhost:%d" % self.web.port):
            status, *_ = Client(self.web.port, host).request("GET", "/", headers={"Origin": None, "Sec-Fetch-Site": "none"})
            self.assertEqual(status, 200, host)

    def test_a_refused_navigation_or_sign_in_names_the_setting_in_a_page(self):
        """KBR-013: a browser opening an address that is not allowed (or signing in through a proxy) gets a page that
        says where to fix it, not bare JSON; the Host it sent is never echoed. Channel requests stay JSON."""
        host = "my-pc.local:%d" % self.web.port
        for method, path, body, ctype in (("GET", "/", None, "application/json"),
                                          ("POST", "/login", {"token": "x"}, "application/x-www-form-urlencoded")):
            status, data, resp = Client(self.web.port, host).request(method, path, body, ctype=ctype,
                                                                    headers={"Origin": None, "Sec-Fetch-Site": "none"} if method == "GET" else None)
            self.assertEqual(status, 403, path)
            self.assertTrue(resp.getheader("Content-Type").startswith("text/html"), path)
            self.assertIn(b"Settings &gt; Web access &gt; Host names", data)
            self.assertNotIn(b"my-pc", data)
            self.assertNotIn(b"<script", data.lower())
            self.assertIn("default-src 'none'", resp.getheader("Content-Security-Policy"))
        status, data, resp = Client(self.web.port, host).request("POST", "/orca/message", {"type": "hello"})
        self.assertEqual((status, resp.getheader("Content-Type")), (403, "application/json"))

    def test_a_settings_host_name_is_let_in(self):
        self.hosts.append("printer-pc.tail1234.ts.net")
        c = Client(self.web.port, "printer-pc.tail1234.ts.net")
        self.assertEqual(c.request("GET", "/", headers={"Origin": None, "Sec-Fetch-Site": "none"})[0], 200)

    def test_an_https_proxy_for_a_settings_host_name_can_sign_in(self):
        """KBR-004: behind tailscale serve, Caddy or nginx the browser sends Origin https://<name>. Allowed only for a
        name listed under Host names, whether the proxy keeps that Host or sends its own (127.0.0.1:<port>)."""
        name = "printer-pc.tail1234.ts.net"
        self.hosts.append(name)
        for host in (name, "127.0.0.1:%d" % self.web.port):
            c = Client(self.web.port, host)
            status, *_ = c.request("POST", "/login", {"token": self.token}, ctype="application/x-www-form-urlencoded",
                                   headers={"Origin": "https://" + name})
            self.assertEqual(status, 303, host)
        for origin in ("https://evil.example", "https://" + name + ".evil.example", "https://127.0.0.1:%d" % self.web.port,
                       "ftp://" + name):
            status, *_ = Client(self.web.port, name).request("POST", "/login", {"token": self.token},
                                                            ctype="application/x-www-form-urlencoded",
                                                            headers={"Origin": origin})
            self.assertEqual(status, 403, origin)

    def test_the_cookie_is_secure_only_behind_an_https_proxy(self):
        name = "printer-pc.tail1234.ts.net"
        self.hosts.append(name)
        status, _, resp = Client(self.web.port, name).request(
            "POST", "/login", {"token": self.token}, ctype="application/x-www-form-urlencoded",
            headers={"Origin": "https://" + name})
        self.assertEqual(status, 303)
        self.assertIn("; Secure", resp.getheader("Set-Cookie"))
        status, _, resp = self.c.login(self.token)   # Origin http://127.0.0.1:<port>
        self.assertEqual(status, 303)
        self.assertNotIn("Secure", resp.getheader("Set-Cookie"))

    def test_a_lost_poll_answer_comes_again(self):
        """The page sends the seq of the last answer it got; the same ack means that answer was lost, so the same
        batch comes again instead of the messages being dropped."""
        self.c.login(self.token)
        self.assertEqual(self.c.request("POST", "/orca/message", {"type": "lease"})[0], 204)   # the page session
        self.web.push({"type": "status", "data": {"n": 1}})
        status, first, _ = self.c.request("POST", "/orca/poll", {"ack": 0})
        self.assertEqual(status, 200)
        first = json.loads(first)
        self.assertTrue(first["messages"])
        status, again, _ = self.c.request("POST", "/orca/poll", {"ack": 0})   # the first answer never arrived
        self.assertEqual((status, json.loads(again)["messages"]), (200, first["messages"]))

    def test_host_check_follows_the_bound_address(self):
        loop = webaccess.WebAccess("127.0.0.1", 1, self.folder, None, None, None)
        self.assertTrue(loop.host_ok("127.0.0.1:1"))
        self.assertFalse(loop.host_ok("192.168.1.5:1"))
        one = webaccess.WebAccess("192.168.1.5", 1, self.folder, None, None, None)
        self.assertTrue(one.host_ok("192.168.1.5:1"))
        self.assertFalse(one.host_ok("192.168.1.6:1"))
        anyip = webaccess.WebAccess("0.0.0.0", 1, self.folder, None, None, None)
        self.assertTrue(anyip.host_ok("100.64.1.2:1"))
        self.assertTrue(anyip.host_ok("10.0.0.9"))
        self.assertFalse(anyip.host_ok("rebind.example:1"))
        self.assertFalse(anyip.host_ok("[fe80::1]:1"))
        for odd in ("0.0.0.0:1", "255.255.255.255:1", "224.0.0.1:1"):
            self.assertFalse(anyip.host_ok(odd), odd)

    def test_cross_site_requests_are_refused(self):
        self.c.login(self.token)
        status, *_ = self.c.request("POST", "/orca/message", {"type": "hello"}, headers={"Origin": "http://evil.example"})
        self.assertEqual(status, 403)
        status, *_ = self.c.request("POST", "/orca/message", {"type": "hello"}, headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(status, 403)
        status, *_ = self.c.request("POST", "/orca/message", {"type": "hello"}, headers={"Origin": None, "Sec-Fetch-Site": None})
        self.assertEqual(status, 403)
        self.assertEqual(self.messages, [])
        # a link from another site may open the page; SameSite=Strict keeps the cookie off, so it is the sign-in form
        status, data, _ = Client(self.web.port).request("GET", "/", headers={"Origin": None, "Sec-Fetch-Site": "cross-site"})
        self.assertEqual(status, 200)
        self.assertIn(b'action="/login"', data)

    def test_channel_bodies_are_json_only(self):
        self.c.login(self.token)
        status, *_ = self.c.request("POST", "/orca/message", b"type=hello", ctype="application/x-www-form-urlencoded")
        self.assertEqual(status, 400)

    def test_responses_carry_no_cors_and_strict_headers(self):
        self.c.login(self.token)
        batch = self.web.channel.batch
        for method, path, body in (("GET", "/", None), ("POST", "/orca/poll", {})):
            with mock.patch.object(self.web.channel, "batch", lambda sid, ack=None: batch(sid, wait=0.1, ack=ack)):
                status, _, resp = self.c.request(method, path, body)
            self.assertEqual(status, 200)
            headers = {k.lower(): v for k, v in resp.getheaders()}
            self.assertNotIn("access-control-allow-origin", headers)
            self.assertEqual(headers["x-frame-options"], "DENY")
            self.assertEqual(headers["x-content-type-options"], "nosniff")
            self.assertEqual(headers["cache-control"], "no-store")

    def test_channel_needs_a_session(self):
        for path in ("/orca/message", "/orca/poll"):
            self.assertEqual(self.c.request("POST", path, {"type": "hello"})[0], 401)
        self.c.cookie = "forged"
        self.assertEqual(self.c.request("POST", "/orca/poll", {})[0], 401)
        self.assertEqual(self.messages, [])

    def test_the_log_never_holds_the_token_or_the_cookie(self):
        self.c.login("wrong-token-value-1234567890")
        self.c.login(self.token)
        self.c.request("POST", "/orca/message", {"type": "save_settings", "id": 1})
        text = "\n".join(self.logged)
        for secret in (self.token, self.c.cookie, "wrong-token-value"):
            self.assertNotIn(secret, text)

    # the remote role --------------------------------------------------------------------------------------------------

    def test_allowed_messages_reach_the_plugin_with_their_ids_made_this_pages(self):
        self.c.login(self.token)
        self.assertEqual(self.c.request("POST", "/orca/message", {"type": "cmd", "cmd": "pause", "id": 4})[0], 204)
        self.assertEqual(self.messages, [{"type": "cmd", "cmd": "pause", "id": '%s%s:4' % (webaccess.REPLY_PREFIX, SID),
                                          "page_session": SID}])   # its own service lease (KBR-003)

    def test_refused_messages_never_reach_the_plugin(self):
        self.c.login(self.token)
        for message in ({"type": "save_settings", "settings": {"host": "10.0.0.1"}}, {"type": "cmd", "cmd": "console"},
                        {"type": "cmd", "cmd": "diagnostics"}, {"type": "web_new_token"}, {"type": "bridge_new_key"}):
            self.assertEqual(self.c.request("POST", "/orca/message", {**message, "id": 1})[0], 204)
        self.assertEqual(self.messages, [])
        self.assertEqual(len(self.refused), 5)

    def test_a_reply_reaches_the_page_that_asked_and_other_messages_all_pages(self):
        self.c.login(self.token)
        self.c.request("POST", "/orca/message", {"type": "hello", "id": 9})
        rid = self.messages[0]["id"]
        self.assertTrue(self.web.push({"type": "reply", "id": rid, "result": {"ok": 1}}))
        self.assertFalse(self.web.push({"type": "reply", "id": 9, "result": {}}))               # the tab's own
        self.assertFalse(self.web.push({"type": "reply", "id": pagehost.REPLY_PREFIX + SID + ":9", "result": {}}))   # Device tab's
        self.assertFalse(self.web.push({"type": "status", "data": {"state": "idle"}}))
        self.assertFalse(self.web.push({"type": "requirements", "items": []}))
        _, data, _ = self.c.request("POST", "/orca/poll", {})
        got = json.loads(data)["messages"]
        self.assertEqual(got, [{"type": "reply", "id": 9, "result": {"ok": 1}}, {"type": "status", "data": {"state": "idle"}}])


class Role(unittest.TestCase):
    def test_allowed(self):
        for ok in ({"type": "hello"}, {"type": "lease", "camera": True}, {"type": "cmd", "cmd": "set_temp"},
                   {"type": "fleet", "printer": "p2", "action": "pause"},
                   {"type": "cmd", "cmd": "file_print"}, {"type": "fleet"}, {"type": "video_ack"}):
            self.assertTrue(webaccess.allowed(ok), ok)
        for no in ({"type": "save_settings"}, {"type": "ui_language"}, {"type": "dashboard"}, {"type": "preset_pick"},
                   {"type": "allow_now"}, {"type": "allow_hosts"}, {"type": "check_requirements"}, {"type": "sync_project"},
                   {"type": "spoolman_refresh"}, {"type": "open_wizard"}, {"type": "bridge_new_key"}, {"type": "web_new_token"},
                   {"type": "cmd", "cmd": "console"}, {"type": "cmd", "cmd": "rename"}, {"type": "cmd", "cmd": "assist"},
                   {"type": "cmd", "cmd": "find_certificate"}, {"type": "cmd", "cmd": "cloud_sign_in"},
                   {"type": "cmd", "cmd": "cloud_state"}, {"type": "cmd", "cmd": "diagnostics"},
                   {"type": "cmd", "cmd": "open_diagnostics"}, {"type": "cmd", "cmd": "open_link"},
                   {"type": "cmd", "cmd": "printers_found"}, {"type": "cmd", "cmd": "checkup"},
                   {"type": "cmd", "cmd": "choose_printer"}, {"type": "cmd", "cmd": "search_printer"},
                   {"type": "cmd", "cmd": "cloud_camera"}, {"type": "cmd", "cmd": "cloud_camera_sdk"},
                   {"type": "cmd"}, {"type": "fleet", "printer": "p2", "use": True}, "hello", None, []):
            self.assertFalse(webaccess.allowed(no), no)

    def test_remote_config_keeps_no_secret(self):
        config = {"type": "config", "version": "1", "limits": {"nozzle_max": 300}, "agent_id": "a",
                  "settings": {**settings.DEFAULTS, "host": "192.168.1.9", "camera_url": "http://u:pw@cam/s",
                               "spoolman_url": "http://u:pw@spool:7912", "console_enabled": True, "web_hosts": ["x.ts.net"],
                               "printers": [{"id": "p1", "name": "KX", "host": "192.168.1.9", "cloud": "", "camera_url": "http://u:pw@c"}]},
                  "certificate": {"found": True, "source": "/opt/slicer-data/cert.pem"},
                  "spooler": {"installed": True, "url": "http://127.0.0.1:7913"},
                  "located": {"address": "192.168.1.9", "spoolman_url": "http://u:pw@spool"},
                  "bridge": {"key": "secret-key", "port": 8765}, "web": {"has_token": True}, "setup": {"host": "192.168.1.9"}}
        out = webaccess.outbound(config)
        text = json.dumps(out)
        for secret in ("192.168.1.9", "pw@", "secret-key", "/opt/slicer-data", "7913", "x.ts.net", "8765", "spool:", "spoolman_url"):
            self.assertNotIn(secret, text)
        self.assertEqual(out["settings"]["printers"], [{"id": "p1", "name": "KX", "cloud": ""}])
        self.assertFalse(out["settings"]["console_enabled"])
        self.assertTrue(out["remote"])
        self.assertEqual(out["certificate"], {"found": True})
        self.assertIs(out["spoolman_set"], True)   # KBR-005: the Stock tab's Link works; the address stays out

    def test_remote_config_says_whether_spoolman_is_set(self):
        base = {"type": "config", "settings": {**settings.DEFAULTS, "spoolman_url": ""}}
        self.assertIs(webaccess.outbound(base)["spoolman_set"], False)
        self.assertIs(webaccess.outbound({**base, "located": {"spoolman_url": "http://spooler:7912"}})["spoolman_set"], True)
        self.assertIs(webaccess.outbound({**base, "settings": {"spoolman_url": "http://s:7912"}})["spoolman_set"], True)

    def test_role_is_the_allowed_table(self):
        """KBR-006: the page's remote gate reads this (boot data), so it can't drift from allowed()."""
        role = webaccess.role()
        self.assertEqual(set(role["kinds"]), set(webaccess.KINDS))
        self.assertEqual(set(role["commands"]), set(webaccess.COMMANDS))
        for kind in role["kinds"]:
            if kind != "cmd":
                self.assertTrue(webaccess.allowed({"type": kind}), kind)
        for cmd in role["commands"]:
            self.assertTrue(webaccess.allowed({"type": "cmd", "cmd": cmd}), cmd)
        json.dumps(role)

    def test_outbound_passes_only_status_like_messages(self):
        for kind in ("status", "offline", "frame", "video", "camera_error", "notice", "selection_changed", "printers_changed"):
            self.assertIsNotNone(webaccess.outbound({"type": kind}))
        for kind in ("requirements", "show_tab", "unknown"):
            self.assertIsNone(webaccess.outbound({"type": kind}))


class SettingsChecks(unittest.TestCase):
    def test_web_settings(self):
        self.assertFalse(settings.DEFAULTS["web_enabled"])
        self.assertEqual(settings.DEFAULTS["web_bind"], "127.0.0.1")
        self.assertEqual(settings.invalid({"web_bind": "0.0.0.0", "web_port": 8780, "web_hosts": ["pc.tail1.ts.net"]}), [])
        self.assertEqual(settings.invalid({"web_bind": "localhost"}), ["web_bind"])
        self.assertEqual(settings.invalid({"web_bind": "::"}), ["web_bind"])
        self.assertEqual(settings.invalid({"web_port": 80}), ["web_port"])
        self.assertEqual(settings.invalid({"web_hosts": ["bad host"]}), ["web_hosts"])
        self.assertEqual(settings.invalid({"web_hosts": ["10.0.0.1"]}), ["web_hosts"])
        self.assertEqual(settings.invalid({"web_hosts": ["a%d.ts.net" % i for i in range(9)]}), ["web_hosts"])


class Plugin(test_plugin.Base):
    """The plugin glue: Settings start the server, the tab makes the token, remote messages go through the role."""

    def setUp(self):
        super().setUp()
        self.addCleanup(plugin.stop_web)
        self.port = test_plugin.free_port()
        plugin.get_store().update({"web_enabled": True, "web_port": self.port, "host": self.fake.host})
        self.page = plugin.KobraControlPage()
        self.page.posted = []
        self.page.on_load()
        self.addCleanup(self.page.on_unload)
        self.assertIsNotNone(plugin._web)
        self.c = Client(self.port)
        self.got = []

    def new_token(self):
        self.page.on_message({"type": "web_new_token", "id": "token"})
        reply = wait(lambda: [m for m in self.page.posted if m.get("type") == "reply" and m.get("id") == "token"])[-1]
        return reply["result"]["token"]

    def send(self, message):
        self.assertEqual(self.c.request("POST", "/orca/message", message)[0], 204)

    def reply(self, msg_id, timeout=15):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            status, data, _ = self.c.request("POST", "/orca/poll", {})
            self.assertEqual(status, 200)
            self.got.extend(json.loads(data)["messages"])
            found = [m for m in self.got if m.get("type") == "reply" and m.get("id") == msg_id]
            if found:
                return found[0]
        self.fail("no reply %r" % msg_id)

    def test_off_by_default_and_on_loopback(self):
        self.assertFalse(settings.DEFAULTS["web_enabled"])
        self.assertEqual(plugin._web.bind, "127.0.0.1")
        plugin.get_store().update({"web_enabled": False})
        plugin.sync_web()
        self.assertIsNone(plugin._web)

    def test_the_token_is_shown_once_and_never_in_config(self):
        token = self.new_token()
        configs = [m for m in self.page.posted if m.get("type") == "config"]
        self.assertTrue(configs[-1]["web"]["has_token"])
        self.assertTrue(configs[-1]["web"]["running"])
        self.assertNotIn(token, json.dumps(configs))
        with open(os.path.join(self.tmp, webaccess.TOKEN_FILE)) as f:
            self.assertNotIn(token, f.read())

    def test_remote_page_signs_in_connects_and_is_refused_settings(self):
        self.assertEqual(self.c.login(self.new_token())[0], 303)
        status, data, _ = self.c.request("GET", "/", headers={"Origin": None})
        self.assertEqual(status, 200)
        self.assertIn(b'"remote": true', data.replace(b'"remote":true', b'"remote": true'))
        self.assertIn(b'"commands": [', data.replace(b'"commands":[', b'"commands": ['))   # the role table for the page's gate
        self.send({"type": "hello", "id": 1})
        self.assertEqual(self.reply(1)["result"]["address"], "127.0.0.1")
        configs = [m for m in self.got if m.get("type") == "config"]
        self.assertTrue(configs and all(m.get("remote") and "bridge" not in m and "web" not in m for m in configs))
        self.assertFalse([m for m in self.page.posted if m.get("type") == "reply" and m.get("id") == 1])   # not the tab's
        before = plugin.get_store().effective()
        self.send({"type": "save_settings", "id": 2, "settings": {"host": "203.0.113.5", "web_bind": "0.0.0.0"}})
        self.assertIn("not available in a web browser", self.reply(2)["error"])
        self.send({"type": "cmd", "cmd": "console", "id": 3, "args": {"script": "G28"}})
        self.assertIn("not available in a web browser", self.reply(3)["error"])
        self.assertEqual(plugin.get_store().effective(), before)

    def test_each_browser_page_holds_its_own_lease(self):
        """KBR-003: the lease is the page session's ("web:" + X-Orca-Session), not one shared by every browser."""
        self.c.login(self.new_token())
        other = "fedcba9876543210fedcba9876543210"
        self.send({"type": "lease", "camera": True})
        self.assertEqual(self.c.request("POST", "/orca/message", {"type": "lease", "camera": False},
                                        headers={"X-Orca-Session": other})[0], 204)
        svc = plugin._service
        wait(lambda: {"web:" + SID, "web:" + other} <= set(svc._leases))
        self.assertTrue(svc.camera_on)
        self.assertNotIn("web", svc._leases)

    def test_a_new_token_signs_remote_pages_out(self):
        self.c.login(self.new_token())
        self.page.posted.clear()
        self.new_token()
        self.assertEqual(self.c.request("POST", "/orca/poll", {})[0], 401)

    def test_the_device_tab_and_remote_pages_cannot_change_web_settings(self):
        self.assertTrue(all(k in plugin.BROWSER_LOCKED for k in ("web_enabled", "web_bind", "web_port", "web_hosts")))

    def test_settings_save_restarts_on_the_new_port(self):
        new = test_plugin.free_port()
        self.page.on_message({"type": "save_settings", "id": 5, "settings": {"web_port": new}})
        wait(lambda: [m for m in self.page.posted if m.get("type") == "reply" and m.get("id") == 5])
        self.assertEqual(plugin._web.port, new)

    def test_a_taken_port_is_shown_as_the_error(self):
        plugin.stop_web()
        import socket
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen()
            plugin.get_store().update({"web_port": s.getsockname()[1]})
            plugin.sync_web()
            self.assertIsNone(plugin._web)
            self.assertIn("could not be opened", plugin.web_state()["error"])

    def test_load_asks_for_the_bound_address_only_while_on(self):
        with mock.patch.object(test_plugin.orca, "request_permissions") as ask:
            plugin.KobraControl().register_capabilities()
        network = ask.call_args.kwargs["network"]
        self.assertIn("http://127.0.0.1", network)
        plugin.get_store().update({"web_enabled": False, "web_bind": "0.0.0.0"})
        with mock.patch.object(test_plugin.orca, "request_permissions") as ask:
            plugin.KobraControl().register_capabilities()
        self.assertNotIn("http://0.0.0.0", ask.call_args.kwargs["network"])

    def test_page_in_headless_chrome_signs_in_and_out(self):
        """A plain browser: the sign-in form (a wrong token says so), then the built page with the remote role, connected
        to the printer, without Settings and without CSP violations; Sign out brings the form back."""
        if not NODE:
            self.fail("Node.js is needed for the page test: put node on PATH or set NODE")
        proc = subprocess.run([NODE, os.path.join("tests", "page", "web.mjs"), "http://127.0.0.1:%d/" % self.port, self.new_token()],
                              capture_output=True, text=True, timeout=180, cwd=os.path.join(ROOT, "ui"))
        self.assertEqual(proc.returncode, 0, proc.stdout[-3000:] + proc.stderr[-3000:])
        out = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(out["form"], {"form": True, "scripts": 0})
        self.assertIn("not right", out["wrong"]["error"])
        page = out["signedIn"]
        self.assertEqual((page["orca"], page["link"], page["settingsTab"], page["signOut"], page["cookie"]),
                         ("object", "Connected", False, True, ""))   # the session cookie is HttpOnly
        self.assertIn("web browser", page["note"])
        self.assertEqual((page["violations"], page["errors"], page["rejections"]), ([], [], []))
        self.assertTrue(out["signedOut"]["form"])


if __name__ == "__main__":
    unittest.main()
