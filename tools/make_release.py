#!/usr/bin/env python3
"""make_release.py -- build the Windows release and check the finished zip.

    python tools/make_release.py

Run it in a clone of the public repository at the latest pushed main, with the
Python that has the app's packages and PyInstaller. MEWracle.spec holds the
version number and refuses any other source. The zip is left in dist/ only if
every check passes: nothing dropped, the version stamp is the pushed commit,
the presets are the repository's, no module from outside it, and the unpacked
app runs. Publishing is done by hand on GitHub."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "dist" / "MEWracle"
INSIDE = APP / "_internal"
#: modules that are not part of the public program
PRIVATE = {"gui_surface", "mew_cad", "gui_print", "gui_print_tracker",
           "gui_camera"}


def files(folder):
    return {p.relative_to(folder).as_posix(): p
            for p in Path(folder).rglob("*") if p.is_file()}


def check(ok, what):
    print(("ok    " if ok else "FAIL  ") + what, flush=True)
    if not ok:
        sys.exit("No release: " + what)


def modules(exe):
    from PyInstaller.archive.readers import CArchiveReader
    arc = CArchiveReader(str(exe))
    pyz = next(n for n in arc.toc if n.startswith("PYZ"))
    return set(arc.open_embedded_archive(pyz).toc)


def main():
    os.chdir(ROOT)
    if subprocess.run([sys.executable, "-m", "PyInstaller", "MEWracle.spec",
                       "--noconfirm", "--log-level", "ERROR"]).returncode:
        sys.exit("No release: the build stopped.")

    stamp = (INSIDE / "mewracle_build_version.txt").read_text("utf-8")
    version, commit = re.fullmatch(r"(\S+) \((\w+)\)", stamp).groups()
    pushed = subprocess.check_output(
        ["git", "ls-remote", "origin", "refs/heads/main"], text=True)
    check(pushed.startswith(commit), "version stamp %s is the pushed main" % stamp)
    ours = subprocess.check_output(
        ["git", "ls-files", "presets"], text=True).splitlines()
    shipped = files(INSIDE / "presets")
    check({"presets/" + n for n in shipped} == set(ours)
          and all((ROOT / "presets" / n).read_bytes() == p.read_bytes()
                  for n, p in shipped.items()),
          "the presets are the repository's (%d files)" % len(shipped))
    extra = PRIVATE & modules(APP / "MEWracle.exe")
    check(not extra, "no private module %s" % (sorted(extra) or ""))

    # not Compress-Archive: it drops _internal/base_library.zip
    part = ROOT / "dist" / "unchecked.zip"
    built = files(APP)
    with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as z:
        for name, p in built.items():
            z.write(p, "MEWracle/" + name)
    tmp = Path(tempfile.mkdtemp(prefix="mewracle_release_"))
    try:
        with zipfile.ZipFile(part) as z:
            z.extractall(tmp)
        got = files(tmp / "MEWracle")
        check(got.keys() == built.keys()
              and "_internal/base_library.zip" in got,
              "the zip holds every file (%d)" % len(got))
        exe, g = str(tmp / "MEWracle" / "MEWracle.exe"), tmp / "t.gcode"
        env = dict(os.environ, LOCALAPPDATA=str(tmp / "user"))
        (tmp / "user").mkdir()
        r = subprocess.run([exe, "worker:scaffold", "-o", str(g), "--width",
                            "5", "--height", "5", "--stepover", "0.5",
                            "--layers", "3", "--no-mesh"], env=env, timeout=120)
        check(r.returncode == 0 and g.exists(), "the unpacked app writes g-code")
        hello = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-11-25", "capabilities": {},
            "clientInfo": {"name": "release", "version": "0"}}}
        r = subprocess.run([exe, "mcp"], input=json.dumps(hello) + "\n",
                           capture_output=True, text=True, env=env, timeout=120)
        check('"mewracle"' in r.stdout, "the unpacked app answers an AI agent")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    out = ROOT / "dist" / ("MEWracle-v%s-win64.zip" % version)
    os.replace(part, out)
    print("\n%s\n%.0f MB, SHA-256 %s\nTag v%s on commit %s. Open the app once "
          "from the zip before publishing." % (
              out, out.stat().st_size / 1e6,
              hashlib.sha256(out.read_bytes()).hexdigest(), version, commit))


if __name__ == "__main__":
    main()
