"""The built wheel: expected files, valid RECORD, metadata, no dynamic code execution, and that it imports and
registers its capabilities under a fake `orca`."""

import ast
import base64
import hashlib
import re
import sys
import tempfile
import tomllib
import unittest
from unittest import mock
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "tests")]
import build  # noqa: E402
import fake_orca  # noqa: E402

PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]
DIST_INFO = "kobracontrol-%s.dist-info/" % PROJECT["version"]
EXPECTED = {"kobracontrol/%s.py" % n for n in ("__init__", "_assets") + build.MODULES} | {
    "kobracontrol/anycubic_slicer.pem", "kobracontrol/anycubic_slicer_key.pem", "kobracontrol/app.html", "kobracontrol/agora-rtc.min.js"} | {
    DIST_INFO + n for n in ("METADATA", "WHEEL", "RECORD", "top_level.txt", "licenses/LICENSE", "licenses/AriaHidden.txt",
                            "licenses/Clsx.txt", "licenses/FloatingUI.txt", "licenses/Lucide.txt", "licenses/Manrope.txt",
                            "licenses/Ohash.txt", "licenses/RekaUI.txt", "licenses/TailwindCSS.txt", "licenses/TailwindMerge.txt",
                            "licenses/TanStackVirtual.txt", "licenses/Vue.txt",
                            "licenses/VueUse.txt", "licenses/NOTICE.md")}   # the twelve notices of ui-foundation 6 (Tailwind CSS 4, Reka UI and what it bundles), no PrimeVue or PrimeUIX, and NOTICE.md
# (?<![.\w]): a JS method call such as RegExp .exec( in the embedded page is not Python exec().
FORBIDDEN = re.compile(r"(?<![.\w])exec\(|(?<![.\w])eval\(|__import__|importlib")
DYNAMIC_BUILTINS = {"exec", "eval", "compile", "__import__"}
PY_MAX = 150_000   # bytes per Python file in the wheel (Orca Cloud review)


class WheelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.path = build.build(out_dir=Path(tempfile.mkdtemp()))
        cls.zip = zipfile.ZipFile(cls.path)
        cls.addClassCleanup(cls.zip.close)

    def read(self, name):
        return self.zip.read(name).decode("utf-8")

    def test_vendored_docstrings_are_stripped_and_lines_kept(self):
        src = 'def f(a):\n    """one\n    two"""\n    return a\n\ndef g():\n    """§ é"""\n    return 2\n'
        out = build.strip_docstrings(src)
        self.assertEqual(len(out.splitlines()), len(src.splitlines()))
        self.assertNotIn("one", out)
        ns = {}
        exec(out, ns)
        self.assertEqual((ns["f"](3), ns["g"]()), (3, 2))
        for name in build.MODULES:
            text = (build.SRC / (name + ".py")).read_text("utf-8")
            stripped = build.strip_docstrings(text)
            self.assertEqual(len(stripped.splitlines()), len(text.splitlines()), name)
            compile(stripped, name, "exec")

    def test_every_source_module_is_packed(self):
        sources = {p.stem for p in (ROOT / "src" / "kobracontrol").glob("*.py")} - {"plugin"}
        self.assertEqual(sources, set(build.MODULES))

    def test_exact_file_list(self):
        self.assertEqual(set(self.zip.namelist()), EXPECTED)
        self.assertEqual(len(self.zip.namelist()), len(EXPECTED))

    def test_notice_travels_with_the_wheel(self):
        notice = self.zip.read(DIST_INFO + "licenses/NOTICE.md")
        self.assertEqual(notice, (ROOT / "NOTICE.md").read_bytes())
        self.assertIn(b"MIT License", notice)

    def test_record_hashes_and_sizes(self):
        rows = {}
        for line in self.read(DIST_INFO + "RECORD").splitlines():
            name, digest, size = line.rsplit(",", 2)
            rows[name] = (digest, size)
        self.assertEqual(set(rows), EXPECTED)
        self.assertEqual(rows[DIST_INFO + "RECORD"], ("", ""))
        for name in EXPECTED - {DIST_INFO + "RECORD"}:
            data = self.zip.read(name)
            digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
            self.assertEqual(rows[name], ("sha256=" + digest, str(len(data))), name)

    def test_comments_left_out_strings_and_lines_kept(self):
        src = 'a = "# not a comment"  # gone\n# gone too\nb = """\n# inside a string\n"""\n'
        out = build.strip_comments(src)
        self.assertEqual(out, 'a = "# not a comment"\n\nb = """\n# inside a string\n"""\n')
        self.assertEqual(out.count("\n"), src.count("\n"))

    def test_metadata_and_wheel_files(self):
        meta = dict(line.split(": ", 1) for line in self.read(DIST_INFO + "METADATA").splitlines() if ": " in line)
        self.assertEqual(meta["Name"], "kobracontrol")
        self.assertEqual(meta["Version"], PROJECT["version"])
        self.assertEqual(meta["License"], PROJECT["license"])
        self.assertNotIn("Requires-Dist", self.read(DIST_INFO + "METADATA"))
        wheel = self.read(DIST_INFO + "WHEEL")
        for line in ("Wheel-Version: 1.0", "Root-Is-Purelib: true", "Tag: py3-none-any"):
            self.assertIn(line, wheel.splitlines())
        self.assertEqual(self.read(DIST_INFO + "top_level.txt").strip(), "kobracontrol")

    def test_version_matches_pyproject(self):
        self.assertIn("VERSION = %r" % PROJECT["version"], self.read("kobracontrol/__init__.py"))

    def test_imports_are_package_relative(self):
        names = "|".join(build.MODULES)
        for name in (n for n in EXPECTED if n.endswith(".py") and not n.endswith("_assets.py")):
            text = self.read(name)
            self.assertIsNone(re.search(r"(?m)^\s*(import (%s)\b|from (%s) import)" % (names, names), text), name)

    def test_no_dynamic_execution(self):
        for name in (n for n in EXPECTED if n.endswith(".py")):
            text = self.read(name)
            self.assertIsNone(FORBIDDEN.search(text), name)
            for node in ast.walk(ast.parse(text)):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                    self.assertNotIn(node.func.id, DYNAMIC_BUILTINS, name)

    def test_loads_and_registers_under_fake_orca(self):
        orca = fake_orca.install_orca()
        orca.registered.clear()
        ns = fake_orca.load_wheel(self.path)
        ns["KobraControl"]().register_capabilities()
        self.assertEqual([c.__name__ for c in orca.registered],
                         ["KobraAgent", "KobraControlPage", "KobraPrintSetup", "CheckConnection", "SyncSlotsToProject",
                      "FindCertificate", "SetUpKobraControl"])
        self.assertEqual(ns["KobraAgent"]().get_agent_info().id, "kobracontrol")
        page = ns["KobraControlPage"]().get_ui()
        self.assertNotIn("__BOOT__", page)
        self.assertNotIn("__ICONS__", page)

    def test_no_preset_read_until_loaded(self):
        """OrcaSlicer 2.5.1 crashed (SIGSEGV in PresetBundle::full_fff_config, plugin load thread, under
        PythonPluginBridge::finalize_plugin_capture) when the plugin read the preset bundle while the UI thread was
        still loading presets. Nothing preset-related may run at import, class definition, capability construction,
        register_capabilities or on_load."""
        orca = fake_orca.install_orca()
        touched = []

        def guard(name):
            def call(*a, **k):
                touched.append(name)
                raise AssertionError("orca.host.%s read during plugin load" % name)
            return call
        orca.host.preset_bundle = guard("preset_bundle")
        orca.host.preset = type("Guard", (), {"__getattr__": lambda self, n: guard("preset." + n)()})()
        orca.registered.clear()
        ns = fake_orca.load_wheel(self.path)   # import and class definitions
        ns["KobraControl"]().register_capabilities()
        for cls in list(orca.registered):
            cap = cls()
            if hasattr(cap, "on_load"):
                cap.on_load()
        self.assertEqual(touched, [])

    def test_installed_wheel_uses_its_bundled_certificate_without_writing(self):
        """A fresh install (OrcaSlicer unpacks the wheel into its plugin folder): the bundled pair is found next to the
        modules and loads, so no first-run certificate card and no Find certificate are needed, and nothing is
        written, chmod-ed or read outside the package for it."""
        import importlib
        import os
        from unittest import mock
        folder = tempfile.mkdtemp()
        self.zip.extractall(folder)
        fake_orca.install_orca()
        for name in [n for n in sys.modules if n == "kobracontrol" or n.startswith("kobracontrol.")]:
            del sys.modules[name]
        sys.path.insert(0, folder)
        self.addCleanup(sys.path.remove, folder)
        importlib.invalidate_caches()
        pkg = importlib.import_module("kobracontrol")
        certs, connection = pkg.certs, pkg.connection
        self.assertEqual(os.path.dirname(certs.bundled()[0]), os.path.join(folder, "kobracontrol"))
        storage = tempfile.mkdtemp()
        opened = []
        real_open = open

        def reads_only(file, mode="r", *a, **kw):
            opened.append((str(file), mode))
            return real_open(file, mode, *a, **kw)
        with mock.patch.object(os, "chmod", side_effect=AssertionError("chmod")), \
                mock.patch.object(os, "open", side_effect=AssertionError("os.open")), \
                mock.patch("builtins.open", reads_only):
            ctx = connection.tls_from(os.path.join(storage, "tls"))()   # nothing saved: the bundled pair
        self.assertEqual(ctx.__class__.__name__, "SSLContext")
        self.assertTrue(all("w" not in m and "a" not in m for _, m in opened), opened)
        self.assertFalse(os.path.exists(os.path.join(storage, "tls")))

    def test_reproducible(self):
        again = build.build(out_dir=Path(tempfile.mkdtemp()))
        self.assertEqual(again.read_bytes(), self.path.read_bytes())

    def test_no_python_file_over_the_review_limit(self):
        """KBR-037: Orca Cloud review takes Python files of at most 150 kB; the next split of plugin.py is planned
        here, not forced by a refused upload. The page and the vendored player are not Python."""
        big = {i.filename: i.file_size for i in self.zip.infolist()
               if i.filename.endswith(".py") and i.file_size > PY_MAX}
        self.assertEqual(big, {})

    def test_sha256sums(self):
        line = (self.path.parent / "SHA256SUMS").read_text("utf-8").strip()
        self.assertEqual(line, "%s  kobracontrol_any.whl" % hashlib.sha256(self.path.read_bytes()).hexdigest())


class BuildErrorTests(unittest.TestCase):
    """KBR-032: a build that can't run raises an ordinary exception, so a test run without ui/node_modules reports
    one failure and goes on, instead of stopping at SystemExit with no summary."""

    def test_missing_licences_raise_build_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "LICENSE").write_text("x", "utf-8")
            with mock.patch.object(build, "ROOT", Path(tmp)):
                with self.assertRaises(build.BuildError):
                    build.dist_info(PROJECT, {})
        self.assertTrue(issubclass(build.BuildError, Exception))


if __name__ == "__main__":
    unittest.main()
