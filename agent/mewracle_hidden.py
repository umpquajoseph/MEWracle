#!/usr/bin/env python
"""mewracle_hidden.py -- a MEWracle with no window on screen, for an agent.

The MCP server (`mewracle_mcp.py --hidden`) starts one per agent: several
agents can each work in their own, side by side, and none of them shows a
window, takes the focus or puts a button on the taskbar.

    python agent/mewracle_hidden.py --link-file PATH [--data DIR]
                                    [--size 1680x1000] [--parent-pid PID]

It is the real app (`mewracle_gui.ModernApp`, the modern UI, built as
`main()` builds it less the splash and the maximize) with its window placed
left of every monitor, as a tool window (no taskbar button) that never
activates. The window is still mapped -- Tk lays out and VTK draws only a
mapped window -- so pictures come from the app's own renderer as they do
for a user. Every window it opens later is kept off the desktop too, and
its dialogs are answered without showing (`gui_agent.hide_toplevels`,
`gui_agent` dialogs).

Its user data (scratch outputs, prefs, Print History, presets) is a
folder of its own (`--data`, default a new temp folder):
`app_paths.USER_DATA_ENV`. The researcher's prefs files, Print History and
own presets are copied in first, so it starts as their MEWracle would
(their units, defaults, library, runs an agent can reproduce, presets an
agent can load); what it saves -- a preset, a Calibrate Apply and the
startup default it sets -- stays in its own copy. It writes nothing back.

It exits when the server that started it does (`--parent-pid`), or on the
agent link's `quit`."""

import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "engine"))
import app_paths  # noqa: E402

#: the user's files a hidden MEWracle starts from (read, never written back)
SEED_FILES = ("gui_prefs.json", "gcode_page.json", "gcode_recipes.json")
#: ...and the user's Print History: its runs, its saved log, their
#: thumbnails and the g-code the saved log keeps (`mew_history.kept_files`),
#: so an agent sees and reproduces the user's runs
SEED_HISTORY = ("runs.jsonl", "saved.json", "config.json", "thumbs",
                "saved_files")


def _arg(argv, name, default=None):
    if name in argv:
        i = argv.index(name)
        if i + 1 < len(argv):
            return argv[i + 1]
    return default


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    link_file = _arg(argv, "--link-file")
    if not link_file:
        raise SystemExit("--link-file is required")
    data = _arg(argv, "--data") or tempfile.mkdtemp(prefix="mewracle-agent-")
    w, h = (int(x) for x in _arg(argv, "--size", "1680x1000").split("x"))
    parent = _arg(argv, "--parent-pid")

    # its own user data, seeded from the user's, before any app module
    # reads where that is (gui_common and gui_prefs read it at import)
    real = app_paths.default_user_data_dir()
    os.makedirs(data, exist_ok=True)
    for name in SEED_FILES:
        src = os.path.join(real, name)
        dst = os.path.join(data, name)
        if os.path.isfile(src) and not os.path.exists(dst):
            try:
                shutil.copy2(src, dst)
            except OSError:
                pass
    # the researcher's own presets (and the startup defaults they set),
    # copied: `user_presets_dir` follows USER_DATA_ENV into this copy
    presets_src = app_paths.default_user_presets_dir()
    presets_dst = os.path.join(data, "presets")
    if os.path.isdir(presets_src) and not os.path.exists(presets_dst):
        try:
            shutil.copytree(presets_src, presets_dst)
        except OSError:
            pass
    hist_src = os.path.join(real, "history")
    hist_dst = os.path.join(data, "history")
    if os.path.isdir(hist_src) and not os.path.exists(hist_dst):
        os.makedirs(hist_dst, exist_ok=True)
        for name in SEED_HISTORY:
            src = os.path.join(hist_src, name)
            dst = os.path.join(hist_dst, name)
            try:
                if os.path.isdir(src):
                    shutil.copytree(src, dst)
                elif os.path.isfile(src):
                    shutil.copy2(src, dst)
            except OSError:
                pass
    os.environ[app_paths.USER_DATA_ENV] = data

    import tkinter as tk
    import mewracle_gui
    import gui_agent
    import gui_fonts
    import agent_link

    mewracle_gui.enable_dpi_awareness()
    # Tk activates the first window it maps, and that takes the foreground
    # whenever this process inherited the right to (the user was typing in
    # whatever started the agent): Tk is made unable to activate anything
    patched = gui_agent.tk_never_activates()
    print("[mewracle-hidden] Tk activation blocked:", ", ".join(patched)
          or "NOT PATCHED", flush=True)
    x, y = gui_agent.offscreen_origin(w)
    gui_agent.hide_toplevels(x, y)
    # Override-redirect: Tk shows such a window without activating it (its
    # tooltips are made so), and Windows gives it no taskbar button. A
    # normal window is activated by its first map, which takes the focus
    # from whatever the user is typing in, even off the desktop.
    root = tk.Tk()
    root.overrideredirect(1)
    # ...and disabled (EnableWindow FALSE): Windows never activates a
    # disabled window, so nothing the app does on its first map or after
    # (a focus_set, a raise) can take the foreground. It only shuts out
    # real mouse and keyboard input, which a hidden window gets none of;
    # the agent's calls reach the widgets through Tk itself.
    root.wm_attributes("-disabled", 1)
    # ...and fully transparent (a layered window): seen nowhere even if it
    # ever reached a monitor, and DWM keeps all of it painted off every
    # monitor, so a window grab comes back whole
    root.wm_attributes("-alpha", 0.0)
    tk.Wm.wm_geometry(root, "%dx%d+%d+%d" % (w, h, x, y))
    root.update_idletasks()
    _never_activate(root)
    gui_fonts.init_fonts(root)
    app = mewracle_gui.ModernApp(root)
    root.update_idletasks()
    _show_inactive(root, w, h, x, y)
    app.agent_start("hidden", link_file=link_file)
    if parent:
        _exit_with(root, app, parent, agent_link)
    root.mainloop()


def _hwnd(root):
    try:
        return int(root.wm_frame(), 16)
    except Exception:  # noqa: BLE001
        return root.winfo_id()


def _never_activate(root):
    """WS_EX_NOACTIVATE on the frame: a click (there is none) or a raise
    never makes it the foreground window."""
    if sys.platform != "win32":
        return
    import ctypes
    u = ctypes.windll.user32
    hwnd = _hwnd(root)
    GWL_EXSTYLE = -20
    ex = u.GetWindowLongW(hwnd, GWL_EXSTYLE)
    u.SetWindowLongW(hwnd, GWL_EXSTYLE,
                     ctypes.c_long((ex | 0x08000000 | 0x00000080)
                                   & 0xFFFFFFFF))  # NOACTIVATE | TOOLWINDOW


def _show_inactive(root, w, h, x, y):
    """Normal (not minimized: a minimized window draws nothing), at the
    off-desktop place, at the bottom of the z-order, not activated."""
    if sys.platform != "win32":
        return
    import ctypes
    u = ctypes.windll.user32
    hwnd = _hwnd(root)
    u.ShowWindow(hwnd, 4)                              # SW_SHOWNOACTIVATE
    u.SetWindowPos(hwnd, 1, x, y, w, h,                # HWND_BOTTOM
                   0x0010 | 0x0200)                    # NOACTIVATE|NOOWNERZORDER


def _exit_with(root, app, parent, agent_link):
    def check():
        if not agent_link.pid_alive(parent):
            app._agent_quit_now()
            return
        root.after(2000, check)
    root.after(2000, check)


if __name__ == "__main__":
    main()
