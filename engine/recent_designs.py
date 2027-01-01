#!/usr/bin/env python3
"""recent_designs.py -- Home's list of recent work and each saved design's
picture, on disk.

    <user data>/recent/recent.json           the list
    <user data>/recent/<id>.png              a g-code file's picture
    <user data>/recent/designs/<stamp>.png   a saved design's picture
    assets/home/*.png                        the shipped designs' pictures

A design's picture is keyed by `design_stamp` of its preset's data, so a changed
setting never shows an old picture and a renamed copy keeps its own. The stamp
and `design_picture.STYLE` are also stored inside the PNG.

An entry names a preset or a g-code path, never a copy of the work: a deleted
preset leaves the list, and a file that moved shows as missing. `merged` adds
presets older than the list by their file date. A removed entry stays off until
it is next opened or saved.

Headless: stdlib only. A file that cannot be read or written is ignored."""

import hashlib
import json
import os
import threading
import time

import design_picture

KEEP = 60           # entries remembered
_LOCK = threading.Lock()


def key_of(kind, ref):
    """One entry's identity: a preset's name or a file's path, ignoring case
    as both stores do on Windows."""
    ref = str(ref)
    if kind == "file":
        ref = os.path.normcase(os.path.abspath(ref))
    return "%s:%s" % (kind, ref.lower())


def design_stamp(data):
    """A saved design's settings as a file name, the same whatever the preset
    is called and whichever file it came from."""
    text = json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:24]


def save_stamped(image, path, stamp):
    """Write a design's picture (PIL) with its stamp and style in it."""
    from PIL import PngImagePlugin
    info = PngImagePlugin.PngInfo()
    info.add_text("design", stamp)
    info.add_text("style", str(design_picture.STYLE))
    image.save(path + ".tmp", "PNG", optimize=True, pnginfo=info)
    os.replace(path + ".tmp", path)


def read_stamp(path):
    """(stamp, style) of a design's picture; ("", 0) when it has none."""
    from PIL import Image
    try:
        with Image.open(path) as im:
            return str(im.info.get("design") or ""), \
                int(im.info.get("style") or 0)
    except (OSError, ValueError):
        return "", 0


def stamped_in(folder):
    """{stamp: path} of the designs' pictures in `folder`."""
    out = {}
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return out
    for fn in names:
        if fn.lower().endswith(".png"):
            p = os.path.join(folder, fn)
            stamp = read_stamp(p)[0]
            if stamp:
                out.setdefault(stamp, p)
    return out


class RecentDesigns:
    def __init__(self, user_data_dir):
        self.dir = os.path.join(user_data_dir, "recent")
        self.path = os.path.join(self.dir, "recent.json")
        self._data = None

    def _load(self):
        if self._data is None:
            data = None
            try:
                with open(self.path, encoding="utf-8") as fh:
                    data = json.load(fh)
            except (OSError, ValueError):
                pass
            if not isinstance(data, dict):
                data = {}
            self._data = {
                "v": 1,
                "items": [e for e in data.get("items") or []
                          if isinstance(e, dict) and e.get("kind")
                          and e.get("ref")],
                "removed": dict(data.get("removed") or {})}
        return self._data

    def _write(self):
        try:
            os.makedirs(self.dir, exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self._data, fh, indent=1)
            os.replace(tmp, self.path)
        except OSError:
            pass

    # -- the list ------------------------------------------------------- #
    def touch(self, kind, ref, when=None, **facts):
        """Move `ref` to the top of the list, with whatever `facts` the tile
        shows that cannot be read back from the work."""
        with _LOCK:
            d, k = self._load(), key_of(kind, ref)
            old = next((e for e in d["items"]
                        if key_of(e["kind"], e["ref"]) == k), {})
            e = dict(old, kind=kind, ref=ref, when=when or time.time())
            e.update(facts)
            d["items"] = [e] + [x for x in d["items"] if x is not old]
            for x in d["items"][KEEP:]:
                self._drop_picture(x["kind"], x["ref"])
            del d["items"][KEEP:]
            d["removed"].pop(k, None)
            self._write()

    def remove(self, kind, ref):
        with _LOCK:
            d, k = self._load(), key_of(kind, ref)
            d["items"] = [e for e in d["items"]
                          if key_of(e["kind"], e["ref"]) != k]
            d["removed"][k] = time.time()
            self._drop_picture(kind, ref)
            self._write()

    def rename(self, kind, old, new):
        """A renamed preset keeps its place and its picture."""
        with _LOCK:
            d, k = self._load(), key_of(kind, old)
            for e in d["items"]:
                if key_of(e["kind"], e["ref"]) == k:
                    e["ref"] = new
            try:
                os.replace(self.picture_path(kind, old),
                           self.picture_path(kind, new))
            except OSError:
                pass
            self._write()

    def merged(self, own):
        """The list, newest first. `own` is {preset name: file time} for the
        researcher's own designs, `None` for a time not known."""
        with _LOCK:
            d = self._load()
            out = [dict(e) for e in d["items"]]
            have = {key_of(e["kind"], e["ref"]) for e in out}
            gone = set(d["removed"])
        for name, when in own.items():
            k = key_of("design", name)
            if k not in have and k not in gone:
                out.append({"kind": "design", "ref": name,
                            "when": when or 0.0})
        out.sort(key=lambda e: -float(e.get("when") or 0.0))
        return out

    # -- the pictures ---------------------------------------------------- #
    def picture_path(self, kind, ref):
        h = hashlib.sha1(key_of(kind, ref).encode("utf-8")).hexdigest()[:20]
        return os.path.join(self.dir, h + ".png")

    def picture(self, kind, ref):
        p = self.picture_path(kind, ref)
        return p if os.path.isfile(p) else None

    def save_picture(self, kind, ref, image):
        """`image` (PIL). Called from the drawing thread."""
        try:
            os.makedirs(self.dir, exist_ok=True)
            p = self.picture_path(kind, ref)
            image.save(p + ".tmp", "PNG")
            os.replace(p + ".tmp", p)
            return p
        except OSError:
            return None

    # -- the saved designs' pictures, by stamp ---------------------------- #
    def design_picture_path(self, stamp):
        return os.path.join(self.dir, "designs", stamp + ".png")

    def design_picture(self, stamp):
        p = self.design_picture_path(stamp)
        return p if os.path.isfile(p) else None

    def save_design_picture(self, stamp, image, live=()):
        """Called from the drawing thread. Pictures of designs that are no
        longer saved (`live`: the stamps that are) go after a day."""
        p = self.design_picture_path(stamp)
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            save_stamped(image, p, stamp)
        except OSError:
            return None
        live, old = set(live) | {stamp}, time.time() - 86400
        for fn in os.listdir(os.path.dirname(p)):
            q = os.path.join(os.path.dirname(p), fn)
            try:
                if os.path.splitext(fn)[0] not in live \
                        and os.path.getmtime(q) < old:
                    os.remove(q)
            except OSError:
                pass
        return p

    def _drop_picture(self, kind, ref):
        try:
            os.remove(self.picture_path(kind, ref))
        except OSError:
            pass


def when_words(t, now=None):
    """How long ago, in words: "Today 14:05", "Yesterday 16:40",
    "Tuesday 09:12", "12 Nov 2026"."""
    if not t:
        return ""
    now = time.time() if now is None else now
    a, b = time.localtime(t), time.localtime(now)
    noon = lambda s: time.mktime((s.tm_year, s.tm_mon, s.tm_mday, 12, 0, 0,
                                  0, 0, -1))
    days = int(round((noon(b) - noon(a)) / 86400.0))
    clock = time.strftime("%H:%M", a)
    if days <= 0:
        return "Today " + clock
    if days == 1:
        return "Yesterday " + clock
    if days < 7:
        return time.strftime("%A ", a) + clock
    return "%d %s" % (a.tm_mday, time.strftime("%b %Y", a))
