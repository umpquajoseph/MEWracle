#!/usr/bin/env python3
"""test_mcp -- MEWracle's MCP server (`agent/mewracle_mcp.py`), driven over
stdio as an MCP client drives it.

Self-running, no pytest: prints OK/FAIL per check, exits non-zero on any FAIL.

  1. THE PROTOCOL, with no MEWracle behind it: a legacy `initialize`, a
     modern `server/discover`, a version the server does not speak, every
     tool's title, hints and output schema, and the kinds of error (a
     missing argument, an argument the tool does not take, or one of the
     wrong type is the tool's error; an unknown tool the protocol's).
  2. ONE HIDDEN SESSION, end to end (about 3 min): progress while the hidden
     MEWracle starts, settings changed, a closed list's choices and a value
     outside them refused, a subsection added, generate, Save STL writing
     the subsection's own STL, a tool that only opens a menu refused with
     its entries, a menu entry pressed by its path, the classic layout's
     switch refused, Paste g-code's lines given as the press's text, a
     Calibrate measurement table's cell typed into by column and row, and
     a long generate cancelled (no response to it, and MEWracle idle
     again). Skipped without Tk.
"""

import os as _os, sys as _sys
# The suites live in tests/; the program they test is one folder up.
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER = os.path.join(ROOT, "agent", "mewracle_mcp.py")
FAILS = []


def check(ok, what):
    print(("OK   " if ok else "FAIL ") + what, flush=True)
    if not ok:
        FAILS.append(what)


class Client:
    """The server as a child process, one JSON message per line."""

    def __init__(self, *args):
        self.log = tempfile.TemporaryFile()
        self.p = subprocess.Popen([sys.executable, SERVER, *args],
                                  stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=self.log,
                                  cwd=ROOT)
        self.q = queue.Queue()
        self.n = 0
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.p.stdout:
            self.q.put(json.loads(line))
        self.q.put(None)

    def send(self, msg):
        self.p.stdin.write((json.dumps(dict(msg, jsonrpc="2.0")) + "\n")
                           .encode())
        self.p.stdin.flush()

    def request(self, method, params=None, timeout=60, rid=None):
        """(the response, the notifications that came before it)."""
        self.n += 1
        rid = self.n if rid is None else rid
        self.send({"id": rid, "method": method, "params": params or {}})
        return self.until(lambda m: m.get("id") == rid, timeout)

    def until(self, done, timeout):
        notes, t_end = [], time.time() + timeout
        while time.time() < t_end:
            try:
                m = self.q.get(timeout=max(0.1, t_end - time.time()))
            except queue.Empty:
                break
            if m is None:
                break
            if done(m):
                return m, notes
            notes.append(m)
        return None, notes

    def call(self, tool, args, timeout=300, token=None):
        params = {"name": tool, "arguments": args}
        if token:
            params["_meta"] = {"progressToken": token}
        return self.request("tools/call", params, timeout)

    def close(self):
        try:
            self.p.stdin.close()
            self.p.wait(30)
        except Exception:  # noqa: BLE001
            self.p.kill()


def reply(resp):
    """A tool result's structured reply ({} when it failed)."""
    r = (resp or {}).get("result") or {}
    return r.get("structuredContent") or {}


def test_protocol():
    c = Client("--link-file", os.path.join(tempfile.gettempdir(),
                                           "mewracle-test-no-window.json"))
    try:
        modern = {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
                  "io.modelcontextprotocol/clientCapabilities": {}}
        r, _ = c.request("server/discover", {"_meta": modern})
        res = (r or {}).get("result") or {}
        check("2026-07-28" in res.get("supportedVersions", ()) and
              "2025-11-25" in res.get("supportedVersions", ()) and
              res.get("resultType") == "complete",
              "server/discover names both eras' versions, result complete")
        r, _ = c.request("tools/list", {"_meta": dict(
            modern, **{"io.modelcontextprotocol/protocolVersion":
                       "1900-01-01"})})
        err = (r or {}).get("error") or {}
        check(err.get("code") == -32022 and "supported" in err.get("data", {}),
              "an unknown version is UnsupportedProtocolVersionError")
        r, _ = c.request("initialize", {"protocolVersion": "2025-06-18",
                                        "capabilities": {},
                                        "clientInfo": {"name": "t",
                                                       "version": "0"}})
        check(((r or {}).get("result") or {}).get("protocolVersion")
              == "2025-06-18", "initialize keeps a legacy version it speaks")
        c.send({"method": "notifications/initialized"})
        r, _ = c.request("tools/list")
        tools = ((r or {}).get("result") or {}).get("tools") or []
        check(len(tools) == 8 and all(
            t.get("title") and "readOnlyHint" in t.get("annotations", {})
            and t.get("annotations", {}).get("openWorldHint") is False
            and t.get("outputSchema", {}).get("type") == "object"
            for t in tools), "8 tools, each with a title, hints and an "
                             "object output schema")
        r, _ = c.call("change_settings", {}, timeout=30)
        res = (r or {}).get("result") or {}
        check(res.get("isError") is True,
              "a missing argument is the tool's error, not the protocol's")
        r, _ = c.call("list_features", {"query": "speed"}, timeout=30)
        res = (r or {}).get("result") or {}
        check(res.get("isError") is True and "query" in json.dumps(res),
              "an argument the tool does not take is refused, named")
        r, _ = c.call("capture_view", {"max_px": "huge"}, timeout=30)
        res = (r or {}).get("result") or {}
        check(res.get("isError") is True and "max_px" in json.dumps(res),
              "an argument of the wrong type is refused, named")
        r, _ = c.call("no_such_tool", {}, timeout=30)
        check(((r or {}).get("error") or {}).get("code") == -32602,
              "an unknown tool is the protocol's error")
    finally:
        c.close()


def test_hidden_session():
    try:
        import tkinter  # noqa: F401  (the hidden MEWracle is a Tk app)
    except ImportError:
        print("SKIP the hidden session: no tkinter")
        return
    out_dir = tempfile.mkdtemp(prefix="mewracle-test-mcp-")
    c = Client("--hidden")
    try:
        r, notes = c.call("change_settings", {"settings": {
            "gce.s1.width": 6, "gce.s1.height": 6, "gce.s1.layers": 4}},
            token="start")
        changed = {x["name"] for x in reply(r).get("changed", ())}
        check({"gce.s1.width", "gce.s1.height", "gce.s1.layers"} <= changed,
              "settings changed in a hidden MEWracle")
        check(any(n.get("method") == "notifications/progress" and
                  n["params"].get("progressToken") == "start"
                  for n in notes), "progress while the hidden MEWracle starts")
        r, _ = c.call("read_state", {"names": ["gce.s1.shape"]})
        rows = reply(r).get("settings") or []
        choices = (rows[0] if rows else {}).get("choices") or ()
        check("circle" in choices, "a closed list's setting lists its "
                                   "choices")
        r, _ = c.call("change_settings", {"settings": {
            "gce.s1.shape": "triangle"}})
        check(bool(reply(r).get("errors")),
              "a value outside a closed list is refused")
        r, _ = c.call("run_command", {"name": "subsection", "args": {
            "name": "Corner", "shape": "box"}})
        s = reply(r).get("subsection") or {}
        check(s.get("name") == "Corner" and len(s.get("size") or ()) == 3,
              "a subsection added, its size the tool's default")
        r, _ = c.call("run_command", {"name": "subsection", "args": {
            "name": "corner"}})
        check(((r or {}).get("result") or {}).get("isError") is True,
              "a second subsection of the same name is refused")
        r, _ = c.call("run_command", {"name": "generate"}, timeout=600)
        g = reply(r)
        check(g.get("outcome") == "ok" and any(
            o.get("kind") == "gcode" for o in g.get("outputs", ())),
            "generate wrote the g-code")
        r, _ = c.call("run_command", {"name": "save_stl", "args": {
            "path": os.path.join(out_dir, "scaffold.stl")}}, timeout=600)
        files = [os.path.basename(f["file"])
                 for f in reply(r).get("files", ())]
        check(files == ["Corner.stl"] and
              os.path.getsize(os.path.join(out_dir, "Corner.stl")) > 0,
              "Save STL replied once the subsection's own STL was written")
        r, _ = c.call("run_command", {"name": "press", "args": {
            "label": "New scaffold"}})
        text = json.dumps((r or {}).get("result") or {})
        check("Beside the last one" in text and "On top of the last one"
              in text, "a tool that only opens a menu is refused, its "
                       "entries listed")
        r, _ = c.call("run_command", {"name": "press", "args": {
            "label": "New scaffold > Beside the last one"}})
        check("gce.count" in {x["name"] for x in reply(r).get("changed", ())},
              "a menu entry pressed by its path added a scaffold")
        r, _ = c.call("run_command", {"name": "press", "args": {
            "label": "Legacy UI"}})
        check(((r or {}).get("result") or {}).get("isError") is True,
              "the classic layout's switch is refused")
        c.call("run_command", {"name": "select", "args": {"row": "Layer 2"}})
        r, _ = c.call("run_command", {"name": "press", "args": {
            "label": "Stitch file > Paste g-code\u2026",
            "text": "G1 X1.25 Y1.25"}})
        g = reply(r)
        check(g.get("gcode_text") and not g.get("unused"),
              "Paste g-code took the press's text as its lines")
        # a generate long enough to cancel: at its first progress report
        c.call("change_settings", {"settings": {
            "gce.s1.width": 20, "gce.s1.height": 20, "gce.s1.layers": 100}})
        c.n += 1
        rid = c.n
        c.send({"id": rid, "method": "tools/call", "params": {
            "name": "run_command", "arguments": {"name": "generate"},
            "_meta": {"progressToken": "long"}}})
        first, _ = c.until(lambda m: m.get("method") ==
                           "notifications/progress", 60)
        c.send({"method": "notifications/cancelled",
                "params": {"requestId": rid, "reason": "test"}})
        answered, _ = c.until(lambda m: m.get("id") == rid, 20)
        check(first is not None and answered is None,
              "a cancelled call gets no response")
        idle = False
        t_end = time.time() + 90
        while time.time() < t_end and not idle:
            r, _ = c.call("read_state", {}, timeout=60)
            idle = reply(r).get("busy") is False
            if not idle:
                time.sleep(2)
        check(idle, "the cancelled generate stopped")
        # Calibrate: a measurement table's cell, by its column and row
        c.call("capture_view", {"view": "calibration", "max_px": 200})
        c.call("change_settings", {"settings": {
            "sw.cal_tab": "activation_energy"}})
        r, _ = c.call("list_features", {"where": "Activation energy",
                                        "limit": 400})
        cols = [f["label"] for f in reply(r).get("features", ())
                if f.get("kind") == "table column"
                and f["label"].endswith(" #row")]
        cell = cols[0].replace(" #row", " #2") if cols else "?"
        r, _ = c.call("change_settings", {"settings": {cell: "150"}})
        typed = reply(r).get("controls") or [{}]
        check(typed[0].get("now") == "150",
              "a measurement table's second row typed into by column")
    finally:
        c.close()
        shutil.rmtree(out_dir, ignore_errors=True)


def main():
    test_protocol()
    test_hidden_session()
    print("PASS" if not FAILS else "FAIL: %d" % len(FAILS))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
