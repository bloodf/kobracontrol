"""Behaviour of the compiled Kobra Control page (Vue 3 + Tailwind CSS 4 + Reka UI, ui/ -> src/kobracontrol/ui/app.html): its real
production build runs in an owned headless Chrome under a host-like CSP, with a scripted OrcaSlicer bridge
(ui/tests/page/run.mjs). Needs Node.js (`node` on PATH or NODE=...) and Chrome/Chromium (found automatically or CHROME=...)."""

import os
import shutil
import subprocess
import sys
import tempfile
import json
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "scripts")]

import build  # noqa: E402

NODE = os.environ.get("NODE") or shutil.which("node")
RUNNER = os.path.join(ROOT, "ui", "tests", "page", "run.mjs")
UNIT = os.path.join(ROOT, "ui", "tests", "unit")
# The whole page run on one worker, as CI runs it: 379 scenarios, about 13 min on the Linux runner at 0.39.3 and more
# on macOS, where 900 s ran out. A hang guard only: every wait in a scenario has its own limit (until 15 s, settle 5 s).
PAGE_TIMEOUT_S = 1800


class PageLogic(unittest.TestCase):
    def test_unit_tests_of_the_page_rules(self):
        """node --test of ui/tests/unit (targets, slots, locale, messages, tracker timeout/no-retry)."""
        if not NODE:
            self.fail("Node.js is needed: put node on PATH or set NODE")
        files = sorted(os.path.join(UNIT, f) for f in os.listdir(UNIT) if f.endswith(".test.ts"))
        proc = subprocess.run([NODE, "--test", *files], capture_output=True, text=True, timeout=120, cwd=os.path.join(ROOT, "ui"))
        self.assertEqual(proc.returncode, 0, proc.stdout[-4000:] + proc.stderr[-2000:])


class BuiltPage(unittest.TestCase):
    def test_page_scenarios_in_headless_chrome(self):
        if not NODE:
            self.fail("Node.js is needed for the page tests: put node on PATH or set NODE")
        with tempfile.TemporaryDirectory() as tmp:
            page = os.path.join(tmp, "app.html")
            with open(page, "w", encoding="utf-8") as f:
                f.write(build.page_html("app.html"))   # icons injected exactly as in the wheel
            results = os.path.join(tmp, "results.json")
            env = {**os.environ, "PAGE": page, "RESULTS": results}
            with subprocess.Popen([NODE, RUNNER], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
                                  cwd=os.path.join(ROOT, "ui")) as proc:
                try:
                    out, err = proc.communicate(timeout=PAGE_TIMEOUT_S)
                except subprocess.TimeoutExpired:
                    # The runner closes its own Chrome on SIGTERM (a kill would leave it running); Windows has no
                    # SIGTERM, so taskkill ends the runner's process tree there, its Chrome included.
                    if os.name == "nt":
                        subprocess.run(["taskkill", "/pid", str(proc.pid), "/T", "/F"], capture_output=True)
                    else:
                        proc.terminate()
                    try:
                        out, err = proc.communicate(timeout=60)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        out, err = proc.communicate()
                    self.fail("page scenarios not done after %d s; the runner's last output:\n%s%s"
                              % (PAGE_TIMEOUT_S, out[-4000:], err[-2000:]))
            failed = []
            if os.path.exists(results):
                with open(results, encoding="utf-8") as f:
                    failed = ["%s: %s" % (r["name"], r.get("error", "")) for r in json.load(f) if not r["ok"]]
            # the failing scenarios by name and assertion first, then the runner's own output
            self.assertEqual(proc.returncode, 0, "failed page scenarios:\n  " + "\n  ".join(failed) + "\n\n" + out[-4000:] + err[-3000:])
            self.assertIn("PASS", out)
            with open(results, encoding="utf-8") as f:
                done = json.load(f)
            self.assertGreaterEqual(len(done), 40)
            self.assertTrue(all(r["ok"] for r in done))


class CloudCameraSecureContext(unittest.TestCase):
    def test_shipped_agora_sdk_needs_a_secure_context_for_an_encrypted_join(self):
        """The cloud camera's gate (ui/src/core/cloudCamera.ts) is what the shipped SDK needs, checked in real secure and
        insecure contexts with no network (ui/tests/page/secure-context.mjs): Anycubic's encrypted join stops at
        crypto.subtle outside a secure context, a loopback page passes it, and an iframe can't fix an insecure parent.
        Reported by tdue21 on Orca Cloud (Windows' Kobra Control tab)."""
        if not NODE:
            self.fail("Node.js is needed for the page tests: put node on PATH or set NODE")
        proc = subprocess.run([NODE, os.path.join(ROOT, "ui", "tests", "page", "secure-context.mjs")], capture_output=True,
                              text=True, timeout=180, cwd=os.path.join(ROOT, "ui"))
        self.assertEqual(proc.returncode, 0, proc.stdout[-4000:] + proc.stderr[-3000:])


if __name__ == "__main__":
    unittest.main()
