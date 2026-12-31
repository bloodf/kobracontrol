"""Edge cases of plugin.py (outside the bridge and Device tab page host), projectsync.py and diagnostics.py: OrcaSlicer
host calls missing or raising, unreadable storage, permission denials, odd input (empty, unicode, huge), Windows and
macOS paths, a clock set back. Fake orca host only; the few connected cases use FakeKobra on 127.0.0.1.
Run: python3 -m unittest tests/test_edges_plugin.py -v"""

import io
import json
import os
import posixpath
import shutil
import socket
import stat
import sys
import tempfile
import threading
import time
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "kobracontrol"), os.path.join(ROOT, "tests")]

import test_plugin  # noqa: E402,F401  (installs the fake orca module first)
from test_service import wait  # noqa: E402
import certs  # noqa: E402
import cloud  # noqa: E402
import diagnostics  # noqa: E402
import kobra  # noqa: E402
import locate  # noqa: E402
import plugin  # noqa: E402
import printsetup  # noqa: E402
import projectsync  # noqa: E402
import settings  # noqa: E402

# plugin's own orca: run next to tests.test_plugin (a package import), `import test_plugin` installs a second fake
orca = plugin.orca
pa = orca.printer_agent


def _tmpdir(case):
    d = tempfile.mkdtemp(prefix="kc-edges-plugin-")
    case.addCleanup(shutil.rmtree, d, ignore_errors=True)
    return d


class _Raises:
    """An attribute access or call that raises: a host object OrcaSlicer has not set up yet."""

    def __init__(self, exc=RuntimeError("not ready")):
        self.exc = exc

    def __call__(self, *a, **k):
        raise self.exc

    def __getattr__(self, name):
        raise self.exc


# ====================================================================== diagnostics.py

class Mask(unittest.TestCase):
    def test_jwt_email_mac_and_cloud_id_are_replaced(self):
        text = diagnostics.mask("t=eyJhbGciOi.eyJzdWIi.c2lnbmF0 a.b@example.com 00:1A:2b:3C:4d:5E cloud:123456")
        self.assertNotIn("eyJ", text)
        self.assertNotIn("example.com", text)
        self.assertIn("[email]", text)
        self.assertIn("[mac]", text)
        self.assertIn("cloud:[id]", text)
        self.assertNotIn("123456", text)

    def test_secret_values_keep_their_key(self):
        text = diagnostics.mask('"token": "abc", password=hunter2; ACCESS_CODE=1234 username:bob')
        self.assertEqual(text.count("[hidden]"), 4)
        for secret in ("abc", "hunter2", "1234", "bob"):
            self.assertNotIn(secret, text.replace("[hidden]", ""))
        self.assertIn('"token": "[hidden]"', text)

    def test_compound_secret_names_and_bearer_tokens_are_hidden(self):
        text = diagnostics.mask('api_key=abcdefgh "access_token": "qwertyui" apiKey: zxcvbnmm refresh_token=poiuytre '
                                'client_secret=lkjhgfds appSecret=mnbvcxzq "pwd":"asdfghjk" Authorization: Bearer ghjklqwe')
        for secret in ("abcdefgh", "qwertyui", "zxcvbnmm", "poiuytre", "lkjhgfds", "mnbvcxzq", "asdfghjk", "ghjklqwe"):
            self.assertNotIn(secret, text)
        self.assertIn("api_key=[hidden]", text)

    def test_single_quoted_secrets_and_basic_auth_are_hidden(self):
        text = diagnostics.mask("{'password': 'hunter22', 'token': 'qwer1234'} Authorization: Basic dXNlcjpwYXNz")
        for secret in ("hunter22", "qwer1234", "dXNlcjpwYXNz"):
            self.assertNotIn(secret, text)

    def test_long_ids_need_a_digit_and_a_letter(self):
        self.assertEqual(diagnostics.mask("serial AB12CD34EF56GH"), "serial [id]")
        self.assertEqual(diagnostics.mask("abcdefghijklmnop"), "abcdefghijklmnop")   # a long word is no id
        self.assertEqual(diagnostics.mask("123456789012345"), "123456789012345")     # nor a long number

    def test_home_folders_on_macos_linux_and_windows(self):
        self.assertEqual(diagnostics.mask("/" "Users/alice/Library/x"), "/" "Users/[user]/Library/x")   # split: scripts/check-privacy.sh
        self.assertEqual(diagnostics.mask("/" "home/bob/.config"), "/" "home/[user]/.config")
        self.assertEqual(diagnostics.mask(r"C:\Users\Carol\AppData"), r"C:\Users\[user]\AppData")   # with a space: bugs_plugin.py
        self.assertEqual(diagnostics.mask(r"d:\users\dave\x"), r"d:\users\[user]\x")

    def test_ip_addresses_get_stable_numbers(self):
        text = diagnostics.mask("10.0.0.5 then 192.168.1.9 then 10.0.0.5")
        self.assertEqual(text, "[ip-1] then [ip-2] then [ip-1]")

    def test_versions_after_firmware_or_version_stay(self):
        self.assertEqual(diagnostics.mask("Firmware:   2.6.9.6 at 10.1.2.3"), "Firmware:   2.6.9.6 at [ip-1]")
        self.assertEqual(diagnostics.mask('"version": "1.2.3.4"'), '"version": "1.2.3.4"')

    def test_not_a_dotted_quad(self):
        self.assertEqual(diagnostics.mask("999.1.1.1 and 1.2.3"), "999.1.1.1 and 1.2.3")

    def test_non_text_and_unicode_input(self):
        self.assertEqual(diagnostics.mask(None), "None")
        self.assertEqual(diagnostics.mask(1234), "1234")
        self.assertEqual(diagnostics.mask("Drucker «Küche» 打印机"), "Drucker «Küche» 打印机")
        self.assertEqual(diagnostics.mask(""), "")

    def test_a_huge_report_is_masked_whole(self):
        text = diagnostics.mask(("10.0.0.%d token=x\n" * 3) % (1, 2, 1) * 5000)
        self.assertNotIn("10.0.0.", text)
        self.assertEqual(set(text.split()), {"[ip-1]", "[ip-2]", "token=[hidden]"})


class LogTailEdges(unittest.TestCase):
    def test_keeps_only_the_newest_lines(self):
        tail = diagnostics.LogTail(size=3)
        for i in range(5):
            tail.add("line %d" % i)
        lines = tail.lines()
        self.assertEqual([line.split(" ", 1)[1] for line in lines], ["line 2", "line 3", "line 4"])
        self.assertRegex(lines[0], r"^\d\d:\d\d:\d\d ")

    def test_lines_n_and_non_text(self):
        tail = diagnostics.LogTail()
        tail.add(None)
        tail.add({"a": 1})
        self.assertEqual(len(tail.lines(1)), 1)
        self.assertTrue(tail.lines(1)[0].endswith("{'a': 1}"))
        self.assertEqual(diagnostics.LogTail().lines(), [])


class _ProbeError(Exception):
    def __init__(self, text, code=None):
        super().__init__(text)
        self.code = code


class LanCheck(unittest.TestCase):
    def test_a_search_that_cannot_run(self):
        def search():
            raise PermissionError("Operation not permitted")
        self.assertEqual(diagnostics.lan_check(search, None),
                         [("search", "the network search could not run (Operation not permitted)")])

    def test_nothing_found_still_probes_the_presets_address(self):
        out = diagnostics.lan_check(lambda: [], lambda ip: {"model": "Kobra X"}, extra=["10.0.0.9"])
        self.assertEqual(out, [("search", "no Anycubic printer answered the network search (SSDP)"),
                               ("10.0.0.9", "LAN mode on, Kobra X")])

    def test_each_address_once_and_empty_ones_skipped(self):
        probed = []

        def probe(ip):
            probed.append(ip)
            return {}
        out = diagnostics.lan_check(lambda: [("10.0.0.2", "x"), ("10.0.0.2", "y")], probe, extra=["", None, "10.0.0.2"])
        self.assertEqual(probed, ["10.0.0.2"])
        self.assertEqual(out, [("10.0.0.2", "LAN mode on, Anycubic printer")])

    def test_name_when_no_model(self):
        out = diagnostics.lan_check(lambda: [("10.0.0.3", "")], lambda ip: {"model": "", "name": "Shop"})
        self.assertEqual(out, [("10.0.0.3", "LAN mode on, Shop")])

    def test_probe_failures_say_why(self):
        def probe(ip):
            if ip == "10.0.0.4":
                raise _ProbeError("the printer is in Anycubic Cloud mode", code="cloud_mode")
            if ip == "10.0.0.5":
                raise TimeoutError("timed out")
            raise _ProbeError("no LAN token", code="no_token")
        out = dict(diagnostics.lan_check(lambda: [("10.0.0.4", ""), ("10.0.0.5", ""), ("10.0.0.6", "")], probe))
        self.assertEqual(out["10.0.0.4"], "[cloud mode] the printer is in Anycubic Cloud mode")
        self.assertEqual(out["10.0.0.5"], "timed out")
        self.assertEqual(out["10.0.0.6"], "no LAN token")


class Report(unittest.TestCase):
    def test_facts_are_aligned_and_empty_sections_say_so(self):
        text = diagnostics.report([("Printer", "Kobra X"), ("A much longer label", "ü")], [], [])
        lines = text.splitlines()
        self.assertTrue(lines[0].startswith("Kobra Control diagnostics:"))
        width = len("Kobra Control diagnostics:") + 1   # the longest label, a head one here
        self.assertIn("Printer:".ljust(width) + "Kobra X", lines)
        self.assertIn("A much longer label:".ljust(width) + "ü", lines)
        self.assertTrue(lines[1].startswith("System:".ljust(width)) and lines[1][width] != " ")
        self.assertIn("  (not run)", lines)
        self.assertIn("  (none yet)", lines)
        self.assertTrue(text.endswith("\n"))

    def test_lan_results_and_log_lines(self):
        text = diagnostics.report([], [("10.0.0.2", "LAN mode on, X")], ["12:00:00 hello"])
        self.assertIn("  10.0.0.2: LAN mode on, X", text)
        self.assertIn("  12:00:00 hello", text)
        self.assertNotIn("(not run)", text)


class Save(unittest.TestCase):
    def test_writes_masked_into_a_new_folder(self):
        folder = os.path.join(_tmpdir(self), "a", "diagnostics")
        when = time.mktime((2026, 12, 31, 23, 59, 59, 0, 0, -1))
        path = diagnostics.save(folder, "token=abc 10.0.0.1\n", now=when)
        self.assertEqual(os.path.basename(path), "kobracontrol-diagnostics-20261231-235959.txt")
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read(), "token=[hidden] [ip-1]\n")

    def test_never_over_an_earlier_report(self):
        folder = _tmpdir(self)
        first = diagnostics.save(folder, "one", now=0)
        second = diagnostics.save(folder, "two", now=0)
        self.assertNotEqual(first, second)
        self.assertTrue(second.endswith("-1.txt"))
        with open(first, encoding="utf-8") as f:
            self.assertEqual(f.read(), "one")

    def test_a_hundred_reports_in_one_second_give_up(self):
        folder = _tmpdir(self)
        with mock.patch("builtins.open", side_effect=FileExistsError("taken")) as opened:
            with self.assertRaises(FileExistsError):
                diagnostics.save(folder, "x", now=0)
        self.assertEqual(opened.call_count, 100)

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "POSIX modes, not root")
    def test_a_folder_without_write_permission_raises(self):
        folder = _tmpdir(self)
        os.chmod(folder, stat.S_IRUSR | stat.S_IXUSR)
        self.addCleanup(os.chmod, folder, stat.S_IRWXU)
        with self.assertRaises(PermissionError):
            diagnostics.save(folder, "x")
        with self.assertRaises(PermissionError):
            diagnostics.save(os.path.join(folder, "sub"), "x")


# ====================================================================== projectsync.py

class GenericPreset(unittest.TestCase):
    def test_unknown_material_has_none(self):
        self.assertIsNone(projectsync.generic_preset("unobtainium"))
        self.assertIsNone(projectsync.generic_preset(None))
        self.assertIsNone(projectsync.generic_preset(""))

    def test_without_a_list_the_plain_name(self):
        self.assertEqual(projectsync.generic_preset("pla+"), "Generic PLA")

    def test_from_the_selector(self):
        self.assertEqual(projectsync.generic_preset("PLA", ["Generic PLA"]), "Generic PLA")
        self.assertEqual(projectsync.generic_preset("PLA", ["Generic PLA Silk @System", "Generic PLA @System"]),
                         "Generic PLA @System")
        self.assertIsNone(projectsync.generic_preset("PETG", ["Generic PLA @System"]))
        self.assertIsNone(projectsync.generic_preset("PLA", []))


class Plan(unittest.TestCase):
    def test_empty_printer(self):
        self.assertEqual(projectsync.plan([], [{"preset": "A", "colour": "#000000"}]), {"steps": [], "count": 1, "add": 0})

    def test_empty_slots_are_skipped_or_keep_their_position(self):
        printer = [{"type": "PLA", "loaded": False}, {"type": "PETG", "colour": "00ff00", "preset": "P"}]
        packed = projectsync.plan(printer, [])
        self.assertEqual([s["slot"] for s in packed["steps"]], [1])
        self.assertEqual(packed["add"], 1)
        kept = projectsync.plan(printer, [], keep_positions=True)
        self.assertEqual([s["slot"] for s in kept["steps"]], [2])
        self.assertEqual(kept["add"], 2)

    def test_unchanged_preset_and_colour_are_none(self):
        step = projectsync.plan([{"type": "PLA", "colour": "#ff0000", "preset": "A"}],
                                [{"preset": "A", "colour": "FF0000"}])["steps"][0]
        self.assertEqual(step, {"slot": 1, "type": "PLA", "current": "A", "preset": None, "colour": None})

    def test_a_preset_the_selector_lacks_falls_back_to_generic(self):
        step = projectsync.plan([{"type": "PLA", "preset": "Spooler/Mine"}], [{"preset": "X", "colour": ""}],
                                available=["Generic PLA @System"])["steps"][0]
        self.assertEqual(step["preset"], "Generic PLA @System")
        none = projectsync.plan([{"type": "weird", "colour": "zz"}], [{"preset": "X"}], available=[])["steps"][0]
        self.assertEqual((none["preset"], none["colour"], none["type"]), (None, None, "weird"))

    def test_missing_type_is_empty_text(self):
        step = projectsync.plan([{"colour": "#123456"}], [])["steps"][0]
        self.assertEqual((step["type"], step["current"], step["colour"]), ("", "", "#123456"))


class _Tx:
    def __init__(self, host, slot, name):
        self.host, self.slot, self.name, self.values = host, slot, name, {}

    def set(self, key, value):
        if key in self.host.refuse_keys:
            raise RuntimeError("%s is not a filament preset setting" % key)
        self.values[key] = value

    def commit(self):
        self.host.commits.append((self.slot, self.name, dict(self.values)))


class _Host:
    """orca.host for projectsync: begin_update always; tools / set_slot_color only when asked for."""

    def __init__(self, tools=None, slot_color=None, refuse_keys=(), fail_slots=()):
        self.commits, self.refuse_keys, self.fail_slots = [], set(refuse_keys), set(fail_slots)
        filament = types.SimpleNamespace(begin_update=self.begin_update)
        if slot_color is not None:
            filament.set_slot_color = slot_color
        self.preset = types.SimpleNamespace(filament=filament)
        if tools is not None:
            self.tools = tools

    def begin_update(self, slot, name):
        if slot in self.fail_slots:
            raise RuntimeError("no such slot %d" % slot)
        return _Tx(self, slot, name)


class _Tools:
    def __init__(self, refuse_after=None, refuse_colour=False):
        self.calls, self.refuse_after, self.refuse_colour = [], refuse_after, refuse_colour

    def call(self, name, args=None):
        if name == "filament_add" and self.refuse_after is not None and \
                sum(1 for c in self.calls if c[0] == "filament_add") >= self.refuse_after:
            raise RuntimeError("tools permission denied")
        if name == "filament_set_colour" and self.refuse_colour:
            raise PermissionError("tools permission denied")
        self.calls.append((name, args))


def _step(slot, preset=None, colour=None, current="", type_="PLA"):
    return {"slot": slot, "preset": preset, "colour": colour, "current": current, "type": type_}


class Apply(unittest.TestCase):
    def run_apply(self, host, steps, count, add=0):
        logs = []
        done, problems = projectsync.apply({"steps": steps, "count": count, "add": add},
                                           types.SimpleNamespace(host=host), log=logs.append)
        return done, problems, logs

    def test_tools_add_slots_and_set_colours(self):
        tools = _Tools()
        host = _Host(tools=tools)
        done, problems, _ = self.run_apply(host, [_step(1, "A", "#FF0000"), _step(2, "B", None)], count=1, add=1)
        self.assertEqual(problems, [])
        self.assertEqual(done, [[1, "A"], [2, "B"]])
        self.assertEqual([c[0] for c in tools.calls], ["filament_add", "filament_set_colour"])
        self.assertEqual(tools.calls[1][1], {"filament_slot": 1, "colour": "#FF0000"})
        self.assertEqual(host.commits, [(1, "A", {}), (2, "B", {})])

    def test_tools_refusing_to_add_leaves_the_rest_to_the_user(self):
        host = _Host(tools=_Tools(refuse_after=1))
        done, problems, logs = self.run_apply(host, [_step(n, "P%d" % n) for n in (1, 2, 3)], count=1, add=2)
        self.assertEqual(problems, [["add_slots", 1]])
        self.assertEqual([d[0] for d in done], [1, 2])   # slot 3 is not there to change
        self.assertTrue(any("filament_add refused" in line for line in logs))

    def test_without_tools_no_slot_is_added(self):
        done, problems, _ = self.run_apply(_Host(), [_step(1, "A"), _step(2, "B")], count=1, add=1)
        self.assertEqual(done, [[1, "A"]])
        self.assertEqual(problems, [["add_slots", 1]])

    def test_set_slot_color_route(self):
        seen = []
        host = _Host(slot_color=lambda n, colours: seen.append((n, colours)))
        done, problems, _ = self.run_apply(host, [_step(1, None, "#00FF00", current="Kept")], count=1)
        self.assertEqual(seen, [(1, ["#00FF00"])])
        self.assertEqual(done, [[1, "Kept"]])
        self.assertEqual(host.commits, [])
        self.assertEqual(problems, [])

    def test_a_refused_colour_route_falls_back_to_by_hand(self):
        host = _Host(tools=_Tools(refuse_colour=True))
        done, problems, logs = self.run_apply(host, [_step(1, "A", "#FF0000"), _step(2, "B", "#0000FF")], count=2)
        self.assertEqual(done, [[1, "A"], [2, "B"]])   # the presets still change
        self.assertEqual(problems, [["colour_by_hand", None]])
        self.assertEqual(host.commits, [(1, "A", {}), (2, "B", {})])   # no filament_colour tried in a transaction after
        self.assertTrue(any("colour of filament 1 refused" in line for line in logs))

    def test_refused_tools_colour_still_set_through_set_slot_color(self):
        """ui-foundation 5.22.4 (U1 finding H4): with plugin tools not allowed, Sync to project dropped every colour
        though set_slot_color was there. Kobra's vendored projectsync now falls back to it: the colours are kept."""
        seen = []
        host = _Host(tools=_Tools(refuse_colour=True), slot_color=lambda n, colours: seen.append((n, colours)))
        done, problems, _ = self.run_apply(host, [_step(1, "A", "#FF0000"), _step(2, "B", "#0000FF")], count=2)
        self.assertEqual(seen, [(1, ["#FF0000"]), (2, ["#0000FF"])])
        self.assertEqual(problems, [])
        self.assertEqual(done, [[1, "A"], [2, "B"]])

    def test_colour_in_the_transaction(self):
        host = _Host()
        done, problems, _ = self.run_apply(host, [_step(1, "A", "#FF0000")], count=1)
        self.assertEqual(host.commits, [(1, "A", {"filament_colour": "#FF0000"})])
        self.assertEqual((done, problems), ([[1, "A"]], []))

    def test_transaction_refusing_the_colour_sets_the_presets_only(self):
        host = _Host(refuse_keys={"filament_colour"})
        done, problems, logs = self.run_apply(host, [_step(1, "A", "#FF0000"), _step(2, None, "#00FF00", current="C"),
                                                     _step(3, "B", "#0000FF")], count=3)
        self.assertEqual(host.commits, [(1, "A", {}), (3, "B", {})])
        self.assertEqual(done, [[1, "A"], [3, "B"]])
        self.assertEqual(problems, [["colour_by_hand", None]])
        self.assertEqual(sum("refused in a transaction" in line for line in logs), 1)

    def test_transaction_refusing_only_a_colour_with_no_new_preset(self):
        host = _Host(refuse_keys={"filament_colour"})
        done, problems, _ = self.run_apply(host, [_step(1, None, "#FF0000", current="Same")], count=1)
        self.assertEqual(host.commits, [])
        self.assertEqual(done, [])
        self.assertEqual(problems, [["colour_by_hand", None]])

    def test_a_colour_with_no_preset_name_and_no_route_is_by_hand(self):
        done, problems, _ = self.run_apply(_Host(), [_step(1, None, "#FF0000", current="")], count=1)
        self.assertEqual((done, problems), ([], [["colour_by_hand", None]]))

    def test_a_failing_slot_never_stops_the_others(self):
        host = _Host(fail_slots={1})
        done, problems, logs = self.run_apply(host, [_step(1, "A", "#FF0000"), _step(2, "B")], count=2)
        self.assertEqual(done, [[2, "B"]])
        self.assertEqual(problems, [["slot_failed", 1]])
        self.assertTrue(any("filament 1 ('A'): no such slot 1" in line for line in logs))

    def test_a_failing_slot_with_a_colour_route(self):
        host = _Host(slot_color=lambda n, c: None, fail_slots={2})
        done, problems, _ = self.run_apply(host, [_step(2, "A", "#FF0000"), _step(1, "B")], count=2)
        self.assertEqual(done, [[1, "B"]])
        self.assertEqual(problems, [["slot_failed", 2]])


class Text(unittest.TestCase):
    def test_language_tags(self):
        self.assertEqual(projectsync.language("pt_BR"), "pt-BR")
        self.assertEqual(projectsync.language(" DE-at "), "de")
        self.assertEqual(projectsync.language("zh_Hans_CN"), "zh-CN")
        for tag in (None, "", "xx", 42, "-"):
            self.assertEqual(projectsync.language(tag), "en")

    def test_every_language_has_every_text(self):
        for lang, words in projectsync.TEXT.items():
            self.assertEqual(set(words), set(projectsync.TEXT["en"]), lang)
            forms = words["add_slots"]   # plural forms since ui-foundation 5.25.0 (Chinese has one)
            for form in forms.values() if isinstance(forms, dict) else (forms,):
                self.assertIn("{value}", form, lang)

    def test_preset_label(self):
        self.assertEqual(projectsync.preset_label("Spooler/_local/spooler/PLA Red @Snapmaker U1"), "PLA Red")
        self.assertEqual(projectsync.preset_label("_LOCAL/x/PLA @U1", keep_printer=True), "PLA @U1")
        self.assertEqual(projectsync.preset_label("Spooler/"), "Spooler/")   # nothing else in it: as given
        self.assertEqual(projectsync.preset_label(" @Kobra X"), "@Kobra X")
        self.assertEqual(projectsync.preset_label(None), "")
        self.assertEqual(projectsync.preset_label("Generic PLA 打印 @Anycubic Kobra X"), "Generic PLA 打印")

    def test_summary_ok_warn_error(self):
        self.assertEqual(projectsync.summary([], []), {"severity": "ok", "text": projectsync.TEXT["en"]["same"]})
        warn = projectsync.summary([[1, "A"]], [["add_slots", 2], ["add_slots", 2], ["colour_by_hand", None]])
        self.assertEqual(warn["severity"], "warn")
        self.assertEqual(warn["text"].count("Add 2 filament slots"), 1)
        err = projectsync.summary([[1, "A"]], [["slot_failed", 3], ["slot_failed", 1], ["slot_failed", 3]], "de")
        self.assertEqual(err["severity"], "error")
        self.assertTrue(err["text"].endswith("Nicht geändert: Filament 3, 1."))
        self.assertEqual(projectsync.text([], [["slot_failed", 2]]), projectsync.summary([], [["slot_failed", 2]])["text"])


# ====================================================================== plugin.py: fakes and isolation

_REAL_LOG = plugin.log
_GLOBALS = ("_service", "_storage_dir", "_store", "_link", "_queue_on_main", "_agent_seen", "_last_hints", "_last_setup",
            "_last_spooler", "_host_lang", "_page_cap", "_user_presets_failed", "_bridge")
_SETS = ("_granted", "_refused", "_live_agents", "_preset_notices", "_agent_host_done", "_bridge_done", "_pipeline_done")


class FPreset:
    """A filament preset as orca.host exposes it."""

    def __init__(self, name, bundle_id="", compatible=True, user=False, file="", config=None):
        self.name, self.bundle_id, self.is_compatible, self.file = name, bundle_id, compatible, file
        self._user, self._config = user, config or {}

    def is_user(self):
        return self._user

    def config_value(self, key):
        return self._config.get(key)


class PPreset:
    def __init__(self, name, config):
        self.name, self._config = name, config

    def config_value(self, key):
        return self._config.get(key)


class FakeBundle:
    def __init__(self, printer=None, full=None, filaments=(), project=(), name="Anycubic Kobra X 0.4 nozzle"):
        self.printer, self.full = PPreset(name, dict(printer or {})), dict(full or {})
        self._filaments, self.project = list(filaments), list(project)
        self.filaments = types.SimpleNamespace(size=lambda: len(self._filaments), preset=lambda i: self._filaments[i])

    def current_printer_preset(self):
        return self.printer

    def current_process_preset(self):
        return PPreset("0.20mm Standard", {})

    def full_config_value(self, key):
        return self.full.get(key)

    def current_filament_preset_names(self):
        return list(self.project)


def FakeSvc():
    """A Service: every call recorded; lock, target, spools, bindings and connections real values."""
    svc = mock.MagicMock()
    svc.lock = threading.Lock()
    svc.target, svc.spools, svc.bindings, svc.connections, svc.cloud = None, [], {}, {}, None
    svc.view_for.return_value = None
    return svc


class PluginCase(unittest.TestCase):
    """Every plugin module global a test may change is restored; a storage folder of its own, no service."""

    def setUp(self):
        for name in _GLOBALS:
            self.patch(plugin, name, getattr(plugin, name))
        for name in _SETS:
            self.patch(plugin, name, set(getattr(plugin, name)))
        self.storage = _tmpdir(self)
        plugin._storage_dir, plugin._store, plugin._service, plugin._link = self.storage, None, None, None
        plugin._queue_on_main = None
        self.logs = []
        real_log = plugin.log
        self.patch(plugin, "log", lambda msg: (self.logs.append(str(msg)), real_log(msg)) and None)
        self.addCleanup(plugin.i18n.set_language, "en")
        self.addCleanup(self._close_service)

    @staticmethod
    def _close_service():
        """A real Service the test started (register_capabilities' guide does, through service()) is closed before the
        globals are put back: its tracker thread would otherwise write its ledger in this test's storage folder later,
        inside another test (an audit-guard denial in test_plugin.Guarded)."""
        svc = plugin._service
        if isinstance(svc, plugin.Service) and not svc.closed:
            svc.close()

    def patch(self, obj, name, value):
        p = mock.patch.object(obj, name, value)
        p.start()
        self.addCleanup(p.stop)
        return value

    def bundle(self, **kw):
        b = FakeBundle(**kw)
        self.patch(orca.host, "preset_bundle", lambda: b)
        return b

    def logged(self, text):
        return any(text in line for line in self.logs)


# ====================================================================== plugin.py: small helpers

class Helpers(PluginCase):
    def test_log_goes_to_stderr_which_orcaslicer_keeps(self):
        # OrcaSlicer 2.5 tees only sys.stderr into <data folder>/log/python_*.log; stdout goes nowhere on Windows
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            _REAL_LOG("kept line")
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(err.getvalue(), "[kobracontrol] kept line\n")

    def test_log_survives_a_console_that_cannot_print_unicode(self):
        printed = []

        def fake_print(line, file=None):
            if not line.isascii():
                raise UnicodeEncodeError("ascii", line, 0, 1, "nope")
            printed.append(line)
        with mock.patch("builtins.print", fake_print), mock.patch.object(sys, "stderr", types.SimpleNamespace(encoding=None)):
            _REAL_LOG("Drucker «Küche»")
        self.assertEqual(printed, ["[kobracontrol] Drucker ?K?che?"])
        self.assertTrue(plugin._log_tail.lines()[-1].endswith("[kobracontrol] Drucker «Küche»"))

    def test_host_of_edge_forms(self):
        self.assertEqual(plugin.host_of("cloud:12345"), "cloud:12345")
        self.assertEqual(plugin.host_of("http://[fd00::5]:18910/x"), "fd00::5")
        self.assertEqual(plugin.host_of("[fe80::1]"), "fe80::1")
        self.assertEqual(plugin.host_of("fe80::1"), "fe80::1")   # bare IPv6: no port to strip
        self.assertEqual(plugin.host_of(' "10.0.0.2:80" '), "10.0.0.2")
        self.assertEqual(plugin.host_of(None), "")
        self.assertEqual(plugin.host_of(12), "")

    def test_json_for_html_cannot_close_the_script(self):
        text = plugin.json_for_html({"x": "</script><b>&amp;"})
        self.assertNotIn("<", text)
        self.assertNotIn(">", text)
        self.assertNotIn("&", text)
        self.assertEqual(json.loads(text), {"x": "</script><b>&amp;"})

    def test_preset_printer_without_a_bundle(self):
        self.patch(orca.host, "preset_bundle", _Raises())
        self.assertEqual(plugin.preset_printer(), ("", 0.0))
        self.assertTrue(self.logged("printer preset not readable"))

    def test_preset_printer_falls_back_to_the_full_config(self):
        self.bundle(printer={"printer_model": "", "nozzle_diameter": ""},
                    full={"printer_model": '"Anycubic Kobra X"', "nozzle_diameter": "0.6,0.6"})
        self.assertEqual(plugin.preset_printer(), ("Anycubic Kobra X", 0.6))

    def test_nozzle_diameter_rejects_nonsense(self):
        for value in ("nan", "inf", "-0.4", "abc", None, [], "5", 0):
            self.assertEqual(plugin.nozzle_diameter_of(value), 0.0, value)
        self.assertEqual(plugin.nozzle_diameter_of(("0.2", "0.4")), 0.2)



class ServiceShared(PluginCase):
    def test_the_running_service_gets_the_link_publish_and_folder(self):
        svc = FakeSvc()
        svc.diag_dir = ""
        svc.shared_printers = lambda: []
        plugin._service = svc
        plugin._link = _Link("root", "", None)
        published = lambda m: None   # noqa: E731
        self.assertIs(plugin.service(published), svc)
        self.assertIs(svc.publish, published)
        self.assertEqual(svc.diag_dir, os.path.join(self.storage, diagnostics.FOLDER))
        self.assertIs(svc.peers, plugin._link)
        self.assertIs(plugin._link.presence.printers, svc.shared_printers)
        self.assertIsNone(svc.cloud)   # the cloud is off: no account
        svc.cloud = "account"
        plugin._link = None
        self.assertIs(plugin.service(), svc)
        self.assertIs(svc.publish, published)   # no new publish: the last one stays
        self.assertEqual(svc.cloud, "account")   # already set: not synced again here


class Storage(PluginCase):
    def test_storage_unknown_is_empty_and_asked_again(self):
        plugin._storage_dir = None
        with mock.patch.object(orca.host.plugin, "storage", _Raises(PermissionError("outside a callback"))):
            self.assertEqual(plugin._storage(), "")
            self.assertEqual(plugin.cert_dir(), "")
            with self.assertRaises(RuntimeError):
                plugin._storage_or_raise()
        self.assertTrue(self.logged("no storage folder (outside a callback)"))
        with mock.patch.object(orca.host.plugin, "storage", lambda: ""):
            self.assertEqual(plugin._storage(), "")
            self.assertIsNone(plugin._storage_dir)
        folder = _tmpdir(self)
        with mock.patch.object(orca.host.plugin, "storage", lambda: folder):
            self.assertEqual(plugin._storage(), folder)
        with mock.patch.object(orca.host.plugin, "storage", _Raises()):
            self.assertEqual(plugin._storage(), folder)   # kept for the worker threads
        self.assertEqual(plugin.cert_dir(), os.path.join(folder, plugin.TLS_DIR))

    def test_without_storage_and_capability_settings_are_not_kept(self):
        plugin._storage_dir = None
        with mock.patch.object(orca.host.plugin, "storage", lambda: None):
            store = plugin.get_store()
            store.update({"host": "10.0.0.2"})
            self.assertIsNone(plugin._store)
            self.assertEqual(plugin.get_store().effective()["host"], "")

    def test_without_storage_settings_live_in_the_capability_config(self):
        plugin._storage_dir = None
        cap = types.SimpleNamespace(config=json.dumps({"other": 1, "kobra_settings": {"host": "10.0.0.3"}}))
        cap.get_config = lambda: cap.config
        cap.save_config = lambda text: setattr(cap, "config", text)
        with mock.patch.object(orca.host.plugin, "storage", lambda: None):
            store = plugin.get_store(cap)
            self.assertEqual(store.effective()["host"], "10.0.0.3")
            store.update({"printer_name": "Küche"})
        saved = json.loads(cap.config)
        self.assertEqual(saved["other"], 1)
        self.assertEqual(saved["kobra_settings"]["printer_name"], "Küche")
        self.assertIs(plugin.get_store(), store)   # kept from now on

    def test_capability_config_that_is_not_an_object(self):
        for text in ("not json", None, "[1, 2]", '"x"'):
            cap = types.SimpleNamespace(get_config=lambda t=text: t)
            self.assertEqual(plugin._cap_config(cap), {}, text)


class Language(PluginCase):
    def test_host_language_forms(self):
        plugin._host_lang = "de"
        self.assertEqual(plugin._host_language(ui=False), "de")   # a bridge thread never asks the host
        self.assertFalse(hasattr(orca.host, "app_language"))   # ORG-001: no released OrcaSlicer has it
        with mock.patch.object(orca.host, "app_info", lambda: {"version": "2.5.3", "language": "ru_RU"}):
            self.assertEqual(plugin._host_language(), "ru_RU")   # OrcaSlicer 2.5's app_info()
        with mock.patch.object(orca.host, "app_info", _Raises()):   # an older build: app_language, if it has one
            with mock.patch.object(orca.host, "app_language", lambda: "pl", create=True):
                self.assertEqual(plugin._host_language(), "pl")
            with mock.patch.object(orca.host, "app_language", "es", create=True):
                self.assertEqual(plugin._host_language(), "es")
            for odd in ("", 42, None):
                with mock.patch.object(orca.host, "app_language", odd, create=True):
                    self.assertIsNone(plugin._host_language())
            plugin._host_lang = "pl"
            self.assertIsNone(plugin._host_language())   # neither one
            self.assertEqual(plugin._host_lang, "pl")   # unreadable: the last one stays
        with mock.patch.object(orca.host, "app_info", lambda: {"version": "2.5.3"}), \
                mock.patch.object(orca.host, "app_language", "de", create=True):
            self.assertEqual(plugin._host_language(), "de")   # app_info without a language

    def test_unreadable_settings_keep_the_language(self):
        plugin.i18n.set_language("de")
        self.patch(plugin, "get_store", _Raises(OSError("disk gone")))
        plugin.sync_language()
        self.assertEqual(plugin.i18n.language(), "de")
        self.assertTrue(self.logged("language not read (disk gone)"))


class PageHtml(PluginCase):
    def test_boot_data_is_embedded_and_unknown_preference_is_auto(self):
        html = plugin.page_html("klingon", ui=False)
        boot = _boot_of(html)
        self.assertEqual(boot["pref"], "auto")
        self.assertEqual(boot["mode"], "app")

    def test_a_print_page_too_big_for_webview2_drops_the_plate_image(self):
        data = {"job": {"name": "cube", "thumbnail": "data:image/png;base64," + "A" * (plugin.WEBVIEW_PAGE_LIMIT + 10)}}
        html = plugin.page_html("en", "print", data, ui=False)
        self.assertLess(len(html.encode("utf-8")), plugin.WEBVIEW_PAGE_LIMIT)
        self.assertEqual(_boot_of(html)["data"]["job"], {"name": "cube", "thumbnail": ""})
        self.assertTrue(self.logged("the plate image is left out"))
        self.assertTrue(data["job"]["thumbnail"])   # the caller's data is not changed

    def test_a_big_page_without_an_image_is_served_as_is(self):
        data = {"job": {"name": "x" * (plugin.WEBVIEW_PAGE_LIMIT + 10), "thumbnail": ""}}
        html = plugin.page_html("en", "print", data, ui=False)
        self.assertGreater(len(html.encode("utf-8")), plugin.WEBVIEW_PAGE_LIMIT)

    def test_icon_asset_is_png(self):
        self.assertTrue(plugin._asset("icon.png").startswith(b"\x89PNG"))
        with self.assertRaises(OSError):
            plugin._asset("missing.html")


def _boot_of(html):
    """The boot object page_html wrote into the page."""
    return json.loads(html.split('id="kobra-boot">', 1)[1].split("</script>", 1)[0])


# ====================================================================== plugin.py: print setup without printer agents

import test_noagent  # noqa: E402
import bridge  # noqa: E402


class SetupChoices(PluginCase):
    def setUp(self):
        super().setUp()
        self.patch(plugin, "_setups", {})

    def test_old_choices_are_dropped_when_a_new_one_is_kept(self):
        with mock.patch.object(plugin.time, "time", lambda: 1000.0):
            old = plugin.keep_setup({"name": "old"})
        with mock.patch.object(plugin.time, "time", lambda: 1000.0 + plugin.SETUP_TTL + 1):
            new = plugin.keep_setup({"name": "new"})
            self.assertEqual(set(plugin._setups), {new})
            self.assertIsNone(plugin.take_setup({"id": old}))
            self.assertEqual(plugin.take_setup({"id": new})["name"], "new")
            self.assertIsNone(plugin.take_setup({"id": new}))   # once

    def test_a_clock_set_back_keeps_the_choice(self):
        with mock.patch.object(plugin.time, "time", lambda: 5000.0):
            key = plugin.keep_setup({"name": "x"})
        with mock.patch.object(plugin.time, "time", lambda: 10.0):   # NTP fixed the clock meanwhile
            self.assertEqual(plugin.take_setup({"id": key})["name"], "x")

    def test_markers_that_name_no_choice(self):
        plugin.keep_setup({"name": "x"})
        for marker in (None, "id", {"id": 5}, {"id": None}, {}, {"id": "nope"}, ["id"]):
            self.assertIsNone(plugin.take_setup(marker), marker)
        self.assertEqual(len(plugin._setups), 1)


class PrintSetupJob(PluginCase):
    setup = {"host": "10.0.0.2", "name": "cube", "trays": [0], "filaments": [], "task": {}, "auto_feed": None,
             "weights": {0: 3.0}}

    def test_a_printer_refusal_is_a_502(self):
        svc = FakeSvc()
        svc.print_job.side_effect = kobra.KobraError("the printer is busy")
        with self.assertRaises(bridge.Refused) as caught:
            plugin._print_setup_job(svc, "/x.gcode", "", {**self.setup, "remember": lambda: None})
        self.assertEqual((caught.exception.status, str(caught.exception)), (502, "the printer is busy"))

    def test_options_not_remembered_still_prints(self):
        svc = FakeSvc()
        svc.print_job.return_value = "cube"

        def remember():
            raise PermissionError("settings.json is read-only")
        self.assertEqual(plugin._print_setup_job(svc, "/x.gcode", "", {**self.setup, "remember": remember}), {"name": "cube"})
        self.assertEqual(svc.print_job.call_args[0][3], "cube")   # no filename: the setup's name
        self.assertTrue(self.logged("options not remembered (settings.json is read-only)"))

    def test_a_task_name_edited_in_the_window_names_the_print(self):
        """Review r5 (Gemini): OrcaSlicer's upload always has a file name, so the edited name was never used."""
        svc = FakeSvc()
        plugin._print_setup_job(svc, "/x.gcode", "cube.gcode", {**self.setup, "name": "Cube v2", "sliced_name": "cube",
                                                                 "remember": lambda: None})
        self.assertEqual(svc.print_job.call_args[0][3], "Cube v2")
        plugin._print_setup_job(svc, "/x.gcode", "renamed.gcode", {**self.setup, "sliced_name": "cube",
                                                                    "remember": lambda: None})
        self.assertEqual(svc.print_job.call_args[0][3], "renamed.gcode")   # not edited: OrcaSlicer's upload name
        plugin._print_setup_job(svc, "/x.gcode", "a.gcode", {**self.setup, "name": "a b", "sliced_name": "a  b",
                                                              "remember": lambda: None})
        self.assertEqual(svc.print_job.call_args[0][3], "a.gcode")   # only the field's own clean-up: not edited

    def test_notice_goes_to_the_service(self):
        svc = FakeSvc()
        plugin._print_setup_job(svc, "/x.gcode", "named.gcode", {**self.setup, "remember": lambda: None})
        svc.print_job.call_args[1]["notice"]("hello")
        svc._notice.assert_called_once_with("hello")


class CancelCheck(unittest.TestCase):
    def test_every_form_of_cancelled(self):
        self.assertTrue(plugin._cancel_check(types.SimpleNamespace(cancelled=True))())
        self.assertTrue(plugin._cancel_check(types.SimpleNamespace(canceled=lambda: 1))())
        self.assertFalse(plugin._cancel_check(types.SimpleNamespace(cancelled=lambda: False))())
        self.assertFalse(plugin._cancel_check(types.SimpleNamespace())())
        self.assertFalse(plugin._cancel_check(types.SimpleNamespace(cancelled=_Raises()))())


class PipelineStep(PluginCase):
    def ctx(self, step=None):
        return types.SimpleNamespace(step=step or orca.slicing.Step.psGCodePostProcess)

    def test_names_and_config(self):
        cap = plugin.KobraPrintSetup()
        self.assertEqual(cap.get_name(), plugin.PIPELINE_NAME)
        self.assertEqual(cap.get_default_config(), {})

    def test_other_steps_are_skipped(self):
        self.patch(plugin, "print_setup", _Raises(AssertionError("not called")))
        self.assertEqual(plugin.KobraPrintSetup().execute(self.ctx(orca.slicing.Step.psSkirtBrim)).status, "skipped")

    def test_outcomes(self):
        cap = plugin.KobraPrintSetup()
        self.patch(plugin, "print_setup", lambda ctx: None)
        self.assertEqual(cap.execute(self.ctx()).status, "skipped")
        self.patch(plugin, "print_setup", lambda ctx: "done")
        self.assertEqual((cap.execute(self.ctx()).status, cap.execute(self.ctx()).message), ("success", "done"))
        self.patch(plugin, "print_setup", _Raises(printsetup.Cancelled()))
        result = cap.execute(self.ctx())
        self.assertEqual((result.status, result.message), ("failure", "Kobra print setup: cancelled, nothing was sent."))
        self.patch(plugin, "print_setup", _Raises(kobra.KobraError("no printer found")))
        result = cap.execute(self.ctx())
        self.assertEqual((result.status, result.message), ("failure", "Kobra print setup: no printer found"))
        self.assertTrue(self.logged("print setup failed"))

    def test_without_the_window_the_choice_is_written_into_the_gcode(self):
        self.patch(plugin, "_setups", {})
        plugin.get_store().update({"print_dialog": False, "bridge_port": 8765})
        svc = FakeSvc()
        svc.target = object()   # already located: no preset read from this thread
        svc.wait_located.return_value = types.SimpleNamespace(host="10.0.0.2")
        svc.check_gcode.return_value = []
        self.patch(plugin, "service", lambda publish=None: svc)
        path = test_noagent.gcode_file(self.storage)
        ctx = test_noagent.slicing_ctx(path)
        ctx.output_name = "Würfel.gcode.3mf"
        text = plugin.print_setup(ctx)
        self.assertIn("Kobra print setup done", text)
        svc.set_target.assert_not_called()
        key = printsetup.read_setup(path)["id"]
        choice = plugin._setups[key]
        self.assertEqual((choice["host"], choice["name"], choice["trays"]), ("10.0.0.2", "Würfel", [-1]))
        self.assertEqual(choice["sliced_name"], "Würfel")   # filament 2 unused (0 g)
        self.assertEqual(choice["weights"], {0: 3.0})

    def test_prints_that_are_not_ours(self):
        plugin.get_store().update({"bridge_port": 8765})
        self.patch(plugin, "service", _Raises(AssertionError("not called")))
        for ctx in (test_noagent.slicing_ctx("/x", host=""), test_noagent.slicing_ctx("/x", host="File"),
                    test_noagent.slicing_ctx("/x", print_host="10.0.0.9:80"),
                    test_noagent.slicing_ctx("/x", print_host="localhost:8766")):
            self.assertIsNone(plugin.print_setup(ctx))
        self.assertTrue(plugin.is_bridge_host("http://LOCALHOST:8765/api"))


class Automagic(PluginCase):
    def test_no_preset_bundle_yet(self):
        self.patch(plugin, "bridge_plan", _Raises(RuntimeError("no bundle")))
        self.patch(plugin, "apply_bridge_plan", _Raises(AssertionError("not called")))
        plugin.automagic()
        self.assertTrue(self.logged("print host setup not checked"))

    def test_a_plan_is_written_on_a_plugin_thread(self):
        seen = []
        self.patch(plugin, "bridge_plan", lambda: ("printer", None))
        self.patch(plugin, "apply_bridge_plan", lambda plan: seen.append((plan, threading.current_thread().name)))
        plugin.automagic()
        wait(lambda: seen)
        self.assertEqual(seen, [(("printer", None), "kobracontrol-presets")])

    def test_nothing_to_do(self):
        self.patch(plugin, "bridge_plan", lambda: None)
        with mock.patch.object(plugin.threading, "Thread", _Raises(AssertionError("no thread"))):
            plugin.automagic()


# ====================================================================== plugin.py: the UI thread from workers

class OnMain(PluginCase):
    def setUp(self):
        super().setUp()
        self.patch(plugin, "UI_WAIT", 0.05)

    def test_without_queue_on_main_read_on_ui_reads_here(self):
        self.assertEqual(plugin.read_on_ui(lambda: 7), 7)
        self.assertEqual(plugin.on_main("k", lambda: 7, "default"), "default")

    def test_a_ui_thread_that_never_answers(self):
        queued, ran = [], []
        plugin._queue_on_main = queued.append
        with self.assertRaises(kobra.KobraError):
            plugin.read_on_ui(lambda: ran.append(1))
        queued[0]()   # the UI thread gets to it after the worker gave up: nothing runs
        self.assertEqual(ran, [])

    def test_a_late_start_is_not_run(self):
        queued, ran = [], []
        plugin._queue_on_main = queued.append
        self.assertEqual(plugin.on_main("k", lambda: ran.append(1) or "v", "default"), "default")
        queued[0]()
        self.assertEqual(ran, [])

    def test_a_started_read_is_waited_for(self):
        started = threading.Event()

        def queue(task):
            threading.Thread(target=task, daemon=True).start()

        def slow():
            started.set()
            time.sleep(0.2)   # longer than UI_WAIT: a dialog of its own may be up
            return "answer"
        plugin._queue_on_main = queue
        self.assertEqual(plugin.on_main("k", slow, "default"), "answer")
        self.assertTrue(started.is_set())

    def test_queue_on_main_raising(self):
        plugin._queue_on_main = _Raises(RuntimeError("host shutting down"))
        self.assertEqual(plugin.on_main("k", lambda: 1, "default"), "default")
        self.assertTrue(self.logged("queue_on_main failed"))

    def test_a_raising_read_gives_the_default(self):
        plugin._queue_on_main = lambda task: task()
        self.assertEqual(plugin.on_main("k", _Raises(ValueError("bad")), "default"), "default")
        self.assertTrue(self.logged("host callback k failed"))

    def test_ui_call(self):
        self.assertEqual(plugin.ui_call(False, "k", lambda: 3), 3)
        with self.assertRaises(plugin.TabOnly) as caught:
            plugin.ui_call(True, "k", lambda: 3)
        self.assertEqual(str(caught.exception), "This works in the Kobra Control tab.")
        plugin._queue_on_main = lambda task: task()
        self.assertEqual(plugin.ui_call(True, "k", lambda: 4), 4)


class SyncReads(PluginCase):
    def test_reads_what_a_sync_needs(self):
        self.bundle(printer={"printer_model": "Anycubic Kobra X"},
                    full={"filament_colour": "#FF0000;#00FF00"},
                    filaments=[FPreset("Generic PLA @System"), FPreset("Old PETG", compatible=False),
                               FPreset("Spooler PLA", bundle_id="spooler"),
                               FPreset("Mine", user=True, file="/u/Mine.json", config={"inherits": '"Generic PLA"'})],
                    project=["Generic PLA @System", "Mine", "Generic PLA @System"])
        reads = plugin.sync_reads()
        self.assertEqual(reads["available"], ["Generic PLA @System", "Spooler PLA", "Mine"])
        self.assertEqual(reads["project"], [{"preset": "Generic PLA @System", "colour": "#FF0000"},
                                            {"preset": "Mine", "colour": "#00FF00"},
                                            {"preset": "Generic PLA @System", "colour": ""}])   # fewer colours than slots
        self.assertEqual(reads["users"], [{"name": "Mine", "compatible": True, "file": "/u/Mine.json", "inherits": "Generic PLA"}])
        self.assertEqual([p["name"] for p in reads["presets"]], ["Spooler PLA"])
        self.assertEqual(reads["own"], [])

    def test_unreadable_user_presets_are_logged_once(self):
        b = self.bundle(filaments=[FPreset("x")])
        b._filaments[0].is_user = _Raises(RuntimeError("binding missing"))
        self.assertEqual(plugin._user_presets_safe(), [])
        self.assertEqual(plugin._user_presets_safe(), [])
        self.assertEqual(sum("own filament presets not readable" in line for line in self.logs), 1)

    def test_own_ofd_presets_unreadable(self):
        self.patch(orca.host, "preset_bundle", _Raises(RuntimeError("no bundle")))
        self.assertEqual(plugin._own_ofd_presets(), [])
        self.assertTrue(self.logged("own OFD presets not readable"))


class NotifySync(PluginCase):
    def test_error_uses_the_warning_level_when_there_is_one(self):
        pushed = []
        ui = types.SimpleNamespace(NotificationLevel=types.SimpleNamespace(RegularNotificationLevel=1, WarningNotificationLevel=2),
                                   push_notification=lambda level, text: pushed.append((level, text)))
        self.patch(orca.host, "ui", ui)
        plugin.notify_sync({"severity": "error", "text": "Not changed: filament 2."})
        plugin.notify_sync({"severity": "warn", "text": "w"})
        self.assertEqual(pushed, [(2, "Kobra Control: Not changed: filament 2."), (1, "Kobra Control: w")])

    def test_a_failing_notification_is_only_logged(self):
        self.patch(orca.host, "ui", _Raises(RuntimeError("UI gone")))
        plugin.notify_sync({"severity": "ok", "text": "x"})
        self.assertTrue(self.logged("notification failed"))


class SyncScript(PluginCase):
    def test_name(self):
        self.assertEqual(plugin.SyncSlotsToProject().get_name(), "Sync Kobra slots to project filaments")

    def run_script(self, result=None, error=None, target=None):
        svc = FakeSvc()
        svc.target = target
        svc.wait_located.return_value = types.SimpleNamespace(host="10.0.0.2")
        self.patch(plugin, "service", lambda publish=None: svc)
        self.patch(plugin, "preset_hints_from_worker", lambda s: ("10.0.0.2", "Kobra", ""))
        self.patch(plugin, "read_on_ui", lambda fn: {"reads": True})
        self.patch(plugin, "sync_to_project", _Raises(error) if error else (lambda s, reads: result))
        return plugin.SyncSlotsToProject().execute(), svc

    def test_locates_first_when_the_tab_never_was_open(self):
        out, svc = self.run_script({"severity": "ok", "text": "Project filaments set from the printer."})
        self.assertEqual((out.status, out.message), ("success", "Project filaments set from the printer."))
        self.assertEqual(svc.set_target.call_args[0][0].preset_host, "10.0.0.2")
        svc.ready.assert_called_once_with("10.0.0.2")

    def test_a_failed_slot_is_skipped_not_success(self):
        out, svc = self.run_script({"severity": "error", "text": "Not changed: filament 1."}, target=object())
        self.assertEqual((out.status, out.message), ("skipped", "Not changed: filament 1."))
        svc.set_target.assert_not_called()

    def test_an_unreachable_printer(self):
        out, _ = self.run_script(error=kobra.KobraError("the printer is not connected"))
        self.assertEqual((out.status, out.message), ("skipped", "Couldn't reach the printer: the printer is not connected"))

    def test_sync_to_project_with_a_disconnected_printer(self):
        svc = FakeSvc()
        svc.target = types.SimpleNamespace(host="10.0.0.2")
        svc.view_for.return_value = {"connected": False}
        with self.assertRaises(kobra.KobraError):
            plugin.sync_to_project(svc, {"presets": [], "label": "", "users": [], "own": [], "project": [], "available": []})
        svc.target = None
        with self.assertRaises(kobra.KobraError):
            plugin.sync_to_project(svc, {"presets": [], "label": "", "users": [], "own": [], "project": [], "available": []})


# ====================================================================== plugin.py: Spooler link and state

class _Presence:
    def __init__(self):
        self.started = self.stopped = 0

    def start(self):
        self.started += 1

    def stop(self):
        self.stopped += 1


class _Link:
    def __init__(self, root, version, log):
        self.root, self.presence = root, _Presence()


class SpoolerLinkEdges(PluginCase):
    def test_started_once_under_orcaslicers_data_folder(self):
        root = _tmpdir(self)
        os.makedirs(os.path.join(root, "system"))   # OrcaSlicer's data folder always holds it
        plugin._storage_dir = os.path.join(root, "orca_plugins", "kobracontrol")
        svc = FakeSvc()
        svc.shared_printers = lambda: []
        plugin._service = svc
        self.patch(plugin.peers, "SpoolerLink", _Link)
        link = plugin.start_link()
        self.assertEqual(link.root, root)
        self.assertEqual(link.presence.started, 1)
        self.assertIs(link.presence.locations, plugin.presence_locations)
        self.assertIs(svc.peers, link)
        self.assertIs(link.presence.printers, svc.shared_printers)
        self.assertIs(plugin.start_link(), link)   # already running
        self.assertEqual(link.presence.started, 1)
        plugin.stop_link()
        self.assertIsNone(svc.peers)
        self.assertIsNone(plugin._link)
        self.assertEqual(link.presence.stopped, 1)
        plugin.stop_link()   # twice: nothing left to stop
        self.assertEqual(link.presence.stopped, 1)

    def test_without_a_service_the_link_waits_for_one(self):
        root = _tmpdir(self)
        os.makedirs(os.path.join(root, "system"))   # OrcaSlicer's data folder always holds it
        plugin._storage_dir = os.path.join(root, "orca_plugins", "kobracontrol")
        self.patch(plugin.peers, "SpoolerLink", _Link)
        link = plugin.start_link()
        self.assertFalse(hasattr(link.presence, "printers"))
        plugin.stop_link()
        self.assertEqual(link.presence.stopped, 1)

    def test_storage_outside_orcaslicer_has_no_link(self):
        self.patch(plugin.peers, "SpoolerLink", _Raises(AssertionError("not made")))
        self.assertIsNone(plugin.start_link())
        self.assertTrue(self.logged("no OrcaSlicer data folder found"))


class SpoolerState(PluginCase):
    def test_a_bridge_thread_never_asks_the_host(self):
        self.patch(orca.host, "preset_bundle", _Raises(AssertionError("host asked")))
        plugin._last_spooler = None
        self.assertEqual(plugin.spooler_state(ui=False), {"installed": False, "presets": 0, "url": plugin.spooler_bridge.URL})
        plugin._last_spooler = {"installed": True, "presets": 2, "url": "u"}
        state = plugin.spooler_state(ui=False)
        state["installed"] = False
        self.assertTrue(plugin._last_spooler["installed"])   # a copy

    def test_every_host_read_failing_reads_as_not_installed(self):
        self.patch(orca.host.preset.bundles, "list_ids", _Raises())
        self.patch(orca.host, "preset_bundle", _Raises())
        plugin._storage_dir = None
        self.patch(orca.host.plugin, "storage", lambda: "")
        self.assertEqual(plugin.spooler_state(), {"installed": False, "presets": 0, "url": plugin.spooler_bridge.URL})

    def test_spoolers_settings_file_counts(self):
        root = _tmpdir(self)
        os.makedirs(os.path.join(root, "system"))   # OrcaSlicer's data folder always holds it
        plugin._storage_dir = os.path.join(root, "orca_plugins", "kobracontrol")
        os.makedirs(os.path.join(root, "spooler"))
        with open(os.path.join(root, "spooler", plugin.spooler_bridge.SETTINGS_FILE), "w") as f:
            f.write("{}")
        self.bundle(filaments=[FPreset("Spooler PLA", bundle_id="spooler"), FPreset("x", bundle_id=None)])
        self.patch(orca.host.preset.bundles, "list_ids", lambda: [])
        self.assertEqual(plugin.spooler_state(), {"installed": True, "presets": 1, "url": plugin.spooler_bridge.URL})


class CertificateState(PluginCase):
    def test_saved_bundled_or_none(self):
        self.patch(certs, "context", lambda *a: object())
        self.assertEqual(plugin.certificate_state(), {"found": True, "source": "saved"})
        self.patch(certs, "context", _Raises(certs.CertError("damaged")))
        self.patch(certs, "bundled", lambda: True)
        self.assertEqual(plugin.certificate_state(), {"found": True, "source": "bundled"})
        self.patch(certs, "bundled", lambda: False)
        self.assertEqual(plugin.certificate_state(), {"found": False})


# ====================================================================== plugin.py: presets

class PresetReads(PluginCase):
    def test_agent_address_without_a_bundle_uses_the_connected_printer(self):
        self.patch(orca.host, "preset_bundle", _Raises())
        self.assertEqual(plugin.agent_address(("10.0.0.2:80", "10.0.0.2")), ("10.0.0.2:80", "10.0.0.2"))
        self.assertTrue(self.logged("printer preset not readable"))
        self.assertEqual(plugin.agent_address(), ("", ""))
        svc = FakeSvc()
        svc.target = types.SimpleNamespace(host="10.0.0.7")
        plugin._service = svc
        self.assertEqual(plugin.agent_address(), ("10.0.0.7", "10.0.0.7"))

    def test_agent_address_from_the_preset_with_its_port(self):
        self.bundle(printer={"print_host": "https://10.0.0.3:18910/api", "printhost_port": "8080"})
        self.assertEqual(plugin.agent_address(("x", "y")), ("10.0.0.3:8080", "10.0.0.3"))
        self.bundle(printer={"print_host": "http://"})   # nothing after the scheme: no address
        self.assertEqual(plugin.agent_address(("x", "y")), ("x", "y"))

    def test_ui_preset_hints_without_a_bundle_keep_the_last(self):
        plugin._last_hints = ("10.0.0.2", "Kobra", "")
        self.patch(orca.host, "preset_bundle", _Raises())
        self.assertEqual(plugin.ui_preset_hints(), ("", "", ""))
        self.assertEqual(plugin._last_hints, ("10.0.0.2", "Kobra", ""))

    def test_a_cloud_printer_is_no_lan_hint(self):
        self.bundle(printer={"printer_agent": "kobracontrol", "print_host": "cloud:123"})
        self.assertEqual(plugin.preset_hints(), ("", "Anycubic Kobra X 0.4 nozzle", "kobracontrol"))

    def test_gcode_problems_unreadable_or_other_printer(self):
        self.patch(orca.host, "preset_bundle", _Raises())
        self.assertEqual(plugin.ui_preset_gcode_problems(), [])
        self.assertTrue(self.logged("printer preset not checked"))
        self.bundle(printer={"printer_model": "Snapmaker U1", "gcode_skip_config_block": "1"}, name="Snapmaker U1")
        self.assertEqual(plugin.ui_preset_gcode_problems(), [])

    def test_gcode_warnings_translated_with_values(self):
        self.bundle(printer={"printer_agent": "kobracontrol", "gcode_skip_config_block": "true", "thumbnails": "96x96/JPG"})
        plugin._queue_on_main = lambda task: task()
        warnings = plugin.preset_gcode_warnings()
        self.assertEqual(len(warnings), 2)
        self.assertTrue(any("96x96/JPG" in w for w in warnings))

    def test_gcode_warnings_when_the_check_fails(self):
        self.patch(plugin, "on_main", _Raises(RuntimeError("boom")))
        self.assertEqual(plugin.preset_gcode_warnings(), [])
        self.assertTrue(self.logged("printer preset not checked (boom)"))


class _PrinterTx:
    def __init__(self, target, fail=None):
        self.target_name, self.values, self.committed, self.fail = target, {}, False, fail

    def set(self, key, value):
        self.values[key] = value

    def commit(self):
        if self.fail:
            raise self.fail
        self.committed = True


class AgentHost(PluginCase):
    def test_plan_only_for_our_agent_without_an_address_once(self):
        self.assertIsNone(plugin.agent_host_plan(""))
        self.bundle(printer={"printer_agent": "kobracontrol", "print_host": ""}, name="My Kobra")
        self.assertEqual(plugin.agent_host_plan("cloud:42"), ("My Kobra", "cloud:42"))
        self.assertIsNone(plugin.agent_host_plan("cloud:42"))   # once per preset per session
        self.bundle(printer={"printer_agent": "moonraker"}, name="Other")
        self.assertIsNone(plugin.agent_host_plan("10.0.0.2"))
        self.bundle(printer={"printer_agent": "kobracontrol", "print_host": "10.0.0.9"}, name="Set")
        self.assertIsNone(plugin.agent_host_plan("10.0.0.2"))

    def notifications(self, fail=False):
        pushed = []

        def push(level, text):
            if fail:
                raise RuntimeError("UI busy")
            pushed.append(text)
        self.patch(orca.host, "ui", types.SimpleNamespace(NotificationLevel=types.SimpleNamespace(RegularNotificationLevel=1),
                                                          push_notification=push))
        return pushed

    def test_writes_the_address_and_says_so(self):
        tx = _PrinterTx("My Kobra")
        self.patch(orca.host.preset.printer, "begin_update", lambda name: tx)
        pushed = self.notifications()
        plugin.apply_agent_host(("My Kobra", "10.0.0.2"))
        self.assertTrue(tx.committed)
        self.assertEqual(tx.values, {"print_host": "10.0.0.2"})
        self.assertEqual(len(pushed), 1)
        self.assertIn("My Kobra", pushed[0])

    def test_another_preset_selected_meanwhile_is_left_alone(self):
        plugin._agent_host_done.add("My Kobra")
        tx = _PrinterTx("Other")
        self.patch(orca.host.preset.printer, "begin_update", lambda name: tx)
        plugin.apply_agent_host(("My Kobra", "10.0.0.2"))
        self.assertFalse(tx.committed)
        self.assertEqual(tx.values, {})
        self.assertNotIn("My Kobra", plugin._agent_host_done)   # tried again next time

    def test_a_refused_write_and_a_refused_notification_are_only_logged(self):
        self.patch(orca.host.preset.printer, "begin_update", lambda name: _PrinterTx("K", fail=PermissionError("no")))
        plugin.apply_agent_host(("K", "10.0.0.2"))
        self.assertTrue(self.logged("printer preset address not set"))
        self.patch(orca.host.preset.printer, "begin_update", lambda name: _PrinterTx("K"))
        self.notifications(fail=True)
        plugin.apply_agent_host(("K", "10.0.0.2"))
        self.assertTrue(self.logged("notification failed"))


class Warn(PluginCase):
    def test_no_warnings_no_thread(self):
        with mock.patch.object(plugin.threading, "Thread", _Raises(AssertionError("no thread"))):
            plugin.warn([])

    def test_regular_level_without_a_warning_level_and_failures_logged(self):
        pushed = []
        done = threading.Event()

        def push(level, text):
            pushed.append((level, text))
            if len(pushed) == 2:
                done.set()
        self.patch(orca.host, "ui", types.SimpleNamespace(NotificationLevel=types.SimpleNamespace(RegularNotificationLevel=1),
                                                          push_notification=push))
        plugin.warn(["a", "b"])
        self.assertTrue(done.wait(5))
        self.assertEqual(pushed, [(1, "Kobra Control: a"), (1, "Kobra Control: b")])
        self.patch(orca.host, "ui", _Raises(RuntimeError("UI gone")))
        plugin.warn(["c"])
        wait(lambda: self.logged("notification failed"))

    def test_finished_line(self):
        self.assertEqual(plugin.finished_line("Print started", []), "Print started")
        self.assertEqual(plugin.finished_line("Print started", ["w"]), "Print started G-code warning: see the notification.")

    def test_orca_version(self):
        with mock.patch.object(orca.host, "version", lambda: (2, 5), create=True):
            self.assertEqual(plugin._orca_version(), "(2, 5)")
        with mock.patch.object(orca.host, "version", _Raises(), create=True):
            self.assertEqual(plugin._orca_version(), "?")
        self.assertEqual(plugin._orca_version(), "?")   # an OrcaSlicer without version()


# ====================================================================== plugin.py: printers in use, permissions

PRINTERS = [{"id": "a", "name": "Shop", "host": "10.0.0.2", "cloud": ""},
            {"id": "b", "name": "Home", "host": "10.0.0.3", "cloud": "77"},
            {"id": "c", "name": "Far", "host": "", "cloud": "88"}]


class SelectedHost(PluginCase):
    def test_saved_printers(self):
        store = plugin.get_store()
        store.update({"printers": PRINTERS, "active_printer": "a"})
        self.assertEqual(plugin.selected_host(), "10.0.0.2")
        store.update({"active_printer": "b"})
        self.assertEqual(plugin.selected_host(), "10.0.0.3")   # cloud off: its address over the LAN
        store.update({"cloud_enabled": True})
        self.assertEqual(plugin.selected_host(), "cloud:77")
        store.update({"cloud_enabled": False, "active_printer": "c"})
        self.assertEqual(plugin.selected_host(), "cloud:88")   # cloud only: the connection says to turn it on

    def test_no_saved_printer_is_the_cloud_or_nothing(self):
        self.assertEqual(plugin.selected_host(), "")
        plugin.get_store().update({"cloud_enabled": True, "cloud_printer": "123"})
        self.assertEqual(plugin.selected_host(), "cloud:123")


class _Agent:
    def __init__(self, host, fail=None):
        self.host, self.fail, self.attached = host, fail, []

    def attach(self, host):
        if self.fail:
            raise self.fail
        self.attached.append(host)


class FollowSelection(PluginCase):
    def test_agents_move_and_one_that_cannot_stays(self):
        plugin.get_store().update({"printers": PRINTERS, "active_printer": "a"})
        same, other, refusing, idle = _Agent("10.0.0.2"), _Agent("10.0.0.3"), \
            _Agent("10.0.0.9", kobra.KobraError("cloud off")), _Agent("")
        plugin._live_agents.update({same, other, refusing, idle})
        plugin.follow_selection()
        self.assertEqual((same.attached, other.attached, idle.attached), ([], ["10.0.0.2"], []))
        self.assertTrue(self.logged("Device tab not moved to 10.0.0.2 (cloud off)"))

    def test_no_printer_in_use_moves_nothing(self):
        agent = _Agent("10.0.0.3")
        plugin._live_agents.add(agent)
        plugin.follow_selection()
        self.assertEqual(agent.attached, [])


class PresenceLocations(PluginCase):
    def test_saved_lan_printers(self):
        plugin.get_store().update({"printers": PRINTERS})
        self.assertEqual(plugin.presence_locations(), [{"host": "10.0.0.2", "name": "Shop"}, {"host": "10.0.0.3", "name": "Home"}])

    def test_the_one_printer(self):
        self.assertEqual(plugin.presence_locations(), [])
        svc = FakeSvc()
        plugin._service = svc
        self.assertEqual(plugin.presence_locations(), [])
        svc.target = types.SimpleNamespace(host="cloud:5")
        self.assertEqual(plugin.presence_locations(), [])   # a cloud printer has no LAN address
        svc.target = types.SimpleNamespace(host="10.0.0.5")
        self.assertEqual(plugin.presence_locations(), [{"host": "10.0.0.5", "name": settings.DEFAULT_PRINTER_NAME}])
        plugin.get_store().update({"host": "10.0.0.6", "printer_name": "Küche"})
        self.assertEqual(plugin.presence_locations(), [{"host": "10.0.0.6", "name": "Küche"}])


class SyncCloud(PluginCase):
    def test_off_or_without_storage_takes_the_account_away(self):
        # and ends the cloud printers' sessions: they kept their MQTT and REST polls running on the old account
        svc = types.SimpleNamespace(cloud="account", stop_cloud=mock.Mock())
        plugin.sync_cloud(svc)
        self.assertIsNone(svc.cloud)
        self.assertEqual(svc.stop_cloud.call_count, 1)
        plugin.sync_cloud(svc)   # already off: nothing to stop
        self.assertEqual(svc.stop_cloud.call_count, 1)
        plugin.get_store().update({"cloud_enabled": True})
        svc.cloud = "account"
        self.patch(plugin, "_storage", lambda: "")
        plugin.sync_cloud(svc)
        self.assertIsNone(svc.cloud)
        self.assertEqual(svc.stop_cloud.call_count, 2)

    def test_turned_on_asks_about_each_cloud_host_without_a_dns_lookup(self):
        """Neon review #5: the hosts were asked about with socket.getaddrinfo on the UI thread, a real DNS lookup of
        each cloud host there (OrcaSlicer froze while the resolver waited). The audited urllib.Request event for
        https://<host> asks the same way, with no network I/O, and matches the load-time grant."""
        plugin.get_store().update({"cloud_enabled": True})
        made, asked = [], []
        self.patch(cloud, "Account", lambda path, log: made.append(path) or "account")
        self.patch(socket, "getaddrinfo", mock.Mock(side_effect=AssertionError("a DNS lookup on the UI thread")))

        def audit(event, *args):
            if event == "urllib.Request":
                asked.append(args[0])
                if args[0] == "https://" + cloud.MQTT_HOST:
                    raise PermissionError("refused in OrcaSlicer's dialog")
        self.patch(plugin.sys, "audit", audit)
        svc = types.SimpleNamespace(cloud=None)
        plugin.sync_cloud(svc, ask=True)
        self.assertEqual(svc.cloud, "account")
        self.assertEqual(made, [os.path.join(self.storage, cloud.TOKEN_FILE)])
        self.assertEqual(asked, ["https://" + h for h in plugin.cloud_hosts()])
        self.assertTrue(self.logged("network access to %s" % cloud.MQTT_HOST))
        plugin.sync_cloud(svc, ask=True)   # the account is kept; the hosts are asked about again
        self.assertEqual(len(made), 1)
        self.assertEqual(asked, ["https://" + h for h in plugin.cloud_hosts()] * 2)

    def test_account_made_without_asking_is_asked_about_when_turned_on(self):
        """Gemini review r1: the start wizard's cloud step ran sync_cloud(service(), ask=True); service() made the
        account first (without asking), so the ask was skipped and the sign-in failed with OrcaSlicer's refusal."""
        plugin.get_store().update({"cloud_enabled": True})
        asked = []
        self.patch(cloud, "Account", lambda path, log: "account")
        self.patch(plugin.sys, "audit", lambda event, *args: asked.append(args[0]) if event == "urllib.Request" else None)
        svc = types.SimpleNamespace(cloud=None)
        plugin.sync_cloud(svc)   # service(): made, not asked
        self.assertEqual(asked, [])
        plugin.sync_cloud(svc, ask=True)
        self.assertEqual(asked, ["https://" + h for h in plugin.cloud_hosts()])

    def test_at_load_nothing_is_looked_up(self):
        plugin.get_store().update({"cloud_enabled": True})
        self.patch(cloud, "Account", lambda path, log: "account")
        self.patch(socket, "getaddrinfo", _Raises(AssertionError("looked up")))
        svc = types.SimpleNamespace(cloud=None)
        plugin.sync_cloud(svc)
        self.assertEqual(svc.cloud, "account")


class TempGrants(PluginCase):
    def test_windows_temp_folder_is_the_root(self):
        with mock.patch.object(plugin.os, "name", "nt"), \
                mock.patch.dict(plugin.os.environ, {"TMP": "C:\\Users\\X\\AppData\\Local\\Temp\\"}):
            self.assertEqual(plugin.slicer_temp_root(), "C:\\Users\\X\\AppData\\Local\\Temp")

    def test_a_root_temp_folder(self):
        posix = types.SimpleNamespace(name="posix", path=posixpath, environ={"TMPDIR": "/"}, getuid=lambda: 42)
        with mock.patch.object(plugin, "os", posix):
            self.assertEqual(plugin.slicer_temp_root(), "/orcaslicer_42")

    def test_one_grant_when_the_real_path_is_the_same(self):
        self.patch(plugin, "slicer_temp_root", lambda: "/tmp/orcaslicer_501")
        with mock.patch.object(plugin.os.path, "realpath", lambda p: p):
            self.assertEqual(plugin.job_read_grants(), ["/tmp/orcaslicer_501/*"])
        with mock.patch.object(plugin.os.path, "realpath", lambda p: "/private" + p):
            self.assertEqual(plugin.job_read_grants(), ["/private/tmp/orcaslicer_501/*", "/tmp/orcaslicer_501/*"])


class SpoolmanOrigins(PluginCase):
    def test_unreadable_settings_never_fail(self):
        self.patch(plugin, "get_store", _Raises(OSError("settings.json: permission denied")))
        plugin.remember_spoolman("http://10.0.0.2:7912")
        self.assertTrue(self.logged("Spoolman address not remembered"))
        self.assertEqual(plugin.spoolman_grants(), [])
        self.assertTrue(self.logged("settings not readable at load"))

    def test_grants_are_unique_and_skip_empty(self):
        plugin.get_store().update({"spoolman_url": "http://localhost:7912", "spoolman_origins": ["http://localhost", "https://[fd00::1]"]})
        self.assertEqual(plugin.spoolman_grants(), ["http://localhost", "https://[fd00::1]"])
        plugin.remember_spoolman("")   # nothing to remember
        self.assertEqual(plugin.get_store().effective()["spoolman_origins"], ["http://localhost", "https://[fd00::1]"])


class KnownHosts(PluginCase):
    def test_settings_saved_printers_and_remembered_addresses(self):
        plugin.get_store().update({"host": "http://10.0.0.2:18910", "printers": PRINTERS})
        locate.Addresses(os.path.join(self.storage, plugin.ADDRESSES_FILE)).put("preset", "10.0.0.4")
        self.assertEqual(plugin.known_hosts(), ["10.0.0.2", "10.0.0.3", "10.0.0.4"])

    def test_unreadable_settings_still_read_the_addresses(self):
        locate.Addresses(os.path.join(self.storage, plugin.ADDRESSES_FILE)).put("preset", "10.0.0.4")
        self.patch(plugin, "get_store", _Raises(ValueError("bad")))
        self.assertEqual(plugin.known_hosts(), ["10.0.0.4"])
        self.assertTrue(self.logged("settings not readable at load (bad)"))

    def test_no_storage_no_addresses(self):
        self.patch(plugin, "_storage", lambda: "")
        self.patch(plugin, "get_store", lambda cap=None: settings.Store())
        self.assertEqual(plugin.known_hosts(), [])


class _AskSvc:
    def __init__(self, exc=None, target=None):
        self.exc, self.asked, self.target, self.connections = exc, [], target, {}

    def _ask_orcaslicer(self, host):
        self.asked.append(host)
        if self.exc:
            raise self.exc


class GrantOnUiThread(PluginCase):
    def test_not_asked(self):
        svc = _AskSvc()
        plugin._granted.add("10.0.0.2")
        plugin._refused.add("10.0.0.3")
        for host in ("", None, "10.0.0.2", "8.8.8.8", "printer.local", "10.0.0.3"):
            plugin.grant_on_ui_thread(svc, host)
        self.assertEqual(svc.asked, [])

    def test_a_refused_address_is_asked_again_on_a_user_action(self):
        plugin._refused.add("10.0.0.3")
        svc = _AskSvc()
        plugin.grant_on_ui_thread(svc, "10.0.0.3", user=True)
        self.assertEqual(svc.asked, ["10.0.0.3"])
        self.assertIn("10.0.0.3", plugin._granted)
        self.assertNotIn("10.0.0.3", plugin._refused)

    def test_refusal_and_a_lookup_error(self):
        plugin.grant_on_ui_thread(_AskSvc(PermissionError("no")), "10.0.0.4")
        self.assertIn("10.0.0.4", plugin._refused)
        self.assertNotIn("10.0.0.4", plugin._granted)
        plugin.grant_on_ui_thread(_AskSvc(OSError("no route")), "10.0.0.5")   # asked, the answer was Yes
        self.assertIn("10.0.0.5", plugin._granted)


class AllowNow(PluginCase):
    def test_a_refusal_takes_a_load_time_grant_back(self):
        """No to Allow for an address granted at load: Retry and Save ask about it again (grant_on_ui_thread), and the
        connection does not try it on its own meanwhile."""
        plugin._granted.add("10.0.0.2")
        svc = _AskSvc(PermissionError("no"), target=mock.Mock(host="10.0.0.2"))
        self.assertFalse(plugin.allow_now(svc, "printer"))
        self.assertIn("10.0.0.2", plugin._refused)
        self.assertNotIn("10.0.0.2", plugin._granted)
        svc.exc = None
        plugin.grant_on_ui_thread(svc, "10.0.0.2", user=True)
        self.assertEqual(svc.asked, ["10.0.0.2", "10.0.0.2"])
        self.assertIn("10.0.0.2", plugin._granted)

    def test_printer(self):
        conn = mock.Mock()
        svc = _AskSvc(target=types.SimpleNamespace(host="10.0.0.2"))
        svc.connections = {"10.0.0.2": conn}
        self.assertTrue(plugin.allow_now(svc, "printer"))
        conn.retry.assert_called_once_with()
        self.assertIn("10.0.0.2", plugin._granted)
        svc = _AskSvc(OSError("no route"), target=types.SimpleNamespace(host="10.0.0.3"))
        self.assertTrue(plugin.allow_now(svc, "printer"))   # no connection yet: nothing to retry
        svc = _AskSvc(PermissionError("no"), target=types.SimpleNamespace(host="10.0.0.4"))
        self.assertFalse(plugin.allow_now(svc, "printer"))
        self.assertIn("10.0.0.4", plugin._refused)

    def test_printer_without_a_lan_address(self):
        for target in (None, types.SimpleNamespace(host="cloud:5"), types.SimpleNamespace(host="example.com")):
            svc = _AskSvc(target=target)
            self.assertFalse(plugin.allow_now(svc, "printer"))
            self.assertEqual(svc.asked, [])

    def test_spoolman(self):
        audits = []
        self.patch(plugin.sys, "audit", lambda *a: audits.append(a))
        svc = _AskSvc(target=types.SimpleNamespace(spoolman_url="http://10.0.0.9:7912/api/v1"))
        self.assertTrue(plugin.allow_now(svc, "spoolman"))
        self.assertEqual(audits, [("urllib.Request", "http://10.0.0.9", None, {}, "GET")])
        self.assertEqual(plugin.get_store().effective()["spoolman_origins"], ["http://10.0.0.9"])

    def test_spoolman_refused_or_missing(self):
        self.patch(plugin.sys, "audit", _Raises(PermissionError("refused")))
        svc = _AskSvc(target=types.SimpleNamespace(spoolman_url="http://10.0.0.9:7912"))
        self.assertFalse(plugin.allow_now(svc, "spoolman"))
        self.assertTrue(self.logged("network access to http://10.0.0.9 not allowed"))
        for target in (None, types.SimpleNamespace(spoolman_url=""), types.SimpleNamespace(spoolman_url="not a url")):
            self.assertFalse(plugin.allow_now(_AskSvc(target=target), "spoolman"))

    def test_anything_else(self):
        for what in (None, "", "camera", ["printer"]):
            self.assertFalse(plugin.allow_now(_AskSvc(target=types.SimpleNamespace(host="10.0.0.2")), what))


# ====================================================================== plugin.py: the Kobra Control tab

TAB_ONLY = "This works in the Kobra Control tab."


class PageCase(PluginCase):
    def setUp(self):
        super().setUp()
        self.svc = FakeSvc()
        self.svc.allow.return_value = {"allowed": ["10.0.0.2"]}
        self.patch(plugin, "service", lambda publish=None: self.svc)
        self.patch(plugin, "sync_bridge", lambda on_change=None: None)   # the bridge is not this file's
        self.page = plugin.KobraControlPage()
        self.page.posted = []

    def replies(self, msg_id=None):
        return [m for m in self.page.posted if m.get("type") == "reply" and (msg_id is None or m.get("id") == msg_id)]

    def configs(self):
        return [m for m in self.page.posted if m.get("type") == "config"]


class PageBasics(PageCase):
    def test_name_and_config(self):
        self.assertEqual(self.page.get_name(), "Kobra Control")
        self.assertEqual(self.page.get_default_config(), {})

    def test_icon_written_once_and_rewritten_when_changed(self):
        path = self.page.get_icon()
        self.assertEqual(path, os.path.join(self.storage, "kobracontrol-icon.png"))
        with open(path, "rb") as f:
            self.assertEqual(f.read(), plugin._asset("icon.png"))
        before = os.stat(path).st_mtime_ns
        os.chmod(path, stat.S_IRUSR)   # same bytes: not written again (a read-only file stays fine)
        self.addCleanup(os.chmod, path, stat.S_IRUSR | stat.S_IWUSR)
        self.assertEqual(self.page.get_icon(), path)
        self.assertEqual(os.stat(path).st_mtime_ns, before)
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
        with open(path, "wb") as f:
            f.write(b"old svg")
        self.assertEqual(self.page.get_icon(), path)
        with open(path, "rb") as f:
            self.assertTrue(f.read().startswith(b"\x89PNG"))

    def test_icon_without_a_writable_folder(self):
        plugin._storage_dir = os.path.join(self.storage, "missing", "folder")
        self.assertEqual(self.page.get_icon(), "")
        self.assertTrue(self.logged("icon: can't write"))
        self.patch(plugin, "_storage", lambda: "")
        self.assertEqual(self.page.get_icon(), "")

    def test_not_a_message(self):
        for data in (None, "hello", ["hello"], 5):
            self.page.handle(data)
        self.assertEqual(self.page.posted, [])
        self.assertEqual(self.svc.mock_calls, [])

    def test_stream_and_lease_messages(self):
        self.page.on_message({"type": "lease", "camera": "live", "stock": "yes", "mse": True, "hidden": 1})
        self.svc.touch.assert_called_with(camera="live", stock=False, mse=True, page="tab", hidden=False)
        for kind, method in (("frame_ack", "ack_frame"), ("video_ack", "video_ack"), ("video_reset", "video_reset")):
            self.page.handle({"type": kind})
            getattr(self.svc, method).assert_called_once_with()
        for stuck, expected in ((None, False), ("yes", False), (1, False), (False, False), (True, True)):   # #248
            self.svc.video_error.reset_mock()
            self.page.handle({"type": "video_error", **({} if stuck is None else {"stuck": stuck})})
            self.svc.video_error.assert_called_once_with(stuck=expected)

    def test_cmd_generation_must_be_an_int(self):
        self.page.handle({"type": "cmd", "id": 1, "cmd": "spools", "gen": True})
        self.page.handle({"type": "cmd", "id": 2, "cmd": "spools", "gen": 3, "args": {"x": 1}})
        self.page.handle({"type": "cmd", "id": 3, "cmd": "spools", "gen": "3", "args": None})
        self.assertEqual([c.args for c in self.svc.submit.call_args_list],
                         [(1, "spools", {}, None), (2, "spools", {"x": 1}, 3), (3, "spools", {}, None)])

    def test_print_controls_need_both_a_run_and_a_generation(self):
        for cmd in ("pause", "resume", "stop", "objects", "skip_objects"):
            self.page.handle({"type": "cmd", "id": 1, "cmd": cmd, "gen": 3})
            self.page.handle({"type": "cmd", "id": 2, "cmd": cmd, "args": {"job_id": "abc"}})
        self.svc.submit.assert_not_called()
        self.page.handle({"type": "cmd", "id": 3, "cmd": "stop", "gen": 3, "args": {"job_id": "abc"}})
        self.svc.submit.assert_called_once_with(3, "stop", {"job_id": "abc"}, 3)

    def test_cloud_print_setup_offers_no_option_it_would_drop(self):
        """Review r2 (GPT): over Anycubic Cloud the print setup offered levelling and vibration compensation, which the
        cloud's print order never carries: the choice was silently dropped."""
        options = plugin.printsetup.offered_options(plugin.settings.DEFAULTS, plugin.print_features("cloud:42", {"features": {}}),
                                                    {"auto_leveling": True, "vibration_compensation": True}, {})
        self.assertEqual({(o["key"], o["on"], o["lock"]) for o in options},
                         {(k, False, "unsupported") for k in plugin.printsetup.OPTIONS})
        self.assertEqual(plugin.print_features("192.0.2.5", {"features": {"x": 1}}), {"x": 1})
        features = plugin.print_features("192.0.2.5", {"transport": "rinkhals", "features": {}})
        self.assertEqual(features, {key: False for key in plugin.printsetup.FEATURES.values()})

    def test_cloud_print_setup_offers_the_listed_options(self):
        """GitHub #235: over Anycubic Cloud the options getPrintOption lists for the model (CloudConnection.view: True)
        are offered; anything else, unknown included, stays locked. Rinkhals offers none."""
        on = {"auto_leveling_support": True, "vibration_compensation_support": True, "flow_calibration_support": True,
              "camera_timelapse_support": True}
        some = {"auto_leveling_support": True, "flow_calibration_support": "yes", "camera_timelapse_support": 1}
        self.assertEqual(plugin.print_features("cloud:42", {"features": some}), {
            "auto_leveling_support": True, "vibration_compensation_support": False,
            "flow_calibration_support": False, "camera_timelapse_support": False})
        self.assertEqual(plugin.print_features("cloud:42", {}), dict.fromkeys(on, False))
        self.assertEqual(plugin.print_features("cloud:42", {"transport": "rinkhals", "features": on}), dict.fromkeys(on, False))
        options = plugin.printsetup.offered_options({**plugin.settings.DEFAULTS, "flow_calibration": True, "timelapse": True},
                                                    plugin.print_features("cloud:42", {"transport": "cloud", "features": on}),
                                                    {k: True for k in plugin.printsetup.OPTIONS}, {})
        self.assertEqual({(o["key"], o["on"], o["lock"]) for o in options}, {(k, True, "") for k in plugin.printsetup.OPTIONS})

    def test_openers_run_on_the_ui_thread(self):
        """Review r2 (Gemini): a link, the Anycubic sign-in or the diagnostics folder opened from a worker thread, where
        OrcaSlicer refuses to start a program without asking. They run here (the UI thread) instead."""
        for i, cmd in enumerate(plugin.OPENERS):
            self.page.handle({"type": "cmd", "id": i, "cmd": cmd, "args": {"url": "x"} if cmd == "open_link" else None})
        self.assertEqual([c.args for c in self.svc.run_here.call_args_list],
                         [(0, "open_link", {"url": "x"}), (1, "cloud_open_sign_in", {}), (2, "open_diagnostics", {})])
        self.svc.submit.assert_not_called()

    def test_unknown_type_does_nothing(self):
        self.page.handle({"type": "nope", "id": 9})
        self.assertEqual(self.page.posted, [])

    def test_a_failing_handler_replies_with_the_error(self):
        self.svc.ack_frame.side_effect = RuntimeError("camera gone")
        self.page.handle({"type": "frame_ack", "id": "r1"})
        self.assertEqual(self.replies("r1"), [{"type": "reply", "id": "r1", "error": "camera gone"}])


class PageBrowser(PageCase):
    """The page in the Device tab (browser=True): what needs OrcaSlicer's UI thread says it works in the tab."""

    def test_tab_only_messages(self):
        for i, kind in enumerate(("allow_hosts", "allow_now", "bridge_new_key", "preset_matches", "sync_project")):
            self.page.handle({"type": kind, "id": i}, browser=True)
            self.assertEqual(self.replies(i), [{"type": "reply", "id": i, "error": TAB_ONLY}], kind)
        self.svc.allow.assert_not_called()

    def test_hello_uses_the_last_hints(self):
        plugin._last_hints = ("10.0.0.2", "Kobra", "")
        self.page.handle({"type": "hello", "id": "h", "retry": "yes"}, browser=True)
        target = self.svc.set_target.call_args[0][0]
        self.assertEqual((target.preset_host, target.preset_key), ("10.0.0.2", "Kobra"))
        self.svc.submit.assert_called_once_with("h", "connect", {"retry": False})
        self.assertEqual(len(self.configs()), 1)
        self.assertFalse(isinstance(self.svc.agent_seen, bool))   # the host is not asked from a bridge thread

    def test_ui_language_does_not_ask_the_host(self):
        self.patch(plugin, "_host_language", lambda ui=True: self.assertFalse(ui) or None)
        self.page.handle({"type": "ui_language", "value": "de"}, browser=True)
        self.assertEqual(plugin.get_store().effective()["ui_language"], "de")
        self.assertEqual(plugin.i18n.language(), "de")

    def test_locked_settings(self):
        port = plugin.get_store().effective()["bridge_port"]
        self.page.handle({"type": "save_settings", "id": 1, "settings": {"bridge_port": port + 1}}, browser=True)
        self.assertEqual(self.replies(1), [{"type": "reply", "id": 1, "error": TAB_ONLY}])
        self.assertEqual(plugin.get_store().effective()["bridge_port"], port)
        self.page.handle({"type": "save_settings", "id": 2, "settings": {"bridge_port": port, "printer_name": "Küche"}},
                         browser=True)
        self.assertEqual(self.replies(2), [{"type": "reply", "id": 2, "result": {"saved": True}}])
        self.assertEqual(plugin.get_store().effective()["printer_name"], "Küche")

    def test_cloud_turned_on_only_in_the_tab(self):
        """Gemini review r1: the Device tab turned Anycubic Cloud on from a bridge thread, where OrcaSlicer can't ask about
        its hosts, and every cloud call failed with the refusal. Turning it off there still works."""
        self.patch(plugin, "sync_cloud", lambda svc, ask=False: None)
        self.page.handle({"type": "save_settings", "id": 1, "settings": {"cloud_enabled": True}}, browser=True)
        self.assertEqual(self.replies(1), [{"type": "reply", "id": 1, "error": TAB_ONLY}])
        self.assertFalse(plugin.get_store().effective()["cloud_enabled"])
        plugin.get_store().update({"cloud_enabled": True})
        self.page.handle({"type": "save_settings", "id": 2, "settings": {"cloud_enabled": False}}, browser=True)
        self.assertEqual(self.replies(2), [{"type": "reply", "id": 2, "result": {"saved": True}}])
        self.assertFalse(plugin.get_store().effective()["cloud_enabled"])

    def test_a_printer_picked_moves_the_agents_through_the_ui_thread(self):
        called = []
        self.patch(plugin, "on_main", lambda key, fn, default: called.append(key))
        self.patch(plugin, "follow_selection", _Raises(AssertionError("not on a bridge thread")))
        self.page.handle({"type": "save_settings", "id": 3, "settings": {"printers": PRINTERS, "active_printer": "a"}},
                         browser=True)
        self.assertEqual(self.replies(3)[0].get("result"), {"saved": True})
        self.assertEqual(called, ["follow-selection"])


    def test_retry_asks_about_the_address_on_the_ui_thread(self):
        """The Device tab page's Retry: its message comes on a bridge thread, so the address is asked about on the UI
        thread (queue_on_main), where OrcaSlicer shows its dialog inline, before the connection tries again. A hello
        without Retry asks nothing."""
        ran = []
        plugin._refused.add("10.0.0.2")
        plugin._last_hints = ("10.0.0.2", "Kobra", "")
        self.patch(plugin, "on_main", lambda key, fn, default: fn() if key == "page-hints" else
                   (ran.append(key), fn())[1])
        self.svc._ask_orcaslicer.side_effect = PermissionError("no")
        self.patch(plugin, "ui_preset_hints", lambda: plugin._last_hints)
        self.page.handle({"type": "hello", "id": "a"}, browser=True)
        self.svc._ask_orcaslicer.assert_not_called()
        self.page.handle({"type": "hello", "id": "b", "retry": True}, browser=True)
        self.assertEqual(ran, ["grant-printer"])
        self.svc._ask_orcaslicer.assert_called_once_with("10.0.0.2")
        self.svc.submit.assert_called_with("b", "connect", {"retry": True})

    def test_retry_asks_about_a_found_printer_refused_this_session(self):
        """Retry on the Device tab page also asks about the printer found or remembered for the preset when it was
        refused this session (the address the error names), once, on the UI thread; never another address."""
        ran = []
        plugin._refused.update({"10.0.0.9", "10.0.0.7"})
        plugin._last_hints = ("10.0.0.2", "Kobra", "")
        plugin._granted.add("10.0.0.2")
        self.patch(plugin, "on_main", lambda key, fn, default: fn() if key == "page-hints" else
                   (ran.append(key), fn())[1])
        self.patch(plugin, "ui_preset_hints", lambda: plugin._last_hints)
        self.svc.set_target.side_effect = lambda target, retry=False: setattr(target, "host", "10.0.0.9")
        self.page.handle({"type": "hello", "id": "a"}, browser=True)
        self.svc._ask_orcaslicer.assert_not_called()
        self.page.handle({"type": "hello", "id": "b", "retry": True}, browser=True)
        self.svc._ask_orcaslicer.assert_called_once_with("10.0.0.9")
        self.assertEqual(ran, ["grant-printer"])
        self.assertNotIn("10.0.0.9", plugin._refused)
        self.svc.submit.assert_called_with("b", "connect", {"retry": True})


class PageTab(PageCase):
    def test_retry_asks_about_a_found_printer_refused_this_session(self):
        """The tab's Retry asks about the printer found or remembered for the preset when it was refused this session,
        once, after the preset's address; not on a plain hello, and not twice when it is the preset's address."""
        self.patch(plugin, "automagic", lambda: None)
        self.patch(plugin, "agent_host_plan", lambda host: None)
        self.patch(plugin, "ui_preset_hints", lambda: ("10.0.0.2", "Kobra", ""))
        plugin._refused.update({"10.0.0.2", "10.0.0.9"})
        found = ["10.0.0.9"]
        self.svc.set_target.side_effect = lambda target, retry=False: setattr(target, "host", found[0])
        self.svc._ask_orcaslicer.side_effect = PermissionError("no")
        self.page.handle({"type": "hello", "id": "a"})
        self.svc._ask_orcaslicer.assert_not_called()
        self.page.handle({"type": "hello", "id": "b", "retry": True})
        self.assertEqual([c.args for c in self.svc._ask_orcaslicer.call_args_list], [("10.0.0.2",), ("10.0.0.9",)])
        self.svc.submit.assert_called_with("b", "connect", {"retry": True})
        found[0] = "10.0.0.2"   # the preset's own address was the printer: asked once
        self.svc._ask_orcaslicer.reset_mock()
        self.page.handle({"type": "hello", "id": "c", "retry": True})
        self.svc._ask_orcaslicer.assert_called_once_with("10.0.0.2")

    def test_invalid_combined_record_and_expired_form_never_report_success(self):
        store = plugin.get_store()
        store.update({"printers": PRINTERS, "active_printer": "a"})
        original = store.raw()
        guard = self.page._config_message()["printer_guard"]
        changes = {"host": "", "printer_name": "Study", "camera_url": "https://camera.invalid/live"}
        self.page.handle({"type": "save_settings", "settings": changes, "id": 10, "printer_guard": guard})
        self.assertEqual(self.replies(10)[0]["invalid"], ["host"])
        self.assertNotIn("result", self.replies(10)[0])
        self.assertEqual(store.raw(), original)
        store.update({"active_printer": "b"})
        for stale in (guard, None):
            self.page.handle({"type": "save_settings", "settings": {"camera_url": "https://camera.invalid/live"},
                              "id": 11, "printer_guard": stale})
            self.assertIn("error", self.replies(11)[-1])
            self.assertEqual(store.effective()["camera_url"], "")
        self.svc.set_target.assert_not_called()

    def test_hello_fills_the_presets_address(self):
        plans = []
        self.patch(plugin, "automagic", lambda: None)
        self.patch(plugin, "agent_host_plan", lambda host: ("K", host))
        self.patch(plugin, "apply_agent_host", plans.append)
        plugin.get_store().update({"host": "10.0.0.2"})
        self.page.handle({"type": "hello", "id": "h", "retry": True})
        wait(lambda: plans)
        self.assertEqual(plans, [("K", "10.0.0.2")])
        self.svc.submit.assert_called_once_with("h", "connect", {"retry": True})

    def test_hello_without_a_preset_bundle(self):
        self.patch(plugin, "automagic", lambda: None)
        self.patch(plugin, "agent_host_plan", _Raises(RuntimeError("no bundle")))
        self.page.handle({"type": "hello"})
        self.assertTrue(self.logged("printer preset address not checked"))
        self.svc.set_target.assert_called_once()

    def test_allow_hosts_replies(self):
        self.page.handle({"type": "allow_hosts", "id": 4, "hosts": ["10.0.0.2"], "user": 1})
        self.svc.allow.assert_called_once_with(["10.0.0.2"], user=False)
        self.assertEqual(self.replies(4), [{"type": "reply", "id": 4, "result": {"allowed": ["10.0.0.2"]}}])

    def test_allow_now_replies(self):
        self.patch(plugin, "allow_now", lambda svc, what: what == "printer")
        self.page.handle({"type": "allow_now", "id": 5, "what": "printer"})
        self.assertEqual(self.replies(5), [{"type": "reply", "id": 5, "result": {"allowed": True}}])

    def test_invalid_dashboard_and_refresh_keep_the_stored_value(self):
        self.page.handle({"type": "dashboard", "value": "not a layout"})
        self.page.handle({"type": "spoolman_refresh", "value": 5})
        cfg = plugin.get_store().effective()
        self.assertEqual((cfg["dashboard"], cfg["spoolman_refresh_s"]), ({}, 30))
        self.assertEqual(len(self.configs()), 1)
        self.page.handle({"type": "spoolman_refresh", "value": 0})
        self.assertEqual(plugin.get_store().effective()["spoolman_refresh_s"], 0)

    def test_invalid_settings_save_nothing(self):
        self.page.handle({"type": "save_settings", "id": 6, "settings": {"bridge_port": 80, "host": "10.0.0.2"}})
        # KBR-028: the keys as data, so the page names the fields in its language and marks them
        self.assertEqual(self.replies(6), [{"type": "reply", "id": 6, "error": "not a valid setting: bridge_port; nothing was saved",
                                            "invalid": ["bridge_port"]}])
        self.assertEqual(plugin.get_store().effective()["host"], "")
        self.page.handle({"type": "save_settings", "id": 7, "settings": None})   # nothing to save is no error
        self.assertEqual(self.replies(7)[0].get("result"), {"saved": True})

    def test_a_printer_picked_moves_the_agents_and_asks_for_each(self):
        moved, asked = [], []
        self.patch(plugin, "follow_selection", lambda: moved.append(1))
        self.patch(plugin, "grant_on_ui_thread", lambda svc, host, user=False: asked.append((host, user)))
        self.page.handle({"type": "save_settings", "id": 8, "settings": {"printers": PRINTERS, "active_printer": "a"}})
        self.assertEqual(moved, [1])
        self.assertEqual(asked[1:], [("10.0.0.2", True), ("10.0.0.3", True), ("", True)])
        self.svc.set_target.assert_called_once()
        self.assertTrue(self.svc.set_target.call_args[1]["retry"])

    def test_a_renamed_printer_relinks_its_spools_off_the_ui_thread(self):
        relinked = threading.Event()
        self.svc.relink_renamed.side_effect = lambda url, renames: relinked.set()
        self.page.handle({"type": "save_settings", "id": 9, "settings": {"printer_name": "Küche"}})
        self.assertTrue(relinked.wait(5))
        self.assertEqual(self.svc.relink_renamed.call_args[0][1], {settings.DEFAULT_PRINTER_NAME: "Küche"})

    def test_preset_matches_run_on_a_worker(self):
        seen = []
        self.patch(self.page, "_slot_matches", lambda *a: seen.append(a[1]))
        self.bundle()
        self.page.handle({"type": "preset_matches", "id": 1})
        wait(lambda: seen)
        self.assertEqual(seen, ["preset_matches"])

    def test_config_remembers_the_spoolman_in_use(self):
        svc = FakeSvc()
        svc.target = types.SimpleNamespace(host="10.0.0.2", source="preset", preset_host="", preset_agent="",
                                           spoolman_url="http://10.0.0.9:7912", spoolman_source="settings")
        plugin._service = svc
        config = self.page._config_message()
        self.assertEqual(config["located"]["address"], "10.0.0.2")
        self.assertEqual(plugin.get_store().effective()["spoolman_origins"], ["http://10.0.0.9"])


class SlotMatches(PageCase):
    def test_a_pick_for_a_slot_that_is_not_loaded(self):
        self.page._slot_matches(self.svc, "preset_pick", {"id": 1, "slot": 0, "name": "X"}, [], "", [])
        self.assertEqual(self.replies(1), [{"type": "reply", "id": 1, "error": "That preset can't be used for this slot."}])

    def test_a_pick_the_slot_cannot_use(self):
        self.svc.target = types.SimpleNamespace(host="10.0.0.2")
        self.svc.view_for.return_value = {"connected": True}
        self.patch(plugin, "status_data", lambda view, bindings=None: ({"slots": [{"global_index": 0, "status": 5, "type": "PLA"}]}, []))
        names = []

        def remember(ctx, slot, spool, name, paths, write):
            names.append(name)
            raise ValueError("PETG preset for PLA")
        self.patch(plugin.spooler_bridge, "remember_slot", remember)
        self.page._slot_matches(self.svc, "preset_pick", {"id": 2, "slot": 0, "name": 5}, [], "", [])
        self.assertEqual(self.replies(2), [{"type": "reply", "id": 2, "error": "That preset can't be used for this slot."}])
        self.assertEqual(names, ["5"])   # a name is text
        self.page._slot_matches(self.svc, "preset_pick", {"id": 3, "slot": 0, "name": None}, [], "", [])
        self.assertEqual(names, ["5", None])   # None: forget the choice

    def test_no_printer_no_matches(self):
        self.page._slot_matches(self.svc, "preset_matches", {"id": 4}, [], "", [])
        self.assertEqual(self.replies(4), [{"type": "reply", "id": 4, "result": {"matches": []}}])

    def test_unexpected_errors_reply(self):
        self.svc.spools = None
        self.page._slot_matches(self.svc, "preset_matches", {"id": 5}, [], "", [])
        self.assertIn("error", self.replies(5)[0])

    def test_sync_project_outcomes(self):
        self.patch(plugin, "sync_to_project", _Raises(kobra.KobraError("the printer is not connected")))
        self.page._sync_project(self.svc, {}, 6)
        self.assertEqual(self.replies(6), [{"type": "reply", "id": 6, "error": "the printer is not connected"}])
        notified = []
        self.patch(plugin, "notify_sync", notified.append)
        self.patch(plugin, "sync_to_project", lambda svc, reads: {"severity": "ok", "text": "t"})
        self.page._sync_project(self.svc, {}, 7)
        self.assertEqual(notified, [{"severity": "ok", "text": "t"}])
        self.assertEqual(self.replies(7), [{"type": "reply", "id": 7, "result": {"severity": "ok", "text": "t"}}])


class PageLifecycle(PageCase):
    def test_selection_events(self):
        calls = []
        self.patch(plugin, "ui_preset_hints", lambda: calls.append("hints"))
        self.patch(plugin, "_host_language", lambda ui=True: calls.append("lang"))
        self.patch(plugin, "spooler_state", lambda ui=True: calls.append("spooler"))
        self.patch(plugin, "automagic", lambda: calls.append("automagic"))
        self.page.on_lifecycle_event(orca.LifecycleEvent.DeviceSelected, None)
        self.assertEqual(calls, ["hints", "lang", "spooler"])
        self.assertEqual(self.page.posted, [{"type": "selection_changed"}])
        del calls[:]
        self.page.on_lifecycle_event(orca.LifecycleEvent.PresetSelected, types.SimpleNamespace(msg="printer"))
        self.assertEqual(calls, ["hints", "lang", "spooler", "automagic"])
        del calls[:]
        self.page.on_lifecycle_event(orca.LifecycleEvent.PresetSelected, types.SimpleNamespace(msg="process"))
        self.assertEqual(calls, ["automagic"])
        del calls[:]
        self.page.on_lifecycle_event(orca.LifecycleEvent.PresetSelected, types.SimpleNamespace(msg="filament"))
        self.page.on_lifecycle_event(orca.LifecycleEvent.ProjectOpened, None)
        self.page.on_lifecycle_event("unknown", object())
        self.assertEqual(calls, [])

    def test_load_survives_spooler_and_bridge_failures(self):
        self.patch(plugin, "_users", set())
        self.patch(plugin, "start_link", _Raises(OSError("presence file denied")))
        self.patch(plugin, "sync_bridge", _Raises(OSError("port in use")))
        self.page.on_load()
        self.assertIs(plugin._page_cap, self.page)
        self.assertIn("page", plugin._users)
        self.assertTrue(self.logged("Spooler discovery not started"))
        self.assertTrue(self.logged("upload bridge not started"))
        calls = []
        self.patch(plugin, "stop_bridge", lambda: calls.append("bridge"))
        self.patch(plugin, "stop_link", lambda: calls.append("link"))
        self.page.on_unload()
        self.assertIsNone(plugin._page_cap)
        self.assertEqual(calls, ["bridge", "link"])
        self.assertNotIn("page", plugin._users)

    def test_the_last_user_closes_the_service(self):
        self.patch(plugin, "_users", {"page", "agent"})
        svc = FakeSvc()
        plugin._service = svc
        plugin._unuse("page")
        svc.close.assert_not_called()
        plugin._unuse("agent")
        svc.close.assert_called_once_with()
        self.assertIsNone(plugin._service)
        plugin._unuse("agent")   # again: nothing left to close
        svc.close.assert_called_once_with()


# ====================================================================== plugin.py: the printer agent

class AgentCase(PluginCase):
    def setUp(self):
        super().setUp()
        self.patch(plugin, "_users", set())
        self.patch(plugin, "_open_dialogs", set())
        self.svc = FakeSvc()
        self.svc.check_gcode.return_value = []
        self.patch(plugin, "service", lambda publish=None: self.svc)
        self.patch(plugin, "warn", lambda warnings: None)
        self.agent = plugin.KobraAgent()
        self.messages, self.updates = [], []
        self.agent.set_on_local_message_fn(lambda dev, msg: self.messages.append(json.loads(msg)))
        self.addCleanup(self.agent._stop.set)

    def update(self, stage, code, text):
        self.updates.append((stage, code, text))


class AgentBasics(AgentCase):
    def test_identity(self):
        self.assertEqual(self.agent.get_name(), plugin.AGENT_NAME)
        info = self.agent.get_agent_info()
        self.assertEqual((info.id, info.name, info.version), (plugin.AGENT_ID, plugin.AGENT_NAME, plugin.VERSION))
        self.assertTrue(plugin._agent_seen)

    def test_callbacks_are_stored(self):
        fns = {}
        for setter in ("set_on_message_fn", "set_on_user_message_fn", "set_on_printer_connected_fn",
                       "set_on_subscribe_failure_fn", "set_server_callback", "set_on_ssdp_msg_fn", "set_on_local_connect_fn"):
            fns[setter] = lambda *a: None
            self.assertEqual(getattr(self.agent, setter)(fns[setter]), plugin.OK)
        self.assertIs(self.agent._cb["server_error"], fns["set_server_callback"])
        self.assertEqual(self.agent.set_queue_on_main_fn(None), plugin.OK)
        self.assertIsNone(plugin._queue_on_main)

    def test_emit(self):
        got = []
        self.agent._emit("missing", 1)   # no such callback: nothing
        self.agent.set_on_printer_connected_fn(got.append)
        self.agent._emit("printer_connected", "dev")
        self.assertEqual(got, ["dev"])
        self.agent.set_on_printer_connected_fn(_Raises(RuntimeError("host error")))
        self.agent._emit("printer_connected", "dev")
        self.assertTrue(self.logged("host callback printer_connected failed"))
        queued = []
        self.agent.set_on_printer_connected_fn(got.append)
        self.agent.set_queue_on_main_fn(queued.append)
        self.agent._emit("printer_connected", "dev2")
        self.assertEqual(got, ["dev"])   # not yet: on the UI thread
        queued[0]()
        self.assertEqual(got, ["dev", "dev2"])
        self.agent.set_queue_on_main_fn(_Raises(RuntimeError("closing")))
        self.agent._emit("printer_connected", "dev3")
        self.assertEqual(got, ["dev", "dev2"])

    def test_call_safely_never_raises_even_when_logging_fails(self):
        self.patch(plugin, "log", _Raises(UnicodeError("console")))
        plugin.call_safely("k", _Raises(RuntimeError("x")))   # nothing escapes to OrcaSlicer's main loop

    def test_selection_and_binding_stubs(self):
        self.assertEqual(self.agent.set_user_selected_machine(None), plugin.OK)
        self.assertEqual(self.agent.get_user_selected_machine(), "")
        self.agent.set_user_selected_machine("10.0.0.2")
        self.assertEqual(self.agent.get_user_selected_machine(), "10.0.0.2")
        self.assertEqual(self.agent.check_cert(), plugin.OK)
        self.assertIsNone(self.agent.install_device_cert("d", True))
        self.assertEqual(self.agent.ping_bind("c"), plugin.OK)
        self.assertEqual(self.agent.bind("ip", "id", "m", "s", "tz", True, None), plugin.OK)
        self.assertEqual(self.agent.unbind("d"), plugin.OK)
        self.assertEqual(self.agent.request_bind_ticket(), (plugin.OK, ""))
        self.assertEqual(self.agent.start_print(None, None, None, None), plugin.bambu.UNSUPPORTED)
        self.assertEqual(self.agent.get_filament_sync_mode(), pa.FilamentSyncMode.Subscription)
        self.agent._dirty.clear()
        self.assertTrue(self.agent.fetch_filament_info("d"))
        self.assertTrue(self.agent._dirty.is_set())

    def test_bind_detect(self):
        self.svc.view_for.return_value = {"printer_name": "", "firmware": None, "model": "Anycubic Kobra S1"}
        detect = pa.DetectResult()
        self.assertEqual(self.agent.bind_detect("http://10.0.0.2:80", "secure", detect), plugin.OK)
        self.assertEqual((detect.dev_id, detect.dev_name, detect.model_id, detect.version),
                         ("http://10.0.0.2:80", "Anycubic Kobra S1", "Anycubic Kobra S1", ""))
        self.agent.host, self.agent.dev_id = "10.0.0.2", "dev"
        self.agent.bind_detect("10.0.0.2", "secure", detect)
        self.assertEqual(detect.dev_id, "dev")


class AgentDiscovery(AgentCase):
    def test_not_started_or_no_printer_announces_nothing(self):
        seen = []
        self.agent.set_on_ssdp_msg_fn(seen.append)
        self.assertTrue(self.agent.start_discovery(False, False))
        self.bundle(printer={"print_host": ""})
        self.assertTrue(self.agent.start_discovery(True, False))
        self.assertEqual(seen, [])

    def test_announces_the_presets_printer(self):
        seen = []
        self.agent.set_on_ssdp_msg_fn(lambda msg: seen.append(json.loads(msg)))
        self.bundle(printer={"print_host": "10.0.0.2", "printer_model": "Anycubic Kobra 3", "nozzle_diameter": "0.4"})
        self.agent.start_discovery(True, False)
        self.assertEqual(seen[0]["dev_id"], "10.0.0.2")
        self.assertEqual(seen[0]["dev_type"], "Anycubic Kobra 3")   # before the printer answers: the preset's model
        self.assertEqual(self.agent._nozzle, 0.4)

    def test_announce_without_a_listener(self):
        self.agent._announce("d", "10.0.0.2")   # OrcaSlicer never set one: nothing to call

    def test_connect_needs_an_address_and_an_id(self):
        self.assertEqual(self.agent.connect_printer(pa.PrinterConnectionParams(dev_id="", host="10.0.0.2")),
                         plugin.ERR_INVALID_HANDLE)
        self.assertEqual(self.agent.connect_printer(pa.PrinterConnectionParams(dev_id="d", host="")),
                         plugin.ERR_INVALID_HANDLE)


class AgentAttach(AgentCase):
    def test_a_refused_address_is_asked_again_only_from_the_ui_thread(self):
        """OrcaSlicer's printer pool calls connect_printer on a worker thread on its own (its reconnects): a refused
        address is not asked about again there, where OrcaSlicer would only queue another dialog. From the UI thread
        (the user connecting the Device tab, a printer picked) it is."""
        self.bundle()
        plugin._refused.add("10.0.0.2")
        self.svc._ask_orcaslicer.side_effect = PermissionError("no")
        worker = threading.Thread(target=self.agent.attach, args=("10.0.0.2",))
        worker.start()
        worker.join(10)
        self.svc._ask_orcaslicer.assert_not_called()
        self.svc.connection.assert_called_with("10.0.0.2")   # the connection says why it does not connect
        self.agent.attach("10.0.0.2")
        self.svc._ask_orcaslicer.assert_called_once_with("10.0.0.2")

    def test_a_yes_from_the_ui_thread_connects_the_waiting_connection_once(self):
        """After a No the connection waits; the pool's reconnects on its worker thread neither ask nor try. Connecting
        from the Device tab (UI thread) asks, and its Yes connects without Retry, with one credentials lookup."""
        import connection
        import test_edges_service as tes
        self.bundle()
        for obj, name, value in ((connection, "RETRY_FIRST", 0.01), (connection, "RETRY_MAX", 0.02),
                                 (connection.rinkhals, "probe", lambda host, port: None), (kobra, "Printer", tes.FakePrinter)):
            self.patch(obj, name, value)
        answer, fetches = [PermissionError("no")], []

        def ask(host):   # OrcaSlicer's dialog: the scripted answer
            if answer:
                raise answer[0]
        self.svc._ask_orcaslicer.side_effect = ask
        conn = connection.Connection(tes.HOST, lambda: None, lambda m: None, refused=plugin._refused,
                                     fetch=lambda host, port=18910: fetches.append(host) or tes.CREDS)
        self.addCleanup(conn.stop)
        self.svc.connection.side_effect = lambda host: conn.start()

        def on_worker():
            worker = threading.Thread(target=self.agent.attach, args=(tes.HOST,))
            worker.start()
            worker.join(10)
        on_worker()   # the pool's first connect: asked once (a dialog OrcaSlicer queues), refused
        self.assertTrue(wait(lambda: conn.held and conn.denied, 5))
        on_worker()   # a pool reconnect: no dialog, no attempt
        time.sleep(0.2)
        self.assertEqual((self.svc._ask_orcaslicer.call_count, fetches, conn.failures), (1, [], 1))
        answer.clear()   # Yes this time
        self.agent.attach(tes.HOST)
        self.assertTrue(wait(lambda: conn.connected, 5))
        self.assertEqual(self.svc._ask_orcaslicer.call_count, 2)
        self.agent.attach(tes.HOST)   # once allowed, connecting again retries nothing
        time.sleep(0.2)
        self.assertEqual(fetches, [tes.HOST])

    def test_connecting_after_a_refusal_retries_only_on_a_yes(self):
        """A No again, or a Yes for a connection no refusal holds, leaves the connection's retry delay alone."""
        self.bundle()
        conns = {"10.0.0.2": mock.Mock(held=True, denied=True), "10.0.0.3": mock.Mock(held=False, denied=False)}
        self.svc.connection.side_effect = conns.get
        plugin._refused.add("10.0.0.2")
        self.svc._ask_orcaslicer.side_effect = PermissionError("no")
        self.agent.attach("10.0.0.2")
        self.svc._ask_orcaslicer.side_effect = None
        self.agent.attach("10.0.0.3")   # a healthy connection: the Yes retries nothing
        conns["10.0.0.3"].retry.assert_not_called()
        conns["10.0.0.2"].retry.assert_not_called()
        self.agent.attach("10.0.0.2")
        conns["10.0.0.2"].retry.assert_called_once_with()

    def test_a_yes_from_the_ui_thread_connects_a_connection_its_own_attempt_had_refused(self):
        """Review of 0.39.4: OrcaSlicer refused the connection's own attempt off the UI thread, so the address never
        entered _refused, and the connection waits for the user. Connecting from the Device tab asks, and the Yes
        connects it once, whether or not the address was refused in the dialog before."""
        self.bundle()
        self.svc._ask_orcaslicer.side_effect = None   # Yes
        for host, refused_before in (("10.0.0.9", False), ("10.0.0.8", True)):
            with self.subTest(refused_before=refused_before):
                conn = mock.Mock(held=True, denied=True)
                self.svc.connection.side_effect = lambda h, conn=conn: conn
                if refused_before:
                    plugin._refused.add(host)
                self.agent.attach(host)
                self.svc._ask_orcaslicer.assert_called_with(host)
                self.assertIn(host, plugin._granted)
                self.assertNotIn(host, plugin._refused)
                conn.retry.assert_called_once_with()
                self.agent.attach(host)   # granted now: connecting again neither asks nor retries again
                conn.retry.assert_called_once_with()

    def test_a_held_connection_is_not_retried_without_the_users_yes_on_the_ui_thread(self):
        """No retry from the pool's worker thread (even when OrcaSlicer passes the address silently), for an address
        granted before (nothing was asked), after a No (the refusal stays until the user acts), or for a connection
        held by another app rather than by OrcaSlicer's refusal."""
        self.bundle()
        conn = mock.Mock(held=True, denied=True)
        self.svc.connection.side_effect = lambda host: conn
        self.svc._ask_orcaslicer.side_effect = None
        worker = threading.Thread(target=self.agent.attach, args=("10.0.0.2",))
        worker.start()
        worker.join(10)
        self.svc._ask_orcaslicer.assert_called_once_with("10.0.0.2")
        conn.retry.assert_not_called()
        plugin._granted.add("10.0.0.3")
        self.agent.attach("10.0.0.3")
        self.assertEqual(self.svc._ask_orcaslicer.call_count, 1)   # granted before: not asked
        conn.retry.assert_not_called()
        self.svc._ask_orcaslicer.side_effect = PermissionError("no")
        self.agent.attach("10.0.0.4")
        self.assertIn("10.0.0.4", plugin._refused)
        self.assertNotIn("10.0.0.4", plugin._granted)
        conn.retry.assert_not_called()
        self.svc._ask_orcaslicer.side_effect = None
        conn.denied = False   # a one-client printer another app holds: only Try now tries again
        self.agent.attach("10.0.0.5")
        self.assertIn("10.0.0.5", plugin._granted)
        conn.retry.assert_not_called()

    def test_a_printer_that_cannot_be_reached_keeps_the_old_one(self):
        self.agent.host = "10.0.0.2"
        self.svc.connection.side_effect = kobra.KobraError("Anycubic Cloud is off")
        with self.assertRaises(kobra.KobraError):
            self.agent.attach("cloud:5")
        self.assertEqual(self.agent.host, "10.0.0.2")

    def test_attach_moves_and_releases_the_previous_printer(self):
        self.bundle()
        plugin._service = self.svc
        released = threading.Event()
        self.svc.release.side_effect = lambda host: released.set()
        self.assertEqual(self.agent.attach("10.0.0.2"), plugin.OK)
        self.assertIn(self.agent, plugin._live_agents)
        self.assertIn("agent", plugin._users)
        self.svc.connection.return_value.add_listener.assert_called_once()
        self.agent.attach("10.0.0.3")
        self.assertTrue(released.wait(5))
        self.svc.release.assert_called_once_with("10.0.0.2")
        self.svc.connections = {"10.0.0.3": self.svc.connection.return_value}
        closing = threading.Event()
        plugin._open_dialogs.add(closing)
        self.agent.on_unload()
        self.assertTrue(closing.is_set())   # an open print setup window closes, nothing is sent
        self.assertEqual((self.agent.host, self.agent.dev_id), ("", ""))
        self.assertNotIn(self.agent, plugin._live_agents)
        self.svc.connection.return_value.remove_listener.assert_called()
        self.agent.on_load()
        self.assertIn("agent", plugin._users)

    def test_release_without_a_service_starts_none(self):
        plugin._service = None
        with mock.patch.object(plugin.threading, "Thread", _Raises(AssertionError("no thread"))):
            plugin.KobraAgent._release("10.0.0.2")
            plugin.KobraAgent._release("")

    def test_catalog_unreadable_keeps_the_last(self):
        self.agent._catalog = (["kept"], "Kobra")
        self.patch(orca.host, "preset_bundle", _Raises(RuntimeError("no bundle")))
        self.agent._refresh_catalog()
        self.assertEqual(self.agent._catalog, (["kept"], "Kobra"))
        self.assertTrue(self.logged("filament presets not readable"))

    def test_links(self):
        plugin._service, self.agent.host = self.svc, "10.0.0.2"   # attached: the running service reads them
        self.svc.links_for.return_value = (["s"], {0: 1})
        self.agent._load_links("target")
        self.assertEqual(self.agent._links, (["s"], {0: 1}))
        self.svc.links_for.side_effect = OSError("Spoolman down")
        self.agent._load_links("target")
        self.assertEqual(self.agent._links, (["s"], {0: 1}))   # the last links stay
        self.assertTrue(self.logged("Spoolman links for the Device tab not read"))
        self.agent._links_busy.acquire()
        self.svc.links_for.reset_mock()
        self.agent._load_links("target")   # still reading: not twice at once
        self.svc.links_for.assert_not_called()
        self.agent._links_busy.release()

    def test_a_read_for_the_previous_printer_is_dropped_and_the_new_one_read(self):
        """Review r4 (Codex): A's slow read landed after attaching to B, whose own read had been skipped."""
        def links_for(target):
            if target == "A":
                self.agent._links_gen += 1           # attach() to B while A's read runs
                self.agent._links = ([], {})
                self.agent._load_links("B")          # busy: done right after A's
                return (["a"], {0: 1})
            return (["b"], {0: 2})
        plugin._service, self.agent.host = self.svc, "10.0.0.2"
        self.svc.links_for.side_effect = links_for
        self.agent._load_links("A")
        self.assertEqual(self.agent._links, (["b"], {0: 2}))
        self.assertEqual([c.args[0] for c in self.svc.links_for.call_args_list], ["A", "B"])

    def test_a_read_let_go_after_unload_starts_no_service(self):
        """A links thread (or a catalog re-read queued on the UI thread) that runs after on_unload: no new service, no
        Spoolman read. It called the lazy plugin.service() (UnloadCycles failed once)."""
        started = mock.Mock(return_value=self.svc)
        self.patch(plugin, "service", started)
        self.agent._load_links("target")   # unloaded: no host, no service
        plugin._service = self.svc
        self.agent._load_links("target")   # reloaded at once: the new capabilities' service is not this agent's
        started.assert_not_called()
        self.svc.links_for.assert_not_called()
        self.assertEqual(self.agent._links, ([], {}))

    def test_bound_spools(self):
        self.agent.host = "10.0.0.2"
        self.agent._links = ([{"id": 1, "material": "PLA"}], {0: 1, 1: 99})
        self.assertEqual(self.agent._bound_spools(), {0: {"id": 1, "material": "PLA"}})   # spool 99 is unknown
        plugin._service = self.svc
        self.svc.target = types.SimpleNamespace(host="10.0.0.2")
        self.svc.spools, self.svc.bindings = [{"id": 2, "material": "PETG"}], {3: 2}
        self.assertEqual(self.agent._bound_spools(), {3: {"id": 2, "material": "PETG"}})   # the tab's, up to date
        self.svc.target = types.SimpleNamespace(host="10.0.0.9")
        self.assertEqual(self.agent._bound_spools(), {0: {"id": 1, "material": "PLA"}})


class AgentPresets(AgentCase):
    def test_preferred_rereads_after_a_clock_set_back(self):
        queued = []
        self.agent.set_queue_on_main_fn(queued.append)
        self.agent._catalog_at = time.time() + 3600   # the clock went back an hour
        pick = self.agent._preferred()
        self.assertLessEqual(self.agent._catalog_at, time.time())
        self.assertEqual(len(queued), 1)
        self.assertEqual(pick({"global_index": 0, "type": "PLA", "colour": "#FF0000"})["type"], "PLA")
        self.agent._preferred()   # fresh now: not read again
        self.assertEqual(len(queued), 1)

    def test_preferred_without_queue_on_main(self):
        self.agent._catalog_at = 0.0
        self.agent._preferred()
        self.assertGreater(self.agent._catalog_at, 0)

    def test_linked_id(self):
        self.assertEqual(self.agent._linked_id(None), "")
        self.assertEqual(self.agent._linked_id({"orca_preset": "Mine"}), "")   # user presets not read yet
        self.agent._user_presets = [{"name": "Mine", "compatible": True, "file": "/nope.json", "inherits": ""},
                                    {"name": "a", "compatible": True, "file": "", "inherits": ""},
                                    {"name": "A", "compatible": True, "file": "", "inherits": ""}]
        self.patch(plugin.spooler_bridge, "standalone_preset", lambda preset, log=None: ("P" + preset["name"], "PLA"))
        self.assertEqual(self.agent._linked_id({"orca_preset": "Mine"}), "PMine")
        self.assertEqual(self.agent._linked_id({"orca_preset": "Gone"}), "")
        self.assertEqual(self.agent._linked_id({"orca_preset": "mine2"}), "")

    def test_preset_notices_once_a_session(self):
        published = []
        svc = FakeSvc()
        svc.publish.side_effect = published.append
        plugin._service = svc
        self.agent._user_presets = [{"name": "a", "compatible": True, "file": "", "inherits": ""},
                                    {"name": "A", "compatible": True, "file": "", "inherits": ""}]
        self.agent._linked_id({"orca_preset": "Ü-Preset"})
        self.agent._linked_id({"orca_preset": "Ü-Preset"})
        self.assertEqual(len(published), 1)
        self.assertIn("isn't one of your own presets", published[0]["text"])
        self.agent._preset_notice("a", "ambiguous")
        self.assertIn("matches several of your presets", published[1]["text"])
        plugin._service = None
        self.agent._preset_notice("b", "missing")   # no service: logged only
        self.assertEqual(len(published), 2)
        self.assertTrue(self.logged('"b"'))


class AgentPush(AgentCase):
    def test_a_failing_push_does_not_end_the_loop(self):
        pushes = []
        stop = threading.Event()

        def push():
            pushes.append(1)
            if len(pushes) == 2:
                stop.set()
            raise RuntimeError("bad sample")
        self.patch(plugin, "PUSH_EVERY", 0.0)
        self.patch(self.agent, "_push", push)
        self.agent._dirty.set()
        thread = threading.Thread(target=self.agent._push_loop, args=(stop,), daemon=True)
        thread.start()
        while thread.is_alive() and not stop.is_set():
            self.agent._dirty.set()
            time.sleep(0.01)
        self.agent._dirty.set()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertGreaterEqual(len(pushes), 2)
        self.assertTrue(self.logged("Device tab status push failed"))

    def test_stop_while_waiting(self):
        stop = threading.Event()
        stop.set()
        self.agent._dirty.set()
        self.patch(self.agent, "_push", _Raises(AssertionError("pushed after stop")))
        self.agent._push_loop(stop)

    def test_a_push_let_go_after_unload_starts_no_service(self):
        """The push thread past its stop check when the plugin unloads: no new service."""
        started = mock.Mock(return_value=self.svc)
        self.patch(plugin, "service", started)
        self.svc.view_for.return_value = {"connected": True}
        self.agent.dev_id, self.agent.host = "dev", "10.0.0.2"
        self.agent._push()
        started.assert_not_called()
        self.assertEqual(self.messages, [])

    def test_connected_is_announced_once_and_offline_sends_no_status(self):
        plugin._service = self.svc
        connects = []
        self.agent.set_on_local_connect_fn(lambda *a: connects.append(a))
        self.agent.set_on_printer_connected_fn(lambda *a: connects.append(a))
        self.agent.dev_id, self.agent.host = "dev", "10.0.0.2"
        self.agent._push()   # no view yet
        self.svc.view_for.return_value = {"connected": False}
        self.agent._push()
        self.assertEqual((connects, self.messages), ([], []))
        self.svc.view_for.return_value = {"connected": True}
        self.patch(plugin, "status_data", lambda view: ({"slots": [], "mode": "ace", "limits": {"nozzle_max": 300, "bed_max": 100}}, []))
        self.patch(plugin.bambu, "push_status", lambda view, slots, *a: {"print": {"slots": slots}})
        self.patch(self.agent, "_preferred", lambda: None)
        self.agent._push()
        self.agent._push()
        self.assertEqual(connects, [(plugin.CONNECT_OK, "dev", "0"), ("dev",)])
        self.assertEqual(self.messages, [{"print": {"slots": None}}] * 2)   # no box report yet: no "ams" at all


def _cmd(section, command, **body):
    return json.dumps({section: {"command": command, "sequence_id": "7", **body}})


class AgentCommands(AgentCase):
    def setUp(self):
        super().setUp()
        self.agent.host, self.agent.access_code = "10.0.0.2", "1234"
        self.view = {"connected": True, "state": "printing", "firmware": "2.1", "model": "Anycubic Kobra X"}
        self.svc.view_for.return_value = self.view
        self.flags = {"pause": True, "resume": True, "stop": True, "move": False, "heat": True, "feed": True}
        self.patch(plugin, "can_flags", lambda view: self.flags)
        self.loaded = -1
        self.patch(plugin, "status_data", lambda view: ({"loaded_slot": self.loaded,
                                                         "slots": [{"global_index": 5, "box_pos": 0, "index": 1}]}, []))
        self.ran = []
        self.patch(plugin.threading, "Thread", self.fake_thread)

    def fake_thread(self, target, args=(), name="", daemon=True):
        ran = self.ran
        return types.SimpleNamespace(start=lambda: ran.append((target, args)))

    def send(self, text):
        return self.agent.send_message("dev", text, 0, 0)

    def test_invalid_and_unsupported(self):
        self.assertEqual(self.send("{not json"), plugin.ERR_INVALID_RESULT)
        self.assertEqual(self.send("[]"), plugin.ERR_INVALID_RESULT)
        self.assertEqual(self.send(_cmd("print", "skip_objects")), plugin.bambu.UNSUPPORTED)

    def test_replies_without_the_printer(self):
        self.svc.view_for.return_value = None
        self.assertEqual(self.send(_cmd("info", "get_version")), plugin.OK)
        self.assertEqual(self.send(_cmd("system", "get_access_code")), plugin.OK)
        self.assertEqual(self.messages[0]["info"]["module"][0], {"name": "ota", "sw_ver": "", "product_name": plugin.MODEL})
        self.assertEqual(self.messages[1]["system"]["access_code"], "1234")
        self.agent._dirty.clear()
        self.assertEqual(self.send(_cmd("pushing", "pushall")), plugin.OK)
        self.assertTrue(self.agent._dirty.is_set())
        self.assertEqual(self.send(_cmd("pushing", "stop")), plugin.OK)   # a noop without G-code: no reply
        self.assertEqual(len(self.messages), 2)
        self.assertEqual(self.send(_cmd("print", "gcode_line", param="G90\n")), plugin.OK)
        self.assertEqual(self.messages[2]["print"]["result"], "success")

    def test_offline_and_refused(self):
        self.svc.view_for.return_value = {"connected": False}
        self.assertEqual(self.send(_cmd("print", "pause")), plugin.ERR_CONNECT)
        self.agent.host = ""
        self.assertEqual(self.send(_cmd("print", "pause")), plugin.ERR_CONNECT)
        self.agent.host = "10.0.0.2"
        self.svc.view_for.return_value = self.view
        self.assertEqual(self.send(_cmd("print", "gcode_line", param="G28")), plugin.ERR_INVALID_HANDLE)   # move off
        self.assertEqual(self.send(_cmd("print", "ams_change_filament", slot_id=255)), plugin.ERR_INVALID_HANDLE)
        self.assertEqual(self.ran, [])

    def test_accepted_commands_run_on_their_own_thread(self):
        self.loaded = 2
        self.assertEqual(self.send(_cmd("print", "ams_change_filament", slot_id=255)), plugin.OK)
        self.assertEqual(self.send(_cmd("print", "pause")), plugin.OK)
        self.assertEqual([args[1]["kind"] for _, args in self.ran], ["slot_retract", "pause"])

    def test_run_command(self):
        self.agent._run_command("10.0.0.2", {"kind": "slot_feed", "tray": 1, "seq": "1"}, "{}")
        self.svc.call.assert_called_once_with("10.0.0.2", "slot_feed", slot=5)
        self.agent._run_command("10.0.0.2", {"kind": "slot_feed", "tray": 9, "seq": "2"}, "{}")
        self.assertTrue(self.logged("Device tab slot_feed failed: no such tray"))
        self.svc.call.side_effect = kobra.KobraError("refused")
        self.agent._run_command("10.0.0.2", {"kind": "home", "axes": "xyz", "gcode": True, "seq": "3"},
                                _cmd("print", "gcode_line", param="G28"))
        self.assertEqual(self.messages[-1]["print"], {"command": "gcode_line", "sequence_id": "3", "param": "G28",
                                                      "result": "failed"})
        self.svc.call.side_effect = None
        self.agent._run_command("10.0.0.2", {"kind": "home", "axes": "xyz", "gcode": True, "seq": "4"}, "not json")
        self.assertEqual(self.messages[-1]["print"]["result"], "success")
        self.assertEqual(self.messages[-1]["print"]["param"], "")


class AgentCamera(AgentCase):
    def test_stream_mode_by_scheme(self):
        self.agent.host = "10.0.0.2"
        for url, mode in (("http://10.0.0.2:18088/live/x", pa.CameraStreamMode.HTTP),
                          ("HTTPS://10.0.0.2/x", pa.CameraStreamMode.HTTPS), ("rtsp://10.0.0.2/live", pa.CameraStreamMode.RTSP),
                          ("", pa.CameraStreamMode.None_), ("ftp://x", pa.CameraStreamMode.None_)):
            self.patch(plugin, "camera_url_for", lambda view, host, log, refused, override="", u=url, **_: u)
            self.assertEqual(self.agent.get_camera_stream_mode(), mode, url)
            self.assertEqual(self.agent.get_camera_url(), url)

    def test_start_camera_once_per_stream(self):
        self.assertEqual(self.agent.command_start_camera("d"), plugin.ERR_CONNECT)   # no printer
        self.agent.host = "10.0.0.2"
        conn = mock.Mock(connected=False)
        self.svc.connections = {"10.0.0.2": conn}
        self.assertEqual(self.agent.command_start_camera("d"), plugin.ERR_CONNECT)
        conn.connected = True
        conn.view.return_value = {"camera_url_rev": 1}
        started = []
        conn.printer.start_camera.side_effect = lambda: started.append(1)
        self.assertEqual(self.agent.command_start_camera("d"), plugin.OK)
        self.assertEqual(self.agent.command_start_camera("d"), plugin.OK)
        wait(lambda: started)
        time.sleep(0.05)
        self.assertEqual(started, [1])
        conn.printer = None
        self.assertEqual(self.agent.command_start_camera("d"), plugin.ERR_CONNECT)


class JobParams(unittest.TestCase):
    def test_parse_json_defaults(self):
        for text in (None, "", "{", "null", '"x"', "{}"):
            self.assertEqual(plugin._parse_json(text, []), [], text)
        self.assertEqual(plugin._parse_json(b"[1]", []), [1])

    def test_job_filaments_odd_mappings(self):
        params = types.SimpleNamespace(ams_mapping='[0, true, 2.0, "3", null]',
                                       ams_mapping_info='[{"sourceColor": "#FF0000", "filamentType": "PLA"}, "x"]')
        trays, filaments = plugin.job_filaments(params)
        self.assertEqual(trays, [0, -1, 2, -1, -1])
        self.assertEqual(filaments[0], {"colour": "#FF0000", "type": "PLA"})
        self.assertEqual(filaments[1:], [{"colour": "#FFFFFF", "type": ""}] * 4)
        self.assertEqual(plugin.job_filaments(types.SimpleNamespace()), ([], []))

    def test_job_filaments_keep_orcaslicers_types_and_as_loaded_respects_rfid(self):
        """PrintParams' ams_mapping_info goes to the print job as OrcaSlicer sent it (the slice's own variant is matched in
        printsetup.job_filaments). A linked spool's variant comes from its name only for an untagged slot, and a colour name
        alone ("Metal Grey") is none."""
        params = types.SimpleNamespace(
            ams_mapping="[0, 1]",
            ams_mapping_info='[{"sourceColor": "#101010", "filamentType": "PLA", "filamentId": "OFmY0l6t"},'
                             ' {"sourceColor": "#FFFFFF", "filamentType": "PLA", "filamentId": "OFmpMwxS"}]')
        trays, filaments = plugin.job_filaments(params)
        self.assertEqual((trays, filaments), ([0, 1], [{"colour": "#101010", "type": "PLA"}, {"colour": "#FFFFFF", "type": "PLA"}]))
        tagged, plain = {"type": "PLA Matte", "tag": "AHPLMT-101"}, {"type": "PLA", "tag": ""}
        self.assertEqual(plugin.as_loaded({"type": "PLA Matte"}, {"material": "PLA", "name": "Black"})["type"], "PLA Matte")
        self.assertEqual(plugin.as_loaded(plain, {"material": "PLA", "name": "Matte Black"})["type"], "PLA Matte")
        self.assertEqual(plugin.as_loaded(plain, {"material": "PLA", "name": "Metal Grey"})["type"], "PLA")
        self.assertEqual(plugin.as_loaded(tagged, {"material": "PLA", "name": "Metal Grey"})["type"], "PLA Matte")
        self.assertEqual(plugin.as_loaded(tagged, {"material": "PLA Silk", "name": "Silk Gold"})["type"], "PLA Matte")
        self.assertEqual(plugin.as_loaded({"type": "PLA", "tag": "AHPLBK-101"}, {"material": "PLA", "name": "Matte Black"})["type"], "PLA")
        self.assertEqual(plugin.as_loaded({"type": "PLA"}, {"material": "PETG", "name": "Clear"})["type"], "PETG")
        self.assertIs(plugin.as_loaded(plain, {"name": "Matte Black"}), plain)   # no material: the slot as is
        self.assertIs(plugin.as_loaded(tagged, None), tagged)

    def test_job_task_needs_the_setting_for_untested_options(self):
        params = types.SimpleNamespace(task_bed_leveling=True, task_flow_cali=True, task_record_timelapse=True)
        self.assertEqual(plugin.job_task(params, {}), {"auto_leveling": True, "vibration_compensation": False,
                                                       "flow_calibration": False, "timelapse": False})
        self.assertEqual(plugin.job_task(params, {"auto_leveling": False, "flow_calibration": True, "timelapse": True,
                                                  "vibration_compensation": 1}),
                         {"auto_leveling": False, "vibration_compensation": True, "flow_calibration": True, "timelapse": True})


def _params(**kw):
    return pa.PrintParams(**{"filename": "/tmp/x.gcode", "project_name": "cube", "plate_index": 1, **kw})


class AgentJobs(AgentCase):
    def setUp(self):
        super().setUp()
        self.agent.host = "10.0.0.2"
        plugin.get_store().update({"print_dialog": False})

    def test_verify_job(self):
        self.assertEqual(self.agent.start_send_gcode_to_sdcard(_params(project_name="verify_job"), None, None, None), plugin.OK)
        self.svc.ready.assert_called_once_with("10.0.0.2")
        self.svc.ready.side_effect = kobra.KobraError("offline")
        self.assertEqual(self.agent.start_send_gcode_to_sdcard(_params(project_name="verify_job"), None, None, None),
                         plugin.ERR_CONNECT)
        self.svc.send_file.assert_not_called()

    def test_send_cancelled_after_the_check(self):
        self.assertEqual(self.agent.start_send_gcode_to_sdcard(_params(), self.update, lambda: True, None), plugin.ERR_CANCELED)
        self.svc.send_file.assert_not_called()

    def test_send_cancelled_during_the_upload(self):
        self.svc.send_file.side_effect = kobra.Cancelled("cancelled")
        self.assertEqual(self.agent.start_send_gcode_to_sdcard(_params(), None, None, None), plugin.ERR_CANCELED)

    def test_send_failure_and_success(self):
        self.svc.send_file.side_effect = OSError("connection reset")
        self.assertEqual(self.agent.start_send_gcode_to_sdcard(_params(), self.update, None, None), plugin.ERR_SG_UPLOAD)
        self.assertEqual(self.updates[-1], (plugin.STAGE_ERROR, plugin.ERR_SG_UPLOAD, "connection reset"))
        self.assertEqual(self.agent.start_send_gcode_to_sdcard(_params(), None, None, None), plugin.ERR_SG_UPLOAD)
        self.svc.send_file.side_effect = None
        self.svc.check_gcode.return_value = ["skips the config block"]
        self.assertEqual(self.agent.start_send_gcode_to_sdcard(_params(project_name="", task_name="t"), self.update, None, None),
                         plugin.OK)
        self.assertEqual(self.svc.send_file.call_args[0][2], "t")
        self.assertEqual(self.updates[-1], (plugin.STAGE_FINISHED, 100, "File uploaded G-code warning: see the notification."))
        self.assertEqual(self.agent.start_send_gcode_to_sdcard(_params(), None, None, None), plugin.OK)

    def test_progress(self):
        progress = plugin.KobraAgent._progress(self.update)
        for sent, total in ((0, 10), (0, 10), (5, 10), (1, 0)):
            progress(sent, total)
        self.assertEqual([u[1] for u in self.updates], [0, 50, 100])
        plugin.KobraAgent._progress(None)(1, 2)   # no update_fn: nothing to call

    def test_local_print_cancelled_at_once(self):
        self.assertEqual(self.agent.start_local_print(_params(), self.update, lambda: True), plugin.ERR_CANCELED)
        self.assertEqual(self.updates, [(plugin.STAGE_CREATE, 0, "Preparing...")])

    def test_local_print_cancelled_after_the_check(self):
        answers = iter([False, True])
        self.assertEqual(self.agent.start_local_print(_params(), None, lambda: next(answers)), plugin.ERR_CANCELED)
        self.svc.print_job.assert_not_called()

    def test_local_print_prefers_an_existing_dst_file(self):
        dst = os.path.join(self.storage, "plate.3mf")
        open(dst, "wb").close()
        self.agent.start_local_print(_params(dst_file=dst, ams_mapping="[0]"), None, None)
        args = self.svc.print_job.call_args
        self.assertEqual(args[0][:5], ("10.0.0.2", dst, 1, "cube", [0]))
        self.assertIsNone(args[1]["auto_feed"])
        self.assertFalse(args[1]["notice"]("text"))   # no update_fn: a notice is dropped
        self.agent.start_local_print(_params(dst_file=os.path.join(self.storage, "gone.3mf")), None, None)
        self.assertEqual(self.svc.print_job.call_args[0][1], "/tmp/x.gcode")

    def test_local_print_failures_by_stage(self):
        def failing(stage, exc):
            def print_job(*a, **kw):
                a[9](stage)
                raise exc
            return print_job
        self.svc.print_job.side_effect = failing("upload", OSError("reset"))
        self.assertEqual(self.agent.start_local_print(_params(), self.update, None), plugin.ERR_LP_UPLOAD)
        self.assertIn((plugin.STAGE_UPLOAD, 0, "Uploading G-code..."), self.updates)
        self.svc.print_job.side_effect = failing("start", kobra.KobraError("refused"))
        self.assertEqual(self.agent.start_local_print(_params(), self.update, None), plugin.ERR_LP_PUBLISH)
        self.assertIn((plugin.STAGE_SENDING, 0, "Starting print..."), self.updates)
        self.svc.print_job.side_effect = kobra.Cancelled("cancelled")
        self.assertEqual(self.agent.start_local_print(_params(), self.update, None), plugin.ERR_CANCELED)
        self.svc.print_job.side_effect = None
        self.assertEqual(self.agent.start_local_print_with_record(_params(), None, None, None), plugin.OK)

    def test_print_setup_window_outcomes(self):
        plugin.get_store().update({"print_dialog": True})
        self.patch(plugin, "ask_print", _Raises(printsetup.Cancelled()))
        self.assertEqual(self.agent.start_local_print(_params(), self.update, None), plugin.ERR_CANCELED)
        self.patch(plugin, "ask_print", _Raises(kobra.KobraError("the printer is busy")))
        self.assertEqual(self.agent.start_local_print(_params(), None, None), plugin.ERR_LP_PUBLISH)

        def remember():
            raise OSError("settings read-only")
        choice = {"trays": [3], "filaments": [], "task": {"timelapse": False}, "name": "picked", "host": "10.0.0.7",
                  "auto_feed": True, "remember": remember}
        self.patch(plugin, "ask_print", lambda *a: choice)
        self.assertEqual(self.agent.start_local_print(_params(), self.update, None), plugin.OK)
        args = self.svc.print_job.call_args
        self.assertEqual(args[0][:5], ("10.0.0.7", "/tmp/x.gcode", 1, "picked", [3]))
        self.assertTrue(args[1]["auto_feed"])
        self.assertTrue(self.logged("options not remembered (settings read-only)"))
        self.assertEqual(self.updates[-1], (plugin.STAGE_FINISHED, 100, "Print started"))

    def test_sdcard_print(self):
        self.svc.call.side_effect = kobra.KobraError("no such file")
        self.assertEqual(self.agent.start_sdcard_print(_params(dst_file="/sd/a b.gcode"), self.update, None), plugin.ERR_LP_PUBLISH)
        self.svc.call.side_effect = None
        self.assertEqual(self.agent.start_sdcard_print(_params(filename="C:\\x\\plate.gcode"), None, None), plugin.OK)
        self.assertEqual(self.svc.call.call_args[1]["name"], os.path.basename("C:\\x\\plate.gcode"))
        self.assertEqual(self.agent.start_sdcard_print(_params(dst_file="/sd/a b.gcode"), self.update, None), plugin.OK)
        self.assertEqual(self.svc.call.call_args[1]["name"], "a b.gcode")
        self.assertNotIn("trays", self.svc.call.call_args[1])   # print setup off: the loaded slots, as before
        self.assertEqual(self.updates[-1], (plugin.STAGE_FINISHED, 100, "Print started"))

    def test_sdcard_print_opens_print_setup(self):
        """Orca Cloud comment 5726fb87: printing a file from OrcaSlicer's file manager never asked which slot each
        colour prints from. With "Show print setup before sending" on, Kobra print setup opens for it too."""
        plugin.get_store().update({"print_dialog": True})
        self.svc.call.return_value = {"materials": [], "info": {}}
        self.svc.print_snapshot.return_value = ({"slots": [], "mode": "ace_direct"}, {})
        self.patch(plugin, "ask_print", _Raises(printsetup.Cancelled()))
        self.assertEqual(self.agent.start_sdcard_print(_params(dst_file="/sd/a.gcode"), self.update, None), plugin.ERR_CANCELED)
        seen = []
        choice = {"trays": [6, 4], "filaments": [{"colour": "#00FF00", "type": "PLA"}] * 2, "task": {"timelapse": False},
                  "name": "renamed", "host": "10.0.0.7", "auto_feed": None, "remember": lambda: seen.append(1)}
        self.patch(plugin, "ask_print", lambda *a: choice)
        self.assertEqual(self.agent.start_sdcard_print(_params(dst_file="/sd/a.gcode"), self.update, None), plugin.OK)
        args = self.svc.call.call_args
        self.assertEqual(args[0], ("10.0.0.7", "file_print"))
        self.assertEqual((args[1]["name"], args[1]["trays"], args[1]["timelapse"]), ("a.gcode", [6, 4], False))
        self.assertEqual(seen, [1])

    def test_job_host_prefers_the_saved_printer_then_the_job(self):
        self.assertEqual(self.agent._job_host(_params(dev_ip="http://10.0.0.5")), "10.0.0.5")
        self.assertEqual(self.agent._job_host(_params()), "10.0.0.2")
        plugin.get_store().update({"printers": PRINTERS, "active_printer": "b"})
        self.assertEqual(self.agent._job_host(_params(dev_ip="10.0.0.5")), "10.0.0.3")


# ====================================================================== plugin.py: scripts and registration

class CheckScript(PluginCase):
    def setUp(self):
        super().setUp()
        self.svc = FakeSvc()
        self.svc.target = object()
        self.patch(plugin, "service", lambda publish=None: self.svc)
        self.patch(plugin, "preset_gcode_warnings", lambda: ["Preset warning."])

    def test_name(self):
        self.assertEqual(plugin.CheckConnection().get_name(), "Check printer connection")

    def test_not_found_with_choices_points_to_the_tab(self):
        self.svc.wait_located.side_effect = locate.NotFound("no printer answered", pending=["10.0.0.9"])
        out = plugin.CheckConnection().execute()
        self.assertEqual(out.status, "skipped")
        self.assertTrue(out.message.endswith("Open the Kobra Control tab to allow or choose the printer."))
        self.svc.wait_located.side_effect = locate.NotFound("no printer answered")
        self.assertEqual(plugin.CheckConnection().execute().message, "Couldn't reach the printer: no printer answered")

    def test_other_failures_carry_the_preset_warnings(self):
        self.svc.wait_located.return_value = types.SimpleNamespace(host="10.0.0.2")
        self.svc.ready.side_effect = TimeoutError("timed out")
        self.assertEqual(plugin.CheckConnection().execute().message, "Couldn't reach the printer: timed out Preset warning.")

    def test_success_without_filament(self):
        self.svc.wait_located.return_value = types.SimpleNamespace(host="10.0.0.2")
        self.svc.ready.return_value.view.return_value = {"printer_name": "", "firmware": "", "state": "free", "model": ""}
        self.patch(plugin, "status_data", lambda view: ({"slots": [{"global_index": 0, "status": 0, "type": ""}]}, []))
        out = plugin.CheckConnection().execute()
        self.assertEqual(out.status, "success")
        self.assertIn("at 10.0.0.2 (firmware ?)", out.message)
        self.assertIn("No filament loaded.", out.message)
        self.assertTrue(out.message.endswith("Preset warning."))


class FindCertificateScript(PluginCase):
    def test_name(self):
        self.assertEqual(plugin.FindCertificate().get_name(), "Find Anycubic certificate")

    def test_no_storage(self):
        self.patch(plugin, "_storage", lambda: "")
        self.assertEqual(plugin.FindCertificate().execute().message, "No storage folder to keep the certificate in.")

    def test_not_found_or_unreadable(self):
        for exc in (certs.CertError("no Anycubic Slicer Next"), PermissionError("Operation not permitted")):
            self.patch(plugin, "find_and_save_certificate", _Raises(exc))
            out = plugin.FindCertificate().execute()
            self.assertEqual((out.status, out.message), ("skipped", "No Anycubic Slicer certificate: %s" % exc))

    def test_found_retries_every_connection(self):
        conns = [mock.Mock(), mock.Mock()]
        svc = FakeSvc()
        svc.connections = {"a": conns[0], "b": conns[1]}
        plugin._service = svc
        self.patch(plugin, "find_and_save_certificate", lambda folder: types.SimpleNamespace(source="C:\\Program Files\\AnycubicSlicerNext"))
        out = plugin.FindCertificate().execute()
        self.assertEqual(out.message, "Anycubic Slicer certificate saved (found in C:\\Program Files\\AnycubicSlicerNext).")
        for conn in conns:
            conn.retry.assert_called_once_with()
        plugin._service = None
        self.assertEqual(plugin.FindCertificate().execute().status, "success")


class Register(PluginCase):
    def setUp(self):
        super().setUp()
        self.patch(orca, "permissions", [])
        self.patch(orca, "registered", [])
        self.patch(orca, "register_capability", orca.registered.append)
        self.patch(orca, "request_permissions", lambda **kw: orca.permissions.append(kw))

    def test_bridge_and_cloud_add_their_hosts(self):
        plugin.get_store().update({"bridge_enabled": True, "cloud_enabled": True, "host": "10.0.0.2"})
        plugin.KobraControl().register_capabilities()
        network = orca.permissions[-1]["network"]
        self.assertEqual(network[:3], ["http://10.0.0.2", "http://" + locate.SSDP_GROUP, "http://127.0.0.1"])
        self.assertEqual(network[3:], ["https://" + h for h in plugin.cloud_hosts()])
        self.assertIn("10.0.0.2", plugin._granted)

    def test_unreadable_settings_still_register(self):
        self.patch(plugin, "get_store", _Raises(OSError("settings.json: permission denied")))
        plugin.KobraControl().register_capabilities()
        self.assertEqual(orca.permissions[-1]["network"], ["http://" + locate.SSDP_GROUP])
        self.assertEqual(len(orca.registered), 7)   # SetUpKobraControl too


# ====================================================================== plugin.py: the print setup window

DATA = {"slots": [], "state": "free", "can": {"print": True}, "mode": "ace", "features": {}, "ace_units": []}


class _Window:
    def __init__(self, on_message, on_submit, on_close, fail_post=False):
        self.on_message, self.on_submit, self.on_close = on_message, on_submit, on_close
        self.open, self.posted, self.fail_post, self.closed = True, [], fail_post, 0

    def is_open(self):
        return self.open

    def close(self):
        self.closed += 1
        self.open = False

    def post(self, data):
        if self.fail_post:
            raise RuntimeError("window gone")
        self.posted.append(data)


class Dialog(PluginCase):
    def setUp(self):
        super().setUp()
        self.patch(plugin, "_open_dialogs", set())
        self.patch(plugin, "DIALOG_REFRESH", 0.02)
        self.svc = FakeSvc()
        self.svc.print_snapshot.return_value = (DATA, {})
        self.patch(plugin, "service", lambda publish=None: self.svc)
        self.windows = []
        self.fail_post = False
        self.patch(orca.host, "ui", types.SimpleNamespace(create_window=self.create_window, WINDOW_MODAL=1))

    def create_window(self, html, title="", width=0, height=0, on_message=None, on_close=None, on_submit=None, style=None):
        w = _Window(on_message, on_submit, on_close, self.fail_post)
        self.windows.append(w)
        return w

    def show(self, cancel_fn=None, rebuild=None, page=None):
        out, before = {}, len(self.windows)

        def run():
            try:
                out["value"] = plugin._show_print_dialog(page or {"printer": {"host": "10.0.0.2"}}, "10.0.0.2",
                                                         cancel_fn, DATA, rebuild)
            except Exception as e:
                out["error"] = e
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        window = wait(lambda: len(self.windows) > before and self.windows[-1])
        return window, thread, out

    def test_messages_that_are_not_for_it_and_settings(self):
        self.svc.publish.side_effect = RuntimeError("no tab")
        window, thread, out = self.show()
        window.on_message("not a dict")
        window.on_message({"ready": True, "open_settings": True})
        wait(lambda: self.logged("print dialog: Settings not shown"))
        window.on_message({"printer": "b"})   # no rebuild: a pick can't be used here, ignored
        window.on_submit({"trays": {}})
        thread.join(5)
        self.assertEqual(out["value"], ({"trays": {}}, DATA))
        self.assertEqual(plugin._open_dialogs, set())

    def test_print_dialog_refreshes_a_link_even_with_unchanged_printer_slots(self):
        slot = {"global_index": 0, "box_id": 0, "box_pos": 1, "index": 0, "type": "PLA", "color": [255, 0, 0],
                "usable": True, "percent": 37}
        data = {**DATA, "slots": [slot]}
        link = {0: {"name": "Ruby", "fraction": 0.8}}
        self.svc.print_snapshot.return_value = (data, link)
        window, thread, out = self.show()
        window.on_message({"ready": True})
        try:
            wait(lambda: window.posted and window.posted[-1]["slots"][0]["spool"] == "Ruby")
            self.svc.print_snapshot.return_value = (data, {})
            wait(lambda: window.posted[-1]["slots"][0]["spool"] == "")
            self.assertEqual(window.posted[-1]["slots"][0]["fraction"], 0.37)
            self.svc.print_snapshot.return_value = (data, link)
            wait(lambda: window.posted[-1]["slots"][0]["fraction"] == 0.8)
            self.assertEqual(window.posted[-1]["slots"][0]["spool"], "Ruby")
        finally:
            window.on_submit({"ok": 1})
            thread.join(5)
        self.assertEqual(out["value"], ({"ok": 1}, data))

    def test_a_refresh_posts_the_colour_hints_of_the_new_slots(self):
        """Review r5 (Gemini): a spool swapped while the window was open kept the colour hint from when it opened."""
        def slot(rgb):
            return {"global_index": 0, "box_id": 0, "box_pos": 1, "index": 0, "type": "PLA", "color": list(rgb),
                    "usable": True}
        page = {"printer": {"host": "10.0.0.2"}, "filaments": [{"index": 0, "colour": "#FF0000", "type": "PLA"}]}
        self.svc.print_snapshot.return_value = ({**DATA, "slots": [slot((0, 0, 255))]}, {})
        window, thread, out = self.show(page=page)
        window.on_message({"ready": True})
        wait(lambda: window.on_message({"refresh": True}) or any("slots" in p for p in window.posted))
        self.assertEqual(window.posted[0]["colour_far"], ["0:4"])
        self.svc.print_snapshot.return_value = ({**DATA, "slots": [slot((255, 0, 0))]}, {})
        wait(lambda: window.posted[-1].get("colour_far") == [])
        window.on_submit({"ok": 1})
        thread.join(5)

    def test_a_refresh_posts_the_slots_and_an_unreachable_printer_shows_offline(self):
        window, thread, out = self.show()
        window.on_message({"ready": True})
        # asked again until answered: a request that lands between the refresher's wait and clear is lost (bugs_plugin.py)
        wait(lambda: window.on_message({"refresh": True}) or any("slots" in p for p in window.posted))
        self.assertEqual(window.posted[0], {"slots": [], "state": "free", "can_print": True, "colour_far": []})
        self.svc.print_snapshot.side_effect = OSError("unreachable")
        wait(lambda: any(p.get("state") == "offline" for p in window.posted))
        self.assertFalse([p for p in window.posted if p.get("state") == "offline"][0]["can_print"])
        self.svc.print_snapshot.side_effect = None
        count = len(window.posted)
        wait(lambda: len(window.posted) > count and window.posted[-1]["state"] == "free")   # back: posted even unchanged
        window.on_submit({"ok": 1})
        thread.join(5)
        self.assertEqual(out["value"][0], {"ok": 1})

    def test_a_window_that_cannot_be_updated(self):
        self.fail_post = True
        self.svc.print_snapshot.side_effect = OSError("unreachable")
        window, thread, out = self.show()
        wait(lambda: self.logged("print dialog: not updated (window gone)"))
        window.on_submit({})
        thread.join(5)

    def test_picking_another_saved_printer(self):
        picks, builds = [], []
        self.patch(plugin, "use_printer", lambda pid: picks.append(pid) or pid != "missing")
        self.patch(plugin, "selected_host", lambda: "10.0.0.3")
        fail = [True]

        def rebuild(host):
            builds.append(host)
            if fail[0]:
                fail[0] = False
                raise kobra.KobraError("not reachable yet")
            return {"printer": {"host": host}, "n": len(builds)}, {**DATA, "state": "busy"}
        window, thread, out = self.show(rebuild=rebuild)
        window.on_message({"ready": True, "printer": "b"})
        wait(lambda: any("page" in p for p in window.posted))
        self.assertTrue(self.logged("printer not switched yet (not reachable yet)"))
        self.assertEqual(window.posted[[i for i, p in enumerate(window.posted) if "page" in p][0]]["page"]["printer"]["host"],
                         "10.0.0.3")
        self.assertEqual(picks, ["b"])   # made once; only its page is built again at the next tick
        self.assertEqual(builds, ["10.0.0.3", "10.0.0.3"])
        window.on_message({"printer": "b"})   # the same pick again: not made again, only its page
        wait(lambda: len(builds) == 3)
        self.assertEqual(picks, ["b"])
        posted = len(window.posted)
        window.on_message({"printer": "missing"})   # no such printer: the page as it is, again
        page = wait(lambda: next((p["page"] for p in window.posted[posted:] if "page" in p), None))
        self.assertEqual(page["printer"]["host"], "10.0.0.3")
        # the window now follows the printer picked
        wait(lambda: any(c[0][0] == "10.0.0.3" for c in self.svc.print_snapshot.call_args_list))
        window.on_submit({"printer": "b"})
        thread.join(5)
        self.assertEqual(out["value"][0], {"printer": "b"})

    def test_cancel_unload_and_close(self):
        window, thread, out = self.show(cancel_fn=lambda: True)
        thread.join(5)
        self.assertIsInstance(out["error"], printsetup.Cancelled)
        self.assertEqual(window.closed, 1)
        window, thread, out = self.show()
        wait(lambda: plugin._open_dialogs)
        next(iter(plugin._open_dialogs)).set()   # the printer agent unloads
        thread.join(5)
        self.assertIsInstance(out["error"], printsetup.Cancelled)
        window, thread, out = self.show()
        window.on_message({"ready": True})
        window.open = False   # closed with the title bar's X: no answer
        thread.join(5)
        self.assertEqual(out["value"], (None, DATA))

    def test_a_window_that_never_shows_or_stays_open_too_long(self):
        self.patch(plugin, "DIALOG_READY", 0.1)
        window, thread, out = self.show()
        thread.join(5)
        self.assertIn("didn't open", str(out["error"]))
        self.assertEqual(window.closed, 1)
        self.patch(plugin, "DIALOG_TIMEOUT", 0.1)
        window, thread, out = self.show()
        window.on_message({"ready": True})
        thread.join(5)
        self.assertIn("timed out", str(out["error"]))


class AskPrint(PluginCase):
    def test_unavailable_rinkhals_options_do_not_overwrite_saved_lan_choices(self):
        svc = FakeSvc()
        svc.print_snapshot.return_value = ({**DATA, "transport": "rinkhals"}, {})
        self.patch(plugin, "service", lambda publish=None: svc)
        plugin.get_store().update({"remember_print_options": True})
        self.patch(plugin, "_show_print_dialog", lambda page, host, cancel, data, build:
                   ({"remember": False, "trays": {}, "options": {}}, data))
        plate = printsetup.plate_summary(os.path.join(self.storage, "missing.3mf"))
        setup = plugin.ask_print("cube", 1, plate, "10.0.0.2", [], [], {}, None)
        setup["remember"]()
        self.assertTrue(plugin.get_store().effective()["remember_print_options"])
        self.assertIsNone(setup["remember_args"])

    def test_the_printer_changed_while_open(self):
        svc = FakeSvc()
        svc.print_snapshot.return_value = (DATA, {})
        self.patch(plugin, "service", lambda publish=None: svc)
        plugin.get_store().update({"printers": PRINTERS, "active_printer": "a"})
        self.patch(plugin, "_show_print_dialog", lambda page, host, cancel, data, build: ({"printer": "b"}, data))
        plate = printsetup.plate_summary(os.path.join(self.storage, "missing.3mf"))
        with self.assertRaises(kobra.KobraError) as caught:
            plugin.ask_print("cube", 1, plate, "10.0.0.2", [], [], {}, None)
        self.assertIn("the printer changed", str(caught.exception))


    def test_the_page_gets_the_kobra_x_change_estimate_only_when_the_gcode_has_one(self):
        svc = FakeSvc()
        svc.print_snapshot.return_value = (DATA, {})
        self.patch(plugin, "service", lambda publish=None: svc)
        pages = []
        self.patch(plugin, "_show_print_dialog", lambda page, host, cancel, data, build:
                   (pages.append(page) or {"cancelled": True}, data))
        sample = os.path.join(ROOT, "tests", "fixtures", "issue239_orca.gcode")
        for path in (sample, os.path.join(ROOT, "tests", "fixtures", "gcode", "good.gcode")):
            with self.assertRaises(printsetup.Cancelled):
                plugin.ask_print("cube", 1, printsetup.gcode_summary(path), "10.0.0.2", [], [], {}, None)
        self.assertEqual(pages[0]["job"]["kobra_x"]["changes"], 2)
        self.assertEqual(pages[0]["job"]["kobra_x"]["fixed_s"], 38)
        self.assertNotIn("kobra_x", pages[1]["job"])


class RememberChoice(PluginCase):
    def test_off_keeps_no_memory(self):
        plugin.get_store().update({"remember_print_options": False})
        plugin.remember_choice("10.0.0.2", None, {"timelapse": True})
        self.assertEqual(plugin.get_store().effective()["print_memory"], {})
        plugin.remember_choice("10.0.0.2", True, {"timelapse": True})
        self.assertEqual(plugin.get_store().effective()["print_memory"], {"10.0.0.2": {"timelapse": True}})
        plugin.remember_choice("10.0.0.3", False, {"timelapse": True})
        self.assertFalse(plugin.get_store().effective()["remember_print_options"])
        self.assertNotIn("10.0.0.3", plugin.get_store().effective()["print_memory"])


class UsePrinter(PluginCase):
    def setUp(self):
        super().setUp()
        self.svc = FakeSvc()
        self.patch(plugin, "service", lambda publish=None: self.svc)
        self.patch(plugin, "UI_WAIT", 0.05)
        self.moved = []
        self.patch(plugin, "follow_selection", lambda: self.moved.append(1))
        self.patch(plugin, "grant_on_ui_thread", lambda svc, host, user=False: None)
        plugin.get_store().update({"printers": PRINTERS})

    def test_unknown_printer(self):
        self.assertFalse(plugin.use_printer("zz"))
        self.assertEqual(plugin.get_store().effective()["active_printer"], "")
        self.svc.publish.assert_not_called()

    def test_on_the_ui_thread(self):
        plugin._queue_on_main = lambda task: task()
        self.bundle()
        self.assertTrue(plugin.use_printer("b"))
        self.assertEqual(plugin.get_store().effective()["active_printer"], "b")
        self.assertEqual(self.svc.set_target.call_args[0][0].host, "10.0.0.3")
        self.assertEqual(self.moved, [1])
        self.svc.publish.assert_called_once_with({"type": "selection_changed"})

    def test_without_a_ui_thread_the_tab_follows_now(self):
        plugin._last_hints = ("10.0.0.9", "Kobra", "")
        self.assertTrue(plugin.use_printer("a"))
        target = self.svc.set_target.call_args[0][0]
        self.assertEqual((target.host, target.preset_host), ("10.0.0.2", "10.0.0.9"))
        self.assertEqual(self.moved, [])

    def test_a_busy_ui_thread_moves_the_agents_later(self):
        queued = []
        plugin._queue_on_main = queued.append
        self.assertTrue(plugin.use_printer("a"))
        self.assertEqual(len(queued), 2)   # the read (given up) and the agents' move
        queued[1]()
        self.assertEqual(self.moved, [1])

    def test_queue_on_main_failing_after_the_wait(self):
        calls = []

        def queue(task):
            calls.append(task)
            if len(calls) > 1:
                raise RuntimeError("closing")
        plugin._queue_on_main = queue
        self.assertTrue(plugin.use_printer("a"))
        self.assertTrue(self.logged("queue_on_main failed"))
        self.svc.publish.assert_called_once_with({"type": "selection_changed"})


class NoServiceOutlivesItsTest(unittest.TestCase):
    """register_capabilities starts a real Service (the guide's actions take service()); PluginCase closes it, so no
    tracker thread writes in a test's storage folder after that test (it showed as test_plugin.Guarded denials)."""

    def test_the_service_a_registration_started_is_closed_with_its_test(self):
        before = {t for t in threading.enumerate() if t.name == "kobracontrol-tracker"}
        result = unittest.TestResult()
        Register("test_bridge_and_cloud_add_their_hosts").run(result)
        self.assertEqual(result.errors + result.failures, [])
        self.assertEqual({t for t in threading.enumerate() if t.name == "kobracontrol-tracker" and t.is_alive()} - before, set())
