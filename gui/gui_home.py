#!/usr/bin/env python3
"""gui_home.py -- MODERN-UI ONLY: the Home page, a start screen.

Two columns: what opens a design (New, Open, recent work, examples), and the
printer it will be made for with the ways to learn the program. Recent work is
left out until there is some.

`gui_recent` decides what a tile shows and what opening it does. Home is a
NON-INPUT page: it never changes what Generate targets. `_refresh_home` runs
each time Home is shown and rebuilds only what moved.

The classic (developer) UI never imports this module."""

from gui_common import *

import gui_fonts
import gui_recent
import gui_tips
import gui_units
import gui_widgets
import recent_designs

#: the page stops widening here (96 dpi pixels)
MAX_WIDTH = 1480
SIDE_WIDTH = 268
#: under this width the right-hand column goes below the left one
STACK_UNDER = 860
#: rows of recent work before "Show all"
RECENT_ROWS = 2


def _mix(a, b, t):
    """Hex colour `a` moved `t` of the way to `b`."""
    f = lambda h: [int(h[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(
        int(round(x + (y - x) * t)) for x, y in zip(f(a), f(b)))


def _is_dark(pal):
    return int(pal["bg"][1:3], 16) < 128


class StartButton(tk.Frame):
    """New and Open's button: a line icon beside its name. The whole face is
    the target; Tab reaches it and Return or Space presses it."""

    def __init__(self, parent, icon, text, command, tip=None):
        super().__init__(parent, highlightthickness=1, takefocus=1,
                         cursor="hand2")
        self._command, self._icon = command, icon
        self._hover, self._key = False, None
        px = lambda v: gui_fonts.dpi_px(self, v)
        self._pic = tk.Label(self, borderwidth=0, cursor="hand2")
        self._pic.pack(side="left", padx=(px(12), px(10)), pady=px(9))
        self._title = tk.Label(self, text=text, font="MewBody", borderwidth=0,
                               cursor="hand2")
        self._title.pack(side="left", padx=(0, px(16)))
        for w in (self, self._pic, self._title):
            w.bind("<Button-1>", self._press)
            w.bind("<Enter>", lambda _e: self._set_hover(True))
            w.bind("<Leave>", lambda _e: self._set_hover(False))
            if tip:
                gui_tips.add_tip(w, tip)
        self.bind("<Return>", self._press)
        self.bind("<space>", self._press)
        gui_widgets.register(self)
        self.retheme()

    def _press(self, _e=None):
        self._command()
        return "break"

    invoke = _press

    def _set_hover(self, on):
        self._hover = on
        self.retheme()

    def retheme(self):
        pal = gui_widgets.palette()
        bg = pal["hover"] if self._hover else pal["card"]
        self.configure(background=bg, highlightbackground=pal["hairline"],
                       highlightcolor=pal["select_bg"])
        self._title.configure(background=bg, foreground=pal["fg"])
        self._pic.configure(background=bg)
        size = gui_fonts.dpi_px(self, 26)
        key = (pal["fg"], pal["st_info"], size)
        if key != self._key:
            from PIL import ImageTk
            from gui_ribbon_icons import icon_image
            self._photo = ImageTk.PhotoImage(icon_image(
                self._icon, size, _mix(pal["fg"], pal["card"], 0.12),
                pal["st_info"]), master=self)
            self._pic.configure(image=self._photo)
            self._key = key


#: the icon of a tile that has no picture yet, by collector
_MODE_ICON = {"plate": "plate", "mandrel": "tube",
              "file": "code"}


def picture_face(path, size, mode, dark, grey, icon_px):
    """What a design's tile shows, PIL RGBA at `size`: its picture, or its
    collector's icon in `grey` when it has none. No Tk, so a thread may call
    it."""
    from PIL import Image
    im = None
    if path:
        try:
            with Image.open(path) as f:
                im = f.convert("RGBA").resize(size, Image.LANCZOS)
        except OSError:
            im = None
    if im is None:
        from gui_ribbon_icons import icon_image
        im = Image.new("RGBA", size, (0, 0, 0, 0))
        im.alpha_composite(
            icon_image(_MODE_ICON.get(mode, "plate"), icon_px, grey, grey),
            ((size[0] - icon_px) // 2, (size[1] - icon_px) // 2))
    elif dark:
        r, g, b, a = im.split()
        r, g, b = (c.point(lambda v: int(v + (255 - v) * 0.38))
                   for c in (r, g, b))
        im = Image.merge("RGBA", (r, g, b, a))
    return im


def flattened(face, ground):
    """`face` on the solid colour `ground`. Tk takes hundreds of times longer
    to load a see-through picture of this size."""
    from PIL import Image
    im = Image.new("RGB", face.size, ground)
    im.paste(face, (0, 0), face)
    return im


def icon_grey(pal):
    return _mix(pal["hint"], pal["card"], 0.45)


class DesignTile(tk.Frame):
    """One design: its picture, its name, its size and (recent work) when it
    was last open. A click or Return opens it; the right button or the Menu
    key posts `menu(tile, event)`."""

    def __init__(self, parent, item, picture, command, menu=None):
        super().__init__(parent, highlightthickness=1, takefocus=1,
                         cursor="hand2")
        self.item, self._picture = item, picture
        self._command, self._menu = command, menu
        self._hover, self._key = False, None
        px = lambda v: gui_fonts.dpi_px(self, v)
        self.pic_w, self.pic_h = (px(v) for v in gui_recent.PIC_SIZE)
        self._pic = tk.Label(self, borderwidth=0, cursor="hand2",
                             width=self.pic_w, height=self.pic_h)
        self._pic.pack(pady=(px(4), 0))
        self._rule = tk.Frame(self, height=1)
        self._rule.pack(fill="x", pady=(px(4), 0))
        lines = [(item["name"], "MewBody"), (item["facts"], "MewHint")]
        if item["kind"] != "example":
            lines.append(("Not found" if item["missing"] else
                          recent_designs.when_words(item["when"]), "MewHint"))
        self._lines = []
        for i, (text, font) in enumerate(lines):
            lab = tk.Label(self, font=font, anchor="w", borderwidth=0,
                           cursor="hand2",
                           justify="left",
                           text=self._fit(text, font, self.pic_w - px(20),
                                          middle=item["kind"] == "file")
                           if i else self._two_lines(
                               text, font, self.pic_w - px(20),
                               item["kind"] == "file"))
            lab.pack(fill="x", padx=px(10),
                     pady=(px(7) if i == 0 else 0,
                           px(9) if i == len(lines) - 1 else 0))
            self._lines.append(lab)
        self._title = self._lines[0]
        tip = item["name"] if item["kind"] != "file" else item["ref"]
        cut = "…" in str(self._title.cget("text"))
        for w in (self, self._pic, self._rule, *self._lines):
            w.bind("<Button-1>", self._press)
            w.bind("<Enter>", lambda _e: self._set_hover(True))
            w.bind("<Leave>", lambda _e: self._set_hover(False))
            if menu is not None:
                w.bind("<Button-3>", lambda e: self._menu(self, e))
            if cut or item["kind"] == "file":
                gui_tips.add_tip(w, tip)
        self.bind("<Return>", self._press)
        self.bind("<space>", self._press)
        if menu is not None:
            for seq in ("<App>", "<Shift-F10>"):
                try:
                    self.bind(seq, lambda e: self._menu(self, e))
                except tk.TclError:
                    pass
        gui_widgets.register(self)
        self.retheme()

    def _fit(self, text, font, width, middle=False):
        """`text` cut to `width` pixels with an ellipsis; `middle` keeps both
        ends of a path or a file name."""
        import tkinter.font as tkfont
        f = tkfont.nametofont(font, root=self)
        if f.measure(text) <= width:
            return text
        for n in range(len(text) - 1, 1, -1):
            cut = (text[:n // 2] + "…" + text[-(n - n // 2):]) if middle \
                else text[:n].rstrip() + "…"
            if f.measure(cut) <= width:
                return cut
        return "…"

    def _two_lines(self, text, font, width, middle=False):
        """`text` on one line, or broken between words onto a second."""
        import tkinter.font as tkfont
        measure = tkfont.nametofont(font, root=self).measure
        words = text.split(" ")
        if measure(text) <= width or measure(words[0]) > width:
            return self._fit(text, font, width, middle)
        n = 1
        while measure(" ".join(words[:n + 1])) <= width:
            n += 1
        return " ".join(words[:n]) + "\n" + self._fit(
            " ".join(words[n:]), font, width, middle)

    def _press(self, _e=None):
        self.focus_set()
        self._command(self.item)
        return "break"

    invoke = _press

    def _set_hover(self, on):
        self._hover = on
        self.retheme()

    def retheme(self):
        pal = gui_widgets.palette()
        bg = pal["hover"] if self._hover else pal["card"]
        self.configure(
            background=bg, highlightcolor=pal["select_bg"],
            highlightbackground=_mix(pal["hairline"], pal["select_bg"], 0.55)
            if self._hover else pal["hairline"])
        off = self.item["missing"]
        for i, lab in enumerate(self._lines):
            lab.configure(background=bg, foreground=pal["disabled"] if off
                          else pal["fg"] if i == 0 else pal["hint"])
        self._pic.configure(background=bg)
        self._rule.configure(background=pal["hairline"])
        from PIL import ImageTk
        key = (_is_dark(pal), pal["hint"])
        if key != self._key:
            self._face = picture_face(
                self._picture, (self.pic_w, self.pic_h), self.item["mode"],
                key[0], icon_grey(pal), gui_fonts.dpi_px(self, 52))
            self._key, self._photos = key, {}
        if bg not in self._photos:
            self._photos[bg] = ImageTk.PhotoImage(flattened(self._face, bg),
                                                  master=self)
        self._pic.configure(image=self._photos[bg])


class TileRow(ttk.Frame):
    """Tiles of one width, as many to a row as fit. It asks only for the height
    its rows need, so it never holds the page wide when the window narrows."""

    def __init__(self, parent):
        super().__init__(parent, width=1, height=1)
        self.grid_propagate(False)
        self.tiles, self._cols, self.max_rows = [], 0, None
        self.on_flow = None         # called with (shown, total)
        self.bind("<Configure>", lambda e: self.flow(e.width))

    def set_tiles(self, make):
        for t in self.tiles:
            t.destroy()
        self.tiles, self._cols = make, 0
        if self.winfo_width() > 1:
            self.flow(self.winfo_width())

    def _fit_height(self):
        rows = {}
        for i, t in enumerate(self.tiles):
            if t.winfo_manager():
                t.update_idletasks()        # a new tile has not been measured
                r = i // self._cols
                rows[r] = max(rows.get(r, 0), t.winfo_reqheight())
        gap = gui_fonts.dpi_px(self, 14)
        self.configure(height=max(1, sum(rows.values()) + gap * len(rows)))

    def flow(self, width):
        if not self.tiles:
            return
        gap = gui_fonts.dpi_px(self, 14)
        one = self.tiles[0].pic_w + 2 + gap
        cols = max(1, (width + gap) // one)
        if cols == self._cols:
            return
        self._cols = cols
        cap = cols * self.max_rows if self.max_rows else len(self.tiles)
        for i, t in enumerate(self.tiles):
            if i < cap:
                t.grid(row=i // cols, column=i % cols, sticky="nsw",
                       padx=(0, gap), pady=(0, gap))
            else:
                t.grid_remove()
        self.after_idle(self._fit_height)
        if self.on_flow is not None:
            self.on_flow(min(cap, len(self.tiles)), len(self.tiles))


class _HomeMixin:
    def _build_home_page(self, parent):
        px = lambda v: gui_fonts.dpi_px(parent, v)
        self._home_main = main = ttk.Frame(parent)
        self._home_rule = ttk.Frame(parent, style="Hairline.TFrame", width=1)
        self._home_side = side = ttk.Frame(parent)
        main.columnconfigure(0, weight=1)
        side.columnconfigure(0, weight=1)
        self._home_stacked = None

        def lay(e):
            stacked = e.width < px(STACK_UNDER)
            wide = min(e.width - 2 * gui_fonts.PAGE_MARGIN, px(MAX_WIDTH))
            if stacked != self._home_stacked:
                self._home_stacked = stacked
                gap = px(28)
                main.grid(row=0, column=0, sticky="nw")
                if stacked:
                    self._home_rule.grid_remove()
                    side.grid(row=1, column=0, columnspan=1, sticky="nw",
                              padx=0, pady=(px(8), 0))
                else:
                    self._home_rule.grid(row=0, column=1, sticky="ns",
                                         padx=(px(14), gap))
                    side.grid(row=0, column=2, sticky="nw", padx=0, pady=0)
            parent.columnconfigure(2, minsize=0 if stacked
                                   else px(SIDE_WIDTH))
            # what a wide window has past MAX_WIDTH goes to an empty column
            parent.columnconfigure(3, minsize=max(
                0, e.width - 2 * gui_fonts.PAGE_MARGIN - wide))
            main.grid_configure(sticky="new")
        # the only column with a weight: grid never shrinks one without
        parent.columnconfigure(0, weight=1, minsize=px(220))
        parent.bind("<Configure>", lay, add="+")

        self._home_build_start(main, px)
        self._home_build_tiles(main, px)
        self._home_build_printer(side, px)
        self._home_build_help(side, px)

    @staticmethod
    def _home_heading(parent, text):
        return ttk.Label(parent, text=text, style="Section.TLabel")

    # -- New and Open -------------------------------------------------------- #
    def _home_build_start(self, main, px):
        row = ttk.Frame(main)
        row.grid(row=0, column=0, sticky="w", pady=(0, px(22)))
        groups = [("New design", [
            ("plate", "Flat plate", lambda: self.home_new("plate"),
             "A scaffold on a flat collector (3-axis)."),
            ("tube", "Mandrel", lambda: self.home_new("mandrel"),
             "A tube wound on a rotating rod (4-axis).")])]
        opens = [("presets", "Saved design", self._home_open_saved,
                  "Every design you have saved, on the Design page.")]
        if hasattr(self, "_gce_open_file"):
            opens.append(("open", "G-code file", self._home_open_file,
                          "G-code from any program: see how its fiber lands, "
                          "edit it and send it to the printer. Ctrl+O on "
                          "Design."))
        groups.append(("Open", opens))
        self._home_starts = []
        self._home_groups = []
        for title, buttons in groups:
            g = ttk.Frame(row)
            self._home_groups.append(g)
            self._home_heading(g, title).grid(
                row=0, column=0, columnspan=len(buttons), sticky="w",
                pady=(0, px(8)))
            for c, (icon, text, cmd, tip) in enumerate(buttons):
                b = StartButton(g, icon, text, cmd, tip)
                b.grid(row=1, column=c, sticky="w", padx=(0, px(8)))
                self._home_starts.append(b)

        def fit(e):
            # Open sits beside New while both fit, and under it otherwise
            need = sum(g.winfo_reqwidth() for g in self._home_groups) + px(20)
            under = e.width < need
            if under != getattr(self, "_home_open_under", None):
                self._home_open_under = under
                a, b = self._home_groups
                a.grid(row=0, column=0, sticky="w")
                b.grid(row=1 if under else 0, column=0 if under else 1,
                       sticky="w", padx=(0 if under else px(20), 0),
                       pady=(px(14) if under else 0, 0))
        main.bind("<Configure>", fit, add="+")

    def _home_open_file(self):
        self._nav_select("gcode")
        self._gce_open_file()

    def _home_open_saved(self):
        """Every saved design: the Presets panel on Design."""
        self._nav_select("gcode")
        if getattr(self, "_gce_panel_key", None) != "presets" \
                or getattr(self, "_gce_form", None) is None:
            self._gce_panel_open("presets")

    # -- the tiles ------------------------------------------------------------ #
    def _home_build_tiles(self, main, px):
        self._home_recent_box = box = ttk.Frame(main)
        box.grid(row=1, column=0, sticky="ew", pady=(0, px(12)))
        box.columnconfigure(0, weight=1)
        head = ttk.Frame(box)
        head.grid(row=0, column=0, sticky="ew", pady=(0, px(8)))
        head.columnconfigure(0, weight=1)
        self._home_heading(head, "Recent").grid(row=0, column=0, sticky="w")
        self._home_all = ttk.Button(head, style="Link.TButton",
                                    command=self._home_show_all)
        self._home_recent = TileRow(box)
        self._home_recent.grid(row=1, column=0, sticky="ew")
        self._home_recent.max_rows = RECENT_ROWS
        self._home_recent.on_flow = self._home_flowed

        ex = ttk.Frame(main)
        ex.columnconfigure(0, weight=1)
        ex.grid(row=2, column=0, sticky="ew")
        self._home_heading(ex, "Examples").grid(row=0, column=0, sticky="w",
                                                pady=(0, px(8)))
        self._home_examples = TileRow(ex)
        self._home_examples.grid(row=1, column=0, sticky="ew")
        self._home_example_box = ex
        self._home_sig = {}

    def _home_flowed(self, shown, total):
        opened = self._home_recent.max_rows is None
        if total > shown or opened:
            self._home_all.configure(text="Show fewer" if opened
                                     else "Show all %d" % total)
            self._home_all.grid(row=0, column=1, sticky="e",
                                padx=(0, gui_fonts.dpi_px(self.root, 14)))
        else:
            self._home_all.grid_remove()

    def _home_show_all(self):
        r = self._home_recent
        r.max_rows = RECENT_ROWS if r.max_rows is None else None
        r._cols = 0
        r.flow(r.winfo_width())

    def _home_fill(self, row, items, menu=None):
        """Rebuild a row of tiles when what it shows has moved."""
        def stamp(p):
            try:
                return os.path.getmtime(p) if p else 0
            except OSError:
                return 0
        pics = [self.recent_picture(it) for it in items]
        sig = [(it["kind"], it["ref"], it["facts"], it["missing"],
                recent_designs.when_words(it["when"]), stamp(p))
               for it, p in zip(items, pics)]
        if self._home_sig.get(str(row)) == sig:
            return
        self._home_sig[str(row)] = sig
        row.set_tiles([DesignTile(row, it, p, self.home_open, menu)
                       for it, p in zip(items, pics)])

    def _home_tile_menu(self, tile, e):
        """Recent work's right-button menu."""
        it = tile.item
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label="Open", command=lambda: self.home_open(it),
                      state="disabled" if it["missing"] else "normal")
        path = self._home_path_of(it)
        m.add_command(label="Show in folder",
                      command=lambda: self._home_show_file(path),
                      state="normal" if path and os.path.isfile(path)
                      else "disabled")
        m.add_separator()
        m.add_command(label="Remove from Recent",
                      command=lambda: self._home_forget(it))
        x, y = e.x_root, e.y_root
        if e.type == tk.EventType.KeyPress:
            x, y = tile.winfo_rootx() + 12, tile.winfo_rooty() + 12
        try:
            m.tk_popup(x, y)
        finally:
            m.grab_release()
        return "break"

    def _home_path_of(self, it):
        if it["kind"] == "file":
            return it["ref"]
        st = self._pstores["scaffold"]
        idx = self._preset_name_index("scaffold", it["ref"])
        p = st["presets"][idx] if idx is not None else {}
        return os.path.join(st["dir"], p["_file"]) if p.get("_file") else None

    def _home_show_file(self, path):
        if IS_WINDOWS:
            subprocess.Popen('explorer /select,"%s"' % os.path.normpath(path))
        else:
            subprocess.Popen(["open" if sys.platform == "darwin"
                              else "xdg-open", os.path.dirname(path)])

    def _home_forget(self, it):
        self._recent.remove(it["kind"], it["ref"])
        self._refresh_home()

    # -- the printer ----------------------------------------------------------- #
    #: row key -> its name on the page
    _HOME_ROWS = (("collector", "Collector"), ("gap", "Nozzle–collector gap"),
                  ("voltage", "Voltage"), ("feed", "Pressure"),
                  ("temp", "Temperature"), ("cts", "CTS"),
                  ("measured", "Calibrated"))

    def _home_build_printer(self, side, px):
        self._home_heading(side, "Printer").grid(row=0, column=0, sticky="w")
        self._home_printer = tk.StringVar(value="")
        ttk.Label(side, textvariable=self._home_printer,
                  wraplength=px(SIDE_WIDTH), justify="left").grid(
            row=1, column=0, sticky="w", pady=(px(6), px(6)))
        t = ttk.Frame(side)
        t.grid(row=2, column=0, sticky="ew")
        t.columnconfigure(0, minsize=px(134))
        t.columnconfigure(1, weight=1)
        self._home_vals = {}
        for i, (key, name) in enumerate(self._HOME_ROWS):
            lab = ttk.Label(t, text=name, style="Hint.TLabel")
            lab.grid(row=i, column=0, sticky="nw", pady=px(2))
            var = tk.StringVar(value="")
            val = ttk.Label(t, textvariable=var, justify="left",
                            wraplength=px(SIDE_WIDTH - 138))
            val.grid(row=i, column=1, sticky="nw", pady=px(2))
            self._home_vals[key] = (var, lab, val)
        gui_tips.add_tip(self._home_vals["cts"][1],
                         "Critical translation speed: the slowest collector "
                         "speed that lays a straight fiber.")
        self._home_todo = tk.StringVar(value="")
        self._home_todo_lab = ttk.Label(
            side, textvariable=self._home_todo, style="Warn.TLabel",
            wraplength=px(SIDE_WIDTH), justify="left")
        btns = ttk.Frame(side)
        btns.grid(row=4, column=0, sticky="w", pady=(px(10), px(26)))
        places = [("Setup", self._home_open_setup)]
        if hasattr(self, "_build_sim_controls"):   # the shell's own gate
            places.append(("Physics", lambda: self._nav_select("physics")))
        places.append(("Calibrate", lambda: self._nav_select("calibration")))
        for c, (text, go) in enumerate(places):
            ttk.Button(btns, text=text, command=go).grid(
                row=0, column=c, padx=(0, px(6)))

    def _home_open_setup(self):
        """Setup, on the section of the first thing still not set."""
        self._nav_select("machine")
        items = self._home_setup_missing()
        if items and hasattr(self, "_setup_go"):
            self._setup_go(items[0].card, items[0].key)

    def _home_setup_missing(self):
        """What the first print still needs from Setup (machine_setup
        items)."""
        if not hasattr(self, "_setup_steps"):
            return []
        try:
            import machine_setup as ms
            return [it for s in self._setup_steps()
                    if s.key in ("collector", "gcode")
                    for it in s.items if it.state == ms.MISSING]
        except Exception:  # noqa: BLE001 -- Home must always draw
            return []

    def _home_measured(self):
        """The names of the Physics values a calibration on this printer
        gave, still in use."""
        rec = getattr(self, "_cal_measured_record", lambda: {})()
        is_meas = getattr(self, "_cal_is_measured", None)
        if not rec or is_meas is None:
            return []
        try:
            import mew_calibration
            label = {fs.key: fs.label
                     for fs in mew_calibration.CALIBRATION_FIELDS}
        except Exception:  # noqa: BLE001
            label = {}
        out = []
        for key in rec:
            try:
                if is_meas(key):
                    out.append(label.get(key, key))
            except Exception:  # noqa: BLE001
                pass
        return out

    def _home_collector_text(self):
        get = lambda n: str(getattr(self, n).get()).strip() \
            if hasattr(self, n) else ""
        num = gui_recent._num
        mode = self.s_collector.get()
        if mode == "mandrel":
            return "Mandrel, Ø%s mm" % num(get("m_diameter"))
        if get("plate_shape").lower().startswith("circ"):
            return "Plate, Ø%s mm" % num(get("plate_diameter"))
        return "Plate, %s × %s mm" % (num(get("plate_x")),
                                      num(get("plate_y")))

    def _home_refresh_printer(self):
        # the loaded one, as the bar at the top of Setup names it
        name = self._preset_current("machine")
        own = bool(name) and not self._preset_is_shipped("machine", name)
        missing = self._home_setup_missing()
        self._home_printer.set(
            name if own else "%s (example printer)" % name if name
            else "No printer preset loaded")
        # what Setup still needs, or that the printer is not saved
        todo = ""
        if missing:
            todo = "Not set: " + ", ".join(it.label for it in missing)
        elif not own and "setup" in getattr(self, "_nav_seen", ()):
            todo = "Changes to Setup are not saved as a printer."
        self._home_todo.set(todo)
        if todo:
            self._home_todo_lab.grid(row=3, column=0, sticky="w",
                                     pady=(gui_fonts.dpi_px(self.root, 6), 0))
        else:
            self._home_todo_lab.grid_remove()

        sim = lambda a: str(self._phys_sim(a, "") or "").strip()
        unit = lambda v, u: "%s %s" % (v, u) if v else ""
        vals = {"collector": self._home_collector_text(),
                "gap": unit(sim("sim_standoff"), "mm"),
                "voltage": unit(sim("sim_voltage"), "kV"),
                "temp": unit(sim("sim_temperature"), "°C")}
        feed = self._feed_mode() if hasattr(self, "_feed_mode") else ""
        if feed == "speed":
            vals["feed"] = str(self._phys_cal("feed_setting", ""))
        elif feed == "e":
            vals["feed"] = "Per line (E)"
        elif sim("sim_pressure"):
            vals["feed"] = gui_units.show("pressure", sim("sim_pressure"),
                                          "psi")
        self._home_vals["feed"][1].configure(
            text={"speed": "Feeder rate", "e": "Material delivery"}.get(
                feed, "Pressure"))
        cts = getattr(self, "_cal_cts_phrase", lambda: "")()
        vals["cts"] = re.sub(r"^(mandrel )?CTS ", "", cts)
        meas = self._home_measured()
        vals["measured"] = ", ".join(meas) if meas else "No, defaults in use"
        for key, (var, lab, val) in self._home_vals.items():
            text = vals.get(key, "")
            var.set(text)
            for w in (lab, val):
                w.grid() if text else w.grid_remove()

    # -- learning the program -------------------------------------------------- #
    def _home_build_help(self, side, px):
        self._home_heading(side, "Help").grid(row=5, column=0, sticky="w",
                                              pady=(0, px(6)))
        links = []
        if hasattr(self, "start_gcode_tutorial"):
            links.append(("Build a first scaffold", self._home_tutorial,
                          "A guided print, start to finish, on the Design "
                          "page."))
        if hasattr(self, "start_tour"):
            links.append(("Tour of the window", self.start_tour, None))
        links += [("Keyboard shortcuts", self.open_shortcuts, None)]
        if hasattr(self, "_gce_help_toggle"):
            links.append(("G-code commands", self._home_gcode_help, None))
        links.append(("About MEWracle", self.open_about, None))
        self._home_links = f = ttk.Frame(side)
        f.grid(row=6, column=0, sticky="w")
        for i, (text, cmd, tip) in enumerate(links):
            b = ttk.Button(f, text=text, style="Link.TButton", command=cmd)
            b.grid(row=i, column=0, sticky="w", pady=px(1))
            if tip:
                gui_tips.add_tip(b, tip)

    def _home_tutorial(self):
        # the tutorial changes a plate design, never one hidden behind a file
        if self._gw_is_file() or self.s_collector.get() != "plate":
            if self.home_new("plate") is False:
                return              # unsaved work, and the answer was Cancel
        self._nav_select("gcode")
        self.root.after_idle(self.start_gcode_tutorial)

    def _home_gcode_help(self):
        self._nav_select("gcode")
        self._gce_help_toggle(True)

    # -- keeping it current ---------------------------------------------------- #
    def _refresh_home(self):
        """Home is being shown: bring the tiles and the printer up to date."""
        if not hasattr(self, "_home_recent"):
            return
        try:
            items = self.recent_items()
        except Exception:  # noqa: BLE001 -- Home must always draw
            items = []
        self._home_fill(self._home_recent, items, self._home_tile_menu)
        if items:
            self._home_recent_box.grid()
        else:
            self._home_recent_box.grid_remove()
        self._home_fill(self._home_examples, self.example_items())
        self._home_follow_printer()

    def _home_follow_printer(self):
        """Keep the printer true while Home is on screen: the startup presets
        load after the page is shown, and Settings or an agent can change them."""
        job, self._home_job = getattr(self, "_home_job", None), None
        try:
            if job is not None:
                self.root.after_cancel(job)
            if self.nb.select() != str(self.tab_home):
                return
            self._home_refresh_printer()
        except (tk.TclError, AttributeError, KeyError):
            pass
        try:
            self._home_job = self.root.after(1000, self._home_follow_printer)
        except tk.TclError:
            pass                            # the window is gone
