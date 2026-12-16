#!/usr/bin/env python3
"""feed_log.py -- the activity feed's events: numbered, in memory, read by
the MCP as they happen.

MEWracle's activity feed (`gui/gui_feed.py`) watches what a person does in
an open window and hands each act to a `FeedLog`. A client follows it over
the MCP (`agent/mewracle_mcp.py`, tool `follow_activity`; link action
`feed`): it asks for the events after the last number it saw and gets them,
waiting a little when there are none yet.

AN EVENT is one JSON object: {"seq", "t", "kind", ...}. `seq` counts from 1
in one feed session, `t` is the wall clock (seconds since the epoch). A
command's id is its own `seq`: the `of` in a commit, result or still is the
`seq` of the command that caused it. The kinds, and what each carries
(absent keys were not known):

  start      the session: {"session", "app", "state": {name: value},
             "catalog": {name: {label, unit, where, help?, x?}},
             "features": [...], "context": {...}, "folder"}. Every later
             change is told against this state. `x.display` marks a setting
             that changes only what is shown (a preview's show/hide box, a
             colour, a picture's quality), never the files a run writes.
             `x.preference` marks one that is the app's preference or the
             person's acknowledgement (what Save stops to ask about): it
             changes neither the design nor any file.
  describe   labels named or renamed since: {"catalog": {name: meta}}.
  commit     settings changed at one moment the app settled them:
             {"cause", "of", "control", "dwell_ms", "new_design", "touched",
             "changes": [{"name", "label", "unit", "from", "to",
             "follows"}], "parts"}. `cause`: field (a field left, a list
             picked, a Parameters cell's Done), command (a press), stroke
             (a click or drag on a drawing surface: a Footprint outline's
             point dropped or moved; each is one stroke of one edit),
             generate, undo, redo, load (a preset, a collector switch,
             Reproduce, an opened file), change (the 1 s safety net; one
             soon after a stroke is a stroke). `touched`: the one
             setting the person changed; every other change in the commit
             names it in `follows` (the app worked it out from it). `of`:
             the command that caused it. `new_design` (cause load): the load
             replaced the design. A change with no "from" is a setting that
             appeared, with no "to" one that went (a scaffold added or
             removed). `parts`: G-code window edits the load took out or
             put in (see command).
  command    a command run, written when it finished: {"name", "args",
             "label", "outcome" (ok, failed, cancelled), "error", "began",
             "control", "dwell_ms", "saves_design", "parts"}. Names and args
             are the MCP's own (`run_command` takes them back). `control`:
             {"id", "label", "panel", "bbox"?}. `saves_design`: it saved the
             design as it stands (Save g-code as, Save STL as, a scaffold
             preset). A file save (`save_gcode`, `save_stl`) is written
             once its files are on disk; its args say where: `path`, the
             file or folder the person chose, and `files`, the names it
             wrote in that folder when not just the one. Stills of the
             view it was saved from follow it (reason result, `of` it).
             `parts`: the G-code window edits it made, changed,
             switched or removed, each {"id" (the edit for its whole life),
             "label", "from"?, "to"?} with a fingerprint before and after
             (absent while the edit is not in the g-code).
  result     what a command produced: {"of", "outputs": [{"path", "kind",
             "bytes", "sha256"}], "checks": [{"name", "label", "value",
             "unit", "status"}], "summary"}.
  view       what is shown changed: {"name", "label", "shows", "camera",
             "control", "dwell_ms"}.
  camera     a camera move ended: {"camera": {position, target, up,
             fov_deg, projection, ortho_height?, extra: {how, control?}},
             "view", "by" ("user", or "app" for a refit the app made)}.
  still      a picture of the result from MEWracle's own renderer:
             {"file", "reason" (result, view, stop, other), "of", "view",
             "camera", "caption"}.
  interface  the first click in a panel or list, the window pictured with
             the control outlined: {"panel", "label", "file", "control"}.
  input      a raw click where nothing has a name (a 3-D picture):
             {"action", "x", "y", "button", "window", "target"}.
  search     a Ctrl+F or find-bar search: {"query", "results", "chosen"}.
  notice     a warning or readout on screen at a decision: {"text",
             "level" (info, warning, error, readout), "source"}.
  revert     a field typed in and put back before it took effect:
             {"name", "label", "typed", "kept"}.
  entry      a value typed into a control that keeps no setting (the
             Fiber target's target, a Calibrate measurement), when the
             field is left: {"name", "label", "cell", "from", "to",
             "control", "dwell_ms", "display"}. `display`: the control
             changes only what is shown (a viewer's quality, a find box, a
             sort order). `name` is "label @ where" as the
             Ctrl+F finder names it, which change_settings takes back. In
             a row of like cells that share one label (a measured
             diameter per line) `cell` numbers the cell from 1, left to
             right, and the name says it: "Measured fiber Ø (µm) #2 @
             G-code window › Calibrate: Viscosity › Measurements".
  help       a tooltip, glossary entry or info popup opened: {"topic",
             "via" (tooltip, glossary, doc), "text"}.
  stop       the session ended: {"why"}.

Picture files live in the session's folder (`stills/`, `interface/`) until
the next session starts or MEWracle closes: a client copies what it keeps.
At most `MAX_EVENTS` events are held; a client that falls further behind is
told how many it missed (`dropped`)."""

import collections
import hashlib
import json
import os
import shutil
import threading
import time
import uuid

#: events held in memory; older ones are dropped (a reader is told)
MAX_EVENTS = 20000

STILL_REASONS = ("result", "view", "stop", "other")
#: output kind by file extension
_KINDS = {".gcode": "gcode", ".stl": "stl", ".depo": "depo", ".json": "json",
          ".png": "image", ".csv": "table"}


def _norm(value):
    """A value as JSON holds it (tuples become lists, numbers stay)."""
    try:
        return json.loads(json.dumps(value, default=str))
    except (TypeError, ValueError):
        return str(value)


def _slug(text, n=60):
    out = "".join(c if c.isalnum() else "-" for c in str(text)).strip("-")
    while "--" in out:
        out = out.replace("--", "-")
    return (out or "x")[:n]


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def diff_states(old, new):
    """[{"name", "from"?, "to"?}] for each setting that differs."""
    out = []
    for k, v in new.items():
        if k not in old:
            out.append({"name": k, "to": v})
        elif old[k] != v:
            out.append({"name": k, "from": old[k], "to": v})
    for k, v in old.items():
        if k not in new:
            out.append({"name": k, "from": v})
    return out


class FeedLog:
    """One feed session. Thread-safe: the feed writes from Tk's thread and
    from its background threads (hashing outputs, encoding pictures)."""

    def __init__(self, folder, *, state, catalog, features=(), context=None,
                 app=None):
        self.session = uuid.uuid4().hex[:12]
        self.folder = folder
        for sub in ("stills", "interface"):
            os.makedirs(os.path.join(folder, sub), exist_ok=True)
        self._lock = threading.Condition()
        self._events = collections.deque(maxlen=MAX_EVENTS)
        self._seq = 0
        self._state = {str(k): _norm(v) for k, v in state.items()}
        self._catalog = _norm(dict(catalog))
        self._panels = set()
        self._names = set()
        self.closed = False
        self._emit("start", {"session": self.session,
                             "app": app or {"name": "MEWracle"},
                             "state": dict(self._state),
                             "catalog": dict(self._catalog),
                             "features": _norm(list(features)),
                             "context": _norm(context or {}),
                             "folder": folder})

    # ------------------------------------------------------------ reading
    @property
    def last_seq(self):
        with self._lock:
            return self._seq

    @property
    def state(self):
        """A copy of the state as of the last commit."""
        with self._lock:
            return dict(self._state)

    def read(self, since=0, limit=500):
        """(events after `since`, how many after it were dropped)."""
        with self._lock:
            evs = [e for e in self._events if e["seq"] > since]
            first = self._events[0]["seq"] if self._events else self._seq + 1
            dropped = max(0, first - since - 1)
            return evs[:max(1, int(limit))], dropped

    def has_after(self, since):
        with self._lock:
            return self._seq > since

    # ------------------------------------------------------------ writing
    def _emit(self, kind, fields):
        with self._lock:
            self._seq += 1
            ev = {"seq": self._seq, "t": round(time.time(), 3), "kind": kind}
            ev.update({k: v for k, v in fields.items() if v is not None})
            self._events.append(ev)
            self._lock.notify_all()
            return self._seq

    def commit(self, state, *, cause="field", partial=False, of=None,
               control=None, dwell_ms=None, snapshot=False, touched=None,
               new_design=False, parts=None):
        """Settings at a commit point, against the last one: writes the
        changes (with their labels) and returns them. With `partial`,
        `state` holds only what changed. Nothing changed and no `parts`:
        writes nothing. `snapshot` is accepted and ignored (the start
        event holds the state; a client keeps its own)."""
        with self._lock:
            new = dict(self._state)
            if partial:
                new.update({str(k): _norm(v) for k, v in state.items()})
            else:
                new = {str(k): _norm(v) for k, v in state.items()}
            changes = diff_states(self._state, new)
            if not changes and not parts:
                return []
            if touched is not None and any(c["name"] == touched
                                           for c in changes):
                changes = [c for c in changes if c["name"] == touched] + [
                    dict(c, follows=touched) for c in changes
                    if c["name"] != touched]
            else:
                touched = None
            for c in changes:
                meta = self._catalog.get(c["name"]) or {}
                if meta.get("label"):
                    c["label"] = meta["label"]
                if meta.get("unit"):
                    c["unit"] = meta["unit"]
            self._state = new
            self._emit("commit", {
                "cause": cause, "of": of, "control": _norm(control),
                "dwell_ms": dwell_ms, "touched": touched,
                "new_design": True if new_design else None,
                "changes": changes, "parts": _norm(parts) if parts else None})
            return changes

    def describe(self, catalog):
        """Labels named or renamed since the start."""
        catalog = _norm(dict(catalog))
        with self._lock:
            self._catalog.update(catalog)
        return self._emit("describe", {"catalog": catalog})

    def command(self, name, *, args=None, label=None, outcome="ok",
                error=None, began=None, control=None, dwell_ms=None,
                saves_design=False, parts=None):
        return self._emit("command", {
            "name": name, "args": _norm(args) if args else None,
            "label": label, "outcome": outcome, "error": error,
            "began": round(began, 3) if began else None,
            "control": _norm(control), "dwell_ms": dwell_ms,
            "saves_design": True if saves_design else None,
            "parts": _norm(parts) if parts else None})

    def result(self, *, of=None, outputs=(), checks=None, summary=None,
               copy=False, snapshot=True):
        """Outputs are hashed here: call it off Tk's thread for big files.
        `copy` and `snapshot` are accepted and ignored."""
        outs = []
        for o in outputs or ():
            path = o.get("path") if isinstance(o, dict) else o
            if not path or not os.path.isfile(path):
                continue
            kind = (o.get("kind") if isinstance(o, dict) else None) or \
                _KINDS.get(os.path.splitext(path)[1].lower(), "file")
            try:
                outs.append({"path": os.path.abspath(path), "kind": kind,
                             "bytes": os.path.getsize(path),
                             "sha256": _sha256(path)})
            except OSError:
                continue
        return self._emit("result", {"of": of, "outputs": outs or None,
                                     "checks": _norm(checks) or None,
                                     "summary": summary})

    def view(self, name, *, label=None, shows=None, camera=None,
             control=None, dwell_ms=None):
        return self._emit("view", {"name": name, "label": label,
                                   "shows": _norm(shows), "camera": camera,
                                   "control": _norm(control),
                                   "dwell_ms": dwell_ms})

    def camera(self, camera, *, view=None, by=None):
        return self._emit("camera", {"camera": _norm(camera), "view": view,
                                     "by": by})

    # ------------------------------------------------------------ pictures
    def _reserve(self, sub, stem, ext):
        with self._lock:
            name = stem + ext
            n = 1
            while name in self._names or os.path.exists(
                    os.path.join(self.folder, sub, name)):
                n += 1
                name = "%s-%d%s" % (stem, n, ext)
            self._names.add(name)
            return os.path.join(self.folder, sub, name)

    def _place(self, image, sub, stem, move=False):
        """`image` (PNG bytes, or a path) as a file in `sub`; its path."""
        if isinstance(image, (bytes, bytearray)):
            path = self._reserve(sub, stem, ".png")
            with open(path, "wb") as fh:
                fh.write(image)
            return path
        image = os.path.abspath(str(image))
        if os.path.dirname(image) == os.path.join(self.folder, sub):
            return image                     # from still_path: in place
        path = self._reserve(sub, stem, os.path.splitext(image)[1] or ".png")
        (shutil.move if move else shutil.copyfile)(image, path)
        return path

    def _stamp(self):
        return time.strftime("%H%M%S") + "%03d" % (int(time.time() * 1000)
                                                   % 1000)

    def still(self, image, *, reason, of=None, view=None, camera=None,
              caption=None, move=False):
        if reason not in STILL_REASONS:
            reason = "other"
        path = self._place(image, "stills", "%s-%s" % (self._stamp(), reason),
                           move)
        return self._emit("still", {"file": path, "reason": reason, "of": of,
                                    "view": view, "camera": _norm(camera),
                                    "caption": caption})

    def still_path(self, reason="result", ext=".png"):
        """A fresh path in stills/ for a renderer to save into."""
        return self._reserve("stills", "%s-%s" % (self._stamp(), reason), ext)

    def has_interface(self, panel):
        with self._lock:
            return panel in self._panels

    def interface(self, panel, image, *, label=None, control=None,
                  move=False):
        with self._lock:
            if panel in self._panels:
                return None
            self._panels.add(panel)
        path = self._place(image, "interface", _slug(panel), move)
        return self._emit("interface", {"panel": panel, "label": label,
                                        "file": path,
                                        "control": _norm(control)})

    # ------------------------------------------------------------ extras
    def input(self, action, *, x=None, y=None, button=None, key=None,
              window=None, target=None):
        return self._emit("input", {"action": action, "x": x, "y": y,
                                    "button": button, "key": key,
                                    "window": window, "target": target})

    def search(self, query, *, results=None, chosen=None):
        return self._emit("search", {"query": query,
                                     "results": _norm(results),
                                     "chosen": chosen})

    def notice(self, text, *, level="warning", source=None, value=None,
               unit=None):
        return self._emit("notice", {"text": text, "level": level,
                                     "source": source, "value": _norm(value),
                                     "unit": unit})

    def revert(self, name, *, typed, kept, label=None):
        return self._emit("revert", {"name": name, "label": label,
                                     "typed": _norm(typed),
                                     "kept": _norm(kept)})

    def entry(self, name, *, label=None, cell=None, before=None,
              after=None, control=None, dwell_ms=None, display=False):
        return self._emit("entry", {
            "name": name, "label": label, "cell": cell,
            "from": _norm(before),
            "to": _norm(after), "control": _norm(control),
            "dwell_ms": dwell_ms, "display": True if display else None})

    def help(self, topic, *, via="tooltip", text=None):
        return self._emit("help", {"topic": topic, "via": via, "text": text})

    def stop(self, why="stopped"):
        if self.closed:
            return None
        self.closed = True
        return self._emit("stop", {"why": why})

    def remove_files(self):
        shutil.rmtree(self.folder, ignore_errors=True)
