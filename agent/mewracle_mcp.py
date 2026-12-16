#!/usr/bin/env python
"""mewracle_mcp.py -- MEWracle's MCP server: how an agent drives MEWracle.

`gui/gui_agent.py` is the half inside the app. An MCP client starts this
over stdio:

    python agent/mewracle_mcp.py            # the user's open MEWracle window
    python agent/mewracle_mcp.py --hidden   # a MEWracle of its own, no window
    python agent/mewracle_mcp.py --link-file <path>   # one window: the one
                                  # started with `mewracle_gui.py --link-file`

The released app runs the same server from its own exe, with the same
options: `MEWracle.exe mcp [--hidden ...]` (`mewracle_gui._WORKERS`; its
hidden MEWracle is `MEWracle.exe agent:hidden`).

  * Window (the default): it attaches to the MEWracle the user has open
    (`agent_link.open_windows()`, the newest). The agent's changes happen in
    that window, where the user sees them and carries on from them. With
    `--link-file`, only the window started with that same `--link-file`
    (a program that starts MEWracle itself and must not take another
    window the user has open); the server waits up to 180 s for it.
  * Hidden: it starts its own MEWracle (`mewracle_hidden.py`) with no window
    on screen and its own user data, so several agents can each work in their
    own side by side. It closes when this server does.

The tools speak MEWracle's own vocabulary (`gui/gui_catalog.py`): the
names the activity feed reports a person's work in, so an agent can repeat
a reported step word for word:

    read_state         the view, status, warnings, outputs, settings, and
                       Print History's runs
    change_settings    settings by name ("gce.s1.stepover") or label
    run_command        every command the feed reports, by its name and
                       args: generate, press <label>, undo, redo, the loads
                       and saves, and the G-code window's edits
                       (`gui_agent_cmds`)
    capture_view       a picture of a view, from MEWracle's own renderer
    list_features      what MEWracle offers, searched as Ctrl+F searches
    highlight_control  point at a control (training mode, discovery)
    follow_activity    the activity feed: what a person does in the window,
                       as it happens (`gui/gui_feed.py`, events in
                       `engine/feed_log.py`)

and an eighth for an agent that changes MEWracle's own code:

    restart_mewracle   close MEWracle and start it again on the code now on
                       disk; the G-code window's design and the Physics
                       page's unsaved values carry over (`gui_agent`
                       `_agent_do_restart`). Hidden comes back hidden; a
                       window relaunches itself as it was started.

THE PROTOCOL. Plain stdlib: JSON-RPC 2.0, one message per line on
stdin/stdout. Nothing but protocol goes to stdout; the log goes to stderr.
It speaks both eras of MCP:

  * legacy (2024-11-05 to 2025-11-25): an `initialize` handshake picks the
    version for the process;
  * modern (2026-07-28): no handshake; each request names its version in
    `_meta`, `server/discover` says what this server supports, and every
    result carries `resultType` and the server's identity.

Every tool has a title and hints (read-only, destructive, idempotent; none
reaches outside this computer) and returns its JSON reply twice: as text,
and as `structuredContent` under an object `outputSchema`. A call that sends
a `progressToken` gets `notifications/progress` every few seconds, saying
what MEWracle is doing (its status line). `notifications/cancelled` stops a
call: a generate is cancelled as the app's own Cancel does it, any other
call stops waiting, and no response is sent."""

import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "engine"))
import agent_link  # noqa: E402

SERVER = {"name": "mewracle", "title": "MEWracle", "version": "0.2.0",
          "description": "Drive MEWracle, the melt-electrowriting design "
                         "app: its settings, commands, views and activity "
                         "feed.",
          "websiteUrl": "https://github.com/umpquajoseph/MEWracle"}
#: versions a request names in its own `_meta`, with no handshake
MODERN = ("2026-07-28",)
#: versions an `initialize` handshake opens, newest first
LEGACY = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
_META_VERSION = "io.modelcontextprotocol/protocolVersion"
_META_SERVER = "io.modelcontextprotocol/serverInfo"
#: MCP's UnsupportedProtocolVersionError
UNSUPPORTED_VERSION = -32022
#: the tool list never changes while this server runs: a client may keep it
TOOLS_TTL_MS = 24 * 3600 * 1000
#: seconds between two progress notifications of one call
PROGRESS_S = 3.0
#: the released exe (`MEWracle.exe mcp`), not a source checkout
_FROZEN = bool(getattr(sys, "frozen", False))
#: how a researcher opens a MEWracle window, in this build's own terms
_HOW_TO_OPEN = ("MEWracle.exe" if _FROZEN
                else "MEWracle.bat or python mewracle_gui.py")

INSTRUCTIONS = """\
MEWracle designs melt-electrowriting (MEW) scaffolds and their g-code.
Work the way an expert does in MEWracle's modern UI: the G-code window
(view "gcode") holds the design; its Parameters table holds each scaffold's
settings (gce.s<n>.<key>: width, height, diameter, layers, speed, stepover
= fiber spacing centre to centre, ...); Setup ("machine", "physics") holds
the printer and the process; Generate builds the g-code; Simulation
("view") plays the print back with the physics jet.

Settings are named by MEWracle's catalog. Use read_state with
`search` or `where` to find a setting and its unit, and give values in that
unit (lengths in mm, speeds in mm/min). A setting with a closed list shows
its `choices`. A cell of a measurement table (Calibrate) is named by its
column and row, "Measured CTS #2", and one of a row's numbered readings by
row and reading, "<column> #2.3"; list_features lists the columns. change_settings says what each
change did and which settings the app worked out from it. run_command
"generate" returns the output files and the app's own checks (print speed
against the critical translation speed, CTS). capture_view returns a picture
to look at, from any camera: it orbits, pans and zooms first (target a point
and give a small distance for a close-up), as a person looks before judging a
print. list_features finds any control by the words on screen.
follow_activity reports what a person does in the window, in the same names,
as it happens: call it again with `since` set to the `next` it returned.

A dialog (a question before Save, a name prompt, a message) stops the
command that opened it: that command replies at once with `waiting:
"dialog"` and what the dialog says, every reply shows it as `dialog` while
it is open, and run_command answer_dialog {button} answers it, replying
with what the stopped command then did (`finished`). In the person's own
window they may answer it first. run_command simulation plays the
Simulation (play, pause, jump to a time) and reports its readout;
capture_view shows the frame.

Calls run one at a time, in the order sent: a call sent while a generate
runs waits for it to finish."""

TOOLS = [
    {"name": "read_state",
     "description": "Read MEWracle's state: the view shown, the status line, "
                    "warnings on screen, the last outputs, how many "
                    "scaffolds, whether it is busy. Add `names`, `search` or "
                    "`where` to get settings with their name, label, unit, "
                    "where they sit, and value.",
     "inputSchema": {"type": "object", "properties": {
         "names": {"type": "array", "items": {"type": "string"},
                   "description": "Settings by name (gce.s1.stepover) or "
                                  "label (\"Fiber spacing, scaffold 1\")."},
         "search": {"type": "string",
                    "description": "Words that must all appear in a "
                                   "setting's name, label or place."},
         "where": {"type": "string",
                   "description": "A page or card, e.g. \"G-code window > "
                                  "Parameters\" or \"Setup\"."},
         "all": {"type": "boolean",
                 "description": "Every setting (about 500 with one "
                                "scaffold, more with each added one; a "
                                "long reply)."},
         "runs": {"type": "boolean",
                  "description": "Print History's runs, newest first, "
                                 "as its list shows them (id, when, made "
                                 "in, result, title): what reproduce_run "
                                 "names by id."}}}},
    {"name": "change_settings",
     "description": "Change one or more settings, in order, as a person "
                    "would: a G-code window scaffold setting is typed into "
                    "its Parameters cell and committed with Done; any other "
                    "goes through its own control. Values are in the "
                    "setting's own unit (see read_state). Replies with each "
                    "change (from, to), the followers MEWracle recomputed "
                    "from them, and any value it refused, with its reason.",
     "inputSchema": {"type": "object", "required": ["settings"],
                     "properties": {"settings": {
                         "type": "object",
                         "description": "{name or label: value}, e.g. "
                                        "{\"gce.s1.width\": 20}. A "
                                        "control that keeps no setting "
                                        "goes by the name its feed "
                                        "entry carries, \"label @ "
                                        "where\"; one of a row of like "
                                        "cells by \"label #n @ where\".",
                         "additionalProperties": True}}}},
    {"name": "run_command",
     "description": "Run a command, by the name and args MEWracle's "
                    "activity feed reports for it, so a reported step can "
                    "be repeated as it is. \"generate\" builds the design's "
                    "outputs and waits for them (the g-code, the deposited "
                    "fibers), returning the files with their sha256 and "
                    "MEWracle's checks. \"press\" presses a control by its "
                    "on-screen label (args: {label, where?}), including a "
                    "menu entry by its path, e.g. \"New scaffold > Beside "
                    "the last one\". \"undo\", \"redo\". The rest: "
                    "load_preset {name, kind}, switch_collector "
                    "{collector}, reproduce_run {run}, save_gcode {path}, "
                    "save_stl {path}, open_gcode {path}, save_preset {name, kind}, "
                    "select "
                    "{row}, compare {on}, each G-code window edit by "
                    "its operation (insert, delete, edit_line, rule, "
                    "offset, scale, speed, speed_scale, layer_shift, "
                    "repeat, strip_e...) with its scope or anchor, and "
                    "subsection {name, shape, center, size, ...}: a "
                    "region Save STL writes as its own STL. "
                    "answer_dialog {button, text?, checks?, path?} answers "
                    "the dialog read_state shows; simulation {time | "
                    "fraction, play, for_s, restart} plays the "
                    "Simulation. "
                    "list_features lists every command with its args.",
     "inputSchema": {"type": "object", "required": ["name"], "properties": {
         "name": {"type": "string",
                  "description": "The command, as the feed names it."},
         "args": {"type": "object",
                  "description": "The command's args, as the feed reports "
                                 "them; press: {\"label\": ..., "
                                 "\"where\": ...}",
                  "additionalProperties": True}}}},
    {"name": "capture_view",
     "description": "A picture of a view from MEWracle's own renderer (the "
                    "3-D picture, the simulation's frame, or the window). "
                    "`view` switches to that page first: gcode (the G-code "
                    "window), view (Simulation), machine, physics, history, "
                    "home... Every 3-D view's camera moves first, as a "
                    "person's would, and stays where it was put (a visible "
                    "window shows it move): reset, face, fit, camera, "
                    "target, distance, orbit, zoom, pan, applied in that "
                    "order. The reply's `camera` is where it ended, in the "
                    "names `camera` takes and the activity feed reports, so "
                    "one read back can be sent as it is; `looking_at` is "
                    "its centre as a point of the print. A close-up: "
                    "target the point, then a small distance. After "
                    "Generate, judge the result in the Simulation (view): "
                    "the G-code window draws its own preview drape.",
     "inputSchema": {"type": "object", "properties": {
         "view": {"type": "string"},
         "max_px": {"type": "integer",
                    "description": "Longest side in pixels (default "
                                   "1024); at most the view's own size "
                                   "on screen."},
         "window": {"type": "boolean",
                    "description": "The whole window, not just the 3-D "
                                   "picture."},
         "reset": {"type": "boolean",
                   "description": "The view's opening framing first (its "
                                  "Reset view)."},
         "face": {"type": "string",
                  "description": "Look from a view-cube face, edge or "
                                 "corner, as clicking it does: top, "
                                 "bottom, front, back, left, right, or two "
                                 "or three joined by '-' (top-front-right)."},
         "fit": {"type": "boolean",
                 "description": "The view's own Fit: the print framed, "
                                "the direction kept."},
         "camera": {"type": "object",
                    "description": "Where the camera is, absolutely: "
                                   "position, target, up ([x, y, z] mm), "
                                   "fov_deg, projection (orthographic | "
                                   "perspective), ortho_height (mm). Any "
                                   "subset.",
                    "additionalProperties": True},
         "target": {"type": "array", "items": {"type": "number"},
                    "description": "[x, y, z] mm, a point of the print "
                                   "as the G-code places it, in every "
                                   "view: look at it; the camera moves "
                                   "with it."},
         "distance": {"type": "number",
                      "description": "mm from the target: shows what a "
                                     "camera that far away sees (2 mm "
                                     "shows about 1 mm of print, top to "
                                     "bottom)."},
         "orbit": {"type": "array", "items": {"type": "number"},
                   "description": "[azimuth, elevation] degrees about the "
                                  "target, from where the camera is."},
         "zoom": {"type": "number",
                  "description": "Factor: 2 shows things twice as large."},
         "pan": {"type": "array", "items": {"type": "number"},
                 "description": "[right, up] mm, camera and target "
                                "together."}}}},
    {"name": "list_features",
     "description": "What MEWracle offers: every control and page the Ctrl+F "
                    "finder knows, with where it is and the setting it "
                    "holds, plus the commands and views. `search` ranks "
                    "them as Ctrl+F does, and lists in full only the "
                    "commands it matches (all_commands names the rest).",
     "inputSchema": {"type": "object", "properties": {
         "search": {"type": "string"},
         "where": {"type": "string"},
         "limit": {"type": "integer"}}}},
    {"name": "highlight_control",
     "description": "Point at a control for the user: open its page, scroll "
                    "it into view and mark it, as Ctrl+F does. By setting "
                    "name or on-screen label.",
     "inputSchema": {"type": "object", "properties": {
         "name": {"type": "string"},
         "where": {"type": "string"}}}},
    {"name": "restart_mewracle",
     "description": "Close MEWracle and start it again, so it runs its code "
                    "as it is now on disk (after MEWracle's code was "
                    "changed). The G-code window's design and the Physics "
                    "page's unsaved values come back; the last outputs and "
                    "the undo history do not (generate again). A hidden "
                    "MEWracle comes back hidden, with the same user data; "
                    "an open window closes and opens again. Refused while "
                    "a generate runs. This MCP server's own "
                    "code is not reloaded: the client restarts the server "
                    "for that.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "follow_activity",
     "description": "What a person does in MEWracle, as it happens: each "
                    "setting changed (from, to, by name and label, and the "
                    "settings the app worked out from it), each command run "
                    "with its result, view switches, camera moves, pictures "
                    "of the result, searches, warnings on screen, tooltips "
                    "opened. The first call starts the feed and its first "
                    "event (`start`) holds the whole state; the catalog of "
                    "setting names and the feature list it names as files "
                    "(read_state and list_features give the same). "
                    "Call again with `since` = the `next` it returned; it "
                    "waits up to `wait_s` for something new. A different "
                    "`session` means the feed started again. `stop` ends it; "
                    "it also ends after 5 minutes with no call.",
     "inputSchema": {"type": "object", "properties": {
         "since": {"type": "integer",
                   "description": "The last event seq seen (0: from the "
                                  "start)."},
         "session": {"type": "string",
                     "description": "The session `since` belongs to."},
         "wait_s": {"type": "number",
                    "description": "Seconds to wait for a new event "
                                   "(0 to 30, default 20)."},
         "limit": {"type": "integer",
                   "description": "Most events in one reply (default 500)."},
         "pictures": {"type": "boolean",
                      "description": "Stills and interface pictures "
                                     "(default true)."},
         "stop": {"type": "boolean"}}}},
]

#: tool -> (title, read only, destructive, idempotent, what its reply holds).
#: Nothing here reaches outside this computer (openWorldHint false). A
#: setting change replaces a value Undo brings back: not destructive. A
#: command may discard the page's work or overwrite a file: destructive.
_HINTS = {
    "read_state": ("Read MEWracle's state", True, False, True,
                   "The view, status line, warnings, outputs, scaffold "
                   "count, busy; and the settings or runs asked for."),
    "change_settings": ("Change settings", False, False, True,
                        "Each change (from, to), the settings MEWracle "
                        "worked out from them, and any value refused."),
    "run_command": ("Run a MEWracle command", False, True, False,
                    "What the command did: for generate, its outcome, "
                    "output files with sha256, and MEWracle's checks."),
    "capture_view": ("Capture a view", True, False, True,
                     "The picture's file, size and camera (the picture "
                     "itself comes as image content)."),
    "list_features": ("List MEWracle's features", True, False, True,
                      "Controls, pages, settings and commands, ranked as "
                      "Ctrl+F ranks them."),
    "highlight_control": ("Highlight a control", False, False, True,
                          "The control marked and the page it is on."),
    "restart_mewracle": ("Restart MEWracle", False, True, False,
                         "The process before and after, and the work "
                         "carried over."),
    "follow_activity": ("Follow what a person does", True, False, False,
                        "The feed's events after `since`, its `next`, and "
                        "its session."),
}
for _t in TOOLS:
    _title, _ro, _destroy, _same, _holds = _HINTS[_t["name"]]
    _t["title"] = _title
    _t["annotations"] = {"title": _title, "readOnlyHint": _ro,
                         "openWorldHint": False}
    if not _ro:
        _t["annotations"].update(destructiveHint=_destroy,
                                 idempotentHint=_same)
    _t["outputSchema"] = {"type": "object", "description": _holds}

#: tool -> (link action, how its arguments map)
_ACTIONS ={"read_state": "state", "change_settings": "set",
            "run_command": "command", "capture_view": "capture",
            "list_features": "features", "highlight_control": "highlight",
            "follow_activity": "feed"}
_TIMEOUTS = {"command": 1000.0, "capture": 120.0, "set": 120.0}


def log(*a):
    print("[mewracle-mcp]", *a, file=sys.stderr, flush=True)


class MEWracle:
    """The link to one MEWracle, made on first use (hidden: started now)."""

    def __init__(self, hidden, data=None, link_file=None):
        self.hidden = hidden
        self.data = data
        # window mode: the one window started with this link file (None:
        # the newest open window)
        self.window_file = (os.path.abspath(link_file)
                            if link_file and not hidden else None)
        self.proc = None
        self.link = None
        self.pid = None
        self.error = None
        self.ready = threading.Event()
        self.lock = threading.Lock()
        # the activity feed's own connection, so a follow that waits for an
        # event never holds up another call
        self.feed_link = None
        self.feed_lock = threading.Lock()
        # a third, for what must not wait behind a running call: progress
        # (what MEWracle is doing) and cancel
        self.aux_link = None
        self.aux_lock = threading.Lock()
        if hidden:
            self.folder = tempfile.mkdtemp(prefix="mewracle-agent-")
            self.link_file = os.path.join(self.folder, "link.json")
            self.data = data or os.path.join(self.folder, "data")
            threading.Thread(target=self._start_hidden, daemon=True).start()

    def _start_hidden(self):
        """Start the hidden MEWracle (again, on a restart: the same user
        data, so its prefs and the carried work are there)."""
        try:
            try:
                os.remove(self.link_file)
            except OSError:
                pass
            folder = self.folder
            args = ["--link-file", self.link_file, "--data", self.data,
                    "--parent-pid", str(os.getpid())]
            if getattr(sys, "frozen", False):
                # the released exe is its own hidden MEWracle
                cmd = [sys.executable, "agent:hidden"] + args
                cwd = os.path.dirname(sys.executable)
            else:
                cmd = [sys.executable, os.path.join(
                    ROOT, "agent", "mewracle_hidden.py")] + args
                cwd = ROOT
            kw = {}
            if sys.platform == "win32":
                si = subprocess.STARTUPINFO()
                si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                si.wShowWindow = 7                 # SW_SHOWMINNOACTIVE
                kw = {"startupinfo": si,
                      "creationflags": 0x08000000}  # CREATE_NO_WINDOW
            self.log_path = os.path.join(folder, "mewracle.log")
            self._close_log()
            self._log_fh = open(self.log_path, "a")
            self.proc = subprocess.Popen(
                cmd, cwd=cwd, stdin=subprocess.DEVNULL,
                stdout=self._log_fh, stderr=subprocess.STDOUT, **kw)
            log("hidden MEWracle starting, pid", self.proc.pid, "log",
                self.log_path)
            t0 = time.time()
            while time.time() - t0 < 180:
                if self.proc.poll() is not None:
                    raise RuntimeError("the hidden MEWracle exited (%s); see "
                                       "%s" % (self.proc.returncode,
                                               self.log_path))
                d = agent_link.read_link(self.link_file)
                if d:
                    self.link = agent_link.Link(d["port"], d["token"])
                    self.pid = d.get("pid")
                    log("hidden MEWracle ready after %.1f s" %
                        (time.time() - t0))
                    return
                time.sleep(0.2)
            raise RuntimeError("the hidden MEWracle did not start in 180 s")
        except Exception as exc:  # noqa: BLE001
            self.error = str(exc)
            log("hidden start failed:", exc)
        finally:
            self.ready.set()

    def connect(self):
        if self.link is not None:
            return self.link
        if self.hidden:
            if self.ready.is_set() and self.proc is not None and \
                    self.proc.poll() is not None:
                # it closed under the agent (a crash): a new one, so the
                # session goes on without the client restarting this server
                log("the hidden MEWracle had closed (%s): starting a new one"
                    % self.proc.returncode)
                self.error = None
                self.ready.clear()
                self._start_hidden()
            self.ready.wait(200)
            if self.link is None and self.proc is not None and \
                    self.proc.poll() is None:
                # still running, its link dropped (a call that timed out
                # while it was busy): a new connection, as a window gets
                d = agent_link.read_link(self.link_file)
                if d:
                    self.link = agent_link.Link(d["port"], d["token"])
            if self.link is None:
                raise agent_link.LinkError(self.error or
                                           "the hidden MEWracle is not up")
            return self.link
        if self.window_file:
            d = None
            t_end = time.time() + 180
            while time.time() < t_end:
                d = agent_link.read_link(self.window_file)
                if d and agent_link.pid_alive(d.get("pid")):
                    break
                d = None
                time.sleep(0.3)
            if d is None:
                raise agent_link.LinkError(
                    "No MEWracle window wrote %s in 180 s (start it with "
                    "%s --link-file <that path>)."
                    % (self.window_file, "MEWracle.exe" if _FROZEN
                       else "mewracle_gui.py"))
            self.link = agent_link.Link(d["port"], d["token"])
            self.pid = d.get("pid")
            log("attached to MEWracle pid", d.get("pid"), "by",
                self.window_file)
            return self.link
        wins = agent_link.open_windows()
        if not wins:
            raise agent_link.LinkError(
                "No MEWracle window is open for agents. Open MEWracle "
                "(%s), or start this server with --hidden to work in a "
                "MEWracle of its own." % _HOW_TO_OPEN)
        d = wins[0]
        self.link = agent_link.Link(d["port"], d["token"])
        self.pid = d.get("pid")
        log("attached to MEWracle pid", d.get("pid"))
        return self.link

    def restart(self):
        """Close the MEWracle this server drives and start it again, so it
        runs the code as it is now on disk; wait until it is up, with the
        carried work back in, and reply what changed."""
        with self.lock:
            t0 = time.time()
            link = self.connect()
            old = self.pid
            since = time.strftime("%Y-%m-%dT%H:%M:%S")   # link files' clock
            said = link.call("restart", {}, timeout=120.0)
            link.close()
            self.link = None
            if self.hidden:
                # it closes itself; this server starts the new one
                try:
                    self.proc.wait(60)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait(10)
                self.error = None
                self.ready.clear()
                self._start_hidden()
                if self.link is None:
                    raise agent_link.LinkError(
                        self.error or "the hidden MEWracle did not come back")
            else:
                # the window starts its successor itself, then closes
                t_end = time.time() + 60
                while agent_link.pid_alive(old) and time.time() < t_end:
                    time.sleep(0.2)
                if agent_link.pid_alive(old):
                    raise agent_link.LinkError(
                        "MEWracle (pid %s) did not close for the restart"
                        % old)
                t_end = time.time() + 180
                new = None
                while new is None and time.time() < t_end:
                    # the successor: a window that registered since (not
                    # another MEWracle the user already had open)
                    if self.window_file:
                        d = agent_link.read_link(self.window_file)
                        wins = [d] if (d and d.get("pid") != old and
                                       agent_link.pid_alive(d.get("pid"))) \
                            else []
                    else:
                        wins = [d for d in agent_link.open_windows()
                                if d.get("pid") != old
                                and d.get("started", "") >= since]
                    new = wins[0] if wins else None
                    if new is None:
                        time.sleep(0.3)
                if new is None:
                    raise agent_link.LinkError(
                        "MEWracle closed but did not open again within "
                        "180 s (started with: %s)"
                        % " ".join(said.get("relaunch") or []))
                self.link = agent_link.Link(new["port"], new["token"])
                self.pid = new.get("pid")
                log("restarted: attached to MEWracle pid", self.pid)
            # up: now wait until the carried work is back and settled
            t_end = time.time() + 150
            ping = {}
            while time.time() < t_end:
                ping = self.link.call("ping", {}, timeout=30.0)
                if not ping.get("restoring") and not ping.get("busy"):
                    break
                time.sleep(0.5)
            out = {"restarted": True, "mode": "hidden" if self.hidden
                   else "window", "pid_before": old, "pid_after": self.pid,
                   "seconds": round(time.time() - t0, 1),
                   "carried": said.get("carries")}
            if ping.get("restoring") or ping.get("busy"):
                out["warning"] = ("MEWracle is up, but the carried work was "
                                  "still going back in after 150 s; read "
                                  "the state before relying on it")
            return out

    def follow(self, params, ctx=None):
        """The `feed` action on its own connection (made on first use, and
        again when MEWracle restarted or closed)."""
        params = dict(params or {})
        params.setdefault("wait_s", 20)
        wait = min(max(float(params.get("wait_s") or 0), 0.0), 30.0)
        with self.feed_lock:
            for attempt in (0, 1):
                if self.feed_link is None:
                    with self.lock:
                        self.connect()
                        d = self._link_data()
                    self.feed_link = agent_link.Link(d["port"], d["token"])
                if ctx is not None:
                    ctx.link = self.feed_link
                try:
                    return self.feed_link.call("feed", params,
                                               timeout=wait + 30.0)
                except agent_link.LinkError:
                    try:
                        self.feed_link.close()
                    except Exception:  # noqa: BLE001
                        pass
                    self.feed_link = None
                    if attempt:
                        raise

    def _link_data(self):
        """Where the MEWracle this server drives listens: {port, token}."""
        if self.hidden:
            return agent_link.read_link(self.link_file)
        if self.window_file:
            d = agent_link.read_link(self.window_file)
            if d and d.get("pid") == self.pid:
                return d
            raise agent_link.LinkError("the MEWracle window closed")
        for d in agent_link.open_windows():
            if d.get("pid") == self.pid:
                return d
        raise agent_link.LinkError("the MEWracle window closed")

    def call(self, action, params, timeout, ctx=None):
        with self.lock:
            if ctx is not None and ctx.cancelled:
                raise _Cancelled()
            link = self.connect()
            if ctx is not None:
                ctx.link = link
            try:
                return link.call(action, params, timeout=timeout)
            except agent_link.LinkError as exc:
                # a window closed, or MEWracle did not answer in time: look
                # again on the next call, on a new connection
                link.close()
                self.link = None
                raise agent_link.LinkError(self._gone(exc))

    def _gone(self, exc):
        """What a failed link means to the agent: MEWracle closed (and what
        happens next), or the link's own error."""
        if self.hidden and self.proc is not None:
            # the dropped connection can come before the process it started
            # has exited (a launcher waits on the app it runs), so the app's
            # own pid is read too, and its launcher is given a moment
            gone = self.pid and not agent_link.pid_alive(self.pid)
            try:
                self.proc.wait(timeout=5 if gone else 0.5)
            except subprocess.TimeoutExpired:
                pass
            if gone or self.proc.poll() is not None:
                return ("The hidden MEWracle closed (exit code %s; its log: "
                        "%s). The next call starts a new one, without the "
                        "old one's work." % (self.proc.poll(),
                                             getattr(self, "log_path", "?")))
        if not self.hidden and self.pid and \
                not agent_link.pid_alive(self.pid):
            return ("The MEWracle window closed. Open it again (%s), then "
                    "repeat the call: this server attaches to it."
                    % ("%s --link-file \"%s\"" % (
                        "MEWracle.exe" if _FROZEN else "mewracle_gui.py",
                        self.window_file) if self.window_file
                       else _HOW_TO_OPEN))
        return str(exc)

    def _aux(self, action, params, timeout):
        """`action` on the third connection, never behind a running call.
        None when MEWracle is not reachable (still starting, closed)."""
        with self.aux_lock:
            for attempt in (0, 1):
                if self.aux_link is None:
                    if self.link is None:
                        return None          # not attached (yet)
                    try:
                        d = self._link_data()
                        self.aux_link = agent_link.Link(d["port"],
                                                        d["token"])
                    except (agent_link.LinkError, OSError, TypeError,
                            KeyError):
                        return None
                try:
                    return self.aux_link.call(action, params,
                                              timeout=timeout)
                except agent_link.ActionError:
                    return None
                except agent_link.LinkError:
                    self.aux_link.close()
                    self.aux_link = None
                    if attempt:
                        return None
        return None

    def doing(self, ctx):
        """A progress message: what MEWracle is doing, in its own words."""
        if self.hidden and not self.ready.is_set():
            return "Starting a hidden MEWracle"
        ping = self._aux("ping", {}, 10.0)
        if not ping:
            return "Waiting for MEWracle"
        status = str(ping.get("status") or "").strip()
        running = [r for r in ping.get("running") or ()]
        if running:
            r = running[0]
            head = "%s, %d s" % (r.get("what"), r.get("s") or 0)
            return "%s: %s" % (head, status) if status else head
        return status or "Working"

    def cancel(self, ctx):
        """Stop the call `ctx` stands for: the app ends its wait (and a
        generate's run). Its reply still comes, and is not sent on."""
        link = ctx.link
        rid = getattr(link, "inflight", None) if link is not None else None
        if rid is None:
            return
        self._aux("cancel", {"conn": link.name, "id": rid}, 10.0)

    def _close_log(self):
        fh, self._log_fh = getattr(self, "_log_fh", None), None
        if fh is not None:
            try:
                fh.close()
            except OSError:
                pass

    def close(self):
        if self.hidden and self.proc is not None and self.proc.poll() is None:
            # asked to quit, on a new connection if the last call dropped its
            # link: killed, it would leave its scratch folder behind
            try:
                link = self.link
                if link is None:
                    d = agent_link.read_link(self.link_file)
                    link = agent_link.Link(d["port"], d["token"])
                link.call("quit", {}, timeout=5)
            except Exception:  # noqa: BLE001
                pass
        if self.proc is not None:
            try:
                self.proc.wait(10)
            except Exception:  # noqa: BLE001
                self.proc.kill()
        self._close_log()
        if self.hidden and self.data == os.path.join(self.folder, "data") \
                and self.proc is not None and self.proc.poll() == 0:
            # this server's own folder (no --data): the hidden MEWracle's
            # copy of the user data, its log and its scratch outputs, none
            # of which anything reads again. Kept when it did not close
            # cleanly, for its log.
            shutil.rmtree(self.folder, ignore_errors=True)


def tool_result(tool, result):
    """MCP content for one action's result: JSON text, and for a capture
    the picture itself; the same reply as `structuredContent`."""
    content = []
    if tool == "capture_view" and isinstance(result, dict) and \
            result.get("file") and os.path.isfile(result["file"]):
        with open(result["file"], "rb") as fh:
            content.append({"type": "image", "mimeType": "image/png",
                            "data": base64.b64encode(fh.read()).decode()})
    content.append({"type": "text",
                    "text": json.dumps(result, indent=1, default=str)})
    out = {"content": content, "isError": False}
    if isinstance(result, dict):
        out["structuredContent"] = json.loads(json.dumps(result,
                                                         default=str))
    return out


#: the feed's start event's parts written to a file of their own, not into
#: the reply: together about 290 KB (the catalog of setting names and the
#: Ctrl+F feature list), far past what a client takes from one tool call
#: (Claude Code's default cap is 25,000 tokens). Each goes to the feed's own
#: folder; read_state and list_features give the same, by name or search.
_SPILLED = {"catalog": "read_state (names, search or where)",
            "features": "list_features (search)"}


def _spill_start(result):
    """A follow_activity reply with its `start` event's catalog and feature
    list moved into files in the feed's folder, the event naming them."""
    if not isinstance(result, dict):
        return result
    folder = result.get("folder")
    for ev in result.get("events") or ():
        if not isinstance(ev, dict) or ev.get("kind") != "start":
            continue
        where = ev.get("folder") or folder
        for key, also in _SPILLED.items():
            part = ev.get(key)
            if not isinstance(part, (dict, list)):
                continue
            path = None
            if where:
                path = os.path.join(where, "start_%s_%s.json"
                                    % (key, ev.get("session") or "feed"))
                try:
                    with open(path, "w", encoding="utf-8") as fh:
                        json.dump(part, fh, indent=1)
                except OSError:
                    path = None
            ev[key] = {"count": len(part), "file": path,
                       "also": "the same, asked for: %s" % also}
    return result


def tool_error(text):
    return {"content": [{"type": "text", "text": text}], "isError": True}


class _Call:
    """One tools/call in flight: its progress token, whether the client
    cancelled it, and the link connection it waits on."""

    def __init__(self, rid, token):
        self.rid, self.token = rid, token
        self.cancelled = False
        self.link = None
        self.done = threading.Event()


class _Cancelled(Exception):
    """The client cancelled the call before it reached MEWracle."""


def _missing(tool, args):
    """The required arguments a call left out (a tool error, so the model
    can correct the call), or None."""
    want = next((t["inputSchema"].get("required") or ()
                 for t in TOOLS if t["name"] == tool), ())
    gone = [k for k in want if k not in args]
    if gone:
        return "%s needs %s." % (tool, ", ".join(repr(k) for k in gone))
    return None


_JSON_TYPES = {"string": (str,), "integer": (int,), "number": (int, float),
               "boolean": (bool,), "array": (list,), "object": (dict,)}


def _checked(tool, args):
    """(args as the tool takes them, or None; the error, or None). An
    argument the tool has no such name for is refused with the names it
    has, as is a value of the wrong kind: a misspelt key ("query" for
    "search") was ignored, and the call did something else than asked. A
    number or a true/false sent as text is read as one."""
    schema = next((t["inputSchema"] for t in TOOLS if t["name"] == tool),
                  {})
    props = schema.get("properties") or {}
    odd = sorted(k for k in args if k not in props)
    if odd:
        return None, "%s takes %s; not %s." % (
            tool, ", ".join(sorted(props)) or "no arguments",
            ", ".join(repr(k) for k in odd))
    out = dict(args)
    for k, v in args.items():
        want = (props.get(k) or {}).get("type")
        kinds = _JSON_TYPES.get(want)
        if kinds is None or v is None:
            continue
        if isinstance(v, bool) and want in ("integer", "number"):
            ok = False
        else:
            ok = isinstance(v, kinds)
        if not ok and isinstance(v, str):
            t = v.strip()
            try:
                if want == "integer" and float(t) == int(float(t)):
                    out[k], ok = int(float(t)), True
                elif want == "number":
                    out[k], ok = float(t), True
            except ValueError:
                pass
            if want == "boolean" and t.lower() in ("true", "false"):
                out[k], ok = t.lower() == "true", True
        elif not ok and want == "integer" and isinstance(v, float) \
                and v == int(v):
            out[k], ok = int(v), True
        if not ok:
            return None, "%s's %r is %s %s, not %r." % (
                tool, k, "an" if want[0] in "aeiou" else "a", want, v)
    return out, None


def _discover(app):
    """server/discover: what this server speaks and offers."""
    return {"supportedVersions": list(MODERN + LEGACY),
            "capabilities": {"tools": {}},
            "instructions": INSTRUCTIONS,
            "ttlMs": TOOLS_TTL_MS, "cacheScope": "private"}


def handle(app, msg, ctx=None):
    """The result of one request (raises _RpcError). A request that names
    its protocol version in `_meta` is a modern one: served on its own,
    its result marked complete and signed with this server's identity."""
    method = msg.get("method")
    params = msg.get("params") or {}
    meta = params.get("_meta") or {}
    modern = _META_VERSION in meta
    if modern and meta[_META_VERSION] not in MODERN:
        raise _RpcError(UNSUPPORTED_VERSION, "Unsupported protocol version",
                        {"supported": list(MODERN + LEGACY),
                         "requested": meta[_META_VERSION]})
    result = _serve_method(app, method, params, modern, ctx)
    if modern or method == "server/discover":
        result = dict(result, resultType="complete")
        result.setdefault("_meta", {})[_META_SERVER] = SERVER
    return result


def _serve_method(app, method, params, modern, ctx):
    if method == "initialize":
        want = params.get("protocolVersion")
        return {"protocolVersion": want if want in LEGACY else LEGACY[0],
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER,
                "instructions": INSTRUCTIONS}
    if method == "server/discover":
        return _discover(app)
    if method == "ping":
        return {}
    if method == "tools/list":
        out = {"tools": TOOLS}
        if modern:
            out.update(ttlMs=TOOLS_TTL_MS, cacheScope="private")
        return out
    if method == "tools/call":
        tool = params.get("name")
        args = params.get("arguments") or {}
        action = _ACTIONS.get(tool)
        if action is None and tool != "restart_mewracle":
            # MEWracle's commands (generate, press, switch_collector...)
            # are run_command's names, not tools of their own
            raise _RpcError(-32602, "unknown tool %r. The tools are %s; a "
                            "MEWracle command such as generate or press is "
                            "run_command's name." % (tool, ", ".join(
                                t["name"] for t in TOOLS)))
        if not isinstance(args, dict):
            return tool_error("%s's arguments must be an object." % tool)
        missing = _missing(tool, args)
        if missing:
            return tool_error(missing)
        args, wrong = _checked(tool, args)
        if wrong:
            return tool_error(wrong)
        try:
            if action is None:
                result = app.restart()
            elif action == "feed":
                result = _spill_start(app.follow(args, ctx))
            else:
                result = app.call(action, args, _TIMEOUTS.get(action, 60.0),
                                  ctx)
        except (agent_link.ActionError, agent_link.LinkError) as exc:
            return tool_error(str(exc))
        except _Cancelled:
            return tool_error("cancelled")
        return tool_result(tool, result)
    raise _RpcError(-32601, "method not found: %s" % method)


class _RpcError(Exception):
    def __init__(self, code, message, data=None):
        super().__init__(message)
        self.code = code
        self.data = data


def _stdio():
    """(stdin, stdout) as binary streams. A windowed MEWracle.exe started
    by a client still holds the client's pipes, but Python may leave
    sys.stdin and sys.stdout None when it starts with no console."""
    def stream(std, fd, mode):
        if std is not None:
            return std.buffer
        try:
            return os.fdopen(fd, mode, buffering=0)
        except OSError:
            pass
        import ctypes
        import msvcrt
        k = ctypes.windll.kernel32
        k.GetStdHandle.restype = ctypes.c_void_p
        h = k.GetStdHandle(-10 if fd == 0 else -11)
        if not h or h == ctypes.c_void_p(-1).value:
            raise SystemExit("mewracle-mcp: no standard %s"
                             % ("input" if fd == 0 else "output"))
        return os.fdopen(msvcrt.open_osfhandle(
            h, os.O_RDONLY if fd == 0 else os.O_WRONLY), mode, buffering=0)
    return stream(sys.stdin, 0, "rb"), stream(sys.stdout, 1, "wb")


def _arg(argv, name):
    if name in argv:
        i = argv.index(name)
        if i + 1 < len(argv):
            return argv[i + 1]
        raise SystemExit("mewracle-mcp: %s needs a value" % name)
    return None


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    hidden = "--hidden" in argv
    data = _arg(argv, "--data")
    link_file = _arg(argv, "--link-file")
    inp, out = _stdio()
    # the protocol owns stdout: anything else printed goes to the log
    sys.stdout = sys.stderr if sys.stderr is not None else \
        open(os.devnull, "w")
    app = MEWracle(hidden, data, link_file)
    write_lock = threading.Lock()
    calls = {}                                  # request id -> _Call

    def send(obj):
        with write_lock:
            out.write((json.dumps(obj) + "\n").encode("utf-8"))
            out.flush()

    def progress(ctx):
        """notifications/progress every PROGRESS_S until the call ends;
        none after its response (the check is under the write lock)."""
        n = 0
        while not ctx.done.wait(PROGRESS_S):
            try:
                said = app.doing(ctx)
            except Exception as exc:  # noqa: BLE001
                said = "Working (%s)" % exc
            n += 1
            note = {"jsonrpc": "2.0", "method": "notifications/progress",
                    "params": {"progressToken": ctx.token, "progress": n,
                               "message": said}}
            with write_lock:
                if ctx.done.is_set():
                    return
                out.write((json.dumps(note) + "\n").encode("utf-8"))
                out.flush()

    def serve(msg):
        rid = msg.get("id")
        ctx = None
        if msg.get("method") == "tools/call" and rid is not None:
            token = ((msg.get("params") or {}).get("_meta") or {}).get(
                "progressToken")
            ctx = _Call(rid, token)
            calls[rid] = ctx
            if token is not None:
                threading.Thread(target=progress, args=(ctx,),
                                 daemon=True).start()
        reply = None
        try:
            result = handle(app, msg, ctx)
            reply = {"jsonrpc": "2.0", "id": rid, "result": result}
        except _RpcError as exc:
            err = {"code": exc.code, "message": str(exc)}
            if exc.data is not None:
                err["data"] = exc.data
            reply = {"jsonrpc": "2.0", "id": rid, "error": err}
        except Exception as exc:  # noqa: BLE001
            log("error:", repr(exc))
            reply = {"jsonrpc": "2.0", "id": rid,
                     "error": {"code": -32603, "message": str(exc)}}
        finally:
            if ctx is not None:
                ctx.done.set()
                calls.pop(rid, None)
        if rid is None or (ctx is not None and ctx.cancelled):
            return                  # a notification; or the client gave up
        send(reply)

    def cancelled(params):
        ctx = calls.get((params or {}).get("requestId"))
        if ctx is None:
            return                  # already answered, or never ours
        ctx.cancelled = True
        log("cancelled:", ctx.rid, (params or {}).get("reason") or "")
        threading.Thread(target=app.cancel, args=(ctx,), daemon=True).start()

    try:
        for raw in inp:
            # utf-8-sig: Windows PowerShell 5.1 (and a .NET client writing
            # with a BOM) puts a byte-order mark before the first line
            line = raw.decode("utf-8-sig").strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                send({"jsonrpc": "2.0", "id": None,
                      "error": {"code": -32700, "message": "parse error"}})
                continue
            if not isinstance(msg, dict) or "method" not in msg:
                continue                      # a response; we send none
            if msg["method"] == "notifications/cancelled":
                cancelled(msg.get("params"))
            elif msg["method"] == "tools/call":
                # long calls (generate) must not hold up the rest
                threading.Thread(target=serve, args=(msg,),
                                 daemon=True).start()
            else:
                serve(msg)
    finally:
        app.close()


if __name__ == "__main__":
    main()
