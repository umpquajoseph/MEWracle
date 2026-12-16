#!/usr/bin/env python3
"""gui_feed_gcode.py -- MODERN-UI ONLY: the activity feed's view of
the G-code window (the second half of `gui_feed`).

The G-code window designs with tools that write the page's own scaffold
settings (gce.s<n>.*: New scaffold, Footprint, Layer angles, Wave, Array,
Parameters, Fiber target), and those are recorded as settings by
`gui_feed`. It edits the g-code with tools that make EDITS -- the
engine's chips (`mew_gcode`: an Insert, a line edit, a transform, a rule, a
stitched piece) -- and a subsection list. Those are recorded here as
COMMANDS, one per edit made, changed, switched on or off, or removed:

  * the name says what the edit is: insert, type, delete, speed, offset,
    scale, layer_shift, repeat, rule, stitch, subsection...;
  * the args say where and what: the lines or the layer (the engine's own
    line key and anchor, and its words for them), the value (the speed,
    the offset, the lines inserted);
  * the result is the edit as the window's Changes list describes it
    (`mew_gcode.chip_label`), and how many lines the g-code has after;
  * the control is the tool or menu entry that made it: the last one
    pressed (a ribbon tool, "Transform > Scale X/Y/Z"); typing is the
    G-code text's;
  * an edit open in its form applies live; it is recorded once, when the
    form closes with it kept (a cancelled edit leaves nothing);
  * Undo and Redo are commands of their own, their result the edits they
    took back or brought back;
  * Find (the words, the options, how many matches), Replace and Replace
    all (what, with what, how many), and Compare (on or off) are commands
    with their results.

The document as JSON (gce.document) and the subsections (gce.subsections)
are left out of the recorded settings (`gui_catalog` `CAT_BLOB_KEYS`):
these commands carry them.

The Parameters tables' cells hold their own variables and write the page's
setting on commit (`gui_gcode_params._gcp_commit`): that commit is a commit
point here, named by the setting's key and its row's label, with the key as
the one the user touched (every other setting the app recomputes from it
follows it).

Typing in the text becomes an edit when the window records it (before a
re-render, a tool, Compare, Save or Generate: `_gce_record_edits`), so its
command comes then; the feed never asks the window to record, since
that would change what it holds.

Like the rest of the feed, everything here only reads: the overrides
call the window's own method first and only look at what it did."""

import hashlib
import json
import os
import re
import time
import tkinter as tk

#: called as fn(editor, method name) after a find or replace in a
#: GcodeEditor's find bar
FIND_OBSERVERS = []

#: transform op -> command name (the rest are named by their op)
_OP_NAMES = {"speed_set": "speed", "speed_scale": "speed_scale"}
#: how much of an inserted or stitched text goes in a command's args
_ARG_LINES = 12


def _hook_find():
    """Wrap the find bar's actions on the class, before any editor is
    built (a button holds the bound method it was made with). The real
    method runs first; the observers only read the bar."""
    try:
        import gui_gcode_editor as ge
    except Exception:  # noqa: BLE001 -- a build without the G-code window
        return
    cls = getattr(ge, "GcodeEditor", None)
    if cls is None or getattr(cls, "_feed_hooked", False):
        return
    for name in ("find_step", "replace_one", "replace_all", "close_find"):
        real = getattr(cls, name, None)
        if real is None:
            continue

        def wrapper(self, *a, _real=real, _name=name, **kw):
            if _name == "close_find":
                for ob in list(FIND_OBSERVERS):     # before the bar clears
                    try:
                        ob(self, _name)
                    except Exception:  # noqa: BLE001
                        pass
                return _real(self, *a, **kw)
            out = _real(self, *a, **kw)
            for ob in list(FIND_OBSERVERS):
                try:
                    ob(self, _name)
                except Exception:  # noqa: BLE001
                    pass
            return out
        wrapper.__name__ = name
        wrapper.__doc__ = real.__doc__
        setattr(cls, name, wrapper)
    cls._feed_hooked = True


_hook_find()


def _fingerprint(entry):
    """An edit's fingerprint (`_feed_gce_doc` entry): equal exactly when the
    edit is the same; None while it is not in the g-code (not made, taken
    out, or switched off)."""
    if entry is None or entry["d"].get("on", True) is False:
        return None
    return hashlib.sha1(entry["j"].encode("utf-8")).hexdigest()[:12]


def _clip(lines):
    lines = [str(x) for x in (lines or ())]
    if len(lines) <= _ARG_LINES:
        return lines
    return lines[:_ARG_LINES] + ["… %d more" % (len(lines) - _ARG_LINES)]


def edit_name(d):
    """The command name for an edit (a chip's or piece's dict)."""
    kind = d.get("kind")
    if kind == "subsection":
        return "subsection"
    if kind == "piece" or "source" in d and "text" in d and "kind" not in d:
        return "stitch"
    if kind == "insert":
        return "type" if d.get("typed") else (
            "stitch" if d.get("what") in ("file", "snippet") else "insert")
    if kind == "line_edit":
        if d.get("op") == "delete":
            return "delete"
        return "type" if d.get("typed") else "edit_line"
    if kind == "transform":
        op = str(d.get("op") or "transform")
        return _OP_NAMES.get(op, op)
    return str(kind or "edit")


def edit_args(d):
    """Where an edit acts and with what value, from its own fields."""
    kind = d.get("kind")
    out = {"edit": edit_name(d)}
    if d.get("what"):
        out["made_as"] = d["what"]
    if kind == "insert":
        out["lines"] = _clip(d.get("lines"))
        out["anchor"] = d.get("anchor")
        if d.get("command"):
            out["form"] = d["command"]
    elif kind == "line_edit":
        out["line"] = d.get("key") or d.get("at")
        out["op"] = d.get("op")
        for k in ("set", "drop", "text", "unit"):
            if d.get(k):
                out[k] = d[k]
        if d.get("more"):
            out["more_lines"] = len(d["more"])
    elif kind == "transform":
        out["op"] = d.get("op")
        out["params"] = d.get("params")
        out["scope"] = d.get("scope")
    elif kind == "rule":
        for k in ("text", "where", "every", "first", "last", "n", "name"):
            if d.get(k) not in (None, ""):
                out[k] = d[k]
    elif kind == "subsection":
        out.update({k: v for k, v in d.items() if k not in ("kind",)})
    else:                                       # a stitched piece
        for k in ("source", "name", "offset", "rotation", "mirror", "scale",
                  "layers", "lift"):
            if d.get(k) not in (None, ""):
                out[k] = d[k]
        out["lines"] = d.get("lines_n")
    return out


class _FeedGcodeMixin:
    """The G-code window's edits, find bar, Compare and Parameters cells,
    for `_FeedMixin` (which sits before this in its bases)."""

    FEED_GCE_PANEL = "G-code window"

    # -- at Start --------------------------------------------------------- #
    def _feed_gce_install(self):
        if self._feed_find_event not in FIND_OBSERVERS:
            FIND_OBSERVERS.append(self._feed_find_event)

    def _feed_gce_reset(self):
        """The window's edits as they stand at Start: what later commands
        are told against. (A different document taking the page later is
        `_feed_gce_swap`.)"""
        self._feed_gce_doc_n = 0
        self._feed_gce_parked = {}
        self._feed_gce_load_mark = None
        self._feed_gce_new_doc(getattr(self, "_gce_model", None))
        self._feed_find_said = None

    def _feed_gce_redrawing(self):
        """The window's 3-D picture is being rebuilt: a build that draws is
        in flight (`_gce_pv_active`), or one is about to start. A kick that
        will not draw (the preview off, a text too large to draw unasked) is
        no picture to wait for."""
        if getattr(self, "_gce_pv_active", False):
            return True
        if getattr(self, "_gce_pv_after", None) is None:
            return False
        try:
            import gui_gcode_editor as ge
            if self.gce.line_count() > ge._PREVIEW_AUTO_MAX_LINES:
                return False
            if self._pv_preview_disabled():
                return False
        except Exception:  # noqa: BLE001
            pass
        return True

    # -- the document's edits, read --------------------------------------- #
    def _feed_gce_doc(self):
        """{id: {"j": its JSON, "d": its dict, "label": its words}} for the
        window's edits, stitched pieces and subsections."""
        m = getattr(self, "_gce_model", None)
        out = {}
        if m is not None:
            eng = None
            try:
                eng = self._gce_engine()
            except Exception:  # noqa: BLE001
                pass
            seen = getattr(self, "_feed_gce_seen", None) or {}
            for c in list(getattr(m, "changes", ()) or ()):
                try:
                    d = c.to_dict()
                except Exception:  # noqa: BLE001
                    continue
                cid = "c:" + str(d.get("id") or id(c))
                j = json.dumps(d, sort_keys=True, default=str)
                old = seen.get(cid)
                if old is not None and old["j"] == j:
                    out[cid] = old           # unchanged: its words as they were
                    continue
                label = d.get("label") or ""
                if eng is not None:
                    try:
                        label = eng.chip_label(m, c)
                    except Exception:  # noqa: BLE001
                        pass
                out[cid] = {"j": j, "d": d, "label": label or edit_name(d)}
            for p in list(getattr(m, "pieces", ()) or ()):
                try:
                    d = p.to_dict()
                except Exception:  # noqa: BLE001
                    continue
                text = d.pop("text", "") or ""
                d["lines_n"] = text.count("\n") + 1 if text else 0
                d["kind"] = "piece"
                d["text_hash"] = hash(text)
                j = json.dumps(d, sort_keys=True, default=str)
                out["p:" + str(d.get("id") or id(p))] = {
                    "j": j, "d": d, "label": "Stitched %s" % (
                        d.get("name") or d.get("source") or "g-code")}
        subs = []
        fn = getattr(self, "_subsections", None)
        if callable(fn):
            try:
                subs = fn() or []
            except Exception:  # noqa: BLE001
                subs = []
        for i, s in enumerate(subs):
            if not isinstance(s, dict):
                continue
            d = dict(s, kind="subsection")
            j = json.dumps(d, sort_keys=True, default=str)
            name = s.get("name") or "%s %s" % (
                str(s.get("shape") or "region").capitalize(), i + 1)
            out["s:" + str(s.get("id") or i)] = {
                "j": j, "d": d, "label": "Subsection %s" % name}
        return out

    def _feed_gce_lines(self):
        try:
            return self.gce.get_text().count("\n") + 1
        except Exception:  # noqa: BLE001
            return None

    def _feed_gce_diff(self, now):
        """[(verb, old, new, id)] from what was seen to `now`."""
        seen = getattr(self, "_feed_gce_seen", None) or {}
        out = []
        for cid, new in now.items():
            old = seen.get(cid)
            if old is None:
                out.append(("add", None, new, cid))
            elif old["j"] != new["j"]:
                a = {k: v for k, v in old["d"].items() if k != "on"}
                b = {k: v for k, v in new["d"].items() if k != "on"}
                if a == b:
                    out.append(("on" if new["d"].get("on") else "off",
                                old, new, cid))
                else:
                    out.append(("change", old, new, cid))
        for cid, old in seen.items():
            if cid not in now:
                out.append(("remove", old, None, cid))
        return out

    # -- edits as parts of the design (the sort's view) -------------------- #
    def _feed_gce_part(self, cid, old, new):
        """One edit as a part of the design (`FeedLog.command(parts=)`): its
        id for its whole life (the document it lives in, and its own id
        there), its fingerprint before and after (absent while it is not in
        the g-code: not yet made, taken out, switched off), its words."""
        p = {"id": "%d/%s" % (getattr(self, "_feed_gce_doc_n", 1), cid),
             "label": (new or old)["label"]}
        was, now = _fingerprint(old), _fingerprint(new)
        if was:
            p["from"] = was
        if now:
            p["to"] = now
        return p

    def _feed_gce_parts_on(self):
        """Edits sort with the design only on the Design's own document:
        Calibrate's print (on the page while `_cal_stash` holds the Design's)
        is no part of it."""
        return getattr(self, "_cal_stash", None) is None

    def _feed_gce_new_doc(self, m):
        """A document the page has not shown this feed session: a new number
        for its edits' ids, and its edits as they arrive."""
        self._feed_gce_doc_n = getattr(self, "_feed_gce_doc_n", 0) + 1
        self._feed_gce_model = m
        self._feed_gce_seen = {}
        self._feed_gce_seen = self._feed_gce_doc()

    def _feed_gce_swap(self, m):
        """A different document took the page. Returns the parts that left
        and came with it, when they belong to the design, else [].

        * Calibrate's print takes the page: the Design's document waits
          (`_cal_stash`), its edits untouched, and comes back as it was.
        * Anything else replaced the document (a preset that carries one,
          a collector switch, Reproduce, an opened file, Back to this
          design): its edits are gone, and the new one's edits came in."""
        old_m = getattr(self, "_feed_gce_model", None)
        old_seen = getattr(self, "_feed_gce_seen", None) or {}
        parked = self.__dict__.setdefault("_feed_gce_parked", {})
        back = parked.pop(id(m), None) if m is not None else None
        if back is not None and back[0] is m:
            # the Design's document back from Calibrate, as it was left
            self._feed_gce_model, self._feed_gce_seen, self._feed_gce_doc_n = back
            return []
        if not self._feed_gce_parts_on():
            if old_m is not None and not parked:
                parked[id(old_m)] = (old_m, old_seen,
                                     getattr(self, "_feed_gce_doc_n", 1))
            self._feed_gce_new_doc(m)
            return []
        gone = [self._feed_gce_part(cid, e, None) for cid, e in old_seen.items()]
        self._feed_gce_new_doc(m)
        came = [self._feed_gce_part(cid, None, e)
                for cid, e in self._feed_gce_seen.items()]
        return [p for p in gone + came if "from" in p or "to" in p]

    def _feed_gce_load_take(self):
        """The load that just ran (`_feed_load_seq` marks it), once: a
        document that changes within moments of it is its doing."""
        mark = getattr(self, "_feed_gce_load_mark", None)
        self._feed_gce_load_mark = None
        if getattr(self, "_feed_load", None) is not None:
            # polled inside the load itself: that load
            try:
                seq, nd = self._feed_load_seq(None)
                self._feed_gce_load_mark = None
                if seq is not None:
                    return {"seq": seq, "new_design": nd}
            except Exception:  # noqa: BLE001
                pass
        if mark is None or time.monotonic() - mark["t"] > 30.0:
            return None
        return mark

    # -- the poll: edits made since the last look ------------------------- #
    def _feed_gce_poll(self, cause=None, control=None):
        """Record the edits made since the last look, unless an edit's form
        is open (it applies live; its close is the edit). A different
        document on the page starts the count again."""
        feed = self._feed
        if feed is None:
            return
        m = getattr(self, "_gce_model", None)
        swapped = []
        if m is not getattr(self, "_feed_gce_model", None):
            swapped = self._feed_gce_swap(m)
            if cause not in ("undo", "redo"):
                if swapped:
                    # the parts a load (or an opened file) took out and put
                    # in: the load's, like the values it set
                    load = self._feed_gce_load_take()
                    try:
                        feed.commit({}, partial=True, cause="load",
                                   of=load["seq"] if load else None,
                                   new_design=bool(load and
                                                   load["new_design"]),
                                   parts=swapped)
                    except Exception:  # noqa: BLE001
                        pass
                return
        if cause is None and getattr(self, "_gce_fs", None) is not None:
            return
        now = self._feed_gce_doc()
        diff = self._feed_gce_diff(now)
        self._feed_gce_seen = now
        sort = self._feed_gce_parts_on()
        lines = self._feed_gce_lines()
        checks = [{"name": "lines", "label": "Lines in the g-code",
                   "value": lines, "status": "info"}] if lines else []
        if cause in ("undo", "redo"):
            # always a command: an Undo that took back design settings and
            # no edit is still the user's act. Its settings are the commit
            # it causes (`of`), and the result says both. An Undo that
            # brought back a whole other document carries its parts too.
            what = [{"change": verb, "edit": (new or old)["label"]}
                    for verb, old, new, _cid in diff]
            parts = swapped + ([self._feed_gce_part(cid, old, new)
                                for _v, old, new, cid in diff] if sort else [])
            seq = feed.command(cause, label="Undo" if cause == "undo"
                              else "Redo", args={"edits": what},
                              control=control,
                              parts=[p for p in parts
                                     if "from" in p or "to" in p] or None)
            changes = self._feed_commit(cause, control=control, of=seq) or []
            said = ["%s: %s" % (_VERB_SAID[w["change"]], w["edit"])
                    for w in what]
            if changes:
                names = [ch["name"] for ch in changes
                         if not ch.get("follows")]
                said.append("%d setting%s %s (%s)" % (
                    len(changes), "" if len(changes) == 1 else "s",
                    "taken back" if cause == "undo" else "brought back",
                    ", ".join(names[:6]) + (" …" if len(names) > 6 else "")))
            feed.result(of=seq, summary="; ".join(said) or "Nothing to %s"
                       % cause, checks=checks + [
                           {"name": "settings", "label": "Settings changed",
                            "value": len(changes), "status": "info"}])
            return seq
        if not diff:
            return
        _cause, act = self._feed_recent_act()
        if act is None:
            r = getattr(self, "_feed_recent", None)
            act = r[2] if r and time.monotonic() - r[0] <= 120 else None
        for verb, old, new, cid in diff:
            e = new or old
            d = e["d"]
            part = self._feed_gce_part(cid, old, new) if sort else None
            name = edit_name(d)
            ctl = act
            if name == "type":
                ctl = {"id": "%s › G-code text" % self.FEED_GCE_PANEL,
                       "label": "G-code text", "panel": self.FEED_GCE_PANEL}
            args = edit_args(d)
            if verb == "add":
                cmd, said = name, e["label"]
            elif verb == "remove":
                cmd, said = "delete_edit", "Removed: " + e["label"]
            elif verb in ("on", "off"):
                cmd = "switch_edit"
                args["on"] = verb == "on"
                said = "%s: %s" % ("Switched on" if verb == "on"
                                   else "Switched off", e["label"])
            else:
                cmd = "change_edit"
                args["was"] = old["label"]
                said = "%s (was %s)" % (new["label"], old["label"])
            seq = feed.command(cmd, args=args, control=ctl,
                              label="%s: %s" % (_LABELS.get(cmd, cmd),
                                                e["label"]),
                              parts=[part] if part and (
                                  "from" in part or "to" in part) else None)
            feed.result(of=seq, summary=said, checks=checks)

    # -- a loaded design taken under the window's edits --------------------- #
    def _feed_gce_design_load(self):
        """The design load whose new design the window is about to take
        (`_feed_load_seq` marks it), or None."""
        if getattr(self, "_feed_load", None) is not None:
            seq, nd = self._feed_load_seq(None)
            return {"seq": seq, "new_design": nd} if seq is not None and nd \
                else None
        load = getattr(self, "_feed_gce_last_load", None)
        if load is None or time.monotonic() - load["t"] > 60.0:
            return None
        return load

    def _feed_gce_load_parts(self, load):
        """What a loaded design did to the edits on the page (carried them,
        moved them, dropped them), written as that load's parts."""
        feed = self._feed
        if feed is None or getattr(self, "_gce_model", None) is not getattr(
                self, "_feed_gce_model", None):
            return                       # another document: the poll's swap
        now = self._feed_gce_doc()
        diff = self._feed_gce_diff(now)
        self._feed_gce_seen = now
        if not self._feed_gce_parts_on():
            return
        parts = [self._feed_gce_part(cid, old, new)
                 for _v, old, new, cid in diff]
        parts = [p for p in parts if "from" in p or "to" in p]
        if parts:
            feed.commit({}, partial=True, cause="load", of=load["seq"],
                       new_design=bool(load["new_design"]), parts=parts)

    def _gce_take_design(self, raw, sig):
        """A design preset's load regenerates the design, and the window
        takes it under the edits it holds: what that does to them (an edit
        dropped, moved) is the load's, as the values it set are. Its
        typed-edits question, when it asks one, is the load's too."""
        load = None
        if self._feed is not None and getattr(self, "_gce_doc", {}).get(
                "source") != getattr(self, "_GCE_FILE", object()):
            try:
                load = self._feed_gce_design_load()
            except Exception:  # noqa: BLE001
                load = None
        if load is None:
            return super()._gce_take_design(raw, sig)
        try:
            self._gce_record_edits()     # typing waiting is the user's,
            self._feed_gce_poll()         # and comes first
        except Exception:  # noqa: BLE001
            pass
        out = super()._gce_take_design(raw, sig)
        try:
            if getattr(self, "_gce_pending_design", None):
                self._feed_gce_pending_load = load
            else:
                self._feed_gce_last_load = None
            self._feed_gce_load_parts(load)
        except Exception:  # noqa: BLE001
            pass
        return out

    def _gce_take_pending_design(self):
        """Update, answering a load's typed-edits question: the edits it
        drops are the load's."""
        load = self.__dict__.pop("_feed_gce_pending_load", None) \
            if self._feed is not None else None
        if load is None:
            return super()._gce_take_pending_design()
        try:
            self._feed_gce_poll()
        except Exception:  # noqa: BLE001
            pass
        self._feed_gce_last_load = None
        out = super()._gce_take_pending_design()
        try:
            self._feed_gce_load_parts(load)
        except Exception:  # noqa: BLE001
            pass
        return out

    # -- Open a g-code file -------------------------------------------------- #
    def _gce_load_file(self, path):
        """File > Open: a file the user brings replaces the design on the
        page, like a design preset's load. One command, `open_gcode`; the
        edits it took out and the settings it set are its commits."""
        if self._feed is None:
            return super()._gce_load_file(path)
        try:
            self._feed_flush()
            self._feed_gce_poll()            # what came before it, first
        except Exception:  # noqa: BLE001
            pass
        m0 = getattr(self, "_gce_model", None)
        out = super()._gce_load_file(path)
        try:
            doc = getattr(self, "_gce_doc", None) or {}
            if getattr(self, "_gce_model", None) is not m0 \
                    and doc.get("source") == self._GCE_FILE \
                    and doc.get("path") == path:
                feed = self._feed
                control = {"id": "%s › Open" % self.FEED_GCE_PANEL,
                           "label": "Open", "panel": self.FEED_GCE_PANEL}
                self._feed_hook_t = time.monotonic()
                seq = feed.command("open_gcode", args={"path": path},
                                  control=control,
                                  label="Open g-code “%s”"
                                  % os.path.basename(path))
                self._feed_gce_load_mark = {"seq": seq, "new_design": True,
                                           "t": time.monotonic()}
                self._feed_gce_poll()
                if self._feed_gce_load_mark is not None:
                    # no edit came or went with it: the design it replaced
                    # still ends here
                    self._feed_gce_load_mark = None
                    feed.commit({}, partial=True, cause="load", of=seq,
                               new_design=True)
                self._feed_commit("load", fresh=True, control=control,
                                 of=seq, new_design=True)
                feed.result(of=seq, summary="Opened %s (%s lines)" % (
                    os.path.basename(path), self._feed_gce_lines() or "?"))
        except Exception:  # noqa: BLE001
            pass
        return out

    # -- Undo, Redo ----------------------------------------------------------- #
    def _feed_gce_undo_redo(self, which, run):
        if self._feed is None:
            return run()
        try:
            self._feed_gce_poll()                # what came before, first
        except Exception:  # noqa: BLE001
            pass
        out = run()
        try:
            control = {"id": "%s › %s" % (self.FEED_GCE_PANEL, which.title()),
                       "label": which.title(), "panel": self.FEED_GCE_PANEL}
            self._feed_recent = (time.monotonic(), "undo", control)
            self._feed_hook_t = time.monotonic()
            self._feed_gce_poll(cause=which, control=control)
        except Exception:  # noqa: BLE001
            pass
        return out

    def _gce_undo(self):
        return self._feed_gce_undo_redo("undo", super()._gce_undo)

    def _gce_redo(self):
        return self._feed_gce_undo_redo("redo", super()._gce_redo)

    # -- Compare ------------------------------------------------------------- #
    def _gce_toggle_whatchanged(self):
        out = super()._gce_toggle_whatchanged()
        feed = self._feed
        if feed is None:
            return out
        try:
            on = getattr(self, "_gce_wc", None) is not None
            m = getattr(self, "_gce_model", None)
            base = (getattr(m, "base_text", "") or "") if m is not None \
                else ""
            control = {"id": "%s › Ribbon › Inspect › Compare"
                       % self.FEED_GCE_PANEL, "label": "Compare",
                       "panel": "%s › Ribbon › Inspect" % self.FEED_GCE_PANEL}
            self._feed_hook_t = time.monotonic()
            seq = feed.command("compare", args={"on": on}, control=control,
                              label="Compare " + ("on" if on else "off"))
            n_edits = len(getattr(m, "changes", ()) or ()) if m else 0
            plain = base.count("\n") + 1 if base else 0
            this = self._feed_gce_lines() or 0
            feed.result(of=seq, summary=(
                "The design's plain g-code (%d lines) beside this text (%d "
                "lines, %d edits)" % (plain, this, n_edits)) if on
                else "The text again", checks=[
                {"name": "plain_lines", "label": "Plain g-code lines",
                 "value": plain, "status": "info"},
                {"name": "lines", "label": "This text's lines",
                 "value": this, "status": "info"},
                {"name": "edits", "label": "Edits", "value": n_edits,
                 "status": "info"}])
            view, label = self._cat_view()
            feed.view(view, label=label, shows={"compare": on},
                     control=control)
            self._feed_still_soon("view")
            # Compare records typing first: those edits, now
            self._feed_gce_poll()
        except Exception:  # noqa: BLE001
            pass
        return out

    # -- the find bar ---------------------------------------------------------- #
    def _feed_find_event(self, ed, name):
        feed = self._feed
        if feed is None or ed is not getattr(self, "gce", None):
            return
        q = ed.find_var.get()
        opts = {"match_case": bool(ed.find_case.get()),
                "whole_word": bool(ed.find_word.get()),
                "regex": bool(ed.find_regex.get())}
        n = len(getattr(ed, "_find_hits", ()) or ())
        msg = ed._find_msg.get()
        control = {"id": "%s › Find" % self.FEED_GCE_PANEL, "label": "Find",
                   "panel": "%s › Find" % self.FEED_GCE_PANEL}
        # the bar's button that ran this is said here, not as a bare press
        self._feed_hook_t = time.monotonic()
        if name in ("find_step", "close_find"):
            said = (q, tuple(opts.values()))
            if not q.strip() or said == self._feed_find_said:
                return
            self._feed_find_said = said
            feed.search(q, results=n, chosen=(msg or None)
                       if name == "find_step" else None)
            return
        args = dict(find=q, replace_with=ed.repl_var.get(), **opts)
        if name == "replace_all":
            m = re.match(r"Replaced (\d+)", msg or "")
            args["all"] = True
            seq = feed.command("replace_all", args=args, control=control,
                              label="Replace all %r with %r"
                              % (q, ed.repl_var.get()))
            feed.result(of=seq, summary=msg or "", checks=[
                {"name": "replaced", "label": "Replaced",
                 "value": int(m.group(1)) if m else 0, "status": "info"}])
        else:
            seq = feed.command("replace", args=args, control=control,
                              label="Replace %r with %r"
                              % (q, ed.repl_var.get()))
            feed.result(of=seq, summary="Replaced one; %s" % (
                msg or "no more matches"), checks=[
                {"name": "left", "label": "Matches left", "value": n,
                 "status": "info"}])

    # -- the Parameters tables -------------------------------------------- #
    def _gcp_commit(self, cell):
        feed = self._feed
        if feed is None:
            return super()._gcp_commit(cell)
        before = dict(getattr(self, "_feed_last_state", None) or {})
        out = super()._gcp_commit(cell)
        try:
            state = self._cat_state()
            changed = [k for k in state if state.get(k) != before.get(k)]
            key = self._feed_gcp_key(cell, changed)
            if key is None:
                return out
            meta = (getattr(self, "_cat_catalog", {}) or {}).get(key) or {}
            control = {"id": key, "label": meta.get("label") or key,
                       "panel": "%s › %s" % (
                           self.FEED_GCE_PANEL, "Layer parameters"
                           if cell["st"].get("mode") == "layer"
                           else "Parameters")}
            self._feed_recent = (time.monotonic(), "field", control)
            self._feed_commit("field", control=control, touched=key)
        except Exception:  # noqa: BLE001
            pass
        return out

    def _feed_gcp_key(self, cell, changed):
        """The setting a Parameters cell writes: gce.s<column>.<its row's
        variable>, or the scaffold's layer overrides in the Layer table."""
        st = cell.get("st") or {}
        k = str(cell.get("key") or "")
        try:
            import gui_gcode_params as gp
            k = getattr(gp, "_TUBE_VAR", {}).get(k, k) \
                if self._gcp_tube() else k
        except Exception:  # noqa: BLE001
            pass
        if st.get("mode") == "layer":
            s = int(st.get("s") or 0) + 1
            want = ["gce.s%d.layer_overrides" % s,
                    "gce.s%d.m_layer_overrides" % s]
        else:
            want = ["gce.s%d.%s" % (int(cell.get("c") or 0) + 1, k)]
        for w in want:
            if w in changed:
                return w
        return want[0] if want[0] in getattr(self, "_cat_pmap", {}) else (
            changed[0] if len(changed) == 1 else None)


_VERB_SAID = {"add": "brought back", "remove": "took back",
              "change": "changed back", "on": "switched on",
              "off": "switched off"}
_LABELS = {"delete_edit": "Delete edit", "switch_edit": "Switch edit",
           "change_edit": "Change edit", "type": "Typed",
           "insert": "Insert", "delete": "Delete", "speed": "Speed",
           "stitch": "Stitch", "subsection": "Subsection",
           "edit_line": "Edit line", "rule": "Rule"}
