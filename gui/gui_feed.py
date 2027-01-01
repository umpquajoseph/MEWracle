#!/usr/bin/env python3
"""gui_feed.py -- MODERN-UI ONLY: the activity feed, what a person does in
an open MEWracle, reported as it happens.

A client (an agent, a tutor, anything that learns from how MEWracle is
used) follows the feed over MEWracle's MCP: `follow_activity` in
`agent/mewracle_mcp.py`, link action `feed` in `gui_agent`. The first
follow starts it; it stops on `follow_activity {stop: true}`, when no
client has followed for `FEED_IDLE_S`, or when MEWracle closes. While it
is off, none of this runs. Events and their fields: `engine/feed_log.py`.
Names come from MEWracle's catalog (`gui_catalog`): a setting by its
persist-map key with its label, unit and place; a command by the name and
args `run_command` takes, so a reported step can be sent back as it is.

WHAT IS REPORTED, AND WHERE IT COMES FROM

  * Settings, at commit points. The full state (`gui_catalog`) is diffed
    against the last commit into "X went from A to B". Commit points:
    leaving a field, picking from a list, a button or toggle released, a
    preset loaded, Generate -- and a 1 s safety net for changes nothing
    announced, skipped while a field is being typed in. Each commit names
    the setting the person touched (`touched`): every other setting that
    changed in it is one the app worked out from it (a typed print speed
    recomputes the fiber diameter and the speed in x CTS), and says so
    (`follows`).
  * Loads and saves. A preset loaded, a collector switched, a Print History
    run reproduced or a g-code file opened is ONE decision: a command
    (`load_preset`, `switch_collector`, `reproduce_run`, `open_gcode`) and
    a load commit pointing at it. A design preset (or a switch or a
    reproduce that brings a design) replaces the design (`new_design`).
    Saving g-code, an STL or a design preset is a command marked as saving
    the design (`save_gcode`, `save_stl`, `save_preset`). A file save says
    where (`path`, and `files` when it wrote more than the one) and is
    pictured as a Generate's result is, since it may be the only result a
    person makes: the G-code window builds its design itself, and Save
    writes it with no Generate.
  * Commands. Generate is reported when it finishes, from the ONE choke
    point every Generate passes through (`_history_on_run_start/_finish`:
    the G-code page and Calibrate both call them), with its result: output
    files (hashed) and the status line. Every other named button press is a
    `press` command with the control's on-screen name; a native menu's
    entry (MENU_OBSERVERS) is one named by its path, "More > Print
    History". The G-code window's edits, find bar, Compare and Undo/Redo
    are commands with their args and results (`gui_feed_gcode`); each edit
    carries its identity (`parts`) so a client can follow it for its whole
    life.
  * Views. A page switch, Design <-> Calibrate, and the embedded viewer's
    switches and fullscreen (its `states` stream).
  * Camera numbers when a move ends: polled and settled here for the
    in-process 3-D pictures; the viewer process settles and reports its own
    (viewer_embed `camera`). Each says how it moved (extra.how): a drag,
    the wheel, the ViewCube, a named button, or the app itself (`by="app"`).
  * Pictures (unless the client asked for none): stills of the result,
    from the app's own renderer, at each result, file save and view
    switch; and the
    first click in each distinct panel or list photographs that window
    with the clicked control outlined, before the click acts
    (`gui_capture`).
  * The extras only source access gives: Ctrl+F searches (the words
    typed, what was picked), the warnings and readouts on screen when a
    setting is committed or a Generate refused, an edit typed and put back
    before it took effect (`revert`), how long the person paused on a field
    or view (`dwell_ms`), and tooltips, glossary entries and info popups
    opened (`gui_tips.OBSERVERS`).
  * Raw clicks only where nothing has a name: a click in a 3-D picture.

THE FEED NEVER CHANGES WHAT MEWRACLE MAKES. Every hook only reads: the
bindings sit on the window's own tag and append (`add="+"`), never return
"break" and never replace a binding; the Generate and preset hooks call the
real method first; the pictures read pixels. Nothing here writes a Tk var.
A save reads the path its file dialog answered, by wrapping the dialog for
the save's length only (`_feed_saving`); the dialog itself is untouched.
"""

import io
import json
import os
import queue
import re
import subprocess
import tempfile
import threading
import time
import tkinter as tk
import weakref
from tkinter import filedialog

from gui_common import HERE, IS_WINDOWS, worker_cmd
from gui_catalog import (_BUTTON_CLASSES, _INPUT_CLASSES, _TOGGLE_CLASSES,
                         _TYPED_CLASSES, _one_line, _row_name, _tool_of,
                         control_name, mark, unique_labels, unnamed)
import gui_tips
import gui_units
import gui_capture as cap
from gui_feed_gcode import _FeedGcodeMixin
from feed_log import FeedLog


# ---------------------------------------------------------------------- #
# native menus. Windows draws a tk.Menu outside Tk: a click on an entry
# reaches no binding, so the feed could not see which entry ran. From
# this module's import on (the app builds most menus before the feed
# starts) each entry's command is wrapped: the wrapper tells the observers
# which menu and label ran, then runs the entry's own command and returns
# what it returns. A check or radio entry with no command gets a wrapper
# that only tells. Nothing else about a menu changes.
# ---------------------------------------------------------------------- #
#: called as fn(menu path, entry label) just before an entry's command runs
MENU_OBSERVERS = []
#: a cascade's submenu path -> (its parent menu's path, the cascade's label)
MENU_PARENT = {}
_MENU_BY_NAME = weakref.WeakValueDictionary()   # Tcl command -> wrapper


class _MenuEntry:
    __slots__ = ("menu", "label", "fn", "__weakref__")

    def __init__(self, menu, label, fn):
        self.menu, self.label, self.fn = menu, label, fn

    def __call__(self, *args):
        for ob in list(MENU_OBSERVERS):
            try:
                ob(self.menu, self.label)
            except Exception:  # noqa: BLE001 -- an observer never stops a menu
                pass
        if self.fn is not None:
            return self.fn(*args)
        return None


def _menu_opts(menu, kind, cnf, kw):
    opts = dict(cnf or {})
    opts.update(kw)
    kind = str(kind)
    if kind == "cascade":
        sub = opts.get("menu")
        if sub is not None:
            MENU_PARENT[str(sub)] = (str(menu), str(opts.get("label", "")))
        return opts
    if kind not in ("command", "checkbutton", "radiobutton"):
        return opts
    fn = opts.get("command")
    if fn is None and kind == "command" or (fn is not None
                                            and not callable(fn)):
        return opts                  # does nothing, or a Tcl script
    wrap = _MenuEntry(str(menu), str(opts.get("label", "")), fn)
    name = menu._register(wrap)      # cleaned up with the menu, as Tk's own
    _MENU_BY_NAME[name] = wrap
    opts["command"] = name
    return opts


def _hook_menus():
    if getattr(tk.Menu, "_feed_hooked", False):
        return
    real_add, real_insert = tk.Menu.add, tk.Menu.insert
    real_conf = tk.Menu.entryconfigure

    def add(self, itemType, cnf={}, **kw):  # noqa: B006 -- Tk's own signature
        return real_add(self, itemType, _menu_opts(self, itemType, cnf, kw))

    def insert(self, index, itemType, cnf={}, **kw):  # noqa: B006
        return real_insert(self, index, itemType,
                           _menu_opts(self, itemType, cnf, kw))

    def entryconfigure(self, index, cnf=None, **kw):
        if not kw and not isinstance(cnf, dict):
            return real_conf(self, index, cnf)      # a query
        opts = dict(cnf or {})
        opts.update(kw)
        try:
            if "command" in opts or "menu" in opts:
                opts = _menu_opts(self, self.type(index), None, opts)
            elif "label" in opts:
                wrap = _MENU_BY_NAME.get(str(self.entrycget(index,
                                                            "command")))
                if wrap is not None:
                    wrap.label = str(opts["label"])
        except tk.TclError:
            pass
        return real_conf(self, index, opts)

    tk.Menu.add, tk.Menu.insert = add, insert
    tk.Menu.entryconfigure = tk.Menu.entryconfig = entryconfigure
    tk.Menu._feed_hooked = True


_hook_menus()


def menu_path(menu, label):
    """[cascade labels..., label] from the posted menu down to `label`, and
    the posted menu's path."""
    chain, p = [label], str(menu)
    for _ in range(8):
        up = MENU_PARENT.get(p)
        if up is None:
            break
        p, cascade = up
        chain.insert(0, cascade)
    return chain, p


def _cam_for_feed(n, how=None):
    """`gui_capture.camera_numbers` (VTK's names) as the feed's
    camera: position, target, up, fov_deg, projection, ortho_height.
    `how` ({"how": drag | wheel | view_cube | button | app, ...}): what
    moved the camera, as extra."""
    if not n:
        return None
    out = {"position": n["position"], "target": n["focal_point"],
           "up": n["view_up"], "fov_deg": n["view_angle"],
           "projection": "orthographic" if n["parallel"] else "perspective"}
    if n["parallel"]:
        # VTK's parallel scale is HALF the viewport height
        out["ortho_height"] = round(2.0 * n["parallel_scale"], 5)
    if how:
        out["extra"] = dict(how)
    return out


def _feed_unlink(path):
    """Remove a scratch file if it is still there."""
    try:
        os.remove(path)
    except OSError:
        pass


def _feed_files_now(path):
    """{name: (bytes, mtime)} of the files a save to `path` may write: a
    folder's files (subsection STLs), else the files beside it whose names
    start like its own (Calibrate writes base_print1.gcode, ...)."""
    try:
        if os.path.isdir(path):
            folder, stem = path, ""
        else:
            folder = os.path.dirname(path) or "."
            stem = os.path.splitext(os.path.basename(path))[0]
        out = {}
        for name in os.listdir(folder):
            if stem and not name.startswith(stem):
                continue
            full = os.path.join(folder, name)
            if os.path.isfile(full):
                st = os.stat(full)
                out[name] = (st.st_size, st.st_mtime_ns)
        return out
    except OSError:
        return {}


def _cam_by(how):
    """The feed's `by`: "app" for a move the app made itself (a refit
    after Generate), which is not the user looking; "user" otherwise."""
    return "app" if (how or {}).get("how") == "app" else "user"


def _png_bytes(img):
    buf = io.BytesIO()
    img.save(buf, "PNG", compress_level=1)
    return buf.getvalue()


def _short(value, n=48):
    s = str(value)
    return s if len(s) <= n else s[:n - 1] + "…"


class _FeedMixin(_FeedGcodeMixin):
    """The activity feed: its start and stop, and the hooks that report.
    The G-code window's edits, find bar and Parameters cells are
    `_FeedGcodeMixin`'s (gui_feed_gcode). Needs `gui_catalog._CatalogMixin`
    in the app's bases."""

    FEED_POLL_MS = 250            # camera settle, view check, safety-net commit
    FEED_SETTLE_S = 0.4           # a camera still this long has ended its move
    FEED_COMMIT_EVERY_S = 1.0     # the safety net's period
    FEED_ACTION_WINDOW_S = 1.5    # a commit this soon after a press is its doing
    FEED_STILL_DELAY_MS = 700     # let a switched page draw before its still
    FEED_CLICK_SLOP_PX = 4        # a press and release this close is a click
    FEED_HELP_REPEAT_S = 10.0     # the same tip again this soon is not news
    #: no client has followed for this long: the feed stops itself
    FEED_IDLE_S = 300.0

    _feed = None                  # the FeedLog, while the feed runs
    _feed_hooked = False
    _feed_pictures = True

    # ------------------------------------------------------------------ #
    # start and stop
    # ------------------------------------------------------------------ #
    def feed_start(self, pictures=True):
        """Start the feed (no-op while it runs): read the catalog and the
        full state, open the log, hook in, and report the view it starts
        on. Returns the log."""
        if self._feed is not None:
            self._feed_pictures = bool(pictures)
            return self._feed
        try:
            self.root.update_idletasks()
        except tk.TclError:
            pass
        state, catalog = self.catalog_now(fresh=True)
        features = list(getattr(self, "_cat_features", ()) or ())
        context = {"ui": "modern"}
        try:
            context["collector"] = self.s_collector.get()
        except (AttributeError, tk.TclError):
            pass
        version = ""
        fn = getattr(self, "_history_app_version", None)
        if callable(fn):
            try:
                version = fn() or ""
            except Exception:  # noqa: BLE001
                version = ""
        old = getattr(self, "_feed_last_log", None)
        if old is not None:
            old.remove_files()           # the session before: its pictures
        folder = tempfile.mkdtemp(prefix="mewracle-feed-")
        self._feed_pictures = bool(pictures)
        self._feed_last_state = state
        self._feed = FeedLog(folder, state=state, catalog=catalog,
                             features=features, context=context,
                             app={"name": "MEWracle", "version": version})
        self._feed_last_log = self._feed
        self._feed_followed = time.monotonic()
        self._feed_touched = set()        # settings set by hand
        self._feed_last_commit_t = time.monotonic()
        self._feed_last_input = time.monotonic()
        self._feed_recent = None          # (t, cause, control) of the last act
        self._feed_press = None
        self._feed_focus = None
        self._feed_panels = set()
        self._feed_cam = {}
        self._feed_snaps = {}
        self._feed_snap_n = 0
        self._feed_threads = []
        self._feed_q = queue.Queue()
        self._feed_run = None
        self._feed_still_ids = {}
        self._feed_viewer_states = {}
        self._feed_viewer_labels = {}
        self._feed_help_seen = {}
        self._feed_notices_seen = {}
        self._feed_view_t = time.monotonic()
        self._feed_last_view = None
        self._feed_search_logged = False
        self._feed_install()
        self._feed_gce_reset()            # the G-code window's edits now
        self._feed_view_check()           # the view it starts on
        self._feed_poll_id = self.root.after(self.FEED_POLL_MS,
                                             self._feed_poll)
        return self._feed

    def feed_stop(self, why="stopped"):
        """Stop the feed: what is pending is reported, then a `stop`."""
        feed = self._feed
        if feed is None:
            return
        try:
            self._feed_gce_poll()             # an edit made just before
            self._feed_commit("change", fresh=True)
        except Exception:  # noqa: BLE001
            pass
        self._feed_join(5.0)
        self._feed_drain()
        feed.stop(why)
        self._feed_end()

    def _feed_end(self):
        self._feed = None
        for aid in (getattr(self, "_feed_poll_id", None),
                    *getattr(self, "_feed_still_ids", {}).values()):
            if aid is not None:
                try:
                    self.root.after_cancel(aid)
                except tk.TclError:
                    pass
        self._feed_still_ids = {}
        self._feed_untrace_focus()

    def feed_followed(self):
        """A client asked for events: the feed is wanted."""
        self._feed_followed = time.monotonic()

    def on_close(self):
        if self._feed is not None:
            try:
                self.feed_stop("closed")
            except Exception:  # noqa: BLE001
                pass
        log = getattr(self, "_feed_last_log", None)
        if log is not None:
            log.remove_files()
        return super().on_close()

    def _cat_described(self, metas):
        super()._cat_described(metas)
        if self._feed is not None and metas:
            try:
                self._feed.describe(metas)
            except Exception:  # noqa: BLE001
                pass

    def _feed_commit(self, cause="change", control=None, dwell_ms=None,
                    fresh=False, of=None, touched=None, new_design=False):
        """A commit point. `touched`: the setting the user changed by hand
        (default: the control's own key, when it is one); every other
        setting that changed with it is one the app worked out from it, and
        the feed marks it as following (`follows`). `new_design`, with
        cause "load": the load replaced the design (a design preset), so
        what was live before is abandoned unless it was saved."""
        feed = self._feed
        if feed is None or getattr(self, "_loading_preset", False):
            return None
        last_load = getattr(self, "_feed_gce_last_load", None)
        if last_load is not None and cause in (
                "field", "command", "stroke", "generate", "undo", "redo") \
                and time.monotonic() - last_load["t"] > 2.0:
            # the user's own act since: a design the window takes now is
            # that act's, not the load's
            self._feed_gce_last_load = None
        state = self._cat_state(fresh=fresh)
        self._feed_last_commit_t = time.monotonic()
        if cause == "load":
            # what the app settles just after is the load's too
            self._feed_recent = (time.monotonic(), "load", control)
        last = getattr(self, "_feed_last_state", None) or {}
        if state == last:
            if cause == "command":
                # a press that changed nothing: what the app said back (a
                # refusal: "Not applied: ...") still follows it
                self._feed_notices("commit")
            return []
        self._feed_last_state = state
        if touched is None and control and control.get("id") in state:
            touched = control["id"]
        if touched is None:
            # a scaffold added or removed: its settings come and go with
            # the count, not each on its own
            for k in self.CAT_COUNT_KEYS:
                if k in state and k in last and state[k] != last[k]:
                    touched = k
                    break
        if touched is None:
            # a setting that only mirrors another (the Calibrate type's own
            # page) follows it, whatever set the two
            for k, lead in self.CAT_MIRRORS.items():
                if lead in state and state.get(lead) != last.get(lead) \
                        and state.get(k) != last.get(k):
                    touched = lead
                    break
        if touched is None:
            # a value the app works out from another of the same scaffold
            # (Width and Length from a custom outline: its bounding box)
            # follows it, whatever moved the two
            for k, lead in self.CAT_WORKED_OUT.items():
                for key in state:
                    if key.endswith("." + lead) and state.get(key) != \
                            last.get(key):
                        mine = key[:-len(lead)] + k
                        if mine in state and state[mine] != last.get(mine):
                            touched = key
                            break
                if touched is not None:
                    break
        if touched is None and state.get("cal.measured") != \
                last.get("cal.measured"):
            # Calibrate's Apply: the value it applied leads; its record of
            # what it applied, and what the app recomputed from it (fiber
            # diameters), follow. One press, one decision.
            try:
                applied = json.loads(state.get("cal.measured") or "{}")
            except (TypeError, ValueError):
                applied = {}
            touched = next((k for k in (applied if isinstance(applied, dict)
                                        else ())
                            if k in state and state[k] != last.get(k)),
                           "cal.measured")
        tool = bool(control) and " › Ribbon" in str(control.get("panel"))
        if touched is None and cause == "command" and tool:
            # a ribbon tool that switches its feature on (Wave, Array,
            # Layer angles) fills in the feature's defaults with it: the
            # switch leads, the defaults follow
            on = [k for k in state if last.get(k) is False
                  and state[k] is True]
            if len(on) == 1:
                touched = on[0]
        if (cause == "field" or (cause == "command" and tool)) \
                and control and control.get("label"):
            # one changed setting no control named at Start (a G-code
            # window tool's form writes a page key, gce.s1.shape): it is
            # the field just left, so it takes that field's label
            cat = getattr(self, "_cat_catalog", None)
            bare = [k for k in state if k in last and state[k] != last[k]
                    and cat is not None and unnamed(cat, k)]
            if len(bare) == 1:
                # its field's words, or (a table cell, "2") its panel's
                # title; with the scaffold it belongs to
                label = control["label"]
                # (a table cell writes the whole table's setting: the
                # Layer angles list, not "Angle (°), row 2")
                if sum(ch.isalpha() for ch in label) < 2 or re.search(
                        r", (row \d+|\w{0,5}\s*\d+)$", label):
                    label = (control.get("panel") or "").split(" › ")[-1] \
                        or label
                where = control.get("panel") or ""
                new = {bare[0]: mark(bare[0], {
                    "label": label, "unit": "", "where": where})}
                m = re.match(r"gce\.s(\d+)\.(.+)$", bare[0])
                if m:
                    # the same setting of every other scaffold, too
                    for k in state:
                        o = re.match(r"gce\.s(\d+)\.(.+)$", k)
                        if o and o.group(2) == m.group(2) and (
                                k == bare[0] or unnamed(cat, k)):
                            new[k] = mark(k, {
                                "label": "%s, scaffold %s" % (
                                    label, o.group(1)),
                                "unit": "", "where": where})
                cat.update(new)
                new.update(unique_labels(cat, only=set(new)))
                try:
                    feed.describe(new)
                except Exception:  # noqa: BLE001
                    pass
                if touched is None:
                    touched = bare[0]
        if touched is not None and cause in ("load", "generate", "stop",
                                             "undo", "redo"):
            touched = None               # not one setting's doing
        if touched in state:
            self._feed_touched.add(touched)
        else:
            touched = None
        changes = feed.commit(state, cause=cause, control=control,
                             dwell_ms=dwell_ms, of=of, touched=touched,
                             new_design=bool(new_design) and cause == "load")
        if changes or cause == "command":
            # (after a command, even one that changed nothing: what the app
            # said back, a refusal above all, follows the press)
            self._feed_notices("commit")
        return changes

    def _feed_recent_act(self):
        r = getattr(self, "_feed_recent", None)
        p = getattr(self, "_feed_press", None)
        if r and r[1] == "stroke" and p is not None and p[0] is not None \
                and self._feed_drawing(p[0]):
            # a drag still held on a drawing surface, however long
            return r[1], r[2]
        if r and time.monotonic() - r[0] <= self.FEED_ACTION_WINDOW_S:
            return r[1], r[2]
        return None, None


    # ------------------------------------------------------------------ #
    # the hooks
    # ------------------------------------------------------------------ #
    def _feed_install(self):
        """Bind once, for the life of the app; every handler is a no-op
        when the feed is off. On the window's own tag, appended: the
        root tag already carries <Button-1> bindings (the finder, Settings)
        and nothing generic these could shadow."""
        if self._feed_hooked:
            return
        self._feed_hooked = True
        self._feed_hook_toplevel(self.root)
        # dialogs: hook each top-level window as it first appears
        self.root.bind_all("<Map>", self._feed_on_map, add="+")
        gui_tips.OBSERVERS.append(self._feed_help)
        MENU_OBSERVERS.append(self._feed_menu_entry)
        fn = getattr(self, "_feed_gce_install", None)
        if callable(fn):
            fn()

    def _feed_hook_toplevel(self, top):
        hooked = getattr(self, "_feed_tops", set())
        self._feed_tops = hooked
        if str(top) in hooked:
            return
        hooked.add(str(top))
        for seq, fn in (("<Button-1>", self._feed_on_press),
                        ("<Button-3>", self._feed_on_press3),
                        ("<ButtonRelease-1>", self._feed_on_release),
                        ("<FocusIn>", self._feed_on_focus_in),
                        ("<FocusOut>", self._feed_on_focus_out),
                        ("<KeyPress>", self._feed_on_key),
                        ("<<ComboboxSelected>>", self._feed_on_combo)):
            top.bind(seq, fn, add="+")

    def _feed_on_map(self, e):
        if self._feed is None:
            return
        try:
            w = e.widget
            if isinstance(w, str):
                # a combobox's drop-down list: Tk builds it outside Python,
                # and its list's bindings skip the window tag, so it is
                # pictured when it opens rather than when it is clicked
                if w.endswith(".popdown"):
                    self.root.after(120, lambda p=w: self._feed_menu_picture(p))
            elif isinstance(w, tk.Toplevel):
                self._feed_hook_toplevel(w)
        except Exception:  # noqa: BLE001
            pass

    def _feed_mine(self, w):
        """True for a widget that is gone (nothing to name)."""
        try:
            w.winfo_toplevel()
            return False
        except (tk.TclError, AttributeError):
            return True

    def _feed_note_input(self):
        now = time.monotonic()
        idle = now - getattr(self, "_feed_last_input", now)
        self._feed_last_input = now
        return int(idle * 1000)

    def _feed_on_press(self, e):
        if self._feed is None:
            return
        try:
            w = e.widget
            if isinstance(w, str) or self._feed_mine(w):
                return
            idle_ms = self._feed_note_input()
            self._feed_press = (w, e.x_root, e.y_root, idle_ms)
            # a ribbon tool runs on release and may grey itself by then
            # (Delete, with what it deleted no longer selected)
            tool = _tool_of(w)
            self._feed_press_enabled = getattr(tool, "_enabled", True)
            # a button that closes its own panel (Presets' Load selected)
            # is gone before its release reaches the window's binding:
            # what it was is kept now, and said if it is gone
            if w.winfo_class() in _BUTTON_CLASSES:
                ctl = self._cat_control(w)
                press = self._feed_press
                self.root.after(400, lambda: self._feed_press_gone(
                    w, press, ctl))
            # what opens a native menu is the last thing pressed: its
            # entries reach no binding (MENU_OBSERVERS)
            self._feed_opener = (w, time.monotonic(), "left")
            if self._cat_is_picture(w):
                # a camera that moves now, with no drag, moved by the
                # ViewCube (its press snaps the view)
                self._feed_pic_click_t = time.monotonic()
            elif self._feed_drawing(w):
                # a drag moves a point before its release: a commit the
                # safety net makes meanwhile is this stroke's
                self._feed_recent = (time.monotonic(), "stroke",
                                     self._cat_control(w))
            self._feed_interface_picture(w)
        except Exception:  # noqa: BLE001 -- the feed must not break a click
            pass

    def _feed_press_gone(self, w, press, ctl):
        """A button pressed and destroyed by what it did: its release never
        reached the feed (`_feed_press` still holds it). Its press."""
        if self._feed is None or self._feed_press is not press:
            return
        try:
            if w.winfo_exists():
                return                   # still held down
        except tk.TclError:
            pass
        self._feed_press = None
        if not ctl or not ctl.get("label"):
            return
        if time.monotonic() - getattr(self, "_feed_hook_t", -9) < 0.5:
            return                       # its handler named itself
        try:
            self._feed.command("press", label=ctl["label"],
                              args={"where": ctl["panel"]}, control=ctl,
                              dwell_ms=press[3])
            self._feed_recent = (time.monotonic(), "command", ctl)
            self._feed_commit_soon("command", ctl)
        except Exception:  # noqa: BLE001
            pass

    def _feed_on_press3(self, e):
        """A right press: the opener of the menu it may post."""
        if self._feed is None:
            return
        try:
            w = e.widget
            if isinstance(w, str) or self._feed_mine(w):
                return
            self._feed_note_input()
            row = ""
            if w.winfo_class() == "Treeview":
                iid = w.identify_row(e.y)
                if iid:
                    row = _row_name(w, iid)
            self._feed_opener = (w, time.monotonic(), "right", row)
        except Exception:  # noqa: BLE001
            pass

    def _feed_menu_entry(self, menu, label):
        """MENU_OBSERVERS: a native menu's entry is about to run. A `press`
        named by its path from what opened the menu ("More > Print
        History"); the opener outlined in its panel's picture, once per
        menu, since Windows draws the menu itself outside any picture."""
        feed = self._feed
        if feed is None:
            return
        try:
            chain, _root_menu = menu_path(menu, _one_line(label))
            op = getattr(self, "_feed_opener", None)
            w = None
            head = []
            if op is not None and time.monotonic() - op[1] <= 300:
                w = op[0]
                # the opener's own words first ("More"): the finder may
                # know it by an entry it opens ("Print history")
                name = ""
                if _tool_of(w) is None:
                    try:
                        name = _one_line(str(w.cget("text")))
                    except (tk.TclError, AttributeError):
                        pass
                    if not any(ch.isalpha() for ch in name):
                        name = ""
                name = name or _one_line(self._cat_name(w)[0])
                if op[2] == "right":
                    what = (op[3] if len(op) > 3 and op[3] else name)
                    head = ["Right-click on " + (what or "the window")]
                else:
                    head = [name or "Menu"]
            try:
                panel = self._cat_panel(w) if w is not None else "window"
            except tk.TclError:
                panel, w = "window", None
            path = [x for x in head + chain if x]
            text = " > ".join(path)
            control = {"id": "%s › %s" % (panel, text), "label": text,
                       "panel": panel}
            if w is not None:
                self._feed_opener_picture(w, panel, head[0] if head else "")
            feed.command("press", label=text,
                        args={"menu": path, "where": panel}, control=control,
                        dwell_ms=self._feed_note_input())
            self._feed_recent = (time.monotonic(), "command", control)
            self._feed_commit_soon("command", control)
        except Exception:  # noqa: BLE001
            pass

    def _feed_opener_picture(self, w, panel, opener):
        """The panel a native menu was opened from, the opener outlined:
        once per opener (the menu is drawn by Windows, outside the
        window's pixels)."""
        feed = self._feed
        name = "%s › %s menu" % (panel, opener or "the")
        if name in self._feed_panels or feed.has_interface(name):
            return
        self._feed_panels.add(name)
        self._feed_interface_picture(w, panel=name, label=opener or None)

    def _feed_on_release(self, e):
        if self._feed is None:
            return
        try:
            press, self._feed_press = self._feed_press, None
            w = e.widget
            if isinstance(w, str) and press is not None and \
                    str(press[0]) == w:
                self._feed_press = press  # gone: `_feed_press_gone` says it
                return
            if isinstance(w, str) or self._feed_mine(w) or press is None \
                    or press[0] is not w:
                return
            moved = max(abs(e.x_root - press[1]), abs(e.y_root - press[2]))
            # released over the control: a click, not a press dragged off
            inside = 0 <= e.x < w.winfo_width() and 0 <= e.y < w.winfo_height()
            self._feed_click(w, e, inside, moved > self.FEED_CLICK_SLOP_PX,
                            press[3])
        except Exception:  # noqa: BLE001
            pass

    def _feed_click(self, w, e, inside, dragged, idle_ms):
        """A press and release on `w`: a command if it has a name, a commit
        point either way. On a drawing surface (`_feed_drawing`) it is a
        stroke: no command, and its commit's cause is "stroke"."""
        cls = w.winfo_class()
        picture = self._cat_is_picture(w)
        control = self._cat_control(w, label="3-D picture" if picture
                                    else None)
        if not picture and self._feed_drawing(w):
            # a click drops a point, a drag moves one: each is a stroke of
            # one edit, not a press of a button. (Called a press, it also
            # made the 3-D picture's own refit after it read as the
            # person's: "button".)
            self._feed_recent = (time.monotonic(), "stroke", control)
            self._feed_commit_soon("stroke", control, idle_ms)
            return
        persisted = control["id"] in getattr(self, "_cat_pmap", {})
        click = inside and not dragged
        # The button's own binding has already run (it comes before the
        # window tag): a click that started Generate is that command's
        # control, and one that switched the page is the view's.
        run = getattr(self, "_feed_run", None)
        if click and run is not None and run.get("control") is None \
                and time.time() - run["began"] < self.FEED_ACTION_WINDOW_S:
            run["control"] = control
            return
        if click and self._cat_view()[0] != self._feed_last_view:
            self._feed_view_check(control=control)
            return
        tool = _tool_of(w)
        opener = (tool is not None and tool._menu is not None) or \
            cls == "TMenubutton" or \
            w is (getattr(self, "_nav_btns", None) or {}).get("more")
        if click and opener:
            # it posts a native menu: the entry chosen is the press, by its
            # path (`_feed_menu_entry`); a menu closed unused is no command
            return
        if click and picture:
            # a click in a 3-D picture names nothing: where it landed
            view, _l = self._cat_view()
            self._feed.input("click",
                            x=round(e.x / max(1, w.winfo_width()), 4),
                            y=round(e.y / max(1, w.winfo_height()), 4),
                            button="left", window=view, target=cls)
        elif click and hasattr(w, "feed_row_at"):
            # tiles drawn on one canvas (`gui_preset_tiles`): which was hit
            text = w.feed_row_at(e)
            if text:
                self._feed.command("select", args={"row": text},
                                  label="Select " + _short(text, 60),
                                  control=control, dwell_ms=idle_ms)
        elif click and cls == "Treeview":
            row = w.identify_row(e.y)
            try:
                el = str(w.identify_element(e.x, e.y))
            except tk.TclError:
                el = ""
            # (the arrow opens or closes a branch: a look, not an act)
            if row and "indicator" not in el:
                text = _row_name(w, row)
                if "image" in el:     # the G-code window's eye on a row
                    self._feed.command("show_hide", args={"row": text},
                                      label="Show or hide " + _short(text, 60),
                                      control=control, dwell_ms=idle_ms)
                else:
                    self._feed.command("select", args={"row": text},
                                      label="Select " + _short(text, 60),
                                      control=control, dwell_ms=idle_ms)
        elif click and time.monotonic() - getattr(self, "_feed_hook_t", -9) \
                < 0.5:
            # its handler wrote its own named command (Find, Replace,
            # Compare, Undo, Redo: gui_feed_gcode)
            pass
        elif click and tool is not None and not getattr(
                self, "_feed_press_enabled", tool._enabled):
            # a greyed tool says why on the status line: that is the record
            why = getattr(tool, "_why", None)
            if why:
                self._feed.notice(str(why), level="warning",
                                 source=control["panel"])
        elif click and cls not in _INPUT_CLASSES \
                and not (cls in _TOGGLE_CLASSES and persisted):
            # (a field's or a persisted toggle's commit says what it did)
            text = ""
            try:
                text = str(w.cget("text"))
            except (tk.TclError, AttributeError):
                pass
            if not hasattr(w, "info_text") and control["label"]:
                # (an info dot's popup is its own record)
                self._feed.command("press", label=control["label"],
                                  args={"where": control["panel"]},
                                  control=control, dwell_ms=idle_ms)
        self._feed_recent = (time.monotonic(), "command", control)
        self._feed_commit_soon("command", control)


    @staticmethod
    def _feed_drawing(w):
        """A drawing surface: a canvas that takes drags of its own (the
        Footprint's and a subsection's outline, a linear pattern, a
        mandrel cell). What a press or drag on it does is a stroke."""
        try:
            return w.winfo_class() == "Canvas" and bool(w.bind("<B1-Motion>"))
        except tk.TclError:
            return False

    def _feed_commit_soon(self, cause, control=None, dwell_ms=None, of=None,
                         new_design=False):
        if self._feed is None:
            return
        old = getattr(self, "_feed_pending", None)
        if old and getattr(self, "_feed_commit_id", None) is not None \
                and old[0] == "load":
            # a load still waiting to commit stays the cause (the press
            # that ran it, said after, names it better), with the command
            # it belongs to and whether it replaced the design
            if cause != "load":
                cause, control = "load", control or old[1]
            of = of if of is not None else old[3]
            new_design = new_design or old[4]
        self._feed_pending = (cause, control, dwell_ms, of, new_design)
        if getattr(self, "_feed_commit_id", None) is None:
            self._feed_commit_id = self.root.after_idle(self._feed_commit_now)

    def _feed_commit_now(self):
        self._feed_commit_id = None
        cause, control, dwell, of, new_design = getattr(
            self, "_feed_pending", ("change", None, None, None, False))
        self._feed_pending = None
        try:
            self._feed_commit(cause, control=control, dwell_ms=dwell, of=of,
                             new_design=new_design)
        except Exception:  # noqa: BLE001
            pass

    def _feed_flush(self):
        """A commit still waiting for the idle loop, made now: what a save
        or a load is about to record must follow it in the log."""
        jid = getattr(self, "_feed_commit_id", None)
        if jid is None:
            return
        try:
            self.root.after_cancel(jid)
        except tk.TclError:
            pass
        self._feed_commit_now()

    def _feed_on_combo(self, e):
        if self._feed is None or self._feed_mine(e.widget):
            return
        try:
            control = self._cat_control(e.widget)
            self._feed_recent = (time.monotonic(), "field", control)
            self._feed_commit_soon("field", control)
        except Exception:  # noqa: BLE001
            pass

    def _feed_on_key(self, e):
        if self._feed is None:
            return
        try:
            self._feed_note_input()
            if isinstance(e.widget, str) or self._feed_mine(e.widget):
                return
            ctrl = bool(e.state & 0x4)
            if ctrl and e.keysym.lower() in ("z", "y"):
                self._feed_recent = (time.monotonic(), "undo", None)
                self._feed_commit_soon("undo")
            elif e.keysym in ("Return", "KP_Enter") and \
                    e.widget.winfo_class() in _TYPED_CLASSES:
                control = self._cat_control(e.widget)
                self._feed_recent = (time.monotonic(), "field", control)
                self._feed_commit_soon("field", control)
        except Exception:  # noqa: BLE001
            pass

    # -- a field: focus in, typing, focus out ---------------------------- #
    def _feed_on_focus_in(self, e):
        if self._feed is None:
            return
        try:
            w = e.widget
            if isinstance(w, str) or self._feed_mine(w) \
                    or w.winfo_class() not in _TYPED_CLASSES:
                return
            name = str(w.cget("textvariable"))
            if not name:
                return
            key = self._cat_var2key.get(gui_units.canonical_name(name))
            self._feed_untrace_focus()
            f = {"w": str(w), "widget": w, "key": key, "var": name,
                 "t": time.monotonic(), "shown": self.root.globalgetvar(name),
                 "kept": self._feed_last_state.get(key) if key else None,
                 "typed": None, "cmd": None}

            def touched(*_a, f=f):
                try:
                    v = self.root.globalgetvar(f["var"])
                except tk.TclError:
                    return
                # the furthest edit, not the emptied field on the way to a
                # retype: "12" in 10 -> "" -> "12" -> "" -> "10"
                if str(v) != str(f["shown"]) and str(v).strip():
                    f["typed"] = v
            # a raw Tcl trace (not Variable.trace_add, which needs the
            # Variable object): only reads the field's text, never writes it
            f["cmd"] = self.root.register(touched)
            self.root.tk.call("trace", "add", "variable", name, "write",
                              f["cmd"])
            self._feed_focus = f
        except Exception:  # noqa: BLE001
            pass

    def _feed_untrace_focus(self):
        f = getattr(self, "_feed_focus", None)
        self._feed_focus = None
        if not f or not f.get("cmd"):
            return
        try:
            self.root.tk.call("trace", "remove", "variable", f["var"],
                              "write", f["cmd"])
        except tk.TclError:
            pass
        try:
            self.root.deletecommand(f["cmd"])
        except tk.TclError:
            pass

    def _feed_on_focus_out(self, e):
        f = getattr(self, "_feed_focus", None)
        if self._feed is None or f is None or str(e.widget) != f["w"]:
            return
        try:
            self._feed_untrace_focus()
            dwell = int((time.monotonic() - f["t"]) * 1000)
            control = self._cat_control(f["widget"])
            key = f["key"]
            if key and f["typed"] is not None:
                now = self._cat_state().get(key)
                if str(now) == str(f["kept"]):
                    meta_label = control.get("label")
                    self._feed.revert(key, typed=f["typed"], kept=f["kept"],
                                     label=meta_label)
            elif not key and f["typed"] is not None:
                # a control that keeps no setting (the Fiber target's
                # target, a Calibrate measurement): what it holds now, by
                # the name change_settings takes back
                try:
                    now = self.root.globalgetvar(f["var"])
                except tk.TclError:
                    now = None
                # a Parameters table cell holds a setting the table writes
                # (its commit names it): not an entry of its own. Per
                # scaffold and Per layer are two tables (`_gcp`, `_gcl`).
                cell = any(c.get("w") is f["widget"]
                           for st in (getattr(self, "_gcp", None) or {},
                                      getattr(self, "_gcl", None) or {})
                           for c in (st.get("cells") or {}).values()
                           if isinstance(c, dict))
                if now is not None and str(now) != str(f["shown"]) \
                        and control.get("label") and not cell:
                    # named from the finder's index, as change_settings
                    # finds it; a row of like cells numbers its cell
                    named = control_name(self._finder_index(), f["widget"])
                    if named is None:
                        named = ("%s @ %s" % (control["label"],
                                              control["panel"]),
                                 control["label"], None, None)
                    self._feed.entry(
                        named[0], label=named[1], cell=named[3],
                        before=f["shown"], after=now, control=control,
                        dwell_ms=dwell, display=bool(getattr(
                            f["widget"], "_mew_view_only", False)))
            self._feed_recent = (time.monotonic(), "field", control)
            self._feed_commit_soon("field", control, dwell)
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------ #
    # the poll: views, camera, the safety-net commit, background results
    # ------------------------------------------------------------------ #
    def _feed_poll(self):
        self._feed_poll_id = None
        if self._feed is None:
            return
        if time.monotonic() - getattr(self, "_feed_followed", 0.0) \
                > self.FEED_IDLE_S:
            self.feed_stop("no client followed for %d s" % self.FEED_IDLE_S)
            return
        try:
            self._feed_drain()
            self._feed_view_check()
            self._feed_camera_check()
            self._feed_gce_poll()
            now = time.monotonic()
            if (now - self._feed_last_commit_t >= self.FEED_COMMIT_EVERY_S
                    and not self._feed_typing()
                    and getattr(self, "_feed_commit_id", None) is None):
                cause, control = self._feed_recent_act()
                self._feed_commit(cause or "change", control=control)
        except Exception:  # noqa: BLE001
            pass
        if self._feed is not None:
            self._feed_poll_id = self.root.after(self.FEED_POLL_MS,
                                                self._feed_poll)

    def _feed_typing(self):
        """A field has focus and its text has changed since it got it."""
        f = getattr(self, "_feed_focus", None)
        return f is not None and f.get("typed") is not None

    def _feed_drain(self):
        """Run what background threads handed back (result stills)."""
        q = getattr(self, "_feed_q", None)
        while q is not None:
            try:
                fn = q.get_nowait()
            except queue.Empty:
                break
            try:
                fn()
            except Exception:  # noqa: BLE001
                pass

    def _feed_join(self, timeout):
        end = time.monotonic() + timeout
        for t in getattr(self, "_feed_threads", ()):
            t.join(max(0.0, end - time.monotonic()))
        self._feed_threads = []

    def _feed_bg(self, fn):
        """Run `fn` off the Tk thread (PNG encoding, output hashing)."""
        t = threading.Thread(target=fn, daemon=True)
        t.start()
        self._feed_threads = [x for x in self._feed_threads if x.is_alive()]
        self._feed_threads.append(t)


    def _feed_view_check(self, control=None):
        if self._feed is None:
            return
        view, label = self._cat_view()
        if view == self._feed_last_view:
            return
        now = time.monotonic()
        dwell = int((now - self._feed_view_t) * 1000) \
            if self._feed_last_view is not None else None
        self._feed_last_view = view
        self._feed_view_t = now
        panel = self._cat_panel3d(view)
        cam = None
        if panel is not None:
            nums = cap.camera_numbers(panel._ren)
            self._feed_cam[view] = {"seen": nums, "t": now, "sent": nums}
            cam = _cam_for_feed(nums)
        self._feed.view(view, label=label, camera=cam, control=control,
                       dwell_ms=dwell)
        self._feed_still_soon("view")


    def _feed_camera_check(self):
        view, _l = self._cat_view()
        panel = self._cat_panel3d(view)
        if panel is None:
            return
        self._feed_wheel_tag(panel)
        nums = cap.camera_numbers(panel._ren)
        now = time.monotonic()
        st = self._feed_cam.setdefault(view, {"seen": nums, "t": now,
                                             "sent": nums})
        if cap.camera_moved(nums, st["seen"]):
            if getattr(panel, "_drag", None) is not None:
                st["how"] = {"how": "drag"}          # a drag outranks the rest
            elif "how" not in st:
                st["how"] = self._feed_camera_how(now)
            st["seen"], st["t"] = nums, now
        elif (nums is not None and cap.camera_moved(nums, st["sent"])
              and getattr(panel, "_drag", None) is None      # let go
              and now - st["t"] >= self.FEED_SETTLE_S):
            st["sent"] = nums
            how = st.pop("how", None) or {"how": "app"}
            self._feed.camera(_cam_for_feed(nums, how), view=view,
                             by=_cam_by(how))

    def _feed_camera_how(self, now):
        """What moved an in-process 3-D picture's camera, read when it
        starts moving: the wheel, the ViewCube (a click in the picture), a
        named button pressed just now, or the app itself (a refit after
        Generate)."""
        if now - getattr(self, "_feed_wheel_t", -1e9) <= 0.6:
            return {"how": "wheel"}
        if now - getattr(self, "_feed_pic_click_t", -1e9) <= \
                self.FEED_ACTION_WINDOW_S:
            return {"how": "view_cube"}
        cause, control = self._feed_recent_act()
        if cause == "command" and control:
            return {"how": "button", "control": control.get("label")}
        return {"how": "app"}

    def _feed_wheel_tag(self, panel):
        """See the wheel over a 3-D picture: its own binding ends with
        "break", so a tag of the feed's goes first on the picture's
        host. It only notes the time."""
        host = getattr(panel, "_host", None)
        if host is None:
            return
        try:
            tags = host.bindtags()
            if "FeedWheel" in tags:
                return
            if not getattr(self, "_feed_wheel_bound", False):
                self.root.bind_class("FeedWheel", "<MouseWheel>",
                                     self._feed_on_wheel, add="+")
                self._feed_wheel_bound = True
            host.bindtags(("FeedWheel",) + tuple(tags))
        except tk.TclError:
            pass

    def _feed_on_wheel(self, _e=None):
        if self._feed is not None:
            self._feed_wheel_t = time.monotonic()

    # -- stills ----------------------------------------------------------- #
    def _feed_still_soon(self, reason, of=None, delay=None):
        """A still once the page has drawn. A newer request of the same
        reason replaces a pending one (quick page flips leave one still)."""
        ids = self._feed_still_ids
        old = ids.pop(reason, None)
        if old is not None and reason != "result":
            try:
                self.root.after_cancel(old)
            except tk.TclError:
                pass

        def fire():
            ids.pop(reason, None)
            self._feed_still(reason, of=of)
        ids[reason] = self.root.after(delay or self.FEED_STILL_DELAY_MS, fire)

    #: a page with a 3-D picture waits this long for it to draw before its
    #: still falls back to the whole window (its first visit builds it)
    FEED_STILL_WAIT_S = 12.0

    def _feed_still_after_redraw(self, reason, of, t0):
        """The G-code window's picture build: still running, wait on; done,
        the still one beat later (the build's refit draws then)."""
        if self._feed is None:
            return
        if self._feed_gce_redrawing() \
                and time.monotonic() - t0 < self.FEED_STILL_WAIT_S:
            self._feed_still(reason, of, t0)
            return
        key = "wait-" + reason
        self._feed_still_ids[key] = self.root.after(
            400, lambda: (self._feed_still_ids.pop(key, None),
                          self._feed_still(reason, of, t0, _redrawn=True)))

    def _feed_still(self, reason, of=None, _t0=None, _redrawn=False):
        feed = self._feed
        if feed is None or not self._feed_pictures:
            return
        view, label = self._cat_view()
        panel = self._cat_panel3d(view)
        if panel is None and view in ("gcode", "calibration", "scaffold"):
            # the picture is not drawn yet (the G-code window's first visit
            # builds it): its still waits for it, not the window's
            t0 = _t0 if _t0 is not None else time.monotonic()
            if time.monotonic() - t0 < self.FEED_STILL_WAIT_S:
                key = "wait-" + reason
                self._feed_still_ids[key] = self.root.after(
                    300, lambda: (self._feed_still_ids.pop(key, None),
                                  self._feed_still(reason, of, t0)))
                return
        if panel is not None and not self._cat_drawn(panel):
            t0 = _t0 if _t0 is not None else time.monotonic()
            if time.monotonic() - t0 < self.FEED_STILL_WAIT_S:
                key = "wait-" + reason
                self._feed_still_ids[key] = self.root.after(
                    300, lambda: (self._feed_still_ids.pop(key, None),
                                  self._feed_still(reason, of, t0)))
                return
        if panel is not None and view in ("gcode", "calibration") \
                and not _redrawn and self._feed_gce_redrawing():
            # The G-code window rebuilds its picture when it comes back
            # (from Calibrate, after a load): until the build lands it shows
            # the old picture, dimmed, framed on the whole plate, and the
            # build refits the view a moment later. The still waits for it,
            # then one more beat for the refit to draw.
            t0 = _t0 if _t0 is not None else time.monotonic()
            if time.monotonic() - t0 < self.FEED_STILL_WAIT_S:
                key = "wait-" + reason
                self._feed_still_ids[key] = self.root.after(
                    300, lambda: (self._feed_still_ids.pop(key, None),
                                  self._feed_still_after_redraw(reason, of,
                                                               t0)))
                return
        if panel is not None:
            img = cap.vtk_image(panel._win)
            if img is not None:
                cam = _cam_for_feed(cap.camera_numbers(panel._ren))
                self._feed_bg(lambda: feed.still(
                    _png_bytes(img), reason=reason, of=of, view=view,
                    camera=cam, caption=label + " (3-D picture)"))
                return
        vp = self._cat_viewer_shown()
        if vp is not None:
            path = feed.still_path(reason)
            if path:
                self._feed_snap_n += 1
                n = self._feed_snap_n
                self._feed_snaps[n] = {"path": path, "reason": reason,
                                      "of": of, "view": view,
                                      "label": label}
                if vp.send_child(t="snap", path=path, id=n):
                    return
                self._feed_snaps.pop(n, None)
                try:
                    os.remove(path)
                except OSError:
                    pass
        got = cap.grab_window(self.root)
        if got is not None:
            img = got[0]
            self._feed_bg(lambda: feed.still(
                _png_bytes(img), reason=reason, of=of, view=view,
                caption=label + " (the window)"))

    # -- the embedded viewer's own reports (gui_embed forwards them) ------ #
    def _feed_viewer_event(self, panel, kind, msg):
        feed = self._feed
        if feed is None:
            return
        try:
            role = getattr(panel, "role", "viewer")
            pid, plabel = self._cat_page(panel)
            view, vlabel = pid or role, plabel or role
            if kind == "camera":
                n = {k: msg.get(k) for k in ("position", "focal_point",
                                             "view_up", "view_angle",
                                             "parallel", "parallel_scale")}
                if n["position"] is not None:
                    # the viewer says what moved it (viewer_embed): a drag,
                    # the wheel, a click (its ViewCube), a sidebar button
                    how = {"how": msg.get("how") or "app"}
                    if msg.get("control"):
                        cid = str(msg["control"])
                        how["control"] = self._feed_viewer_labels.get(
                            role, {}).get(cid, cid)
                    feed.camera(_cam_for_feed(n, how), view=view,
                               by=_cam_by(how))
            elif kind == "snapped":
                snap = self._feed_snaps.pop(msg.get("id"), None)
                if snap is None:
                    return
                ok = msg.get("ok") and os.path.isfile(snap["path"]) \
                    and os.path.getsize(snap["path"]) > 0
                if ok:
                    n = {k: msg.get(k) for k in (
                        "position", "focal_point", "view_up", "view_angle",
                        "parallel", "parallel_scale")}
                    feed.still(snap["path"], reason=snap["reason"],
                              of=snap["of"], view=snap["view"],
                              camera=_cam_for_feed(n)
                              if n["position"] is not None else None,
                              caption=snap["label"] + " (viewer)")
                else:
                    try:
                        os.remove(snap["path"])
                    except OSError:
                        pass
            elif kind == "hello":
                self._feed_viewer_labels[role] = {
                    c.get("id"): c.get("label") or c.get("id")
                    for c in msg.get("controls") or () if c.get("id")}
                self._feed_viewer_states[role] = {}
            elif kind == "states":
                known = self._feed_viewer_states.setdefault(role, {})
                labels = self._feed_viewer_labels.get(role, {})
                changed = {}
                for cid, on in (msg.get("states") or {}).items():
                    if cid in known and known[cid] != on:
                        changed[labels.get(cid, cid)] = bool(on)
                    known[cid] = on
                if changed:
                    feed.view(view, label=vlabel, shows={"switched": changed})
                    self._feed_still_soon("view")
            elif kind == "native_fs":
                feed.view(view, label=vlabel,
                         shows={"fullscreen": bool(msg.get("on"))})
                if msg.get("on"):
                    self._feed_still_soon("view")
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------ #
    # interface pictures
    # ------------------------------------------------------------------ #
    def _feed_interface_picture(self, w, panel=None, label=None):
        """The first click in a panel this session: picture the window it
        is in, the clicked control outlined, before the click acts.
        `panel` given: that picture, already decided (a menu's opener,
        named `label`)."""
        feed = self._feed
        if feed is None or not self._feed_pictures:
            return
        if panel is None:
            panel = self._cat_panel(w)
            if panel in self._feed_panels or feed.has_interface(panel):
                return
            self._feed_panels.add(panel)
        w = _tool_of(w) or w             # a ribbon tool: the whole tool
        top = w.winfo_toplevel()
        got = cap.grab_window(top)
        if got is None:
            return
        img, origin = got
        if top is self.root:
            view, _l = self._cat_view()
            p3 = self._cat_panel3d(view)
            if p3 is not None and getattr(p3, "_direct", False):
                cap.paste_gl(img, origin, p3._host, cap.vtk_image(p3._win))
        rect = cap.widget_rect(w, origin)
        cap.outline(img, rect)
        control = self._cat_control(w, label=label or (
            "3-D picture" if self._cat_is_picture(w) else None))
        control["bbox"] = [rect[0], rect[1], rect[2] - rect[0],
                           rect[3] - rect[1]]
        self._feed_bg(lambda: feed.interface(panel, _png_bytes(img),
                                           label=panel, control=control))

    def _feed_menu_picture(self, path):
        """A combobox's drop-down list, open: the window under it with the
        list laid over it where it hangs, the combobox outlined. Once per
        list."""
        feed = self._feed
        if feed is None or not self._feed_pictures:
            return
        try:
            if not int(self.root.tk.call("winfo", "ismapped", path)):
                return
            combo = self.root.nametowidget(path[:-len(".popdown")])
        except (KeyError, tk.TclError, ValueError):
            return
        name, _where, _h = self._cat_name(combo)
        panel = "%s › %s list" % (self._cat_panel(combo), name or "choice")
        if panel in self._feed_panels or feed.has_interface(panel):
            return
        self._feed_panels.add(panel)

        class _Top:                      # what grab_window reads of a window
            def __init__(self_, tkapp, p):
                self_.tk, self_.p = tkapp, p

            def wm_frame(self_):
                return self_.tk.call("wm", "frame", self_.p)
        got = cap.grab_window(combo.winfo_toplevel())
        drop = cap.grab_window(_Top(self.root.tk, path))
        if got is None:
            return
        img, origin = got
        if drop is not None:
            img.paste(drop[0], (drop[1][0] - origin[0],
                                drop[1][1] - origin[1]))
        rect = cap.widget_rect(combo, origin)
        cap.outline(img, rect)
        control = self._cat_control(combo)
        control["bbox"] = [rect[0], rect[1], rect[2] - rect[0],
                           rect[3] - rect[1]]
        self._feed_bg(lambda: feed.interface(panel, _png_bytes(img),
                                           label=panel, control=control))

    # ------------------------------------------------------------------ #
    # on-screen warnings at a decision
    # ------------------------------------------------------------------ #
    def _feed_notices(self, source):
        """Each warning on screen now that was not on screen at the last
        decision: the status line, the G-code page's notice, and every
        visible warning label."""
        feed = self._feed
        found = []
        try:
            st = self.status.get().strip()
            if st and not st.startswith("Generating"):
                low = st.lower()
                # the status line is a readout, reported
                # only when its text changed (the dedupe below)
                level = "error" if low.startswith(("not ", "could not",
                                                   "failed")) else "readout"
                found.append(("status line", st, level))
        except (AttributeError, tk.TclError):
            pass
        try:
            note = getattr(self, "_gce_notice", None)
            if note is not None and note.winfo_ismapped():
                found.append(("G-code page notice",
                              self.gce_notice_var.get(), "warning"))
        except (AttributeError, tk.TclError):
            pass
        for w in getattr(self, "_cat_warn_labels", ()):
            try:
                if w.winfo_ismapped():
                    text = str(w.cget("text")).strip()
                    if text:
                        found.append((self._cat_panel(w), text, "warning"))
            except tk.TclError:
                continue
        seen = self._feed_notices_seen
        now = {}
        for where, text, level in found:
            now[(where, text)] = level
            if (where, text) not in seen:
                feed.notice(text, level=level, source=where)
        self._feed_notices_seen = now

    # ------------------------------------------------------------------ #
    # Generate, presets, refusals: the app's own choke points
    # ------------------------------------------------------------------ #
    def _history_on_run_start(self, mode, args):
        fn = getattr(super(), "_history_on_run_start", None)
        if callable(fn):
            fn(mode, args)
        if self._feed is None:
            return
        try:
            src = getattr(self, "_history_source", lambda m: m)(mode)
            view, label = self._cat_view()
            self._feed_run = {"began": time.time(), "mode": mode,
                             "source": src, "view": view,
                             "cal_type": getattr(self, "_cal_type",
                                                 lambda: None)()
                             if mode == "calibration" else None}
            self._feed_commit("generate", fresh=True)
            self._feed_notices("generate")
        except Exception:  # noqa: BLE001
            pass

    def _history_on_run_finish(self, status, exit_code):
        fn = getattr(super(), "_history_on_run_finish", None)
        if callable(fn):
            fn(status, exit_code)
        feed, run = self._feed, getattr(self, "_feed_run", None)
        if feed is None or run is None:
            return
        self._feed_run = None
        try:
            outcome = status if status in ("ok", "failed", "cancelled") \
                else "failed"
            line = self.status.get()
            outs = []
            if status == "ok":
                outs = [p for p in (getattr(self, "last_gcode", None),
                                    getattr(self, "last_stl", None),
                                    getattr(self, "last_depo", None))
                        if p and os.path.isfile(p)]
            args = {k: run[k] for k in ("mode", "source", "cal_type")
                    if run.get(k)}
            try:
                args["collector"] = self.s_collector.get()
            except (AttributeError, tk.TclError):
                pass
            stl = getattr(self, "last_stl", None) if status == "ok" else None

            def work():
                seq = feed.command("generate", args=args, label="Generate",
                                  outcome=outcome, began=run["began"],
                                  control=run.get("control"),
                                  error=None if outcome == "ok" else line)
                if outcome == "ok":
                    feed.result(of=seq, outputs=outs, summary=line, checks=[
                        {"name": "status", "label": "Status line",
                         "value": line, "status": "info"}])
                self._feed_q.put(lambda: self._feed_result_stills(seq, stl))
            self._feed_bg(work)
        except Exception:  # noqa: BLE001
            pass

    def _feed_result_stills(self, seq, stl):
        """A still of the view the result came back to, and the offscreen
        render of the STL Print History makes."""
        if self._feed is None or seq is None or not self._feed_pictures:
            return
        self._feed_still_soon("result", of=seq, delay=900)
        if not (stl and os.path.isfile(stl)):
            return
        feed = self._feed
        # rendered outside the feed's folder and moved in when it is logged, so
        # its file is named for that moment: a name taken at the request
        # sorted it before stills logged while it rendered (seconds)
        fd, path = tempfile.mkstemp(prefix="mewracle-feed-", suffix=".png")
        os.close(fd)
        try:
            cmd = worker_cmd("worker:viewer", stl, "--thumbnail", path,
                             unbuffered=False)
            proc = subprocess.Popen(cmd, cwd=HERE, creationflags=(
                0x08000000 if IS_WINDOWS else 0))   # CREATE_NO_WINDOW
        except Exception:  # noqa: BLE001
            _feed_unlink(path)
            return

        def place():
            try:
                if self._feed is feed:
                    feed.still(path, reason="result", of=seq, move=True,
                              caption="the STL, rendered offscreen")
            finally:
                _feed_unlink(path)

        def wait():
            try:
                proc.wait(timeout=120)
            except Exception:  # noqa: BLE001
                proc.kill()
            if os.path.isfile(path) and os.path.getsize(path) > 0:
                self._feed_q.put(place)
            else:
                _feed_unlink(path)
        self._feed_bg(wait)

    # ------------------------------------------------------------------ #
    # loads: one decision each, and the design they replace
    # ------------------------------------------------------------------ #
    #: preset kinds whose load replaces the design; the others set the
    #: printer, the physics or a calibration form and leave the design be
    FEED_DESIGN_KINDS = ("scaffold",)

    def _feed_load_begin(self, name, args, label, new_design):
        """A load the user asked for. Its command is written when the first
        preset is applied, so a load cancelled at a question writes
        nothing; every commit the load makes points at it (`of`). False
        inside another load (a collector switch loads presets of its own):
        that one is the decision."""
        if getattr(self, "_feed_load", None) is not None:
            return False
        self._feed_flush()                # what came before it, first
        try:
            self._feed_gce_poll()         # the G-code window's edits too
        except Exception:  # noqa: BLE001
            pass
        self._feed_load = {"name": name, "args": args, "label": label,
                          "new_design": new_design, "seq": None}
        return True

    def _feed_load_seq(self, control):
        load = getattr(self, "_feed_load", None)
        if load is None or self._feed is None:
            return None, False
        if load["seq"] is None:
            load["seq"] = self._feed.command(
                load["name"], args=load["args"], label=load["label"],
                control=control)
            # the G-code window's document, if this load replaces it, is
            # polled after the load ends: the parts it changed are this
            # load's (`_feed_gce_load_take`)
            self._feed_gce_load_mark = {"seq": load["seq"],
                                       "new_design": load["new_design"],
                                       "t": time.monotonic()}
            if load["new_design"]:
                # and the design it brings, when the window takes it under
                # the edits it already holds (`_gce_take_design`)
                self._feed_gce_last_load = dict(self._feed_gce_load_mark)
        return load["seq"], load["new_design"]

    def _feed_load_end(self, mine):
        if not mine:
            return
        load, self._feed_load = getattr(self, "_feed_load", None), None
        if load is not None and load["seq"] is not None:
            # the button that ran it: its press is this command
            self._feed_hook_t = time.monotonic()

    def _preset_load(self, kind):
        if self._feed is None:
            return super()._preset_load(kind)
        name = noun = None
        try:
            st = self._pstores[kind]
            idx = self._selected_preset_index(kind)
            noun = st.get("noun")
            if idx is not None:
                name = st["presets"][idx]["name"]
        except Exception:  # noqa: BLE001
            pass
        mine = self._feed_load_begin(
            "load_preset", {"name": name, "kind": kind},
            "Load %s “%s”" % (noun or "%s preset" % kind, name),
            kind in self.FEED_DESIGN_KINDS)
        try:
            return super()._preset_load(kind)
        finally:
            self._feed_load_end(mine)

    def _collector_mode_chosen(self):
        if self._feed is None:
            return super()._collector_mode_chosen()
        try:
            mode = self.s_collector.get()
        except (AttributeError, tk.TclError):
            mode = None
        # a collector loads its own default printer and design: when it
        # has a design, that replaces the one on the page
        mine = self._feed_load_begin("switch_collector", {"collector": mode},
                             "Collector: %s" % mode, True)
        try:
            return super()._collector_mode_chosen()
        finally:
            self._feed_load_end(mine)

    def reproduce_run(self, record):
        if self._feed is None:
            return super().reproduce_run(record)
        rid = (record or {}).get("id") or ""
        title = (record or {}).get("title") or ""
        mine = self._feed_load_begin("reproduce_run", {"run": rid, "title": title},
                             "Reproduce run %s" % (title or rid), True)
        try:
            return super().reproduce_run(record)
        finally:
            self._feed_load_end(mine)

    def _apply_preset_for_kind(self, kind, data):
        out = super()._apply_preset_for_kind(kind, data)
        if self._feed is not None:
            try:
                control = {"id": "preset:" + str(kind),
                           "label": "%s preset" % kind,
                           "panel": self._cat_view()[1] or ""}
                of, replaces = self._feed_load_seq(control)
                new_design = replaces and kind in self.FEED_DESIGN_KINDS
                # what the app settles after the load is the load's too
                self._feed_recent = (time.monotonic(), "load", control)
                if getattr(self, "_gce_in_preset_scope", False):
                    # the G-code window loads through the designer's
                    # variables and takes the design back when its scope
                    # ends: the load is what stands after that (and after
                    # the app's own recompute), one commit
                    control["panel"] = "%s › Presets" % control["panel"]
                    self._feed_commit_soon("load", control, of=of,
                                          new_design=new_design)
                else:
                    self._feed_commit("load", fresh=True, control=control,
                                     of=of, new_design=new_design)
            except Exception:  # noqa: BLE001
                pass
        return out

    # ------------------------------------------------------------------ #
    # saves: the design as it stands, kept
    # ------------------------------------------------------------------ #
    def _commit_presets(self, kind, select, status=None, *a, **k):
        out = super()._commit_presets(kind, select, status, *a, **k)
        if self._feed is not None and isinstance(status, str) \
                and status.startswith(("Saved ", "Updated ")):
            try:
                name = self._pstores[kind]["presets"][select]["name"]
                self._feed_flush()
                self._feed_commit("command", fresh=True)
                self._feed.command(
                    "save_preset", args={"name": name, "kind": kind},
                    label=status.split("”")[0] + ("”" if "”" in status
                                                   else ""),
                    saves_design=kind in self.FEED_DESIGN_KINDS)
                self._feed_hook_t = time.monotonic()
            except Exception:  # noqa: BLE001
                pass
        return out

    def save_gcode_as(self):
        return self._feed_saving("save_gcode", "Save g-code as",
                                super().save_gcode_as)

    def save_result_as(self):
        return self._feed_saving("save_stl", "Save STL as",
                                super().save_result_as)

    def _export_as(self, src, title, ext, *a, **k):
        # Save STL after an exact build opens its dialog later, outside
        # save_result_as (gui_run `_build_exact_stl`)
        return self._feed_saving(
            "save_stl" if ext == ".stl" else "save_gcode", title,
            super()._export_as, src, title, ext, *a, **k)

    #: the file dialogs a save may ask through
    _FEED_SAVE_DIALOGS = ("asksaveasfilename", "askdirectory")

    def _feed_saving(self, name, label, fn, *a, **k):
        """Run a save; when it wrote files, a `name` command saying where,
        marked as saving the design. The dialog's answer is read on its
        way back (the dialog itself is untouched), and a file counts as
        written when it is new or changed since that answer."""
        if self._feed is None or getattr(self, "_feed_in_save", False):
            return fn(*a, **k)
        chosen = []
        before = {}
        orig = {d: getattr(filedialog, d) for d in self._FEED_SAVE_DIALOGS}

        def watch(d):
            def ask(*aa, **kk):
                out = orig[d](*aa, **kk)
                if out:
                    chosen.append(str(out))
                    before[str(out)] = _feed_files_now(str(out))
                return out
            return ask
        for d in self._FEED_SAVE_DIALOGS:
            setattr(filedialog, d, watch(d))
        self._feed_in_save = True
        try:
            return fn(*a, **k)
        finally:
            self._feed_in_save = False
            for d, f in orig.items():
                setattr(filedialog, d, f)
            try:
                self._feed_saved(name, label, chosen, before)
            except Exception:  # noqa: BLE001
                pass

    def _feed_saved(self, name, label, chosen, before):
        feed = self._feed
        if feed is None:
            return
        for path in chosen:
            now = _feed_files_now(path)
            files = sorted(f for f, st in now.items()
                           if before[path].get(f) != st)
            if not files:
                continue
            self._feed_flush()
            self._feed_commit("command", fresh=True)
            args = {"path": path}
            if files != [os.path.basename(path)]:
                args["files"] = files
            seq = feed.command(name, args=args, label=label,
                               saves_design=True)
            self._feed_hook_t = time.monotonic()
            # a picture of what was saved, as of a Generate's result: the
            # view it was saved from, and a saved STL rendered offscreen
            folder = path if os.path.isdir(path) else os.path.dirname(path)
            stl = next((os.path.join(folder, f) for f in files
                        if f.lower().endswith(".stl")), None)
            self._feed_result_stills(seq, stl)

    def _refuse(self, text, log=True):
        out = super()._refuse(text, log)
        if self._feed is not None:
            try:
                view, label = self._cat_view()
                self._feed.notice(text, level="error", source=label)
            except Exception:  # noqa: BLE001
                pass
        return out

    # ------------------------------------------------------------------ #
    # Ctrl+F, tooltips and glossary
    # ------------------------------------------------------------------ #
    def open_finder(self, _event=None):
        self._feed_search_logged = False
        return super().open_finder(_event)

    def _finder_go(self, _event=None):
        if self._feed is not None and getattr(self, "_finder_results", None):
            try:
                hit = self._finder_results[self._finder_at()]
                self._feed.search(self._finder_query.get(),
                                 results=len(self._finder_results),
                                 chosen="%s (%s)" % (hit.label, hit.where))
                self._feed_search_logged = True
            except Exception:  # noqa: BLE001
                pass
        return super()._finder_go(_event)

    def close_finder(self, _event=None):
        if self._feed is not None and not getattr(self, "_feed_search_logged",
                                                 False):
            try:
                q = self._finder_query.get().strip()
                if q:
                    self._feed.search(q, results=len(getattr(
                        self, "_finder_results", ()) or ()), chosen=None)
            except Exception:  # noqa: BLE001
                pass
        self._feed_search_logged = True
        return super().close_finder(_event)

    def _feed_help(self, kind, widget, text, title=None):
        """gui_tips' observer: a hover tip or a click-open popup shown."""
        feed = self._feed
        if feed is None:
            return
        try:
            if self._feed_mine(widget):
                return
            term = getattr(widget, "_glossary_term", None)
            via = "glossary" if term else (
                "tooltip" if kind == "tooltip" else "doc")
            # the glossary term, the popup's title, or the name of the
            # control the tip belongs to (the top row's design summary is
            # "Design summary", not the words it shows); the tip's first
            # line only when nothing names it
            name = ""
            try:
                name = _one_line(self._cat_name(widget)[0])
            except (tk.TclError, AttributeError):
                pass
            topic = term or title or name or \
                _short(str(text).strip().splitlines()[0] if str(text).strip()
                       else "", 60) or "tip"
            now = time.monotonic()
            key = (str(widget), via)
            if now - self._feed_help_seen.get(key, -1e9) < \
                    self.FEED_HELP_REPEAT_S:
                return
            self._feed_help_seen[key] = now
            feed.help(str(topic), via=via, text=str(text)[:800])
        except Exception:  # noqa: BLE001
            pass
