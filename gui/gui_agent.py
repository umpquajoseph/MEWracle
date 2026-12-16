#!/usr/bin/env python3
"""gui_agent.py -- MODERN-UI ONLY: MEWracle's side of its MCP.

Agents drive MEWracle through its MCP server (`agent/mewracle_mcp.py`), a
separate process that reaches the running app over `engine/agent_link.py`.
This is what its calls run, here, in the app. One vocabulary, MEWracle's
catalog (`gui_catalog`), names everything an agent reads, changes and runs,
and the activity feed (`gui_feed`) reports a person's work in the same
names, so a reported step and an agent's call are the same thing:

  * a SETTING is named by its persist-map key (`gce.s1.stepover`), the key
    a preset and Print History hold, and labelled from the catalog
    ("Fiber spacing, scaffold 1", unit, "Page › Card");
  * a COMMAND is `generate`, or `press` with a control's on-screen label (a
    button's words, a ribbon tool's caption, a native menu entry by its
    path "New scaffold > Beside the last one"), or `undo` / `redo`, or one
    of the named commands of `gui_agent_cmds` (loads, saves, the G-code
    window's edits);
  * a VIEW is a page by its id (`gcode`, `view`, `machine`...);
  * a RESULT is the output files with their hashes, the status line, the
    warnings on screen, and the app's own physics check (each scaffold's
    speed against its CTS);
  * a FEATURE is a Ctrl+F finder entry (`gui_finder`).

THE ACTIONS, each run on Tk's thread (with `ping` and a hidden app's
`quit`):

  state      read the state: the view, the status line, the warnings on
             screen, the last outputs, and settings by name, label search
             or page.
  set        change settings. A setting the user would type into the G-code
             window's Parameters table goes in THROUGH that table, cell by
             cell, as typed, and Done (`_gcp_commit`, `_gce_params_close`):
             the same check, unit conversion and regenerate a person's edit
             gets. Any other setting is written into its Tk variable and its
             control is told the way a person's edit tells it (a check box
             or radio button is invoked, a list fires
             <<ComboboxSelected>>, a field gets <FocusOut>). The reply says
             each from -> to, and which settings the app worked out from
             them (followers, as the feed marks them).
  command    run a command; `generate` waits until the worker exits and
             returns the result. A press, Undo or Redo shows its control's
             page first and waits for the G-code window to finish
             regenerating before it acts and again before it replies
             (`_agent_settle`), as a person waits for the picture.
  capture    a picture of a view, from the app's own renderer
             (`gui_capture`): a 3-D picture read back from VTK, the embedded
             viewer's own frame, or the window painting itself.
  features   the finder's index, searched as Ctrl+F searches it, plus the
             commands and the views.
  highlight  point at a control by name: the finder's reveal and its yellow
             mark (`reveal_control`), as the guided tour and Ctrl+F do; an
             exact name first, then a button the finder does not list
             (Generate), then the finder's closest.

and, for an agent that changed MEWracle's own code:

  restart    close and start again on the code now on disk. The G-code
             window's work and unkept Physics values go to
             `autosave/agent_restart.json` (the window's autosave form) and
             come back through its Restore without the question. Hidden: the
             server starts the new one. A window starts its successor as it
             was started (`_relaunch_argv`, or `agent_start(relaunch=)`),
             then closes. Refused while a generate runs; the outputs, the
             undo history and a running activity feed do not carry over.
  feed       the activity feed (`gui_feed`): the events after `since`,
             waiting up to `wait_s` for one. The first call starts the
             feed; `stop` ends it.

The legacy Scaffold designer is not driven: its settings (`s.`, `s2.`...)
and controls are left out of searches, change reports and the feature
list unless asked for by name, `where` or `all`.

TWO WAYS TO RUN. `agent_start("window")` from `mewracle_gui.main`: the
user's own window, registered in `agent_link.link_dir()` so a server finds
it; its dialogs show as always (the user answers them). `agent_start(
"hidden")` from `agent/mewracle_hidden.py`: an app with no window on
screen, for agents working alone. There every native dialog is answered
without showing (its default button, or Cancel for a file dialog) and the
agent is told what it said, and every new top-level window is kept off the
desktop, transparent, disabled, with no taskbar button (`hide_toplevels`).
Tk itself activates the first window an app maps, which takes the user's
focus whenever the process inherited the right to; the hidden app makes
Tk unable to (`tk_never_activates`, before its first window).

Nothing here runs unless `agent_start` is called: a rig building
`ModernApp(root)` (the suites, capture_ui) opens no socket."""

import hashlib
import json
import os
import queue
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from tkinter import ttk

import agent_link
import app_paths
import gui_catalog
import gui_finder
from gui_agent_cmds import _AgentCommandsMixin

#: what a press may act on: a button's class, or a ribbon tool
_PRESS_CLASSES = {"TButton", "Button", "TCheckbutton", "Checkbutton",
                  "TRadiobutton", "Radiobutton", "TMenubutton", "Menubutton"}
#: what a setting is typed or ticked into
_FIELD_CLASSES = {"TEntry", "Entry", "TSpinbox", "Spinbox", "TCombobox",
                  "TCheckbutton", "Checkbutton"}

_PENDING = object()


class AgentError(Exception):
    """An action MEWracle refuses: the words go back to the agent."""


class _Wait:
    """An action still running: `poll()` is called on Tk's thread each
    pump until it returns something other than _PENDING.

    The client may cancel it (`_agent_do_cancel`): `on_cancel`, when set,
    stops the work and the poll then replies as it ends (a generate stops
    its run); without one the wait ends at the next pump, its reply an
    error nobody reads."""

    def __init__(self, poll, timeout_s, what, on_cancel=None):
        self.poll = poll
        self.t0 = time.monotonic()
        self.deadline = self.t0 + timeout_s
        self.what = what
        self.on_cancel = on_cancel
        self.cancelled = False


# ---------------------------------------------------------------------- #
# dialogs. A hidden app answers its own dialogs (nobody could see them);
# a window shows them. Either way the agent is told what they said.
# ---------------------------------------------------------------------- #
#: `answer`: what the press under way says to the file dialog (`path`) or
#: name prompt (`text`) it opens, as a person would type it there
_QUIET = {"hidden": False, "said": [], "answer": {}}
_MB_ANSWERS = {"showinfo": "ok", "showwarning": "ok", "showerror": "ok"}


def _mb_default(name, kw):
    want = str(kw.get("default") or "").lower()
    if name == "askquestion":
        return want or "yes"
    if name == "askyesno":
        return want != "no"
    if name == "askokcancel":
        return want != "cancel"
    if name == "askretrycancel":
        return want != "cancel"
    if name == "askyesnocancel":
        return {"no": False, "cancel": None}.get(want, True)
    return _MB_ANSWERS.get(name, "ok")


def _hook_focus():
    """Keep the widget the app last gave the keyboard to (`focus_set`), so
    a press's `text` reaches the box it put the caret in: a window that is
    not on screen, or not in front, keeps no focus Tk can report."""
    if getattr(tk.Misc, "_agent_hooked", False):
        return
    real = tk.Misc.focus_set

    def focus_set(self, _real=real):
        _QUIET["focus"] = self
        return _real(self)
    tk.Misc.focus_set = tk.Misc.focus = focus_set
    tk.Misc._agent_hooked = True


def _hook_dialogs():
    from tkinter import filedialog, messagebox, simpledialog
    if getattr(messagebox, "_agent_hooked", False):
        return
    for name in ("showinfo", "showwarning", "showerror", "askquestion",
                 "askokcancel", "askyesno", "askyesnocancel",
                 "askretrycancel"):
        real = getattr(messagebox, name, None)
        if real is None:
            continue

        def wrap(title=None, message=None, _real=real, _name=name, **kw):
            if _QUIET["hidden"]:
                ans = _mb_default(_name, kw)
                _QUIET["said"].append({"dialog": _name, "title": title,
                                       "message": message, "answer": ans})
                return ans
            # a window shows it: while it does, an agent is told and may
            # answer it (`_modal_open`, `answer_dialog`)
            tok = _modal_open({"kind": "message", "dialog": _name,
                               "title": title or "", "text": message or "",
                               "buttons": list(_MB_BUTTONS.get(_name,
                                                               ("OK",)))})
            try:
                ans = _real(title, message, **kw)
            finally:
                _modal_close(tok)
            _QUIET["said"].append({"dialog": _name, "title": title,
                                   "message": message, "answer": ans})
            return ans
        setattr(messagebox, name, wrap)
    for mod, names, empty in ((filedialog, ("askopenfilename",
                                            "asksaveasfilename",
                                            "askdirectory",
                                            "askopenfilenames"), ""),
                              (simpledialog, ("askstring", "askinteger",
                                              "askfloat"), None)):
        for name in names:
            real = getattr(mod, name, None)
            if real is None:
                continue

            def wrap(*a, _real=real, _name=name, _empty=empty, _mod=mod,
                     **kw):
                given = _QUIET["answer"].pop(
                    "text" if _mod is simpledialog else "path", None)
                if given is not None:
                    # the press said what to answer: typed as a person would
                    if _name == "askopenfilenames":
                        given = tuple(given) if isinstance(
                            given, (list, tuple)) else (given,)
                    elif _name == "askdirectory" and os.path.isfile(
                            str(given)):
                        given = os.path.dirname(str(given))
                    elif _name == "askinteger":
                        given = int(given)
                    elif _name == "askfloat":
                        given = float(given)
                    _QUIET["said"].append({"dialog": _name,
                                           "title": kw.get("title"),
                                           "answer": given})
                    return given
                if _QUIET["hidden"]:
                    _QUIET["said"].append({
                        "dialog": _name, "title": kw.get("title"),
                        "answer": "cancelled",
                        "how": "a hidden MEWracle shows no %s: press again "
                               "with args.%s to answer it" % (
                                   "name prompt" if _mod is simpledialog
                                   else "file dialog",
                                   "text" if _mod is simpledialog
                                   else "path")})
                    return _empty
                if _mod is simpledialog:
                    return _real(*a, **kw)     # a Tk window: wait_window's
                tok = _modal_open({
                    "kind": "file", "dialog": _name,
                    "title": kw.get("title") or "",
                    "text": "A file dialog. Answer with path (or Cancel).",
                    "buttons": ["Cancel"]})
                try:
                    return _real(*a, **kw)
                finally:
                    _modal_close(tok)
            setattr(mod, name, wrap)
    # every Tk window something waits on (a Toplevel question, a name
    # prompt): reported while it shows, answerable by its buttons
    real_ww = tk.Misc.wait_window

    def wait_window(self_w, window=None):
        win = self_w if window is None else window
        tok = None
        if isinstance(win, tk.Toplevel):
            tok = _modal_open({"kind": "window", "widget": win})
        try:
            return real_ww(self_w, window)
        finally:
            if tok is not None:
                _modal_close(tok)
    tk.Misc.wait_window = wait_window
    messagebox._agent_hooked = True


#: a messagebox's buttons, by its function
_MB_BUTTONS = {"showinfo": ("OK",), "showwarning": ("OK",),
               "showerror": ("OK",), "askquestion": ("Yes", "No"),
               "askyesno": ("Yes", "No"), "askokcancel": ("OK", "Cancel"),
               "askyesnocancel": ("Yes", "No", "Cancel"),
               "askretrycancel": ("Retry", "Cancel")}
#: Win32 command ids of a message box's buttons
_MB_IDS = {"ok": 1, "cancel": 2, "abort": 3, "retry": 4, "ignore": 5,
           "yes": 6, "no": 7}

# ---------------------------------------------------------------------- #
# MODAL DIALOGS. A question that stops the app (a Toplevel it waits on, a
# message box, a file dialog) is kept here while it shows: every reply
# says it is up (`dialog`), the call that opened it is answered at once
# with what it says rather than waiting on it silently, and
# `answer_dialog` answers it. The app's own pump keeps running inside the
# dialog's event loop (`_agent_pump` schedules itself first), so the other
# calls are served while it shows.
# ---------------------------------------------------------------------- #
_MODALS = []
_APP = [None]
_MODAL_N = [0]


def _modal_open(info):
    """Note a dialog now showing; returns its token for `_modal_close`."""
    _MODAL_N[0] += 1
    info = dict(info, id=_MODAL_N[0], t0=time.monotonic())
    _MODALS.append(info)
    app = _APP[0]
    if app is not None:
        try:
            app._agent_modal_opened(info)
        except Exception:  # noqa: BLE001 -- a report never stops the dialog
            pass
    return info["id"]


def _modal_close(tok):
    for i, m in enumerate(_MODALS):
        if m["id"] == tok:
            del _MODALS[i]
            break


def _modal_describe(m):
    """What a dialog says, as an agent reads it: its title, its words,
    its buttons, its boxes and its text fields, as on screen."""
    out = {"title": m.get("title") or "", "kind": m["kind"]}
    w = m.get("widget")
    if w is None:
        out["text"] = m.get("text") or ""
        out["buttons"] = list(m.get("buttons") or ())
        return out
    texts, buttons, checks, entries = [], [], [], []
    try:
        out["title"] = w.title() or out["title"]
    except tk.TclError:
        pass
    todo = [w]
    while todo:
        x = todo.pop(0)
        try:
            todo.extend(x.winfo_children())
            cls = x.winfo_class()
            if cls in ("TLabel", "Label", "Message"):
                t = " ".join(str(x.cget("text")).split())
                if t:
                    texts.append(t)
            elif cls in ("TButton", "Button"):
                t = " ".join(str(x.cget("text")).split())
                if t:
                    st = str(x.cget("state"))
                    buttons.append(t + (" (greyed)" if "disabled" in st
                                        else ""))
            elif cls in ("TCheckbutton", "Checkbutton"):
                var = x.cget("variable")
                val = x.getvar(str(var)) if str(var) else None
                checks.append({"label": " ".join(str(x.cget("text"))
                                                 .split()),
                               "value": val in (1, True, "1", "true")})
            elif cls in ("TEntry", "Entry"):
                entries.append(x.get())
        except tk.TclError:
            continue
    out["text"] = "\n".join(texts)
    out["buttons"] = buttons
    if checks:
        out["checks"] = checks
    if entries:
        out["entries"] = entries
    return out


def _win_dialog(title):
    """The HWND of this thread's dialog box titled `title` (a message box,
    a file dialog), or None."""
    try:
        import ctypes
        from ctypes import wintypes
    except ImportError:
        return None
    if sys.platform != "win32":
        return None
    u = ctypes.windll.user32
    k = ctypes.windll.kernel32
    tid = k.GetCurrentThreadId()
    found = []
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(h, _l):
        cls = ctypes.create_unicode_buffer(64)
        u.GetClassNameW(h, cls, 64)
        if cls.value == "#32770" and u.IsWindowVisible(h):
            buf = ctypes.create_unicode_buffer(512)
            u.GetWindowTextW(h, buf, 512)
            if not title or buf.value == title:
                found.append(h)
        return True
    u.EnumThreadWindows(tid, proc(cb), 0)
    return found[-1] if found else None


def _win_file_answer(hwnd, path):
    """Type `path` into a file dialog's name box and press its OK button
    (Open / Save), as a person would; False when there is no name box."""
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32
    edits = []
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(h, _l):
        cls = ctypes.create_unicode_buffer(64)
        u.GetClassNameW(h, cls, 64)
        if cls.value == "Edit" and u.IsWindowVisible(h):
            # the File name box sits in the dialog's name combo (id 1148)
            p = u.GetParent(h)
            while p and p != hwnd:
                if u.GetDlgCtrlID(p) == 1148:
                    edits.insert(0, h)
                    break
                p = u.GetParent(p)
            else:
                edits.append(h)
        return True
    u.EnumChildWindows(hwnd, proc(cb), 0)
    if not edits:
        return False
    u.SendMessageW(edits[0], 0x000C, 0, ctypes.c_wchar_p(path))  # WM_SETTEXT
    u.PostMessageW(hwnd, 0x0111, 1, 0)                     # WM_COMMAND IDOK
    return True


# ---------------------------------------------------------------------- #
# the hidden app's windows: off the desktop, no taskbar button, never active
# ---------------------------------------------------------------------- #
_OFF = {"x": None, "y": None}
_GEOM = re.compile(r"^(=?\d+x\d+)?([+-])(-?\d+)([+-])(-?\d+)$")


def offscreen_origin(width):
    """A point left of every monitor, where a window `width` wide is seen
    on none of them."""
    left, top = -32000, 0
    try:
        import ctypes
        u = ctypes.windll.user32
        left = u.GetSystemMetrics(76)             # SM_XVIRTUALSCREEN
        top = u.GetSystemMetrics(77)              # SM_YVIRTUALSCREEN
    except Exception:  # noqa: BLE001
        pass
    return left - int(width) - 400, top


#: what `tk_never_activates` stopped: [(function, hwnd)], newest last
BLOCKED = []
_HOOKS = []          # the ctypes callbacks the patched imports point at


def tk_never_activates():
    """Make Tk unable to activate a window of this process: its imports of
    user32 SetActiveWindow and SetForegroundWindow (tk86t.dll's import
    table) are pointed at functions that do nothing.

    Tk activates the FIRST window an app maps (UpdateWrapper,
    `SetActiveWindow(wrapper)`, win/tkWinWm.c in Tk 8.6), and `focus
    -force` calls SetForegroundWindow. Neither is stopped by a disabled,
    override-redirect or WS_EX_NOACTIVATE window, and either takes the
    foreground from the user whenever the process inherited the right to
    (started, through any chain, by the program the user is typing in).
    Only for a hidden MEWracle. Returns the names patched."""
    if sys.platform != "win32":
        return []
    import ctypes
    k = ctypes.windll.kernel32
    k.GetModuleHandleW.restype = ctypes.c_void_p
    k.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
    base = k.GetModuleHandleW("tk86t.dll")
    if not base:
        return []

    def u16(off):
        return ctypes.c_uint16.from_address(base + off).value

    def u32(off):
        return ctypes.c_uint32.from_address(base + off).value

    pe = u32(0x3C)
    wide = u16(pe + 24) == 0x20B                       # PE32+
    imports = u32(pe + 24 + (112 if wide else 96) + 8)
    size = 8 if wide else 4
    word = ctypes.c_uint64 if wide else ctypes.c_uint32
    ordinal_bit = 1 << (63 if wide else 31)

    proto_hwnd = ctypes.WINFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p)
    proto_bool = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p)

    def blocked(name, result):
        def call(hwnd):
            BLOCKED.append((name, hwnd))
            del BLOCKED[:-50]
            return result
        return call

    swap = {b"SetActiveWindow": proto_hwnd(blocked("SetActiveWindow", None)),
            b"SetForegroundWindow": proto_bool(
                blocked("SetForegroundWindow", 0))}
    done = []
    d = imports
    while imports and u32(d + 12):                     # IMAGE_IMPORT_DESCRIPTOR
        dll = ctypes.string_at(base + u32(d + 12)).lower()
        if dll == b"user32.dll":
            names, slots = u32(d) or u32(d + 16), u32(d + 16)
            i = 0
            while True:
                entry = word.from_address(base + names + i * size).value
                if not entry:
                    break
                if not entry & ordinal_bit:
                    fn = ctypes.string_at(base + (entry & 0x7FFFFFFF) + 2)
                    if fn in swap:
                        slot = base + slots + i * size
                        old = ctypes.c_ulong()
                        k.VirtualProtect(ctypes.c_void_p(slot), size, 0x04,
                                         ctypes.byref(old))
                        word.from_address(slot).value = ctypes.cast(
                            swap[fn], ctypes.c_void_p).value
                        k.VirtualProtect(ctypes.c_void_p(slot), size,
                                         old.value, ctypes.byref(old))
                        _HOOKS.append(swap[fn])
                        done.append(fn.decode())
                i += 1
        d += 20
    return done


def hide_toplevels(x, y):
    """From now on every new Toplevel opens at (x, y), off the desktop, as an
    override-redirect window (never activated, no taskbar button), and a
    position the app gives one later is moved there too. `focus_force`
    becomes `focus_set`, so nothing in
    the app can take the foreground."""
    _OFF["x"], _OFF["y"] = int(x), int(y)
    if getattr(tk.Toplevel, "_agent_hidden", False):
        return
    real_init = tk.Toplevel.__init__
    real_geom = tk.Wm.wm_geometry

    def init(self, *a, **kw):
        real_init(self, *a, **kw)
        try:
            # shown without activating, and no taskbar button (a normal
            # window's first map takes the focus, even off the desktop)
            self.wm_overrideredirect(1)
            self.wm_attributes("-disabled", 1)   # never activated
            self.wm_attributes("-alpha", 0.0)    # seen by no one
        except tk.TclError:
            pass
        try:
            real_geom(self, "+%d+%d" % (_OFF["x"] + 40, _OFF["y"] + 40))
        except tk.TclError:
            pass

    def geom(self, newGeometry=None):
        if newGeometry and isinstance(self, tk.Toplevel) \
                and _OFF["x"] is not None:
            m = _GEOM.match(str(newGeometry).strip())
            if m:
                newGeometry = "%s+%d+%d" % (m.group(1) or "",
                                           _OFF["x"] + 40, _OFF["y"] + 40)
        return real_geom(self, newGeometry)

    tk.Toplevel.__init__ = init
    tk.Wm.wm_geometry = tk.Wm.geometry = geom
    tk.Misc.focus_force = tk.Misc.focus_set
    tk.Toplevel._agent_hidden = True


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


#: presses an agent is refused, by the control's own words: what each does
#: that the agent's account of the window would not follow
_NOT_DRIVEN = {
    "legacy ui": "it trades the top row for the classic sidebar, which an "
                 "agent does not drive. Every page it lists is reachable "
                 "from the top row (show the page with capture_view's view, "
                 "or press its top-row button).",
    "exit legacy ui": "the classic sidebar is not driven, so it is never on.",
}


def _norm(text):
    """A label as compared: one line, single spaces, no trailing glyph
    ("More ▾" is "More"), "›" read as ">"."""
    t = " ".join(str(text or "").replace("›", ">").split())
    t = re.sub(r"\s*>\s*", " > ", t)
    t = re.sub(r"[^\w)%]+$", "", t)
    return t.casefold()


def _json_safe(v):
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    return str(v)


class _NamedVar:
    """A Tcl variable a control is bound to, read and written by its name.
    Not a `tk.Variable` made with that name: when one is dropped, tkinter
    unsets its Tcl variable, under the app's own Variable."""

    def __init__(self, root, name):
        self.root, self.name = root, name

    def get(self):
        try:
            return _json_safe(self.root.globalgetvar(self.name))
        except tk.TclError:
            return ""

    def set(self, value):
        self.root.globalsetvar(self.name, value)


def _relaunch_argv():
    """The command that started this process, to start it again with (a
    window's restart). None when there is no script to run again: `-c`,
    the interactive prompt."""
    if getattr(sys, "frozen", False):
        return [sys.executable] + sys.argv[1:]
    script = sys.argv[0] if sys.argv else ""
    if not script or script == "-c" or not os.path.isfile(script):
        return None
    return [sys.executable, os.path.abspath(script)] + sys.argv[1:]


def _spawn_detached(argv, cwd):
    """Start `argv` on its own: it outlives this process and shares no
    console or pipe with it. On Windows it gets a console of its own with
    no window. Not DETACHED_PROCESS: a venv's python.exe is a launcher
    whose child python then opened a NEW console, a terminal window on
    the desktop that took the focus."""
    kw = {}
    if sys.platform == "win32":
        kw["creationflags"] = 0x08000000 | 0x00000200   # CREATE_NO_WINDOW,
    else:                                              # NEW_PROCESS_GROUP
        kw["start_new_session"] = True
    subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     close_fds=True, **kw)


class _Conn:
    """One server's connection: read requests, write replies."""

    def __init__(self, app, sock):
        self.app, self.sock = app, sock
        self.lock = threading.Lock()
        self.name = None             # the server's name for it (`conn`)

    def serve(self):
        buf = b""
        try:
            while True:
                chunk = self.sock.recv(1 << 16)
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    try:
                        req = json.loads(line.decode("utf-8"))
                    except ValueError:
                        continue
                    if req.get("token") != self.app._agent_token:
                        self.reply(req.get("id"), False, "wrong token")
                        continue
                    self.name = req.get("conn") or self.name
                    self.app._agent_q.put((self, req))
        except OSError:
            pass
        finally:
            try:
                self.sock.close()
            except OSError:
                pass

    def reply(self, rid, ok, payload):
        msg = {"id": rid, "ok": bool(ok)}
        msg["result" if ok else "error"] = payload
        data = (json.dumps(msg, default=str) + "\n").encode("utf-8")

        def send():
            with self.lock:
                try:
                    self.sock.sendall(data)
                except OSError:
                    pass
        threading.Thread(target=send, daemon=True).start()


class _AgentMixin(_AgentCommandsMixin):
    """MEWracle's side of its MCP. Mixed into `ModernApp` ahead of the
    activity feed, whose viewer events it reads first (`_feed_viewer_event`,
    for its own snaps). The named commands (loads, saves, the G-code
    window's edits) are `gui_agent_cmds`."""

    AGENT_PUMP_MS = 40
    #: a press, a setting change: how long the app gets to settle (its own
    #: debounced recomputes) before the reply reads the state
    AGENT_SETTLE_S = 0.6
    #: longest an action waits for the G-code window to finish regenerating
    AGENT_REGEN_S = 60.0
    AGENT_GENERATE_S = 900.0
    AGENT_CAPTURE_S = 30.0

    _agent_mode = None
    _agent_restoring = 0.0          # monotonic deadline; 0: not restoring

    # ------------------------------------------------------------------ #
    # start, the socket, the pump
    # ------------------------------------------------------------------ #
    def agent_start(self, mode, link_file=None, relaunch=None):
        """Accept agents. `mode` "window" (the user's window, registered for
        any server to find) or "hidden" (`link_file` names where the server
        that started it waits for the link). `relaunch`: the command a
        window's restart starts it again with (default: as it was started)."""
        if self._agent_mode is not None:
            return
        self._agent_relaunch = list(relaunch) if relaunch else _relaunch_argv()
        self._agent_cwd = os.getcwd()
        # a restart's work waits to go back in: "restoring" from the very
        # first ping, before the link file says this one is up
        self._agent_restoring = (time.monotonic() + self.AGENT_RESTORE_S
                                 if os.path.exists(self._agent_carry_path())
                                 else 0.0)
        self.root.after(300, self._agent_take_carry)
        _hook_dialogs()
        _hook_focus()
        _QUIET["hidden"] = mode == "hidden"
        _APP[0] = self
        self._agent_mode = mode
        self._agent_calling = []        # [(conn, rid, what)]: running now
        self._agent_early = set()       # (conn, rid) told of a dialog
        self._agent_late = []           # what those calls did after it
        self._agent_token = agent_link.new_token()
        self._agent_q = queue.Queue()
        self._agent_waits = []
        self._agent_snaps = {}
        self._agent_n = 0
        self._agent_cat = None
        self._agent_run_status = None
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(4)
        self._agent_sock = srv
        port = srv.getsockname()[1]
        if link_file is None:
            link_file = os.path.join(agent_link.link_dir(),
                                     "mewracle-%d.json" % os.getpid())
        self._agent_link_file = link_file
        try:
            title = self.root.title()
        except tk.TclError:
            title = ""
        agent_link.write_link(link_file, port, self._agent_token, mode,
                              title=title)
        threading.Thread(target=self._agent_accept, daemon=True).start()
        self.root.after(self.AGENT_PUMP_MS, self._agent_pump)

    def _agent_accept(self):
        while True:
            try:
                sock, _addr = self._agent_sock.accept()
            except OSError:
                return
            threading.Thread(target=_Conn(self, sock).serve,
                             daemon=True).start()

    def agent_stop(self):
        if self._agent_mode is None:
            return
        try:
            self._agent_sock.close()
        except OSError:
            pass
        try:
            os.remove(self._agent_link_file)
        except OSError:
            pass
        self._agent_mode = None

    def on_close(self):
        self.agent_stop()
        return super().on_close()

    def _agent_pump(self):
        if self._agent_mode is None:
            return
        # the next pump first: an action that opens a modal dialog runs the
        # dialog's own event loop from inside this one, and the calls after
        # it (read_state, capture_view, answer_dialog) must still be served
        try:
            self.root.after(self.AGENT_PUMP_MS, self._agent_pump)
        except tk.TclError:
            pass
        try:
            while True:
                conn, req = self._agent_q.get_nowait()
                self._agent_run(conn, req)
        except queue.Empty:
            pass
        for item in list(self._agent_waits):
            if item not in self._agent_waits:
                continue                   # a pump inside a dialog took it
            conn, rid, w = item
            # claimed while it polls: a poll that opens a dialog is not
            # polled again from inside it
            self._agent_waits.remove(item)
            self._agent_calling.append((conn, rid, w.what))
            try:
                out = w.poll()
            except AgentError as exc:
                self._agent_reply(conn, rid, False, str(exc))
                continue
            except Exception as exc:  # noqa: BLE001
                self._agent_reply(conn, rid, False,
                                  "%s failed: %r" % (w.what, exc))
                continue
            finally:
                self._agent_calling.remove((conn, rid, w.what))
            if isinstance(out, _Wait):           # the next stage of it
                if w.cancelled and not out.cancelled:
                    out.cancelled = True
                    if out.on_cancel is not None:
                        out.on_cancel()
                    else:
                        out.deadline = 0.0
                self._agent_waits.append((conn, rid, out))
            elif out is not _PENDING:
                self._agent_reply(conn, rid, True, out)
            elif time.monotonic() > w.deadline:
                self._agent_reply(conn, rid, False, "%s was cancelled"
                                  % w.what if w.cancelled else
                                  "%s did not finish in time" % w.what)
            else:
                self._agent_waits.append(item)
        if self._agent_waits and getattr(self, "_feed", None) is not None:
            # a call still running (a generate of ten minutes) is a client
            # at work, not one gone: the feed must not stop under it
            self.feed_followed()

    # ------------------------------------------------------------------ #
    # replies, and the dialogs that stop a call
    # ------------------------------------------------------------------ #
    #: what may run while a dialog is up: reads, pictures, the feed, and
    #: the answer (a page switch or an edit waits for the dialog)
    _AGENT_DURING_DIALOG = ("ping", "state", "features", "highlight",
                            "feed", "cancel", "capture")

    def _agent_reply(self, conn, rid, ok, payload):
        """Reply to call `rid`, or, when that call was already answered
        because a dialog stopped it, keep what it did for the next reply
        (`finished`, with the call that `answer_dialog` waits on)."""
        key = (conn, rid)
        if key in self._agent_early:
            self._agent_early.discard(key)
            self._agent_late.append({"id": rid, "ok": bool(ok),
                                     "result" if ok else "error": payload})
            return
        if ok and isinstance(payload, dict) and self._agent_late \
                and not payload.get("_keep_late"):
            payload["finished"] = self._agent_late[:]
            del self._agent_late[:]
        if isinstance(payload, dict):
            payload.pop("_keep_late", None)
        conn.reply(rid, ok, payload)

    def _agent_dialog_now(self):
        """The dialog showing now (the newest), as an agent reads it."""
        if not _MODALS:
            return None
        m = _MODALS[-1]
        out = _modal_describe(m)
        out["answer_with"] = ("run_command answer_dialog {button: one of "
                              "buttons%s}" % (
                                  ", or path" if m["kind"] == "file" else
                                  ", text for its field, checks {label: "
                                  "bool}" if m.get("widget") is not None
                                  else ""))
        return out

    def _agent_modal_opened(self, info):
        """A dialog has just opened. The call running now (the one that
        opened it) is answered at once: it says the dialog waits on an
        answer, and what the dialog says. What the call goes on to do
        after the answer comes in the reply to `answer_dialog`."""
        if self._agent_mode is None or not self._agent_calling:
            return
        conn, rid, what = self._agent_calling[-1]
        if (conn, rid) in self._agent_early:
            return

        def tell():
            if info not in _MODALS or (conn, rid) in self._agent_early:
                return
            d = self._agent_dialog_now()
            who = ("the person at this window" if self._agent_mode == "window"
                   else "you")
            payload = {"waiting": "dialog", "command": what, "dialog": d,
                       "says": "%s waits on the dialog %r until %s answer%s "
                               "it. Answer it with run_command "
                               "answer_dialog; its reply carries what %s "
                               "did then." % (
                                   what, d.get("title") or "", who,
                                   "s" if who != "you" else "", what)}
            payload.update(self._agent_summary())
            self._agent_reply(conn, rid, True, dict(payload,
                                                    _keep_late=True))
            self._agent_early.add((conn, rid))
        # once it is built and drawn (its words and buttons exist then)
        self.root.after(150, tell)

    _AGENT_ACTIONS = ("ping", "state", "set", "command", "capture",
                      "features", "highlight", "quit", "restart", "feed",
                      "cancel")

    def _agent_do_cancel(self, p):
        """Cancel the call `id` still running on connection `conn` (the
        server's name for it): its wait stops, a generate's run with it."""
        for conn, rid, w in self._agent_waits:
            if conn.name == p.get("conn") and rid == p.get("id"):
                if not w.cancelled:
                    w.cancelled = True
                    if w.on_cancel is not None:
                        w.on_cancel()
                    else:
                        w.deadline = 0.0
                return {"cancelled": w.what}
        return {"cancelled": None}

    def _agent_run(self, conn, req):
        rid, action = req.get("id"), str(req.get("action") or "")
        params = req.get("params") or {}
        if action not in self._AGENT_ACTIONS:
            conn.reply(rid, False, "unknown action %r" % action)
            return
        if _MODALS and not self._agent_allowed_in_dialog(action, params):
            d = self._agent_dialog_now()
            conn.reply(rid, False, "A dialog is open, %r: %s Buttons: %s. "
                       "Answer it first with run_command answer_dialog "
                       "(read_state shows it)." % (
                           d.get("title"), d.get("text") or "",
                           ", ".join(d.get("buttons") or ())))
            return
        what = str(params.get("name") or action) if action == "command" \
            else action
        self._agent_calling.append((conn, rid, what))
        try:
            out = getattr(self, "_agent_do_" + action)(params)
        except AgentError as exc:
            self._agent_reply(conn, rid, False, str(exc))
            return
        except Exception as exc:  # noqa: BLE001 -- the agent hears it
            import traceback
            self._agent_reply(conn, rid, False, "%s failed: %s" % (
                action, traceback.format_exc(limit=6)))
            return
        finally:
            self._agent_calling.remove((conn, rid, what))
        if isinstance(out, _Wait):
            self._agent_waits.append((conn, rid, out))
        else:
            self._agent_reply(conn, rid, True, out)

    def _agent_allowed_in_dialog(self, action, params):
        """While a dialog is up only what a person can do then: read, look
        at the picture as it is, answer the dialog (or press its button)."""
        if action == "capture":
            return not params.get("view")
        if action in self._AGENT_DURING_DIALOG:
            return True
        if action == "command":
            name = str(params.get("name") or "").strip().lower()
            if name == "answer_dialog":
                return True
            if name == "press":
                top = _MODALS[-1].get("widget")
                return top is not None
        return False

    def _agent_settle(self, then, seconds=None, what="the change"):
        """Let the app's own after-jobs run, and the G-code window finish
        regenerating, then call `then()` (which may return another _Wait)."""
        t_end = time.monotonic() + (self.AGENT_SETTLE_S if seconds is None
                                    else seconds)

        def poll():
            now = time.monotonic()
            if now < t_end:
                return _PENDING
            if self._agent_gce_busy() and now < t_end + self.AGENT_REGEN_S:
                return _PENDING
            return then()
        return _Wait(poll, 120.0 + self.AGENT_REGEN_S, what)

    def _agent_gce_busy(self):
        """True while the G-code window is still regenerating its design
        (a person waits for the picture before the next step; the app's
        own bookkeeping, such as Undo's history, lands then)."""
        if getattr(self, "_gce_model", None) is None:
            return False                      # never opened: nothing runs
        # `_gw_settled` less its pending-design term: that one waits on the
        # user's choice in a notice, not on work that finishes
        if any(getattr(self, a, None) is not None for a in (
                "_gce_regen", "_gce_d_after")):
            return True
        # a design put back (a preset, a restart) lands with the design's
        # next text, which comes only while the page shows and follows the
        # design: under an opened file, or another page, it is not work
        # running, and waiting on it held every call its full minute
        if getattr(self, "_gce_restore", None) is None:
            return False
        try:
            return self._gce_doc.get("source") == self._GCE_LINKED and \
                bool(self._gce_page_shown())
        except (AttributeError, tk.TclError):
            return False

    def _agent_picture_busy(self):
        """The G-code window's 3-D picture is not yet what the page holds:
        the design regenerating, a redraw queued (it waits out a pause in
        the typing), or one being drawn. Only a capture waits for it: an
        edit's reply does not wait for the picture."""
        if self._agent_gce_busy():
            return True
        return getattr(self, "_gce_pv_after", None) is not None \
            or bool(getattr(self, "_gce_pv_active", False))

    def _agent_said(self):
        """The dialogs shown (or answered) since the last call."""
        said, _QUIET["said"][:] = list(_QUIET["said"]), []
        return said

    # ------------------------------------------------------------------ #
    # the vocabulary: MEWracle's catalog
    # ------------------------------------------------------------------ #
    def _agent_vocab(self):
        """(state, catalog): every persisted setting's value, and its
        {label, unit, where} (`gui_catalog.catalog_now`). Read off the
        window again when the scaffolds' count changed since."""
        n = self._cat_pmap_count()
        fresh = getattr(self, "_agent_cat_n", None) != n
        self._agent_cat_n = n
        return self.catalog_now(fresh=fresh and self._feed is None)

    def _agent_row(self, k, state, cat):
        m = cat.get(k) or {}
        row = {"name": k, "label": m.get("label") or "",
               "value": _json_safe(state.get(k))}
        if m.get("unit"):
            row["unit"] = m["unit"]
        if m.get("where"):
            row["where"] = m["where"]
        if (m.get("x") or {}).get("computed"):
            row["computed"] = True
        if (m.get("x") or {}).get("display"):
            row["display"] = True
        if (m.get("x") or {}).get("preference"):
            row["preference"] = True
        return row

    def _agent_choices(self, key):
        """What setting `key` may be set to when it is picked from a list:
        ([value, ...] or [{value, label}, ...], free) where `free` says a
        typed value is taken too (Layer rotation's own cycle); None for a
        setting typed freely."""
        m = re.match(r"gce\.s\d+\.(.+)$", key)
        kind = None
        if m is not None:
            import gui_gcode_params as gp
            k = m.group(1)
            # a mandrel's row is named for its own var ("m_family")
            k = {v: t for t, v in gp._TUBE_VAR.items()}.get(k, k)
            kind = next((r[4] for rows in (gp.PARAM_ROWS, gp.TUBE_PARAM_ROWS)
                         for r in rows if r[2] == k), None)
        if kind is not None:
            if kind == "family":
                import gui_mandrel
                return [{"value": v, "label": lbl} for v, lbl in
                        gui_mandrel.MANDREL_FAMILY_CHOICES], False
            if kind in ("choice", "pick") and gp._CHOICES.get(k):
                return [{"value": v, "label": lbl}
                        for v, lbl in gp._CHOICES[k]], False
            if kind == "rotation":
                return list(getattr(gp, "ROTATION_PRESETS", ())), True
            if kind == "grade_dir":
                return [lbl for lbl, _a in gp.GRADE_DIRS], True
            return None
        if m is not None and m.group(1) == "shape":
            # the Footprint form's shapes; its control exists only while
            # the form is open
            import scaffold_gcode
            return list(scaffold_gcode._SHAPES), False
        obj = (self._cat_pmap or {}).get(key)
        if obj is None or isinstance(obj, tk.BooleanVar):
            return None
        widgets = self._agent_widgets_for(key)
        for w in widgets:
            cls = w.winfo_class()
            try:
                if cls == "TCombobox":
                    vals = [str(v) for v in w.tk.splitlist(w.cget("values"))]
                    if vals:
                        return vals, "readonly" not in str(w.cget("state"))
                if cls in ("TRadiobutton", "Radiobutton"):
                    out = []
                    for r in widgets:
                        if r.winfo_class() in ("TRadiobutton", "Radiobutton"):
                            out.append({"value": str(r.cget("value")),
                                        "label": " ".join(str(
                                            r.cget("text")).split())})
                    return out, False
            except tk.TclError:
                continue
        if not widgets:
            mirror = next((m for m, lead in self.CAT_MIRRORS.items()
                           if lead == key), None)
            src = (self._cat_pmap or {}).get(mirror) if mirror else obj
            menu = self._agent_menu_choices(src) if src is not None else []
            if menu:
                return [{"value": v, "label": lbl}
                        for v, lbl, _m, _i in menu], False
        return None

    def _agent_resolve(self, name, state, cat):
        """A setting's key from its key or its label (optionally "label @
        where"); a label two settings share is refused with both named."""
        if name in state:
            return name
        text, _, where = str(name).partition("@")
        q, w = _norm(text), _norm(where)
        hits = [k for k in state
                if _norm((cat.get(k) or {}).get("label")) == q
                and (not w or w in _norm((cat.get(k) or {}).get("where")))]
        if len(hits) == 1:
            return hits[0]
        if not hits:
            # a field of the form open in the G-code window, by the label
            # and place list_features gives it (the Stabilization
            # scaffold's "Width X (mm)", over the designer's own setting)
            hits = sorted({k for label, f_where, k in
                           self._agent_open_form_fields()
                           if _norm(label) == q and (not w or w in _norm(
                               f_where)) and k in state})
            if len(hits) == 1:
                return hits[0]
        if hits:
            raise AgentError(
                "%r names %d settings; use the name: %s" % (
                    name, len(hits), "; ".join(
                        "%s (%s)" % (k, (cat.get(k) or {}).get("where", ""))
                        for k in hits[:8])))
        near = [k for k in state if q and q in _norm(
            (cat.get(k) or {}).get("label")) or q in k.casefold()][:8]
        raise AgentError("No setting is called %r.%s" % (
            name, (" Close: " + ", ".join(
                "%s (%s)" % (k, (cat.get(k) or {}).get("label", ""))
                for k in near)) if near else ""))

    # ------------------------------------------------------------------ #
    # read the state
    # ------------------------------------------------------------------ #
    def _agent_view(self):
        view, label = self._cat_view()
        return {"name": view, "label": label}

    def _agent_outputs(self):
        out = {}
        for kind, attr in (("gcode", "last_gcode"), ("stl", "last_stl"),
                           ("depo", "last_depo")):
            p = getattr(self, attr, None)
            if p and os.path.isfile(p):
                out[kind] = {"file": p, "bytes": os.path.getsize(p)}
        return out

    def _agent_notices(self):
        """The warnings on screen now: the G-code page's notice, and every
        visible warning label (the catalog's list of them)."""
        found = []
        try:
            note = getattr(self, "_gce_notice", None)
            if note is not None and note.winfo_ismapped():
                row = {"where": "G-code page notice",
                       "text": self.gce_notice_var.get()}
                btns = []
                todo = list(note.winfo_children())
                while todo:
                    x = todo.pop(0)
                    todo.extend(x.winfo_children())
                    if x.winfo_class() in ("TButton", "Button") and \
                            x.winfo_ismapped():
                        t = " ".join(str(x.cget("text")).split())
                        if t and t not in ("✕", "×"):
                            btns.append(t)
                if btns:
                    row["buttons"] = btns
                    row["answer_with"] = "run_command press {label}"
                found.append(row)
        except (AttributeError, tk.TclError):
            pass
        if getattr(self, "_cat_warn_labels", None) is None:
            self._agent_vocab()
        for w in getattr(self, "_cat_warn_labels", ()) or ():
            try:
                if w.winfo_ismapped():
                    text = str(w.cget("text")).strip()
                    if text:
                        found.append({"where": self._cat_panel(w),
                                      "text": text})
            except tk.TclError:
                continue
        return found

    def _agent_summary(self):
        out = {"view": self._agent_view(), "mode": self._agent_mode}
        try:
            out["status"] = self.status.get()
        except (AttributeError, tk.TclError):
            pass
        try:
            out["input"] = self._active_mode()
        except Exception:  # noqa: BLE001
            pass
        try:
            out["collector"] = self.s_collector.get()
        except (AttributeError, tk.TclError):
            pass
        try:
            out["scaffolds"] = int(self.gce_s_count.get())
        except (AttributeError, tk.TclError, ValueError):
            pass
        out["busy"] = getattr(self, "proc", None) is not None
        d = self._agent_dialog_now()
        if d is not None:
            out["dialog"] = d
        out["notices"] = self._agent_notices()
        out["outputs"] = self._agent_outputs()
        out["feed"] = getattr(self, "_feed", None) is not None
        try:
            m = self._agent_measure_state()
        except Exception:  # noqa: BLE001 -- a picture mid-rebuild
            m = None
        if m is not None:
            out["measure"] = m
        return out

    def _agent_do_ping(self, p):
        out = {"app": "MEWracle", "mode": self._agent_mode,
               "pid": os.getpid(), "title": self.root.title(),
               # a restart's carried work is still going back in
               "restoring": time.monotonic() < self._agent_restoring,
               "busy": self._agent_picture_busy()}
        # what a call still running is doing, for its progress reports
        try:
            out["status"] = self.status.get()
        except (AttributeError, tk.TclError):
            pass
        now = time.monotonic()
        out["running"] = [{"what": w.what, "s": round(now - w.t0, 1)}
                          for _c, _r, w in self._agent_waits
                          if w.what != "the feed"]
        if self._agent_mode == "hidden":
            out["activations_blocked"] = [n for n, _h in BLOCKED]
        return out

    def _agent_do_state(self, p):
        """{view, status, notices, outputs, ...} and, when asked, settings:
        `names` (keys or labels), `search` (words in the name, label or
        where), `where` (a page or card, "Setup" or "G-code window ›
        Parameters"), `all`."""
        out = self._agent_summary()
        state, cat = self._agent_vocab()
        out["settings_total"] = len(state)
        names = p.get("names") or []
        search = _norm(p.get("search") or "")
        where = _norm(p.get("where") or "")
        keys = []
        for n in names:
            keys.append(self._agent_resolve(n, state, cat))
        if search or where or p.get("all"):
            toks = search.split()
            found = []
            for k in state:
                m = cat.get(k) or {}
                hay = " ".join((k, _norm(m.get("label")),
                                _norm(m.get("where")))).casefold()
                if toks and not all(t in hay for t in toks):
                    continue
                if where and where not in _norm(m.get("where")):
                    continue
                if k not in keys:
                    found.append(k)
            if not p.get("all"):
                # the legacy designer and spare scaffolds only on `all`
                found, left = self._agent_reported(found)
                if left:
                    out["left_out"] = left
            keys += found
        if keys:
            out["settings"] = [self._agent_row(k, state, cat) for k in keys]
            if len(keys) <= 80:
                # a setting picked from a list: what it takes (not on
                # `all`, where finding each one's control is too slow)
                for row in out["settings"]:
                    try:
                        got = self._agent_choices(row["name"])
                    except Exception:  # noqa: BLE001 -- a read never fails
                        got = None
                    if got:
                        row["choices"] = got[0]
                        if got[1]:
                            row["typed_too"] = True
        if p.get("runs"):
            # Print History: what reproduce_run names, with the columns its
            # list shows (Date / time, Made in, Result, Title)
            import mew_history
            out["runs"] = []
            for r in self.agent_runs(int(p.get("limit") or 50)):
                row = {k: r.get(k) for k in ("id", "ts", "title", "saved")
                       if r.get(k) not in (None, "")}
                row["made_in"] = mew_history.mode_label(r)
                row["result"] = mew_history._result(r)
                out["runs"].append(row)
        out["dialogs"] = self._agent_said()
        return out

    # ------------------------------------------------------------------ #
    # change settings
    # ------------------------------------------------------------------ #
    #: a setting the Parameters table writes under another row
    _TABLE_ALIAS = {"speed_ratio": ("speed", "× CTS")}

    #: settings a change report leaves out: the legacy Scaffold designer's
    #: (`s.`, `s2.`..., not driven by agents) and the G-code window's spare
    #: scaffolds past the design's count, which follow along unseen
    #: the Scaffold designer's own copy of a per-scaffold setting; not its
    #: stabilization scaffold (s.stab_*), which both designs share and the
    #: G-code window's Stabilization scaffold form edits
    _DESIGNER_KEY = re.compile(r"^s\d*\.(?!stab_)")
    _GCE_SCAFFOLD_KEY = re.compile(r"^gce\.s(\d+)\.")

    def _agent_reported(self, keys):
        """(keys worth reporting, how many were left out)."""
        try:
            count = int(self.gce_s_count.get())
        except (AttributeError, tk.TclError, ValueError):
            count = None
        keep = []
        for k in keys:
            if self._DESIGNER_KEY.match(k):
                continue
            m = self._GCE_SCAFFOLD_KEY.match(k)
            if m and count is not None and int(m.group(1)) > count:
                continue
            keep.append(k)
        return keep, len(keys) - len(keep)

    def _agent_table_key(self, key):
        """(scaffold column, row key, speed view) when `key` is a cell of
        the G-code window's Parameters table, else None."""
        m = re.match(r"gce\.s(\d+)\.(.+)$", key)
        if m is None:
            return None
        col, k = int(m.group(1)) - 1, m.group(2)
        try:
            import gui_gcode_params as gp
        except Exception:  # noqa: BLE001
            return None
        tube = False
        try:
            tube = bool(self._gcp_tube())
        except Exception:  # noqa: BLE001
            pass
        rows = gp.TUBE_PARAM_ROWS if tube else gp.PARAM_ROWS
        view = None
        if k in self._TABLE_ALIAS and not tube:
            k, view = self._TABLE_ALIAS[k]
        elif k == "speed" and not tube:
            view = "standard"
        for r in rows:
            if r[2] == k and r[4] not in ("out", "sketch"):
                return col, k, view
        return None

    def _agent_table(self):
        """The Parameters table, open on the scaffold view (the G-code
        window shown first, as a person opens it)."""
        if self._cat_view()[0] != "gcode":
            self._nav_select("gcode")
            self.root.update_idletasks()
        st = getattr(self, "_gcp", None)
        if st is None or not st.get("shown"):
            self._gce_open_scaffold_view(0)
            self.root.update_idletasks()
        st = getattr(self, "_gcp", None)
        if st is None:
            raise AgentError("The G-code window's Parameters table could "
                             "not open (no picture to float over yet).")
        return st

    def _agent_cell_write(self, col, key, view, value):
        """Type `value` (in the setting's own unit) into the Parameters
        cell, as a person would, and commit it. Returns the error the table
        shows, or None."""
        import gui_units
        st = self._agent_table()
        if view is not None:
            want = "× CTS" if view == "× CTS" else \
                gui_units.shown("speed", "mm/min")
            if st["speed_units"].get() != want:
                st["speed_units"].set(want)
                self._gcp_refresh(st)
        cell = next((c for c in st["cells"].values()
                     if c["key"] == key and c["c"] == col), None)
        if cell is None:
            raise AgentError("Scaffold %d has no %r cell in the Parameters "
                             "table." % (col + 1, key))
        if not self._gcp_editable(cell):
            raise AgentError("%s is greyed in the Parameters table for "
                             "scaffold %d." % (self._gcp_label(cell), col + 1))
        if cell["kind"] == "bool":
            cell["var"].set(bool(value))
        else:
            text = value if isinstance(value, str) else "%.12g" % value \
                if isinstance(value, float) else str(value)
            conv = self._gcp_units(cell)
            if conv is not None:
                # the cell shows the Settings panel's display unit
                text = gui_units.convert_text(text, conv[0], conv[1], conv[2])
            cell["var"].set(text)
        self._gcp_commit(cell)
        if cell.get("bad"):
            return st["err"].get() or "refused"
        return None

    def _agent_widgets_for(self, key):
        """The controls bound to setting `key`'s variable."""
        obj = (self._cat_pmap or {}).get(key)
        if obj is None:
            return []
        import gui_units
        name = str(obj)
        out, todo, seen = [], [self.root], 0
        while todo and seen < 60000:
            w = todo.pop()
            seen += 1
            try:
                todo.extend(w.winfo_children())
            except tk.TclError:
                continue
            if w is obj:
                out.append(w)
                continue
            for opt in ("textvariable", "variable"):
                try:
                    n = str(w.cget(opt))
                except (tk.TclError, AttributeError):
                    continue
                if n and (n == name or gui_units.canonical_name(n) == name):
                    out.append(w)
        return out

    @staticmethod
    def _agent_laid_out(w):
        """True when `w` and every frame around it is laid out (a list's
        rows that a closed panel or a folded section put away are not)."""
        try:
            while w is not None and w.winfo_class() not in ("Tk",
                                                             "Toplevel"):
                if not w.winfo_manager():
                    return False
                w = w.master
        except tk.TclError:
            return False
        return True

    @staticmethod
    def _agent_row_titles(widgets):
        """The title of each widget's row in a list (its first label, one
        or more frames up), at the nearest level where every row's title
        differs; None when no level tells them apart."""
        def first_label(a):
            todo = [a]
            while todo:
                x = todo.pop(0)
                try:
                    if x is not a and not x.winfo_manager():
                        continue
                    if x.winfo_class() in ("TLabel", "Label"):
                        t = " ".join(str(x.cget("text")).split())
                        if t:
                            return t
                    todo.extend(x.winfo_children())
                except tk.TclError:
                    continue
            return ""
        if len(widgets) < 2:
            return None
        for level in range(1, 5):
            titles = []
            for w in widgets:
                a = w
                for _i in range(level):
                    a = getattr(a, "master", None)
                titles.append(first_label(a) if a is not None else "")
            if all(titles) and len(set(titles)) == len(titles):
                return titles
        return None

    def _agent_menu_choices(self, var):
        """[(value, label, menu, index)]: the radio entries of the menus a
        person picks `var`'s value from (Calibrate's Type), when no widget
        on a page holds it."""
        name = str(var)
        out, seen = [], set()

        def walk(m):
            if m is None or str(m) in seen:
                return
            seen.add(str(m))
            try:
                last = m.index("end")
            except tk.TclError:
                return
            for i in range(0 if last is None else last + 1):
                try:
                    kind = m.type(i)
                    if kind == "cascade":
                        walk(m.nametowidget(m.entrycget(i, "menu")))
                    elif kind == "radiobutton" and \
                            str(m.entrycget(i, "variable")) == name:
                        out.append((str(m.entrycget(i, "value")),
                                    str(m.entrycget(i, "label")), m, i))
                except (tk.TclError, KeyError):
                    continue
        for _cap, _where, _w, menu in self._agent_controls():
            if menu is not None:
                walk(menu[1]() if callable(menu[1]) else menu[1])
        return out

    def _agent_var_write(self, key, value):
        """Write a setting outside the table as its control would."""
        obj = (self._cat_pmap or {}).get(key)
        if obj is None:
            raise AgentError("%r has no control to set." % key)
        mirror = next((m for m, lead in self.CAT_MIRRORS.items()
                       if lead == key), None)
        if mirror is not None and (self._cat_pmap or {}).get(mirror):
            # a value the app sets from another control (Calibrate's print
            # kind, from its Type): a person picks the other, so the
            # agent does
            choices = self._agent_menu_choices(self._cat_pmap[mirror])
            said = _norm(value)
            # the value the feed reports for it (the type's print kind)
            sets = {}
            try:
                if key != "sw.kind":
                    raise LookupError
                sets = {k: p.print_protocol for k, p in
                        self._cal_procedures().items() if p.print_protocol}
            except Exception:  # noqa: BLE001
                pass
            for v, label, menu, i in choices:
                if said in (_norm(v), _norm(label), _norm(sets.get(v))):
                    menu.invoke(i)
                    return
            if choices:
                raise AgentError("%r is set by its type: one of %s." % (
                    key, ["%s (%s)" % (v, label)
                          for v, label, _m, _i in choices]))
        listed = self._agent_choices(key)
        if listed and not listed[1] and listed[0]:
            # a closed list: one of its values, or a value by its label
            said = _norm(value)
            pick = None
            for c in listed[0]:
                v, lbl = (c["value"], c["label"]) if isinstance(c, dict) \
                    else (c, c)
                if said in (_norm(v), _norm(lbl)):
                    pick = v
                    break
            if pick is None:
                raise AgentError("%r takes one of %s." % (key, [
                    c["value"] if isinstance(c, dict) else c
                    for c in listed[0]]))
            if not isinstance(obj, (tk.BooleanVar, tk.IntVar,
                                    tk.DoubleVar)):
                value = pick
        widgets = self._agent_widgets_for(key)
        if not widgets:
            choices = self._agent_menu_choices(obj)
            if choices:
                said = _norm(value)
                for v, label, menu, i in choices:
                    if said in (_norm(v), _norm(label)):
                        menu.invoke(i)
                        return
                raise AgentError("%r takes one of %s." % (
                    key, ["%s (%s)" % (v, label)
                          for v, label, _m, _i in choices]))
        # a toggle: invoked, so its command runs as a click's does
        for w in widgets:
            cls = w.winfo_class()
            if cls in ("TCheckbutton", "Checkbutton"):
                if bool(obj.get()) != bool(value):
                    if "disabled" in str(w.cget("state")):
                        raise AgentError("%r is greyed." % key)
                    w.invoke()
                return
            if cls in ("TRadiobutton", "Radiobutton"):
                for r in widgets:
                    try:
                        if str(r.cget("value")) == str(value):
                            if "disabled" in str(r.cget("state")):
                                raise AgentError("%r is greyed." % key)
                            r.invoke()
                            return
                    except tk.TclError:
                        continue
                choices = [str(r.cget("value")) for r in widgets
                           if r.winfo_class() in ("TRadiobutton",
                                                  "Radiobutton")]
                raise AgentError("%r takes one of %s." % (key, choices))
            if cls == "TCombobox":
                # a list a person can only pick from: one of its entries
                # (matched without regard to case), as a pick would set it
                try:
                    fixed = "readonly" in str(w.cget("state"))
                    choices = [str(v) for v in w.tk.splitlist(
                        w.cget("values"))]
                except tk.TclError:
                    continue
                if not fixed or not choices:
                    continue
                said = str(value).strip()
                pick = next((v for v in choices if v == said), None) or \
                    next((v for v in choices
                          if v.casefold() == said.casefold()), None)
                if pick is None:
                    raise AgentError("%r takes one of %s." % (key, choices))
                value = pick
        if isinstance(obj, tk.BooleanVar):
            obj.set(bool(value))
        elif isinstance(obj, tk.IntVar):
            obj.set(int(value))
        elif isinstance(obj, tk.DoubleVar):
            obj.set(float(value))
        else:
            text = value if isinstance(value, str) else (
                "%.12g" % value if isinstance(value, float) else str(value))
            obj.set(text)
        for w in widgets:
            try:
                if w.winfo_class() == "TCombobox":
                    w.event_generate("<<ComboboxSelected>>")
                elif w.winfo_class() in ("TEntry", "Entry", "TSpinbox",
                                         "Spinbox"):
                    w.event_generate("<FocusOut>")
            except tk.TclError:
                pass

    def _agent_control_write(self, name, value):
        """A field, list or toggle found by its on-screen label ("label @
        where"), set as typed or clicked. For controls that hold no
        persisted setting; the value is as the control shows it (its label
        says the unit). "label #n @ where" is the n-th of a row of like
        cells sharing the label (a measured diameter per line)."""
        text, _, where = str(name).partition("@")
        tm = gui_catalog.TABLE_CELL_RE.match(text.strip())
        if tm:
            got = self._agent_table_target(tm, where)
            if got is not None:
                return self._agent_widget_write(*got, value=value)
        m = gui_catalog.CELL_RE.match(text.strip())
        cell = int(m.group(2)) if m else None
        if m:
            text = m.group(1)
        q, w = _norm(text), _norm(where)
        if cell is None:
            # a field of the side panel open now that keeps no setting (an
            # edit's Time or its g-code box): built when its tool was
            # pressed, so the finder never indexed it. The panel in front
            # comes first, as a person types into the form they opened
            mine = [(f_label, f_where, wdg) for f_label, f_where, key, wdg
                    in self._agent_open_form_controls()
                    if not key and _norm(f_label) == q
                    and (not w or w in _norm(f_where))]
            if len(mine) == 1:
                return self._agent_widget_write(mine[0][2], mine[0][0],
                                                mine[0][1], value=value)
        hits = [h for h, _k in self._agent_hits()
                if _norm(h.label) == q and (not w or w in _norm(h.where))
                and h.widget is not None]
        if not hits:
            raise AgentError("No control is labelled %r either." % text.strip())
        if len({h.where for h in hits}) > 1:
            raise AgentError("%r is on several panels; add \"@ where\": %s"
                             % (text.strip(), "; ".join(sorted(
                                 {h.where for h in hits}))))
        h = hits[0]
        if h.blocked:
            raise AgentError("%r %s." % (h.label, h.blocked))
        for step in h.reveal:
            try:
                step()
            except tk.TclError:
                pass
        if h.reveal:
            # revealing may build the panel afresh (Calibrate's Measurements):
            # the control to type into is the one now shown
            self.root.update_idletasks()
            shown = []
            for h2, _k in self._agent_hits():
                if _norm(h2.label) == q and h2.where == h.where \
                        and h2.widget is not None:
                    try:
                        if h2.widget.winfo_viewable():
                            shown.append(h2)
                    except tk.TclError:
                        pass
            if shown:
                h = shown[0]
        wdg = h.widget
        if cell is not None:
            cells = gui_catalog.like_cells(wdg)
            if not cells:
                raise AgentError("%r is a single field, not a row of cells: "
                                 "name it without #%d." % (h.label, cell))
            if not 1 <= cell <= len(cells):
                raise AgentError("%r has cells #1 to #%d." % (h.label,
                                                               len(cells)))
            wdg = cells[cell - 1]
            try:
                shown = wdg.winfo_viewable()
            except tk.TclError:
                shown = True
            if not shown:
                raise AgentError("%r #%d is not shown (this print has "
                                 "fewer lines)." % (h.label, cell))
        return self._agent_widget_write(
            wdg, h.label if cell is None else "%s #%d" % (h.label, cell),
            h.where, value=value)

    def _agent_tables(self, where=""):
        """[(finder hit, table)]: every measurement table in a form the
        finder indexes, each with a hit of its form (its where, how to
        open it); a form's second table (Fusion's walls) by its first's."""
        out, seen = [], set()
        for h, _k in self._agent_hits():
            t = getattr(h.widget, "master", None)
            if t is None or not gui_catalog._is_table(t) or \
                    (where and where not in _norm(h.where)):
                continue
            for t2 in gui_catalog.form_tables(t):
                if str(t2) not in seen:
                    seen.add(str(t2))
                    out.append((h, t2))
        return out

    def _agent_table_target(self, m, where):
        """(Entry, its name, where) for a measurement table's cell named
        "label #row" or "caption #row.reading" (`gui_catalog.table_cell`),
        its form shown first; None when no table has that column."""
        label, row = _norm(m.group(1)), int(m.group(2))
        reading = int(m.group(3)) if m.group(3) else None
        w = _norm(where)

        def find():
            seen, out = set(), []
            for h, t in self._agent_tables(w):
                if str(t) in seen:
                    continue
                seen.add(str(t))
                cols = gui_catalog.table_columns(t)
                for name, col in cols.items():
                    cap, dot, n = name.rpartition(" .")
                    if dot and n.isdigit():
                        hit = reading is not None and _norm(cap) == label \
                            and int(n) == reading
                    else:
                        hit = reading is None and _norm(name) == label
                    if hit:
                        out.append((h, col, cols))
            return out
        found = find()
        if not found:
            return None
        if len({f[0].where for f in found}) > 1:
            raise AgentError("%r is in tables on several panels; add "
                             "\"@ where\": %s" % (m.group(1).strip(), "; ".join(
                                 sorted({f[0].where for f in found}))))
        h = found[0][0]
        if h.blocked:
            raise AgentError("%r %s." % (m.group(1).strip(), h.blocked))
        if h.reveal:
            for step in h.reveal:
                try:
                    step()
                except tk.TclError:
                    pass
            # the form may be built afresh: find the column again
            self.root.update_idletasks()
            found = find() or found
        h, col, cols = found[0]
        name = gui_catalog.table_cell_label(m.group(1).strip(), row, reading)
        if not 1 <= row <= len(col):
            more, todo = "", [h.widget.master.master]
            while todo and not more:
                b = todo.pop()
                try:
                    todo.extend(b.winfo_children())
                    if b.winfo_class() in ("TButton", "Button") and \
                            _norm(b.cget("text")).startswith("add"):
                        more = " Press %r for another." % str(b.cget("text"))
                except tk.TclError:
                    continue
            raise AgentError("%r: this table shows rows #1 to #%d.%s"
                             % (name, len(col), more))
        return col[row - 1], name, h.where

    def _agent_widget_write(self, wdg, label, where, value):
        """Type or click `value` into control `wdg` as a person would."""
        cls = wdg.winfo_class()
        if "disabled" in str(wdg.cget("state") if cls not in (
                "Frame", "TFrame", "Canvas") else ""):
            raise AgentError("%r is greyed." % label)
        var = None
        for opt in ("textvariable", "variable"):
            try:
                n = str(wdg.cget(opt))
            except (tk.TclError, AttributeError):
                continue
            if n:
                # the variable by its name, never a new tk.Variable of that
                # name: dropped, a Variable unsets its Tcl variable, which
                # emptied the field (a ttk entry shows an unset variable as
                # "") after the reply said it held the value
                var = _NamedVar(self.root, n)
                break
        row = {"control": label, "where": where}
        if cls == "Text":
            row["from"] = wdg.get("1.0", "end-1c")
            self._agent_fill(wdg, value if isinstance(value, str) else
                             "\n".join(map(str, value))
                             if isinstance(value, (list, tuple))
                             else str(value))
            row["now"] = wdg.get("1.0", "end-1c")
            return row
        if cls in ("TCheckbutton", "Checkbutton"):
            want = bool(value)
            if var is not None and str(var.get()) in ("1", "True", "true") \
                    != want:
                wdg.invoke()
        elif cls in ("TRadiobutton", "Radiobutton"):
            wdg.invoke()
        elif var is not None:
            if cls == "TCombobox" and "readonly" in str(wdg.cget("state")):
                # a closed list: a person can only pick one of its entries
                opts = [str(o) for o in wdg.cget("values")]
                pick = [o for o in opts if _norm(o) == _norm(str(value))]
                if opts and not pick:
                    raise AgentError("%r is one of: %s." % (
                        label, ", ".join(opts)))
                if pick:
                    value = pick[0]
            row["from"] = var.get()
            var.set(value if isinstance(value, str) else
                    ("%.12g" % value if isinstance(value, float)
                     else str(value)))
            try:
                if cls == "TCombobox":
                    wdg.event_generate("<<ComboboxSelected>>")
                else:
                    wdg.event_generate("<FocusOut>")
            except tk.TclError:
                pass
        else:
            raise AgentError("%r cannot be set." % label)
        row["_var"] = var
        return row

    def _agent_set_needs_window(self, items, state, cat):
        """True when a setting in `items` lives in the G-code window and
        that window does not yet hold its g-code, or is regenerating."""
        model = getattr(self, "_gce_model_now", None)
        if model is not None and model() is not None \
                and not self._agent_gce_busy():
            return False
        for name, _value in items:
            try:
                key = self._agent_resolve(name, state, cat)
            except AgentError:
                continue
            if self._agent_table_key(key) is not None or str(
                    (cat.get(key) or {}).get("where") or "").startswith(
                        "G-code window"):
                return True
        return False

    def _agent_do_set(self, p):
        """`settings`: {name or label: value}, in order. Values are in the
        setting's own unit (the catalog's), as the feed reports them."""
        items = p.get("settings")
        if isinstance(items, dict):
            items = list(items.items())
        elif isinstance(items, list):
            items = [(d.get("name"), d.get("value")) for d in items]
        else:
            raise AgentError("settings: give {name: value}.")
        if getattr(self, "proc", None) is not None:
            raise AgentError("MEWracle is generating; wait for it to finish.")
        state, cat = self._agent_vocab()
        if not p.get("_window_ready") and self._agent_set_needs_window(
                items, state, cat):
            # a person types a G-code window setting on that window, once
            # it holds its g-code: written sooner, the window's first text
            # lands after it and Undo has no step for it
            return self._agent_gce_ready(
                lambda: self._agent_do_set(dict(p, _window_ready=True)),
                "the G-code window")
        before = dict(state)
        done, errors, table, controls = [], [], False, []
        for name, value in items:
            try:
                key = self._agent_resolve(name, state, cat)
            except AgentError as exc:
                # not a setting: a control the app keeps no setting for (the
                # Fiber target's typed target), by its on-screen label
                try:
                    controls.append(self._agent_control_write(name, value))
                except AgentError as exc2:
                    errors.append({"name": name, "error": "%s %s" % (
                        exc, exc2)})
                continue
            where = self._agent_table_key(key)
            try:
                if where is not None:
                    table = True
                    err = self._agent_cell_write(*where, value)
                    if err:
                        errors.append({"name": key, "error": err})
                        continue
                else:
                    self._agent_var_write(key, value)
                done.append(key)
            except AgentError as exc:
                errors.append({"name": key, "error": str(exc)})
        if table:
            self._gce_params_close()        # Done: the design regenerates

        def reply():
            state2, cat2 = self._agent_vocab()
            changed = []
            for k in done:
                row = self._agent_row(k, state2, cat2)
                row["from"] = _json_safe(before.get(k))
                changed.append(row)
            followers = []
            moved, unseen = self._agent_reported(
                [k for k, v in state2.items()
                 if k not in done and before.get(k) != v])
            for k in moved:
                row = self._agent_row(k, state2, cat2)
                row["from"] = _json_safe(before.get(k))
                followers.append(row)
            out = {"changed": changed, "followers": followers,
                   "errors": errors}
            if unseen:
                out["unreported"] = unseen
            if controls:
                for c in controls:
                    try:
                        c["now"] = str(c.pop("_var").get())
                    except (KeyError, tk.TclError):
                        c.pop("_var", None)
                out["controls"] = controls
            out.update(self._agent_summary())
            out["dialogs"] = self._agent_said()
            return out
        return self._agent_settle(reply, what="the change")

    # ------------------------------------------------------------------ #
    # run a command
    # ------------------------------------------------------------------ #
    COMMANDS = {
        "generate": "Build the design's outputs (g-code, deposited fibers) "
                    "from the page Generate targets; waits for it.",
        "press": "Press a control by its on-screen label (args: label, "
                 "optional where): a button, a ribbon tool, a menu entry "
                 "by its path such as 'New scaffold > Beside the last one', "
                 "a table row's button as 'Remove row #3'. A tool that "
                 "opens a form opens it first. `path` (a file, or a list "
                 "of files) and `text` answer the file or name dialog the "
                 "press opens; the reply says if one went unused.",
        "undo": "The G-code window's Undo.",
        "redo": "The G-code window's Redo.",
    }

    def _agent_do_command(self, p):
        name = str(p.get("name") or "").strip().lower()
        args = p.get("args") or {}
        if name == "generate":
            return self._agent_generate(args)
        if name == "press":
            return self._agent_press(args)
        if name in ("undo", "redo"):
            return self._agent_undo_redo(name)
        out = self._agent_cmd(name, args)
        if out is not None:
            return out
        raise AgentError("Unknown command %r. Commands: %s." % (
            name, ", ".join(sorted(self.agent_commands()))))

    def _agent_undo_redo(self, name):
        """The G-code window's Undo or Redo: its title-row arrows and
        Ctrl+Z / Ctrl+Y all run `_gce_undo` / `_gce_redo` (which the
        feed reports), the window shown first as a person sees it."""
        gce = getattr(self, "gce", None)
        if gce is None:
            raise AgentError("The G-code window has not opened yet.")
        st = {}

        def go():
            land = getattr(self, "_gw_fresh_landed", None)
            if land is not None:
                land()        # as `_gce_undo` does first: Undo's history
            waiting = bool(getattr(self, "_gce_pending_design", None)) and \
                getattr(self, "_gce_d_base_state", None) is not None
            can = (waiting or gce.can_undo()) if name == "undo" \
                else gce.can_redo()
            if not can:
                raise AgentError("Nothing to %s in the G-code window."
                                 % name)
            st["before"], _cat = self._agent_vocab()
            self.root.after_idle(self._gce_undo if name == "undo"
                                 else self._gce_redo)
            return self._agent_settle(reply, what="the " + name)

        def reply():
            before = st["before"]
            state2, cat2 = self._agent_vocab()
            moved, unseen = self._agent_reported(
                [k for k, v in state2.items() if before.get(k) != v])
            changed = []
            for k in moved:
                row = self._agent_row(k, state2, cat2)
                row["from"] = _json_safe(before.get(k))
                changed.append(row)
            out = {"command": name, "changed": changed}
            if unseen:
                out["unreported"] = unseen
            out.update(self._agent_summary())
            out["dialogs"] = self._agent_said()
            return out
        if self._cat_view()[0] not in ("gcode", "calibration"):
            self._nav_select("gcode")         # Undo lives in its title row
            return self._agent_settle(go, 1.0, what="the G-code window")
        return self._agent_settle(go, 0.0, what="the G-code window")

    # -- generate ------------------------------------------------------------ #
    def _history_on_run_start(self, mode, args):
        self._agent_run_status = None
        return super()._history_on_run_start(mode, args)

    def _history_on_run_finish(self, status, exit_code):
        self._agent_run_status = (status, exit_code)
        return super()._history_on_run_finish(status, exit_code)

    def _refuse(self, text, log=True):
        self._agent_refused = text
        return super()._refuse(text, log)

    def _agent_generate(self, args):
        if getattr(self, "proc", None) is not None:
            raise AgentError("MEWracle is already generating.")
        self._agent_refused = None
        self._agent_run_status = None
        # an open Parameters table keeps its staged edits until Done
        try:
            if self._gce_params_shown():
                self._gce_params_close()
        except Exception:  # noqa: BLE001
            pass
        mode = self._active_mode()
        t0 = time.monotonic()
        state = {"phase": "text" if mode == "gcode" else "run",
                 "since": t0}

        def text_ready():
            try:
                return bool(self.gce.get_text().strip())
            except Exception:  # noqa: BLE001
                return True

        def on_cancel():
            # the client cancelled: the run stops as the app's own Cancel
            # stops it (its outputs deleted); one not yet started never is
            state["cancel"] = True
            if getattr(self, "proc", None) is not None:
                self.cancel()

        def poll():
            if state.get("cancel"):
                if state["phase"] in ("text", "run"):
                    return {"command": "generate", "started": False,
                            "outcome": "cancelled"}
                if state["phase"] == "start" and \
                        getattr(self, "proc", None) is not None:
                    self.cancel()            # it started as it was cancelled
            if state["phase"] == "text":
                # the page writes its text when it first opens (and
                # regenerates after a change): Generate reads that text
                if self._cat_view()[0] not in ("gcode", "calibration"):
                    self._nav_select("gcode")
                if not text_ready() and time.monotonic() - t0 < 60:
                    return _PENDING
                state["phase"] = "run"
            if state["phase"] == "run":
                self.run()
                state["phase"] = "start"
                state["since"] = time.monotonic()
                return _PENDING
            if state["phase"] == "start":
                if getattr(self, "proc", None) is not None:
                    state["phase"] = "wait"
                    return _PENDING
                if self._agent_run_status is not None:
                    state["phase"] = "done"
                elif self._agent_refused or self._QUIET_said_refusal():
                    return self._agent_generated(False)
                elif time.monotonic() - state["since"] < 8:
                    return _PENDING      # Calibrate starts a moment late
                else:
                    return self._agent_generated(False)
            if state["phase"] == "wait":
                if getattr(self, "proc", None) is not None:
                    return _PENDING
                state["phase"] = "done"
                state["since"] = time.monotonic()
            if state["phase"] == "done":
                # the result's own after-jobs (the viewer, the history row)
                if time.monotonic() - state["since"] < 0.8:
                    return _PENDING
                out = self._agent_generated(True)
                if state.get("cancel"):
                    out["outcome"] = "cancelled"
                return out
            return _PENDING
        return _Wait(poll, self.AGENT_GENERATE_S, "generate",
                     on_cancel=on_cancel)

    @staticmethod
    def _QUIET_said_refusal():
        return any(d.get("dialog") in ("showerror", "showwarning")
                   for d in _QUIET["said"])

    def _agent_generated(self, started):
        status = self._agent_run_status
        out = {"command": "generate", "started": bool(started)}
        if not started:
            out["outcome"] = "refused"
            out["error"] = self._agent_refused or "Generate did not start."
        else:
            out["outcome"] = (status[0] if status else "ok")
            if status and status[1] is not None:
                out["exit_code"] = status[1]
        files = []
        if out["outcome"] == "ok":
            for kind, attr in (("gcode", "last_gcode"), ("stl", "last_stl"),
                               ("depo", "last_depo")):
                path = getattr(self, attr, None)
                if path and os.path.isfile(path):
                    files.append({"kind": kind, "file": path,
                                  "bytes": os.path.getsize(path),
                                  "sha256": _sha256(path)})
        out["outputs"] = files
        out["checks"] = self._agent_checks()
        out.update({k: v for k, v in self._agent_summary().items()
                    if k not in ("outputs",)})
        out["dialogs"] = self._agent_said()
        return out

    def _agent_checks(self):
        """The app's own checks on the design: each G-code window
        scaffold's print speed against its critical translation speed
        (below it the jet coils and the diameter law does not hold), and
        the fiber diameter it prints."""
        checks = []
        try:
            status = self.status.get()
            checks.append({"name": "status", "label": "Status line",
                           "value": status, "status": "info"})
        except (AttributeError, tk.TclError):
            pass
        for i, v in enumerate(getattr(self, "gce_scaf_vars", ()) or ()):
            if i >= int(self.gce_s_count.get() or 0):
                break
            n = i + 1
            try:
                speed = float(v["speed"].get())
                if v.get("speed_unit") is not None and \
                        v["speed_unit"].get() == "× CTS":
                    cts, _src = v["speed"]._cts_current()
                    speed = float(v["speed_ratio"].get()) * 60.0 * cts
            except (KeyError, ValueError, TypeError, AttributeError,
                    tk.TclError):
                speed = None
            try:
                cts, src = v["speed"]._cts_current()
            except (KeyError, AttributeError, TypeError):
                cts, src = None, None
            if speed and cts:
                ratio = speed / (60.0 * cts)
                checks.append({
                    "name": "s%d.speed_over_cts" % n,
                    "label": "Scaffold %d print speed / CTS" % n,
                    "value": round(ratio, 4), "unit": "x CTS",
                    "status": "ok" if ratio >= 1.0 else "fail",
                    "detail": "speed %.6g mm/min, %s CTS %.6g mm/min" % (
                        speed, src or "", cts * 60.0)})
            try:
                d = float(v["diameter"].get())
                checks.append({"name": "s%d.fiber_diameter" % n,
                               "label": "Scaffold %d fiber diameter" % n,
                               "value": d, "unit": "mm", "status": "info"})
            except (KeyError, ValueError, TypeError, tk.TclError):
                pass
        return checks

    # -- press --------------------------------------------------------------- #
    def _agent_controls(self):
        """[(label, where, widget, menu entry or None)]: every control a
        press can name, by the catalog's names."""
        if getattr(self, "_cat_trails", None) is None:
            self._agent_vocab()            # builds the panel names it reads
        try:
            from gui_gcode_cad import ToolButton
        except Exception:  # noqa: BLE001
            ToolButton = ()
        out = []
        tops = [self.root]
        todo = list(tops)
        seen = 0
        while todo and seen < 60000:
            w = todo.pop()
            seen += 1
            try:
                kids = w.winfo_children()
            except tk.TclError:
                continue
            if ToolButton and isinstance(w, ToolButton):
                try:
                    cap = " ".join(str(w._text.cget("text")).split())
                    where = self._cat_panel(w)
                except tk.TclError:
                    continue
                out.append((cap, where, w, None))
                menu = w._menu
                if menu is not None:
                    out.append((cap, where, w, ("menu", menu)))
                continue                  # its own labels are not controls
            todo.extend(kids)
            try:
                cls = w.winfo_class()
            except tk.TclError:
                continue
            if cls not in _PRESS_CLASSES:
                continue
            try:
                label, where, _h = self._cat_name(w)
            except (tk.TclError, AttributeError):
                continue
            if label:
                out.append((" ".join(str(label).split()), where, w, None))
        more = (getattr(self, "_nav_btns", None) or {}).get("more")
        menu = getattr(self, "_nav_more_menu", None)
        if more is not None and menu is not None:
            out.append(("More", "Top row", more, ("menu", menu)))
        return out

    @staticmethod
    def _agent_tool_head(w):
        """A ribbon tool's name above the value it shows ("type" for
        "Type\\nCTS (plate)"), normalised; "" for a one-line caption."""
        try:
            text = str(w._text.cget("text"))
        except (AttributeError, tk.TclError):
            return ""
        first, nl, _rest = text.partition("\n")
        return _norm(first) if nl else ""

    @staticmethod
    def _agent_menu_entries(menu, head):
        """[(path, menu, index)] of a menu's command entries, cascades
        walked, each named "head > cascade > entry"."""
        out = []
        try:
            last = menu.index("end")
        except tk.TclError:
            return out
        if last is None:
            return out
        for i in range(last + 1):
            try:
                kind = menu.type(i)
                if kind in ("separator", "tearoff"):
                    continue
                label = " ".join(str(menu.entrycget(i, "label")).split())
            except tk.TclError:
                continue
            path = "%s > %s" % (head, label)
            if kind == "cascade":
                try:
                    sub = menu.nametowidget(menu.entrycget(i, "menu"))
                except (tk.TclError, KeyError):
                    continue
                out.extend(_AgentMixin._agent_menu_entries(sub, path))
            else:
                state = str(menu.entrycget(i, "state"))
                out.append((path, menu, i, state))
        return out

    def _agent_press(self, args):
        label = str(args.get("label") or "").strip()
        menu = args.get("menu")
        if isinstance(menu, (list, tuple)) and menu:
            # a reported menu press: {"menu": [opener, ..., entry]}
            label = " > ".join(str(m) for m in menu)
        if not label:
            raise AgentError("press needs a label.")
        where = _norm(args.get("where") or "")
        q = _norm(label)
        q_open, _sep, q_rest = q.partition(" > ")
        found, bare = [], []
        for cap, w_where, w, menu in self._agent_controls():
            if menu is None:
                if _norm(cap) == q:
                    found.append((cap, w_where, w, None))
                continue
            # a tool that shows its value under its name ("Type" over "CTS
            # (plate)", "Collector" over "Plate (3-axis)") is named by its
            # caption as it reads now, by its name alone, or by its caption
            # as it read when the feed reported the press
            head = self._agent_tool_head(w)
            opener = (_norm(cap) == q_open or (head and (
                q_open == head or q_open.startswith(head + " "))))
            m = None
            if opener or not q_rest:
                m = menu[1]() if callable(menu[1]) else menu[1]
            if m is None:
                continue
            for path, mm, idx, state in self._agent_menu_entries(m, cap):
                p_rest = _norm(path).partition(" > ")[2]
                if opener and q_rest and p_rest == q_rest:
                    found.append((path, w_where, w, (mm, idx, state)))
                elif not q_rest and p_rest.rpartition(" > ")[2] == q:
                    # an entry named by its own words alone
                    bare.append((path, w_where, w, (mm, idx, state)))
        if not found:
            paths = sorted({b[0] for b in bare
                            if not where or where in _norm(b[1])})
            if len(paths) > 1:
                raise AgentError("%r is an entry of %d menus; name it by "
                                 "its path: %s" % (label, len(paths),
                                                   "; ".join(paths)))
            found = bare
        if where:
            found = [f for f in found if where in _norm(f[1])]
        tm = gui_catalog.TABLE_CELL_RE.match(label)
        if not found and tm and not tm.group(3):
            # a measurement table's row button: "Remove row #3"
            want, n, seen = _norm(tm.group(1)), int(tm.group(2)), set()
            for h, t in self._agent_tables(where):
                if str(t) in seen:
                    continue
                seen.add(str(t))
                for bname, col in gui_catalog.table_buttons(t).items():
                    if _norm(bname) != want:
                        continue
                    if not 1 <= n <= len(col):
                        raise AgentError("%r: this table shows rows #1 to "
                                         "#%d." % (label, len(col)))
                    found.append(("%s #%d" % (bname, n), h.where,
                                  col[n - 1], None))
        if not found and " > " in q:
            # a button of a list's row, named by its row: "probe lines >
            # Use here" (My library's entries each have one)
            row_q, _s, btn_q = q.rpartition(" > ")
            twins = [(cap, w_where, w) for cap, w_where, w, menu
                     in self._agent_controls()
                     if menu is None and _norm(cap) == btn_q
                     and (not where or where in _norm(w_where))
                     and self._agent_laid_out(w)]
            titles = self._agent_row_titles([t[2] for t in twins]) or ()
            found = [("%s > %s" % (ti, cap), w_where, w, None)
                     for (cap, w_where, w), ti in zip(twins, titles)
                     if _norm(ti) == row_q]
        if not found:
            raise AgentError(
                "No control is labelled %r%s. list_features finds "
                "controls by name." % (label, " in %r" % args.get("where")
                                       if where else ""))

        shown = [f for f in found if self._agent_on_screen(f[2], f[1])]
        if not shown and len(found) > 1:
            # nothing is drawn (a hidden MEWracle, or another page shown):
            # take the control the window would show, not a twin in a
            # mode that is put away (Calibrate's own Stabilization
            # scaffold beside Design's), by its fewest unplaced parents
            least = min(self._agent_unplaced(f[2]) for f in found)
            found = [f for f in found
                     if self._agent_unplaced(f[2]) == least]
        pick = shown or found
        places = sorted({f[1] for f in pick})
        if len(places) > 1:
            raise AgentError("%r is on %d panels; say which with where: %s"
                             % (label, len(places), "; ".join(places)))
        if len(pick) > 1 and all(f[3] is None for f in pick):
            # one button on each row of a list: the agent names the row
            titles = self._agent_row_titles([f[2] for f in pick])
            if titles:
                raise AgentError("%r is on %d rows; name the row: %s" % (
                    label, len(pick), "; ".join(
                        "%s > %s" % (t, pick[0][0]) for t in titles)))
        name, panel, w, entry = pick[0]
        why = _NOT_DRIVEN.get(_norm(name).rpartition(" > ")[2])
        if why:
            raise AgentError("%r is not driven over the MCP: %s" % (name, why))
        if not shown:
            self._agent_show_page_of(w, panel)
            if entry is None:
                w = self._agent_reveal(w, name, panel)
        # a greyed tool greys its menu too: the window cannot open it
        if getattr(w, "_enabled", True) is False:
            raise AgentError("%r is greyed%s" % (
                name, (": " + str(w._why)) if getattr(w, "_why", None)
                else "."))
        if entry is None:
            # a tool that only opens a menu: a click shows the menu and does
            # nothing more, so the agent names the entry instead
            opens = self._agent_menu_of(w)
            if opens is not None:
                paths = [e[0] for e in self._agent_menu_entries(opens, name)
                         if e[3] != "disabled"]
                raise AgentError("%r opens a menu; press one of its "
                                 "entries: %s." % (name, "; ".join(paths)))
        if entry is not None:
            menu, idx, state = entry
            if state == "disabled":
                raise AgentError("%r is greyed." % name)
            act = lambda: menu.invoke(idx)  # noqa: E731
        else:
            try:
                if "disabled" in str(w.cget("state")):
                    raise AgentError("%r is greyed." % name)
            except tk.TclError:
                pass
            act = w.invoke
        st = {}

        answer = {k: args[k] for k in ("path", "text")
                  if args.get(k) not in (None, "")}
        if "path" in answer and not isinstance(answer["path"], (list, tuple)):
            answer["path"] = os.path.abspath(str(answer["path"]))

        def go():
            _QUIET["answer"] = dict(answer)
            st["tops"] = set(str(t) for t in self._agent_toplevels())
            st["view0"] = self._cat_view()[0]
            st["before"], _cat = self._agent_vocab()
            st["near"] = self._agent_near(w)
            st["texts"] = self._agent_texts(st["near"])
            st["sum0"] = self._agent_summary()
            st["doc0"] = self._agent_doc_mark()
            st["focus0"] = self._agent_focus()
            st["form0"] = self._agent_form_mark()
            # run after this call returns: a press that opens a modal box
            # runs its own event loop, and later calls must still be served
            self.root.after_idle(act)
            return self._agent_settle(reply, what="the press")

        def reply():
            left = _QUIET["answer"]
            if "text" in left and self._agent_type_into(
                    st["focus0"], left["text"]):
                # no name prompt: the press put the caret in a box of its
                # own (Paste g-code's lines), which takes the text instead;
                # the reply waits for what the box does with it
                left.pop("text")
                return self._agent_settle(reply, what="the press")
            unused = sorted(left)
            _QUIET["answer"] = {}
            tops, view0, before = st["tops"], st["view0"], st["before"]
            out = {"command": "press", "label": name, "where": panel}
            if unused:
                out["unused"] = ["%s: no %s opened" % (
                    k, "file dialog" if k == "path" else "name prompt")
                    for k in unused]
            opened = [t for t in self._agent_toplevels()
                      if str(t) not in tops]
            if opened:
                out["opened"] = [self._agent_top_title(t) for t in opened]
            if self._cat_view()[0] != view0:
                out["view_changed"] = True
            # what the press changed (Apply's speed, a tool's defaults)
            state2, cat2 = self._agent_vocab()
            changed = []
            moved, unseen = self._agent_reported(
                [k for k, v in state2.items() if before.get(k) != v])
            for k in moved:
                row = self._agent_row(k, state2, cat2)
                row["from"] = _json_safe(before.get(k))
                changed.append(row)
            out["changed"] = changed
            if unseen:
                out["unreported"] = unseen
            # what the panel says back (Check's or Compute's result line, a
            # refusal under the button): its texts the press changed
            texts = st["texts"]
            says = [t for k, t in self._agent_texts(st["near"]).items()
                    if t and texts.get(k) != t]
            if says:
                out["says"] = says[:8]
            summary = self._agent_summary()
            out.update(summary)
            out["dialogs"] = self._agent_said()
            form = self._agent_form_mark()
            if form != st["form0"] and form:
                # a panel opened in the G-code window's side (My library,
                # an edit's form): its fields, as change_settings takes them
                fields = [f[0] for f in
                          self._agent_open_form_controls(windows=False)]
                out["form_opened"] = {"where": self._agent_form_where(),
                                      "fields": fields[:20]}
            doc = self._agent_doc_mark()
            if doc != st["doc0"] and doc is not None:
                # an edit (a stitch, an insert, a transform) moves no
                # setting: say the G-code window's text moved, and by what
                out["gcode_text"] = self._agent_doc_line()
            if not (changed or unseen or opened or says or out["dialogs"]
                    or out.get("view_changed") or out.get("unused")
                    or summary != st["sum0"] or doc != st["doc0"]
                    or form != st["form0"]):
                # nothing a reply can show moved: say so, rather than an
                # empty `changed` the agent reads as done
                out["nothing_changed"] = (
                    "No setting, page, window, text, design or status "
                    "line changed. If the press should have done "
                    "something, the control may need a selection or "
                    "another setting first (list_features shows what it "
                    "needs).")
            return out
        if not shown or self._agent_gce_busy():
            # a page just shown builds and draws first, as a person waits
            return self._agent_settle(go, 1.0 if not shown else 0.0,
                                      what="the page")
        return go()

    def _agent_focus(self):
        """The widget the app last gave the keyboard to (`_hook_focus`: a
        hidden MEWracle's window never has it, so Tk keeps no record), or
        None."""
        w = _QUIET.get("focus")
        try:
            return w if w is not None and w.winfo_exists() else None
        except tk.TclError:
            return None

    def _agent_type_into(self, was, text):
        """Put `text` in the text box a press moved the caret to, as typed
        there (its earlier contents replaced); True if there was one."""
        w = self._agent_focus()
        if w is None or w is was:
            return False
        try:
            if w.winfo_class() not in ("Text", "Entry", "TEntry"):
                return False
            self._agent_fill(w, str(text))
        except tk.TclError:
            return False
        return True

    def _agent_fill(self, w, text):
        """Replace what text box or entry `w` holds with `text`, as typed:
        its change and key-release handlers run."""
        if w.winfo_class() == "Text":
            w.delete("1.0", "end")
            w.insert("1.0", text)
        else:
            w.delete(0, "end")
            w.insert(0, text)
        w.event_generate("<<Modified>>")
        # a box that reads itself on a key release: Tk sends a made-up key
        # event only to the window with the keyboard, which a hidden
        # MEWracle never is, so its own binding is run instead
        script = w.bind("<KeyRelease>")
        if script:
            # each %-field as a key release names it: the widget, the event
            # type (3, KeyRelease), no key, and 0 for numbers
            sub = {"W": str(w), "T": "3", "A": "{}", "K": "{}", "%": "%"}
            w.tk.eval("catch {%s}" % re.sub(
                r"%(.)", lambda m: sub.get(m.group(1), "0"), script))

    def _agent_doc_line(self):
        """The G-code window's text in a line: its lines and its edits."""
        try:
            m = self._gce_model_now()
            n = len(self.gce.get_text().splitlines())
            k = sum(1 for c in m.changes if getattr(c, "on", True))
        except Exception:  # noqa: BLE001
            return "changed"
        return ("changed: %d lines, %d edit%s on" % (n, k,
                                                     "" if k == 1 else "s"))

    def _agent_doc_mark(self):
        """What the G-code window holds, as a mark that moves with any edit
        (its text's length and its edits), or None."""
        try:
            m = self._gce_model_now() if hasattr(self, "_gce_model_now") \
                else None
        except Exception:  # noqa: BLE001
            m = None
        if m is None:
            return None
        try:
            return (id(m), len(m.base_text or ""), len(m.changes),
                    tuple((c.id, getattr(c, "on", True))
                          for c in m.changes), len(m.pieces))
        except (AttributeError, TypeError):
            return id(m)

    def _agent_menu_of(self, w):
        """The menu a click on `w` posts instead of acting (a ribbon tool
        with a menu, the top row's More, a menu button), or None."""
        m = getattr(w, "_menu", None)
        if m is None and w is (getattr(self, "_nav_btns", None) or {}).get(
                "more"):
            m = getattr(self, "_nav_more_menu", None)
        if m is None:
            try:
                if w.winfo_class() in ("TMenubutton", "Menubutton") and \
                        str(w.cget("menu")):
                    m = w.nametowidget(str(w.cget("menu")))
            except (tk.TclError, KeyError):
                m = None
        if callable(m) and not isinstance(m, tk.Misc):
            m = m()
        return m

    def _agent_reveal(self, w, name, panel):
        """Open the form or card control `w` sits in (Calibrate's
        Measurements, a closed card), as a person opens it before pressing
        what is inside, by the finder's own steps to it; returns the control
        as shown (a form may be built afresh)."""
        try:
            if w.winfo_viewable():
                return w
        except tk.TclError:
            return w
        hits = [h for h, _k in self._agent_hits() if h.widget is not None]
        h = next((h for h in hits if h.widget is w), None)
        if h is None:
            # the button itself unindexed: a field of the same form is
            p = w.master
            for _ in range(4):
                h = next((h for h in hits
                          if str(h.widget).startswith(str(p) + ".")), None)
                if h is not None or p is None:
                    break
                p = p.master
        if h is None or not h.reveal:
            return w
        for step in h.reveal:
            try:
                step()
            except tk.TclError:
                pass
        self.root.update_idletasks()
        for cap, where, w2, menu in self._agent_controls():
            if menu is None and _norm(cap) == _norm(name) and where == panel:
                try:
                    if w2.winfo_viewable():
                        return w2
                except tk.TclError:
                    continue
        return w

    @staticmethod
    def _agent_near(w, up=4):
        """The panel around control `w`: its ancestor `up` levels up (the
        card or form a result line is written into), short of the root."""
        try:
            top = w.winfo_toplevel()
            for _ in range(up):
                parent = w.nametowidget(w.winfo_parent())
                if parent is top:
                    break
                w = parent
        except (tk.TclError, KeyError):
            pass
        return w

    @staticmethod
    def _agent_texts(panel, cap=4000):
        """{widget path: text} of the labels shown inside `panel`."""
        out, todo = {}, [panel]
        while todo and len(out) < cap:
            w = todo.pop()
            try:
                todo.extend(w.winfo_children())
                if w.winfo_class() in ("TLabel", "Label", "Message") \
                        and w.winfo_ismapped():
                    out[str(w)] = " ".join(str(w.cget("text")).split())
            except tk.TclError:
                continue
        return out

    def _agent_toplevels(self):
        out = []
        try:
            for w in self.root.winfo_children():
                if isinstance(w, tk.Toplevel) and w.winfo_exists():
                    out.append(w)
        except tk.TclError:
            pass
        return out

    @staticmethod
    def _agent_top_title(t):
        try:
            return t.title() or t.winfo_class()
        except tk.TclError:
            return "window"

    # ------------------------------------------------------------------ #
    # capture a view
    # ------------------------------------------------------------------ #
    def _agent_page_id(self, name):
        name = str(name or "").strip()
        labels = getattr(self, "_page_labels", {}) or {}
        if name in labels or name == "calibration":
            return name
        q = _norm(name)
        for pid, lab in labels.items():
            if _norm(lab) == q:
                return pid
        aliases = {"simulation": "view", "design": "gcode",
                   "g-code window": "gcode", "setup": "machine",
                   "calibrate": "calibration", "more": "history"}
        if q in aliases:
            return aliases[q]
        raise AgentError("No view %r. Views: %s." % (
            name, ", ".join("%s (%s)" % kv for kv in labels.items())))

    def _agent_do_capture(self, p):
        """A PNG of `view` (or of what is shown): the 3-D picture read back
        from VTK, the embedded viewer's own frame, or the window."""
        import gui_capture as cap
        import vtk_helpers
        aim = {k: p[k] for k in vtk_helpers.AIM_KEYS
               if p.get(k) not in (None, False, {}, [], "")}
        try:
            vtk_helpers.check_aim(aim)       # refuse before switching pages
        except ValueError as exc:
            raise AgentError("The camera did not move: %s." % exc)
        want = p.get("view")
        if want:
            pid = self._agent_page_id(want)
            if self._cat_view()[0] != pid:
                # Calibrate as the top row enters it, a mode of the G-code
                # window's page (`_nav_select` takes "calibration")
                self._nav_select(pid)
        max_px = int(p.get("max_px") or 1024)
        whole = bool(p.get("window"))
        if aim and whole:
            raise AgentError("The camera moves in a 3-D picture; window: "
                             "true pictures the whole window. Leave one out.")
        folder = os.path.join(tempfile.gettempdir(), "mewracle-agent",
                              "captures")
        os.makedirs(folder, exist_ok=True)
        self._agent_n += 1
        path = p.get("path") or os.path.join(
            folder, "%d-%03d.png" % (os.getpid(), self._agent_n))
        t0 = time.monotonic()
        st = {"snap": None, "aimed": None, "looking_at": None,
              "wsnap": None, "wgl": None}

        print_actor = self._agent_print_actor

        def aim_panel(panel, view):
            """Move an in-process 3-D picture's camera once, through the
            picture's own Fit, Reset view and view cube, then keep it there
            (a redraw restores the saved camera) and draw."""
            if not aim or st["aimed"] is not None:
                return
            cam = aim.get("camera")
            proj = cam.get("projection") if isinstance(cam, dict) else None
            if proj is not None and str(proj).lower() != (
                    "perspective" if vtk_helpers.prefer_perspective()
                    else "orthographic"):
                raise AgentError(
                    "The camera did not move: this picture's projection "
                    "follows Settings › Perspective, which is %s. Change "
                    "that setting, or leave projection out." % (
                        "on" if vtk_helpers.prefer_perspective() else "off"))
            fit = None
            if view in ("gcode", "calibration") and                     hasattr(self, "_view_fit"):
                fit = self._view_fit
            elif getattr(panel, "_state", None) and                     panel._state.get("paths"):
                def fit():
                    import numpy as np
                    panel.look_at(np.concatenate([
                        np.asarray(q, np.float64).reshape(-1, 3)
                        for q in panel._state["paths"]]))
            to_scene, _back = vtk_helpers.print_maps(print_actor(view))
            try:
                st["aimed"] = vtk_helpers.aim_camera(
                    panel._ren, aim, fit=fit, home=panel.reset_view,
                    cube=getattr(panel, "_cube", None), to_scene=to_scene)
            except ValueError as exc:
                raise AgentError("The camera did not move: %s." % exc)
            for step in ("_persp_sync", "_fit_clipping", "_save_camera"):
                try:
                    getattr(panel, step)()
                except Exception:  # noqa: BLE001 -- an older picture
                    pass
            try:
                panel._win.Render()
            except Exception:  # noqa: BLE001
                pass

        def save(img, source, camera=None):
            from PIL import Image
            if not isinstance(img, Image.Image):
                img = Image.open(img)
            img = img.convert("RGB")
            full = img.size
            img.thumbnail((max_px, max_px))
            img.save(path, "PNG")
            view, label = self._cat_view()
            out = {"file": path, "view": view, "label": label,
                   "source": source, "size": list(img.size),
                   "full_size": list(full)}
            if max_px > max(full):
                # the picture is the view as drawn on screen: never larger
                out["note"] = ("max_px %d is larger than the view, which "
                               "is drawn at %d x %d: the picture is that "
                               "size. For finer detail, aim closer (target "
                               "and distance) and take several."
                               % (max_px, full[0], full[1]))
            if aim:
                out["aimed"] = st["aimed"] or sorted(aim)
            if st["looking_at"] is not None:
                # the focal point as a point of the print, as `target` takes it
                out["looking_at"] = st["looking_at"]
            if camera:
                # one camera vocabulary with the feed: position, target,
                # up, fov_deg, projection, ortho_height
                from gui_feed import _cam_for_feed
                try:
                    out["camera"] = _cam_for_feed(camera)
                except (KeyError, TypeError):
                    pass
            return out

        def poll():
            view, _label = self._cat_view()
            if time.monotonic() - t0 < 0.5:
                return _PENDING              # a switched page draws first
            if view in ("gcode", "calibration") and \
                    self._agent_picture_busy() and \
                    time.monotonic() - t0 < self.AGENT_REGEN_S:
                return _PENDING              # the picture is catching up
            if st["snap"] is not None:
                got = self._agent_snaps.get(st["snap"])
                if got is None:
                    return _PENDING
                self._agent_snaps.pop(st["snap"], None)
                if got.get("error"):
                    raise AgentError("The camera did not move: %s."
                                     % got["error"])
                if got.get("aimed"):
                    st["aimed"] = got["aimed"]
                st["looking_at"] = got.get("looking_at")
                if got.get("ok") and os.path.isfile(got["path"]):
                    return save(got["path"], "viewer",
                                {k: got.get(k) for k in (
                                    "position", "focal_point", "view_up",
                                    "view_angle", "parallel",
                                    "parallel_scale")})
                st["snap"] = False           # fall back to the window
            if not whole:
                panel = self._cat_panel3d(view)
                if panel is None and view in ("gcode", "calibration") and \
                        time.monotonic() - t0 < 12:
                    return _PENDING          # its first visit builds it
                if panel is not None and not self._cat_drawn(panel) and \
                        time.monotonic() - t0 < 12:
                    return _PENDING
                if panel is not None:
                    aim_panel(panel, view)
                    try:
                        _to, back = vtk_helpers.print_maps(print_actor(view))
                        st["looking_at"] = [round(v, 5) for v in back(
                            panel._ren.GetActiveCamera().GetFocalPoint())]
                    except Exception:  # noqa: BLE001
                        pass
                    img = cap.vtk_image(panel._win)
                    if img is not None:
                        return save(img, "3-D picture",
                                    cap.camera_numbers(panel._ren))
                if st["snap"] is None:
                    vp = self._cat_viewer_shown()
                    if vp is not None:
                        self._agent_n += 1
                        sid = "agent-%d" % self._agent_n
                        extra = {"aim": aim} if aim else {}
                        if vp.send_child(t="snap", path=path, id=sid,
                                         **extra):
                            st["snap"] = sid
                            return _PENDING
                    if self._agent_starting_viewer() and \
                            time.monotonic() - t0 < 60:
                        return _PENDING      # the viewer is still starting
            if aim:
                raise AgentError("The page %r has no 3-D picture whose "
                                 "camera could move." % view)
            if st["wsnap"] is None:
                # the window grab cannot see the embedded viewer's own
                # window (it draws on the GPU, docked into the panel), so
                # it would show a stale frame: snap its picture to paste in
                vp = self._cat_viewer_shown()
                st["wsnap"] = False
                if vp is not None:
                    self._agent_n += 1
                    sid = "agent-%d" % self._agent_n
                    if vp.send_child(t="snap", path=path + ".viewer.png",
                                     id=sid):
                        st["wsnap"], st["wvp"] = sid, vp
                        return _PENDING
            if st["wsnap"]:
                got = self._agent_snaps.get(st["wsnap"])
                if got is None and time.monotonic() - t0 < 15:
                    return _PENDING
                self._agent_snaps.pop(st["wsnap"], None)
                if got and got.get("ok") and os.path.isfile(got["path"]):
                    st["wgl"] = got["path"]
                st["wsnap"] = False
            got = cap.grab_window(self.root)
            if got is None:
                raise AgentError("This window cannot be captured here.")
            img = got[0]
            if st["wgl"]:
                try:
                    from PIL import Image
                    with Image.open(st["wgl"]) as gl:
                        cap.paste_gl(img, got[1], st["wvp"].viewport,
                                     gl.convert("RGB"))
                    os.remove(st["wgl"])
                except Exception:  # noqa: BLE001 -- the plain grab stands
                    pass
            # the in-process picture may not reach PrintWindow: paste it
            panel = self._cat_panel3d(view)
            if panel is not None:
                try:
                    gl = cap.vtk_image(panel._win)
                    if gl is not None:
                        cap.paste_gl(img, got[1], panel._host, gl)
                except Exception:  # noqa: BLE001
                    pass
            return save(img, "window")
        return _Wait(poll, self.AGENT_CAPTURE_S + 60, "capture")

    def _agent_starting_viewer(self):
        for p in (getattr(self, "_embed_panels", None) or {}).values():
            try:
                if getattr(p, "state", None) == "starting" and \
                        p.viewport.shown():
                    return True
            except (AttributeError, tk.TclError):
                continue
        return False

    def _feed_viewer_event(self, panel, kind, msg):
        if kind == "snapped" and str(msg.get("id", "")).startswith("agent-"):
            self._agent_snaps[str(msg["id"])] = dict(msg, path=msg.get(
                "path") or "")
            return None
        return super()._feed_viewer_event(panel, kind, msg)

    # ------------------------------------------------------------------ #
    # the activity feed
    # ------------------------------------------------------------------ #
    #: longest a follow waits for an event
    AGENT_FEED_WAIT_S = 30.0

    def _agent_do_feed(self, p):
        """{session, running, events, next, dropped, folder}: the activity
        feed's events after `since` (0: from its start), at most `limit`,
        waiting up to `wait_s` seconds for the first. The first call
        starts the feed (`pictures`: false leaves stills and interface
        pictures out); `stop` ends it. A `session` other than the one a
        client last saw means the feed started again: read from 0."""
        if p.get("stop"):
            if self._feed is not None:
                self.feed_stop("a client stopped it")
            log = getattr(self, "_feed_last_log", None)
            if log is None:
                return {"running": False, "session": None, "next": 0,
                        "events": []}
            # what the client had not seen yet, the `stop` event last
            try:
                since = max(0, int(p.get("since") or 0))
            except (TypeError, ValueError):
                since = 0
            if p.get("session") and p["session"] != log.session:
                since = 0
            evs, dropped = log.read(since, int(p.get("limit") or 500))
            out = {"running": False, "session": log.session,
                   "folder": log.folder, "events": evs,
                   "next": evs[-1]["seq"] if evs else since}
            if dropped:
                out["dropped"] = dropped
            return out
        log = self.feed_start(pictures=p.get("pictures", True) is not False)
        self.feed_followed()
        try:
            since = max(0, int(p.get("since") or 0))
        except (TypeError, ValueError):
            raise AgentError("since must be a whole number (an event's seq)")
        if p.get("session") and p["session"] != log.session:
            since = 0                    # a new session: from its start
        limit = int(p.get("limit") or 500)
        wait = min(max(float(p.get("wait_s") or 0), 0.0),
                   self.AGENT_FEED_WAIT_S)

        def reply():
            evs, dropped = log.read(since, limit)
            out = {"running": self._feed is log, "session": log.session,
                   "events": evs, "folder": log.folder,
                   "next": evs[-1]["seq"] if evs else since}
            if dropped:
                out["dropped"] = dropped
            return out
        if wait <= 0 or log.has_after(since):
            return reply()
        t_end = time.monotonic() + wait

        def poll():
            if log.has_after(since) or time.monotonic() >= t_end \
                    or self._feed is not log:
                return reply()
            return _PENDING
        return _Wait(poll, wait + 5.0, "the feed")

    # ------------------------------------------------------------------ #
    # list the features; highlight a control
    # ------------------------------------------------------------------ #
    def _agent_hits(self):
        hits = self._finder_index()
        self._agent_vocab()
        return [(h, self._agent_key_of(h.widget)) for h in hits]

    def _agent_key_of(self, w):
        """The setting a field widget edits, by its variable, or None."""
        var2key = getattr(self, "_cat_var2key", {}) or {}
        import gui_units
        if w is None:
            return None
        if str(w) in var2key:
            return var2key[str(w)]
        for opt in ("textvariable", "variable"):
            try:
                n = str(w.cget(opt))
            except (tk.TclError, AttributeError):
                continue
            k = var2key.get(gui_units.canonical_name(n)) if n else None
            if k:
                return k
        v = getattr(w, "_var", None)
        if v is not None:
            return var2key.get(gui_units.canonical_name(str(v)))
        return None

    def _agent_form_mark(self):
        """What the G-code window's side panel holds, as a mark that moves
        when a panel opens, closes or is swapped: its children that are
        laid out. Empty when none is open."""
        host = getattr(self, "_gce_form", None)
        try:
            if host is None or not host.winfo_exists():
                return ()
            return tuple(str(c) for c in host.winfo_children()
                         if c.winfo_manager())
        except tk.TclError:
            return ()

    def _agent_form_where(self):
        """The open side panel's place as list_features names it ("G-code
        window > My library"), from its first named control; or None."""
        todo = [getattr(self, "_gce_form", None)]
        while todo:
            w = todo.pop(0)
            if w is None:
                continue
            try:
                todo.extend(w.winfo_children())
                if w.winfo_class() in ("TButton", "Button", "TEntry",
                                       "Entry", "TCheckbutton"):
                    _label, where, _h = self._cat_name(w)
                    if where:
                        return where.replace(" › ", " > ")
            except (tk.TclError, AttributeError, TypeError, ValueError):
                continue
        return None

    def _agent_open_form_fields(self):
        """[(label, where, setting)] of the fields in the G-code window's
        open edit box. A design form (Stabilization scaffold, Footprint...)
        is built when its tool is pressed, over the Scaffold designer's own
        variables, so the finder's index has the designer page's copy of
        each field and not this one: an agent searching the open form found
        nothing to type into, or Calibrate's look-alike."""
        return [(label, where, key) for label, where, key, _w in
                self._agent_open_form_controls() if key]

    def _agent_open_form_controls(self, windows=True):
        """[(label, where, setting or None, widget)] of every field laid out
        in the G-code window's open side panel, in form order, and (with
        `windows`) in each open window (My library's): those that keep a
        setting, and those that keep none (an edit's Time, its Name, its
        g-code box, a script's text), which change_settings types into by
        label. A field another kind's rows hide (grid_remove) is left
        out."""
        hosts = [getattr(self, "_gce_form", None)]
        if windows:
            hosts += self._agent_toplevels()
        out = []
        for host in hosts:
            try:
                if host is None or not host.winfo_exists():
                    continue
            except tk.TclError:
                continue
            out.extend(self._agent_fields_in(host))
        return out

    def _agent_fields_in(self, host):
        out = []
        todo = [host]
        while todo:
            w = todo.pop()
            try:
                if w is not host and not w.winfo_manager():
                    continue                 # put away, and all inside it
                todo.extend(reversed(w.winfo_children()))   # form order
                cls = w.winfo_class()
            except tk.TclError:
                continue
            if cls not in _FIELD_CLASSES and cls != "Text":
                continue
            key = self._agent_key_of(w)
            try:
                label, where, _h = self._cat_name(w)
            except (tk.TclError, AttributeError):
                continue
            if label:
                out.append((" ".join(str(label).split()), where, key or None,
                            w))
        return out

    def _agent_do_features(self, p):
        q = str(p.get("search") or "").strip()
        where = _norm(p.get("where") or "")
        limit = int(p.get("limit") or 60)
        pairs = self._agent_in_scope(self._agent_hits(), where)
        if q:
            keyed = {id(h): k for h, k in pairs}
            ranked = gui_finder.search([h for h, _k in pairs], q,
                                       limit=max(limit * 3, 60))
            pairs = [(h, keyed.get(id(h))) for h in ranked]
        if where:
            pairs = [(h, k) for h, k in pairs if where in _norm(h.where)]
        rows, tables = [], set()
        for h, k in pairs:
            t0 = getattr(h.widget, "master", None)
            if not k and t0 is not None and gui_catalog._is_table(t0):
                # a measurement table: one row per column, named as
                # change_settings takes a cell (`gui_catalog.table_cell`)
                if str(t0) in tables:
                    continue
                for t in gui_catalog.form_tables(t0):
                    if str(t) in tables:
                        continue
                    tables.add(str(t))
                    rows.extend(self._agent_table_rows(h, t))
                continue
            row = {"label": h.label, "kind": h.kind, "where": h.where}
            if k:
                row["setting"] = k
            if h.aliases:
                row["keywords"] = [str(a) for a in h.aliases]
            if h.blocked:
                row["needs"] = str(h.blocked)
            elif self._agent_greyed(h.widget):
                row["needs"] = self._agent_greyed(h.widget)
            rows.append(row)
        # what `press` can name that the finder does not list: the ribbon's
        # tools and every menu entry by its path
        have = {(_norm(r["label"]), _norm(r["where"])) for r in rows}
        toks = _norm(q).split()
        # ...and the fields of the form open in the G-code window
        for label, w_where, key, _w in self._agent_open_form_controls():
            pair = (_norm(label), _norm(w_where))
            if pair in have or (toks and not all(
                    t in " ".join(pair + ((key or "").casefold(),))
                    for t in toks)) or (where and where not in pair[1]):
                continue
            have.add(pair)
            row = {"label": label, "kind": "field", "where": w_where}
            if key:
                row["setting"] = key
            rows.append(row)
        for label, w_where, _w, menu in self._agent_controls():
            names = [label]
            if menu is not None:
                made = callable(menu[1])          # built fresh on each post
                m = menu[1]() if made else menu[1]
                names = [e[0] for e in self._agent_menu_entries(m, label)] \
                    if m is not None else []
                # a builder may keep its menu and fill it again on the next
                # post (the Insert flavor menu): destroyed, that next post
                # raised "invalid command name", so only a fresh one goes
                if made and m is not None and not any(
                        v is m for v in vars(self).values()):
                    try:
                        m.destroy()
                    except tk.TclError:
                        pass
            if _norm(w_where).startswith("scaffold designer") and \
                    "scaffold designer" not in where:
                continue                          # not driven by agents
            for nm in names:
                key = (_norm(nm), _norm(w_where))
                if key in have:
                    continue
                hay = " ".join(key)
                if toks and not all(t in hay for t in toks):
                    continue
                if where and where not in key[1]:
                    continue
                have.add(key)
                row = {"label": nm, "kind": "command", "where": w_where,
                       "run": {"name": "press", "args": {"label": nm}}}
                if self._agent_greyed(_w):
                    row["needs"] = self._agent_greyed(_w)
                rows.append(row)
        total = len(rows)
        rows = rows[:limit]
        labels = getattr(self, "_page_labels", {}) or {}
        cmds = sorted(self.agent_commands().items())
        out = {"features": rows, "matched": total}
        if toks:
            # a search: the commands it names in full, the rest by name
            out["commands"] = [dict(v, name=n) for n, v in cmds if all(
                t in _norm(n.replace("_", " ") + " " + str(v.get("about")))
                for t in toks)]
            out["all_commands"] = [n for n, _v in cmds]
        else:
            out["commands"] = [dict(v, name=n) for n, v in cmds]
        out["views"] = [{"name": pid, "label": lab}
                        for pid, lab in labels.items()]
        out["dialogs"] = self._agent_said()
        return out

    @staticmethod
    def _agent_greyed(w):
        """Why ribbon tool `w` (or the tool it is part of) is greyed, as its
        tooltip says; None when it acts."""
        tool = gui_catalog._tool_of(w) if w is not None else None
        if tool is None or getattr(tool, "_enabled", True) is not False:
            return None
        return str(getattr(tool, "_why", None) or "greyed")

    @staticmethod
    def _agent_table_rows(h, t):
        """list_features' rows for measurement table `t`: each column and
        row button, named as change_settings and press take them."""
        rows = []
        for name, col in gui_catalog.table_columns(t).items():
            cap, dot, n = name.rpartition(" .")
            label = ("%s #row.%s" % (cap, n) if dot and n.isdigit()
                     else "%s #row" % name)
            row = {"label": label, "kind": "table column",
                   "where": h.where, "rows": len(col)}
            if h.blocked:
                row["needs"] = str(h.blocked)
            rows.append(row)
        for bname, col in gui_catalog.table_buttons(t).items():
            rows.append({"label": "%s #row" % bname, "kind": "table button",
                         "where": h.where, "rows": len(col),
                         "run": {"name": "press", "args": {
                             "label": "%s #1" % bname}}})
        return rows

    def _agent_do_highlight(self, p):
        """Point at a control: its page opened, the control scrolled into
        view and marked, as Ctrl+F's pick does."""
        name = str(p.get("name") or p.get("label") or "").strip()
        if not name:
            raise AgentError("highlight needs a name or label.")
        where = _norm(p.get("where") or "")
        q = _norm(name)
        # a setting by its name or label, as read_state and change_settings
        # take it ("gce.s1.stepover", "Fiber spacing, scaffold 1"). A
        # Parameters cell is in no finder index: it is marked in the table
        state, cat = self._agent_vocab()
        try:
            key = self._agent_resolve(name, state, cat)
        except AgentError:
            key = None
        cell = self._agent_table_key(key) if key else None
        if cell is not None:
            return self._agent_ring_cell(key, cell[0], cell[1], cat)
        pairs = self._agent_in_scope(self._agent_hits(), where)
        pick = [h for h, k in pairs if k == (key or name)]
        if not pick:
            pick = [h for h, _k in pairs if _norm(h.label) == q]
        if where:
            pick = [h for h in pick if where in _norm(h.where)]
        named = bool(pick)
        if not pick:
            # a button or ribbon tool the finder does not list (Generate)
            ctl = [(cap, w_where, w) for cap, w_where, w, menu
                   in self._agent_controls()
                   if menu is None and _norm(cap) == q
                   and (not where or where in _norm(w_where))]
            if ctl:
                return self._agent_ring_control(*ctl[0], others=ctl[1:])
            pick = gui_finder.search([h for h, _k in pairs], name, limit=5)
            if where:
                pick = [h for h in pick if where in _norm(h.where)]
        if not pick:
            raise AgentError("Nothing is called %r%s." % (
                name, " in %r" % p.get("where") if where else ""))
        hit = pick[0]
        self.reveal_control(hit)

        def reply():
            out = {"label": hit.label, "where": hit.where,
                   "status": self.status.get()}
            if not named:
                out["closest"] = True       # no control has that exact name
            if hit.blocked:
                out["needs"] = str(hit.blocked)
            if len(pick) > 1:
                out["others"] = ["%s (%s)" % (h.label, h.where)
                                 for h in pick[1:5]]
            return out
        return self._agent_settle(reply, 0.3, what="the highlight")

    def _agent_page_for(self, w, panel):
        """The page control `w` is on: the page that holds it, else its
        panel's name ("G-code window › Ribbon": the ribbon sits outside
        the page, and stays mapped while another page shows)."""
        pid, _pl = self._cat_page(w)
        if not pid:
            try:
                pid = self._agent_page_id(str(panel).split("›")[0])
            except AgentError:
                pid = None
        if pid in ("gcode", "calibration"):
            # Design and Calibrate share the G-code window's page; a tool or
            # form only one of the two modes shows is that mode's
            return self._agent_mode_of(w, panel) or "gcode"
        return pid

    def _agent_mode_of(self, w, panel):
        """"calibration" for a control only Calibrate shows (its ribbon
        groups, its forms), "design" for one only Design shows (Design's
        ribbon groups), None for one both show (Inspect, the picture)."""
        cal = getattr(self, "_cal_groups", None)
        design = [getattr(self, "_gce_c_lead", None)] + list(
            (getattr(self, "_gce_c_sets", None) or {}).values())
        p = w
        while p is not None and p is not self.root:
            if cal is not None and p is cal:
                return "calibration"
            if any(d is not None and p is d for d in design):
                return "design"
            p = getattr(p, "master", None)
        where = _norm(panel)
        if where.startswith("g-code window > calibrate"):
            return "calibration"
        return None

    @staticmethod
    def _agent_unplaced(w):
        """How many of `w` and its parents, below its window, are not
        packed, gridded or placed: 0 for a control its window would draw."""
        n = 0
        try:
            while w is not None and w.winfo_class() not in ("Toplevel", "Tk"):
                if not w.winfo_manager():
                    n += 1
                w = w.master
        except tk.TclError:
            pass
        return n

    def _agent_on_screen(self, w, panel):
        try:
            if not w.winfo_viewable():
                return False
        except tk.TclError:
            return False
        pid = self._agent_page_for(w, panel)
        now = self._cat_view()[0]
        if pid == "gcode":                  # in Design and in Calibrate
            return now in ("gcode", "calibration")
        if pid == "design":                 # Design's own tools
            return now == "gcode"
        return pid is None or pid == now

    def _agent_show_page_of(self, w, panel):
        """Show the page control `w` is on, as a person goes there first:
        for a tool only Calibrate (or only Design) shows, that mode."""
        pid = self._agent_page_for(w, panel)
        if pid == "gcode" and self._cat_view()[0] == "calibration":
            return                          # shown in Calibrate too
        if pid:
            self._nav_select("gcode" if pid == "design" else pid)
            self.root.update_idletasks()

    def _agent_ring_cell(self, key, col, row, cat):
        """Mark setting `key`'s cell in the G-code window's Parameters
        table (scaffold column `col`, row `row`), the table opened and the
        column scrolled into view, as change_settings types into it."""
        st = self._agent_table()
        cell = next((c for c in st["cells"].values()
                     if c["key"] == row and c["c"] == col), None)
        if cell is None:
            raise AgentError("Scaffold %d has no %r cell in the Parameters "
                             "table." % (col + 1, row))
        try:
            self._gcl_see(st, col)
        except Exception:  # noqa: BLE001 -- the mark goes on regardless
            pass
        meta = cat.get(key) or {}
        label = meta.get("label") or key
        where = meta.get("where") or "G-code window › Parameters"
        gui_finder.ring(self, cell["w"], ())
        self.status.set("“%s” is in %s." % (label, where))

        def reply():
            return {"label": label, "where": where, "setting": key,
                    "status": self.status.get()}
        return self._agent_settle(reply, 0.3, what="the highlight")

    def _agent_ring_control(self, label, where, w, others=()):
        """Mark a control from `_agent_controls`, its page shown first."""
        if not self._agent_on_screen(w, where):
            self._agent_show_page_of(w, where)
        gui_finder.ring(self, w, ())
        self.status.set("“%s” is in %s." % (label, where))

        def reply():
            out = {"label": label, "where": where,
                   "status": self.status.get()}
            if others:
                out["others"] = ["%s (%s)" % (o[0], o[1]) for o in others[:4]]
            return out
        return self._agent_settle(reply, 0.3, what="the highlight")

    def _agent_in_scope(self, pairs, where=""):
        """Finder hits less the legacy Scaffold designer's, which agents do
        not drive (kept when `where` names it)."""
        if "scaffold designer" in where:
            return pairs
        return [(h, k) for h, k in pairs if h.page_id != "scaffold"]

    def _agent_do_quit(self, p):
        """Close a hidden MEWracle (a window is the user's to close)."""
        if self._agent_mode != "hidden":
            raise AgentError("Only a hidden MEWracle closes on an agent's "
                             "word; this window is the user's.")
        self.root.after(200, self._agent_quit_now)
        return {"closing": True}

    def _agent_quit_now(self):
        self.agent_stop()
        try:
            self.on_close()
        except Exception:  # noqa: BLE001
            try:
                self.root.destroy()
            except tk.TclError:
                pass

    # ------------------------------------------------------------------ #
    # restart: the code as it is now on disk, the work carried over
    # ------------------------------------------------------------------ #
    #: a restart's carried work, in the user data's autosave folder: written
    #: as the old MEWracle closes, taken (and removed) by the new one
    _AGENT_CARRY = "agent_restart.json"
    #: older than this, a carry is not put back unasked: it goes to the
    #: G-code window's own "Recover unsaved work" offer instead
    AGENT_CARRY_S = 600.0
    #: longest the new MEWracle takes to put the carried work back
    AGENT_RESTORE_S = 90.0

    def _agent_carry_path(self):
        return os.path.join(app_paths.user_data_dir(), "autosave",
                            self._AGENT_CARRY)

    def _agent_do_restart(self, p):
        """Close this MEWracle and start it again, so it runs the code as it
        is now on disk. The G-code window's design and the Physics page's
        unkept values go over (the G-code window's own autosave and Restore,
        without the question). Hidden: the server starts the new one. A
        window starts its successor itself, as it was started, then closes."""
        proc = getattr(self, "proc", None)
        if proc is not None and proc.poll() is None:
            raise AgentError("A run is in progress (generate). Wait for it "
                             "to finish, then restart.")
        mode = self._agent_mode
        argv = None
        if mode == "window":
            argv = self._agent_relaunch
            if not argv:
                raise AgentError("This MEWracle was started in a way it "
                                 "cannot start again by itself (%s); "
                                 "close it and open it again by hand."
                                 % " ".join(sys.argv[:1]))

        def go():
            carry = self._agent_carry_data()
            path = self._agent_carry_path()
            try:
                os.remove(path)
            except OSError:
                pass
            if carry is not None:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path + ".tmp", "w", encoding="utf-8") as fh:
                    json.dump(carry, fh)
                os.replace(path + ".tmp", path)
            self.root.after(200, lambda: self._agent_restart_now(argv))
            return {"restarting": True, "mode": mode, "pid": os.getpid(),
                    "carries": {
                        "design": bool(carry and (
                            "design" in carry or "text" in carry)),
                        "physics": bool(carry and carry.get("physics"))},
                    "relaunch": argv}
        return self._agent_settle(go, 0.0, what="the G-code window")

    def _agent_carry_data(self):
        """What a restart takes over: the G-code window's work, as its
        autosave holds it, and unkept Physics values. None: nothing."""
        data = None
        doc = getattr(self, "_gce_doc", None) or {}
        if doc.get("source") is not None and hasattr(self, "_gw_auto_data"):
            data = self._gw_auto_data()
        phys = self._gw_auto_physics() if hasattr(
            self, "_gw_auto_physics") else None
        if phys is not None:
            data = data or {"v": 1, "saved_at": time.time(), "tie": None,
                            "source": None}
            data["physics"] = phys
        if data is not None:
            data["saved_at"] = time.time()
        return data

    def _agent_restart_now(self, argv, _tries=0):
        if getattr(self, "_gw_auto_busy", False) and _tries < 40:
            # the autosave thread is writing: let it land, then remove it
            self.root.after(50, lambda: self._agent_restart_now(
                argv, _tries + 1))
            return
        mode, link_file = self._agent_mode, self._agent_link_file
        relaunch = self._agent_relaunch
        if hasattr(self, "_gw_clear_autosave"):
            # the carry holds the work: the new one is not to ask whether
            # to recover it (a close by on_close leaves the autosave be)
            self._gw_clear_autosave()
        self.agent_stop()
        try:
            self.on_close()
        except Exception:  # noqa: BLE001
            try:
                self.root.destroy()
            except tk.TclError:
                pass
        try:
            alive = bool(self.root.winfo_exists())
        except tk.TclError:
            alive = False
        if alive:
            # the close was declined: carry on as this one, link and all
            try:
                os.remove(self._agent_carry_path())
            except OSError:
                pass
            named = mode == "hidden" or os.path.dirname(
                os.path.abspath(link_file)) != os.path.abspath(
                agent_link.link_dir())
            self.agent_start(mode, link_file=(link_file if named else None),
                             relaunch=relaunch)
            return
        if argv:
            _spawn_detached(argv, self._agent_cwd)

    def _agent_take_carry(self):
        """At the start of a restarted MEWracle: put the carried work back,
        as the G-code window's Restore does, without asking. "Restoring"
        (set in `agent_start`) lasts until the design is back in
        (`_gw_restore_now`), or ends here when there is none to wait for."""
        waiting = False
        try:
            waiting = self._agent_take_carry_now()
        finally:
            if not waiting:
                self._agent_restoring = 0.0

    def _agent_take_carry_now(self):
        """True while carried design work is still going back in."""
        path = self._agent_carry_path()
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return False
        try:
            os.remove(path)
        except OSError:
            pass
        if not isinstance(data, dict) or data.get("v") != 1:
            return False
        if time.time() - float(data.get("saved_at") or 0) > \
                self.AGENT_CARRY_S:
            # a restart that never came up, long ago: the user decides
            if getattr(self, "GW_INTERACTIVE", False) and hasattr(
                    self, "_gw_auto_path") and \
                    not os.path.exists(self._gw_auto_path()):
                try:
                    os.makedirs(os.path.dirname(self._gw_auto_path()),
                                exist_ok=True)
                    with open(self._gw_auto_path(), "w",
                              encoding="utf-8") as fh:
                        json.dump(data, fh)
                except OSError:
                    pass
            return False
        if not hasattr(self, "_gw_restore"):
            return False
        self._agent_restoring = time.monotonic() + self.AGENT_RESTORE_S
        self._boot_design_preset = None        # replaced by the work
        design = data.get("source") is not None or "design" in data
        self._gw_restore(data)
        # put back already, or still waiting for the page to settle
        return design and self._agent_restoring > 0.0

    def _gw_restore_now(self, data):
        try:
            return super()._gw_restore_now(data)
        finally:
            self._agent_restoring = 0.0
