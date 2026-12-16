#!/usr/bin/env python3
"""agent_link.py -- the line between MEWracle and its MCP server.

Agents drive MEWracle through an MCP server (`agent/mewracle_mcp.py`), a
separate process the agent's client starts. The server reaches a running
MEWracle over this link: one TCP connection on 127.0.0.1, one JSON object
per line each way.

    request   {"token": T, "id": N, "conn": C, "action": "state",
               "params": {...}}
    reply     {"id": N, "ok": true, "result": {...}}
              {"id": N, "ok": false, "error": "what went wrong"}

The app side is `gui/gui_agent.py` (`_AgentMixin`): it listens, checks the
token, and runs each action on Tk's thread. `conn` names the connection, so
a `cancel` sent on another one can name a call still running on this one.
A link file says where to
connect: {"pid", "port", "token", "mode", "started", "title"}.

  * A MEWracle the user opened (mode "window") writes its link file into
    `link_dir()`, a per-user folder that does not depend on which checkout
    or build is running, so a server started from anywhere finds it.
  * A hidden MEWracle (mode "hidden") is started by the server itself, with
    `--link-file` naming where to write; it never registers in `link_dir()`,
    so a window-mode server never attaches to another agent's hidden app.

Only processes of the same user can read the token. The socket binds the
loopback address only, so nothing off this computer can reach it.

No Tk, no VTK: the MCP server imports this and nothing else of the app."""

import json
import os
import secrets
import socket
import sys
import time

#: bytes one reply line may hold (a captured view comes back as a file path,
#: never inline, so this bounds the state and feature lists)
MAX_LINE = 64 * 1024 * 1024


def link_dir():
    """Where an open MEWracle says it accepts agents: a per-user folder,
    the same for every checkout and for the frozen build."""
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, "MEWracle", "agent")
    return os.path.join(os.path.expanduser("~"), ".mewracle", "agent")


def new_token():
    return secrets.token_hex(16)


def write_link(path, port, token, mode, title=""):
    """Write the link file atomically (a reader never sees half of it)."""
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    data = {"pid": os.getpid(), "port": int(port), "token": token,
            "mode": mode, "title": title,
            "started": time.strftime("%Y-%m-%dT%H:%M:%S")}
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    os.replace(tmp, path)
    return data


def read_link(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or "port" not in data:
        return None
    return data


def pid_alive(pid):
    """True while process `pid` runs (no signal sent on Windows)."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, pid)   # QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            if not k.GetExitCodeProcess(h, ctypes.byref(code)):
                return False
            return code.value == 259             # STILL_ACTIVE
        finally:
            k.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def open_windows():
    """Link files of MEWracle windows that are open now, newest first. A
    file whose process has gone is removed."""
    out = []
    folder = link_dir()
    try:
        names = os.listdir(folder)
    except OSError:
        return out
    for name in names:
        if not name.endswith(".json"):
            continue
        path = os.path.join(folder, name)
        data = read_link(path)
        if data is None:
            continue
        if not pid_alive(data.get("pid")):
            try:
                os.remove(path)
            except OSError:
                pass
            continue
        data["path"] = path
        out.append(data)
    out.sort(key=lambda d: d.get("started", ""), reverse=True)
    return out


class LinkError(RuntimeError):
    """The link failed (not MEWracle's answer to the action)."""


class Link:
    """The server's side: one connection to one MEWracle."""

    def __init__(self, port, token, host="127.0.0.1", timeout=10.0):
        self.token = token
        self._n = 0
        #: this connection's name, and the id of the call it waits on
        self.name = secrets.token_hex(4)
        self.inflight = None
        self._sock = socket.create_connection((host, int(port)),
                                              timeout=timeout)
        self._buf = b""

    def close(self):
        try:
            self._sock.close()
        except OSError:
            pass

    def call(self, action, params=None, timeout=120.0):
        """Run `action` in MEWracle; returns its result or raises
        ActionError (MEWracle refused) or LinkError (the link failed)."""
        self._n += 1
        msg = {"token": self.token, "id": self._n, "conn": self.name,
               "action": action, "params": params or {}}
        self.inflight = self._n
        try:
            self._sock.settimeout(timeout)
            self._sock.sendall((json.dumps(msg) + "\n").encode("utf-8"))
            while True:
                line = self._readline()
                reply = json.loads(line)
                if reply.get("id") == self._n:
                    break
        except socket.timeout:
            raise LinkError("MEWracle did not answer %r within %.0f s"
                            % (action, timeout))
        except (OSError, ValueError) as exc:
            raise LinkError("the link to MEWracle failed: %s" % exc)
        finally:
            self.inflight = None
        if not reply.get("ok"):
            raise ActionError(reply.get("error") or "failed")
        return reply.get("result")

    def _readline(self):
        while b"\n" not in self._buf:
            chunk = self._sock.recv(1 << 20)
            if not chunk:
                raise OSError("MEWracle closed the link")
            self._buf += chunk
            if len(self._buf) > MAX_LINE:
                raise OSError("reply too long")
        line, self._buf = self._buf.split(b"\n", 1)
        return line.decode("utf-8")


class ActionError(RuntimeError):
    """MEWracle ran the action and said no (a bad name, a refused value)."""
