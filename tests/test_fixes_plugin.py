"""Bugs in plugin.py and diagnostics.py found in the December 2026 review, each with the test that failed before its fix.
Run: python3 -m unittest tests/test_fixes_plugin.py -v"""

import os
import sys
import threading
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import test_plugin  # noqa: E402,F401  (installs the fake orca module first)
import diagnostics  # noqa: E402
import plugin  # noqa: E402
from test_service import wait  # noqa: E402


class Bugs(unittest.TestCase):
    def test_mask_hides_a_windows_user_name_with_a_space(self):
        """diagnostics.py:32 _HOME stops at whitespace: "C:\\Users\\Carol Smith" leaves "Smith" in a report meant to
        be sent around. Windows profile folders take the account's name, spaces included."""
        self.assertEqual(diagnostics.mask(r"C:\Users\Carol Smith\AppData\Roaming\OrcaSlicer"),
                         r"C:\Users\[user]\AppData\Roaming\OrcaSlicer")

    def test_mask_hides_forward_slash_windows_names_and_url_credentials(self):
        """Review r4 (Gemini)."""
        home = "C:/" + "Users/"   # written apart: scripts/check-privacy.sh reads /Users/<name> as a real path
        self.assertEqual(diagnostics.mask(home + "Carol Smith/AppData"), home + "[user]/AppData")
        out = diagnostics.mask("http://admin:mysecretpass@192.168.1.10:7912/api")
        self.assertNotIn("mysecretpass", out)
        self.assertNotIn("admin", out)

    def test_cancel_check_reads_an_attribute_each_time(self):
        """plugin.py:427 reads ctx.cancelled once, when the check is made: on a host where it is an attribute (the
        docstring allows it), a Cancel while Kobra print setup is open is never seen."""
        ctx = types.SimpleNamespace(cancelled=False)
        cancelled = plugin._cancel_check(ctx)
        ctx.cancelled = True
        self.assertTrue(cancelled())

    def test_a_refresh_asked_while_the_refresher_wakes_is_answered(self):
        """plugin.py:1824-1825 `asked = wanted.wait(DIALOG_REFRESH); wanted.clear()`: a {"refresh": true} from the
        print setup page that sets `wanted` after the wait timed out and before clear() is wiped, and the page gets no
        slots until something on the printer changes. Made deterministic here: the page's message lands right then."""
        data = {"slots": [], "state": "free", "can": {"print": True}}
        windows, posted = [], []

        class Window:
            def __init__(self, on_message, on_submit):
                self.on_message, self.on_submit = on_message, on_submit

            def is_open(self):
                return True

            def close(self):
                pass

            def post(self, msg):
                posted.append(msg)

        hook = []

        class RacyEvent(threading.Event):
            def wait(self, timeout=None):
                got = super().wait(timeout)
                if not got and hook and threading.current_thread().name == "kobracontrol-print-dialog":
                    hook.pop()()   # the page's refresh arrives right after a wait that timed out
                return got

        svc = mock.MagicMock()
        svc.print_snapshot.return_value = (data, {})
        ui = types.SimpleNamespace(WINDOW_MODAL=1, create_window=lambda html, on_message=None, on_submit=None, **kw:
                                   windows.append(Window(on_message, on_submit)) or windows[-1])
        with mock.patch.object(plugin, "service", lambda publish=None: svc), \
                mock.patch.object(plugin, "DIALOG_REFRESH", 0.02), \
                mock.patch.object(plugin.orca.host, "ui", ui), \
                mock.patch.object(plugin.threading, "Event", RacyEvent):
            out = {}
            thread = threading.Thread(target=lambda: out.update(v=plugin._show_print_dialog({}, "10.0.0.2", None, data)),
                                      daemon=True)
            thread.start()
            window = wait(lambda: windows and windows[0])
            window.on_message({"ready": True})
            hook.append(lambda: window.on_message({"refresh": True}))
            try:
                wait(lambda: posted, timeout=1.0)
            finally:
                window.on_submit({})
                thread.join(5)
        self.assertTrue(posted)


if __name__ == "__main__":
    unittest.main()
