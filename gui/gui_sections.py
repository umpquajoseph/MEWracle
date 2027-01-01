#!/usr/bin/env python3
"""gui_sections.py -- MODERN-UI: how the two Setup pages are laid out.

  SectionNav   a list of the page's sections on the left, the chosen section's
               settings on the right. One section is always showing.
  PresetBar    the line above it: which preset is loaded, whether it has been
               changed since, and Save.

`SectionNav` keeps the interface of `gui_widgets.ModuleGrid`: `add / card / keys
/ reorder / open / close / opened / sync / relayout`, the rows' `grid()` /
`grid_remove()` for the collector gate, and a `.body` that lives as long as the
page (the persisted Tk vars sit in it). So the finder, the tour, the capture
tools and the MCP drive it unchanged. What differs:

  * `close()` goes to the first section, because there is no closed state;
  * `set_groups([(heading, keys), ...])` orders the list and heads its groups;
  * a row has a VALUE (`set_value`, always visible) and a SUMMARY
    (`set_summary`, its tooltip);
  * the settings scroll in a pane of their own.
"""

import tkinter as tk
from tkinter import ttk

import gui_fonts
import gui_paint
import gui_tips
import gui_widgets
from gui_common import VScrollFrame

LIST_WIDTH = 296        # logical px: a section name and a short value, one line


def _blend(a, b, t):
    """`a` moved the fraction `t` toward `b` (both "#rrggbb")."""
    pa, pb = (tuple(int(c[i:i + 2], 16) for i in (1, 3, 5)) for c in (a, b))
    return "#%02x%02x%02x" % tuple(
        round(x + (y - x) * t) for x, y in zip(pa, pb))


class SectionRow(tk.Frame):
    """One section in the list: its name, and the value worth reading there."""

    def __init__(self, parent, title, status_var=None, summary=None, info=None,
                 command=None):
        super().__init__(parent, cursor="hand2", highlightthickness=1,
                         takefocus=True)
        self.columnconfigure(1, weight=1)
        self._title_text = title
        self._command = command
        self._hint = info or ""
        self._value_text = ""
        self._warn = False
        self._summary_text = ""
        self._hovered = self._focused = self._selected = False
        self._status = self._summary_slot = None      # (var, trace name)
        self.body = None
        # the section's ⓘ sits beside its heading in the pane; SectionNav
        # points this at it, for callers that look a card's dot up
        self.info_dot = None
        pad = gui_fonts.SP["s"]
        self._title = tk.Label(self, text=title, font="MewBody", anchor="w",
                               cursor="hand2", bd=0)
        self._title.grid(row=0, column=0, sticky="w", padx=(pad, pad), pady=5)
        self._value = tk.Label(self, text="", font="MewHint", anchor="e",
                               cursor="hand2", bd=0)
        self._value.grid(row=0, column=1, sticky="e", padx=(0, pad))
        self._tip = gui_tips.Tooltip(self, "")
        for w in (self, self._title, self._value):
            w.bind("<Button-1>", self._click, add="+")
            w.bind("<Enter>", lambda _e: self._hover(True), add="+")
            w.bind("<Leave>", lambda _e: self._hover(False), add="+")
        self.bind("<Return>", self._click)
        self.bind("<space>", self._click)
        self.bind("<Down>", lambda _e: self._step(1))
        self.bind("<Up>", lambda _e: self._step(-1))
        self.bind("<FocusIn>", lambda _e: self._focus(True))
        self.bind("<FocusOut>", lambda _e: self._focus(False))
        self.bind("<Destroy>", self._gone, add="+")
        if status_var is not None:
            self.bind_status(status_var)
        self.set_summary(summary)
        gui_widgets._REGISTRY.add(self)
        self.retheme()

    # -- the collector gate hides a section through the widget it was handed -- #
    def grid(self, **kw):
        owner = getattr(self, "_owner", None)
        if owner is None:
            return super().grid(**kw)
        owner._set_shown(self, True)

    def grid_remove(self):
        owner = getattr(self, "_owner", None)
        if owner is None:
            return super().grid_remove()
        owner._set_shown(self, False)

    def _place(self, **kw):
        super().grid(**kw)

    def _unplace(self):
        super().grid_remove()

    # -- what it says --------------------------------------------------------- #
    def bind_status(self, var):
        """A section with an on/off switch: while it is off, the row says so
        instead of its value."""
        self._drop("_status")
        if var is not None:
            self._status = (var, var.trace_add("write",
                                               lambda *_a: self._paint()))
        self._paint()

    def set_value(self, text, warn=False):
        """The few characters shown at the right of the row. `warn` marks a
        section that still needs something."""
        self._value_text = "" if text is None else str(text)
        self._warn = bool(warn)
        self._paint()

    def set_summary(self, summary):
        """The full one-line account of the section: the row's tooltip."""
        self._drop("_summary_slot")
        if isinstance(summary, tk.Variable):
            def follow(*_a, v=summary):
                self._summary_text = str(v.get())
                self._tip.text = self._summary_text
            self._summary_slot = (summary, summary.trace_add("write", follow))
            follow()
            return
        self._summary_text = "" if summary is None else str(summary)
        self._tip.text = self._summary_text

    def set_summary_wrap(self, _px):
        """A row is one line: nothing to wrap."""

    def is_off(self):
        """True when the section's own switch is off."""
        if self._status is None or not isinstance(self._status[0],
                                                  tk.BooleanVar):
            return False
        try:
            return not bool(self._status[0].get())
        except tk.TclError:
            return False

    # -- events ---------------------------------------------------------------- #
    def _click(self, _e=None):
        self.focus_set()
        if self._command is not None:
            self._command(self)
        return "break"

    def _step(self, by):
        owner = getattr(self, "_owner", None)
        if owner is not None:
            owner._step(self, by)
        return "break"

    def _hover(self, on):
        self._hovered = on
        self._paint()

    def _focus(self, on):
        self._focused = on
        self._paint()

    def set_selected(self, on):
        self._selected = bool(on)
        self._paint()

    def _drop(self, slot):
        got = getattr(self, slot, None)
        setattr(self, slot, None)
        if got is not None:
            try:
                got[0].trace_remove("write", got[1])
            except (tk.TclError, ValueError):
                pass

    def _gone(self, e):
        if e.widget is self:
            self._drop("_status")
            self._drop("_summary_slot")

    # -- painting ---------------------------------------------------------------- #
    def _paint(self):
        pal = gui_widgets.palette()
        ink, value = pal["fg"], pal["hint"]
        if self._selected:
            ground, value = _blend(pal["bg"], pal["select_bg"], 0.2), ink
        else:
            ground = pal["hover"] if self._hovered else pal["bg"]
            if self._warn:
                value = pal["st_warn"]
        ring = pal["select_bg"] if self._focused else ground
        try:
            self.configure(background=ground, highlightbackground=ground,
                           highlightcolor=ring)
            self._title.configure(background=ground, foreground=ink)
            self._value.configure(
                background=ground, foreground=value,
                text="Off" if self.is_off() else self._value_text)
        except tk.TclError:
            pass

    def retheme(self):
        self._paint()


class SectionNav(gui_widgets.ModuleGrid):
    """The section list and its settings pane (see the module docstring)."""

    def __init__(self, parent, on_open=None):
        ttk.Frame.__init__(self, parent)
        self._on_open = on_open
        self._cards = []                 # [(key, row)] in list order
        self._shown = {}                 # key -> bool
        self._open_key = None
        self._groups = []                # [(heading label, [key, ...])]
        width = gui_fonts.dpi_px(self, LIST_WIDTH)
        self.columnconfigure(2, weight=1)
        self.rowconfigure(0, weight=1)

        side = VScrollFrame(self)
        side.grid(row=0, column=0, sticky="nsew")
        side._canvas.configure(width=width)
        side.body.columnconfigure(0, weight=1)
        self._side = side
        self._tiles = side.body
        ttk.Frame(self, style="Hairline.TFrame", width=1).grid(
            row=0, column=1, sticky="ns", padx=(gui_fonts.SP["m"], 0))

        # gutter: the Physics figures scale with this pane's width
        pane = VScrollFrame(self, gutter=True,
                            padding=(gui_fonts.PAGE_MARGIN, 0,
                                     gui_fonts.SP["m"], gui_fonts.SP["m"]))
        pane.grid(row=0, column=2, sticky="nsew")
        self._pane = pane
        self._detail = pane.body
        self._detail.columnconfigure(0, weight=1)
        head = ttk.Frame(self._detail)
        head.grid(row=0, column=0, sticky="w", pady=(0, gui_fonts.SP["m"]))
        self._dtitle = ttk.Label(head, text="", style="Title.TLabel")
        self._dtitle.pack(side="left")
        self._ddot = gui_tips.info_dot(head, " ", title="")
        self._ddot.pack(side="left", padx=(gui_fonts.SP["s"], 0))
        self._bodies = ttk.Frame(self._detail)
        self._bodies.grid(row=1, column=0, sticky="nsew")
        self._bodies.columnconfigure(0, weight=1)

    # -- registration ----------------------------------------------------------- #
    def add(self, key, title, status_var=None, summary=None, info=None,
            wide=False):
        row = SectionRow(self._tiles, title, status_var=status_var,
                         summary=summary, info=info,
                         command=self._on_card_click)
        row._owner = self
        row._key = key
        row.info_dot = self._ddot
        row.body = ttk.Frame(self._bodies)
        row.body._form_card = True       # one section = one label column
        row.body.grid(row=0, column=0, sticky="nsew")
        row.body.columnconfigure(0, weight=1)
        row.body.grid_remove()
        self._cards.append((key, row))
        self._shown[key] = True
        self.relayout()
        return row

    def set_groups(self, groups):
        """`[(heading, (key, ...)), ...]`: the list's order and its headings.
        A heading of "" is a gap with no words."""
        for lbl, _keys in self._groups:
            lbl.destroy()
        self._groups = [(ttk.Label(self._tiles, text=text, style="Hint.TLabel"),
                         tuple(keys)) for text, keys in groups]
        self.reorder([k for _t, keys in groups for k in keys])

    def _set_shown(self, card, flag):
        key = getattr(card, "_key", None)
        if key is None or self._shown.get(key) == bool(flag):
            return
        self._shown[key] = bool(flag)
        self.relayout()
        if not flag and self._open_key == key:
            self.close()

    def relayout(self):
        """Number the shown rows down the list, each group under its heading."""
        placed = set()
        r = 0
        rows = dict(self._cards)
        pad = gui_fonts.SP["s"]
        for lbl, keys in self._groups:
            here = [k for k in keys if k in rows and self._shown.get(k, True)]
            placed.update(k for k in keys if k in rows)
            if here:
                lbl.grid(row=r, column=0, sticky="w", padx=(pad, 0),
                         pady=(0 if r == 0 else gui_fonts.SP["l"], 2))
                r += 1
            else:
                lbl.grid_remove()
            for k in keys:
                if k not in rows:
                    continue
                if k in here:
                    rows[k]._place(row=r, column=0, sticky="ew")
                    r += 1
                else:
                    rows[k]._unplace()
        for k, row in self._cards:
            if k in placed:
                continue
            if self._shown.get(k, True):
                row._place(row=r, column=0, sticky="ew")
                r += 1
            else:
                row._unplace()

    # -- navigation --------------------------------------------------------------- #
    def open(self, key):
        row = self.card(key)
        if row is None or not self._shown.get(key, True):
            return
        if key == self._open_key:
            return
        with gui_paint.paint_fence(self):
            for k, c in self._cards:
                c.set_selected(k == key)
                if k != key and c.body is not None:
                    c.body.grid_remove()
            row.body.grid()
            self._dtitle.configure(text=row._title_text)
            if row._hint:
                self._ddot.set_info_text(row._hint, row._title_text)
                self._ddot.pack(side="left", padx=(gui_fonts.SP["s"], 0))
            else:
                self._ddot.pack_forget()
            self._open_key = key
            self._pane._canvas.yview_moveto(0.0)
        if self._on_open is not None:
            self._on_open(key)

    def close(self):
        """There is no closed state: back to the first section."""
        for k, _c in self._cards:
            if self._shown.get(k, True):
                self.open(k)
                return

    def _step(self, row, by):
        shown = [k for k, _c in self._cards if self._shown.get(k, True)]
        try:
            i = shown.index(row._key) + by
        except ValueError:
            return
        if 0 <= i < len(shown):
            self.open(shown[i])
            self.card(shown[i]).focus_set()

    def _visible_focus(self):
        return self.card(self._open_key) or self._first_card()

    def add_footer(self, factory):
        raise NotImplementedError("a section list has no footer")


class PresetBar(ttk.Frame):
    """Which preset the page holds, whether it has been changed since, and the
    two saves. It drives the same handlers as the buttons of the page's Presets
    section, which has the rest (rename, delete, import, defaults)."""

    WIDTH = 30          # characters: the longest shipped name is 27

    def __init__(self, parent, app, kind, label):
        super().__init__(parent)
        self.app, self.kind = app, kind
        self._pending = False
        self._loaded_name = tk.StringVar(value="")
        import gui_form
        lbl = gui_form.mark(ttk.Label(self, text=label), "label")
        lbl.pack(side="left", padx=(0, gui_fonts.SP["s"]))
        self.pick = gui_form.mark(
            ttk.Combobox(self, textvariable=self._loaded_name, state="readonly",
                         width=self.WIDTH, postcommand=self._fill), "combo")
        self.pick.pack(side="left")
        self.pick.bind("<<ComboboxSelected>>", self._picked)
        # the wheel steps a ttk combobox, and here a step LOADS a preset
        self.pick.bind("<MouseWheel>", lambda _e: "break")
        gui_tips.add_tip(self.pick, "Pick a preset to load it.")
        self.state_lbl = gui_form.mark(
            ttk.Label(self, text="", style="Hint.TLabel"), "live")
        self._state_tip = gui_tips.Tooltip(self.state_lbl, "")
        self.save = gui_form.mark(
            ttk.Button(self, text="Save", command=self._save), "button")
        self.save.pack(side="left", padx=(gui_fonts.SP["m"], 0))
        gui_tips.add_tip(self.save, "Save the page over the loaded preset.")
        self.save_as = gui_form.mark(
            ttk.Button(self, text="Save as…",
                       command=lambda: app._preset_save_new(kind)), "button")
        self.save_as.pack(side="left", padx=(gui_fonts.SP["s"], 0))
        gui_tips.add_tip(self.save_as, "Save the page as a new preset.")
        # last, so the buttons do not move when it appears
        self.state_lbl.pack(side="left", padx=(gui_fonts.SP["m"], 0))
        app.__dict__.setdefault("_preset_bars", {})[kind] = self
        self.refresh()

    def _names(self):
        st = getattr(self.app, "_pstores", {}).get(self.kind) or {}
        return [p["name"] for p in st.get("presets", ())]

    def _fill(self):
        self.pick.configure(values=self._names())

    def schedule(self):
        """Coalesced: a preset load writes every field of the page."""
        if self._pending:
            return
        self._pending = True
        try:
            self.after_idle(self.refresh)
        except tk.TclError:
            self._pending = False

    def refresh(self):
        self._pending = False
        name = self.app._preset_current(self.kind)
        edited = self.app._preset_edited_keys(self.kind)
        try:
            self._fill()
            self._loaded_name.set(name or "None loaded")
            n = len(edited)
            self.state_lbl.configure(
                text="" if not (name and n) else
                ("1 change not saved" if n == 1
                 else "%d changes not saved" % n))
            self._state_tip.text = (
                "Each changed setting has a ↺ beside it that puts the preset's "
                "value back." if n else "")
            self.save.state(["!disabled" if name and n else "disabled"])
        except tk.TclError:
            pass

    def _picked(self, _e=None):
        want = self._loaded_name.get()
        self.pick.selection_clear()
        have = self.app._preset_current(self.kind)
        self.app._preset_select(self.kind, want)
        if self.app._preset_load_asked(self.kind) is False and have:
            self._loaded_name.set(have)
            self.app._preset_select(self.kind, have)

    def _save(self):
        name = self.app._preset_current(self.kind)
        if name:
            self.app._preset_select(self.kind, name)
            # the bar names the preset beside the button: nothing to ask
            self.app._preset_update(self.kind, ask=False)
