#!/usr/bin/env python3
"""gui_settings.py -- the Settings window: a gear at the end of the top row that
opens one sheet under it, with its sections as a bar along the top
and a height that fits the section on show. Not a page:
nothing in it is a design parameter you tune while you work, so it has no
business among the row's tabs.

Two scopes, as Fusion keeps Preferences and Document Settings apart and Bambu
Studio keeps its Preferences apart from the printer / filament / process
presets:

APP -- about the person, kept in `gui_prefs.json`, never in a preset.

- General: dark mode, display units (gui_units; display only, every var, preset
  and g-code keeps its canonical unit), default presets (the same pointers each
  Presets card's "Set as default" writes, through the same `_commit_presets`),
  and the default Save-as folder (`gui_prefs.save_dir_kw`).

THIS DESIGN -- travels with the design: these are the Scaffold designer's own
Export and Quality cards, so they are saved in the design's presets. They
replaced the Quality and Export ribbon buttons.

- G-code output: the Export card (`_gce_panel_export`), whatever it holds in
  the mode the page is in (Calibrate swaps in its own box).
- Quality, in two groups that never share a knob. LIVE PREVIEW is the picture
  in the design window (`pv_*`: facets, curve quality, corner resolution, auto
  corner resolution, Disable preview). STL & SIMULATION is what Generate
  builds, Save exports and the player rides (`s_*`: the Quality card). Neither
  changes the other; "Preview at export quality" is the one button that runs
  the picture on the export's values.
- Each of the two keeps a "Make these my defaults" and "Reset to my defaults"
  strip. My defaults are `design_defaults` in `gui_prefs.json`: a map of
  persist key -> value. They are applied once at boot AFTER the boot default
  presets (`_apply_design_defaults`), so they are what a new design starts
  from; loading a preset afterwards brings that preset's own values.

Changes apply as they are made; there is no Save button. The window floats
over the page with place(), like the Ctrl+F finder, so opening it reflows
nothing. Esc, a click outside it or the gear again closes it. Esc is the
shell's Cancel key too (`_kb_escape`): with the window open it only closes the
window, so dismissing Settings can never cancel a running job.

The This-design sections are built by the SAME builders the ribbon panels used
(`_gce_panel_export` / `_gce_panel_quality`, over `gui_gcode_panels._View`),
so they bind the designer's own Tk vars: flipping a box here flips it on the
Scaffold designer page and the reverse. A section's widgets are destroyed when
you leave it, and the view's traces with them.
MODERN SHELL ONLY: `ModernApp` mixes this in; the classic UI keeps its
bottom-strip Dark-mode checkbox.
"""
import os
import tkinter as tk
from tkinter import filedialog, ttk

from gui_common import VScrollFrame

import gui_fonts
import gui_prefs
import gui_tips
import gui_units
import gui_widgets
from gui_help import CloseMark

# which preset kinds get a default-preset row, in reading order. The eight
# Calibration tabs keep theirs in their own Presets cards: eight more rows
# would bury the three that decide what the app opens with.
_DEFAULT_KINDS = (("machine", "Printer"), ("calibration", "Physics"),
                  ("scaffold", "Design"))
_NONE = "None"


class _SettingsMixin:

    # -- the gear ------------------------------------------------------------ #
    def _build_settings_button(self, parent):
        """The top row's gear. Returns the button."""
        from gui_gcode_cad import GlyphButton
        btn = GlyphButton(parent, "⚙", self.toggle_settings, size=11)
        gui_tips.add_tip(btn, "Settings (Ctrl+,).")
        self._settings_btn = btn
        self._settings_frame = None
        self.root.bind("<Control-comma>", self.toggle_settings, add="+")
        self.root.bind("<Button-1>", self._settings_click_away, add="+")
        return btn

    def toggle_settings(self, _event=None):
        if self._settings_open():
            self.close_settings()
        else:
            self.open_settings()
        return "break"

    def _settings_open(self):
        f = getattr(self, "_settings_frame", None)
        return f is not None and f.winfo_exists()

    def _settings_click_away(self, event):
        if not self._settings_open():
            return
        w = str(getattr(event, "widget", ""))
        keeps = [self._settings_frame, self._settings_btn]
        # Calibrate's cards are children of the root, gridded into the window
        boxes = getattr(self, "_cal_boxes", None)
        if boxes is not None and boxes.shown:
            keeps.append(boxes.card(boxes.shown))
        for keep in keeps:
            k = str(keep)
            if w == k or w.startswith(k + "."):
                return
        self.close_settings()

    def close_settings(self, _event=None):
        f = getattr(self, "_settings_frame", None)
        if f is not None:
            try:
                f.destroy()
            except tk.TclError:
                pass
        self._settings_frame = None

    # -- the window ---------------------------------------------------------- #
    #: (heading, ((section id, its name), ...)), in the order the list shows
    SETTINGS_SECTIONS = (("App", (("general", "General"),)),
                         ("This design", (("output", "G-code output"),
                                          ("quality", "Quality"))))
    SETTINGS_W = 680
    SETTINGS_H = 940

    def open_settings(self, _event=None, section=None):
        """Open the window on `section` (an id from SETTINGS_SECTIONS), or on
        the one it was last left on."""
        self.close_settings()
        have = self._settings_have_design()
        ids = [i for _h, rows in self.SETTINGS_SECTIONS for i, _n in rows
               if have or i == "general"]
        sec = section or getattr(self, "_settings_last", "general")
        self._settings_last = sec if sec in ids else "general"
        pal = gui_widgets.palette()
        line = pal.get("hairline", "#d9dce1")
        # a tk.Frame only for its one-pixel border; everything inside is ttk
        # on the theme's styles, so the theme engine recolours it
        outer = tk.Frame(self.root, highlightthickness=1,
                         highlightbackground=line, highlightcolor=line,
                         bg=pal.get("card", "#ffffff"))
        self._settings_frame = outer
        outer.columnconfigure(0, weight=1)

        head = ttk.Frame(outer, padding=(14, 10, 14, 8))
        head.grid(row=0, column=0, sticky="ew")
        ttk.Label(head, text="Settings", style="Title.TLabel").pack(
            side="left")
        CloseMark(head, self.close_settings).pack(side="right")

        # the sections as one joined bar along the top, as the Scaffold
        # designer's axis-mode toggle is; the scope each belongs to is named
        # beside it
        bar_row = ttk.Frame(outer, padding=(14, 0, 14, 8))
        bar_row.grid(row=1, column=0, sticky="ew")
        self._settings_bar_row = bar_row
        names = {i: n for _h, rows in self.SETTINGS_SECTIONS for i, n in rows}
        self._settings_var = tk.StringVar(value=self._settings_last)
        bar = gui_widgets.SegmentedBar(
            bar_row, [(i, names[i]) for i in ids], self._settings_var,
            command=lambda: self._settings_show(self._settings_var.get()))
        bar.pack(side="left")
        self._settings_scope = tk.StringVar(value="")
        ttk.Label(bar_row, textvariable=self._settings_scope,
                  style="Hint.TLabel").pack(side="left", padx=(12, 0))

        self._settings_scroll = VScrollFrame(outer, padding=(18, 4, 18, 8))
        self._settings_scroll.grid(row=2, column=0, sticky="nsew")
        outer.rowconfigure(2, weight=1)
        self._settings_scroll.body.columnconfigure(0, weight=1)
        # pinned under the scroll: the defaults strip of a This-design
        # section, always on screen however far its page is scrolled
        self._settings_footer = ttk.Frame(outer, padding=(18, 0, 18, 10))
        self._settings_footer.grid(row=3, column=0, sticky="ew")
        self._settings_view = None
        self._settings_host = None
        self._settings_traces = []
        self._settings_show(self._settings_last)
        self._settings_place()
        outer.lift()
        # a Calibrate card lent to the window must stay above it
        boxes = getattr(self, "_cal_boxes", None)
        if boxes is not None and boxes.shown:
            boxes.card(boxes.shown).lift()

    def _settings_place(self):
        """Dock the panel to the window's right edge, between the top and bottom
        rows. The place is relative, so it follows a resize."""
        outer = self._settings_frame
        self.root.update_idletasks()
        if getattr(self, "_legacy_on", False):
            # the sidebar's foot: beside it, bottom-aligned
            gear = self._settings_btn
            x = gear.winfo_rootx() - self.root.winfo_rootx() \
                + gear.winfo_width()
            # the rows above and below the scrolled body, plus its own padding
            fixed = sum(w.winfo_reqheight() for w in outer.grid_slaves()
                        if w is not self._settings_scroll)
            want = fixed + self._settings_scroll.body.winfo_reqheight() + 16
            h = int(min(max(300, self.root.winfo_height() - 24),
                        self.SETTINGS_H, max(220, want)))
            outer.place(x=x + 8, rely=1.0, y=-8, anchor="sw",
                        width=self.SETTINGS_W, height=h)
            return
        y = self.nb.winfo_rooty() - self.root.winfo_rooty()
        below = self.root.winfo_height() - y - self.nb.winfo_height()
        # wider with the display's scaling, but never most of a small window
        wide = min(gui_fonts.dpi_px(self.root, self.SETTINGS_W),
                   max(self.SETTINGS_W, int(0.6 * self.root.winfo_width())))
        outer.place(relx=1.0, y=y, anchor="ne", width=wide,
                    relheight=1.0, height=-(y + below))

    def _settings_have_design(self):
        """The This-design sections need the CAD page's panel builders."""
        return (hasattr(self, "_gce_panel_export")
                and hasattr(self, "_gce_panel_quality"))

    def _settings_show(self, sid):
        """Show section `sid` in the content area, taking the last one down
        first (its view's traces go with it)."""
        self._settings_leave()
        self._settings_last = sid
        self._settings_var.set(sid)
        self._settings_scope.set("Saved with the design" if sid in
                                 self._DESIGN_KEYS else "")
        body = self._settings_scroll.body
        for w in body.winfo_children() + self._settings_footer.winfo_children():
            w.destroy()
        self._settings_scroll._canvas.yview_moveto(0)
        host = ttk.Frame(body)
        host.grid(row=0, column=0, sticky="nsew")
        host.columnconfigure(0, weight=1)
        self._settings_host = host
        getattr(self, "_settings_build_" + sid)(host)
        # not in a Calibrate print: its Quality and Export cards are the
        # print's own, and the strip would save the DESIGN's values under them
        cal = getattr(self, "_cal_print_on", None)
        if sid in self._DESIGN_KEYS and not (cal is not None and cal()):
            self._settings_defaults_strip(self._settings_footer, sid)
            self._settings_footer.grid()
        else:
            self._settings_footer.grid_remove()
        if self._settings_frame.place_info():
            self.root.after_idle(self._settings_refit)

    def _settings_refit(self):
        if self._settings_open():
            self._settings_place()
            boxes = getattr(self, "_cal_boxes", None)
            if boxes is not None and boxes.shown:
                boxes.card(boxes.shown).lift()

    def _settings_leave(self):
        """Release whatever the section on screen holds: the view's traces
        and ours. (Calibrate's boxes go back when their frame is destroyed:
        `_settings_lend`.)"""
        view, self._settings_view = getattr(self, "_settings_view", None), None
        if view is not None:
            view.release()
        for var, name in getattr(self, "_settings_traces", []):
            try:
                var.trace_remove("write", name)
            except (tk.TclError, ValueError):
                pass
        self._settings_traces = []

    def _settings_heading(self, body, r, title):
        ttk.Label(body, text=title, style="Section.TLabel").grid(
            row=r, column=0, columnspan=3, sticky="w",
            pady=(18 if r else 4, 4))
        return r + 1

    # -- General (App) ------------------------------------------------------- #
    def _settings_build_general(self, host):
        body = host
        body.columnconfigure(1, weight=1)
        r = 0

        # -- appearance --
        r = self._settings_heading(body, r, "Appearance")
        ttk.Checkbutton(body, text="Dark mode", variable=self.dark_mode,
                        command=self._settings_toggle_dark).grid(
            row=r, column=0, columnspan=3, sticky="w", pady=2); r += 1
        import vtk_helpers
        self._settings_persp = tk.BooleanVar(
            value=vtk_helpers.prefer_perspective())
        cb = ttk.Checkbutton(body, text="Perspective view",
                             variable=self._settings_persp,
                             command=self._settings_toggle_perspective)
        cb.grid(row=r, column=0, columnspan=3, sticky="w", pady=2); r += 1
        gui_tips.add_tip(cb, "The 3D views (the design preview, the "
                             "simulation and the viewer) show depth. Off, "
                             "they are orthographic: parallel fibers stay "
                             "parallel.")
        self._settings_origin = tk.BooleanVar(
            value=vtk_helpers.prefer_origin())
        cb = ttk.Checkbutton(body, text="Show G-code zero",
                             variable=self._settings_origin,
                             command=self._settings_toggle_origin)
        cb.grid(row=r, column=0, columnspan=3, sticky="w", pady=2); r += 1
        gui_tips.add_tip(cb, "Draws g-code zero as X, Y and Z lines (red, "
                             "green, blue) in the design preview, the "
                             "simulation and the viewer.")

        # -- display units --
        r = self._settings_heading(body, r, "Display units")
        t = ttk.Frame(body)
        t.grid(row=r, column=0, columnspan=3, sticky="w"); r += 1
        t.columnconfigure(0, minsize=gui_fonts.dpi_px(t, 130))
        for i, q in enumerate(gui_units.QUANTITIES):
            lab = ttk.Label(t, text=gui_units.LABELS[q])
            lab.grid(row=i, column=0, sticky="w", pady=2)
            gui_tips.add_tip(lab, "The unit fields and readouts show. "
                                  "Presets and g-code keep their own.")
            var = tk.StringVar(value=gui_units.unit(q))
            cb = ttk.Combobox(t, textvariable=var, state="readonly",
                              values=list(gui_units.QUANTITIES[q]), width=10)
            cb.grid(row=i, column=1, sticky="w", padx=(8, 0), pady=2)
            cb._mew_view_only = True    # (gui_catalog.display_only)
            cb.bind("<<ComboboxSelected>>",
                    lambda _e, q=q, v=var: self._settings_set_unit(q, v.get()))

        # -- default presets --
        r = self._settings_heading(body, r, "Default presets")
        r = self._settings_defaults(body, r)

        # -- files --
        r = self._settings_heading(body, r, "Files")
        # its own full-width row: sharing the preset rows' columns squeezed
        # the path box to a stub beside two wide buttons
        self._settings_dir = tk.StringVar()
        self._settings_dir_show()
        row = ttk.Frame(body)
        row.grid(row=r, column=0, columnspan=3, sticky="ew"); r += 1
        lab = ttk.Label(row, text="Save-as folder")
        lab.pack(side="left", padx=(0, 12))
        gui_tips.add_tip(lab, "Where Save STL as…, Save g-code as… and the "
                              "other exports open.")
        ttk.Button(row, text="Clear",
                   command=self._settings_clear_dir).pack(side="right")
        ttk.Button(row, text="Browse…",
                   command=self._settings_pick_dir).pack(side="right",
                                                        padx=(4, 4))
        ttk.Entry(row, textvariable=self._settings_dir,
                  state="readonly").pack(side="left", fill="x", expand=True)

        # -- messages: every "Don't show again" comes back from here --
        r = self._settings_heading(body, r, "Messages")
        row = ttk.Frame(body)
        row.grid(row=r, column=0, columnspan=3, sticky="ew"); r += 1
        self._settings_hidden_btn = ttk.Button(
            row, text="Show hidden messages again",
            command=self._settings_show_hidden)
        self._settings_hidden_btn.pack(side="left")
        self._settings_hidden_var = tk.StringVar()
        ttk.Label(row, textvariable=self._settings_hidden_var,
                  style="Hint.TLabel").pack(side="left", padx=(8, 0))
        self._settings_hidden_sync()
        gui_tips.add_tip(
            self._settings_hidden_btn,
            "Brings back every message you chose “Don't show again” or "
            "“Don't ask again” on, and the note after your first Generate.")

    # -- This design: the shared frame --------------------------------------- #
    def _settings_lend(self, box):
        """The builders borrow Calibrate's boxes in that mode; hand them back
        when `box` is destroyed (`_gce_panel_closed`, as the ribbon panel's
        close did)."""
        box.bind("<Destroy>", lambda e, b=box: self._settings_box_gone(e, b),
                 add="+")

    def _settings_box_gone(self, e, box):
        if e.widget is not box:
            return
        try:
            self._gce_panel_closed(e, box)
        except tk.TclError:
            pass

    # -- This design: G-code output ------------------------------------------ #
    def _settings_build_output(self, host):
        box = ttk.Frame(host)
        box.grid(row=1, column=0, sticky="ew")
        box.columnconfigure(0, weight=1)
        self._settings_lend(box)
        view = self._gce_panel_export(box)
        if view is not None:
            view.settle()
        self._settings_view = view

    # -- This design: Quality ------------------------------------------------ #
    def _settings_build_quality(self, host):
        # LIVE PREVIEW: the picture's own knobs (gui_preview `pv_*`)
        lab = ttk.Label(host, text="Live preview", style="Section.TLabel")
        lab.grid(row=1, column=0, sticky="w", pady=(4, 4))
        gui_tips.add_tip(lab, "The picture on Design. These never change the "
                              "STL, the g-code or the simulation.")
        pv = ttk.Frame(host)
        pv.grid(row=3, column=0, sticky="ew")
        self._settings_preview_rows(pv)
        gui_widgets.hairline(host, row=4, column=0, sticky="ew", pady=10)

        # STL & SIMULATION: the designer's Quality card
        lab = ttk.Label(host, text="STL and simulation",
                        style="Section.TLabel")
        lab.grid(row=5, column=0, sticky="w", pady=(0, 4))
        gui_tips.add_tip(lab, "What Generate builds, Save exports and the "
                              "simulation plays. These never change the "
                              "live preview, except through “Preview at "
                              "export quality”.")
        box = ttk.Frame(host)
        box.grid(row=7, column=0, sticky="ew")
        box.columnconfigure(0, weight=1)
        self._settings_lend(box)
        view = self._gce_panel_quality(box)
        if view is not None:
            view.settle()
        self._settings_view = view

    def _settings_preview_rows(self, parent):
        """The Live-preview group, on the designer's own form builder."""
        import gui_form
        from gui_scaffold import CURVE_QUALITY_ORDER, CURVE_QUALITY_VAL2LBL
        parent.columnconfigure(0, weight=0)
        F = gui_form.Form(parent)
        F.check("Disable preview", self.pv_disabled,
                "Stops the live preview from rebuilding, for every collector "
                "and every scaffold. A large design can take minutes to "
                "preview; with this ticked the app runs at the speed of "
                "Generate alone. The same switch as the designer's.")
        F.check("Reduce detail away from the camera", self.pv_lod,
                "Draws full detail where the camera looks and fewer points "
                "elsewhere, so a large design stays live. Untick it to draw "
                "every point everywhere; a large design is then shown at "
                "reduced quality sooner. The STL never changes.")
        F.entry("Tube facets", self.pv_tube_sides,
                "How many flat sides the picture's tubes get. Fewer is "
                "quicker to draw. The STL has its own (below).")
        cq = F.combo(
            "Curve quality", self._pv_curve_quality_label,
            [CURVE_QUALITY_VAL2LBL[v] for v in CURVE_QUALITY_ORDER],
            "How closely the picture follows a curve laid by the jet at a "
            "turnaround, in fiber diameters of allowed error. Draft is the "
            "quick one the picture is meant for. The STL and the simulation "
            "have their own (below).").field
        cq.bind("<<ComboboxSelected>>", self._pv_curve_quality_from_label)
        fill = F.entry(
            "Corner resolution", self.pv_fill_per_tau,
            "How finely the picture samples the jet's catch-up through a "
            "turnaround or a fiber start, in samples per lag time. Only "
            "applies with Jet lag on (the Physics page). The STL and the "
            "simulation have their own (below).",
            unit="per lag time", width="small").field
        auto = F.check(
            "Auto corner resolution", self.pv_auto_corner_grid,
            "Adds samples to the picture wherever the drawn fiber would cut a "
            "corner, and nowhere else, at the Curve quality above. The STL's "
            "own box is below.").field
        # greyed with the physics transform, as the export's pair is
        self._settings_grey_with_physics((fill, auto))

    def _settings_grey_with_physics(self, widgets):
        var = getattr(self, "sim_physics_deposit", None)
        if var is None:
            return

        def sync(*_a):
            state = "normal" if var.get() else "disabled"
            for w in widgets:
                try:
                    self._set_entry_state(w, state)
                except tk.TclError:
                    pass
        sync()
        self._settings_traces.append((var, var.trace_add("write", sync)))

    # -- This design: my defaults -------------------------------------------- #
    #: persist keys (gui_presets._persist_map) each This-design section owns,
    #: plus "app.gen_render", Build quality, which no preset carries
    _DESIGN_KEYS = {
        # not the printer's output settings (spelling, heat wait, arcs, the
        # height rows, the custom line): Setup holds them and the Machine
        # preset saves them, and a design default applied at boot would
        # override the printer's preset
        "output": ("s.exit_move", "s.exit_margin", "s.make_stl",
                   "s.travel_in_stl", "s.travel_gcode_line",
                   "s.deposition_order"),
        "quality": ("s.faces", "s.sag_mode", "s.sag_reset",
                    "s.sag_reset_layers", "s.sag_resolution", "s.mesh_tol",
                    "s.fill_per_tau", "s.curve_quality", "s.auto_corner_grid",
                    "pv.disabled", "pv.lod", "pv.tube_sides",
                    "pv.curve_quality",
                    "pv.fill_per_tau", "pv.auto_corner_grid",
                    "app.gen_render"),
    }

    def _design_default_vars(self, section):
        """{key: Tk var} for `section`'s settings, skipping any this build
        does not have."""
        pm = self._persist_map()
        out = {}
        for k in self._DESIGN_KEYS[section]:
            var = (getattr(self, "gen_render", None) if k == "app.gen_render"
                   else pm.get(k))
            if var is not None:
                out[k] = var
        return out

    @staticmethod
    def _design_default_read(key, var):
        """The value to store: what the var holds, except Build quality,
        which holds a label and is kept as its stable engine value."""
        v = var.get()
        if key == "app.gen_render":
            from gui_common import RENDER_LBL2VAL
            return RENDER_LBL2VAL.get(v, v)
        return v

    @staticmethod
    def _design_default_write(key, var, value):
        if key == "app.gen_render":
            from gui_common import RENDER_VAL2LBL
            value = RENDER_VAL2LBL.get(value, value)
        var.set(value)

    def _settings_defaults_strip(self, footer, section):
        gui_widgets.hairline(footer).pack(fill="x", pady=(0, 8),
                                          padx=(0, 0))
        strip = ttk.Frame(footer)
        strip.pack(fill="x")
        strip.columnconfigure(2, weight=1)
        mk = ttk.Button(strip, text="Make these my defaults",
                        command=lambda: self._settings_make_default(section))
        mk.grid(row=0, column=0, sticky="w")
        gui_tips.add_tip(mk, "Remember every setting on this page as what a "
                             "new design starts from. A preset you load "
                             "later brings its own values.")
        rs = ttk.Button(strip, text="Reset to my defaults",
                        command=lambda: self._settings_reset_default(section))
        rs.grid(row=0, column=1, sticky="w", padx=(6, 0))
        gui_tips.add_tip(rs, "Put every setting on this page back to your "
                             "defaults, or to the app's defaults if you have "
                             "set none.")
        self._settings_default_note = tk.StringVar(
            value=self._settings_default_text(section))
        ttk.Label(strip, textvariable=self._settings_default_note,
                  style="Hint.TLabel", wraplength=220,
                  justify="left").grid(row=0, column=2, sticky="w",
                                       padx=(12, 0))

    def _settings_default_text(self, section):
        have = gui_prefs.get("design_defaults", {}) or {}
        mine = [k for k in self._DESIGN_KEYS[section] if k in have]
        return ("Using your defaults" if mine
                else "Using the shipped values")

    def _settings_make_default(self, section):
        saved = dict(gui_prefs.get("design_defaults", {}) or {})
        for k, var in self._design_default_vars(section).items():
            saved[k] = self._design_default_read(k, var)
            if k in getattr(self, "_field_defaults", {}):
                # a preset that omits this key resets to it from now on
                self._field_defaults[k] = var.get()
        gui_prefs.update(design_defaults=saved)
        self._settings_default_note.set("Saved. New designs start from these.")
        self.status.set("Saved as the defaults for new designs")

    def _settings_reset_default(self, section):
        saved = gui_prefs.get("design_defaults", {}) or {}
        shipped = getattr(self, "_shipped_defaults", {}) or {}
        for k, var in self._design_default_vars(section).items():
            if k in saved:
                self._design_default_write(k, var, saved[k])
            elif k in shipped:
                self._design_default_write(k, var, shipped[k])
        self._settings_sync_labels()
        self._settings_show(section)
        self.status.set("Settings reset to your defaults")

    def _settings_sync_labels(self):
        """Comboboxes show a label while the var holds the engine token."""
        for fn in ("_sync_curve_quality_label", "_sync_pv_curve_quality_label"):
            getattr(self, fn, lambda: None)()

    def _apply_design_defaults(self):
        """Boot: put the saved defaults on the design, after the boot default
        presets, so they are what a new design starts from. Remembers the
        shipped value of every key first (`_shipped_defaults`) for "Reset to
        my defaults" when none were saved."""
        saved = gui_prefs.get("design_defaults", {}) or {}
        base = dict(getattr(self, "_field_defaults", {}))
        self._shipped_defaults = {}
        for section in self._DESIGN_KEYS:
            for k, var in self._design_default_vars(section).items():
                self._shipped_defaults[k] = (
                    base[k] if k in base else self._design_default_read(k, var))
        if not isinstance(saved, dict):
            return
        for section in self._DESIGN_KEYS:
            for k, var in self._design_default_vars(section).items():
                if k not in saved:
                    continue
                try:
                    self._design_default_write(k, var, saved[k])
                except (tk.TclError, ValueError):
                    continue
                if k in getattr(self, "_field_defaults", {}):
                    self._field_defaults[k] = var.get()
        self._settings_sync_labels()

    # -- appearance --------------------------------------------------------- #
    def _settings_toggle_dark(self):
        self._toggle_theme()
        # the border frame is plain tk, so re-open to repaint it
        self.root.after_idle(self.open_settings)

    def _settings_toggle_perspective(self):
        import gui_preview
        import gui_widgets as gw
        import vtk_helpers
        on = bool(self._settings_persp.get())
        gui_prefs.update(perspective=on)
        vtk_helpers.set_prefer_perspective(on)
        # every view on show follows now; one opened later reads the pref
        for panel in list(gui_preview._PANELS) + list(gw._REGISTRY):
            fn = getattr(panel, "set_perspective", None)
            if fn is not None:
                try:
                    fn(on)
                except tk.TclError:
                    pass
        self.status.set("3D views: %s projection" % ("perspective" if on else "orthographic"))

    def _settings_toggle_origin(self):
        import gui_preview
        import gui_widgets as gw
        import vtk_helpers
        on = bool(self._settings_origin.get())
        gui_prefs.update(show_origin=on)
        vtk_helpers.set_prefer_origin(on)
        for panel in list(gui_preview._PANELS) + list(gw._REGISTRY):
            fn = getattr(panel, "set_origin_visible", None)
            if fn is not None:
                try:
                    fn(on)
                except tk.TclError:
                    pass
        self.status.set("G-code zero %s in 3D views" % ("shown" if on else "hidden"))

    # -- display units ------------------------------------------------------ #
    def _settings_set_unit(self, quantity, u):
        gui_units.set_unit(quantity, u)
        # the read-only readouts that print a converted unit
        for name in ("_refresh_phys_summaries", "_update_phys_readout",
                     "_cal_refresh_summaries", "_ds_refresh"):
            fn = getattr(self, name, None)
            if fn is not None:
                fn()
        self.status.set(f"{gui_units.LABELS[quantity]} shown in {u}")

    # -- default presets ---------------------------------------------------- #
    def _settings_defaults(self, body, r):
        """What opens at startup: a printer and a design for each collector, and
        one physics."""
        import gui_presets
        self._settings_default_vars = {}
        stores = getattr(self, "_pstores", {})
        kinds = [(k, n) for k, n in _DEFAULT_KINDS if stores.get(k)]
        per = [(k, n) for k, n in kinds
               if list(stores[k]["ptr_keys"]) != [None]]
        t = ttk.Frame(body)
        t.grid(row=r, column=0, columnspan=3, sticky="ew")
        t.columnconfigure(0, minsize=gui_fonts.dpi_px(t, 130))
        for c in range(1, len(per) + 1):
            t.columnconfigure(c, weight=1, uniform="default")

        def box(row, col, kind, mode):
            st = stores[kind]
            var = tk.StringVar(value=st["defaults"].get(mode) or _NONE)
            cb = ttk.Combobox(t, textvariable=var, state="readonly",
                              values=[_NONE] + [p["name"]
                                                for p in st["presets"]])
            cb.grid(row=row, column=col, sticky="ew", padx=(8, 0), pady=2)
            cb.bind("<<ComboboxSelected>>",
                    lambda _e: self._settings_set_default(kind, mode,
                                                          var.get()))
            # its name is the row's and the column's together
            cb._finder_label = "Default %s" % dict(kinds)[kind].lower() + (
                ", %s" % gui_presets.AXIS_SHORT.get(mode, mode)
                if mode else "")
            self._settings_default_vars[(kind, mode)] = var
        k = 0
        if per:
            for c, (_kind, name) in enumerate(per, start=1):
                ttk.Label(t, text=name, style="Hint.TLabel").grid(
                    row=0, column=c, sticky="w", padx=(8, 0))
            modes = []
            for kind, _n in per:
                modes += [m for m in stores[kind]["ptr_keys"]
                          if m not in modes]
            for mode in modes:
                k += 1
                lab = ttk.Label(t, text=gui_presets.AXIS_SHORT.get(mode,
                                                                   mode))
                lab.grid(row=k, column=0, sticky="w", pady=2)
                gui_tips.add_tip(
                    lab, "Loads when the app starts."
                    if mode == gui_presets.BOOT_AXIS_MODE else
                    "Loads when you switch the collector to it.")
                for c, (kind, _n) in enumerate(per, start=1):
                    if mode in stores[kind]["ptr_keys"]:
                        box(k, c, kind, mode)
        for kind, name in kinds:
            if (kind, name) in per:
                continue
            k += 1
            lab = ttk.Label(t, text=name)
            lab.grid(row=k, column=0, sticky="w", pady=2)
            gui_tips.add_tip(lab, "Loads when the app starts.")
            box(k, 1, kind, None)
        return r + 1

    def _settings_set_default(self, kind, mode, name):
        """Point `kind`'s `mode` default at `name` (or clear it), through the
        same `_commit_presets` the Presets card's button uses."""
        st = self._pstores[kind]
        name = None if name == _NONE else name
        st["defaults"][mode] = name
        idx = self._preset_name_index(kind, name) if name else None
        noun = st["noun"]
        if name:
            status = f"“{name}” is now the default {noun}."
        else:
            status = f"No default {noun}."
        self._commit_presets(kind, idx, status)

    # -- files --------------------------------------------------------------- #
    def _settings_dir_show(self):
        """The folder, or what Save as does without one."""
        self._settings_dir.set(gui_prefs.get("save_dir", "")
                               or "The last folder used")

    def _settings_pick_dir(self):
        start = gui_prefs.get("save_dir", "") or None
        d = filedialog.askdirectory(parent=self.root, initialdir=start,
                                    title="Default Save-as folder")
        if d:
            gui_prefs.update(save_dir=d)
            self._settings_dir_show()
            self.status.set(f"Save dialogs open in {d}")

    def _settings_clear_dir(self):
        gui_prefs.update(save_dir="")
        self._settings_dir_show()
        self.status.set("Save dialogs open in the last folder used")

    # -- messages ------------------------------------------------------------ #
    def _settings_hidden_sync(self):
        n = gui_prefs.hidden_count()
        self._settings_hidden_var.set(
            "%d hidden" % n if n else "None hidden")
        self._settings_hidden_btn.state(["!disabled"] if n else ["disabled"])

    def _settings_show_hidden(self):
        gui_prefs.reset_hidden()
        self._settings_hidden_sync()
        self.status.set("Hidden messages restored")
