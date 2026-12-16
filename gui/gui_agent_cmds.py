#!/usr/bin/env python3
"""gui_agent_cmds.py -- MODERN-UI ONLY: MEWracle's named commands, run by
an agent (the second half of `gui_agent`).

A step the activity feed reports and an agent's call are the same command.
Every command the feed reports (`gui_feed`, `gui_feed_gcode`) runs here
under the SAME name with the SAME arguments, so an agent can repeat a
person's session step by step, and the feed of an agent's session reads
like a person's:

  load_preset {name, kind}      the preset's row selected, then the load
                                (`_preset_load`)
  switch_collector {collector}  the Collector radio's command
                                (`_collector_mode_chosen`)
  reproduce_run {run, title}    a Print History run's settings back
                                (`reproduce_run`, the record by its id)
  open_gcode {path}             File > Open on the G-code window
  save_gcode {path}             Save g-code as / Save STL as, answered with
  save_stl {path}               `path` instead of the file dialog
  save_preset {name, kind}      Save preset, its name prompt answered
  select {row, where?}          a list's row clicked (the G-code window's
                                browser, Presets, Print History...)
  compare {on}                  the G-code window's Compare
  replace / replace_all         the find bar's, with its words and options
  click / drag {points, ...}    the mouse on the 3-D picture or a drawing
                                surface: Measure, click-to-select, the
                                gimbal, outlines, a Wave, the mandrel cell
                                (`gui_agent_pointer`)
  <an edit> {args}              a G-code window edit by its operation:
                                insert, type, delete, edit_line, rule,
                                offset, scale, layer_shift, speed,
                                speed_scale, repeat, round, arcs_to_chords,
                                to_relative, to_absolute, strip_comments,
                                strip_e, strip_line_numbers; and
                                delete_edit, switch_edit, change_edit on an
                                edit already made

WHERE THE NAMES COME FROM. An edit's name and arguments are the feed's
reading of the engine's own edit (`gui_feed_gcode.edit_name` /
`edit_args` over a `mew_gcode` chip), and its op list is the engine's
(`mew_gcode.TRANSFORM_KINDS`, `INSERT_FORMS`). So the edit is rebuilt from
the arguments as the chip the feed read, added the way the window's own
tools add one (`_gce_edit_finish`, `_gce_snap`, `Document.add`,
`_gce_rerender`: one undo step), and the feed, reading the window, reports
the same command back. The other commands are paths through code, not data
the app lists, so each maps by hand to the method the feed wraps for it
(`_LOADS_AND_SAVES`).

A SUBSECTION (Section > Subsection: a region of the print that Save STL as
writes as its own STL; the g-code is not changed) is data the page keeps
(`gce.subsections`), not an engine edit. `subsection {args}` adds one from
the args the feed reports for it, a field left out taking the tool's own
default for this print (`_subsection_default`), checked as the tool's Done
checks it; delete_edit / switch_edit / change_edit with `edit:
"subsection"` act on one by its id or name (`_agent_subsection_on`).

WHERE A REPORTED STEP CANNOT BE REPEATED FROM ITS ARGS, the command says so
instead of guessing: an insert of more than 12 lines (the feed keeps the
first 12 and "... N more"), and a stitched piece (the feed keeps its line
count, not its text)."""

import json
import os
import re

from gui_agent_pointer import POINTER_ABOUT, _AgentPointerMixin
import time
import tkinter as tk
from tkinter import filedialog

#: commands that are paths through code: name -> (about, arguments)
_LOADS_AND_SAVES = {
    "load_preset": ("Load a preset by its name and kind (scaffold, machine, "
                    "calibration...). `unsaved`: discard (default in a "
                    "hidden MEWracle), save or cancel, the answer to "
                    "\"save the page's work first?\".",
                    {"name": "preset name", "kind": "preset kind",
                     "unsaved": "discard | save | cancel"}),
    "switch_collector": ("Switch the collector, which loads its printer and "
                         "design: plate or mandrel.",
                         {"collector": "plate | mandrel",
                          "unsaved": "discard | save | cancel"}),
    "reproduce_run": ("Load a Print History run's settings back (read_state "
                      "with runs: true lists the runs).",
                      {"run": "run id", "title": "or its title"}),
    "open_gcode": ("File > Open on the G-code window: a g-code file "
                   "replaces the design on the page.",
                   {"path": "a .gcode file",
                    "unsaved": "discard | save | cancel"}),
    "save_gcode": ("Save g-code as, to `path`.", {"path": "a .gcode file"}),
    "save_stl": ("Save STL as, to `path`. A design with subsections "
                 "writes each one's own STL into `path`'s folder "
                 "instead, and the reply lists them.",
                 {"path": "a .stl file"}),
    "save_preset": ("Save the current settings as a preset of `kind` under "
                    "`name` (an existing name is overwritten).",
                    {"name": "preset name", "kind": "preset kind"}),
    "select": ("Click a list's row by its words (\"Layer 3\", a preset's "
               "name, a run).", {"row": "the row's words",
                                 "where": "optional panel"}),
    "compare": ("The G-code window's Compare on or off.", {"on": "bool"}),
    "replace": ("The G-code window's find bar: replace the next match.",
                {"find": "words", "replace_with": "words",
                 "match_case": "bool", "whole_word": "bool",
                 "regex": "bool"}),
    "replace_all": ("The G-code window's find bar: replace every match.",
                    {"find": "words", "replace_with": "words",
                     "match_case": "bool", "whole_word": "bool",
                     "regex": "bool"}),
    "answer_dialog": ("Answer the dialog that is open (read_state's "
                      "`dialog`: a question, a message, a name prompt, a "
                      "file dialog), as a person clicks it. Replies when "
                      "the command that opened it has finished, with what "
                      "it did (`finished`), or with the next dialog.",
                      {"button": "a button's words, as `dialog` lists them",
                       "text": "what to type in its field first",
                       "checks": "{box label: true | false} first",
                       "path": "a file dialog: the file to answer"}),
    "simulation": ("Play the Simulation (the print with the physics jet), "
                   "as its play bar does: `time` (s) or `fraction` (0 to "
                   "1) jumps there paused; `play` true plays (for `for_s` "
                   "seconds, then pauses) and false pauses; `restart`; "
                   "`faster` / `slower` press those buttons n times; "
                   "`show` sets the scene's switches by name (Machine, "
                   "Printhead, Jet, Deposition, Collector...: hide the "
                   "printer to look at the fibers). Replies with the clock, "
                   "the switches and the readout (line, move, diameter, "
                   "CTS, jet lag); capture_view then shows the frame.",
                   {"time": "seconds", "fraction": "0 to 1",
                    "play": "bool", "for_s": "seconds to play",
                    "restart": "bool", "faster": "n", "slower": "n",
                    "show": "{switch name: true | false}"}),
}

#: the edit commands that act on an edit already made, by its args
_ON_EDITS = ("delete_edit", "switch_edit", "change_edit")
#: what the feed keeps of a long insert: its first lines, then this
_MORE = re.compile(r"^… (\d+) more$")
#: an insert's anchor (`mew_gcode.Anchor`), as the command list states it
_ANCHOR_UNITS = ("start", "end", "header", "group", "layer", "pass", "line")
_ANCHOR_ARGS = ("{unit: start | end | header | group | layer | pass | line, "
                "side: before | after, key: a list: [] for start, end and "
                "header; [piece, group] for a group; [piece, group, layer] "
                "for a layer, with its pass after for a pass; a line's key "
                "for a line. piece is \"base\" for the generated g-code; "
                "group and layer count from 0. The feed reports an "
                "insert's anchor in this form}")


def _tup(x):
    """A JSON list back to the engine's tuples, nested."""
    if isinstance(x, list):
        return tuple(_tup(v) for v in x)
    return x


def _gce_names():
    """The feed's edit naming, imported (never copied) so the two cannot
    drift: (edit_name, edit_args, its op -> name map)."""
    import gui_feed_gcode as rg
    return rg.edit_name, rg.edit_args, dict(rg._OP_NAMES)


class _AgentCommandsMixin(_AgentPointerMixin):
    """The named commands for `_AgentMixin` (which subclasses this)."""

    # ------------------------------------------------------------------ #
    # the vocabulary: every command, from MEWracle's own sources
    # ------------------------------------------------------------------ #
    def agent_commands(self):
        """{name: {"about", "args"}} for every command the feed reports
        that an agent can run."""
        out = {n: {"about": t} for n, t in self.COMMANDS.items()}
        for n, (about, args) in _LOADS_AND_SAVES.items():
            out[n] = {"about": about, "args": args}
        for n, (about, args) in POINTER_ABOUT.items():
            out[n] = {"about": about, "args": args}
        try:
            import mew_gcode as eng
            edit_name, _a, _o = _gce_names()
        except Exception:  # noqa: BLE001 -- a build without the G-code window
            return out
        out["insert"] = {
            "about": "G-code window: insert lines at an anchor, as Insert's "
                     "forms do. `form` {kind, fields} (kinds: %s) writes "
                     "the line for the flavor; else `lines`."
                     % ", ".join(k for k, _l, _f in eng.INSERT_FORMS),
            "args": {"lines": "[g-code lines]", "anchor": _ANCHOR_ARGS,
                     "form": "{kind, ...fields}; a field left out takes "
                             "the form's default, as the form shows it",
                     "made_as": "form kind"},
            # each kind's fields, as its form shows them
            "forms": {k: {f[0]: "%s%s%s" % (
                f[1], " (%s)" % f[2] if f[2] else "",
                ", default %g" % f[3] if isinstance(f[3], float)
                else (", default %r" % f[3] if f[3] else ""))
                for f in fs} for k, _l, fs in eng.INSERT_FORMS}}
        out["type"] = {"about": "G-code window: lines typed into the text "
                                "(an insert or a line edit kept as typing).",
                       "args": {"lines|line": "as insert or edit_line"}}
        out["delete"] = {"about": "G-code window: delete a generated line, "
                                  "or a block of them (`unit` layer: the "
                                  "whole layer the line starts).",
                         "args": {"line": "the line key", "unit": "layer",
                                  "more_lines": "how many more",
                                  "more": "[their keys]"}}
        out["edit_line"] = {"about": "G-code window: change one generated "
                                     "line's words (op words: set/drop) or "
                                     "text (op replace).",
                            "args": {"line": "the line key", "op": "words | "
                                     "replace", "set": "{letter: value}",
                                     "drop": "[letters]", "text": "line"}}
        out["rule"] = {"about": "G-code window: a rule, g-code written at "
                                "every place of a kind.",
                       "args": {"text": "g-code", "where": " | ".join(
                           k for k, _l in eng.WHERE_CHOICES),
                           "every": "N", "first": "1-based",
                           "last": "1-based", "n": "N or Z", "name": "name"}}
        for op, label in eng.TRANSFORM_KINDS:
            name = edit_name({"kind": "transform", "op": op})
            fields = {f[0]: "%s%s" % (f[1], " (%s)" % f[2] if f[2] else "")
                      for f in eng.TRANSFORM_FIELDS.get(op, ())}
            out[name] = {"about": "G-code window: %s, on `scope`." % label,
                         "args": {"params": fields or {},
                                  "scope": "{kind: all | layers | group | "
                                           "piece | lines | set | edit, "
                                           "first, last}"}}
        out["subsection"] = {
            "about": "G-code window: Section > Subsection, a region of the "
                     "print that Save STL as writes as its own STL (the "
                     "g-code is not changed). Fields left out take the "
                     "tool's defaults for this print. delete_edit, "
                     "switch_edit (`on`: enabled) and change_edit act on "
                     "one with edit \"subsection\" and its id or name.",
            "args": {"name": "unique name", "shape": "box | circle | "
                     "sphere | outline", "center": "[x, y, z] mm",
                     "size": "[x, y, z] mm", "rotation": "degrees",
                     "z_mode": "height | layers", "layer_start": "1-based",
                     "layer_end": "1-based", "reference": "0-based "
                     "scaffold", "outline_mm": "[[x, y], ...] (outline)",
                     "enabled": "bool"}}
        for n, about in (("delete_edit", "remove an edit already made"),
                         ("switch_edit", "switch an edit on or off (`on`)"),
                         ("change_edit", "change an edit (`was`: its words "
                                         "before) to these args")):
            out[n] = {"about": "G-code window: %s, named by the args the "
                               "feed reported for it." % about,
                      "args": {"edit": "its edit name", "...": "its args"}}
        return out

    # ------------------------------------------------------------------ #
    # dispatch
    # ------------------------------------------------------------------ #
    def _agent_cmd(self, name, args):
        """Run a named command other than generate / press / undo / redo.
        None when `name` is no command."""
        if name in _LOADS_AND_SAVES:
            return getattr(self, "_agent_cmd_" + name)(args)
        if name in POINTER_ABOUT:
            return self._agent_pointer(name, args)
        if name == "subsection" or (name in _ON_EDITS and str(
                args.get("edit") or "") == "subsection"):
            self._agent_busy_refuse()
            return self._agent_gce_ready(
                lambda: self._agent_subsection(name, args), name)
        if name in _ON_EDITS:
            return self._agent_gce_ready(
                lambda: self._agent_edit_on(name, args), name)
        try:
            edit_name, _a, ops = _gce_names()
            import mew_gcode as eng
        except Exception:  # noqa: BLE001
            return None
        edits = {"insert", "type", "delete", "edit_line", "rule", "stitch"}
        edits.update(edit_name({"kind": "transform", "op": op})
                     for op, _l in eng.TRANSFORM_KINDS)
        if name in edits:
            self._agent_busy_refuse()
            return self._agent_gce_ready(
                lambda: self._agent_edit(name, args), name)
        return None

    def _agent_after(self, what, extra=None, before=None, seconds=None):
        """The usual reply, once the app has settled: what changed, the
        state, the dialogs."""
        st = {"before": before}

        def reply():
            out = {"command": what}
            if extra:
                out.update(extra() if callable(extra) else extra)
            if st["before"] is not None:
                state2, cat2 = self._agent_vocab()
                moved, unseen = self._agent_reported(
                    [k for k, v in state2.items()
                     if st["before"].get(k) != v])
                changed = []
                for k in moved:
                    row = self._agent_row(k, state2, cat2)
                    row["from"] = self._agent_json(st["before"].get(k))
                    changed.append(row)
                out["changed"] = changed
                if unseen:
                    out["unreported"] = unseen
            out.update(self._agent_summary())
            out["dialogs"] = self._agent_said()
            return out
        return self._agent_settle(reply, seconds, what=what)

    @staticmethod
    def _agent_json(v):
        if isinstance(v, (str, int, float, bool)) or v is None:
            return v
        return str(v)

    def _agent_busy_refuse(self):
        if getattr(self, "proc", None) is not None:
            from gui_agent import AgentError
            raise AgentError("MEWracle is generating; wait for it to finish.")

    # ------------------------------------------------------------------ #
    # loads
    # ------------------------------------------------------------------ #
    def _agent_unsaved_answer(self, args):
        """How a load answers "save the page's work first?": `unsaved` if
        given, else discard in a hidden MEWracle (the agent's own work), and
        in the user's window the question is the user's."""
        ans = str(args.get("unsaved") or "").strip().lower() or None
        if ans is None and self._agent_mode == "hidden":
            ans = "discard"
        if ans not in (None, "save", "discard", "cancel"):
            from gui_agent import AgentError
            raise AgentError("unsaved: discard, save or cancel.")
        return ans

    def _agent_answering(self, ans, fn):
        """Run `fn` with the unsaved-work question answered `ans`."""
        if ans is None or not hasattr(self, "_gw_ask_unsaved"):
            return fn()
        self._gw_ask_unsaved = lambda *_a, **_k: ans
        try:
            return fn()
        finally:
            try:
                del self._gw_ask_unsaved
            except AttributeError:
                pass

    def _agent_cmd_load_preset(self, args):
        from gui_agent import AgentError
        self._agent_busy_refuse()
        name = str(args.get("name") or "").strip()
        kind = str(args.get("kind") or "scaffold").strip()
        stores = getattr(self, "_pstores", None) or {}
        st = stores.get(kind)
        if st is None:
            raise AgentError("No preset kind %r. Kinds: %s." % (
                kind, ", ".join(sorted(stores))))
        idx = self._preset_name_index(kind, name) if name else None
        if idx is None:
            raise AgentError("No %s preset is called %r. Presets: %s." % (
                kind, name, "; ".join(p["name"] for p in st["presets"])))
        iid = (st.get("parent_iid") or {}).get(idx)
        table = st.get("table")
        if table is None or not iid:
            # the list is built when its card first shows
            self._refresh_preset_list(kind, select=idx)
            iid = (st.get("parent_iid") or {}).get(idx)
            table = st.get("table")
        if table is None or not iid:
            raise AgentError("The %s presets list is not built yet." % kind)
        table.selection_set(iid)
        table.focus(iid)
        ans = self._agent_unsaved_answer(args)
        before, _cat = self._agent_vocab()
        out = self._agent_answering(ans, lambda: self._preset_load(kind))
        return self._agent_after("load_preset", {
            "args": {"name": st["presets"][idx]["name"], "kind": kind},
            "loaded": out is not False}, before=before, seconds=1.0)

    def _agent_cmd_switch_collector(self, args):
        from gui_agent import AgentError
        self._agent_busy_refuse()
        mode = str(args.get("collector") or "").strip().lower()
        var = getattr(self, "s_collector", None)
        if var is None:
            raise AgentError("This MEWracle has no collector switch.")
        choices = self._agent_collectors()
        if choices and mode not in choices:
            raise AgentError("collector: one of %s." % ", ".join(choices))
        before, _cat = self._agent_vocab()
        ans = self._agent_unsaved_answer(args)

        def go():
            var.set(mode)                 # the radio writes, then commands
            return self._collector_mode_chosen()
        self._agent_answering(ans, go)
        return self._agent_after("switch_collector",
                                 {"args": {"collector": mode},
                                  "collector": var.get()},
                                 before=before, seconds=1.5)

    def _agent_cmd_open_gcode(self, args):
        from gui_agent import AgentError
        self._agent_busy_refuse()
        path = os.path.abspath(str(args.get("path") or "").strip())
        if not os.path.isfile(path):
            raise AgentError("No file at %r." % path)
        if not hasattr(self, "_gce_load_file"):
            raise AgentError("This MEWracle has no G-code window.")
        before, _cat = self._agent_vocab()
        ans = self._agent_unsaved_answer(args)
        self._nav_select("gcode")
        self._agent_answering(ans, lambda: self._gce_load_file(path))
        doc = getattr(self, "_gce_doc", None) or {}
        opened = doc.get("path") == path
        return self._agent_after("open_gcode", {
            "args": {"path": path}, "opened": opened}, before=before,
            seconds=1.0)

    def _agent_collectors(self):
        try:
            import gui_presets
            return list(getattr(gui_presets, "AXIS_SHORT", {}) or {})
        except Exception:  # noqa: BLE001
            return []

    def _agent_history_store(self):
        fn = getattr(self, "_hist_store", None)
        if callable(fn):
            return fn()
        import mew_history
        from gui_common import USER_DATA_DIR
        return mew_history.HistoryStore(os.path.join(USER_DATA_DIR,
                                                     "history"))

    def agent_runs(self, limit=50):
        """The Print History runs, newest first: what `reproduce_run`
        names. The saved log's runs too."""
        store = self._agent_history_store()
        runs = []
        try:
            runs = list(store.load_runs())
        except Exception:  # noqa: BLE001
            runs = []
        try:
            saved = store.load_saved()
        except Exception:  # noqa: BLE001
            saved = []
        seen = {r.get("id") for r in runs}
        for s in saved or ():
            r = s.get("record") if isinstance(s, dict) and \
                isinstance(s.get("record"), dict) else s
            if isinstance(r, dict) and r.get("id") not in seen:
                runs.append(dict(r, saved=True))
                seen.add(r.get("id"))
        return runs[:limit] if limit else runs

    def _agent_cmd_reproduce_run(self, args):
        from gui_agent import AgentError
        self._agent_busy_refuse()
        rid = str(args.get("run") or "").strip()
        title = str(args.get("title") or "").strip()
        runs = self.agent_runs(limit=0)
        feed = next((r for r in runs if rid and r.get("id") == rid), None)
        if feed is None and title:
            feed = next((r for r in runs if r.get("title") == title), None)
        if feed is None:
            raise AgentError("No Print History run %r%s. read_state with "
                             "runs: true lists them (%d here)." % (
                                 rid or title, (" (%r)" % title)
                                 if rid and title else "", len(runs)))
        before, _cat = self._agent_vocab()
        self.reproduce_run(feed)
        return self._agent_after("reproduce_run", {
            "args": {"run": feed.get("id"), "title": feed.get("title") or ""}},
            before=before, seconds=1.5)

    # ------------------------------------------------------------------ #
    # saves: the path an agent gives, where a person answers a dialog
    # ------------------------------------------------------------------ #
    def _agent_with_path(self, path, fn):
        """Run `fn` with every save dialog answering `path` (a file, or for
        a folder dialog its folder). The dialogs are put back after."""
        names = ("asksaveasfilename", "askdirectory")
        orig = {n: getattr(filedialog, n) for n in names}
        folder = os.path.dirname(path) or "."

        def ans(n):
            def ask(*_a, **_k):
                self._agent_dialogs_answered.append(n)
                return folder if n == "askdirectory" else path
            return ask
        self._agent_dialogs_answered = []
        for n in names:
            setattr(filedialog, n, ans(n))
        try:
            return fn()
        finally:
            for n, f in orig.items():
                setattr(filedialog, n, f)

    def _agent_save(self, what, args, fn):
        from gui_agent import AgentError
        self._agent_busy_refuse()
        path = str(args.get("path") or "").strip()
        if not path:
            raise AgentError("%s needs a path." % what)
        path = os.path.abspath(path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            st0 = os.stat(path)
            was = (st0.st_size, st0.st_mtime_ns)
        except OSError:
            was = None
        folder = os.path.dirname(path)

        def stls():
            out = {}
            try:
                for n in os.listdir(folder):
                    if n.lower().endswith(".stl"):
                        st = os.stat(os.path.join(folder, n))
                        out[n] = (st.st_size, st.st_mtime_ns)
            except OSError:
                pass
            return out
        stls_before = stls() if what == "save_stl" else {}
        self._agent_with_path(path, fn)
        if what == "save_stl" and getattr(self, "_exact_build_busy", False):
            # the design has subsections: Save STL writes each region as
            # its own STL in `path`'s folder, in a worker; reply once done
            return self._agent_subsection_stls(path, stls, stls_before)

        def extra():
            out = {"args": {"path": path}}
            try:
                st1 = os.stat(path)
                now = (st1.st_size, st1.st_mtime_ns)
            except OSError:
                now = None
            out["written"] = now is not None and now != was
            if out["written"]:
                from gui_agent import _sha256
                out["file"] = {"file": path, "bytes": now[0],
                               "sha256": _sha256(path)}
            else:
                out["error"] = (getattr(self, "_agent_refused", None) or
                                self.status.get() or "Nothing was written.")
            return out
        return self._agent_after(what, extra, seconds=0.3)

    def _agent_subsection_stls(self, path, stls, before):
        """Wait for Save STL's subsection build; reply with the STLs it
        wrote. A cancel stops the build as the app's Cancel does."""
        from gui_agent import _PENDING, _Wait, _sha256

        def poll():
            if getattr(self, "_exact_build_busy", False):
                return _PENDING

            def extra():
                now = stls()
                folder = os.path.dirname(path)
                files = [{"file": os.path.join(folder, n), "bytes": v[0],
                          "sha256": _sha256(os.path.join(folder, n))}
                         for n, v in sorted(now.items())
                         if before.get(n) != v]
                out = {"args": {"path": path}, "subsections": True,
                       "written": bool(files), "files": files}
                if not files:
                    out["error"] = (getattr(self, "_agent_refused", None) or
                                    self.status.get() or
                                    "Nothing was written.")
                return out
            return self._agent_after("save_stl", extra, seconds=0.3)
        return _Wait(poll, 1800.0, "save_stl", on_cancel=self.cancel)

    def _agent_cmd_save_gcode(self, args):
        self._agent_refused = None
        return self._agent_save("save_gcode", args, self.save_gcode_as)

    def _agent_cmd_save_stl(self, args):
        self._agent_refused = None
        return self._agent_save("save_stl", args, self.save_result_as)

    def _agent_cmd_save_preset(self, args):
        from gui_agent import AgentError
        self._agent_busy_refuse()
        name = str(args.get("name") or "").strip()
        kind = str(args.get("kind") or "scaffold").strip()
        if not name:
            raise AgentError("save_preset needs a name.")
        if kind not in (getattr(self, "_pstores", None) or {}):
            raise AgentError("No preset kind %r." % kind)
        import gui_widgets
        real = gui_widgets.ask_string
        gui_widgets.ask_string = lambda *_a, **_k: name
        try:
            self._preset_save_new(kind)
        finally:
            gui_widgets.ask_string = real
        return self._agent_after("save_preset", lambda: {
            "args": {"name": name, "kind": kind},
            "saved": self._preset_name_index(kind, name) is not None},
            seconds=0.3)

    # ------------------------------------------------------------------ #
    # select: a list's row clicked
    # ------------------------------------------------------------------ #
    def _agent_cmd_select(self, args):
        """A list's row clicked. The list is reached as a person reaches
        it: the G-code window shown (its browser fills once its g-code is
        in), and a panel the list sits in opened by its ribbon tool
        ("G-code window › Presets": the Presets tool)."""
        from gui_agent import AgentError, _PENDING, _Wait, _norm
        row = str(args.get("row") or "").strip()
        if not row:
            raise AgentError("select needs a row.")
        st = {"opened": False, "t0": None}

        def poll():
            if st["t0"] is None:
                st["t0"] = time.monotonic()
            found = self._agent_rows(row, args.get("where"))
            if found:
                return self._agent_select_row(row, found)
            if not st["opened"]:
                st["opened"] = True
                if self._agent_open_panel(args.get("where")):
                    return _PENDING
            if time.monotonic() - st["t0"] < 10:
                return _PENDING          # a list being rebuilt (a load)
            raise AgentError("No list has a row %r%s." % (
                row, " in %r" % args.get("where") if args.get("where")
                else ""))
        if "g-code window" in _norm(args.get("where") or "g-code window"):
            return self._agent_gce_ready(lambda: _Wait(poll, 30.0, "select"),
                                         "select")
        return _Wait(poll, 30.0, "select")

    def _agent_open_panel(self, where):
        """Open the G-code window panel `where` names by its ribbon tool
        ("G-code window › Presets" -> Presets). True when one was pressed."""
        from gui_agent import _norm
        parts = [p.strip() for p in str(where or "").replace(
            ">", "›").split("›") if p.strip()]
        if len(parts) < 2 or _norm(parts[0]) != "g-code window":
            return False
        want = _norm(parts[-1])
        for cap, w_where, w, menu in self._agent_controls():
            if menu is None and _norm(cap) == want and \
                    _norm(w_where).startswith("g-code window > ribbon"):
                try:
                    w.invoke()
                    return True
                except (tk.TclError, AttributeError):
                    return False
        return False

    def _agent_rows(self, row, where=None):
        """[(tree, iid, panel)]: the rows of every list whose words are
        `row` (in the panel `where`)."""
        from gui_agent import _norm
        from gui_catalog import _row_name
        where = _norm(where or "")
        q = _norm(row)
        found = []
        todo = [self.root]
        while todo:
            w = todo.pop()
            try:
                todo.extend(w.winfo_children())
                if w.winfo_class() != "Treeview":
                    continue
            except tk.TclError:
                continue
            try:
                panel = self._cat_panel(w)
            except Exception:  # noqa: BLE001
                panel = ""
            if where and where not in _norm(panel):
                continue

            def walk(parent):
                for iid in w.get_children(parent):
                    yield iid
                    yield from walk(iid)
            for iid in walk(""):
                if _norm(_row_name(w, iid)) == q:
                    found.append((w, iid, panel))
        return found

    def _agent_select_row(self, row, found):
        shown = [f for f in found if self._agent_viewable(f[0])]
        w, iid, panel = (shown or found)[0]
        gce_tree = getattr(self, "_gce_tree", None)
        parent = w.parent(iid)
        while parent:
            w.item(parent, open=True)
            parent = w.parent(parent)
        w.selection_set(iid)
        w.focus(iid)
        w.see(iid)
        if w is gce_tree and hasattr(self, "_gce_tree_act"):
            self._gce_tree_act(iid)
        else:
            w.event_generate("<<TreeviewSelect>>")
        others = ["%s (%s)" % (row, f[2]) for f in (shown or found)[1:4]]
        return self._agent_after("select", {"args": {"row": row},
                                            "where": panel,
                                            **({"others": others}
                                               if others else {})},
                                 seconds=0.3)

    @staticmethod
    def _agent_viewable(w):
        try:
            return bool(w.winfo_viewable())
        except tk.TclError:
            return False

    # ------------------------------------------------------------------ #
    # answer_dialog: the open dialog's button, as a person clicks it
    # ------------------------------------------------------------------ #
    def _agent_cmd_answer_dialog(self, args):
        import gui_agent as ga
        from gui_agent import AgentError, _norm, _PENDING, _Wait
        if not ga._MODALS:
            raise AgentError("No dialog is open.")
        m = ga._MODALS[-1]
        d = ga._modal_describe(m)
        want = _norm(args.get("button") or "")
        path = str(args.get("path") or "").strip()
        title = d.get("title") or ""
        if m.get("widget") is not None:
            act = self._agent_dialog_widgets(m["widget"], want, args, d)
        elif m["kind"] == "file":
            hwnd = ga._win_dialog(title)
            if hwnd is None:
                raise AgentError("The file dialog %r cannot be reached "
                                 "from here." % title)
            import ctypes
            if path:
                path = os.path.abspath(path)
                if not ga._win_file_answer(hwnd, path):
                    raise AgentError("The file dialog %r has no name box."
                                     % title)
            elif want == "cancel":
                ctypes.windll.user32.PostMessageW(hwnd, 0x0111, 2, 0)
            else:
                raise AgentError("A file dialog: give path, or button "
                                 "Cancel.")
            act = None
        else:
            if want not in ga._MB_IDS or want not in \
                    [_norm(b) for b in d.get("buttons") or ()]:
                raise AgentError("%r has no button %r. Buttons: %s." % (
                    title, args.get("button"), ", ".join(d["buttons"])))
            hwnd = ga._win_dialog(title)
            if hwnd is None:
                raise AgentError("The message %r cannot be reached from "
                                 "here." % title)
            import ctypes
            ctypes.windll.user32.PostMessageW(hwnd, 0x0111,
                                              ga._MB_IDS[want], 0)
            act = None
        if act is not None:
            self.root.after_idle(act)
        answered = {"title": title, "button": args.get("button") or
                    ("path" if path else "")}
        if path:
            answered["path"] = path
        t0 = time.monotonic()

        def poll():
            if m in ga._MODALS:
                if time.monotonic() - t0 > 10.0:
                    raise AgentError("The dialog %r did not close." % title)
                return _PENDING
            newer = ga._MODALS and ga._MODALS[-1] is not m
            if not newer and self._agent_early and \
                    time.monotonic() - t0 < self.AGENT_GENERATE_S:
                return _PENDING         # the command it stopped carries on
            if time.monotonic() - t0 < 0.3:
                return _PENDING

            def reply():
                out = {"command": "answer_dialog", "answered": answered}
                out.update(self._agent_summary())
                out["dialogs"] = self._agent_said()
                return out
            return self._agent_settle(reply, 0.0, what="answer_dialog")
        return _Wait(poll, self.AGENT_GENERATE_S + 60, "answer_dialog")

    def _agent_dialog_widgets(self, top, want, args, d):
        """Fill a Tk dialog's field and boxes now; return its button's
        press (or raise naming the buttons it has)."""
        from gui_agent import AgentError, _norm
        btn, entries, boxes = None, [], []
        todo = [top]
        while todo:
            x = todo.pop(0)
            try:
                todo.extend(x.winfo_children())
                cls = x.winfo_class()
            except tk.TclError:
                continue
            if cls in ("TButton", "Button") and btn is None:
                try:
                    if _norm(x.cget("text")) == want:
                        btn = x
                except tk.TclError:
                    pass
            elif cls in ("TEntry", "Entry"):
                entries.append(x)
            elif cls in ("TCheckbutton", "Checkbutton"):
                boxes.append(x)
        if btn is None:
            raise AgentError("%r has no button %r. Buttons: %s." % (
                d.get("title"), args.get("button"),
                ", ".join(d.get("buttons") or ()) or "none"))
        if "disabled" in str(btn.cget("state")):
            raise AgentError("%r is greyed." % args.get("button"))
        if args.get("text") is not None:
            if not entries:
                raise AgentError("%r has no field to type in."
                                 % d.get("title"))
            e = entries[0]
            e.delete(0, "end")
            e.insert(0, str(args["text"]))
        for label, on in (args.get("checks") or {}).items():
            box = next((b for b in boxes
                        if _norm(b.cget("text")) == _norm(label)), None)
            if box is None:
                raise AgentError("%r has no box %r." % (d.get("title"),
                                                         label))
            var = str(box.cget("variable"))
            cur = box.getvar(var) in (1, True, "1", "true") if var else False
            if bool(on) != cur:
                box.invoke()
        return btn.invoke

    # ------------------------------------------------------------------ #
    # simulation: the Simulation's play bar
    # ------------------------------------------------------------------ #
    def _agent_cmd_simulation(self, args):
        from gui_agent import AgentError, _PENDING, _Wait
        t0 = time.monotonic()
        st = {"sent": False, "until": None, "paused": False, "presses": 0,
              "before": None}
        if self._cat_view()[0] != "view":
            self._nav_select("view")

        def panel():
            vp = self._cat_viewer_shown()
            if vp is None or not hasattr(vp, "_press_role"):
                return None
            return vp

        def send(vp):
            total = float((vp._last_state or {}).get("total") or 0.0)
            if args.get("restart"):
                vp._press_role("restart")
            for role in ("faster", "slower"):
                for _ in range(max(0, min(20, int(args.get(role) or 0)))):
                    vp._press_role(role)
            t = None
            if args.get("time") is not None:
                t = float(args["time"])
            elif args.get("fraction") is not None:
                t = float(args["fraction"]) * total
            if t is not None:
                vp._send({"t": "scrub", "time": max(0.0, min(t, total))})
            press_next_switch(vp)
            play = args.get("play")
            playing = bool((vp._last_state or {}).get("playing"))
            if play is not None and bool(play) != playing:
                vp._press_role("play")
            if play and args.get("for_s"):
                st["until"] = time.monotonic() + max(
                    0.0, min(float(args["for_s"]), 600.0))

        def switches(vp):
            """{name: on} of the viewer's scene switches."""
            out = {}
            for cid, name in (getattr(vp, "_toggle_names", None)
                              or {}).items():
                sw = (getattr(vp, "_toggles", None) or {}).get(cid)
                if sw is not None:
                    out[name] = bool(sw.get())
            return out

        def switch_presses(vp):
            """[(control id, wanted)] for `show`: each switch named that is
            not already as asked. A name it lacks is refused, naming them."""
            want = args.get("show") or {}
            if not isinstance(want, dict):
                raise AgentError("show takes {switch name: true | false}.")
            names = {str(n).casefold(): cid for cid, n in
                     (getattr(vp, "_toggle_names", None) or {}).items()}
            out = []
            for name, on in want.items():
                cid = names.get(str(name).strip().casefold())
                if cid is None:
                    raise AgentError("The Simulation has no switch %r: %s."
                                     % (name, ", ".join(sorted(
                                         switches(vp)))))
                if bool(vp._toggles[cid].get()) != bool(on):
                    out.append((cid, bool(on)))
            return out

        def press_next_switch(vp):
            """Press ONE switch not yet as asked; True if it pressed. One
            at a time, re-read after each: a switch can carry others
            (Machine off hides the Printhead too), so a second press
            judged from the first reading would turn it back on."""
            todo = switch_presses(vp)
            if not todo or st["presses"] > 2 * len(args.get("show") or {}):
                return False
            st["presses"] += 1
            st["before"] = switches(vp)
            vp._send({"t": "btn", "id": todo[0][0]})
            return True

        def readout(vp):
            s = dict(vp._last_state or {})
            out = {"time_s": round(float(s.get("time") or 0.0), 3),
                   "total_s": round(float(s.get("total") or 0.0), 3),
                   "playing": bool(s.get("playing")),
                   "speed": s.get("speed")}
            out["show"] = switches(vp)
            rows = getattr(vp, "_last_readout", None) or []
            if rows:
                out["readout"] = {("%s %s" % (r.get("g", ""), r.get("k", "")))
                                  .strip(): r.get("v", r.get("value"))
                                  for r in rows}
            return out

        def poll():
            vp = panel()
            if vp is not None and not st["sent"] and getattr(
                    vp, "_result_gen", None) != getattr(
                    self, "_result_gen", 0) and self._viewer_result_ready():
                # the viewer still shows an older result: entering the page
                # reloads it, and a play bar set before that reload would be
                # set on the old file and then thrown away with it
                if not st.get("reload"):
                    st["reload"] = True
                    self._load_viewer_if_shown()
                vp = None
            if vp is None or vp._last_state is None:
                if time.monotonic() - t0 > 90:
                    raise AgentError("The Simulation's viewer did not "
                                     "start: Generate first.")
                return _PENDING
            if not st["sent"]:
                send(vp)
                st["sent"] = time.monotonic()
                return _PENDING
            if time.monotonic() - st["sent"] < 0.5:
                return _PENDING            # the child's state comes back
            if st["before"] is not None:
                # a press is judged only once the viewer has answered it and
                # its switches have stopped changing: a visible window's
                # viewer can take over 0.5 s, and one press can move several
                # switches in turn, so a second press read off a half-told
                # state undoes the first
                now, cur = time.monotonic(), switches(vp)
                if cur != st.get("last_sw"):
                    st["last_sw"], st["still"] = cur, now
                waited = now - st["sent"]
                if waited < 5.0 and (cur == st["before"]
                                     or now - st["still"] < 0.6):
                    return _PENDING
                st["before"] = None
            if press_next_switch(vp):
                st["sent"] = time.monotonic()
                return _PENDING
            if st["until"] is not None:
                if time.monotonic() < st["until"]:
                    return _PENDING
                if not st["paused"] and (vp._last_state or {}).get(
                        "playing"):
                    vp._press_role("play")
                st["paused"] = True
                st["until"] = None
                st["sent"] = time.monotonic()
                return _PENDING
            out = {"command": "simulation", "args": dict(args)}
            out.update(readout(vp))
            now = {k.casefold(): v for k, v in out["show"].items()}
            unmet = sorted(n for n, on in (args.get("show") or {}).items()
                           if now.get(str(n).strip().casefold(),
                                      bool(on)) != bool(on))
            if unmet:
                out["show_not_as_asked"] = unmet
            out.update(self._agent_summary())
            return out
        return _Wait(poll, 720.0, "simulation")

    # ------------------------------------------------------------------ #
    # Compare, the find bar
    # ------------------------------------------------------------------ #
    def _agent_cmd_compare(self, args):
        from gui_agent import AgentError
        if getattr(self, "gce", None) is None:
            raise AgentError("The G-code window has not opened yet.")
        want = bool(args.get("on", True))
        if (getattr(self, "_gce_wc", None) is not None) != want:
            self._gce_toggle_whatchanged()
        return self._agent_after("compare", lambda: {
            "args": {"on": want},
            "on": getattr(self, "_gce_wc", None) is not None}, seconds=0.3)

    def _agent_find_bar(self, args):
        from gui_agent import AgentError
        ed = getattr(self, "gce", None)
        if ed is None:
            raise AgentError("The G-code window has not opened yet.")
        ed.find_var.set(str(args.get("find") or ""))
        ed.repl_var.set(str(args.get("replace_with") or ""))
        ed.find_case.set(bool(args.get("match_case")))
        ed.find_word.set(bool(args.get("whole_word")))
        ed.find_regex.set(bool(args.get("regex")))
        return ed

    def _agent_cmd_replace(self, args):
        ed = self._agent_find_bar(args)
        ed.replace_one()
        return self._agent_after("replace", lambda: {
            "said": ed._find_msg.get()}, seconds=0.3)

    def _agent_cmd_replace_all(self, args):
        ed = self._agent_find_bar(args)
        ed.replace_all()
        return self._agent_after("replace_all", lambda: {
            "said": ed._find_msg.get()}, seconds=0.3)

    # ------------------------------------------------------------------ #
    # the G-code window's edits
    # ------------------------------------------------------------------ #
    def _agent_gce_ready(self, then, what):
        """Call `then()` once the G-code window is shown and holds its
        g-code: a person is on it to edit, and it writes its text after it
        first shows (and regenerates after a change)."""
        from gui_agent import AgentError, _PENDING, _Wait
        if self._cat_view()[0] not in ("gcode", "calibration"):
            self._nav_select("gcode")
        t0 = time.monotonic()

        def poll():
            m = self._gce_model_now() if hasattr(self, "_gce_model_now") \
                else None
            if (m is None or self._agent_gce_busy()) and \
                    time.monotonic() - t0 < 60:
                return _PENDING
            if m is None:
                raise AgentError("The G-code window has no g-code yet.")
            return then()
        return _Wait(poll, 200.0, what)

    def _agent_gce(self):
        """(engine, document) of the G-code window, which holds g-code."""
        from gui_agent import AgentError
        eng = self._gce_engine() if hasattr(self, "_gce_engine") else None
        m = self._gce_model_now() if hasattr(self, "_gce_model_now") \
            else None
        if eng is None or m is None:
            raise AgentError("The G-code window has no g-code yet.")
        return eng, m

    def _agent_edit_dict(self, name, args, eng, m):
        """The chip the feed read, rebuilt from the args it reported
        (`gui_feed_gcode.edit_args`, read backwards)."""
        from gui_agent import AgentError
        _en, _ea, ops = _gce_names()
        a = {k: v for k, v in dict(args).items()
             if k not in ("edit", "on", "was")}
        made_as = a.pop("made_as", "")
        typed = name == "type"
        if name == "stitch" or "source" in a and "anchor" not in a:
            if a.get("source") == "designer":
                raise AgentError("The designer's own piece is not stitched.")
            raise AgentError(
                "A stitched piece cannot be made from its recorded args: "
                "the feed keeps how many lines it had, not the lines. "
                "Use insert with the lines, or press Stitch file.")
        if "anchor" in a or name == "insert":
            lines = [str(x) for x in (a.get("lines") or ())]
            form = a.get("form")
            if form is not None and not (isinstance(form, dict)
                                         and form.get("kind")):
                raise AgentError("form is {kind, ...its fields}, e.g. "
                                 "{\"kind\": \"comment\", \"text\": ...}.")
            # a form makes the lines when none are given (as the Insert
            # form does), or when the feed kept only the first of them
            filled = None
            if form and (not lines or _MORE.match(lines[-1])):
                forms = {k: [f[0] for f in fs]
                         for k, _l, fs in eng.INSERT_FORMS}
                takes = forms.get(form["kind"])
                if takes is None:
                    raise AgentError("No Insert form is called %r; they are "
                                     "%s." % (form["kind"], ", ".join(forms)))
                fields = {k: v for k, v in form.items() if k != "kind"}
                odd = sorted(set(fields) - set(takes))
                # a field left out is what the form shows in it (Dwell's
                # 2 s, Wait for temperature's 90 °C), not zero
                for k, _l, fs in eng.INSERT_FORMS:
                    if k == form["kind"]:
                        for f in fs:
                            if f[0] not in fields and f[3] not in (None, ""):
                                fields[f[0]] = f[3]
                if odd:
                    raise AgentError("The %r form takes %s, not %s." % (
                        form["kind"], ", ".join(takes) or "no fields",
                        ", ".join(odd)))
                filled = fields
                try:
                    lines = list(eng.make_command(form["kind"], m.flavor,
                                                  **fields))
                except eng.CommandUnavailable as exc:
                    raise AgentError(str(exc))
            elif lines and _MORE.match(lines[-1]):
                raise AgentError(
                    "This insert had %d lines; the feed keeps the "
                    "first %d, so it cannot be made again from them. "
                    "Give all its lines." % (
                        len(lines) - 1 + int(_MORE.match(lines[-1])
                                             .group(1)), len(lines) - 1))
            if not lines:
                raise AgentError("An insert needs `lines` or a `form`.")
            anchor = a.get("anchor") or {}
            if not isinstance(anchor, dict) or \
                    anchor.get("unit", "start") not in _ANCHOR_UNITS or \
                    anchor.get("side", "after") not in ("before", "after") \
                    or not isinstance(anchor.get("key", []), list):
                raise AgentError("anchor is %s." % _ANCHOR_ARGS)
            d = {"kind": "insert", "lines": lines,
                 "anchor": anchor, "typed": typed,
                 "what": made_as or ("custom" if not form else
                                     form.get("kind", ""))}
            if form:
                # with the defaults it was made with: the edit is rebuilt
                # from these
                d["command"] = dict(form, **(filled or {}))
            return d
        if name in ("delete", "edit_line") or (typed and "line" in a):
            line = _tup(a.get("line") or ())
            d = {"kind": "line_edit", "op": a.get("op") or (
                "delete" if name == "delete" else "words"),
                 "typed": typed, "what": made_as or "line"}
            for k in ("set", "drop", "text", "unit"):
                if a.get(k):
                    d[k] = a[k]
            r = self._gce_render()
            keys = {tuple(rl.key) for rl in r.lines if rl.key}
            at = next((rl for rl in r.lines if tuple(rl.uid) == line), None)
            if line in keys or at is None:
                d["key"] = line         # (not here: carried, as the engine)
            else:
                # a line that is no generated line of its own (a ;LAYER
                # marker, a join): an edit on its rendered identity, made
                # as the engine makes one from typing (`_at_edit`)
                d["at"] = line
                d["key"] = m._at_key(at)
                d["stage"] = m._at_stage(at)
            more = a.get("more")
            n_more = int(a.get("more_lines") or 0)
            if more:
                d["more"] = [_tup(k) for k in more]
            elif n_more:
                raise AgentError(
                    "This delete took %d more lines with it, and the "
                    "feed keeps only how many: give their keys as "
                    "`more`." % n_more)
            return d
        if name == "rule":
            d = {"kind": "rule", "what": made_as or "rule"}
            for k in ("text", "where", "every", "first", "last", "n",
                      "name"):
                if k in a:
                    d[k] = a[k]
            return d
        back = {v: k for k, v in ops.items()}
        op = a.get("op") or back.get(name, name)
        if op not in dict(eng.TRANSFORM_KINDS):
            raise AgentError("No G-code window edit is called %r." % name)
        params = dict(a.get("params") or {})
        fields = eng.TRANSFORM_FIELDS.get(op, ())
        if not params:
            params = {f[0]: f[3] for f in fields}
        # as the form takes them: its own fields, numbers where it shows a
        # number, one of its choices where it offers a list
        odd = sorted(set(params) - {f[0] for f in fields})
        if odd:
            raise AgentError("%s takes %s, not %s." % (
                name, ", ".join(f[0] for f in fields) or "no params",
                ", ".join(odd)))
        choices = getattr(eng, "TRANSFORM_CHOICES", {}).get(op, {})
        for f in fields:
            v = params.get(f[0])
            if v in (None, ""):
                continue
            if f[0] in choices:
                ok = [c[0] for c in choices[f[0]]]
                if str(v) not in ok:
                    raise AgentError("%s's %s is one of %s." % (
                        name, f[0], ", ".join(ok)))
            elif isinstance(f[3], (int, float)) and \
                    not isinstance(f[3], bool):
                try:
                    float(v)
                except (TypeError, ValueError):
                    raise AgentError("%s's %s (%s%s) must be a number, not "
                                     "%r." % (name, f[0], f[1], " in " + f[2]
                                              if f[2] else "", v))
        return {"kind": "transform", "op": op, "params": params,
                "scope": a.get("scope") or {"kind": "all"},
                "what": made_as or op}

    def _agent_edit(self, name, args):
        """An edit by its operation: the chip the feed would read,
        added as the window's tools add one (one undo step)."""
        from gui_agent import AgentError
        self._agent_busy_refuse()
        eng, m = self._agent_gce()
        d = self._agent_edit_dict(name, args, eng, m)
        try:
            chip = eng.change_from_dict(d)
        except (TypeError, ValueError) as exc:
            raise AgentError("Those args do not make a %s edit: %s"
                             % (name, exc))
        lines0 = self._agent_gce_lines()

        def go():
            self._gce_edit_finish(keep=True)        # an open form: kept
            before = self._gce_snap()
            mm = self._gce_model_now()
            c = mm.add(chip)
            self._gce_rerender(before)
            return c

        st = {}
        st["chip"] = go()

        def extra():
            mm = self._gce_model_now()
            c = st["chip"]
            out = {"args": args, "edit": c.id}
            try:
                out["label"] = eng.chip_label(mm, c)
            except Exception:  # noqa: BLE001
                pass
            try:
                r = self._gce_render()
                if c.id in (getattr(r, "unplaced", None) or ()):
                    out["warning"] = ("The edit is in, but its place is not "
                                      "in this g-code: it writes nothing.")
            except Exception:  # noqa: BLE001
                pass
            out["lines_before"] = lines0
            out["lines"] = self._agent_gce_lines()
            return out
        return self._agent_after(name, extra)

    def _agent_gce_lines(self):
        try:
            return self.gce.get_text().count("\n") + 1
        except Exception:  # noqa: BLE001
            return None

    def _agent_edit_on(self, name, args):
        """delete_edit / switch_edit / change_edit: the edit named by the
        args the feed reported for it, as the Changes list's own controls."""
        from gui_agent import AgentError
        self._agent_busy_refuse()
        eng, m = self._agent_gce()
        _en, edit_args, _ops = _gce_names()
        want = {k: v for k, v in dict(args).items() if k not in ("on",
                                                                 "was")}

        def same(c):
            got = edit_args(c.to_dict())
            got = json.loads(json.dumps(got, default=str))
            return all(got.get(k) == v for k, v in json.loads(
                json.dumps(want, default=str)).items())
        if name == "change_edit":
            was = str(args.get("was") or "")
            hits = [c for c in m.changes if eng.chip_label(m, c) == was]
        else:
            hits = [c for c in m.changes if same(c)]
        if not hits:
            raise AgentError("No edit here matches those args%s." % (
                " (was %r)" % args.get("was") if name == "change_edit"
                else ""))
        c = hits[0]

        def go():
            self._gce_edit_finish(keep=True)
            before = self._gce_snap()
            mm = self._gce_model_now()
            if name == "delete_edit":
                mm.remove(c.id)
            elif name == "switch_edit":
                mm.toggle(c.id, bool(args.get("on")))
            else:
                d = self._agent_edit_dict(args.get("edit") or "", args,
                                          eng, mm)
                new = eng.change_from_dict(dict(d, id=c.id, on=c.on))
                mm.changes[mm.changes.index(mm.get(c.id))] = new
            self._gce_rerender(before)
        go()
        return self._agent_after(name, {"args": args, "edit": c.id})

    # ------------------------------------------------------------------ #
    # subsections: regions the page keeps, written as STLs of their own
    # ------------------------------------------------------------------ #
    #: a subsection's fields an agent gives (`_subsection_default` makes
    #: the rest, and its id)
    _SUB_FIELDS = ("name", "shape", "center", "size", "rotation", "z_mode",
                   "layer_start", "layer_end", "reference", "outline_mm",
                   "snap_surface", "enabled")

    def _agent_subsection(self, name, args):
        """`subsection` adds one; delete_edit / switch_edit / change_edit
        with edit "subsection" act on one. Waits for the page's picture,
        which the tool measures its defaults from."""
        from gui_agent import AgentError, _PENDING, _Wait
        if not hasattr(self, "_subsections"):
            raise AgentError("This MEWracle has no subsections.")
        t0 = time.monotonic()

        def poll():
            try:
                default = self._subsection_default()
            except ValueError as exc:
                if time.monotonic() - t0 < 60:
                    return _PENDING
                raise AgentError(str(exc))
            if name == "subsection":
                return self._agent_subsection_add(args, default)
            return self._agent_subsection_on(name, args)
        return _Wait(poll, 90.0, name)

    def _agent_sub_args(self, args):
        """The fields `args` sets; refuses one a subsection does not have."""
        from gui_agent import AgentError
        a = {k: v for k, v in dict(args).items()
             if k not in ("edit", "id", "was", "on", "kind")}
        unknown = sorted(set(a) - set(self._SUB_FIELDS))
        if unknown:
            raise AgentError("A subsection has no %s; its fields are %s."
                             % (", ".join(unknown),
                                ", ".join(self._SUB_FIELDS)))
        if "size" in a and "outline_mm" not in a and \
                a.get("shape") != "outline":
            from gui_gcode_subsection import _rect
            try:
                a["outline_mm"] = _rect(float(a["size"][0]),
                                        float(a["size"][1]))
            except (TypeError, ValueError, IndexError, KeyError):
                pass                       # the check below says why
        return a

    def _agent_sub_check(self, s, others):
        """`s` as the tool's Done would keep it, or AgentError saying what
        to fix (`_subsection_value`'s checks, on args instead of fields)."""
        from gui_agent import AgentError
        import mew_subsection
        if s.get("shape") not in ("box", "circle", "sphere", "outline"):
            raise AgentError("shape: box, circle, sphere or outline.")
        try:
            s["center"] = [float(x) for x in s["center"]]
            s["size"] = [float(x) for x in s["size"]]
            s["rotation"] = float(s.get("rotation") or 0.0)
            s["layer_start"] = int(s["layer_start"])
            s["layer_end"] = int(s["layer_end"])
            s["reference"] = int(s.get("reference") or 0)
            if len(s["center"]) != 3 or len(s["size"]) != 3:
                raise ValueError
            if "outline_mm" in s:
                s["outline_mm"] = [[float(x), float(y)]
                                   for x, y in s["outline_mm"]]
        except (TypeError, ValueError, KeyError):
            raise AgentError("center and size are [x, y, z] in mm, "
                             "outline_mm [[x, y], ...] in mm, the layers "
                             "and reference whole numbers.")
        if s.get("z_mode", "height") not in ("height", "layers"):
            raise AgentError("z_mode: height or layers.")
        if s["shape"] == "outline":
            pts = s.get("outline_mm") or []
            if len(pts) < 3:
                raise AgentError("An outline needs at least three points "
                                 "(outline_mm).")
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            s["size"][0], s["size"][1] = max(xs) - min(xs), max(ys) - min(ys)
        if min(s["size"]) <= 0:
            raise AgentError("Each size must be above 0 mm.")
        s["name"] = str(s.get("name") or "").strip()
        if not s["name"]:
            raise AgentError("Give the subsection a name.")
        if any(x.get("name", "").casefold() == s["name"].casefold()
               for x in others):
            raise AgentError("Give each subsection a different name.")
        n = len(self._subsection_layers())
        if not 1 <= s["layer_start"] <= s["layer_end"] or \
                (n and s["layer_end"] > n):
            raise AgentError("Layers run 1 to %d; the first no later than "
                             "the last." % n)
        count = self._gce_scaffold_count()
        if count and not 0 <= s["reference"] < count:
            raise AgentError("reference: a scaffold, 0 to %d." % (count - 1))
        s["enabled"] = bool(s.get("enabled", True))
        try:
            mew_subsection.clipping_planes(self._subsection_tube_frame(s))
        except (ValueError, KeyError, TypeError) as exc:
            raise AgentError(str(exc))
        return s

    def _agent_subsection_add(self, args, default):
        from gui_agent import AgentError
        subs = self._subsections()
        sid = args.get("id")
        if sid and any(x.get("id") == sid for x in subs):
            raise AgentError("Subsection %s is already here: change it "
                             "with change_edit." % sid)
        s = dict(default)
        if sid:
            s["id"] = str(sid)
        s.update(self._agent_sub_args(args))
        s = self._agent_sub_check(s, subs)
        self._subsections_set(subs + [s])       # as the tool's Done does
        return self._agent_after("subsection",
                                 {"args": args, "subsection": s})

    def _agent_subsection_on(self, name, args):
        """delete_edit / switch_edit / change_edit on a subsection, named by
        its id, its name, or (change_edit) `was`: its words before."""
        from gui_agent import AgentError
        subs = self._subsections()
        hit = None
        was = str(args.get("was") or "")
        if name == "change_edit" and was:
            hit = next((x for x in subs if was in (
                "Subsection %s" % x.get("name"), x.get("name"))), None)
        if hit is None and args.get("id"):
            hit = next((x for x in subs if x.get("id") == args["id"]), None)
        if hit is None and args.get("name"):
            want = str(args["name"]).casefold()
            hit = next((x for x in subs
                        if str(x.get("name", "")).casefold() == want), None)
        if hit is None:
            raise AgentError("No subsection here matches those args "
                             "(here: %s)." % (", ".join(
                                 str(x.get("name")) for x in subs) or "none"))
        rest = [x for x in subs if x is not hit]
        if name == "delete_edit":
            new, s = rest, hit
        else:
            s = dict(hit)
            if name == "switch_edit":
                s["enabled"] = bool(args.get("on"))
            else:
                s.update(self._agent_sub_args(args))
                s = self._agent_sub_check(s, rest)
            new = [s if x is hit else x for x in subs]
        self._subsections_set(new)
        return self._agent_after(name, {"args": args, "subsection": s})
