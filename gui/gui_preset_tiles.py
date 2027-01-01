#!/usr/bin/env python3
"""gui_preset_tiles.py -- MODERN-UI ONLY: the Design page's Presets panel: the
saved designs as tiles, and the printers as a short table.

`DesignTiles` stands in for a preset table and answers the calls the preset
buttons make: `selection`, `selection_set`, `focus`, `see`, `exists`, and the
refill, which `gui_presets._refresh_preset_table` hands to `fill_presets`. A
row's id is the preset's name in lower case.

The tiles are items on one canvas, not a widget each. A thread reads and shrinks
their pictures, those in view first, and they are kept on the App between
openings. `gui_recent.design_picture` says which picture a design has; one
without shows its collector's icon."""

from gui_common import *

import time

import gui_fonts
import gui_form
import gui_gcode_cad  # noqa: F401  (the page's fonts and icons are loaded)
import gui_home
import gui_recent
import gui_tips
import gui_widgets
from gui_presets import AXIS_MODES, AXIS_SHORT

#: a tile's picture at 96 dpi: Home's shape, a little smaller
PIC_SIZE = (176, 112)
#: the panel opens this many tiles wide and this tall where there is room
COLUMNS = 4
HEIGHT = 620
#: what the panel keeps of a tile list the user made short
MIN_HEIGHT = 210
#: the panel's height round its tiles: title, Design | Printer, Find, margins
AROUND = 150
#: pictures kept between openings
KEEP_PHOTOS = 400
SORTS = (("name", "Name"), ("saved", "Last saved"))
_MODE_WORDS = {"plate": "plate flat 3-axis", "mandrel": "mandrel tube 4-axis",
               "surface": "curved surface 5-axis"}


def _by_name(name):
    """Sort key: "Lattice 2" before "Lattice 10", whatever the case."""
    return [(0, int(p), "") if p.isdigit() else (1, 0, p)
            for p in re.split(r"(\d+)", name.lower()) if p]


def default_for(st, name):
    """"plate", "plate and mandrel": the collectors `name` is the default
    design or printer of, or ""."""
    low = name.lower()
    hit = [AXIS_SHORT[m].lower() for m, _sfx, _label in AXIS_MODES
           if (st["defaults"].get(m) or "").lower() == low]
    return " and ".join(hit)


class DesignTiles(ttk.Frame):
    """The saved designs as tiles, under a Find field. `act(name)` runs one of
    the panel's preset actions ("_preset_load", ...)."""

    def __init__(self, parent, app, act):
        super().__init__(parent)
        self.app, self._act = app, act
        self.row_index, self.parent_iid = {}, {}
        self.items, self._shown, self._boxes = [], [], {}
        self._sel = self._hot = None
        self._cols, self._width, self._gen = 1, 0, 0
        self._height, self._view = 1, (0.0, 0.0)
        self._held = {}         # Tk blanks a picture nothing refers to
        self._seen, self._fitting, self._fits = (0, 0), None, {}
        self._done, self._polling, self._photo_items = queue.Queue(), None, {}
        px = self._px
        self.pic = tuple(px(v) for v in PIC_SIZE)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        self._build_find()
        self.canvas = c = tk.Canvas(
            self, highlightthickness=0, borderwidth=0, takefocus=1,
            width=COLUMNS * (self.pic[0] + px(12)) + px(10),
            height=px(MIN_HEIGHT), yscrollincrement=px(20))  # `lay_out` grows it
        c.grid(row=1, column=0, sticky="nsew")
        self._vsb = ttk.Scrollbar(self, orient="vertical", command=c.yview)
        self._vsb.grid(row=1, column=1, sticky="ns")
        c.configure(yscrollcommand=self._scrolled)
        self._tip = gui_tips.Tooltip(c, "")
        self._listen(c)
        c.feed_row_at = self._name_at       # gui_feed: which design a click hit
        gui_widgets.register(self)

    def _px(self, v):
        return gui_fonts.dpi_px(self.app.root, v)

    def _scrolled(self, lo, hi):
        self._vsb.set(lo, hi)
        self._view = (float(lo) * self._height, float(hi) * self._height)

    # -- Find and Sort ------------------------------------------------------- #
    def _build_find(self):
        SP = gui_fonts.SP
        bar = ttk.Frame(self)
        bar.grid(row=0, column=0, columnspan=2, sticky="ew",
                 pady=(0, SP["s"]))
        bar.columnconfigure(1, weight=1)
        gui_form.mark(ttk.Label(bar, text="Find"), "label").grid(
            row=0, column=0, padx=(0, SP["s"]))
        self.find = tk.StringVar(master=self)
        self.find_entry = e = ttk.Entry(bar, textvariable=self.find, width=12)
        gui_form.exempt(e, "the preset tiles' own search field")
        e.grid(row=0, column=1, sticky="ew")
        gui_tips.add_tip(e, "Shows the designs with these words in the name, "
                            "the size or the collector: “mandrel”, "
                            "“10 layers”. Enter loads the selected one.")
        self._sort_lab = gui_form.mark(ttk.Label(bar, text="Sort by"),
                                       "label")
        have = self.app._gce_prefs().get("presets_sort")
        self.sort = have if have in dict(SORTS) else "name"
        self._sort_box = s = ttk.Combobox(
            bar, state="readonly", width=10, values=[t for _k, t in SORTS])
        gui_form.exempt(s, "the preset tiles' own order")
        s.set(dict(SORTS)[self.sort])
        s.bind("<<ComboboxSelected>>", self._sorted)
        self.find.trace_add("write", lambda *_a: self._found())
        e.bind("<Return>", lambda _e: self._run("_preset_load"))
        e.bind("<Down>", lambda _e: self._to_tiles())
        e.bind("<Escape>", self._escape)

    def _to_tiles(self):
        self.canvas.focus_set()
        return "break"

    def _escape(self, _e):
        """Escape empties Find first; with nothing in it, it closes the panel
        as everywhere else."""
        if not self.find.get():
            return None
        self.find.set("")
        return "break"

    def _sorted(self, _e=None):
        self.sort = {t: k for k, t in SORTS}[self._sort_box.get()]
        self.app._gce_prefs_set(presets_sort=self.sort)
        self._sort_box.selection_clear()
        self._arrange()
        self.draw()
        self.see(self._sel)

    def _found(self):
        self._arrange()
        shown = [it["iid"] for it in self._shown]
        if self._sel not in shown:
            # a button must never act on a design that is not on screen
            now = self._loaded_name()
            self._sel = now if now in shown else shown[0] if shown else None
        self.canvas.yview_moveto(0)
        self.draw()
        self.see(self._sel)

    # -- what stands in for the preset table ---------------------------------- #
    def fill_presets(self, st):
        """The designs in the store, as tiles. Returns the two maps the preset
        buttons read: {id: index} and {index: id}."""
        app = self.app
        now = self._loaded_name()
        self.items = []
        self.row_index.clear()
        self.parent_iid.clear()
        for i, p in enumerate(st["presets"]):
            data = p.get("data") or {}
            iid = p["name"].lower()
            own = p.get("_src") != "shipped"
            saved = 0.0
            if own and p.get("_file"):
                try:
                    saved = os.path.getmtime(os.path.join(st["dir"],
                                                          p["_file"]))
                except OSError:
                    pass
            mode = str(data.get("s.collector") or "plate")
            facts = gui_recent.design_facts(data)
            dflt = default_for(st, p["name"])
            self.items.append(dict(
                iid=iid, name=p["name"], facts=facts, mode=mode, own=own,
                saved=saved, pic=app.design_picture(p),
                loaded=iid == now,
                default="Default for " + dflt if dflt else "",
                words=" ".join((p["name"], facts,
                                _MODE_WORDS.get(mode, ""))).lower()))
            self.row_index[iid] = i
            self.parent_iid[i] = iid
        if self._sel not in self.row_index:
            self._sel = None
        if any(it["own"] for it in self.items):
            self._sort_lab.grid(row=0, column=2, padx=(gui_fonts.SP["m"],
                                                       gui_fonts.SP["s"]))
            self._sort_box.grid(row=0, column=3)
        else:                           # shipped designs have no save date
            self._sort_lab.grid_remove()
            self._sort_box.grid_remove()
        self._arrange()
        if self._width:         # else the panel is being built: `_sized` draws
            self.draw()
        return self.row_index, self.parent_iid

    def _loaded_name(self):
        """The design on the page, in lower case, or None."""
        app = self.app
        if app._gw_is_file():
            return None
        tie = (getattr(app, "_gw_tie", None) or {}).get("name")
        return (tie or app._preset_current("scaffold") or "").lower() or None

    def selection(self):
        return (self._sel,) if self._sel in self.row_index else ()

    def selection_set(self, iid):
        if iid not in self.row_index:
            return
        self._sel = iid
        if iid not in [it["iid"] for it in self._shown]:
            self.find.set("")           # just saved, and Find had hidden it
        self._paint_marks()

    def focus(self, iid=None):
        """A table's `focus(row)`: the selection is the focus here."""
        return self._sel or ""

    def exists(self, iid):
        return iid in self.row_index

    def see(self, iid):
        box = self._boxes.get(iid)
        if box is None:
            return
        c, gap = self.canvas, self._px(10)
        top, h = c.canvasy(0), c.winfo_height()
        whole = max(1.0, float(self._height))
        head = self._first_row_head if box[1] <= self._first_row else 0
        if box[1] - gap - head < top:
            c.yview_moveto(max(0.0, (box[1] - gap - head) / whole))
        elif box[3] + gap > top + h:
            c.yview_moveto((box[3] + gap - h) / whole)

    # -- drawing --------------------------------------------------------------- #
    def _arrange(self):
        """`_shown`: the tiles Find keeps, in order, the researcher's first."""
        words = self.find.get().lower().split()
        keep = [it for it in self.items
                if all(w in it["words"] for w in words)]
        keep.sort(key=lambda it: _by_name(it["name"]))
        if self.sort == "saved":
            keep.sort(key=lambda it: -it["saved"])
        keep.sort(key=lambda it: not it["own"])
        self._shown = keep

    def _lines(self, text, font, width):
        """`_fit_lines`, remembered: every refill asks for the same texts."""
        key = (text, width)
        if key not in self._fits:
            self._fits[key] = self._fit_lines(text, font, width)
        return self._fits[key]

    def _fit_lines(self, text, font, width):
        """`text` on one or two lines of `width`, cut with an ellipsis, and
        whether it was cut."""
        m = font.measure
        if m(text) <= width:
            return text, False

        def cut(t):
            if m(t) <= width:
                return t, False
            while t and m(t + "…") > width:
                t = t[:-1]
            return t.rstrip() + "…", True
        words, n = text.split(" "), 1
        while n < len(words) and m(" ".join(words[:n + 1])) <= width:
            n += 1
        if m(words[0]) > width:         # one long word: break inside it
            k = len(text)
            while m(text[:k]) > width:
                k -= 1
            first, rest = text[:k], text[k:]
        else:
            first, rest = " ".join(words[:n]), " ".join(words[n:])
        rest, was_cut = cut(rest)
        return first + "\n" + rest, was_cut

    def draw(self):
        """Every tile, laid out for the canvas's width."""
        import tkinter.font as tkfont
        c, px = self.canvas, self._px
        pal = gui_widgets.palette()
        self._pal, self._gen = pal, self._gen + 1
        name_f = tkfont.nametofont("MewBody", root=c)
        hint_f = tkfont.nametofont("MewHint", root=c)
        head_f = tkfont.nametofont("MewHeading", root=c)
        c.delete("all")
        c.configure(background=pal["bg"])
        self._boxes, self._photo_items, self._hot = {}, {}, None
        self._held = {}
        width = self._width = c.winfo_width()
        gap, pw, ph = px(10), *self.pic
        cols = self._cols = max(1, (width - 2 + gap) // (pw + 2 + gap))
        tw = min((width - 2 - gap * (cols - 1)) // cols, int(pw * 1.6))
        in_x, line = px(10), name_f.metrics("linespace")
        y = 1
        self._first_row = self._first_row_head = 0
        for own, title in ((True, "Saved by you"),
                           (False, "Shipped with MEWracle")):
            group = [it for it in self._shown if it["own"] == own]
            if not group:
                continue
            y += px(10) if y > 1 else 0
            c.create_text(1, y, anchor="nw", text=title, font="MewHeading",
                          fill=pal["fg"])
            c.create_text(1 + head_f.measure(title) + px(8), y, anchor="nw",
                          text=str(len(group)), font="MewHeading",
                          fill=pal["hint"])
            y += head_f.metrics("linespace") + px(8)
            if not self._first_row:
                self._first_row, self._first_row_head = y, y
            for r in range(0, len(group), cols):
                row = group[r:r + cols]
                texts = [self._lines(it["name"], name_f, tw - 2 * in_x)
                         for it in row]
                names = max(t.count("\n") + 1 for t, _cut in texts)
                h = (ph + px(4) + 1 + px(6) + names * line
                     + hint_f.metrics("linespace") + px(8))
                for k, (it, (text, was_cut)) in enumerate(zip(row, texts)):
                    x = 1 + k * (tw + gap)
                    self._tile(it, x, y, tw, h, text, pal, hint_f, in_x)
                    it["cut"] = was_cut
                y += h + gap
        if not self._shown:
            c.create_text(1, px(10), anchor="nw", font="MewBody",
                          width=width - px(20), fill=pal["hint"],
                          text="No design matches “%s”." % self.find.get()
                          if self.items else "No saved designs.")
            y = px(40)
        self._height = max(y, 1)
        c.configure(scrollregion=(0, 0, width, self._height))
        self._paint_marks()
        self._load_pictures()

    def _tile(self, it, x, y, w, h, text, pal, hint_f, in_x):
        c, px, tag = self.canvas, self._px, "t:" + it["iid"]
        pw, ph = self.pic
        self._boxes[it["iid"]] = (x, y, x + w, y + h)
        it["edge"] = c.create_rectangle(x, y, x + w, y + h, tags=(tag,),
                                        fill=pal["card"],
                                        outline=pal["hairline"])
        self._photo_items[it["iid"]] = c.create_image(
            x + w // 2, y + px(3), anchor="n", tags=(tag,))
        rule = y + ph + px(4)
        c.create_line(x + 1, rule, x + w, rule, fill=pal["hairline"],
                      tags=(tag,))
        name = c.create_text(x + in_x, rule + px(6), anchor="nw", text=text,
                             font="MewBody", fill=pal["fg"], tags=(tag,))
        bottom = c.bbox(name)[3]
        key = (it["facts"], w, "facts")
        facts = self._fits.get(key)
        if facts is None:
            facts = it["facts"]
            while facts and hint_f.measure(facts) > w - 2 * in_x:
                facts = facts[:-2].rstrip("… ") + "…"
            self._fits[key] = facts
        c.create_text(x + in_x, bottom, anchor="nw", text=facts,
                      font="MewHint", fill=pal["hint"], tags=(tag,))
        # "Loaded" and "default" marks, on the picture's corner
        cx, cy = x + px(6), y + px(6)
        for words, on in (("Loaded" if it["loaded"] else "", True),
                          (it["default"], False)):
            if not words:
                continue
            tw = hint_f.measure(words) + px(10)
            th = hint_f.metrics("linespace") + px(4)
            if cx + tw > x + w - px(6):
                cx, cy = x + px(6), cy + th + px(3)
            c.create_rectangle(
                cx, cy, cx + tw, cy + th, tags=(tag, "chip"),
                fill=pal["select_bg"] if on else pal["bg"],
                outline=pal["select_bg"] if on else pal["hairline"])
            c.create_text(cx + px(5), cy + px(2), anchor="nw", text=words,
                          font="MewHint", tags=(tag, "chip"),
                          fill=pal["select_fg"] if on else pal["fg"])
            cx += tw + px(4)

    def _paint_marks(self):
        """The selected tile's edge, and the one under the pointer."""
        c, pal = self.canvas, getattr(self, "_pal", None)
        if pal is None:
            return
        for it in self._shown:
            if "edge" not in it:
                continue
            on, hot = it["iid"] == self._sel, it["iid"] == self._hot
            c.itemconfigure(
                it["edge"], width=self._px(2) if on else 1,
                outline=pal["select_bg"] if on else
                gui_home._mix(pal["hairline"], pal["select_bg"], 0.55)
                if hot else pal["hairline"])

    def retheme(self):
        self.draw()

    # -- the pictures ------------------------------------------------------------ #
    def _load_pictures(self):
        """Put up the pictures already read, and have a thread read the rest,
        those in view first."""
        pal, c = self._pal, self.canvas
        photos = self.app.__dict__.setdefault("_preset_photos", {})
        dark, grey = gui_home._is_dark(pal), gui_home.icon_grey(pal)
        icon_px, size, ground = self._px(48), self.pic, pal["card"]
        want = []
        for it in self._shown:
            try:
                stamp = os.stat(it["pic"]).st_mtime_ns if it["pic"] else 0
            except OSError:
                stamp = 0
            key = (it["pic"] or it["mode"], stamp, size, ground, grey)
            photo = photos.get(key)
            if photo is not None:
                self._held[it["iid"]] = photo
                c.itemconfigure(self._photo_items[it["iid"]], image=photo)
            else:
                want.append((it["iid"], key, it["pic"], it["mode"]))
        if not want:
            return
        gen, done, boxes = self._gen, self._done, self._boxes

        def read():
            while want:
                # what is in view now goes first, wherever it was scrolled to
                lo, hi = self._view
                n = next((n for n, w in enumerate(want)
                          if boxes[w[0]][3] > lo and boxes[w[0]][1] < hi), None)
                if n is None:
                    # out of sight: leave the window the processor
                    time.sleep(0.02)
                iid, key, path, mode = want.pop(n or 0)
                if gen != self._gen:
                    return                  # laid out again: another thread
                try:
                    done.put((gen, iid, key, gui_home.flattened(
                        gui_home.picture_face(path, size, mode, dark, grey,
                                              icon_px), ground)))
                except Exception:  # noqa: BLE001 -- a tile without a picture
                    pass
            done.put((gen, None, None, None))

        def start():
            if gen == self._gen:
                threading.Thread(target=read, daemon=True,
                                 name="PresetTiles").start()
                if self._polling is None:
                    self._polling = self.after(10, self._take_pictures)
        # once the panel is up: the thread would slow its layout down
        self.after(1, start)

    def _take_pictures(self):
        from PIL import ImageTk
        self._polling = None
        photos = self.app.__dict__.setdefault("_preset_photos", {})
        more = True
        until = time.perf_counter() + 0.010     # the window stays quick
        while time.perf_counter() < until:
            try:
                gen, iid, key, im = self._done.get_nowait()
            except queue.Empty:
                break
            if iid is None:
                more = more and gen != self._gen
                continue
            photo = photos.get(key)     # one icon stands for many designs
            if photo is None:
                photo = photos[key] = ImageTk.PhotoImage(
                    im, master=self.app.root)
            if gen == self._gen and iid in self._photo_items:
                self._held[iid] = photo
                self.canvas.itemconfigure(self._photo_items[iid], image=photo)
        while len(photos) > KEEP_PHOTOS:
            photos.pop(next(iter(photos)))
        if more:
            self._polling = self.after(5, self._take_pictures)

    # -- the mouse and the keys --------------------------------------------------- #
    def _listen(self, c):
        c.bind("<Configure>", self._sized)
        c.bind("<Button-1>", self._click)
        c.bind("<Double-Button-1>", self._double)
        c.bind("<Button-3>", self._right)
        c.bind("<Motion>", self._move)
        c.bind("<Leave>", lambda _e: self._hover(None), add="+")
        c.bind("<MouseWheel>", self._wheel)
        for seq in ("<App>", "<Shift-F10>"):
            try:
                c.bind(seq, self._menu_key)
            except tk.TclError:
                pass
        c.bind("<KeyPress>", self._key)
        for seq, name in (("<Return>", "_preset_load"),
                          ("<F2>", "_preset_rename"),
                          ("<Delete>", "_preset_delete")):
            c.bind(seq, lambda _e, n=name: self._run(n))

    def _sized(self, e):
        """The panel was laid out or dragged: fill the new width and keep the
        selected tile in view. Opening lays the panel out several times, so
        wait for the last."""
        if (e.width, e.height) != self._seen:
            self._seen = (e.width, e.height)
            if self._fitting is not None:
                self.after_cancel(self._fitting)
            self._fitting = self.after(20, self._fit)

    def _fit(self):
        self._fitting = None
        if self._seen[0] != self._width and self._seen[0] > self.pic[0]:
            self.draw()                 # (narrower: still being laid out)
        self.see(self._sel)

    def _run(self, name):
        if self.selection():
            self._act(name)
        return "break"

    def _at(self, e):
        x, y = self.canvas.canvasx(e.x), self.canvas.canvasy(e.y)
        for iid, (x0, y0, x1, y1) in self._boxes.items():
            if x0 <= x <= x1 and y0 <= y <= y1:
                return iid
        return None

    def _name_at(self, e):
        iid = self._at(e)
        return next((it["name"] for it in self.items if it["iid"] == iid), "")

    def _click(self, e):
        self.canvas.focus_set()
        iid = self._at(e)
        if iid is not None:
            self.selection_set(iid)

    def _double(self, e):
        if self._at(e) is not None:
            self._click(e)
            self._run("_preset_load")
        return "break"

    def _hover(self, iid):
        if iid == self._hot:
            return
        self._hot = iid
        self._paint_marks()
        self.canvas.configure(cursor="hand2" if iid else "")
        it = next((i for i in self._shown if i["iid"] == iid), None)
        self._tip._hide()
        self._tip.text = it["name"] if it and it.get("cut") else ""
        if self._tip.text:
            self._tip._schedule()

    def _move(self, e):
        self._hover(self._at(e))

    def _wheel(self, e):
        lo, hi = self.canvas.yview()
        if lo <= 0.0 and hi >= 1.0:
            return None                     # all in view: the panel scrolls
        self.canvas.yview_scroll(int(-e.delta / 40), "units")
        self._hover(self._at(e))
        return "break"

    def _key(self, e):
        order = [it["iid"] for it in self._shown]
        if e.keysym in ("Up", "Down", "Left", "Right", "Home", "End",
                        "Prior", "Next"):
            if order:
                self.selection_set(self._step(order, e.keysym))
                self.see(self._sel)
            return "break"
        # a letter starts a search, and is not the page's own one-key tool
        if e.char and e.char.isprintable() and not e.char.isspace() \
                and not e.state & 0x20004:      # Ctrl, Alt
            self.find.set(self.find.get() + e.char)
            self.find_entry.focus_set()
            self.find_entry.icursor("end")
            return "break"
        return None

    def _step(self, order, key):
        """The tile an arrow key goes to: up and down stay in the column,
        across the two groups' part-filled rows."""
        if self._sel not in order:
            return order[0]
        i = order.index(self._sel)
        if key in ("Home", "End"):
            return order[0 if key == "Home" else -1]
        if key in ("Left", "Right"):
            return order[min(max(i + (1 if key == "Right" else -1), 0),
                             len(order) - 1)]
        x0, y0, _x1, y1 = self._boxes[self._sel]
        down = key in ("Down", "Next")
        rows = sorted({b[1] for b in self._boxes.values()
                       if (b[1] > y0 if down else b[1] < y0)}, reverse=not down)
        if not rows:
            return self._sel
        jump = 0 if key in ("Up", "Down") else \
            max(0, self.canvas.winfo_height() // max(1, y1 - y0) - 1)
        y = rows[min(jump, len(rows) - 1)]
        return min((iid for iid in order if self._boxes[iid][1] == y),
                   key=lambda iid: abs(self._boxes[iid][0] - x0))

    # -- the right-button menu: the same actions, at the tile ---------------------- #
    def _right(self, e):
        iid = self._at(e)
        if iid is not None:
            self._click(e)
            self._post_menu(e.x_root, e.y_root)
        return "break"

    def _menu_key(self, _e):
        box, c = self._boxes.get(self._sel), self.canvas
        if box is not None:
            self.see(self._sel)
            self._post_menu(int(c.winfo_rootx() + box[0] + 12),
                            int(c.winfo_rooty() + box[1] - c.canvasy(0) + 12))
        return "break"

    def _post_menu(self, x, y):
        it = next(i for i in self.items if i["iid"] == self._sel)
        st = self.app._pstores["scaffold"]
        p = st["presets"][self.row_index[self._sel]]
        m = tk.Menu(self.app.root, tearoff=0)
        for entry in (("Load", "_preset_load"), None,
                      ("Update…", "_preset_update"),
                      ("Rename…", "_preset_rename"),
                      ("Delete…", "_preset_delete"),
                      ("Reset to shipped…", "_preset_reset"), None,
                      ("Export…", "_preset_export"),
                      ("Set as default…", "_preset_set_default")):
            if entry is None:
                m.add_separator()
                continue
            text, name = entry
            edited = it["own"] and p.get("_ships")
            m.add_command(label=text, command=lambda n=name: self._run(n),
                          state="normal" if name != "_preset_reset" or edited
                          else "disabled")
        if it["own"] and p.get("_file"):
            m.add_command(label="Show in folder",
                          command=lambda: self.app._home_show_file(
                              os.path.join(st["dir"], p["_file"])))
        try:
            m.tk_popup(x, y)
        finally:
            m.grab_release()


class PrinterTable(ttk.Treeview):
    """The printer presets: a row each, with what tells them apart."""

    COLS = (("axes", "Axes", 80), ("collector", "Collector", 165),
            ("flavor", "G-code flavor", 110), ("default", "Default for", 120))

    def __init__(self, parent, app):
        super().__init__(parent, columns=[k for k, _t, _w in self.COLS],
                         show="tree headings", height=8, selectmode="browse")
        self.app = app
        px = lambda v: gui_fonts.dpi_px(app.root, v)
        self.heading("#0", text="Printer preset", anchor="w")
        self.column("#0", width=px(230), minwidth=px(120), stretch=True)
        for key, text, w in self.COLS:
            self.heading(key, text=text, anchor="w")
            self.column(key, width=px(w), minwidth=px(60), stretch=False,
                        anchor="w")
        self.tag_configure("loaded", font="MewHeading")

    def fit_columns(self, room):
        """Drop the columns that say the least when `room` is narrow, rather
        than cut the name. `room` is not the table's own width: that shrinks
        with a dropped column, which would never come back."""
        cols = [k for k, _t, _w in self.COLS]
        room -= gui_fonts.dpi_px(self.app.root, 200)
        for k in ("flavor", "collector", "axes", "default"):
            if sum(self.column(c, "width") for c in cols) <= room:
                break
            cols.remove(k)
        now = tuple(str(c) for c in self["displaycolumns"])
        if tuple(cols) != (tuple(k for k, _t, _w in self.COLS)
                           if now == ("#all",) else now):
            self.configure(displaycolumns=cols)

    def facts(self, data):
        """(axes, collector, flavor) of a printer preset, read from its data
        with the page's own defaults for what an old one does not say."""
        base = getattr(self.app, "_field_defaults", {})
        get = lambda k: str(data.get(k, base.get(k)) or "").strip()
        num = gui_recent._num
        if str(get("rotary.on")).lower() in ("true", "1"):
            if "5-axis" in get("rotary.kind"):
                axes, coll = "5-axis", "Two-axis table"
            else:
                axes, coll = "4-axis", "Mandrel"
        else:
            axes = "3-axis"
            coll = "Plate, Ø%s mm" % num(get("plate.diameter")) \
                if get("plate.shape").lower().startswith("circ") else \
                "Plate, %s × %s mm" % (num(get("plate.x")),
                                       num(get("plate.y")))
        return axes, coll, get("origin.gcode_flavor")

    def fill_presets(self, st):
        keep = self.selection()
        self.delete(*self.get_children())
        now = (self.app._preset_current("machine") or "").lower()
        rows, back = {}, {}
        for i, p in enumerate(st["presets"]):
            low = p["name"].lower()
            iid = self.insert(
                "", "end", iid=low,
                text=p["name"] + ("  (loaded)" if low == now else ""),
                values=self.facts(p.get("data") or {})
                + (default_for(st, p["name"]).capitalize(),),
                tags=("loaded",) if low == now else ())
            rows[iid], back[i] = i, iid
        if keep and self.exists(keep[0]):
            self.selection_set(keep[0])
        return rows, back


def lay_out(app, inner, table):
    """Put the preset buttons beside `table`, or under it in a narrow panel.
    Tiles take the height the window has, so the panel does not scroll too."""
    def px(v):
        return gui_fonts.dpi_px(app.root, v)
    tiles = table if isinstance(table, DesignTiles) else None
    btns = inner.grid_slaves(row=1, column=1)[0]
    pad = {k: btns.grid_info()[k] for k in ("padx", "pady")}
    least = tiles.pic[0] + px(20) if tiles else px(220)
    state = {"under": False, "h": None, "job": None}

    def fit():
        state["job"] = None
        try:
            if not table.winfo_exists():
                return
            under = 1 < inner.winfo_width() < \
                least + btns.winfo_reqwidth() + px(40)
            if under != state["under"]:
                state["under"] = under
                btns.grid(row=2 if under else 1, column=0 if under else 1,
                          sticky="new" if under else "n", **pad)
            host = getattr(app, "_gce_form", None)
            if host is None:
                return
            if tiles is None:
                wide = getattr(app, "_gce_form_room", 0)
                if wide:
                    table.fit_columns(wide - px(30) - (
                        0 if under else btns.winfo_reqwidth() + px(20)))
                return
            # AROUND is a constant, not measured: the panel's size lags the tiles'
            # while it is laid out, and following it repeats the layout
            room = (app._gce_viewport.winfo_height() - px(AROUND)
                    - 3 * app._GCE_OVERLAY_GAP
                    - app._gce_corner.winfo_reqheight()
                    - 2 * app._GCE_FORM_PAD)
            sized = app._gce_sized().get(app._gce_form_size_key())
            h = px(MIN_HEIGHT) if sized is not None or under else \
                max(px(MIN_HEIGHT), min(px(HEIGHT), room))
            if h != state["h"]:
                state["h"] = h
                tiles.canvas.configure(height=h)
                app._gce_layout_soon()
        except tk.TclError:
            pass

    def soon(_e=None):
        if state["job"] is None and inner.winfo_exists():
            state["job"] = inner.after_idle(fit)
    inner.bind("<Configure>", soon, add="+")
    # the window's own size: one binding for the picture, whichever panel is up
    vp = app._gce_viewport
    vp._preset_fit = soon
    if not getattr(vp, "_preset_fit_bound", False):
        vp._preset_fit_bound = True
        vp.bind("<Configure>", lambda _e: vp._preset_fit(), add="+")
    fit()                       # so the panel opens at its size
