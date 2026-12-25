"""Anycubic Cloud (cloud.py) against a fake API and FakeKobra as the broker. Nothing here reaches Anycubic: every
HTTP call goes to FakeApi, MQTT to 127.0.0.1. Payload shapes follow Bob-41's captures (mqtt_auth_protocol.md).
Run: python3 -m unittest tests/test_cloud.py -v"""

import base64
import hashlib
import io
import json
import re
import os
import shutil
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import cloud  # noqa: E402
import kobra  # noqa: E402
import service  # noqa: E402
import settings  # noqa: E402
from fake_kobra import FakeKobra  # noqa: E402
from test_service import FakeCamera, FakeSpoolman, wait  # noqa: E402


def jwt(claims):
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d, separators=(",", ":")).encode()).rstrip(b"=").decode()  # noqa: E731
    return "%s.%s.sig_%s" % (enc({"alg": "RS256", "kid": "ac_app_crt", "typ": "JWT"}), enc(claims), "x" * 40)


ACCESS = jwt({"email": "someone@example.com", "exp": 4102444800})
WORKBENCH = "eyJhbGciOiJIUzUxMiJ9.eyJ1c2VyX2lkIjoxfQ.workbench"
PRINTER = {"id": 52074, "key": "1e22021da407a52c640c277f6af031e1", "name": "Shop K2", "machine_type": 20021,
           "device_status": 1, "is_printing": 1, "parameter": {"curr_hotbed_temp": 57, "curr_nozzle_temp": 195},
           "version": {"firmware_version": "3.1.5"}}


HTTPS_ROOTS = {"Certum Trusted Network CA", "Amazon Root CA 1", "Starfield Services Root Certificate Authority - G2"}


def root_names(ctx):
    return {value for cert in ctx.get_ca_certs() for part in cert["subject"] for key, value in part if key == "commonName"}


class FakeApi:
    """The cloud API and S3, by path. `answers[path]` = dict or callable(body) -> dict; `calls` records them."""

    def __init__(self):
        self.calls, self.puts = [], []
        self.projects, self.printers = [], [dict(PRINTER)]
        self.put_status = 200
        self.send_order = lambda body: {"code": 1, "msg": "ok", "data": {}}
        self.box_queries = []   # order 1206, the read-only box query every poll may send: kept apart from send_order
        self.answers = {
            "/v3/public/loginWithAccessToken": {"code": 1, "data": {"token": WORKBENCH, "user": {"user_email": "someone@example.com"}}},
            "/work/printer/getPrinters": lambda body: {"code": 1, "data": self.printers},
            "/v2/cloud_storage/lockStorageSpace": {"code": 1, "data": {"id": 77, "preSignUrl": "https://workbentch.s3.us-east-2.amazonaws.com/u/f.gcode?X-Amz-Signature=abc"}},
            "/v2/profile/newUploadFile": {"code": 1, "data": {"id": 101639520}},
            "/v2/cloud_storage/unlockStorageSpace": {"code": 1, "data": None},
            "/work/operation/sendOrder": self._send_order,
        }

    def _send_order(self, body):
        if body["order_id"] == cloud.BOX_INFO_ORDER:
            self.box_queries.append(body)
            return {"code": 1, "msg": "ok", "data": {}}
        return self.send_order(body)

    def __call__(self, method, host, path, headers, body=None, timeout=30, size=None, progress=None, cancelled=None):
        if host != cloud.API_HOST:
            data = body.read(size) if size is not None else body
            self.puts.append({"host": host, "path": path, "data": data})
            return self.put_status, b""
        path = path[len(cloud.API_ROOT):]
        parsed = json.loads(body) if body else None
        self.calls.append({"method": method, "path": path, "body": parsed, "headers": headers})
        limit = re.fullmatch(r"/work/project/getProjects\?page=1&limit=(\d+)", path)
        if limit and path not in self.answers:   # the newest `limit` jobs (newest first, as the cloud lists them)
            answer = {"code": 1, "data": self.projects[:int(limit.group(1))]}
            return 200, json.dumps(answer).encode()
        answer = self.answers.get(path, {"code": 0, "msg": "unknown"})
        answer = answer(parsed) if callable(answer) else answer
        return 200, json.dumps(answer).encode()

    def paths(self):
        return [c["path"] for c in self.calls]


class Basics(unittest.TestCase):
    def test_signature(self):
        ts, nonce = "1792954956906", "d32ea01e-0000-4000-8000-0000e63a5b02"
        expected = __import__("hashlib").md5((cloud.APP_ID + ts + "2.0.0.3" + cloud.APP_SECRET + nonce + cloud.APP_ID).encode()).hexdigest().upper()
        self.assertEqual(cloud.signature(ts, nonce), expected)
        h = cloud.signed_headers("tok", ts, nonce)
        self.assertEqual((h["XX-Signature"], h["XX-Token"], h["XX-Device-Type"], h["XX-Version"]), (expected, "tok", "pcf", "2.0.0.3"))
        self.assertNotIn("XX-Token", cloud.signed_headers())

    def test_extract_token(self):
        self.assertEqual(cloud.extract_token(' "https://x/?id_token=%s&a=1" ' % ACCESS), ACCESS)
        self.assertEqual(cloud.extract_token("not a token"), "")

    def test_mqtt_login_shape(self):
        client_id, username, password = cloud.mqtt_login("TOKEN", "a@b.c", encrypt=lambda m: b"E" * 256)
        md5 = __import__("hashlib").md5
        self.assertEqual(client_id, "pcf_" + md5(b"TOKEN").hexdigest())
        self.assertEqual(password, base64.b64encode(b"E" * 256).decode())
        self.assertEqual(username, "user|pcf|a@b.c|" + md5((client_id + password + client_id).encode()).hexdigest())

    def test_the_mqtt_client_id_is_the_verified_one(self):
        # Orca Cloud report (Kobra 4 Combo, 0.30.0): CONNACK 5 after the browser sign-in. The broker checks the client
        # id against the token in the password: "pcf_" + md5(token), Bob-41's formula verified live. 0.29.2-0.30.0
        # signed md5(token + "/" + printer id) instead. One session per account (cloudlink.py) needs only the one id.
        account = cloud.Account(os.path.join(tempfile.mkdtemp(), "cloud.json"), http=FakeApi())
        self.addCleanup(shutil.rmtree, os.path.dirname(account.store.path))
        account.sign_in(ACCESS)
        with mock.patch.object(cloud, "rsa_encrypt", lambda m: b"E" * 256):
            (a, ida), (_, idb) = (account.mqtt_credentials({"id": i, "key": "k"}) for i in (1, 2))
        self.assertEqual(ida, idb, "every printer of the account on one session")
        self.assertEqual(ida, "pcf_" + __import__("hashlib").md5(account._data["token"].encode()).hexdigest())
        self.assertRegex(ida, r"^pcf_[0-9a-f]{32}$", "the shape Anycubic Slicer Next's id has")
        md5 = __import__("hashlib").md5
        self.assertEqual(a.username.rsplit("|", 1)[1], md5((ida + a.password + ida).encode()).hexdigest(), "signed with that id")

    def test_broker_key_parses(self):
        n, e = cloud.rsa_public_key(cloud.BROKER_KEY)
        self.assertEqual((n.bit_length(), e), (2048, 65537))
        self.assertEqual(len(cloud.rsa_encrypt(b"x" * 200)), 256)

    @unittest.skipUnless(shutil.which("openssl"), "needs the openssl CLI")
    def test_rsa_encrypt_decrypts_with_openssl(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        key, pub = os.path.join(d, "k.pem"), os.path.join(d, "p.der")
        subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048", "-out", key], check=True, capture_output=True)
        subprocess.run(["openssl", "pkey", "-in", key, "-pubout", "-outform", "DER", "-out", pub], check=True, capture_output=True)
        secret = WORKBENCH.encode()
        with open(pub, "rb") as f:
            blob = cloud.rsa_encrypt(secret, cloud.rsa_public_key(base64.b64encode(f.read())))
        out = subprocess.run(["openssl", "pkeyutl", "-decrypt", "-inkey", key, "-pkeyopt", "rsa_padding_mode:pkcs1"],
                             input=blob, check=True, capture_output=True).stdout
        self.assertEqual(out, secret)

    def test_tls_context_verifies(self):
        ctx = cloud.tls_context()
        self.assertTrue(ctx.check_hostname)
        self.assertEqual(ctx.verify_mode, __import__("ssl").CERT_REQUIRED)
        self.assertTrue(any("AC Root CA" in str(c.get("subject")) for c in ctx.get_ca_certs()))

    def test_https_verifies_with_the_public_roots(self):
        ctx = cloud.https_tls_context()
        self.assertTrue(ctx.check_hostname)
        self.assertEqual((ctx.verify_mode, ctx.minimum_version), (ssl.CERT_REQUIRED, ssl.TLSVersion.TLSv1_2))
        self.assertLessEqual(HTTPS_ROOTS, root_names(ctx))

    def test_https_roots_are_the_pinned_certificates(self):
        pems = re.findall("-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", cloud.HTTPS_CA_PEM, re.S)
        self.assertEqual([hashlib.sha256(ssl.PEM_cert_to_DER_cert(p)).hexdigest() for p in pems], [
            "5c58468d55f58e497e743982d2b50010b6d165374acf83a7d4a32db768c4408e",
            "8ecde6884f3d87b1125ba31ac3fcb13d7016de7f57cc904fe1cb97c6ae98196e",
            "568d6905a2c88708a4b3025190edcfedb1974a606a13c6e5290fcb2ae63edab5"])

    def test_https_works_with_an_empty_system_store(self):
        # Orca Cloud report (@lenonmoreschi, 0.34.0): CERTIFICATE_VERIFY_FAILED, "unable to get local issuer
        # certificate": Windows had never cached Certum's root.
        for platform in ("win32", "linux"):
            empty = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            with self.subTest(platform), mock.patch.object(ssl, "create_default_context", return_value=empty), \
                    mock.patch.object(sys, "platform", platform), mock.patch.object(cloud, "LINUX_CA_FILES", ()):
                ctx = cloud.https_tls_context()
                self.assertEqual(root_names(ctx), HTTPS_ROOTS)
                self.assertTrue(ctx.check_hostname)
                self.assertEqual((ctx.verify_mode, ctx.minimum_version), (ssl.CERT_REQUIRED, ssl.TLSVersion.TLSv1_2))

    def test_https_reads_the_first_linux_bundle_only_when_the_store_is_empty(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        missing, broken, first, second = (os.path.join(d, n) for n in ("missing", "broken", "first", "second"))
        certum = cloud.HTTPS_CA_PEM.split("-----END")[0] + "-----END CERTIFICATE-----\n"
        for path, text in ((broken, "not a certificate"), (first, cloud.CA_PEM), (second, certum)):
            with open(path, "w") as f:
                f.write(text)

        class Store(ssl.SSLContext):
            def load_verify_locations(self, cafile=None, capath=None, cadata=None):
                if cafile:
                    read.append(cafile)
                super().load_verify_locations(cafile, capath, cadata)

        def roots(platform, files, system=None):
            read.clear()
            store = Store(ssl.PROTOCOL_TLS_CLIENT)
            if system:
                store.load_verify_locations(cadata=system)
            with mock.patch.object(ssl, "create_default_context", return_value=store), \
                    mock.patch.object(sys, "platform", platform), mock.patch.object(cloud, "LINUX_CA_FILES", files):
                return root_names(cloud.https_tls_context()), list(read)

        read = []
        self.assertEqual(roots("linux", (missing, first, second)), (HTTPS_ROOTS | {"AC Root CA"}, [first]))
        self.assertEqual(roots("linux", (broken, first, second)), (HTTPS_ROOTS | {"AC Root CA"}, [broken, first]))
        self.assertEqual(roots("win32", (first,)), (HTTPS_ROOTS, []))
        # a system store with roots stays as it is, and the public roots join it
        self.assertEqual(roots("linux", (second,), system=cloud.CA_PEM), (HTTPS_ROOTS | {"AC Root CA"}, []))

    def test_https_requests_use_that_context(self):
        marker = object()
        with mock.patch.object(cloud, "https_tls_context", return_value=marker), \
                mock.patch("http.client.HTTPSConnection") as conn:
            conn.return_value.getresponse.return_value = mock.Mock(status=200, read=lambda n: b"{}")
            self.assertEqual(cloud.https("GET", cloud.API_HOST, "/x", {}), (200, b"{}"))
        self.assertIs(conn.call_args.kwargs["context"], marker)

    def test_a_system_store_that_cannot_be_read_is_a_cloud_error(self):
        # Windows: Python loads the whole store at once, and one malformed certificate in it raises
        for error in (ssl.SSLError("not enough data"), PermissionError("store")):
            with self.subTest(error=error), mock.patch.object(ssl, "create_default_context", side_effect=error), \
                    self.assertRaises(cloud.CloudError) as caught:
                cloud.https("GET", cloud.API_HOST, "/x", {})
            self.assertEqual(caught.exception.code, "unreachable")

    def test_the_broker_trusts_only_anycubics_root(self):
        self.assertEqual(root_names(cloud.tls_context()), {"AC Root CA"})

    def test_token_from_slicer_logs(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        old, newer, expired = (jwt({"exp": 4102444800 - 10}), jwt({"exp": 4102444800}), jwt({"exp": 1000}))
        for name, token in (("a.log", old), ("b.log", newer), ("c.log", expired)):
            with open(os.path.join(d, name), "w") as f:
                f.write("UrlAllModel:https://x/?pcid=1&id_token=%s\nmore\n" % token)
        self.assertTrue(newer.startswith("eyJhbGciOiJSUzI1NiIs"))
        self.assertEqual(cloud.find_slicer_token([d, os.path.join(d, "missing")], now=2000), newer)
        self.assertEqual(cloud.find_slicer_token([os.path.join(d, "missing")]), "")

    def test_token_store_is_private(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        store = cloud.TokenStore(os.path.join(d, "sub", "cloud.json"))
        store.save({"token": "t", "email": "e"})
        self.assertEqual(store.load(), {"token": "t", "email": "e"})
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(os.stat(store.path).st_mode), 0o600)
        store.clear()
        self.assertEqual(store.load(), {})


class AccountTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.api, self.logs = FakeApi(), []
        self.account = cloud.Account(os.path.join(self.dir, "cloud.json"), self.logs.append, http=self.api, sleep=lambda s: None)
        self.account.sign_in(ACCESS)

    def test_sign_in_keeps_tokens_and_never_logs_them(self):
        self.assertEqual(self.account.email, "someone@example.com")
        login = self.api.calls[0]
        self.assertEqual(login["body"]["access_token"], ACCESS)
        self.assertEqual(login["body"]["device_type"], "pcf")
        self.assertNotIn("XX-Token", login["headers"])
        again = cloud.Account(os.path.join(self.dir, "cloud.json"), http=self.api)
        self.assertTrue(again.signed_in)
        self.account.printers()
        self.assertEqual(self.api.calls[-1]["headers"]["XX-Token"], WORKBENCH)
        self.assertFalse([line for line in self.logs if WORKBENCH in line or ACCESS in line])
        self.account.sign_out()
        self.assertFalse(os.path.exists(os.path.join(self.dir, "cloud.json")))
        with self.assertRaises(cloud.CloudError):
            self.account.printers()

    def test_a_rotated_session_is_renewed_once_and_the_call_retried(self):
        # code 10001: the workbench token was replaced by a sign-in elsewhere; the stored sign-in makes a new one
        state = {"rotated": True}
        def printers(body):
            if state["rotated"]:
                state["rotated"] = False
                return {"code": 10001, "msg": "Login information has expired. Please login again."}
            return {"code": 1, "data": self.api.printers}
        self.api.answers["/work/printer/getPrinters"] = printers
        logins = self.api.paths().count("/v3/public/loginWithAccessToken")
        self.assertEqual(len(self.account.printers()), 1)
        self.assertEqual(self.api.paths().count("/v3/public/loginWithAccessToken"), logins + 1)
        self.assertFalse(self.account.expired)

    def test_rest_renewal_reports_network_failure_and_recovers_without_another_sign_in(self):
        def refused(_):
            return {"code": cloud.INVALID_TOKEN, "msg": "rotated"}
        route = "/work/printer/getPrinters"
        for code in ("unreachable", "denied"):
            with self.subTest(code=code):
                self.api.answers[route] = refused
                def down(_):
                    raise cloud.CloudError("temporarily unavailable", code=code)
                self.api.answers["/v3/public/loginWithAccessToken"] = down
                with self.assertRaises(cloud.CloudError) as err:
                    self.account.printers()
                self.assertEqual(err.exception.code, code)
                self.assertNotIn("ended", str(err.exception))
                self.assertFalse(self.account.expired)
                self.assertEqual(self.account._renewals, ())
                self.assertEqual(self.account.store.load()["token"], WORKBENCH)

        def back(_):
            self.api.answers[route] = {"code": 1, "data": self.api.printers}
            return {"code": 1, "data": {"token": "restored"}}
        self.api.answers["/v3/public/loginWithAccessToken"] = back
        self.assertEqual(self.account.printers(), self.api.printers)
        self.assertEqual(self.api.calls[-1]["headers"]["XX-Token"], "restored")
        self.assertFalse(self.account.expired)

    def test_renewal_gateway_errors_and_rate_limits_are_not_rejected_credentials(self):
        self.api.answers["/work/printer/getPrinters"] = {"code": cloud.INVALID_TOKEN}
        for status, raw in ((502, b"bad gateway"), (429, b'{"code":0}'), (503, b'{"code":10001}')):
            with self.subTest(status=status):
                def fail(method, host, path, *args):
                    if path.endswith("/loginWithAccessToken"):
                        return status, raw
                    return self.api(method, host, path, *args)
                self.account.http = fail
                with self.assertRaises(cloud.CloudError) as err:
                    self.account.printers()
                self.assertIn(str(status), str(err.exception))
                self.assertFalse(self.account.expired)
                self.assertEqual(self.account._renewals, ())

    def test_the_refused_retry_ends_the_session_without_a_third_attempt(self):
        route = "/work/printer/getPrinters"
        self.api.answers[route] = {"code": cloud.INVALID_TOKEN, "msg": WORKBENCH}
        with self.assertRaises(cloud.CloudError) as err:
            self.account.printers()
        self.assertTrue(self.account.expired)
        self.assertEqual(err.exception.code, cloud.INVALID_TOKEN)
        self.assertIn("ended this session", str(err.exception))
        self.assertNotIn(WORKBENCH, str(err.exception))
        self.assertEqual(self.api.paths().count(route), 2)
        self.assertEqual(self.api.paths().count("/v3/public/loginWithAccessToken"), 2)

    def test_another_window_signs_out_before_the_next_request_or_mqtt_login(self):
        other = cloud.Account(self.account.store.path, http=self.api)
        self.assertTrue(other.signed_in)
        self.account.sign_out()
        before = self.api.paths()
        for op in (other.printers, other.mqtt_login):
            with self.assertRaises(cloud.CloudError) as err:
                op()
            self.assertEqual(err.exception.code, "signed_out")
        self.assertFalse(other.signed_in)
        self.assertEqual(other.email, "")
        self.assertEqual(self.api.paths(), before)

    def test_a_second_window_never_restores_a_sign_out_during_renewal(self):
        other = cloud.Account(self.account.store.path, http=self.api)
        def renewed(_):
            other.sign_out()
            return {"code": 1, "data": {"token": "late"}}
        self.api.answers["/work/printer/getPrinters"] = {"code": cloud.INVALID_TOKEN}
        self.api.answers["/v3/public/loginWithAccessToken"] = renewed
        with self.assertRaises(cloud.CloudError) as err:
            self.account.printers()
        self.assertEqual(err.exception.code, "signed_out")
        self.assertFalse(self.account.signed_in)
        self.assertFalse(self.account.expired)
        self.assertFalse(os.path.exists(self.account.store.path))

    def test_a_rotation_in_a_second_window_does_not_rotate_its_token_again(self):
        other = cloud.Account(self.account.store.path, http=self.api)
        def rotated(_):
            self.api.answers["/work/printer/getPrinters"] = {"code": 1, "data": self.api.printers}
            other.renew()
            return {"code": cloud.INVALID_TOKEN}
        self.api.answers["/work/printer/getPrinters"] = rotated
        self.api.answers["/v3/public/loginWithAccessToken"] = {"code": 1, "data": {"token": "rotated"}}
        self.assertEqual(self.account.printers(), self.api.printers)
        self.assertEqual(self.api.paths().count("/v3/public/loginWithAccessToken"), 2)
        self.assertEqual(self.api.calls[-1]["headers"]["XX-Token"], "rotated")

    def test_no_order_replay_under_a_different_account(self):
        other = cloud.Account(self.account.store.path, http=self.api)
        def switched(_):
            other.sign_in(jwt({"email": "new@example.com", "exp": 4102444800}))
            return {"code": cloud.INVALID_TOKEN}
        self.api.answers["/v3/public/loginWithAccessToken"] = {"code": 1, "data": {"token": "other"}}
        self.api.send_order = switched
        with self.assertRaises(cloud.CloudError):
            self.account.start_print(PRINTER["id"], 124)
        self.assertEqual(self.api.paths().count("/work/operation/sendOrder"), 1)
        self.assertEqual(self.account.email, "new@example.com")
        self.assertFalse(self.account.expired)

    def test_a_stale_sign_out_cannot_clear_another_windows_new_account(self):
        peer = cloud.Account(self.account.store.path, http=self.api)
        self.api.answers["/v3/public/loginWithAccessToken"] = {"code": 1, "data": {"token": "other"}}
        peer.sign_in(jwt({"email": "new@example.com", "exp": 4102444800}))
        with self.assertRaises(cloud.CloudError):
            self.account.sign_out()
        self.assertTrue(peer.signed_in)
        self.assertEqual(self.account.email, "new@example.com")

    def test_an_upload_cannot_be_claimed_on_another_account(self):
        peer = cloud.Account(self.account.store.path, http=self.api)
        def switch_during_put(method, *args):
            if method == "PUT":
                peer.sign_in(jwt({"email": "other@example.com", "exp": 4102444800}))
            return self.api(method, *args)
        self.account.http = switch_during_put
        with self.assertRaises(cloud.CloudError) as err:
            self.account.upload("a.gcode", io.BytesIO(b"G28\n"), 4)
        self.assertEqual(err.exception.code, "signed_out")
        self.assertNotIn("/v2/profile/newUploadFile", self.api.paths())
        self.assertNotIn("/v2/cloud_storage/unlockStorageSpace", self.api.paths())

    def test_a_print_retry_checks_for_a_new_job_before_sending_again(self):
        def refused(body):
            self.api.printers[0]["is_printing"] = cloud.BUSY
            return {"code": 0, "msg": "No file found"}
        self.api.send_order = refused
        with self.assertRaises(cloud.CloudError):
            self.account.start_print(52074, 5)
        self.assertEqual(self.api.paths().count("/work/operation/sendOrder"), 1)

    def test_a_storage_failure_does_not_claim_a_sign_in_or_sign_out(self):
        fresh = cloud.Account(os.path.join(self.dir, "new.json"), http=self.api)
        with mock.patch.object(fresh.store, "save", side_effect=PermissionError("read only")), self.assertRaises(OSError):
            fresh.sign_in(ACCESS)
        self.assertFalse(fresh.signed_in)
        with mock.patch.object(self.account.store, "clear", side_effect=PermissionError("read only")), self.assertRaises(OSError):
            self.account.sign_out()
        self.assertTrue(self.account.signed_in)

    def test_a_session_that_cannot_be_renewed_says_so(self):
        self.api.answers["/work/printer/getPrinters"] = {"code": 10001, "msg": "Login information has expired."}
        self.api.answers["/v3/public/loginWithAccessToken"] = {"code": 0, "msg": "token invalid"}
        with self.assertRaises(cloud.CloudError) as e:
            self.account.printers()
        self.assertEqual(e.exception.code, 10001)
        self.assertTrue(self.account.expired, "the page shows the sign-in as expired, not as signed in")
        self.assertEqual(self.api.paths().count("/work/printer/getPrinters"), 1, "no retry without a new session")
        self.assertEqual(self.api.paths().count("/v3/public/loginWithAccessToken"), 2, "signed in, one renewal tried")

    def test_threads_hit_by_one_rotation_renew_it_once(self):
        lock = threading.Lock()
        seen = {"old": 0}
        def guarded(method, host, path, headers, body=None, timeout=30, **kw):
            if path.endswith("/work/printer/getPrinters") and headers.get("XX-Token") == WORKBENCH:
                with lock:
                    seen["old"] += 1
                time.sleep(0.05)
                return 200, json.dumps({"code": 10001, "msg": "expired"}).encode()
            return self.api(method, host, path, headers, body, timeout, **kw)
        self.api.answers["/v3/public/loginWithAccessToken"] = {"code": 1, "data": {"token": "NEW-WORKBENCH", "user": {}}}
        self.account.http = guarded
        logins = self.api.paths().count("/v3/public/loginWithAccessToken")
        out = []
        threads = [threading.Thread(target=lambda: out.append(len(self.account.printers()))) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(5)
        self.assertEqual(out, [1] * 5)
        self.assertEqual(self.api.paths().count("/v3/public/loginWithAccessToken"), logins + 1, "one renewal for all")

    def test_a_renewal_on_its_way_never_undoes_a_sign_out(self):
        """Review r1 (Gemini, GPT): Sign out while an automatic renewal waited for Anycubic's answer; the answer then
        put the old session back in memory and in cloud.json."""
        def renewed(body):
            self.account.sign_out()   # the user, while the renewal is on its way
            return {"code": 1, "data": {"token": "NEW-WORKBENCH", "user": {}}}
        self.api.answers["/work/printer/getPrinters"] = {"code": 10001, "msg": "expired"}
        self.api.answers["/v3/public/loginWithAccessToken"] = renewed
        with self.assertRaises(cloud.CloudError):
            self.account.printers()
        self.assertFalse(self.account.signed_in)
        self.assertFalse(self.account.expired)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "cloud.json")))

    def test_a_sign_in_during_a_renewal_is_the_session_the_call_goes_on_with(self):
        def renewed(body):
            if body["access_token"] == ACCESS and not hasattr(renewed, "done"):
                renewed.done = True
                self.api.answers["/work/printer/getPrinters"] = lambda b: {"code": 1, "data": self.api.printers}
                self.account.sign_in(ACCESS)   # the user signs in again meanwhile (this inner exchange commits)
            return {"code": 1, "data": {"token": "NEW-WORKBENCH", "user": {}}}
        self.api.answers["/work/printer/getPrinters"] = {"code": 10001, "msg": "expired"}
        self.api.answers["/v3/public/loginWithAccessToken"] = renewed
        self.assertEqual(len(self.account.printers()), 1)   # retried with the new sign-in, no "session ended"
        self.assertFalse(self.account.expired)

    def test_renewals_stop_when_another_app_keeps_taking_the_session(self):
        # Anycubic Slicer Next or the phone app signed in to the same account: each sign-in rotates the other's session.
        # Renewing every time would log that app out again and again; after RENEW_LIMIT tries in RENEW_WINDOW, stop.
        now = [1000.0]
        self.account.clock = lambda: now[0]
        self.api.answers["/work/printer/getPrinters"] = {"code": 10001, "msg": "Login information has expired."}
        logins = lambda: self.api.paths().count("/v3/public/loginWithAccessToken")  # noqa: E731
        before = logins()
        for _ in range(cloud.RENEW_LIMIT + 3):
            with self.assertRaises(cloud.CloudError):
                self.account.printers()
            now[0] += 60
        self.assertEqual(logins() - before, cloud.RENEW_LIMIT, "no more renewals than the cap")
        self.assertTrue(self.account.expired, "the page says the session ended")
        with self.assertRaises(cloud.CloudError) as e:
            self.account.printers()
        self.assertIn("ended this session", str(e.exception))
        self.account.sign_in(ACCESS)   # the user signs in again: renewals start over
        self.assertFalse(self.account.expired)
        with self.assertRaises(cloud.CloudError):
            self.account.printers()
        self.assertEqual(logins() - before, cloud.RENEW_LIMIT + 2, "the sign-in and one renewal")

    def test_renewals_that_never_reached_the_cloud_are_not_counted(self):
        self.account.clock = lambda: 1000.0
        self.api.answers["/work/printer/getPrinters"] = {"code": 10001, "msg": "expired"}
        http = self.account.http
        def offline(method, host, path, *a, **k):
            if path.endswith("/v3/public/loginWithAccessToken"):
                raise cloud.CloudError("Anycubic Cloud not reachable (timed out)", code="unreachable")
            return http(method, host, path, *a, **k)
        self.account.http = offline
        for _ in range(cloud.RENEW_LIMIT + 2):
            with self.assertRaises(cloud.CloudError):
                self.account.printers()
        self.account.http = http
        logins = self.api.paths().count("/v3/public/loginWithAccessToken")
        with self.assertRaises(cloud.CloudError):
            self.account.printers()
        self.assertEqual(self.api.paths().count("/v3/public/loginWithAccessToken"), logins + 1, "Anycubic back: renewed")

    def test_renewals_spread_over_time_are_not_capped(self):
        now = [1000.0]
        self.account.clock = lambda: now[0]
        state = {"rotated": False}
        def printers(body):
            if state["rotated"]:
                state["rotated"] = False
                return {"code": 10001, "msg": "expired"}
            return {"code": 1, "data": self.api.printers}
        self.api.answers["/work/printer/getPrinters"] = printers
        for _ in range(cloud.RENEW_LIMIT * 2):
            state["rotated"] = True
            self.assertEqual(len(self.account.printers()), 1)
            now[0] += cloud.RENEW_WINDOW / cloud.RENEW_LIMIT + 1
        self.assertFalse(self.account.expired)

    def test_refused_sign_in(self):
        self.api.answers["/v3/public/loginWithAccessToken"] = {"code": 0, "msg": "token invalid"}
        with self.assertRaises(cloud.CloudError) as e:
            cloud.Account(os.path.join(self.dir, "x.json"), http=self.api).sign_in(ACCESS)
        self.assertIn("token invalid", str(e.exception))
        with self.assertRaises(cloud.CloudError):
            self.account.sign_in("hello")

    def test_upload_streams_unchanged_and_unlocks(self):
        data = b"; generated by OrcaSlicer\nG28\n" * 1000
        file_id = self.account.upload("a.gcode", io.BytesIO(data), len(data))
        self.assertEqual(file_id, 101639520)
        self.assertEqual(self.api.puts[0]["data"], data)   # the G-code as sliced
        self.assertEqual(self.api.puts[0]["host"], "workbentch.s3.us-east-2.amazonaws.com")
        lock = next(c for c in self.api.calls if c["path"].endswith("lockStorageSpace"))
        self.assertEqual(lock["body"], {"size": len(data), "name": "a.gcode", "is_temp_file": 1})
        self.assertEqual(self.api.calls[-1]["body"], {"id": 77, "is_delete_cos": 0})

    def test_an_upload_address_off_anycubics_storage_is_refused(self):
        """Neon review #1: any https:// address from the API was PUT to, the printer's or 127.0.0.1 included (hosts
        OrcaSlicer already allowed). Only Anycubic's S3 hosts (UPLOAD_HOSTS) on the HTTPS port take the G-code."""
        for url in ("https://127.0.0.1/steal?x=1", "https:///nohost", "https://192.168.1.50/u/f.gcode",
                    "https://workbentch.s3.us-east-2.amazonaws.com:8443/u/f.gcode",
                    "https://workbentch.s3.us-east-2.amazonaws.com.evil.example/u/f.gcode"):
            with self.subTest(url=url):
                self.api.puts.clear()
                self.api.answers["/v2/cloud_storage/lockStorageSpace"] = {"code": 1, "data": {"id": 77, "preSignUrl": url}}
                with self.assertRaises(cloud.CloudError):
                    self.account.upload("a.gcode", io.BytesIO(b"G28\n"), 4)
                self.assertEqual(self.api.puts, [])
                self.assertEqual(self.api.calls[-1]["body"], {"id": 77, "is_delete_cos": 1})   # the lock is let go

    def test_failed_put_deletes_the_lock(self):
        self.api.put_status = 403
        with self.assertRaises(cloud.CloudError):
            self.account.upload("a.gcode", io.BytesIO(b"G28\n"), 4)
        self.assertEqual(self.api.calls[-1]["body"], {"id": 77, "is_delete_cos": 1})
        self.assertNotIn("/v2/profile/newUploadFile", self.api.paths())

    def test_start_print_checks_first(self):
        self.api.projects = [{"id": 9, "printer_id": 52074, "print_status": 1, "pause": 0}]
        with self.assertRaises(cloud.CloudError) as e:
            self.account.start_print(52074, 5)
        self.assertIn("already printing", str(e.exception))
        self.api.projects = []
        self.api.printers[0]["device_status"] = 2
        with self.assertRaises(cloud.CloudError):
            self.account.start_print(52074, 5)
        self.assertNotIn("/work/operation/sendOrder", self.api.paths())
        self.api.printers[0]["device_status"] = 1
        tries = []
        self.api.send_order = lambda b: tries.append(b) or ({"code": 0, "msg": "No file found"} if len(tries) < 2 else {"code": 1})
        self.account.start_print(52074, 5)
        self.assertEqual(len(tries), 2)
        self.assertEqual((tries[0]["order_id"], tries[0]["printer_id"], tries[0]["data"]["file_id"]), (1, 52074, 5))

    def test_order_after_a_fresh_look(self):
        orders = []
        self.api.send_order = lambda b: orders.append(b) or {"code": 1, "data": {"msgid": "m1"}}
        data = {"multi_color_box": [{"id": 0, "auto_feed": 1}]}
        self.assertTrue(self.account.order(52074, 1212, data))
        self.assertEqual(orders, [{"order_id": 1212, "printer_id": 52074, "project_id": 0, "data": data, "ams_info": None,
                                   "settings": None}])
        self.api.printers[0]["device_status"] = 2
        with self.assertRaises(cloud.CloudError):
            self.account.order(52074, 1212, data)
        self.api.printers = []
        with self.assertRaises(cloud.CloudError):
            self.account.order(52074, 1212, data)
        self.assertEqual(len(orders), 1)

    def test_an_ace_order_rereads_the_job(self):
        """The cloud view can be REST_EVERY seconds old: a print that started meanwhile refuses a load, an unload or a
        slot edit, as the LAN's live view would. Paused is fine (as on the LAN); drying runs during a print."""
        orders = []
        self.api.send_order = lambda b: orders.append(b) or {"code": 1}
        feed = {"multi_color_box": [{"id": 0, "feed_status": {"slot_index": 1, "type": 1}}]}
        self.api.projects = [{"id": 8, "printer_id": 52074, "print_status": 1, "pause": 0}]
        with self.assertRaises(cloud.CloudError):
            self.account.order(52074, 1208, feed)
        self.assertTrue(self.account.order(52074, 1207, {"multi_color_box": []}, during_job=True))
        self.api.projects[0]["pause"] = 1
        self.assertTrue(self.account.order(52074, 1208, feed))
        self.assertEqual([o["order_id"] for o in orders], [1207, 1208])

    def test_a_printer_file_delete_waits_for_no_job_at_all(self):
        """Deleting a file on the printer or its USB stick is refused while any job is on, paused included: the paused
        job's own file could go. ACE orders still pass a paused job."""
        orders = []
        self.api.send_order = lambda b: orders.append(b) or {"code": 1}
        self.api.projects = [{"id": 8, "printer_id": 52074, "print_status": 1, "pause": 1}]
        with self.assertRaises(cloud.CloudError):
            self.account.order(52074, 102, {"filename": "a.gcode"}, idle=True)
        self.assertEqual(orders, [])
        self.api.projects = []
        self.assertTrue(self.account.order(52074, 102, {"filename": "a.gcode"}, idle=True))
        self.assertEqual([o["order_id"] for o in orders], [102])

    def test_another_printer_is_never_used(self):
        self.api.printers = [dict(PRINTER, id=1, name="Other")]
        with self.assertRaises(cloud.CloudError) as e:
            self.account.start_print(52074, 5)
        self.assertIn("not on this Anycubic account", str(e.exception))

    def test_confirmed_stop_is_never_redirected_to_a_new_cloud_project(self):
        orders = []
        self.api.send_order = lambda b: orders.append(b) or {"code": 1}
        self.api.projects = [{"id": 8, "printer_id": 52074, "print_status": 1, "pause": 0}]
        with self.assertRaisesRegex(cloud.CloudError, "print changed"):
            self.account.control(52074, "stop", "7")
        self.assertEqual(orders, [])
        self.account.control(52074, "stop", "8")
        self.assertEqual(orders[0]["project_id"], 8)

    def test_controls_reread_the_job(self):
        orders = []
        self.api.send_order = lambda b: orders.append(b) or {"code": 1}
        with self.assertRaises(cloud.CloudError):
            self.account.control(52074, "stop")            # no job: nothing sent
        self.api.projects = [{"id": 9, "printer_id": 1, "print_status": 1, "pause": 0},
                             {"id": 8, "printer_id": 52074, "print_status": 1, "pause": 1}]
        with self.assertRaises(cloud.CloudError):
            self.account.control(52074, "pause")           # already paused
        self.account.control(52074, "resume")
        self.account.control(52074, "stop")
        self.assertEqual([(o["order_id"], o["project_id"]) for o in orders], [(3, 8), (4, 8)])

    def test_print_settings_go_to_the_job(self):
        """Order 6 (hass-anycubic_cloud _send_order_change_print_settings) names the job, re-read right before: none
        running or paused, nothing is sent. The light (1233) names the job when there is one, else 0."""
        orders = []
        self.api.send_order = lambda b: orders.append(b) or {"code": 1}
        settings = {"settings": {"fan_speed_pct": 50}}
        with self.assertRaises(cloud.CloudError) as e:
            self.account.job_order(52074, 6, settings)
        self.assertIn("only during a print", str(e.exception))
        self.api.projects = [{"id": 8, "printer_id": 52074, "print_status": 1, "pause": 1}]
        self.assertTrue(self.account.job_order(52074, 6, settings))
        self.assertTrue(self.account.job_order(52074, 1233, {"type": 3}, need_job=False))
        self.api.projects = []
        self.assertTrue(self.account.job_order(52074, 1233, {"type": 3}, need_job=False))
        self.assertEqual(orders, [
            {"order_id": 6, "printer_id": 52074, "project_id": 8, "data": settings, "ams_info": None, "settings": None},
            {"order_id": 1233, "printer_id": 52074, "project_id": 8, "data": {"type": 3}, "ams_info": None, "settings": None},
            {"order_id": 1233, "printer_id": 52074, "project_id": 0, "data": {"type": 3}, "ams_info": None, "settings": None}])

    def test_file_origin_is_kept_only_for_the_job_that_reported_it(self):
        state = kobra.State()
        state.connected = True
        job = {"id": 8, "print_status": 1, "gcode_name": "a.gcode"}
        for filetype, expected in ((2, "usb"), (1, "printer"), (0, "cloud")):
            state.apply("info/report", cloud.info_report(PRINTER, {**job, "filetype": filetype}))
            self.assertEqual(state.view()["job_place"], expected)
            state.apply("info/report", cloud.info_report(PRINTER, {**job, "pause": 1}))
            self.assertEqual(state.view()["job_place"], expected)
        state.apply("info/report", cloud.info_report(PRINTER, {**job, "id": 9}))
        self.assertEqual(state.view()["job_place"], "")

    def test_info_report(self):
        report = cloud.info_report(PRINTER, {"id": 8, "progress": 40, "remain_time": 30, "pause": 1, "gcode_name": "a.gcode"})
        s = kobra.State()
        s.connected = True
        s.apply("info/report", report)
        v = s.view()
        self.assertEqual((v["state"], v["progress"], v["filename"], v["printer_name"], v["firmware"]),
                         ("paused", 40, "a.gcode", "Shop K2", "3.1.5"))
        s.apply("info/report", cloud.info_report(PRINTER, None))
        self.assertEqual(s.view()["state"], "idle")


class ServiceCommands(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.svc = service.Service(lambda m: None, lambda m: None, cert_dir=self.dir, tls=lambda: None,
                                   camera_factory=FakeCamera, relay_factory=FakeCamera, spoolman_factory=FakeSpoolman)
        self.addCleanup(self.svc.close)
        self.api = FakeApi()

    def test_off_by_default(self):
        self.assertEqual(settings.DEFAULTS["cloud_enabled"], False)
        self.assertFalse(self.svc.cmd_cloud_state()["enabled"])
        with self.assertRaises(kobra.KobraError):
            self.svc.cmd_cloud_printers()
        with self.assertRaises(kobra.KobraError):
            self.svc.connection("cloud:1")      # no cloud connection while the cloud is off

    def test_settings_validation(self):
        self.assertEqual(settings.invalid({"cloud_printer": "52074", "cloud_enabled": True}), [])
        self.assertEqual(settings.invalid({"cloud_printer": "../x"}), ["cloud_printer"])
        self.assertEqual(settings.invalid({"cloud_printer": 5}), ["cloud_printer"])

    def test_sign_in_from_slicer_logs_and_list(self):
        self.svc.cloud = cloud.Account(os.path.join(self.dir, "cloud.json"), http=self.api)
        with mock.patch.object(cloud, "find_slicer_token", return_value=""):
            with self.assertRaises(kobra.KobraError) as e:
                self.svc.cmd_cloud_find()
            self.assertIn("No Anycubic sign-in was found", str(e.exception))
        with mock.patch.object(cloud, "find_slicer_token", side_effect=PermissionError):
            with self.assertRaises(kobra.KobraError) as e:
                self.svc.cmd_cloud_find()
            self.assertIn("did not allow reading", str(e.exception))
        with mock.patch.object(cloud, "find_slicer_token", return_value=ACCESS):
            self.assertEqual(self.svc.cmd_cloud_find(), {"email": "someone@example.com"})
        self.assertEqual(self.svc.cmd_cloud_printers(), [{"id": "52074", "name": "Shop K2", "model": "Anycubic Kobra 2 Pro",
                                                          "online": True, "printing": False}])
        self.assertTrue(self.svc.cmd_cloud_state()["signed_in"])
        self.svc.cmd_cloud_sign_out()
        self.assertFalse(self.svc.cmd_cloud_state()["signed_in"])


class CloudOpen(unittest.TestCase):
    """Neon review #13: CloudConnection._open had none of connection.Connection._open's care after connect: a _poll that
    raised left the account's MQTT session open, and one that dropped during the first poll was called connected."""

    class Inner:
        def __init__(self):
            self.connected, self.closed, self.client_id, self.last_rx = False, False, "", 0.0

        def connect(self):
            self.connected = True

        def close(self):
            self.closed, self.connected = True, False

    def open_with(self, poll):
        inners = []
        account = mock.Mock()
        account._fresh.return_value = {"name": "Shop K2"}
        account.mqtt_credentials.return_value = (kobra.Credentials("x", "u", "p", "dev", "20021"), "pcf_x")
        account.print_options.return_value = {}   # Account.print_options: {machine_type: options}, none listed here
        conn = cloud.CloudConnection("cloud:52074", account, lambda m: None, tls=lambda: None)
        with mock.patch.object(cloud.cloudlink, "LinkedPrinter", lambda *a, **k: inners.append(self.Inner()) or inners[-1]), \
                mock.patch.object(conn, "_poll", lambda initial=False: poll(inners[-1])):
            try:
                opened = conn._open()
            except RuntimeError:
                opened = "raised"
        return conn, inners[-1], opened

    def test_a_failing_first_poll_closes_the_session(self):
        def poll(inner):
            raise RuntimeError("a broken answer")
        conn, inner, opened = self.open_with(poll)
        self.assertEqual(opened, "raised")
        self.assertTrue(inner.closed)
        self.assertIsNone(conn.printer)
        self.assertFalse(conn.state.connected)

    def test_a_session_dropped_during_the_first_poll_is_not_connected(self):
        conn, inner, opened = self.open_with(lambda inner: inner.close())
        self.assertFalse(opened)
        self.assertFalse(conn.state.connected)
        self.assertFalse(conn._connected.is_set())
        self.assertTrue(inner.closed)
        self.assertIsNone(conn.printer)

    def test_a_sent_order_succeeds_whatever_the_status_refresh_does(self):
        """The order went out; the refresh after it (poll_now) failing, or the loop thread dropping the session (printer
        None) in the middle of it, must not turn the sent order into a failure the user retries."""
        account, logs = mock.Mock(), []
        account.identity = owner = object()
        conn = cloud.CloudConnection("cloud:52074", account, logs.append, tls=lambda: None)
        printer = cloud.CloudPrinter(conn, self.Inner())
        with mock.patch.object(conn, "_poll", side_effect=RuntimeError("a broken answer")):
            self.assertEqual(printer.pause_print(), {"state": "done", "code": 200})
        self.assertTrue(any("status refresh failed" in line for line in logs), logs)
        account.control.assert_called_once()

        class Vanishing(self.Inner):   # the loop thread sets conn.printer to None right after the check
            def __bool__(inner):
                conn.printer = None
                return True
        conn._owner = owner
        account._fresh.side_effect = kobra.KobraError("gone", code="gone")
        conn.printer = session = Vanishing()
        self.assertEqual(printer.stop_print(), {"state": "done", "code": 200})
        self.assertTrue(session.closed)

    def test_mqtt_refusals_share_the_renewal_cap(self):
        # the broker refusing the session (CONNACK 4/5) renewed it each time, outside Account.call's single flight and
        # without any limit: with another app signed in that is the same tug-of-war
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        api = FakeApi()
        account = cloud.Account(os.path.join(tmp, "cloud.json"), http=api)
        account.sign_in(ACCESS)
        account.clock = lambda: 1000.0
        conn = cloud.CloudConnection("cloud:52074", account, lambda m: None, tls=lambda: None)

        class Refused(self.Inner):
            def connect(self):
                raise kobra.KobraError("not authorized", code=5)
        with mock.patch.object(cloud.cloudlink, "LinkedPrinter", lambda *a, **k: Refused()), \
                mock.patch.object(cloud, "rsa_encrypt", lambda m: b"E" * 256):
            for _ in range(cloud.RENEW_LIMIT + 3):
                self.assertFalse(conn._open())
        # one renewal: the broker refusing the fresh session too (Kobra 4 Combo report, CONNACK 5 every time) is not a
        # stale token, so renewing again only burns the cap and blames another app; the connection waits for the user
        self.assertEqual(api.paths().count("/v3/public/loginWithAccessToken"), 1 + 1)
        self.assertTrue(conn.held)

    def refusing_account(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        api = FakeApi()
        account = cloud.Account(os.path.join(tmp, "cloud.json"), http=api)
        account.sign_in(ACCESS)
        account.clock = lambda: 1000.0
        return api, account

    def test_two_printers_of_one_account_renew_a_refused_session_once(self):
        # the renewal is the account's: a second printer refused on the session the first renewed to does not renew it
        # again (each renewal is a new sign-in that rotates the session)
        api, account = self.refusing_account()
        conns = [cloud.CloudConnection(h, account, lambda m: None, tls=lambda: None) for h in ("cloud:52074", "cloud:52075")]

        class Refused(self.Inner):
            def connect(self):
                raise kobra.KobraError("not authorized", code=5)
        with mock.patch.object(account, "_fresh", lambda pid: {"id": pid, "key": "k"}), \
                mock.patch.object(cloud.cloudlink, "LinkedPrinter", lambda *a, **k: Refused()), \
                mock.patch.object(cloud, "rsa_encrypt", lambda m: b"E" * 256):
            for _ in range(3):
                for conn in conns:
                    conn._open()
        self.assertEqual(api.paths().count("/v3/public/loginWithAccessToken"), 1 + 1)
        self.assertTrue(all(c.held for c in conns))
        self.assertTrue(all("(code 5)" in c.error for c in conns))

    def test_a_renewed_session_that_worked_may_be_renewed_again_later(self):
        conn, inner, opened = self.open_with(lambda inner: None)
        conn.account.broker_renewed = "T1"
        conn._open()
        self.assertIsNone(conn.account.broker_renewed, "a working session clears it: a later refusal renews once more")

    def test_an_account_without_an_email_says_so_instead_of_asking_the_broker(self):
        _, account = self.refusing_account()
        account._data["email"] = ""
        with self.assertRaises(cloud.CloudError) as e:
            account.mqtt_login()
        self.assertEqual(e.exception.code, "signed_out")
        self.assertIn("gave no email address", str(e.exception))

    def test_a_good_first_poll_connects(self):
        conn, inner, opened = self.open_with(lambda inner: None)
        self.assertTrue(opened)
        self.assertTrue(conn.state.connected)
        self.assertFalse(inner.closed)


class CloudConnectionTests(unittest.TestCase):
    """CloudConnection against FakeKobra as the broker (plain TCP, fixed login)."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.fake = FakeKobra().start()
        self.addCleanup(self.fake.stop)
        self.fake.mode_id, self.fake.device_id = "20021", PRINTER["key"]
        self.fake.username, self.fake.password = "user|pcf|someone@example.com|x", "pw"
        patcher = mock.patch.object(cloud, "mqtt_login", lambda token, email, key="": ("pcf_x", self.fake.username, self.fake.password))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.api = FakeApi()
        self.account = cloud.Account(os.path.join(self.dir, "cloud.json"), http=self.api, sleep=lambda s: None)
        self.account.sign_in(ACCESS)
        self.published = []
        self.svc = service.Service(self.published.append, lambda m: None, cert_dir=self.dir, tls=lambda: None,
                                   camera_factory=FakeCamera, relay_factory=FakeCamera, spoolman_factory=FakeSpoolman)
        self.addCleanup(self.svc.close)
        self.svc.cloud = self.account
        self.svc.cloud_connection = lambda host: cloud.CloudConnection(host, self.account, lambda m: None, tls=lambda: None,
                                                                       mqtt_host=self.fake.host, mqtt_port=self.fake.mqtt_port)
        self.svc.set_target(service.Target("cloud:52074"))
        self.conn = self.svc.connections["cloud:52074"]
        wait(lambda: self.conn.connected)

    def run_cmd(self, cmd, **args):
        rid = "r%s%f" % (cmd, time.monotonic())
        self.svc.submit(rid, cmd, args, self.svc.generation)
        return wait(lambda: next((m for m in self.published if m.get("type") == "reply" and m.get("id") == rid), None))

    def test_status_and_capabilities(self):
        self.assertEqual(self.fake.client_ids[-1], "pcf_x")
        self.assertIn("anycubic/anycubicCloud/v1/+/public/20021/%s/#" % PRINTER["key"], self.fake.subscriptions)
        data, _ = service.status_data(self.conn.view())
        self.assertEqual((data["transport"], data["model"], data["printer_name"], data["state"]),
                         ("cloud", "Anycubic Kobra 2 Pro", "Shop K2", "idle"))
        self.assertEqual(data["upload_url"], "")
        self.assertEqual(data["limits"], {"nozzle_max": 260, "bed_max": 110, "chamber_max": 0})
        self.assertFalse(data["can"]["heat"] or data["can"]["move"] or data["can"]["dry"])   # dry: off until confirmed
        self.assertTrue(data["can"]["print"] and data["can"]["feed"])
        self.assertEqual(self.fake.requests, [])   # nothing published on the cloud broker
        self.fake.report("print/report", {"type": "print", "action": "start", "state": "printing",
                                          "data": {"taskid": "8", "filename": "a.gcode", "progress": 12}})
        wait(lambda: self.conn.view()["progress"] == 12)

    def test_print_settings_and_drying_are_off_until_confirmed(self):
        """cloud.PRINT_SETTINGS_ENABLED and cloud.DRYING_ENABLED off: no order 6 and no drying start, even during a
        print; each says why. Stopping a drying, the ACE and the light still go."""
        orders = []
        self.api.send_order = lambda b: orders.append(b) or {"code": 1}
        self.api.projects = [{"id": 8, "printer_id": 52074, "print_status": 1, "pause": 0, "progress": 5}]
        self.conn.poll_now()
        wait(lambda: self.conn.view()["state"] == "printing")
        data, _ = service.status_data(self.conn.view())
        self.assertFalse(data["can"]["heat"] or data["can"]["dry"])
        self.assertEqual(data["unconfirmed"], ["heat", "dry"])
        off = ("over Anycubic Cloud, temperature, fan and speed changes are off until they are confirmed on a real "
               "printer; nothing was sent")
        self.assertEqual(self.run_cmd("set_temp", nozzle=200)["error"], off)
        self.assertEqual(self.run_cmd("set_fan", pct=40)["error"], off)
        self.assertEqual(self.run_cmd("set_speed", mode=3)["error"], off)
        unit = data["ace_units"][0]["id"] if data["ace_units"] else 0
        reply = self.run_cmd("dry_start", aces=[unit], temp=50, minutes=240)
        self.assertIn("ACE drying is off until it is confirmed on a real printer; nothing was sent", reply["error"])
        self.assertTrue(self.run_cmd("set_light", on=True)["result"])
        self.assertEqual([o["order_id"] for o in orders], [1233])
        self.assertEqual(self.fake.requests, [])

    @mock.patch.object(cloud, "PRINT_SETTINGS_ENABLED", True)
    def test_idle_heat_refused_light_is_an_order(self):
        orders = []
        self.api.send_order = lambda b: orders.append(b) or {"code": 1}
        self.assertIn("only during a print", self.run_cmd("set_temp", nozzle=200)["error"])
        self.assertIn("only during a print", self.run_cmd("set_fan", pct=40)["error"])
        self.assertTrue(self.run_cmd("set_light", on=True)["result"])
        self.assertTrue(self.run_cmd("set_light", on=False)["result"])
        # type 3, the camera light, as the LAN sends it (kobra.Printer.set_light); UNVERIFIED over the cloud
        self.assertEqual([(o["order_id"], o["project_id"], o["data"]) for o in orders],
                         [(1233, 0, {"type": 3, "status": 1, "brightness": 100}), (1233, 0, {"type": 3, "status": 0, "brightness": 0})])
        self.assertEqual(self.fake.requests, [])

    @mock.patch.object(cloud, "PRINT_SETTINGS_ENABLED", True)
    def test_temperatures_fan_and_speed_during_a_print(self):
        orders = []
        self.api.send_order = lambda b: orders.append(b) or {"code": 1}
        self.api.projects = [{"id": 8, "printer_id": 52074, "print_status": 1, "pause": 0, "progress": 5}]
        self.conn.poll_now()
        wait(lambda: self.conn.view()["state"] == "printing")
        data, _ = service.status_data(self.conn.view())
        self.assertTrue(data["can"]["heat"] and not data["can"]["move"])
        self.assertEqual(self.run_cmd("set_temp", nozzle=999, bed=60)["result"], {"nozzle": 260, "bed": 60})
        self.assertTrue(self.run_cmd("set_fan", pct=40)["result"])
        self.assertTrue(self.run_cmd("set_speed", mode=3)["result"])
        self.assertEqual([(o["order_id"], o["project_id"], o["data"]) for o in orders], [
            (6, 8, {"settings": {"target_nozzle_temp": 260, "target_hotbed_temp": 60}}),
            (6, 8, {"settings": {"fan_speed_pct": 40}}), (6, 8, {"settings": {"print_speed_mode": 3}})])
        self.assertTrue(self.conn.printer.set_printing_temperature("8", chamber=50.4))
        self.assertEqual(orders[-1]["data"], {"settings": {"target_chamber_temp": 50}})
        orders.pop()
        self.api.projects = []   # the job ended meanwhile: the fresh look refuses, nothing is sent
        self.assertIn("only during a print", self.run_cmd("set_fan", pct=10)["error"])
        self.assertEqual(len(orders), 3)
        self.assertEqual(self.fake.requests, [])

    APP_TOPIC = "anycubic/anycubicCloud/v1/printer/app/20021/%s/file/report" % PRINTER["key"]

    def printer_files(self, records, delay=0.05):
        """Orders 101/103 answered as hass-anycubic_cloud reads them: file/report listUdisk/listLocal, state done,
        data.records, on the account's MQTT (printer/app topic)."""
        self.orders = []

        def send(body):
            self.orders.append(body)
            action = {101: "listUdisk", 103: "listLocal"}.get(body["order_id"])
            if action and records is not None:
                raw = json.dumps({"type": "file", "action": action, "state": "done", "code": 200, "msgid": "x",
                                  "data": {"records": records}}).encode()
                threading.Timer(delay, self.fake.publish_raw, (self.APP_TOPIC, raw)).start()
            return {"code": 1, "data": {"msgid": "m"}}
        self.api.send_order = send

    def test_printer_and_usb_files(self):
        self.printer_files([{"filename": "old.gcode", "size": 10, "timestamp": 1764600000000, "is_dir": False},
                            {"filename": "new.gcode", "size": 20, "timestamp": 1764700000000, "is_dir": False},
                            {"filename": "models", "is_dir": True}])
        files = self.run_cmd("files", place="printer")["result"]["files"]
        self.assertEqual([(f["name"], f["size"], f["timestamp"]) for f in files], [("new.gcode", 20, 1764700000), ("old.gcode", 10, 1764600000)])
        self.assertIn(self.APP_TOPIC.rsplit("/", 2)[0] + "/#", self.fake.subscriptions)   # hass-anycubic_cloud's topic
        self.assertEqual([(o["order_id"], o["project_id"]) for o in self.orders], [(103, 0)])
        self.assertEqual(self.run_cmd("files", place="usb")["result"]["files"][0]["name"], "new.gcode")
        self.assertEqual(self.orders[-1]["order_id"], 101)
        self.assertIn("not a file place", self.run_cmd("files", place="sd")["error"])
        self.assertEqual(self.fake.requests, [])   # nothing published on the broker: orders are REST

    def test_printer_file_delete_and_print(self):
        self.with_ace()
        self.printer_files([{"filename": "a.gcode", "size": 10, "timestamp": 1764600000, "is_dir": False}])
        self.run_cmd("file_delete", names=["a.gcode"], place="usb")
        self.assertEqual([(o["order_id"], o["data"]) for o in self.orders][:1],
                         [(102, {"filename": "a.gcode", "filetype": -1, "path": "/"})])
        self.assertEqual(self.orders[-1]["order_id"], 101)   # the list read again
        self.assertEqual(self.run_cmd("file_print", name="a.gcode", place="printer")["result"], {"started": "a.gcode"})
        start = self.orders[-1]
        self.assertEqual((start["order_id"], start["project_id"]), (1, 0))
        self.assertEqual({k: start["data"][k] for k in ("filetype", "filename", "filepath")},
                         {"filetype": 1, "filename": "a.gcode", "filepath": "/"})
        self.assertTrue(start["ams_info"]["use_ams"] and start["ams_info"]["ams_box_mapping"])
        self.assertIn("not on the printer", self.run_cmd("file_print", name="gone.gcode", place="usb")["error"])

    def test_cloud_file_print_carries_only_the_listed_options(self):
        """GitHub #235: a cloud order carries the options GET /v2/device/getPrintOption lists for the printer's model,
        whatever a page asked for, as Anycubic Slicer Next 2.0.0.7 does; none before that answer (FakeApi refuses it at
        first) or for a model it leaves out (KBR-008 still holds there)."""
        self.with_ace()
        self.printer_files([{"filename": "a.gcode", "size": 10, "timestamp": 1764600000, "is_dir": False}])
        ask = dict(auto_leveling=True, vibration_compensation=True, flow_calibration=True, timelapse=True)
        self.run_cmd("file_print", name="a.gcode", place="printer", **ask)
        self.assertEqual(self.orders[-1]["data"]["task_settings"], {"ai_detect": 0, "camera_timelapse": 0})
        self.assertFalse(any(service.status_data(self.conn.view())[0]["features"].get(f) for f in cloud.CLOUD_PRINT_OPTIONS.values()))
        self.api.answers[cloud.PRINT_OPTIONS_PATH] = {"code": 1, "data": [
            {"machine_type": 20021, "name": "Kobra 2 Pro", "option": [{"name": "auto_leveling"}, {"name": "camera_timelapse"}]}]}
        self.conn._options_at = 0.0   # the retry after the refusal, now
        self.conn.poll_now()
        self.assertEqual(self.conn.cloud_options, frozenset({"auto_leveling", "camera_timelapse"}))
        self.run_cmd("file_print", name="a.gcode", place="printer", **ask)
        self.assertEqual(self.orders[-1]["data"]["task_settings"], {"ai_detect": 0, "camera_timelapse": 1, "auto_leveling": 1})
        self.run_cmd("file_print", name="a.gcode", place="printer", auto_leveling=False, timelapse=False)
        self.assertEqual(self.orders[-1]["data"]["task_settings"], {"ai_detect": 0, "camera_timelapse": 0, "auto_leveling": 0})

    def test_no_printer_file_delete_during_a_paused_job(self):
        self.printer_files([{"filename": "a.gcode", "size": 10, "timestamp": 1764600000, "is_dir": False}])
        self.api.projects = [{"id": 8, "printer_id": 52074, "print_status": 1, "pause": 1}]
        self.assertIn("error", self.run_cmd("file_delete", names=["a.gcode"], place="usb"))
        self.assertNotIn(102, [o["order_id"] for o in self.orders])

    def test_unknown_attributes_are_not_commands(self):
        """getattr(printer, "places", ()) and friends: only kobra.Printer's methods are refused commands."""
        printer = self.conn.printer
        self.assertIsNone(getattr(printer, "no_such_thing", None))
        with self.assertRaises(cloud.CloudError):
            printer.move_axis(1, 1, 10)   # a kobra.Printer command the cloud has no order for

    def test_printer_files_without_an_answer(self):
        self.printer_files(None)
        with mock.patch.object(cloud, "FILE_LIST_WAIT", 0.3):
            self.assertIn("file list", self.run_cmd("files", place="printer")["error"])

    def test_print_job_uploads_then_orders(self):
        orders = []
        self.api.send_order = lambda b: orders.append(b) or {"code": 1}
        path = os.path.join(self.dir, "plate.gcode")
        with open(path, "wb") as f:
            f.write(b"G28\nG1 X10\n")
        self.svc.print_job("cloud:52074", path, name="plate.gcode")
        self.assertEqual(self.api.puts[0]["data"], b"G28\nG1 X10\n")
        self.assertEqual([(o["order_id"], o["data"]["file_id"]) for o in orders], [(1, 101639520)])

    def with_ace(self):
        slot = lambda i, **o: {"index": i, "type": "PLA", "color": [229, 72, 77], "status": 5, "consumables_percent": 0, **o}  # noqa: E731
        box = {"id": 0, "status": 1, "model_id": 40002, "auto_feed": 0, "loaded_slot": -1,
               "feed_status": {"code": 200, "type": -1, "current_status": -1, "slot_index": -1},
               "drying_status": {"status": 0, "target_temp": 0, "duration": 0, "remain_time": 0},
               "slots": [slot(0), slot(1, type="PETG", color=[1, 2, 3]), slot(2, status=0), slot(3, status=0)]}
        self.api.answers["/v2/printer/info?id=52074"] = {"code": 1, "data": {"multi_color_box": box}}
        self.conn.poll_now()
        wait(lambda: self.conn.view()["multi_color_box"])
        self.orders = []
        self.api.send_order = lambda b: self.orders.append(b) or {"code": 1, "data": {"msgid": "m"}}

    @mock.patch.object(cloud, "DRYING_ENABLED", True)
    def test_ace_commands_are_orders(self):
        self.with_ace()
        data, _ = service.status_data(self.conn.view())
        self.assertEqual([s["percent"] for s in data["slots"]][:2], [None, None])   # the cloud gives no remaining
        g = {s["index"]: s["global_index"] for s in data["slots"] if s["box_id"] == 0}
        for cmd, args in (("slot_feed", {"slot": g[1]}), ("slot_retract", {"slot": g[1]}),
                          ("slot_set", {"slot": g[0], "type": "PETG", "colour": "#102030"}), ("auto_feed", {"ace": 0, "on": True}),
                          ("dry_start", {"aces": [0], "temp": 50, "minutes": 240}), ("dry_stop", {"aces": [0]})):
            self.assertTrue(self.run_cmd(cmd, **args).get("result"), cmd)
        self.assertEqual([o["order_id"] for o in self.orders], [1208, 1208, 1211, 1212, 1207, 1207])
        self.assertEqual(self.orders[0]["data"], {"multi_color_box": [{"id": 0, "feed_status": {"slot_index": 1, "type": 1}}]})
        self.assertEqual(self.orders[2]["data"]["multi_color_box"][0]["slots"], [{"index": 0, "type": "PETG", "color": [16, 32, 48]}])
        self.assertEqual(self.orders[4]["data"]["multi_color_box"][0]["drying_status"],
                         {"duration": 240, "remain_time": None, "status": 1, "target_temp": 50})
        self.assertEqual(self.fake.requests, [])   # nothing published on the cloud broker

    @mock.patch.object(cloud, "DRYING_ENABLED", True)
    def test_feeding_waits_for_the_print_drying_does_not(self):
        self.with_ace()
        self.api.projects = [{"id": 8, "printer_id": 52074, "print_status": 1, "pause": 0, "progress": 5}]
        self.conn.poll_now()
        wait(lambda: self.conn.view()["state"] == "printing")
        self.assertIn("not possible while the printer is", self.run_cmd("slot_feed", slot=1)["error"])
        self.assertIn("not available over Anycubic Cloud", self.run_cmd("home")["error"])
        self.assertTrue(self.run_cmd("dry_start", aces=[0], temp=50, minutes=60)["result"])
        self.assertEqual([o["order_id"] for o in self.orders], [1207])

    def test_no_feed_acknowledgement_goes_over_the_cloud(self):
        """A finished load (feed_status 10/11, from here, the touchscreen or Anycubic's app) is acknowledged with feed
        type 3 on the LAN; over the cloud that order is unconfirmed, so it is never sent by itself."""
        self.with_ace()
        view = {**self.conn.view(), "multi_color_box": [{"id": 0, "feed_status": {"current_status": 10, "slot_index": 1}}]}
        with mock.patch.object(service, "FEED_ACK_DELAY", 0.0):
            self.svc._feed_ack(self.conn, view)
            self.svc._feed_ack(self.conn, view)
        self.assertEqual(self.orders, [])

    def test_auto_feed_follows_the_feed_gate(self):
        self.with_ace()
        self.api.projects = [{"id": 8, "printer_id": 52074, "print_status": 1, "pause": 0, "progress": 5}]
        self.conn.poll_now()
        wait(lambda: self.conn.view()["state"] == "printing")
        self.assertIn("not possible while the printer is", self.run_cmd("auto_feed", ace=0, on=True)["error"])
        self.assertTrue(self.run_cmd("dry_stop", aces=[0])["result"])   # stopping the heat is always allowed
        self.assertEqual([o["order_id"] for o in self.orders], [1207])

    def test_print_with_ace_mapping(self):
        """Kobra Control's own Print (jobs.print_job) and the Files tab's print over the cloud carry the ACE mapping."""
        self.with_ace()
        path = os.path.join(self.dir, "plate.gcode")
        with open(path, "wb") as f:
            f.write(b"G28\n")
        data, _ = service.status_data(self.conn.view())
        tray = next(s["tray"] for s in data["slots"] if s["box_id"] == 0 and s["index"] == 1)
        self.svc.print_job("cloud:52074", path, name="plate.gcode", tray_ids=[tray], filaments=[{"colour": "#010203", "type": "PETG"}])
        ams = self.orders[-1]["ams_info"]
        self.assertEqual((self.orders[-1]["order_id"], ams["use_ams"], len(ams["ams_box_mapping"])), (1, True, 1))
        self.assertEqual(ams["ams_box_mapping"][0]["ams_index"], 1)
        self.api.answers["/work/index/files"] = {"code": 1, "data": [{"id": 11, "old_filename": "cover.gcode", "size": 9, "time": 5}]}
        self.assertEqual(self.print_listed("cover.gcode")["result"], {"started": "cover.gcode"})
        self.assertEqual(self.orders[-1]["data"]["file_id"], 11)
        self.assertTrue(self.orders[-1]["ams_info"]["use_ams"] and self.orders[-1]["ams_info"]["ams_box_mapping"])

    def print_listed(self, name):
        row = next(f for f in self.run_cmd("files")["result"]["files"] if f["name"] == name)
        return self.run_cmd("file_print", name=name, revision=[row["size"], row["timestamp"], row["cloud_ref"]])

    def upload_plate(self):
        self.orders = []
        self.api.send_order = lambda b: self.orders.append(b) or {"code": 1}
        path = os.path.join(self.dir, "plate.gcode")
        with open(path, "wb") as f:
            f.write(b"G28\n")
        self.svc.bridge_upload(path, "plate.gcode", 1, True, {})
        return self.svc.bridge_pending_for("cloud:52074")["id"]

    def test_a_listing_never_swaps_an_older_namesake_in_for_the_upload(self):
        """Review r1 (Gemini, GPT): listing the cloud storage between an upload and its print replaced the upload's id
        with an older file of the same name, which was printed instead."""
        pending = self.upload_plate()
        self.api.answers["/work/index/files"] = {"code": 1, "data": [{"id": 11, "old_filename": "plate.gcode", "size": 4, "time": 5}]}
        self.assertEqual([f["name"] for f in self.run_cmd("files")["result"]["files"]], ["plate.gcode"])
        self.assertEqual(self.run_cmd("bridge_start", id=pending)["result"], {"started": "plate.gcode"})
        self.assertEqual(self.orders[-1]["data"]["file_id"], 101639520)
        self.assertFalse(self.conn.printer.uploaded("plate.gcode"))   # printed: the listing's file from now on
        self.print_listed("plate.gcode")
        self.assertEqual(self.orders[-1]["data"]["file_id"], 11)

    def test_a_missing_temporary_upload_never_prints_a_same_size_cloud_namesake(self):
        pending = self.upload_plate()
        self.conn.cloud_uploads.clear()   # the original session or upload expired
        self.api.answers["/work/index/files"] = {"code": 1, "data": [{"id": 11, "old_filename": "plate.gcode",
                                                                     "size": 4, "time": 5}]}
        self.assertIn("error", self.run_cmd("bridge_start", id=pending))
        self.assertEqual(self.orders, [])
        self.assertIsNone(self.svc.bridge_pending_for("cloud:52074"))

    def test_the_bridge_starts_a_temporary_upload_the_list_does_not_show(self):
        """Review r1 (Gemini): Upload and Print over the cloud checked the pending file against the storage list, which
        leaves out temporary uploads, so Start always refused."""
        pending = self.upload_plate()
        self.assertEqual(self.run_cmd("bridge_start", id=pending)["result"], {"started": "plate.gcode"})
        self.assertEqual(self.orders[-1]["data"]["file_id"], 101639520)
        self.assertNotIn("/work/index/files", [c["path"] for c in self.api.calls])
        self.assertEqual(self.svc.bridge_pending, {})

    def test_an_upload_never_printed_stops_counting_after_a_while(self):
        """Code review: an upload whose pending print was cancelled stayed what every later print of that name started."""
        self.upload_plate()
        self.api.answers["/work/index/files"] = {"code": 1, "data": [{"id": 11, "old_filename": "plate.gcode", "size": 4, "time": 5}]}
        later = time.monotonic() + cloud.UPLOAD_TTL + 1
        with mock.patch.object(cloud.time, "monotonic", lambda: later):
            self.assertFalse(self.conn.printer.uploaded("plate.gcode"))
        self.print_listed("plate.gcode")
        self.assertEqual(self.orders[-1]["data"]["file_id"], 11)

    def test_files_print_never_starts_a_cancelled_upload(self):
        """Review r3 (GPT): a temporary upload whose pending print was cancelled overrode the namesake picked in Files."""
        pending = self.upload_plate()
        self.run_cmd("bridge_cancel", id=pending)
        self.api.answers["/work/index/files"] = {"code": 1, "data": [{"id": 11, "old_filename": "plate.gcode", "size": 4, "time": 5}]}
        self.assertEqual(self.print_listed("plate.gcode")["result"], {"started": "plate.gcode"})
        self.assertEqual(self.orders[-1]["data"]["file_id"], 11)
        self.assertTrue(self.conn.printer.uploaded("plate.gcode"))   # a print picked in Files changes no upload

    def test_a_kept_upload_is_a_listed_file_and_deleting_it_forgets_it(self):
        """Review r3 (Gemini): Send / Upload only (kept) stayed a pending upload, so after Files deleted it a print of
        that name sent the deleted id instead of the namesake still listed."""
        self.orders = []
        self.api.send_order = lambda b: self.orders.append(b) or {"code": 1}
        path = os.path.join(self.dir, "plate.gcode")
        with open(path, "wb") as f:
            f.write(b"G28\n")
        self.conn.printer.upload("plate.gcode", path, "cloud", size=4, keep=True)
        self.assertFalse(self.conn.printer.uploaded("plate.gcode"))
        self.api.answers["/work/index/delFiles"] = {"code": 1, "data": None}
        self.api.answers["/work/index/files"] = {"code": 1, "data": [
            {"id": 101639520, "old_filename": "plate.gcode", "size": 4, "time": 9}]}
        row = self.run_cmd("files")["result"]["files"][0]
        self.conn.printer.delete_files(["plate.gcode"], cloud_refs={"plate.gcode": row["cloud_ref"]})
        self.assertEqual(self.api.calls[-1]["body"], {"idArr": [101639520]})
        self.api.answers["/work/index/files"] = {"code": 1, "data": [{"id": 10, "old_filename": "plate.gcode", "size": 4, "time": 5}]}
        self.print_listed("plate.gcode")
        self.assertEqual(self.orders[-1]["data"]["file_id"], 10)

    def test_send_stores_a_normal_file_and_print_a_temporary_one(self):
        """Review r2 (Gemini): Send and Upload only uploaded a temporary file, which the storage list never shows, so
        "start it from Files" could not be done. A file printed right away stays temporary."""
        path = os.path.join(self.dir, "plate.gcode")
        with open(path, "wb") as f:
            f.write(b"G28\n")
        self.svc.send_file("cloud:52074", path, "kept")
        self.svc.bridge_upload(path, "pending.gcode", 1, True, {})
        locks = [c["body"] for c in self.api.calls if c["path"].endswith("/lockStorageSpace")]
        self.assertEqual([(b["name"], b["is_temp_file"]) for b in locks], [("kept.gcode", 0), ("pending.gcode", 1)])

    def test_a_name_used_twice_lists_and_targets_the_newest(self):
        """Review r1 (GPT): two stored files with one name were two rows, and both rows printed or deleted the newest."""
        self.orders = []
        self.api.send_order = lambda b: self.orders.append(b) or {"code": 1}
        self.api.answers["/work/index/files"] = {"code": 1, "data": [
            {"id": 11, "old_filename": "a.gcode", "size": 4, "time": 5}, {"id": 12, "old_filename": "a.gcode", "size": 6, "time": 9}]}
        rows = self.run_cmd("files")["result"]["files"]
        self.assertEqual([(r["name"], r["size"]) for r in rows], [("a.gcode", 6)])
        self.print_listed("a.gcode")
        self.assertEqual(self.orders[-1]["data"]["file_id"], 12)

    def test_a_long_print_behind_many_newer_jobs_is_still_found(self):
        """Review r2 (GPT): only the account's 20 newest jobs were read, so a long print behind 20 short ones on other
        printers showed as idle and Pause/Stop said there was no job."""
        done = [{"id": 100 + i, "printer_id": 1, "print_status": 2} for i in range(25)]
        self.api.projects = done + [{"id": 8, "printer_id": 52074, "print_status": 1, "pause": 0, "progress": 5}]
        self.conn.poll_now()
        wait(lambda: self.conn.view()["state"] == "printing")
        self.assertEqual(self.account.active_project(52074)["id"], 8)

    def test_the_spool_holder_material_is_kept_over_the_cloud_too(self):
        """Review r2 (GPT): a cloud printer without an ACE could not keep its holder's material: the serial was read
        from creds, which the cloud printer did not have, so every save said "has not said its serial number yet"."""
        self.assertTrue(self.svc.call("cloud:52074", "slot_set", slot=0, type="petg", colour="#00ff00"))
        held = {"type": "PETG", "color": [0, 255, 0]}
        self.assertEqual(self.svc.holders.get(PRINTER["key"]), held)
        self.assertEqual(self.conn.view()["holder"], held)

    def test_pause_is_an_order_after_a_fresh_look(self):
        orders = []
        self.api.send_order = lambda b: orders.append(b) or {"code": 1}
        self.api.projects = [{"id": 8, "printer_id": 52074, "print_status": 1, "pause": 0, "progress": 5}]
        self.conn.poll_now()
        wait(lambda: self.conn.view()["state"] == "printing")
        self.assertTrue(self.run_cmd("pause")["result"])
        self.assertEqual([(o["order_id"], o["project_id"]) for o in orders], [(2, 8)])

    def test_stale_token_is_renewed(self):
        logins = len([c for c in self.api.calls if c["path"] == "/v3/public/loginWithAccessToken"])
        self.fake.connack_code = 5
        self.conn.printer.close()
        wait(lambda: len([c for c in self.api.calls if c["path"] == "/v3/public/loginWithAccessToken"]) > logins)

    def test_a_transient_rest_failure_keeps_mqtt(self):
        # one REST poll that timed out or got a 5xx page closed the healthy MQTT session; the next poll reads again
        inner, http = self.conn.printer.inner, self.account.http
        def flaky(method, host, path, headers, body=None, timeout=30, **kw):
            if path.endswith("/work/printer/getPrinters"):
                raise cloud.CloudError("Anycubic Cloud not reachable (timed out)", code="unreachable")
            return http(method, host, path, headers, body, timeout, **kw)
        for bad in (flaky, lambda *a, **k: (502, b"<html>Bad Gateway</html>")):
            self.account.http = bad
            self.conn.poll_now()
            self.assertTrue(self.conn.connected, "MQTT stays up")
            self.assertIs(self.conn.printer.inner, inner, "the same session")
        self.account.http = http
        self.api.answers["/work/printer/getPrinters"] = {"code": 10001, "msg": "expired"}
        self.api.answers["/v3/public/loginWithAccessToken"] = {"code": 0, "msg": "token invalid"}
        self.conn.poll_now()   # a session the cloud ended for good does end it
        wait(lambda: inner.connected is False)
        self.assertTrue(self.account.expired)

    def test_signing_out_or_turning_the_cloud_off_stops_its_connections(self):
        conn = self.conn
        self.svc.cmd_cloud_sign_out()
        self.assertNotIn("cloud:52074", self.svc.connections)
        wait(lambda: conn._stop.is_set() and not conn.connected)
        self.account.sign_in(ACCESS)
        self.svc.set_target(service.Target("cloud:52074"), retry=True)
        again = self.svc.connections["cloud:52074"]
        wait(lambda: again.connected)
        self.svc.stop_cloud()   # plugin.sync_cloud when Settings turn Anycubic Cloud off
        self.assertNotIn("cloud:52074", self.svc.connections)
        wait(lambda: again._stop.is_set() and not again.connected)

    def test_signing_in_again_reconnects_the_printer_in_use(self):
        """Review r2 (Gemini): after Sign out and Sign in the selected cloud printer stayed without a session (and the
        Dashboard without an offline message) until another printer was picked or OrcaSlicer restarted."""
        self.svc.cmd_cloud_sign_out()
        self.published.clear()
        self.svc._push_status(self.svc.target, self.svc.generation)
        offline = [m for m in self.published if m.get("type") == "offline"]
        self.assertTrue(offline and "not signed in" in offline[-1]["error"])
        self.svc.cmd_cloud_sign_in(ACCESS)
        again = self.svc.connections.get("cloud:52074")
        self.assertIsNotNone(again)
        wait(lambda: again.connected)

    def test_a_session_the_poll_ends_shows_as_not_connected_at_once(self):
        """Review r1 (Gemini): a poll that found the printer offline closed the session without telling anyone, so the
        page showed it connected, with its controls on, for the whole reconnect backoff."""
        self.api.printers[0]["device_status"] = 2
        self.conn.poll_now()
        self.assertFalse(self.conn.view()["connected"])
        self.assertIn("offline on Anycubic Cloud", self.conn.error)

    def test_offline_printer_is_an_error(self):
        self.api.printers[0]["device_status"] = 2
        self.conn.poll_now()
        wait(lambda: "offline on Anycubic Cloud" in self.conn.error)


if __name__ == "__main__":
    unittest.main()
