# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for MEWracle: a one-folder Windows app.

Run `python tools/make_release.py`, which builds with this file, zips the
result and checks the zip. This file refuses to build anything but the latest
pushed commit of the public repository (`_require_public_source`).

  * The GUI runs its heavy work as separate processes. Frozen, the one exe is
    started again as `MEWracle.exe worker:xxx ...`, and
    mewracle_gui._maybe_dispatch_worker routes it. The workers are imported by
    name, so PyInstaller cannot see them: they are listed in `hiddenimports`.
  * VTK loads its rendering modules dynamically, and matplotlib its backends:
    both are collected whole.

CONSOLE: True shows worker tracebacks in a console, for debugging a build."""

import os
import subprocess
import sys

# The program's modules sit in folders and import one another by bare name;
# app_paths names the folders (and puts them on this process's path too).
sys.path.insert(0, os.path.join(SPECPATH, "engine"))
from app_paths import PROGRAM_FOLDERS  # noqa: E402

from PyInstaller.utils.hooks import collect_all, collect_submodules, collect_data_files

CONSOLE = False

SOURCE = "github.com/umpquajoseph/MEWracle"     # a fork: put its address here


def _require_public_source():
    """The commit this folder is at, or exit: a release holds only what the
    public repository holds."""
    def git(*args):
        return subprocess.check_output(("git", "-C", SPECPATH) + args,
                                       text=True).strip()
    try:
        url = git("remote", "get-url", "origin")
        head = git("rev-parse", "HEAD")
        pushed = git("ls-remote", "origin", "refs/heads/main").split("\t")[0]
        changed = git("status", "--porcelain", "--untracked-files=no")
        # files git does not hold, ignored ones too, where the build reads
        extra = [f for f in git("ls-files", "--others", "--", "*.py", "Logo",
                                "assets", "fonts", "presets", "LICENSE",
                                "NOTICE", "gui_defaults.json").splitlines()
                 if "__pycache__" not in f
                 and not f.startswith(("build/", "dist/", ".venv/"))]
    except (OSError, subprocess.CalledProcessError) as e:
        sys.exit("MEWracle.spec: cannot read this folder's git state: %s" % e)
    if not url.lower().removesuffix(".git").endswith(SOURCE.lower()):
        why = "this folder's origin is %s, not %s" % (url, SOURCE)
    elif head != pushed:
        why = "this folder is not at the latest pushed main"
    elif changed or extra:
        why = "these files differ from the commit:\n" + "\n".join(
            changed.splitlines() + extra)
    else:
        return head
    sys.exit("MEWracle.spec: no build: " + why)


HEAD = _require_public_source()

# --- VTK (collect whole: dynamic factory loading) --------------------------
vtk_datas, vtk_binaries, vtk_hidden = [], [], []
for pkg in ("vtkmodules", "vtk"):
    d, b, h = collect_all(pkg)
    vtk_datas += d
    vtk_binaries += b
    vtk_hidden += h

# --- matplotlib (whole, so Analyze plots render frozen) --------------------
mpl_datas, mpl_binaries, mpl_hidden = collect_all("matplotlib")

# --- numpy submodules ------------------------------------------------------
numpy_hidden = collect_submodules("numpy")

# --- the seven subprocess workers: reached only via string __import__ ------
# (mewracle_gui._WORKERS / gui_common._WORKER_PY). Static analysis misses them.
worker_hidden = [
    "gcode_to_fibers",     # worker:convert   -- g-code -> sagged-fibre STL
    "scaffold_gcode",      # worker:scaffold  -- parameters -> scaffold g-code
    "mew_export",          # worker:export    -- physics deposition export wrapper
    "stl_viewer",          # worker:viewer    -- STL viewer / --deviation mode
    "gcode_player",        # worker:player    -- VTK toolpath player / physics sim
    "bed_calibrator",      # worker:bedcal    -- manual bed-datum picker
    "micrograph_viewer",   # worker:micrograph-- micrograph-overlay viewer
]

hiddenimports = (
    vtk_hidden + mpl_hidden + numpy_hidden + worker_hidden + [
        "PIL._tkinter_finder",   # Pillow's ImageTk needs this frozen (embed blit)
    ]
    # agent/: the MCP server (`MEWracle.exe mcp`) and the hidden MEWracle it
    # starts (`MEWracle.exe agent:hidden`), reached like the workers through
    # mewracle_gui._WORKERS. Plain stdlib; the window's side of it
    # (gui_agent, gui_feed, gui_catalog, feed_log) comes in with the GUI.
    + ["mewracle_mcp", "mewracle_hidden"]
)

# --- bundled read-only assets (resolved via app_paths.resource_path) -------
datas = vtk_datas + mpl_datas + [
    ("Logo", "Logo"),                 # taskbar / window icon set
    # The MEWron 0.2 head (machine_model.PRINTHEAD_STL), named by the machine
    # preset AND the default when a profile gives none. Bundled at its repo
    # path, so resource_path finds it frozen; the rest of machine_models/ is
    # an optional download beside the exe.
    ("machine_models/MEWron_0.2/Printhead STL.stl", "machine_models/MEWron_0.2"),
    # the pictures inside the modern UI's hover tips (gui_tips.TIP_IMAGE_DIR),
    # rendered from the engine by assets/tips/make_tip_images.py
    ("assets/tips", "assets/tips"),
    # the Physics cards' pictures (gui_physics_diagrams.FIGURE_DIR), rendered
    # by assets/physics/make_physics_figures.py
    ("assets/physics", "assets/physics"),
    # the pictures of Home's examples and the splash
    ("assets/home", "assets/home"),
    # the bundled UI face (Liberation Sans, the whole unmodified upstream
    # release with its SIL OFL 1.1 text), registered at launch by
    # gui_fonts._load_private_fonts and
    # read by file by gui_viewer_shell.apply_font for the 3-D views' text
    ("fonts", "fonts"),
    # the AGPL travels with every copy
    ("LICENSE", "."),
    ("NOTICE", "."),
]

# A frozen app has no Git checkout. Carry the release version and the source
# revision so print headers and Print History can identify the build that
# produced a file. Bump VERSION with each published release.
VERSION = "1.2.1-beta"
build_version = "%s (%s)" % (VERSION, HEAD[:7])
os.makedirs("build", exist_ok=True)
build_version_path = os.path.join("build", "mewracle_build_version.txt")
with open(build_version_path, "w", encoding="utf-8") as fh:
    fh.write(build_version)
datas.append((build_version_path, "."))

# The SHIPPED named-preset stores + the pointer file naming each kind's
# default, all in presets/ (presets/<kind>/ and presets/defaults.json). The app
# reads them in place (app_paths.shipped_presets_dir) and writes a researcher's
# own to %LOCALAPPDATA%\MEWracle\presets, so a newer zip brings its presets to
# an existing install. Without them a frozen run has no scaffold recipe,
# printer model or rig profile.
datas.append(("presets", "presets"))

binaries = vtk_binaries + mpl_binaries


a = Analysis(
    ["mewracle_gui.py"],
    pathex=[os.path.join(SPECPATH, f) for f in PROGRAM_FOLDERS + ("agent",)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "tkinter.test", "test"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="MEWracle",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=CONSOLE,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="Logo/mewracle_scaffold_icon_v4.ico",
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="MEWracle",
)
