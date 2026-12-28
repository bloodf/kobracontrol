"""Build the OrcaSlicer plugin as a pure-Python wheel: dist/kobracontrol_any.whl.

Layout inside the wheel: kobracontrol/__init__.py (plugin.py), one module per helper, _assets.py (the PNG tab
icon as a constant) and app.html (the compiled page as a plain file, read with pkgutil.get_data). The sources keep plain imports (`import kobra`) so
they run and test in place; the build rewrites them to package-relative form in the wheel copies.
Nothing is executed or compiled at load time; the wheel is plain importable source. Zip timestamps
are fixed so equal sources give equal bytes.
"""

import ast
import argparse
import base64
import hashlib
import io
import re
import tokenize
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "kobracontrol"
MODULES = ("filmatch", "projectsync", "pagehost", "mesh", "wizard", "lang_pt_br", "lang_es", "lang_de", "lang_zh_cn", "lang_pl", "lang_ru", "i18n", "filelock", "profiles", "aes", "mqtt", "certs", "kobra", "cloudlink", "locate", "guide", "modelid", "ace", "bambu", "fmp4", "camera", "spoolman", "copies", "requirements", "printsetup", "settings", "carryover", "spooler_bridge", "peers", "usage", "files", "holder", "stockview", "rinkhals", "connection", "gcode_check", "bridge", "webaccess", "jobs", "locating", "cloud", "cloud_camera", "checkup", "diagnostics", "gconsole", "service", "fleet")  # dependency order


class BuildError(Exception):
    """The wheel can't be built. An ordinary exception: a test that builds fails and the test run goes on (a
    SystemExit stopped unittest with no summary); only main() exits."""


# WebView2 (OrcaSlicer on Windows) takes at most 2 MiB of base64 = 1,572,864 bytes of page; keep 10% for the boot data
PAGE_MAX = int(1_572_864 * 0.9)


def page_html(name):
    """ui/<name> as shipped: the compiled page draws its icons from the shared foundation (no icon map to inject)."""
    return (SRC / "ui" / name).read_text("utf-8")


def relative_imports(source):
    """`import X` -> `from . import X`, `from X import` -> `from .X import` for our modules."""
    names = "|".join(MODULES)
    source = re.sub(r"^(\s*)import (%s)(?: as (\w+))?\s*$" % names,
                    lambda m: "%sfrom . import %s%s" % (m[1], m[2], " as " + m[3] if m[3] else ""), source, flags=re.M)
    return re.sub(r"^(\s*)from (%s) import " % names, r"\1from .\2 import ", source, flags=re.M)


def strip_comments(source):
    """source without its comments (tokenize's COMMENT tokens, never text inside a string), every line kept where it
    was so a traceback's line numbers still match the repository. About 10 kB less wheel."""
    cuts = {}
    for tok in tokenize.generate_tokens(io.StringIO(source).readline):
        if tok.type == tokenize.COMMENT:
            cuts[tok.start[0]] = tok.start[1]
    lines = source.splitlines(keepends=True)
    for row, col in cuts.items():
        line = lines[row - 1]
        end = line[len(line.rstrip("\r\n")):]
        lines[row - 1] = line[:col].rstrip() + end
    return "".join(lines)


def strip_docstrings(source):
    """source without its docstrings (module, class and function), every line kept where it was: a docstring becomes
    a bare string of the same number of lines, so a traceback's line numbers still match the repository."""
    tree = ast.parse(source)
    lines = re.split(r"(?<=\n)", source)   # ast counts "\n" lines only (splitlines would also split on \x0c, \u2028, ...)
    spans = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                spans.append(first)
    for doc in sorted(spans, key=lambda n: n.lineno, reverse=True):
        start, end = doc.lineno - 1, doc.end_lineno - 1   # ast's column offsets count UTF-8 bytes
        head = lines[start].encode("utf-8")[:doc.col_offset].decode("utf-8")
        tail = lines[end].encode("utf-8")[doc.end_col_offset:].decode("utf-8")
        keep = "\n" * (end - start)
        lines[start:end + 1] = [head + '""' + keep + tail if end > start else head + '""' + tail]
    return "".join(lines)


def wheel_files(project):
    """{path inside the wheel: bytes}, without the dist-info."""
    version = project["version"]
    plugin = (SRC / "plugin.py").read_text("utf-8")
    if plugin.count('VERSION = "0.0.0-dev"') != 1:
        raise BuildError("plugin.py must contain exactly one VERSION placeholder")
    plugin = plugin.replace('VERSION = "0.0.0-dev"', "VERSION = %r" % version)
    sources = {"__init__": plugin, **{m: (SRC / (m + ".py")).read_text("utf-8") for m in MODULES}}
    page = page_html("app.html")
    size = len(page.encode("utf-8"))
    if size > PAGE_MAX:
        raise BuildError("app.html is %d bytes, over %d (90%% of WebView2's limit)" % (size, PAGE_MAX))
    assets = "ICON_PNG = %r\n" % (SRC / "ui" / "icon.png").read_bytes()   # tab icon, 40x40 from the brand tile
    sources["_assets"] = "# Generated by scripts/build.py from src/kobracontrol/ui.\n" + assets
    files = {}
    for name, text in sources.items():
        text = strip_comments(relative_imports(text)) if name != "_assets" else text
        # Docstrings are for the repository: the wheel carries none (no code reads __doc__), line numbers kept
        text = strip_docstrings(text) if name != "_assets" else text
        ast.parse(text, name + ".py")   # syntax check only
        files["kobracontrol/%s.py" % name] = text.encode("utf-8")
    files["kobracontrol/app.html"] = page.encode("utf-8")   # the compiled Vue page (ui/, npm run build), as a plain file
    # The Agora Web SDK (agora-rtc-sdk-ng, unmodified; ui/scripts/emit.mjs copies it): the page asks for it on its first
    # cloud camera start (cloud_camera.py), so it is not inlined in app.html
    files["kobracontrol/agora-rtc.min.js"] = (SRC / "ui" / "agora-rtc.min.js").read_bytes()
    # Anycubic's shared client certificate, bundled so the plugin needs no local extraction step
    for pem in ("anycubic_slicer.pem", "anycubic_slicer_key.pem"):
        src = SRC / pem
        if src.is_file():
            files["kobracontrol/" + pem] = src.read_bytes()
    return files


def dist_info(project, files):
    di = "%s-%s.dist-info/" % (project["name"], project["version"])
    meta = {
        di + "METADATA": "\n".join([
            "Metadata-Version: 2.1",
            "Name: " + project["name"],
            "Version: " + project["version"],
            "Summary: " + project["description"],
            "Author: " + project["authors"][0]["name"],
            "License: " + project["license"],
            "Requires-Python: " + project["requires-python"],
            "",
        ]),
        di + "WHEEL": "Wheel-Version: 1.0\nGenerator: kobracontrol scripts/build.py\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        di + "top_level.txt": "kobracontrol\n",
    }
    meta = {k: v.encode("utf-8") for k, v in meta.items()}
    # the Vue page bundles Vue, Reka UI, Tailwind CSS, tailwind-merge, clsx, Lucide icons (MIT, ISC) and the Manrope font (OFL) and what Reka UI bundles: ui-foundation 6's twelve notices travel with the wheel, next to our LICENSE
    meta[di + "licenses/LICENSE"] = (ROOT / "LICENSE").read_bytes()
    licences = sorted((ROOT / "ui" / "node_modules" / "@orca-plugins" / "ui-foundation" / "licenses").glob("*.txt"))
    if not licences:
        raise BuildError("no licence texts in ui/node_modules/@orca-plugins/ui-foundation/licenses: run npm ci in ui/ first")
    for lic in licences:
        meta[di + "licenses/" + lic.name] = lic.read_bytes()
    # NOTICE.md: the third-party credits, among them the MIT notices of the Anycubic Cloud sources and the Agora SDK
    meta[di + "licenses/NOTICE.md"] = (ROOT / "NOTICE.md").read_bytes()
    record = []
    for path, data in {**files, **meta}.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        record.append("%s,sha256=%s,%d" % (path, digest, len(data)))
    record.append(di + "RECORD,,")
    meta[di + "RECORD"] = ("\n".join(record) + "\n").encode("utf-8")
    return meta


def build(out_dir=ROOT / "dist", release_tag=None):
    project = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]
    if release_tag is not None and release_tag.lstrip("v") != project["version"]:
        raise BuildError("tag %s does not match version %s" % (release_tag, project["version"]))
    files = wheel_files(project)
    files.update(dist_info(project, files))
    out_dir.mkdir(parents=True, exist_ok=True)
    artifact = out_dir / "kobracontrol_any.whl"
    with zipfile.ZipFile(artifact, "w", zipfile.ZIP_DEFLATED) as z:
        for path, data in files.items():
            info = zipfile.ZipInfo(path, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, data, compresslevel=9)   # the smallest deflate: same bytes on every build
    digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
    (out_dir / "SHA256SUMS").write_text("%s  %s\n" % (digest, artifact.name), "utf-8")
    return artifact


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release-tag")
    try:
        print(build(release_tag=parser.parse_args().release_tag))
    except BuildError as e:
        raise SystemExit(str(e)) from None
