#!/usr/bin/env python3
"""app_paths.py -- frozen-aware resource and user-data locations.

Two lookups the whole app funnels through so a PyInstaller build behaves:

  resource_path(*parts)  read-only BUNDLED assets (the taskbar icon in Logo/,
                         the printhead STL, gui_defaults.json). Frozen they live
                         under ``sys._MEIPASS`` (the one-folder extraction root);
                         from source they sit in the repo root.

  user_data_dir()        user-WRITABLE data: the named-preset stores, the scratch
                         "outputs" session folder, per-user prefs. Frozen the
                         bundle dir is read-only (it can land in Program Files, and
                         a one-file build's _MEIPASS is a throwaway temp), so this
                         is ``%LOCALAPPDATA%\\MEWracle``. From source it is the repo
                         dir -- so a normal (unfrozen) run writes EXACTLY where it
                         always did; every user-data path stays byte-identical.

Deliberately free of tkinter/vtk/numpy: gui_viewer_shell imports
it inside VTK subprocesses, so it must cost nothing and drag nothing in.
"""

import os
import sys

# The program's folders. Their modules import one another by bare name
# (`import gcode_to_fibers`, whichever folder it is in), so importing this module
# puts the repo root and every folder on sys.path: see add_program_folders.
PROGRAM_FOLDERS = ("engine", "physics", "machine", "viewers",
                   "analysis", "gui", "tools")

# The repo root when run from source: this file sits in its engine/ folder. A
# one-folder bundle (PyInstaller sets a module's __file__ under sys._MEIPASS) or
# a flattened copy (MEWracle Lite's container image) holds every module in ONE
# directory, which is then the root. resource_path prefers sys._MEIPASS
# explicitly so it is correct for a one-file build too.
_HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SRC_DIR = os.path.dirname(_HERE) if os.path.basename(_HERE) == "engine" else _HERE


def resource_path(*parts):
    """Absolute path to a bundled, read-only asset (icon, printhead STL, ...).

    Frozen: rooted at ``sys._MEIPASS``. From source: the repo root, one
    folder up -- identical to the old ``os.path.join(HERE, *parts)`` the call sites
    used, so nothing changes when run normally. With no parts, returns the base."""
    base = getattr(sys, "_MEIPASS", None) or _SRC_DIR
    return os.path.join(base, *parts) if parts else base


def beside_app(*parts):
    """Absolute path to an optional download the user puts NEXT TO the app.

    Frozen: the folder holding MEWracle.exe -- NOT ``sys._MEIPASS``, which a
    one-folder build puts in ``_internal`` and a one-file build in a temp dir.
    From source: the repo dir, where a git clone already has the file. This is
    how `machine_models/` (kept out of the zip) is found after a download."""
    if getattr(sys, "frozen", False):
        base = os.path.dirname(os.path.abspath(sys.executable))
    else:
        base = _SRC_DIR
    return os.path.join(base, *parts) if parts else base


#: An agent's hidden MEWracle (agent/mewracle_hidden.py) sets this to a
#: folder of its own, so its scratch outputs, prefs, Print History and
#: presets never mix with the researcher's or with another agent's: what it
#: saves or applies stays in that folder.
USER_DATA_ENV = "MEWRACLE_USER_DATA"


def user_data_dir():
    """Directory for user-writable app data (presets, scratch outputs, prefs).

    Frozen: ``%LOCALAPPDATA%\\MEWracle`` (created on first use), because the
    bundle/extraction dir is read-only. From source: the repo root, one
    folder up -- so PRESETS_DIR / OUTPUTS_DIR / gui_prefs.json land exactly where they
    always have and a normal run is byte-identical. `USER_DATA_ENV`, when
    set, names another folder (an agent's hidden MEWracle)."""
    override = os.environ.get(USER_DATA_ENV)
    if override:
        try:
            os.makedirs(override, exist_ok=True)
        except OSError:
            pass
        return override
    return default_user_data_dir()


def default_user_data_dir():
    """`user_data_dir` as it is with no override: the researcher's own."""
    if getattr(sys, "frozen", False):
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        path = os.path.join(base, "MEWracle")
        try:
            os.makedirs(path, exist_ok=True)
        except OSError:
            pass
        return path
    return _SRC_DIR


#: From source, the folder in the checkout that holds the researcher's own
#: presets. Ignored by git (.gitignore), so `git pull` never touches it.
SOURCE_USER_PRESETS = "my_presets"


def shipped_presets_dir():
    """The presets that come WITH the program: read-only, replaced by every
    update. Frozen: the bundle's `presets/`. From source: the tracked
    `presets/` folder of the checkout. Nothing the app saves goes here."""
    return resource_path("presets")


def user_presets_dir():
    """The researcher's OWN presets, their edits of shipped ones and the
    default pointers they set (`preset_store` reads both folders, theirs
    winning by name).

    Frozen: ``%LOCALAPPDATA%\\MEWracle\\presets``, where they always were.
    From source: ``<checkout>/my_presets``, beside the tracked ``presets/``
    and ignored by git, so a pull can neither refuse over them nor replace
    them, and each checkout (a worktree, a test run) keeps its own.

    With `USER_DATA_ENV` set (an agent's hidden MEWracle): ``presets`` in
    that folder, a copy of the researcher's own made when it starts, so a
    preset it saves or a Calibrate Apply it runs never reaches theirs."""
    override = os.environ.get(USER_DATA_ENV)
    if override:
        return os.path.join(override, "presets")
    return default_user_presets_dir()


def default_user_presets_dir():
    """`user_presets_dir` as it is with no override: the researcher's own."""
    if getattr(sys, "frozen", False):
        return os.path.join(default_user_data_dir(), "presets")
    return os.path.join(_SRC_DIR, SOURCE_USER_PRESETS)


def add_program_folders():
    """Put the repo root and every PROGRAM_FOLDERS folder on sys.path.

    Runs once, on this module's first import, so a source run can import any
    module from any folder. An entry point outside engine/ reaches it with
    ``sys.path.insert(0, <root>/engine)`` and ``import app_paths``. A folder
    already on the path keeps its place; the rest go in after sys.path[0], the
    running script's own folder. Frozen, every module is in the bundle and this
    does nothing; in a flattened copy the folders do not exist and are skipped."""
    if getattr(sys, "frozen", False):
        return
    have = {os.path.normcase(os.path.abspath(p)) for p in sys.path if p}
    new = []
    for p in [_SRC_DIR] + [os.path.join(_SRC_DIR, f) for f in PROGRAM_FOLDERS]:
        if os.path.isdir(p) and os.path.normcase(p) not in have:
            new.append(p)
    sys.path[1:1] = new


add_program_folders()


# --------------------------------------------------------------------------- #
# VTK's warnings: to stderr, never a window of their own
# --------------------------------------------------------------------------- #
#: the VTK module that holds its output window; every VTK import loads it first
_VTK_CORE = "vtkmodules.vtkCommonCore"


def _quiet_vtk(core):
    """Never VTK's Win32 output window. That window opens on top of the
    user's work whenever any thread draws something VTK warns about
    (loading a preset in the G-code window: "Bad normal" from the tube
    filter), and nothing in the app asked for it.

    VTK's output window becomes a file window writing to the null device.
    The warnings still reach stderr (the GUI's log, a worker's output):
    VTK's own logger prints each one there, whatever the output window.
    Setting the Win32 window's display mode to "always stderr" is NOT
    enough: VTK 9.6.2 still opens the window in that mode, and writes to
    stderr besides (checked on a private desktop, 2026-11-30)."""
    try:
        if core.vtkOutputWindow.GetInstance().GetClassName() \
                == "vtkFileOutputWindow":
            return
        quiet = core.vtkFileOutputWindow()
        quiet.SetFileName(os.devnull)
        quiet.SetAppend(1)
        core.vtkOutputWindow.SetInstance(quiet)
    except Exception:  # noqa: BLE001 -- never let this stop an import
        pass


class _QuietVtkLoader:
    """A real loader, then `after(module)`."""

    def __init__(self, real, after):
        self._real, self._after = real, after

    def create_module(self, spec):
        return self._real.create_module(spec)

    def exec_module(self, module):
        self._real.exec_module(module)
        self._after(module)

    def __getattr__(self, name):
        return getattr(self._real, name)


class _QuietVtkFinder:
    """On sys.meta_path: when a process first imports VTK (whichever module,
    thread or worker does it), its output window is set before anything can
    warn. Imports nothing itself, so a process that never draws pays
    nothing; this module stays free of vtk."""

    def find_spec(self, name, path=None, target=None):
        if name == _VTK_CORE:
            after = _quiet_vtk
        elif name == "vtkmodules":
            # the package puts VTK's own finder first (vtkmodules/__init__,
            # VTK 9.6): this one goes back in front, for the core module
            after = self._first_again
        else:
            return None
        for finder in sys.meta_path:
            if finder is self or not hasattr(finder, "find_spec"):
                continue
            spec = finder.find_spec(name, path, target)
            if spec is not None and spec.loader is not None:
                spec.loader = _QuietVtkLoader(spec.loader, after)
                return spec
        return None

    def _first_again(self, _module):
        try:
            sys.meta_path.remove(self)
        except ValueError:
            pass
        sys.meta_path.insert(0, self)


def quiet_vtk_output():
    """Every process that imports this module: VTK's warnings go to stderr
    (`_quiet_vtk`), now if VTK is loaded, else as it loads."""
    if _VTK_CORE in sys.modules:
        _quiet_vtk(sys.modules[_VTK_CORE])
        return
    if not any(isinstance(f, _QuietVtkFinder) for f in sys.meta_path):
        sys.meta_path.insert(0, _QuietVtkFinder())


quiet_vtk_output()
