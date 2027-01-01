#!/usr/bin/env python3
"""gui_history.py -- the "Print history" page + capture hooks.

A lab-notebook layer over the twin: every Generate is auto-recorded (a full parameter
snapshot + timestamp + status + a fiber thumbnail), you promote the good runs into a
curated saved log with a note, and a run's DETAIL sheet shows its HEADLINE parameters
and notes, reproduces it, diffs two runs, edits a saved run, and exports it as a CSV
or a PDF run sheet.

Split of responsibility:
  * mew_history.py  -- the headless engine (store / diff / headline / CSV / optional
                       PDF). NO Tk/VTK.
  * this file       -- the Tk half: the capture hooks called from gui_run, and the
                       Results-section tab. Plain ttk so ONE builder serves the classic
                       dev UI and the modern shell.

Capture rides the single Generate choke point in gui_run.py, so it is UI-agnostic:
`_history_on_run_start` snapshots the fields when a run launches, and
`_history_on_run_finish` finalizes status/outputs and -- when the run produced an STL
-- fires an offscreen `stl_viewer --thumbnail` subprocess into the persistent history/
dir, because session outputs are otherwise swept on close. Both are called through a
`hasattr` guard in gui_run, so an App assembled without _HistoryMixin is a no-op.

Reproduce is the inverse of the snapshot: `_apply_preset_for_kind` per kind, which is
the preset-load path, so the trace-muting `_loading_preset` guard and the per-kind
re-sync come for free.

Part of the gcode_to_fibers_gui split; see gui_common.py.
"""
import datetime
import gui_prefs
import os
import secrets
import subprocess
import threading
import tkinter.font as tkfont

from gui_common import *
import gui_fonts
import gui_form
import gui_tips
import gui_units
import gui_widgets

# The engine degrades gracefully: a missing engine drops the page (the
# Calibration posture). CSV always works; the PDF button is greyed when reportlab
# is absent (mew_history.HAS_REPORTLAB).
try:
    import mew_history
    _HAVE_HISTORY = True
except Exception:  # noqa: BLE001
    _HAVE_HISTORY = False

# The saved-log graph uses the optional-matplotlib plumbing:
# analysis_plots supplies the GUI-agnostic figure builder, the tkagg backend embeds
# it. Absent either, the graph panel shows a hint (the runs list still works).
try:
    import analysis_plots
    _HAVE_PLOTS = bool(analysis_plots.HAVE_MPL)
except Exception:  # noqa: BLE001
    analysis_plots = None
    _HAVE_PLOTS = False
try:
    from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
    _HAVE_MPL_TK = _HAVE_PLOTS
except Exception:  # noqa: BLE001
    _HAVE_MPL_TK = False


def _basename(p):
    return os.path.basename(p) if p else None


def _when(record):
    """A run's date and time as the list shows it, the name a person knows
    it by (the id's random suffix means nothing to them)."""
    return (record.get("ts", "") or record.get("id", "run")).replace(
        "T", " ")[:16]


def _run_values(record):
    """The run's size, layers, fiber diameter and speed for the table, as
    (text, sort value) pairs in the headings' units. Blank where the record
    does not say, and for a calibration print, whose design fields describe the
    design that was open."""
    out = {k: ("", 0.0) for k in ("size", "layers", "fiber", "speed")}
    if (record.get("source") or record.get("mode")) in ("calibration",
                                                        "gcode"):
        return out
    flat = mew_history._flat_params(record)

    def num(key):
        try:
            return float(str(flat.get(key, "")).strip())
        except ValueError:
            return None
    n = gui_units.fmt_number
    if record.get("collector") == "mandrel":
        d, length = num("m.diameter"), num("m.length")
        if d and length:
            out["size"] = ("Ø%s × %s" % (n(d), n(length)), d * length)
    else:
        w, h = num("s.width"), num("s.height")
        if w and h:
            out["size"] = ("%s × %s" % (n(w), n(h)), w * h)
        elif w:
            out["size"] = (n(w), w)
    v = num("s.layers")
    if v is not None:
        out["layers"] = (n(v), v)
    for col, key, q, unit in (("fiber", "s.diameter", "fiber_d", "mm"),
                              ("speed", "s.speed", "speed", "mm/min")):
        v = num(key)
        if v is not None:
            v *= gui_units.factor(q, unit, gui_units.unit(q))
            out[col] = (n(v), v)
    return out


# The runs table: (column, heading, unit quantity, width, numeric). A numeric
# column is right-aligned.
_HIST_COLS = (
    ("when", "Date", None, 130, False),
    ("title", "Title", None, 150, False),
    ("mode", "Made in", None, 150, False),
    ("result", "Result", None, 80, False),
    ("size", "Size (mm)", None, 80, True),
    ("layers", "Layers", None, 60, True),
    ("fiber", "Fiber", "fiber_d", 90, True),
    ("speed", "Speed", "speed", 110, True),
)

# What Compare leaves out: settings that never reach the g-code.
_GROUP_WORDS = {"scaffold": "Design", "machine": "Printer & collector",
                "calibration": "Physics", "sweep": "Calibrate"}


def _grid_ink(pal):
    """The plot's grid lines: a step from the plot's own fill toward its text.
    The page's hairline vanishes on a dark plot."""
    def rgb(c):
        return [int(c[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(
        round(a + (b - a) * 0.15) for a, b in
        zip(rgb(pal.get("field", pal["card"])), rgb(pal["fg"])))


def _plot_family():
    """The app's body face by a name matplotlib can draw, or None. It reads font
    files, not the faces registered for this process, so it is handed the
    bundled one."""
    from matplotlib import font_manager
    want = tkfont.nametofont("MewBody").actual("family")
    if any(f.name == want for f in font_manager.fontManager.ttflist):
        return want
    for folder in gui_fonts._font_dirs():
        for at, _dirs, files in os.walk(folder):
            if "LiberationSans-Regular.ttf" in files:
                font_manager.fontManager.addfont(
                    os.path.join(at, "LiberationSans-Regular.ttf"))
                return "Liberation Sans"
    return None


class _HistoryMixin:
    # ------------------------------------------------------------------ #
    # capture (called from gui_run via hasattr guards)
    # ------------------------------------------------------------------ #
    def _hist_store(self):
        """The per-user HistoryStore, created (and cached) on first use so capture
        works in BOTH UIs without touching __init__. Tests may preset
        `self.history_store` to a tmp dir; this returns that when present."""
        store = getattr(self, "history_store", None)
        if store is None:
            store = mew_history.HistoryStore(os.path.join(USER_DATA_DIR, "history"))
            self.history_store = store
        return store

    def _history_app_version(self):
        """Short git hash of the running build, cached; "" when git is unavailable
        (e.g. a frozen exe with no repo). CREATE_NO_WINDOW so the git spawn never
        flashes a console window on Windows (same flag the worker/thumbnail use)."""
        v = getattr(self, "_hist_app_version", None)
        if v is None:
            try:
                with open(resource_path("mewracle_build_version.txt"),
                          encoding="utf-8") as fh:
                    v = fh.read().strip()
            except OSError:
                v = ""
            try:
                if not v:
                    flags = 0x08000000 if IS_WINDOWS else 0   # CREATE_NO_WINDOW
                    v = subprocess.check_output(
                        ["git", "rev-parse", "--short", "HEAD"], cwd=HERE,
                        stderr=subprocess.DEVNULL, text=True,
                        creationflags=flags).strip()
            except Exception:  # noqa: BLE001
                v = ""
            self._hist_app_version = v
        return v

    def _history_on_run_start(self, mode, args):
        """Snapshot the fields at Generate time into a pending record; finalized in
        _history_on_run_finish. Called from gui_run.run() AFTER the progress bar
        starts, so nothing here is on the user-visible Generate latency path. Just a
        widget-read snapshot (~1 ms); the git build hash is looked up ONCE in a
        background thread (a git spawn can stall seconds on Windows/Defender) and the
        finish hook reads whatever the cache holds -- no title left blank vs slow."""
        if not _HAVE_HISTORY:
            return
        if not self._hist_store().capture_enabled():
            self._pending_history = None      # so the finish hook is a clean no-op
            return
        if not getattr(self, "_hist_appver_started", False):
            self._hist_appver_started = True
            threading.Thread(target=self._history_app_version, daemon=True).start()
        params = {k: self._snapshot_for_kind(k) for k in mew_history.PARAM_GROUPS}
        now = datetime.datetime.now()
        self._pending_history = {
            "id": now.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2),
            "ts": now.isoformat(timespec="seconds"),
            "mode": mode,
            "source": self._history_source(mode),
            "collector": (self.s_collector.get()
                          if hasattr(self, "s_collector") else ""),
            "params": params,
            "argv": [str(a) for a in args],
            "title": "",              # named by the user when saved to the log
        }
        if mode == "calibration":
            # which Calibrate type built it: the form groups hold every
            # type's fields, so Reproduce needs this to open the right one
            cal_type = getattr(self, "_cal_type", lambda: None)()
            if cal_type:
                self._pending_history["cal_type"] = cal_type
            kind = getattr(self, "sw_vars", {}).get("kind")
            self._pending_history["collector"] = (
                "mandrel" if kind is not None and kind.get()
                in getattr(self, "_SW_ROTARY_KINDS", ()) else "plate")

    def _history_source(self, mode):
        """Which page started this run. The G-code window builds its design
        through the designer's own "scaffold" run (`_gce_dispatch`), so `mode`
        alone recorded a G-code window Generate as the Scaffold designer's."""
        if mode == "gcode" or getattr(self, "_gce_dispatch", None):
            return "gcode_window"
        return mode

    def _history_on_run_finish(self, status, exit_code):
        """Finalize + append the pending record; fire an offscreen thumbnail when
        the run produced an STL. Called from gui_run._on_finished (all branches)."""
        if not _HAVE_HISTORY:
            return
        pending = getattr(self, "_pending_history", None)
        if not pending:
            return
        self._pending_history = None
        store = self._hist_store()

        rec = dict(pending)
        rec["status"] = status
        rec["exit_code"] = exit_code
        rec["app_version"] = getattr(self, "_hist_app_version", "") or ""
        rec["outputs"] = {"gcode": None, "stl": None, "depo": None}
        rec["thumb"] = None
        rec["error"] = ""

        # Outputs / thumbnail / archivable g-code ONLY for a successful run -- on a
        # failure last_stl/last_gcode may still hold a PREVIOUS run's files, which
        # would attribute stale outputs (and a stale g-code copy on promote) to this
        # one. A cancel scrubs+reconciles them, but a plain failure does not.
        if status == "ok":
            gco = getattr(self, "last_gcode", None)
            stl = getattr(self, "last_stl", None)
            rec["outputs"] = {"gcode": _basename(gco), "stl": _basename(stl),
                              "depo": _basename(getattr(self, "last_depo", None))}
            # keep the current-session absolute g-code path in memory (not persisted
            # -- it lives in the session scratch and is swept on close) so "keep
            # g-code copy" on promote can archive it while it still exists
            if not hasattr(self, "_hist_abs_gcode"):
                self._hist_abs_gcode = {}
            files = (self._hist_calibration_files(rec["id"])
                     if rec.get("source") == "calibration" else None)
            if files:
                # one entry, every file the print leaves the app as
                self._hist_abs_gcode[rec["id"]] = files
                rec["outputs"]["gcode_files"] = [os.path.basename(f)
                                                 for f in files]
            elif gco and os.path.isfile(gco):
                self._hist_abs_gcode[rec["id"]] = gco
            # the scaffold preview thumbnail -- only when the run generated a
            # scaffold (an STL on disk). g-code-only / preview quality -> no image.
            if stl and os.path.isfile(stl):
                try:
                    os.makedirs(store.thumbs_dir, exist_ok=True)
                    thumb_abs = os.path.join(store.thumbs_dir, rec["id"] + ".png")
                    cmd = worker_cmd("worker:viewer", stl, "--thumbnail", thumb_abs,
                                     unbuffered=False)
                    flags = 0x08000000 if IS_WINDOWS else 0   # CREATE_NO_WINDOW
                    subprocess.Popen(cmd, cwd=HERE, creationflags=flags)
                    rec["thumb"] = os.path.join("thumbs", rec["id"] + ".png")
                except Exception:  # noqa: BLE001 -- a failed thumb must not lose the rec
                    rec["thumb"] = None

        store.append(rec)
        if hasattr(self, "_hist_tree"):        # tab is built -> refresh it live
            try:
                self._hist_refresh()
                # the run just made is the one to look at, whichever was chosen
                self._hist_tree.selection_set(rec["id"])
                self._hist_tree.see(rec["id"])
            except Exception:  # noqa: BLE001
                pass

    def _hist_calibration_files(self, run_id):
        """A calibration print leaves the app as one file per slide (one per
        rung of a temperature ladder), the bytes Save g-code as… writes.
        Write that same set into the session folder now, while the result
        is the one this run built, so Save run… can keep all of it."""
        exp = getattr(self, "_sw_export_gcode", None)
        if not callable(exp) or getattr(self, "_sw_result", None) is None:
            return None
        folder = os.path.join(self.session_dir, "history_files", run_id)
        try:
            os.makedirs(folder, exist_ok=True)
            names = exp(folder, self._sw_default_name(), False)
        except OSError:
            return None
        files = [os.path.join(folder, n) for n in names
                 if n.lower().endswith(".gcode")]
        return files or None

    def reproduce_run(self, record):
        """Re-arm every field from a run's grouped snapshot (the inverse of capture).
        Delegates to _apply_preset_for_kind per kind -- the preset-load path, so the
        `_loading_preset` trace-muting and each kind's re-sync happen for us."""
        params = record.get("params") or {}
        zero_was = self._hist_zero_now()
        for kind in mew_history.PARAM_GROUPS:
            data = params.get(kind)
            if data:
                self._apply_preset_for_kind(kind, data)
        # a run restores the zero it printed with together with its Start
        # X/Y (`_zero_design_loaded` is for saved designs, not runs): when
        # that is not where the printer's zero was, say so, since the zero
        # is the printer's setting and every later design is measured from it
        zero_is = self._hist_zero_now()
        zero = ""
        if zero_was and zero_is and (
                abs(zero_was[0][0] - zero_is[0][0]) > 1e-9
                or abs(zero_was[0][1] - zero_is[0][1]) > 1e-9):
            zero = ", printer zero moved from %s to %s" % (zero_was[1],
                                                           zero_is[1])
        # a calibration print is generated on Calibrate, so go there; any
        # other run is generated from wherever Generate is pressed
        calib = record.get("source") == "calibration"
        if calib:
            try:
                self._nav_select("calibration")
                var = getattr(self, "_cal_tab_var", None)
                if var is not None and record.get("cal_type"):
                    var.set(record["cal_type"])
            except Exception:  # noqa: BLE001 -- the settings are loaded anyway
                calib = False
        self.status.set("Loaded the settings of the run of " + _when(record)
                        + zero)

    # ------------------------------------------------------------------ #
    # the tab -- a list (broad history <-> saved log) that opens a DETAIL sheet
    # ------------------------------------------------------------------ #
    def _build_history_tab(self, nb):
        """Append the Print-history page to `nb` (no-op if the engine is absent --
        the shell then registers no page). Mounted by gui_shell like Machine link.

        A table of runs beside the selected run's details. The full history and
        the saved runs are two STACKED tree frames under a segmented toggle, NOT
        an inner ttk.Notebook (test_ui_shell.no_inner_notebooks)."""
        if not _HAVE_HISTORY:
            return
        margin = gui_fonts.PAGE_MARGIN
        page = ttk.Frame(nb, padding=(margin, 8))
        page.columnconfigure(0, weight=1)
        page.rowconfigure(2, weight=1)

        head = ttk.Frame(page)
        head.grid(row=0, column=0, sticky="ew", pady=(0, gui_fonts.SP["m"]))
        ttk.Label(head, text="Print history", style="Title.TLabel").pack(
            side="left")
        # auto-capture toggle -- persisted in the store's config.json, so it survives
        # restarts and gates _history_on_run_start without touching the preset map
        self._hist_capture_var = tk.BooleanVar(
            value=self._hist_store().capture_enabled())
        cap = ttk.Checkbutton(head, text="Record every Generate",
                              variable=self._hist_capture_var,
                              command=self._hist_toggle_capture)
        cap.pack(side="right")
        gui_tips.add_tip(cap, "Runs that are not saved are removed after "
                              "30 days.")

        # the list's toolbar, over the list it acts on
        self._hist_view = tk.StringVar(value="history")
        bar = gui_form.exempt(ttk.Frame(page),
                              "the runs list's toolbar, not a parameter row")
        bar.grid(row=1, column=0, sticky="ew")
        gui_widgets.SegmentedBar(
            bar, options=(("history", "All runs"), ("saved", "Saved")),
            variable=self._hist_view,
            command=lambda _v=None: self._hist_switch_view()).pack(side="left")

        def button(text, cmd, tip=None, side="left", padx=(4, 0)):
            b = ttk.Button(bar, text=text, command=cmd)
            b.pack(side=side, padx=padx)
            if tip:
                gui_tips.add_tip(b, tip)
            return b
        repro = button("Load settings", self._hist_reproduce,
                       "Set every page to the selected run's settings.",
                       padx=(12, 0))
        diff = button("Compare", self._hist_diff,
                      "List the settings that differ between two selected "
                      "runs.")
        promote = button("Save run…", self._hist_promote,
                         "Keep the selected run, with a title and notes.")
        delete = button("Delete", self._hist_delete)
        button("Add print…", self._hist_new_manual,
               "Record a print that was not generated here.", side="right")
        # each button waits for a selection it can act on: one run, exactly
        # two, or any
        self._hist_sel_btns = ((repro, "one"), (diff, "two"),
                               (promote, "one"), (delete, "any"))

        split = ttk.Panedwindow(page, orient="horizontal")
        split.grid(row=2, column=0, sticky="nsew", pady=(8, 8))
        # both tree frames occupy the SAME cell; one is grid_remove()d at a time
        container = ttk.Frame(split)
        container.columnconfigure(0, weight=1)
        container.rowconfigure(0, weight=1)
        self._hist_sort = {}
        self._hist_tree, self._hist_recmap, self._hist_frame = \
            self._hist_make_tree(container)
        # the SAVED view is split in half vertically: the runs list on top, a
        # time-series graph panel below (All runs stays a plain full list)
        self._hist_saved_tree, self._hist_saved_recmap, self._hist_saved_frame = \
            self._hist_make_saved_pane(container)
        self._hist_saved_frame.grid_remove()
        split.add(container, weight=1)
        split.add(self._hist_build_details(split), weight=0)

        for tree in (self._hist_tree, self._hist_saved_tree):
            tree.bind("<<TreeviewSelect>>",
                      lambda _e: self._hist_selected(), add="+")

        self._hist_refresh()
        nb.add(page, text="Print history")

    def _hist_switch_view(self):
        """Raise the full list or the saved one per the segmented toggle."""
        if self._hist_view.get() == "saved":
            self._hist_frame.grid_remove()
            self._hist_saved_frame.grid()
        else:
            self._hist_saved_frame.grid_remove()
            self._hist_frame.grid()
        self._hist_selected()

    def _hist_selected(self):
        self._hist_sync_buttons()
        self._hist_show_details()
        self._hist_graph_later()

    def _hist_sync_buttons(self):
        """Grey each toolbar button the visible list's selection cannot feed."""
        n = len(self._hist_selected_records())
        saved = self._hist_view.get() == "saved"
        ok = {"one": n == 1, "two": n == 2, "any": n >= 1}
        for btn, need in getattr(self, "_hist_sel_btns", ()):
            on = ok[need] and not (saved and btn is self._hist_sel_btns[2][0])
            try:
                btn.state(["!disabled"] if on else ["disabled"])
            except tk.TclError:
                pass

    def _hist_new_tree(self, parent):
        """Build a scrolled runs Treeview as a child of `parent`; return (tree,
        frame) with the frame UNGRIDDED (the caller places it). Shared by the
        full list and the saved split pane."""
        frame = ttk.Frame(parent)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        tree = ttk.Treeview(frame, columns=[c[0] for c in _HIST_COLS],
                            show="headings", selectmode="extended", height=8)
        for col, _head, _q, width, numeric in _HIST_COLS:
            tree.heading(col, anchor="e" if numeric else "w",
                         command=lambda cc=col, t=tree:
                         self._hist_sort_column(t, cc))
            tree.column(col, width=gui_fonts.dpi_px(tree, width),
                        minwidth=gui_fonts.dpi_px(tree, 48),
                        anchor="e" if numeric else "w",
                        stretch=col in ("title", "mode"))
        sb = gui_widgets.AutoScrollbar(frame, orient="vertical",
                                       command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        empty = ttk.Label(tree, style="Hint.TLabel", background="")
        gui_form.mark(empty, "live")
        tree._mew_empty = empty
        self._hist_sort[str(tree)] = ("when", True)     # newest first
        tree.bind("<Button-3>", self._hist_menu)
        tree.bind("<F5>", lambda _e: self._hist_refresh())
        tree.bind("<Delete>", lambda _e: self._hist_delete())
        tree.bind("<Double-1>", self._hist_double)
        return tree, frame

    def _hist_double(self, event):
        """Double-click a run: its title and notes."""
        tree, _rm, saved = self._hist_active()
        if tree.identify_region(event.x, event.y) != "cell":
            return
        recs = self._hist_selected_records()
        if len(recs) == 1:
            (self._hist_edit if saved else self._hist_promote_dialog)(recs[0])

    def _hist_menu(self, event):
        """The selection's commands, where the pointer is."""
        tree, _rm, saved = self._hist_active()
        row = tree.identify_row(event.y)
        if row and row not in tree.selection():
            tree.selection_set(row)
        recs = self._hist_selected_records()
        m = tk.Menu(self.root, tearoff=False)

        def item(label, cmd, on=True):
            m.add_command(label=label, command=cmd,
                          state="normal" if on else "disabled")
        one = len(recs) == 1
        item("Load settings", self._hist_reproduce, one)
        item("Compare", self._hist_diff, len(recs) == 2)
        m.add_separator()
        if saved:
            item("Edit…", lambda: self._hist_edit(recs[0]), one)
        else:
            item("Save run…", self._hist_promote, one)
        self._hist_export_items(m, recs[0] if one else None)
        item("Delete", self._hist_delete, bool(recs))
        m.add_separator()
        item("Refresh", self._hist_refresh)
        try:
            m.tk_popup(event.x_root, event.y_root)
        finally:
            m.grab_release()

    def _hist_export_items(self, m, record):
        """Export CSV, Export PDF and the g-code the run kept, on menu `m`."""
        def item(label, cmd, on=True):
            m.add_command(label=label, command=cmd,
                          state="normal" if on and record else "disabled")
        item("Export CSV…", lambda: self._hist_export_csv(record))
        item("Export PDF…" if mew_history.HAS_REPORTLAB
             else "Export PDF… (needs reportlab)",
             lambda: self._hist_export_pdf(record),
             mew_history.HAS_REPORTLAB)
        kept = mew_history.kept_files(record) if record else []
        if kept:
            item("Save g-code…" if len(kept) == 1
                 else "Save %d g-code files…" % len(kept),
                 lambda: self._hist_save_kept(record))

    def _hist_make_tree(self, container):
        """A (Treeview, recmap, frame) triple gridded into `container` row 0 -- the
        full list."""
        tree, frame = self._hist_new_tree(container)
        frame.grid(row=0, column=0, sticky="nsew")
        return tree, {}, frame

    def _hist_make_saved_pane(self, container):
        """The SAVED view: `container`'s cell split in half vertically -- the
        runs list on top, the time-series graph panel below. Returns
        (tree, recmap, frame) matching _hist_make_tree so the view toggle can
        grid_remove() it exactly like the full list's frame."""
        frame = ttk.Frame(container)
        frame.grid(row=0, column=0, sticky="nsew")
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1, uniform="hist_half")
        frame.rowconfigure(1, weight=1, uniform="hist_half")
        tree, treeframe = self._hist_new_tree(frame)
        treeframe.grid(row=0, column=0, sticky="nsew")
        self._hist_build_graph_panel(frame).grid(row=1, column=0, sticky="nsew",
                                                  pady=(8, 0))
        return tree, {}, frame

    # ---- the selected run's details ---- #
    def _hist_build_details(self, parent):
        """The pane at the right: the selected run's picture, facts, main
        parameters and notes, and what can be done with that run's record."""
        pane = ttk.Frame(parent, padding=(12, 0, 0, 0))
        pane.columnconfigure(0, weight=1)
        pane.rowconfigure(0, weight=1)
        scroll = VScrollFrame(pane)
        scroll.grid(row=0, column=0, sticky="nsew")
        scroll.body.columnconfigure(0, weight=1)
        # the pane's width, which its text wraps to
        self._hist_det_w = gui_fonts.dpi_px(pane, 300)
        ttk.Frame(scroll.body, width=self._hist_det_w).grid(row=0, column=0)
        self._hist_det_host = scroll.body
        self._hist_det_body = None
        bar = self._hist_det_bar = ttk.Frame(pane)
        bar.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        self._hist_det_edit = ttk.Button(bar, text="Edit…",
                                         command=self._hist_edit_selected)
        exp = self._hist_det_export = ttk.Button(
            bar, text="Export…", command=self._hist_export_menu)
        exp.pack(side="left")
        return pane

    def _hist_edit_selected(self):
        recs = self._hist_selected_records()
        if len(recs) == 1:
            self._hist_edit(recs[0])

    def _hist_export_menu(self):
        recs = self._hist_selected_records()
        if len(recs) != 1:
            return
        m = tk.Menu(self.root, tearoff=False)
        self._hist_export_items(m, recs[0])
        b = self._hist_det_export
        try:
            m.tk_popup(b.winfo_rootx(), b.winfo_rooty() + b.winfo_height())
        finally:
            m.grab_release()

    def _hist_show_details(self):
        host = getattr(self, "_hist_det_host", None)
        if host is None:
            return
        if self._hist_det_body is not None:
            self._hist_det_body.destroy()
        body = self._hist_det_body = ttk.Frame(host)
        body.grid(row=1, column=0, sticky="nsew")
        recs = self._hist_selected_records()
        if len(recs) != 1:
            self._hist_det_bar.grid_remove()
            ttk.Label(body, style="Hint.TLabel",
                      text="%d runs selected" % len(recs) if recs
                      else "No run selected").pack(anchor="w")
            return
        record = recs[0]
        saved = self._hist_active()[2]
        self._hist_det_bar.grid()
        if saved:
            self._hist_det_edit.pack(side="left", padx=(0, 4),
                                     before=self._hist_det_export)
        else:
            self._hist_det_edit.pack_forget()
        width = self._hist_det_w

        thumb = record.get("thumb")
        path = os.path.join(self._hist_store().base_dir, thumb) if thumb else None
        if path and os.path.isfile(path):
            try:
                img = tk.PhotoImage(file=path)
                f = max(1, -(-img.width() // width))
                im = img.subsample(f, f)
                lbl = ttk.Label(body, image=im)
                lbl.image = im
                lbl.pack(anchor="w", pady=(0, 8))
            except tk.TclError:             # still being written
                pass
        ttk.Label(body, text=record.get("title") or _when(record),
                  style="Section.TLabel", wraplength=width,
                  justify="left").pack(anchor="w", pady=(0, 4))
        wrap = width - gui_fonts.dpi_px(body, 120)
        lists = []
        about = gui_widgets.PropertyList(body, (
            # an untitled run is headed by its date already
            ("when", "Date", _when(record) if record.get("title") else ""),
            ("mode", "Made in", mew_history.mode_label(record)),
            ("result", "Result", mew_history._result(record)),
            ("oper", "Operator", record.get("operator") or ""),
            ("tags", "Tags", ", ".join(record.get("tags") or ())),
            ("build", "Version", record.get("app_version") or ""),
        ), wrap=wrap)
        about.pack(anchor="w", fill="x")
        lists.append(about)

        def heading(text):
            gui_widgets.section_header(body, text).pack(
                anchor="w", pady=(12, 2))
        for section, rows in mew_history.headline_rows(record):
            heading(section)
            part = gui_widgets.PropertyList(
                body, [(label, label, val) for label, val in rows], wrap=wrap)
            part.pack(anchor="w", fill="x")
            lists.append(part)
        body.update_idletasks()
        names = max(p.grid_bbox(0, 0)[2] for p in lists)
        for p in lists:                 # one name column down the pane
            p.columnconfigure(0, minsize=names)
        if record.get("note"):
            heading("Notes")
            ttk.Label(body, text=record["note"], wraplength=width,
                      justify="left").pack(anchor="w")

    # ---- saved-log graph (bottom half of the saved view) ---- #
    def _hist_build_graph_panel(self, parent):
        """The plot under the saved runs: one process value over time. It
        follows the table and the drop-down. Without matplotlib a line of text
        says so and the table still works."""
        outer = ttk.Frame(parent)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(1, weight=1)

        ctl = gui_form.exempt(ttk.Frame(outer),
                              "the trend graph's toolbar, not a parameter row")
        ctl.grid(row=0, column=0, sticky="ew", padx=4, pady=(0, 4))
        ttk.Label(ctl, text="Plot").pack(side="left")
        self._hist_graph_vars = mew_history.process_headline_keys()   # [(key,label)]
        labels = [lbl for _k, lbl in self._hist_graph_vars]
        self._hist_graph_var = tk.StringVar(value=labels[0] if labels else "")
        tv = ttk.Combobox(ctl, textvariable=self._hist_graph_var,
                          values=labels, state="readonly", width=30)
        tv.pack(side="left", padx=(4, 8))
        tv._mew_view_only = True        # (gui_catalog.display_only)
        gui_tips.add_tip(tv, "Plotted over time for the selected runs, or "
                             "for all of them.")
        tv.bind("<<ComboboxSelected>>",
                lambda _e: self._hist_graph_later(), add="+")

        self._hist_graph_body = ttk.Frame(outer)
        self._hist_graph_body.grid(row=1, column=0, sticky="nsew")
        self._hist_graph_body.columnconfigure(0, weight=1)
        self._hist_graph_body.rowconfigure(0, weight=1)
        self._hist_graph_canvas = None
        # a figure is painted in the palette it was drawn with
        self._hist_graph_body.retheme = self._hist_graph_later
        gui_widgets.register(self._hist_graph_body)
        hint = ("" if _HAVE_MPL_TK else
                "Plots need matplotlib (pip install matplotlib)")
        # the graph's empty state -- a status, so it stays text
        gui_form.mark(ttk.Label(self._hist_graph_body, text=hint,
                                style="Hint.TLabel", wraplength=520),
                      "live").grid(row=0, column=0)
        return outer

    def _hist_graph_later(self):
        """Redraw the plot once the clicks that led to it have settled."""
        if not _HAVE_MPL_TK or not self._hist_active()[2]:
            return
        after = getattr(self, "_hist_graph_after", None)
        if after is not None:
            self.root.after_cancel(after)
        self._hist_graph_after = self.root.after(120,
                                                 self._hist_graph_selected)

    def _hist_graph_selected(self):
        """Draw the chosen value over time, across the selected saved runs, or
        all of them with fewer than two selected. A run with no number for it
        is left out, and the plot says how many were."""
        self._hist_graph_after = None
        if not _HAVE_MPL_TK:
            return
        recs = self._hist_selected_records()
        if len(recs) < 2:
            recs = list(self._hist_saved_recmap.values())
        label = self._hist_graph_var.get()
        key = next((k for k, lbl in self._hist_graph_vars if lbl == label), None)
        if key is None:
            return
        pts = mew_history.series_points(recs, key)      # run-identified points
        q, unit = mew_history.HEADLINE_UNITS.get(key, (None, ""))
        if q:
            scale = gui_units.factor(q, unit, gui_units.shown(q, unit))
            unit = gui_units.shown(q, unit)
            for p in pts:
                p["v"] *= scale
        for w in self._hist_graph_body.winfo_children():
            w.destroy()
        self._hist_graph_points = pts
        self._hist_graph_ax = self._hist_graph_annot = None
        self._hist_graph_canvas = None
        self._hist_graph_label, self._hist_graph_unit = label, unit
        if not pts:
            if recs:
                gui_form.mark(ttk.Label(
                    self._hist_graph_body, style="Hint.TLabel",
                    text="No numbers recorded for this setting"),
                    "live").grid(row=0, column=0)
            return
        pal = gui_widgets.palette()
        fig = analysis_plots.history_series_figure(
            [(p["t"], p["v"]) for p in pts], label=label, unit=unit,
            colours={"ground": pal["bg"], "plot": pal.get("field", pal["card"]),
                     "text": pal["fg"], "grid": _grid_ink(pal),
                     "line": pal.get("st_info", pal["select_bg"])},
            family=_plot_family())
        self._hist_graph_canvas = FigureCanvasTkAgg(fig, master=self._hist_graph_body)
        self._hist_graph_canvas.draw()
        tkw = self._hist_graph_canvas.get_tk_widget()
        tkw.configure(highlightthickness=0, bd=0)
        tkw.grid(row=0, column=0, sticky="nsew")
        # remember what's plotted so a click can name the run under the cursor
        self._hist_graph_ax = fig.axes[0] if fig.axes else None
        self._hist_graph_canvas.mpl_connect("button_press_event",
                                            self._hist_graph_click)

    def _hist_graph_click(self, event):
        """On a click in the graph, find the nearest plotted point (by pixel
        distance) and label it with its run in a callout on the plot. Clicks
        far from any point are ignored."""
        ax = getattr(self, "_hist_graph_ax", None)
        pts = getattr(self, "_hist_graph_points", None)
        if ax is None or not pts or event.inaxes is not ax:
            return
        import matplotlib.dates as mdates
        best_i, best_d = None, None
        for i, p in enumerate(pts):
            px, py = ax.transData.transform((mdates.date2num(p["t"]), p["v"]))
            d = ((px - event.x) ** 2 + (py - event.y) ** 2) ** 0.5
            if best_d is None or d < best_d:
                best_i, best_d = i, d
        if best_i is None or best_d > 40:       # not near enough to a point
            return
        p = pts[best_i]
        when = p["t"].strftime("%Y-%m-%d %H:%M")
        title = p["title"] or p["id"]
        pal = gui_widgets.palette()
        annot = getattr(self, "_hist_graph_annot", None)
        if annot is not None:
            try:
                annot.remove()
            except Exception:  # noqa: BLE001
                pass
        self._hist_graph_annot = ax.annotate(
            f"{title}\n{when}\n{p['v']:g} {self._hist_graph_unit}".rstrip(),
            xy=(mdates.date2num(p["t"]), p["v"]), xytext=(10, 12),
            textcoords="offset points", fontsize=8, ha="left", va="bottom",
            color=pal["fg"], bbox=dict(boxstyle="square,pad=0.4", fc=pal["card"],
                                       ec=pal.get("border", pal["hairline"])))
        self._hist_graph_canvas.draw_idle()

    def _hist_refresh(self):
        """Reload both lists from the store (pruning expired unlogged runs first)."""
        if not hasattr(self, "_hist_tree"):
            return
        store = self._hist_store()
        store.prune()          # drop unlogged runs past the 30-day window on view
        self._hist_fill(self._hist_tree, self._hist_recmap, store.load_runs(),
                        "No runs recorded" if store.capture_enabled()
                        else "No runs recorded. Recording is off.")
        self._hist_fill(self._hist_saved_tree, self._hist_saved_recmap,
                        store.load_saved(), "No saved runs")
        self._hist_selected()

    def _hist_sort_column(self, tree, col):
        """A click on a heading: sort by it, or turn its order round. Dates
        and numbers start with the largest, text with A."""
        was, reverse = self._hist_sort[str(tree)]
        numeric = next(c[4] for c in _HIST_COLS if c[0] == col)
        self._hist_sort[str(tree)] = (
            col, not reverse if col == was else numeric or col == "when")
        self._hist_apply_sort(tree)

    def _hist_apply_sort(self, tree):
        col, reverse = self._hist_sort[str(tree)]
        numeric = next(c[4] for c in _HIST_COLS if c[0] == col)
        vals = getattr(tree, "_mew_sort", {})
        rows = [(vals.get(iid, {}).get(col, 0.0) if numeric
                 else tree.set(iid, col).lower(), iid)
                for iid in tree.get_children("")]
        rows.sort(key=lambda r: r[0], reverse=reverse)
        for idx, (_v, iid) in enumerate(rows):
            tree.move(iid, "", idx)
        pal = gui_widgets.palette()
        for c, head, q, _w, _n in _HIST_COLS:
            text = "%s (%s)" % (head, gui_units.unit(q)) if q else head
            tree.heading(c, text=text, image=gui_widgets.chevron_image(
                tree, "up" if not reverse else "down", pal["hint"])
                if c == col else "")

    def _hist_fill(self, tree, recmap, records, empty):
        keep = [i for i in tree.selection()]
        tree.delete(*tree.get_children())
        recmap.clear()
        tree._mew_sort = {}
        for r in records:
            rid = r.get("id", "")
            nums = _run_values(r)
            tree.insert("", "end", iid=rid, values=(
                _when(r), r.get("title", ""), mew_history.mode_label(r),
                mew_history._result(r)) + tuple(
                    nums[c][0] for c in ("size", "layers", "fiber", "speed")))
            tree._mew_sort[rid] = {c: v[1] for c, v in nums.items()}
            recmap[rid] = r
        self._hist_apply_sort(tree)
        keep = [i for i in keep if tree.exists(i)]
        if not keep:            # the details pane starts on the top row
            keep = list(tree.get_children()[:1])
        if keep:
            tree.selection_set(keep)
        tree._mew_empty.configure(text=empty)
        if records:
            tree._mew_empty.place_forget()
        else:
            tree._mew_empty.place(relx=0.5, rely=0.4, anchor="center")

    def _hist_active(self):
        """(tree, recmap, is_saved_view) for the visible sub-list."""
        if getattr(self, "_hist_view", None) is not None and \
                self._hist_view.get() == "saved":
            return self._hist_saved_tree, self._hist_saved_recmap, True
        return self._hist_tree, self._hist_recmap, False

    def _hist_selected_records(self):
        tree, recmap, _saved = self._hist_active()
        return [recmap[i] for i in tree.selection() if i in recmap]

    # ---- the dialogs' shared fields ---- #
    def _hist_form(self, title, record=None, blank=False):
        """A dialog holding a run's own fields: title, note, tags, operator,
        result. Returns (window, frame, read) -- `read()` gives the typed
        values. Rows 0-4 of the frame are taken; the caller adds more."""
        record = record or {}
        top = tk.Toplevel(self.root)
        top.title(title)
        top.transient(self.root)
        top.resizable(False, False)
        frm = ttk.Frame(top, padding=14)
        frm.pack(fill="both", expand=True)
        frm.columnconfigure(1, weight=1)

        def entry(row, label, value):
            ttk.Label(frm, text=label).grid(row=row, column=0, sticky="w",
                                            padx=(0, 12))
            e = ttk.Entry(frm, width=48)
            e.insert(0, value)
            e.grid(row=row, column=1, sticky="ew", pady=2)
            return e
        ent = {"title": entry(0, "Title", record.get("title", ""))}
        ttk.Label(frm, text="Notes").grid(row=1, column=0, sticky="nw",
                                          padx=(0, 12), pady=(4, 0))
        note = gui_widgets.note_box(frm, record.get("note", ""))
        note.grid(row=1, column=1, sticky="ew", pady=2)
        ent["tags"] = entry(2, "Tags", ", ".join(record.get("tags", ())))
        gui_tips.add_tip(ent["tags"], "Separate tags with commas.")
        ent["operator"] = entry(3, "Operator", record.get("operator", ""))
        ent["result"] = entry(4, "Result", "" if blank
                              else mew_history._result(record))

        def read():
            out = {k: e.get().strip() for k, e in ent.items()}
            out["note"] = note.get("1.0", "end").strip()
            out["tags"] = [t.strip() for t in out["tags"].split(",")
                           if t.strip()]
            return out
        ent["title"].focus_set()
        top.bind("<Escape>", lambda _e: top.destroy())
        return top, frm, read

    def _hist_form_buttons(self, top, verb, command):
        """The dialog's last row: `verb` and Cancel, at the right."""
        row = ttk.Frame(top, padding=(14, 0, 14, 14))
        row.pack(fill="x")
        ttk.Button(row, text="Cancel", command=top.destroy).pack(side="right")
        ttk.Button(row, text=verb, command=command,
                   style="Default.TButton").pack(side="right", padx=(0, 6))
        self._hist_place(top)

    def _hist_place(self, top):
        """Over the app window, not wherever Windows puts a new one."""
        top.update_idletasks()
        x = self.root.winfo_rootx() + max(
            0, (self.root.winfo_width() - top.winfo_reqwidth()) // 2)
        y = self.root.winfo_rooty() + max(
            0, (self.root.winfo_height() - top.winfo_reqheight()) // 3)
        top.geometry("+%d+%d" % (x, y))

    def _hist_param_fields(self, parent, value, skip=lambda _k: False):
        """The run sheet's parameters as entries, one column of rows per
        section, side by side. {key: entry}."""
        entries = {}
        col = 0
        for section, keys in mew_history.HEADLINE_SECTIONS:
            keys = [(k, lab) for k, lab in keys if not skip(k)]
            if not keys:
                continue
            box = ttk.Frame(parent)
            box.grid(row=0, column=col, sticky="n",
                     padx=(0 if not col else 24, 0))
            gui_widgets.section_header(box, section).grid(
                row=0, column=0, columnspan=2, sticky="w", pady=(0, 2))
            for r, (key, label) in enumerate(keys, start=1):
                q, unit = mew_history.HEADLINE_UNITS.get(key, (None, ""))
                stored = str(value(key))
                shown = stored
                if q:               # the unit every other page shows it in
                    shown = gui_units.num(q, stored, unit)
                    unit = gui_units.shown(q, unit)
                ttk.Label(box, text="%s (%s)" % (label, unit) if unit
                          else label).grid(row=r, column=0, sticky="w",
                                           padx=(0, 12))
                e = ttk.Entry(box, width=14)
                e.insert(0, shown)
                e._mew_was = (shown, stored)
                e.grid(row=r, column=1, sticky="ew", pady=1)
                entries[key] = e
            col += 1
        return entries

    @staticmethod
    def _hist_param_text(key, entry):
        """What a field holds, in the unit the run is stored in. A field that
        was not touched keeps the stored text to the last digit."""
        shown, stored = entry._mew_was
        text = entry.get().strip()
        if text == shown.strip():
            return stored.strip()
        q, unit = mew_history.HEADLINE_UNITS.get(key, (None, ""))
        return gui_units.convert_text(text, q, gui_units.shown(q, unit), unit,
                                      store=True) if q else text

    # ---- edit a saved run ---- #
    def _hist_edit(self, record):
        """`record` is the saved entry itself (from the saved-log tree). Only a
        saved run is edited: the full history stays what was recorded."""
        top, frm, got = self._hist_form("Edit run", record)
        flat = mew_history._flat_params(record)
        box = ttk.Frame(frm)
        box.grid(row=5, column=0, columnspan=2, sticky="w", pady=(12, 0))
        # a captured value, OR a manual field (env.humidity) even when this run
        # never captured one -- so humidity can be typed on any run
        entries = self._hist_param_fields(
            box, lambda k: flat.get(k, ""),
            skip=lambda k: k not in flat
            and k not in mew_history.MANUAL_HEADLINE_KEYS)

        def _save():
            record.update(got())
            for key, e in entries.items():
                val = self._hist_param_text(key, e)
                # a manual key absent from the record is only added once it's given a
                # value -- an untouched blank humidity stays absent (default blank)
                mew_history.set_param(
                    record, key, val,
                    add_if_missing=(key in mew_history.MANUAL_HEADLINE_KEYS
                                    and val != ""))
            self._hist_store().update_saved(record)
            top.destroy()
            self._hist_refresh()
            self.status.set("Updated the run of " + _when(record))
        self._hist_form_buttons(top, "Save", _save)

    # ---- auto-capture toggle ---- #
    def _hist_toggle_capture(self):
        """Persist the auto-record switch (the gate _history_on_run_start reads)."""
        try:
            self._hist_store().set_capture_enabled(self._hist_capture_var.get())
        except Exception:  # noqa: BLE001 -- a config write failure must not crash
            pass

    # ---- New: log a print by hand ---- #
    def _hist_group_params(self, flat):
        """Distribute a flat {key: value} of headline params into the four
        PARAM_GROUPS using the app's OWN kind ownership, so a manual entry's params
        land in the same groups a captured run's would (reproduce/diff stay
        consistent). Degrades to the scaffold catch-all when kind ownership isn't
        available (e.g. a bare test stub) or a key is owned by no kind."""
        grouped = {g: {} for g in mew_history.PARAM_GROUPS}
        owned = {}
        if hasattr(self, "_keys_for_kind"):
            for g in mew_history.PARAM_GROUPS:
                try:
                    owned[g] = set(self._keys_for_kind(g))
                except Exception:  # noqa: BLE001
                    owned[g] = set()
        for key, val in flat.items():
            dest = "scaffold"
            for g in mew_history.PARAM_GROUPS:
                if key in owned.get(g, ()):
                    dest = g
                    break
            grouped[dest][key] = val
        return grouped

    def _hist_create_manual(self, flat, title="", mode="manual", result="",
                            note="", tags=(), operator=""):
        """Build + append a manual run record from a flat headline dict (blank values
        dropped), then refresh and select it. Factored out of the dialog so it can be
        tested without driving a Toplevel. Returns the record."""
        flat = {k: v for k, v in (flat or {}).items() if str(v).strip() != ""}
        rec = mew_history.new_manual_record(
            params=self._hist_group_params(flat), title=title, mode=mode,
            result=result, note=note)
        if tags:
            rec["tags"] = list(tags)
        if operator:
            rec["operator"] = operator
        self._hist_store().append(rec)
        # manual rows are unlogged -> show them under the History view, then select
        if getattr(self, "_hist_view", None) is not None:
            self._hist_view.set("history")
            self._hist_switch_view()
        self._hist_refresh()
        if hasattr(self, "_hist_tree") and self._hist_tree.exists(rec["id"]):
            self._hist_tree.selection_set(rec["id"])
            self._hist_tree.see(rec["id"])
        return rec

    def _hist_new_manual(self):
        """A dialog to record a print done outside the app. EVERY field is
        optional -- leaving a parameter blank simply omits it from the record, so
        nothing breaks; an all-blank entry still records a timestamped run."""
        top, frm, got = self._hist_form("Add print", blank=True)
        ttk.Label(frm, text="Made in").grid(row=5, column=0, sticky="w",
                                            padx=(0, 12))
        mode = ttk.Entry(frm, width=48)
        mode.grid(row=5, column=1, sticky="ew", pady=2)
        box = ttk.Frame(frm)
        box.grid(row=6, column=0, columnspan=2, sticky="w", pady=(12, 0))
        entries = self._hist_param_fields(box, lambda _k: "")

        def _ok():
            v = got()
            rec = self._hist_create_manual(
                {k: self._hist_param_text(k, e) for k, e in entries.items()},
                title=v["title"], mode=mode.get(), result=v["result"],
                note=v["note"], tags=v["tags"], operator=v["operator"])
            top.destroy()
            self.status.set("Added the print of " + _when(rec))
        self._hist_form_buttons(top, "Add", _ok)

    # ---- list-bar actions ---- #
    def _hist_zero_now(self):
        """((x, y), words) for the printer's plate zero, or None (a tube, or
        a build without the zero)."""
        where = getattr(self, "_zero_on_plate", None)
        name = getattr(self, "_zero_name_now", None)
        if not (callable(where) and callable(name)):
            return None
        try:
            xy = where()
            return (xy, name()) if xy is not None else None
        except Exception:  # noqa: BLE001 -- a message must not raise
            return None

    def _hist_reproduce(self):
        recs = self._hist_selected_records()
        if len(recs) != 1:
            self._refuse("Not loaded: select one run")
            return
        self.reproduce_run(recs[0])

    def _hist_diff(self):
        recs = self._hist_selected_records()
        if len(recs) != 2:
            self._refuse("Not compared: select two runs")
            return
        self._hist_show_diff(recs[0], recs[1])

    def _hist_diff_rows(self, a, b):
        """[(page, setting, value in a, value in b)] for the settings that
        differ. Left out: display settings, scaffolds the run did not have, and
        the Scaffold designer's copy of a setting the G-code window keeps."""
        import gui_catalog
        pmap = {}
        for r in (a, b):
            pmap.update((r.get("params") or {}).get("scaffold") or {})
        # the last scaffold either run printed
        last = 1
        for r in (a, b):
            try:
                last = max(last, int((r["params"]["scaffold"]).get(
                    "gce.count", 1)))
            except (KeyError, TypeError, ValueError):
                pass
        d = mew_history.diff_runs(a, b)
        rows = [(g, k, va, vb) for g, k, va, vb in d["changed"]]
        rows += [(g, k, "", vb) for g, k, vb in d["added"]]
        rows += [(g, k, va, "") for g, k, va in d["removed"]]
        out = []
        for group, key, va, vb in rows:
            slot = gui_catalog._GCE_SLOT.match(key)
            if gui_catalog.display_only(key) or gui_catalog.preference(key) \
                    or gui_catalog.designer_copy(key, pmap) \
                    or slot and int(slot.group(1)) > last:
                continue
            info = {}
            try:
                info = self.catalog_label(key)
            except Exception:  # noqa: BLE001 -- the key still says which
                pass
            name = info.get("label") or key
            if slot and last > 1 and "caffold" not in name:
                name = "Scaffold %s, %s" % (slot.group(1), name)
            if info.get("unit"):
                name += " (%s)" % info["unit"]
            out.append((_GROUP_WORDS.get(group, group), name,
                        self._hist_word(va), self._hist_word(vb)))
        order = list(_GROUP_WORDS.values())
        out.sort(key=lambda r: order.index(r[0]) if r[0] in order else 9)
        return out

    @staticmethod
    def _hist_word(v):
        if isinstance(v, bool) or v in ("True", "False"):
            return "On" if str(v) == "True" else "Off"
        return mew_history._fmt(v) if str(v).strip() else "–"

    def _hist_show_diff(self, a, b):
        a, b = sorted((a, b), key=lambda r: r.get("ts", ""))
        rows = self._hist_diff_rows(a, b)
        top = tk.Toplevel(self.root)
        top.title("Compare runs")
        top.transient(self.root)
        top.bind("<Escape>", lambda _e: top.destroy())
        body = ttk.Frame(top, padding=14)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(1, weight=1)
        n = len(rows)
        ttk.Label(body, text="%d setting%s differ%s" % (
            n, "" if n == 1 else "s", "s" if n == 1 else "") if n
            else "No settings differ").grid(row=0, column=0, sticky="w",
                                            pady=(0, 6))
        tv = ttk.Treeview(body, columns=("page", "name", "a", "b"),
                          show="headings", height=max(4, min(18, n)))
        for c, head, w in (("page", "Page", 130), ("name", "Setting", 280),
                           ("a", a.get("title") or _when(a), 150),
                           ("b", b.get("title") or _when(b), 150)):
            tv.heading(c, text=head, anchor="w")
            tv.column(c, width=gui_fonts.dpi_px(tv, w), anchor="w")
        sb = gui_widgets.AutoScrollbar(body, orient="vertical",
                                       command=tv.yview)
        tv.configure(yscrollcommand=sb.set)
        tv.grid(row=1, column=0, sticky="nsew")
        sb.grid(row=1, column=1, sticky="ns")
        for r in rows:
            tv.insert("", "end", values=r)
        ttk.Button(body, text="Close", command=top.destroy).grid(
            row=2, column=0, columnspan=2, sticky="e", pady=(12, 0))
        self._hist_place(top)

    def _hist_promote(self):
        recs = self._hist_selected_records()
        if len(recs) != 1:
            self._refuse("Not saved: select one run")
            return
        self._hist_promote_dialog(recs[0])

    def _hist_promote_dialog(self, record):
        top, frm, got = self._hist_form("Save run", record)
        keep = tk.BooleanVar(value=False)
        abs_gco = getattr(self, "_hist_abs_gcode", {}).get(record.get("id"))
        if isinstance(abs_gco, (list, tuple)):
            # a calibration print: every slide's file, kept together
            abs_gco = [p for p in abs_gco if os.path.isfile(p)] or None
            n = len(abs_gco or ())
            text = ("Keep a copy of its g-code" if n < 2 else
                    "Keep a copy of its %d g-code files, one per slide" % n)
        else:
            if not (abs_gco and os.path.isfile(abs_gco)):
                abs_gco = None
            text = "Keep a copy of the g-code"
        cb = ttk.Checkbutton(frm, variable=keep, text=text)
        cb.grid(row=5, column=1, sticky="w", pady=(4, 0))
        if not abs_gco:
            cb.configure(state="disabled")     # g-code no longer on disk

        def _ok():
            src = abs_gco if keep.get() else None
            if src and src == getattr(self, "last_gcode", None):
                # the copy kept is the file Save g-code writes, in the
                # Machine page's flavor with its start and end
                fn = getattr(self, "_gcode_save_text", None)
                text = fn(os.path.basename(src)) if fn is not None else None
                if text is not None:
                    src = os.path.join(os.path.dirname(src), os.path.basename(
                        os.path.splitext(src)[0]) + "_saved.gcode")
                    try:
                        with open(src, "w", encoding="utf-8",
                                  newline="\n") as fh:
                            fh.write(text)
                    except OSError:
                        src = abs_gco
            v = got()
            self._hist_store().promote(
                record["id"], note=v["note"], tags=v["tags"],
                operator=v["operator"], gcode_src=src, title=v["title"],
                result=v["result"],
                saved_ts=datetime.datetime.now().isoformat(timespec="seconds"))
            top.destroy()
            self._hist_refresh()
            self.status.set("Saved the run of " + _when(record))

        self._hist_form_buttons(top, "Save", _ok)

    def _hist_save_kept(self, record):
        """Give back what a saved run kept: its one g-code file, or every
        slide's file of a calibration print, under their own names."""
        store = self._hist_store()
        kept = [os.path.join(store.base_dir, rel)
                for rel in mew_history.kept_files(record)]
        kept = [p for p in kept if os.path.isfile(p)]
        if not kept:
            self._refuse("Not saved: the kept g-code is missing from the "
                         "history folder")
            return
        if len(kept) == 1:
            dest = filedialog.asksaveasfilename(
                **gui_prefs.save_dir_kw(), parent=self.root,
                title="Save the kept g-code", defaultextension=".gcode",
                initialfile=os.path.basename(kept[0]),
                filetypes=[("G-code", "*.gcode"), ("All files", "*.*")])
            pairs = [(kept[0], dest)] if dest else []
        else:
            folder = filedialog.askdirectory(
                **gui_prefs.save_dir_kw(), parent=self.root,
                title="Save the %d kept g-code files into" % len(kept))
            pairs = [(p, os.path.join(folder, os.path.basename(p)))
                     for p in kept] if folder else []
        if not pairs:
            return
        try:
            for src, dest in pairs:
                shutil.copy2(src, dest)
        except OSError as exc:
            self._refuse("Not saved: %s" % exc)
            return
        self.status.set("Saved " + ", ".join(os.path.basename(d)
                                             for _s, d in pairs))

    def _hist_export_csv(self, record):
        dest = filedialog.asksaveasfilename(
            **gui_prefs.save_dir_kw(),
            title="Export run CSV", defaultextension=".csv",
            filetypes=[("CSV", "*.csv"), ("All files", "*.*")],
            initialfile="run_" + record.get("id", "") + ".csv")
        if not dest:
            return
        try:
            mew_history.export_run_csv(record, dest)
        except OSError as exc:  # noqa: BLE001
            self._refuse("Not exported: %s" % exc)
            return
        self.status.set("Exported " + os.path.basename(dest))

    def _hist_export_pdf(self, record):
        dest = filedialog.asksaveasfilename(
            **gui_prefs.save_dir_kw(),
            title="Export run sheet (PDF)", defaultextension=".pdf",
            filetypes=[("PDF", "*.pdf"), ("All files", "*.*")],
            initialfile="runsheet_" + record.get("id", "") + ".pdf")
        if not dest:
            return
        thumb = record.get("thumb")
        thumb_abs = (os.path.join(self._hist_store().base_dir, thumb)
                     if thumb else None)
        try:
            mew_history.build_run_sheet_pdf(record, dest, thumb_path=thumb_abs)
        except Exception as exc:  # noqa: BLE001
            self._refuse("Not exported: %s" % exc)
            return
        self.status.set("Exported " + os.path.basename(dest))

    def _hist_delete(self):
        """Delete the selected runs from whichever list is showing: the saved log
        (delete_saved) or the broad/unlogged history (delete_run)."""
        _tree, _rm, is_saved = self._hist_active()
        recs = self._hist_selected_records()
        if not recs:
            self._refuse("Not deleted: no run selected")
            return
        what = ("the run of " + _when(recs[0]) if len(recs) == 1
                else "%d runs" % len(recs))
        text = "Delete %s%s?" % (what, " from Saved runs" if is_saved else "")
        if not self._confirm("Delete runs", text, "Delete"):
            return
        store = self._hist_store()
        for r in recs:
            if is_saved:
                store.delete_saved(r.get("id"))
            else:
                store.delete_run(r.get("id"))
        self._hist_refresh()
