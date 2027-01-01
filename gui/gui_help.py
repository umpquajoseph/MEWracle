#!/usr/bin/env python3
"""gui_help.py -- MODERN-UI ONLY: the Keyboard shortcuts window (F1, Home) and
About MEWracle (Home).

SHORTCUTS lists the keys a person is told about. The comment beside each group
names the module that binds them: change both together."""

from gui_common import *

import gui_fonts
import gui_tips
import gui_widgets

_DIGITS = "Ctrl+1 to Ctrl+6"
SHORTCUTS = (
    # gui_shell._bind_shell_keys, gui_settings, this module
    ("Everywhere", (
        ("Ctrl+G", "Generate"),
        ("Esc", "Cancel, or close what is open"),
        ("Ctrl+F", "Find a setting by name"),
        (_DIGITS, "Go along the top row"),
        ("Ctrl+,", "Settings"),
        ("Ctrl+D", "Dark mode"),
        ("F1", "Keyboard shortcuts"))),
    # gui_gcode_work, gui_gcode_changes, gui_gcode_editor, gui_gcode_view
    ("Design", (
        ("Ctrl+S", "Save the design"),
        ("Ctrl+O", "Open a g-code file"),
        ("Ctrl+Z, Ctrl+Y", "Undo, redo"),
        ("Ctrl+C, Ctrl+V", "Copy, paste the selection"),
        ("Ctrl+K", "Duplicate"),
        ("Delete", "Delete the selection"),
        ("M", "Move"),
        ("I", "Measure"),
        ("G", "Show the g-code"),
        ("Z", "Fit the view"),
        ("C", "Color by the next quantity"),
        ("K", "Color settings"))),
    # gui_gcode_jet, gui_gcode_view._view_key_arrow
    ("Design, after a click on the picture", (
        ("Space", "Play, pause"),
        ("Arrow keys", "One layer up or down (Shift: ten)"),
        ("Home, End", "Empty collector, whole print"))),
    # gui_gcode_editor.GcodeText
    ("G-code text", (
        ("Ctrl+F, F3", "Find, find next"),
        ("Ctrl+H", "Replace"),
        ("Ctrl+L", "Go to a line"),
        ("Ctrl+/", "Comment or uncomment"),
        ("Ctrl++, Ctrl+−, Ctrl+0", "Text size"))),
    # viewers/gcode_player.Player._on_key
    ("Simulation, after a click on the picture", (
        ("Space", "Play, pause"),
        ("Left, Right", "One g-code line back, forward"),
        ("+, −", "Faster, slower"),
        ("R", "Restart"),
        ("M", "Printer"),
        ("N", "Printhead"),
        ("P", "Collector"),
        ("D", "Deposited fiber"),
        ("G", "G-code path"),
        ("T", "Travel moves"),
        ("C", "Scaffold colors"))),
)

SOURCE_URL = "https://github.com/umpquajoseph/MEWracle"


class CloseMark(tk.Label):
    """The cross at the corner of a floating panel. `ground` is a palette key,
    or a color where the panel has one of its own."""

    def __init__(self, parent, command, ground="bg"):
        super().__init__(parent, borderwidth=0, cursor="hand2")
        self._ground, self._command, self._over = ground, command, False
        self.bind("<Button-1>", lambda _e: self._command())
        self.bind("<Enter>", lambda _e: self._hover(True))
        self.bind("<Leave>", lambda _e: self._hover(False))
        gui_tips.add_tip(self, "Close (Esc).")
        gui_widgets.register(self)
        self.retheme()

    def _hover(self, on):
        self._over = on
        self.retheme()

    def retheme(self):
        from PIL import ImageTk
        from gui_ribbon_icons import icon_image
        pal = gui_widgets.palette()
        bg = pal.get(self._ground, self._ground)
        ink = pal["fg"] if self._over else pal["hint"]
        self._photo = ImageTk.PhotoImage(icon_image(
            "close", gui_fonts.dpi_px(self, 22), ink, ink), master=self)
        self.configure(image=self._photo,
                       background=pal["hover"] if self._over else bg)


class _HelpMixin:
    def _bind_shell_keys(self):
        super()._bind_shell_keys()
        self.root.bind_all("<F1>", lambda _e: self.open_shortcuts())

    def _help_window(self, title):
        """A small window over the app, one of each title: (window, body), or
        (window, None) when it is open already."""
        wins = self.__dict__.setdefault("_help_windows", {})
        top = wins.get(title)
        if top is not None and top.winfo_exists():
            top.deiconify()
            top.lift()
            top.focus_set()
            return top, None
        top = wins[title] = tk.Toplevel(self.root)
        top.withdraw()
        top.title(title)
        top.transient(self.root)
        top.resizable(False, False)
        top.configure(background=gui_widgets.palette()["bg"])
        px = lambda v: gui_fonts.dpi_px(top, v)
        body = ttk.Frame(top, padding=(px(24), px(20), px(24), px(18)))
        body.pack(fill="both", expand=True)
        for seq in ("<Escape>", "<Return>"):
            top.bind(seq, lambda _e: (top.destroy(), "break")[1])
        return top, body

    def _help_show(self, top):
        top.update_idletasks()
        r = self.root
        x = r.winfo_rootx() + max(
            0, (r.winfo_width() - top.winfo_reqwidth()) // 2)
        y = r.winfo_rooty() + max(
            0, (r.winfo_height() - top.winfo_reqheight()) // 3)
        top.geometry("+%d+%d" % (x, y))
        top.deiconify()
        top.focus_set()

    def open_shortcuts(self):
        """The keys, in two columns."""
        top, body = self._help_window("Keyboard shortcuts")
        if body is None:
            return
        px = lambda v: gui_fonts.dpi_px(top, v)
        sizes = [len(rows) + 2 for _t, rows in SHORTCUTS]
        cols = (ttk.Frame(body), ttk.Frame(body))
        split = min(range(1, len(sizes)),       # the shortest window
                    key=lambda k: max(sum(sizes[:k]), sum(sizes[k:])))
        for c, f in enumerate(cols):
            f.grid(row=0, column=c, sticky="n", padx=(0 if c == 0 else px(36),
                                                      0))
        for i, (title, rows) in enumerate(SHORTCUTS):
            f = cols[0 if i < split else 1]
            r = f.grid_size()[1]
            ttk.Label(f, text=title, style="Section.TLabel").grid(
                row=r, column=0, columnspan=2, sticky="w",
                pady=(px(16) if r else 0, px(4)))
            for k, (keys, what) in enumerate(rows, start=1):
                ttk.Label(f, text=keys).grid(row=r + k, column=0, sticky="w",
                                             pady=px(1))
                ttk.Label(f, text=what, style="Hint.TLabel").grid(
                    row=r + k, column=1, sticky="w", padx=(px(18), 0),
                    pady=px(1))
        ttk.Button(body, text="Close", width=9, command=top.destroy).grid(
            row=1, column=0, columnspan=2, sticky="e", pady=(px(16), 0))
        self._help_show(top)

    def _app_version_text(self):
        """"Version 1.1.0-beta (d7c8bec)" for a release, "Development build
        d7c8bec" from source."""
        v = getattr(self, "_history_app_version", lambda: "")()
        if getattr(sys, "frozen", False):
            return "Version %s" % v if v else ""
        return "Development build %s" % v if v else "Development build"

    def open_about(self):
        top, body = self._help_window("About MEWracle")
        if body is None:
            return
        px = lambda v: gui_fonts.dpi_px(top, v)
        try:
            from PIL import Image, ImageTk
            with Image.open(resource_path(
                    "Logo", "mewracle_scaffold_icon_v4.png")) as f:
                im = f.convert("RGBA").resize((px(72), px(72)), Image.LANCZOS)
            top._logo = ImageTk.PhotoImage(im, master=top)
            ttk.Label(body, image=top._logo).grid(
                row=0, column=0, rowspan=3, sticky="n", padx=(0, px(18)))
        except OSError:
            pass
        ttk.Label(body, text="MEWracle", style="Title.TLabel").grid(
            row=0, column=1, sticky="w")
        ttk.Label(body, text="Design and simulation for melt "
                             "electrowriting").grid(row=1, column=1,
                                                    sticky="w")
        ttk.Label(body, text=self._app_version_text(),
                  style="Hint.TLabel").grid(row=2, column=1, sticky="w",
                                            pady=(px(2), px(12)))
        ttk.Label(body, style="Hint.TLabel", justify="left",
                  wraplength=px(330),
                  text="Copyright © 2026 Joseph Harris and contributors. "
                       "Free software under the GNU Affero General Public "
                       "License, version 3, without any warranty.").grid(
            row=3, column=1, sticky="w")
        links = ttk.Frame(body)
        links.grid(row=4, column=1, sticky="w", pady=(px(8), 0))
        for c, (text, cmd) in enumerate((
                ("License", lambda: self._help_text_file("LICENSE")),
                ("Third-party notices",
                 lambda: self._help_text_file("NOTICE")),
                ("Source code", self._help_open_source))):
            ttk.Button(links, text=text, style="Link.TButton", width=-1,
                       command=cmd).grid(row=0, column=c, padx=(0, px(16)))
        ttk.Button(body, text="Close", width=9, command=top.destroy).grid(
            row=5, column=0, columnspan=2, sticky="e", pady=(px(16), 0))
        self._help_show(top)

    def _help_open_source(self):
        import webbrowser
        webbrowser.open(SOURCE_URL)

    def _help_text_file(self, name):
        """LICENSE or NOTICE, read in a window of the app."""
        title = {"LICENSE": "License",
                 "NOTICE": "Third-party notices"}[name]
        top, body = self._help_window(title)
        if body is None:
            return
        try:
            with open(resource_path(name), encoding="utf-8") as fh:
                text = fh.read()
        except OSError:
            text = "%s did not come with this copy." % name
        pal = gui_widgets.palette()
        t = tk.Text(body, width=82, height=28, wrap="word", font="TkFixedFont",
                    borderwidth=0, background=pal["card"],
                    foreground=pal["fg"], padx=10, pady=8)
        sb = ttk.Scrollbar(body, command=t.yview)
        t.configure(yscrollcommand=sb.set)
        t.insert("1.0", text)
        t.configure(state="disabled")
        t.grid(row=0, column=0)
        sb.grid(row=0, column=1, sticky="ns")
        ttk.Button(body, text="Close", width=9, command=top.destroy).grid(
            row=1, column=0, columnspan=2, sticky="e", pady=(12, 0))
        self._help_show(top)
