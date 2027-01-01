#!/usr/bin/env python3
"""gui_status.py -- MODERN-UI ONLY: the status bar under every page, and the
event lines of the Log.

  message | progress, Cancel | last result | printer | units

* message: the last event, for `EVENT_MS`; then "Ready". A refusal or failure
  (`refuse`, or a text that starts "Not ..." / "Could not ...") is drawn in the
  warning colour and stays until the next message.
* progress and Cancel: only while a job runs.
* last result: whether the g-code that Save, Simulation and Send use still
  matches the design (gui_summary writes it). Click: the design.
* printer: connected or not, and to what. Click: the Printer link page.
* units: the display units (gui_units). Click: a menu that changes them.

Everything writes its events to `app.status`, which keeps the text as written
for the MCP server, the activity feed and scripts. Each is also a time-stamped
line in the Log (`_StatusMixin._status_said`). Write what happened and to what
("Saved ring.gcode", "Not sent: no printer connected"), not what to do next.

The classic (developer) UI never imports this module."""

import re
import time

import tkinter as tk
from tkinter import ttk

import gui_fonts
import gui_tips
import gui_units
import gui_widgets

EVENT_MS = 12000
READY = "Ready"
_BAD = re.compile(r"(not|could not|cannot|no|nothing)\b|[^:]*\bfailed\b"
                  r"|generated (with|the g-code only)|generated, but", re.I)


def as_fragment(text):
    """One line, and a single sentence loses its full stop."""
    line = " ".join(str(text or "").split())
    if line.endswith(".") and not line.endswith("..") \
            and ". " not in line[:-1]:
        line = line[:-1]
    return line


class _CancelButton(ttk.Button):
    """Cancel. Setting its state also shows it (normal) or hides it
    (disabled)."""

    def configure(self, cnf=None, **kw):
        r = super().configure(cnf, **kw)
        if "state" in kw:
            if str(kw["state"]) == "disabled":
                self.pack_forget()
            elif not self.winfo_manager():
                self.pack(side="right", padx=(gui_fonts.SP["s"], 0))
        return r

    config = configure


class StatusBar(ttk.Frame):
    """The bar. `message` is the message's label, `job` the frame that holds
    the progress bar and Cancel, `cell(...)` adds a state cell at the right."""

    def __init__(self, parent, cancel):
        super().__init__(parent)
        self.columnconfigure(0, weight=1)
        self.text = tk.StringVar(value=READY)
        self.message = ttk.Label(self, textvariable=self.text, anchor="w",
                                 style="Status.TLabel")
        self.message.grid(row=0, column=0, sticky="ew", padx=(12, 8),
                          pady=(3, 4))
        self.message.bind("<Configure>", lambda e: self.message.configure(
            wraplength=max(1, e.width - 4)), add="+")
        self.job = ttk.Frame(self)
        self.job.grid(row=0, column=1, sticky="e")
        self.cancel = _CancelButton(self.job, text="Cancel", command=cancel,
                                    style="Status.TButton", state="disabled")
        self.progress = ttk.Progressbar(self.job, mode="determinate",
                                        length=gui_fonts.dpi_px(self, 160),
                                        maximum=1.0, value=0)
        self._col = 2

    def cell(self, widget_or_var, command=None, tip=None):
        """A state cell: a hairline, then the text. Returns its label."""
        ttk.Frame(self, style="Hairline.TFrame", width=1).grid(
            row=0, column=self._col, sticky="ns", padx=(10, 0), pady=5)
        lbl = ttk.Label(self, textvariable=widget_or_var,
                        style="Status.TLabel",
                        cursor="hand2" if command else "")
        lbl.grid(row=0, column=self._col + 1, sticky="e", padx=(10, 0))
        self._col += 2
        if command is not None:
            lbl.bind("<Button-1>", lambda _e: command())
        if tip:
            gui_tips.add_tip(lbl, tip)
        return lbl

    def end(self):
        """The window margin after the last cell."""
        ttk.Frame(self, width=12).grid(row=0, column=self._col)


class _StatusMixin:
    def _build_status_bar(self, outer, row):
        self.status = tk.StringVar(value=READY)
        bar = self._status_bar = StatusBar(outer, self.cancel)
        bar.grid(row=row, column=0, sticky="ew")
        self.cancel_btn, self.progress = bar.cancel, bar.progress
        self._shell_status = bar.message
        gui_tips.add_tip(bar.message, "Click for the log.")
        bar.message.bind("<Button-1>", lambda _e: self._nav_select("log"))
        self._status_after = None
        self._status_last = None
        self.status.trace_add("write", self._status_said)

    def _finish_status_bar(self):
        """The cells, once every page exists."""
        bar = self._status_bar
        self._build_design_summary(bar)
        if "machine_link" in self._page_frames:
            self._status_printer = tk.StringVar()
            bar.cell(self._status_printer,
                     lambda: self._nav_select("machine_link"))
        self._status_units = tk.StringVar()
        self._status_units_cell = bar.cell(
            self._status_units, self._status_units_menu, "Display units")
        bar.end()
        self._status_state()

    def _status_state(self):
        """The cells that nothing announces, re-read on the summary's tick."""
        var = getattr(self, "_status_printer", None)
        if var is not None:
            on = bool(getattr(self, "_ml_connected", False))
            host = ""
            if on:
                try:
                    host = self.ml_host.get().strip()
                except (AttributeError, tk.TclError):
                    pass
            text = ("Printer: " + (host or "connected")) if on \
                else "Printer not connected"
            if var.get() != text:
                var.set(text)
        units = "mm, %s, %s" % (gui_units.unit("speed"),
                                gui_units.unit("pressure"))
        if self._status_units.get() != units:
            self._status_units.set(units)
        # it opens a menu; re-read here, so it follows the theme
        cell = self._status_units_cell
        img = gui_widgets.chevron_image(
            cell, "up", gui_widgets.palette()["fg"], px=8, gap=5)
        if img is not None and str(cell.cget("image")) != str(img):
            cell.configure(image=img, compound="right")
        mark = getattr(self, "_nav_more_mark", None)
        if callable(mark):
            mark()

    def _status_units_menu(self):
        """The units the fields are shown in. Settings has these and the units
        only the readouts use."""
        old = getattr(self, "_status_units_popup", None)
        if old is not None:
            old.destroy()
        top = self._status_units_popup = tk.Menu(self.root, tearoff=False)
        for q in ("speed", "pressure", "fiber_d"):
            var = tk.StringVar(value=gui_units.unit(q))
            sub = tk.Menu(top, tearoff=False)
            sub._var = var              # Tk keeps no reference of its own
            for u in gui_units.QUANTITIES[q]:
                sub.add_radiobutton(
                    label=u, value=u, variable=var,
                    command=lambda q=q, u=u: (self._settings_set_unit(q, u),
                                              self._status_state()))
            top.add_cascade(label=gui_units.LABELS[q], menu=sub)
        top.add_separator()
        top.add_command(label="All units…", command=self.open_settings)
        cell = self._status_units_cell
        top.update_idletasks()
        top.tk_popup(cell.winfo_rootx(),
                     cell.winfo_rooty() - top.winfo_reqheight())

    # -- events ------------------------------------------------------------- #
    def _status_said(self, *_a):
        """Something was written to `status`: show it, log it, and let it go."""
        bar = self._status_bar
        try:
            raw = self.status.get()
        except tk.TclError:
            return
        text = as_fragment(raw)
        if self._status_after is not None:
            try:
                self.root.after_cancel(self._status_after)
            except tk.TclError:
                pass
            self._status_after = None
        idle = text in ("", READY)
        bad = _BAD.match(text) is not None
        bar.text.set(READY if idle else text)
        bar.message.configure(style="StatusWarn.TLabel" if bad
                              else "Status.TLabel")
        working = text.endswith(("…", "%"))         # progress, not an event
        if not idle and not working and text != self._status_last:
            self._log_event(text)
        self._status_last = text
        if not (idle or bad or working):
            self._status_after = self.root.after(EVENT_MS, self._status_ready)

    def _status_ready(self):
        """The event has been read, or not; the Log has it."""
        self._status_after = None
        try:
            self._status_bar.text.set(READY)
        except tk.TclError:
            pass

    def _log_event(self, text):
        try:
            self.append_log("%s  %s\n" % (time.strftime("%H:%M:%S"), text),
                            "event")
        except (AttributeError, tk.TclError):
            pass        # no Log page yet, or the window is closing
