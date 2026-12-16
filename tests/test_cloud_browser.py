"""Anycubic Cloud sign-in without Anycubic Slicer Next: the browser signs in at Anycubic's page (Casdoor, Slicer Next's
client id, the registered https://login redirect); the address it ends on is pasted; its code goes to the workbench's
getoauthToken and the account token to loginWithAccessToken. Fake API only, nothing reaches Anycubic.
Run: python3 -m unittest tests/test_cloud_browser.py -v"""

import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.parse
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import cloud  # noqa: E402
import guide  # noqa: E402
import kobra  # noqa: E402
import service  # noqa: E402
import settings  # noqa: E402
from test_cloud import ACCESS, FakeApi, jwt  # noqa: E402
from test_cloud_printers import FakeAccount  # noqa: E402
from test_service import FakeCamera, FakeSpoolman  # noqa: E402

CODE = "1b2c3d4e5f60718293a4"
OAUTH = "/v3/public/getoauthToken?code=" + CODE
REFRESH = "refresh-" + "r" * 30


def granted(**data):
    return {"code": 1, "msg": "ok", "data": {"token_type": "Bearer", "scope": "read", "expires": 7776000,
                                             "refresh_token": REFRESH, **data}}


class BrowserSignIn(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.api, self.logs = FakeApi(), []
        self.api.answers[OAUTH] = granted(access_token=ACCESS, id_token=ACCESS)
        self.path = os.path.join(self.dir, "cloud.json")
        self.account = cloud.Account(self.path, self.logs.append, http=self.api, sleep=lambda s: None)

    def landed(self, code=CODE, state=None):
        """The address the browser ends on after signing in."""
        return "https://login/?code=%s&state=%s" % (code, self.account.login_state if state is None else state)

    def test_login_url_is_anycubic_casdoor_with_the_registered_redirect(self):
        parts = urllib.parse.urlsplit(self.account.login_url())
        self.assertEqual((parts.scheme, parts.hostname, parts.path), ("https", "uc.makeronline.com", "/login/oauth/authorize"))
        query = dict(urllib.parse.parse_qsl(parts.query))
        self.assertEqual(query, {"client_id": "b269a3136d26ac6488bb", "response_type": "code", "redirect_uri": "https://login",
                                 "scope": "read", "state": self.account.login_state})
        self.assertGreaterEqual(len(self.account.login_state), 16)
        other = cloud.Account(os.path.join(self.dir, "o.json"), http=self.api)
        self.assertNotEqual(other.login_state, self.account.login_state)

    def test_the_pasted_address_signs_in_and_keeps_no_code_or_refresh_token(self):
        self.assertEqual(self.account.sign_in(self.landed()), "someone@example.com")
        oauth, login = self.api.calls[0], self.api.calls[1]
        self.assertEqual((oauth["method"], oauth["path"], oauth["body"]), ("GET", OAUTH, None))
        self.assertNotIn("XX-Token", oauth["headers"])
        self.assertEqual(oauth["headers"]["XX-Device-Type"], "pcf")
        self.assertEqual(login["path"], "/v3/public/loginWithAccessToken")
        self.assertEqual(login["body"]["access_token"], ACCESS)
        self.assertTrue(self.account.signed_in)
        with open(self.path, encoding="utf-8") as f:
            stored = f.read()
        self.assertNotIn(CODE, stored)
        self.assertNotIn(REFRESH, stored)
        if os.name == "posix":
            self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)
        self.assertFalse([line for line in self.logs if CODE in line or ACCESS in line])

    def test_the_address_works_once_its_state_is_new_after_a_sign_in(self):
        address = self.landed()
        self.account.sign_in(address)
        calls = len(self.api.calls)
        with self.assertRaises(cloud.CloudError) as e:
            self.account.sign_in(address)
        self.assertIn("sign in at Anycubic again", str(e.exception))
        self.assertEqual(len(self.api.calls), calls)   # nothing sent

    def test_a_state_after_a_space_is_still_checked(self):
        with self.assertRaises(cloud.CloudError):
            self.account.sign_in("code=%s state=other" % CODE)
        self.assertEqual(self.api.calls, [])

    def test_another_sign_ins_address_is_refused_before_anything_is_sent(self):
        with self.assertRaises(cloud.CloudError):
            self.account.sign_in(self.landed(state="somebody-elses-state"))
        self.assertEqual(self.api.calls, [])

    def test_a_wrong_redirect_or_ambiguous_code_or_state_is_never_exchanged(self):
        address = self.landed()
        for text in (address.replace("https://login/", "https://other.example/"),
                     address.replace("https://login/", "http://login/"),
                     address + "&state=other", address + "&code=second"):
            with self.subTest(address=text), self.assertRaises(cloud.CloudError):
                self.account.sign_in(text)
        self.assertEqual(self.api.calls, [])

    def test_errors_redact_any_credentials_echoed_by_the_service(self):
        self.api.answers[OAUTH] = {"code": 0, "msg": "invalid_grant " + CODE}
        with self.assertRaises(cloud.CloudError) as err:
            self.account.sign_in(self.landed())
        self.assertIn("invalid_grant", str(err.exception))
        self.assertNotIn(CODE, str(err.exception))
        self.account.sign_in(ACCESS)
        self.api.answers["/v3/public/loginWithAccessToken"] = {"code": 0, "msg": "expired " + ACCESS}
        self.assertFalse(self.account.renew())
        self.assertNotIn(ACCESS, repr(self.logs))

    def test_the_code_alone_or_an_address_without_state_is_taken(self):
        self.assertEqual(self.account.sign_in("  %s\n" % CODE), "someone@example.com")
        self.assertEqual(self.api.calls[0]["path"], OAUTH)
        self.assertEqual(self.account.sign_in("login/?code=%s" % CODE), "someone@example.com")

    def test_errors_never_carry_the_code(self):
        self.api.answers[OAUTH] = {"code": 0, "msg": "invalid_grant"}
        for text in (self.landed(), self.landed(state="other"), CODE):
            with self.assertRaises(cloud.CloudError) as e:
                self.account.sign_in(text)
            self.assertNotIn(CODE, str(e.exception))

    def test_an_answer_that_is_not_anycubics_is_not_called_a_refused_code(self):
        def broken(method, host, path, headers, body=None, timeout=30, **k):
            return 502, b"<html>bad gateway</html>"
        account = cloud.Account(os.path.join(self.dir, "b.json"), http=broken)
        with self.assertRaises(cloud.CloudError) as e:
            account.sign_in("https://login/?code=%s&state=%s" % (CODE, account.login_state))
        self.assertIn("HTTP 502", str(e.exception))
        self.assertNotIn("5 minutes", str(e.exception))

    def test_a_cancelled_sign_in_or_a_page_without_a_code(self):
        for text in ("https://login/?error=access_denied&state=x", "https://uc.makeronline.com/login", "hel lo", "abc", "hunter2pass"):
            with self.assertRaises(cloud.CloudError) as e:
                self.account.sign_in(text)
            self.assertIn("https://login", str(e.exception))
        self.assertEqual(self.api.calls, [])

    def test_a_code_with_odd_characters_is_not_sent(self):
        with self.assertRaises(cloud.CloudError):
            self.account.sign_in("https://login/?code=abc%26x%3D1&state=" + self.account.login_state)
        self.assertEqual(self.api.calls, [])

    def test_an_expired_or_used_code(self):
        self.api.answers[OAUTH] = {"code": 0, "msg": "invalid_grant"}
        with self.assertRaises(cloud.CloudError) as e:
            self.account.sign_in(self.landed())
        self.assertIn("invalid_grant", str(e.exception))
        self.assertIn("sign in at Anycubic again", str(e.exception))
        self.assertFalse(self.account.signed_in)

    def test_only_an_id_token(self):
        self.api.answers[OAUTH] = granted(id_token=ACCESS)
        self.assertEqual(self.account.sign_in(self.landed()), "someone@example.com")

    def test_an_answer_without_a_token(self):
        self.api.answers[OAUTH] = granted(access_token="", id_token=None)
        with self.assertRaises(cloud.CloudError):
            self.account.sign_in(self.landed())
        self.assertNotIn("/v3/public/loginWithAccessToken", self.api.paths())

    def test_a_wrong_account_token_from_the_exchange(self):
        self.api.answers["/v3/public/loginWithAccessToken"] = {"code": 0, "msg": "User does not exist"}
        with self.assertRaises(cloud.CloudError) as e:
            self.account.sign_in(self.landed())
        self.assertIn("User does not exist", str(e.exception))
        self.assertFalse(self.account.signed_in)

    def test_unreachable(self):
        def down(*a, **k):
            raise cloud.CloudError("Anycubic Cloud not reachable (timed out)", code="unreachable")
        account = cloud.Account(os.path.join(self.dir, "d.json"), http=down)
        with self.assertRaises(cloud.CloudError) as e:
            account.sign_in("https://login/?code=%s&state=%s" % (CODE, account.login_state))
        self.assertEqual(e.exception.code, "unreachable")

    def test_a_pasted_token_still_works(self):
        self.assertEqual(self.account.sign_in(ACCESS), "someone@example.com")
        self.assertEqual(self.api.paths(), ["/v3/public/loginWithAccessToken"])


class Expiry(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.api = FakeApi()

    def account(self, exp):
        account = cloud.Account(os.path.join(self.dir, "cloud.json"), http=self.api, sleep=lambda s: None)
        account.sign_in(jwt({"email": "someone@example.com", "exp": exp}))
        return account

    def test_expires_is_the_account_tokens_exp(self):
        self.assertEqual(self.account(4102444800).expires, 4102444800)
        self.assertEqual(cloud.Account(os.path.join(self.dir, "none.json"), http=self.api).expires, 0)
        for exp in ("soon", None, -5, 0, float("inf"), 10 ** 30, [1]):
            self.assertEqual(self.account(exp).expires, 0, exp)

    def test_an_ended_sign_in_says_so_when_the_cloud_refuses_it(self):
        self.account(4102444800)
        with open(os.path.join(self.dir, "cloud.json"), encoding="utf-8") as f:
            data = json.load(f)
        data["access_token"] = jwt({"email": "someone@example.com", "exp": 1000})
        cloud.TokenStore(os.path.join(self.dir, "cloud.json")).save(data)
        account = cloud.Account(os.path.join(self.dir, "cloud.json"), http=self.api, sleep=lambda s: None)
        self.api.answers["/work/printer/getPrinters"] = {"code": 10001, "msg": "Login information has expired."}
        self.api.answers["/v3/public/loginWithAccessToken"] = {"code": 0, "msg": "User does not exist"}
        with self.assertRaises(cloud.CloudError) as e:
            account.printers()
        self.assertIn("sign-in has ended", str(e.exception))
        self.assertTrue(account.expired)


class ServiceAndGuide(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.svc = service.Service(lambda m: None, lambda m: None, cert_dir=self.dir, tls=lambda: None,
                                   camera_factory=FakeCamera, relay_factory=FakeCamera, spoolman_factory=FakeSpoolman)
        self.addCleanup(self.svc.close)
        self.api = FakeApi()
        self.api.answers[OAUTH] = granted(access_token=ACCESS)
        self.svc.cloud = cloud.Account(os.path.join(self.dir, "cloud.json"), http=self.api)
        self.opened = []
        self.svc.open_url = self.opened.append   # never the real browser from a test

    def test_state_offers_the_sign_in_page_and_the_end_of_the_sign_in(self):
        state = self.svc.cmd_cloud_state()
        self.assertEqual(state["login_url"], self.svc.cloud.login_url())
        self.assertEqual(state["expires"], 0)
        address = "https://login/?code=%s&state=%s" % (CODE, self.svc.cloud.login_state)
        self.assertEqual(self.svc.cmd_cloud_sign_in(token=address), {"email": "someone@example.com"})
        self.assertEqual(self.svc.cmd_cloud_state()["expires"], 4102444800)

    def test_the_sign_in_page_opens_in_the_system_browser(self):
        opened = []
        self.svc.open_url = opened.append
        out = self.svc.cmd_cloud_open_sign_in()
        self.assertEqual(out, {"opened": True, "url": self.svc.cloud.login_url()})
        self.assertEqual(opened, [self.svc.cloud.login_url()])

    def test_a_refused_browser_still_gives_the_address(self):
        self.svc.open_url = mock.Mock(side_effect=PermissionError("process denied"))
        self.assertEqual(self.svc.cmd_cloud_open_sign_in(), {"opened": False, "url": self.svc.cloud.login_url()})

    def test_only_anycubics_sign_in_page_is_ever_opened(self):
        with mock.patch.object(service, "_shell_open") as shell:
            for url in ("https://evil.example/", "file:///etc/passwd", "https://uc.makeronline.com.evil.example/",
                        "https://uc.makeronline.com/x\" -a", "https://uc.makeronline.com/x\ty", "https://uc.makeronline.com:444/", None):
                with self.assertRaises(ValueError):
                    service.open_url(url)
            service.open_url(self.svc.cloud.login_url())
        shell.assert_called_once_with(self.svc.cloud.login_url())

    def test_the_pages_outside_links_open_in_the_system_browser(self):
        """Review r1 (Gemini, GPT): Requirements and the Spooler suggestion linked straight to their sites, which
        OrcaSlicer 2.5.3 loads inside the plugin's tab. The plugin opens its own fixed list of them, nothing else."""
        for url in sorted(service.LINKS):
            self.assertEqual(self.svc.cmd_open_link(url=url), {"opened": True, "url": url})
        self.assertEqual(self.opened, sorted(service.LINKS))
        for url in ("https://evil.example/", "https://ffmpeg.org/download.html ", None, ["https://ffmpeg.org/download.html"]):
            self.assertEqual(self.svc.cmd_open_link(url=url), {"opened": False, "url": ""})
        self.assertEqual(len(self.opened), len(service.LINKS))
        self.svc.open_url = mock.Mock(side_effect=OSError("no xdg-open"))
        self.assertEqual(self.svc.cmd_open_link(url="https://ffmpeg.org/download.html"),
                         {"opened": False, "url": "https://ffmpeg.org/download.html"})
        with mock.patch.object(service, "_shell_open") as shell:
            service.open_url("https://github.com/Donkie/Spoolman")
            with self.assertRaises(ValueError):
                service.open_url(["https://github.com/Donkie/Spoolman"])
        shell.assert_called_once_with("https://github.com/Donkie/Spoolman")

    def test_state_while_off_has_no_sign_in_page(self):
        self.svc.cloud = None
        self.assertEqual(self.svc.cmd_cloud_state()["login_url"], "")

    def test_browser_setup_never_checks_vendor_folders_or_imports_a_sign_in(self):
        store = settings.Store()
        store.update({"cloud_enabled": True})
        sign_in = guide.actions(store, account=self.svc)["sign_in"]
        with mock.patch.object(cloud, "slicer_dirs", return_value=[self.dir]) as dirs, \
                mock.patch.object(cloud, "find_slicer_token", return_value=ACCESS) as search:
            self.svc.cmd_cloud_state()
            self.assertFalse(sign_in({"values": {"token": ""}})["ok"])
            self.assertEqual(self.opened, [self.svc.cloud.login_url()])
            self.assertEqual(self.api.calls, [])
            dirs.assert_not_called()
            search.assert_not_called()
            self.svc.cmd_cloud_find()   # the explicit Settings action remains available
            search.assert_called_once_with()

    def test_the_guide_without_anycubic_slicer_next_gives_the_sign_in_page(self):
        store = settings.Store()
        store.update({"cloud_enabled": True})
        sign_in = guide.actions(store, account=self.svc)["sign_in"]
        with mock.patch.object(cloud, "slicer_dirs", return_value=[os.path.join(self.dir, "nothing")]):
            out = sign_in({"values": {"token": ""}})
        self.assertFalse(out["ok"])
        self.assertIn(self.svc.cloud.login_url(), out["text"])
        self.assertEqual(self.opened, [self.svc.cloud.login_url()])   # opened in the browser too
        self.assertEqual(self.api.calls, [])   # nothing read or sent
        address = "https://login/?code=%s&state=%s" % (CODE, self.svc.cloud.login_state)
        self.assertTrue(sign_in({"values": {"token": address}})["ok"])
        self.assertTrue(self.svc.cmd_cloud_state()["signed_in"])

    def test_the_guide_ignores_a_slicer_next_hint_and_gives_the_browser_sign_in_page(self):
        store = settings.Store()
        store.update({"cloud_enabled": True})
        account = FakeAccount(token="t")
        account.cmd_cloud_find = mock.Mock()
        account.cmd_cloud_state = lambda: {"enabled": True, "signed_in": False, "email": "", "slicer_log": True,
                                           "login_url": "https://uc.makeronline.com/login/oauth/authorize?x=1"}
        out = guide.actions(store, account=account)["sign_in"]({"values": {"token": ""}})
        account.cmd_cloud_find.assert_not_called()
        self.assertFalse(out["ok"])
        self.assertIn("https://uc.makeronline.com/login/oauth/authorize?x=1", out["text"])


if __name__ == "__main__":
    unittest.main()
