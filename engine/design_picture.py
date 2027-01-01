#!/usr/bin/env python3
"""design_picture.py -- a small picture of a design, drawn from its fiber paths.

    im = render(paths, diameter, (w, h), ink="#2f6fd6")      -> PIL RGBA

`paths` is what the live preview draws (a list of (N, 3) arrays in mm) and
`box` its `frame_bbox`, which leaves out the lead-in and the exit move. The
ground is transparent, so one picture serves both themes. Fibers are drawn back
to front at their true width, but never thinner than MIN_W.

Headless: numpy and PIL only, so it can run on a thread."""

import math

import numpy as np

#: raise by one when the drawing changes. Saved designs are redrawn when next
#: opened or saved
STYLE = 1
#: drawn at this many times the size, then scaled down
SS = 3
#: the thinnest a fiber is drawn, in pixels of the finished picture
MIN_W = 0.9
#: segments drawn at most; past it the paths are thinned to the pixel grid
MAX_SEGMENTS = 60000


def _rgb(h):
    return np.array([int(h[i:i + 2], 16) for i in (1, 3, 5)], float)


def _view(azimuth, elevation):
    """Rows: screen right, screen up, towards the eye (degrees)."""
    a, e = math.radians(azimuth), math.radians(elevation)
    right = (math.cos(a), math.sin(a), 0.0)
    up = (-math.sin(a) * math.sin(e), math.cos(a) * math.sin(e), math.cos(e))
    eye = (math.sin(a) * math.cos(e), -math.cos(a) * math.cos(e), math.sin(e))
    return np.array((right, up, eye))


def _thin(p, step):
    """Drop points that move less than `step` px from the last one kept."""
    if len(p) < 3:
        return p
    d = np.hypot(*np.diff(p[:, :2], axis=0).T)
    cell = np.floor(np.concatenate(([0.0], np.cumsum(d))) / step)
    keep = np.concatenate(([True], np.diff(cell) > 0))
    keep[-1] = True
    return p[keep]


def _body(paths, axes):
    """(lo, hi) of the print along `axes`, without the single strands that lead
    to and from it: the slices that more than three strands (and a twentieth of
    the busiest slice) cross, plus PAD slices for a triangle's tip. None when
    no slice has that many."""
    PAD = 2.5
    a = np.concatenate([p[:-1] for p in paths])
    b = np.concatenate([p[1:] for p in paths])
    mid, d = (a + b) / 2.0, np.linalg.norm(b - a, axis=1)
    lo, hi = np.full(3, -np.inf), np.full(3, np.inf)
    for k in axes:
        x0, x1 = float(mid[:, k].min()), float(mid[:, k].max())
        if x1 - x0 < 1e-6:
            continue
        n = 60
        size = (x1 - x0) / n
        full = np.bincount(np.minimum(((mid[:, k] - x0) / size).astype(int),
                                      n - 1), weights=d, minlength=n)
        busy = np.flatnonzero(full > max(3.5 * size, 0.05 * full.max()))
        if not len(busy):
            return None
        lo[k] = x0 + (busy[0] - PAD) * size
        hi[k] = x0 + (busy[-1] + 1 + PAD) * size
    return lo, hi


def _inside(paths, lo, hi):
    """The runs of `paths` within the box; `paths` when none are."""
    kept = []
    for p in paths:
        ok = ((p[:, :3] >= lo) & (p[:, :3] <= hi)).all(axis=1)
        cuts = np.flatnonzero(np.diff(ok.astype(int))) + 1
        kept += [p[run] for run in np.split(np.arange(len(p)), cuts)
                 if ok[run[0]] and len(run) > 1]
    return kept or paths


def render(paths, diameter, size, ink="#2f6fd6", box=None, tube=False,
           margin=0.06, view=None, thinnest=MIN_W):
    """The picture, or None when there is nothing to draw. `thinnest` is the
    least fiber width in pixels: twice MIN_W for a picture shown at half size."""
    from PIL import Image, ImageDraw
    paths = [np.asarray(p, float) for p in paths if len(p) > 1]
    if not paths:
        return None
    if box is not None:
        pad = max(diameter, 1e-6)
        paths = _inside(paths,
                        np.array((box[0][0] - pad, box[0][1] - pad, -np.inf)),
                        np.array((box[1][0] + pad, box[1][1] + pad, np.inf)))
    body = _body(paths, (0,) if tube else (0, 1))
    if body is not None:
        paths = _inside(paths, *body)
    rot = _view(*(view or ((-16.0, 24.0) if tube else (-24.0, 52.0))))
    seen = [p @ rot.T for p in paths]
    pts = np.concatenate(seen)
    lo, hi = pts.min(axis=0), pts.max(axis=0)
    w, h = size[0] * SS, size[1] * SS
    room = 1.0 - 2.0 * margin
    span = np.maximum(hi - lo, 1e-9)
    k = min(w * room / span[0], h * room / span[1])
    mid = (lo + hi) / 2.0
    zs = np.concatenate([p[:, 2] for p in paths])
    z0, z1 = float(zs.min()), float(zs.max())

    segs, tones, depth = [], [], []
    total = sum(len(p) for p in seen)
    step = max(0.75, 0.75 * total / MAX_SEGMENTS) * SS / 2.0
    for raw, p in zip(paths, seen):
        q = np.column_stack(((p[:, 0] - mid[0]) * k + w / 2.0,
                             h / 2.0 - (p[:, 1] - mid[1]) * k, p[:, 2],
                             raw[:, 2]))
        q = _thin(q, step)
        a, b = q[:-1], q[1:]
        segs.append(np.column_stack((a[:, :2], b[:, :2])))
        depth.append((a[:, 2] + b[:, 2]) / 2.0)
        tones.append(((a[:, 3] + b[:, 3]) / 2.0 - z0) / max(z1 - z0, 1e-9))
    segs, tones = np.concatenate(segs), np.concatenate(tones)
    depth = np.concatenate(depth)
    if tube:        # a tube fades with distance from the eye, not with height
        tones = (depth - depth.min()) / max(np.ptp(depth), 1e-9)
        order = np.argsort(depth, kind="stable")
    else:           # a flat print is laid bottom up: height is the order
        order = np.argsort(tones, kind="stable")
    base = _rgb(ink)
    pale = base + (np.array((168.0, 180.0, 196.0)) - base) * 0.62
    deep = base * 0.86
    width = max(thinnest * SS, diameter * k)
    im = Image.new("RGBA", (w, h), (int(base[0]), int(base[1]), int(base[2]),
                                    0))
    d = ImageDraw.Draw(im)
    bands = np.clip((tones * 11).astype(int), 0, 11)
    table = [tuple(int(v) for v in pale + (deep - pale) * (i / 11.0)) + (255,)
             for i in range(12)]
    iw, r = max(1, int(round(width))), width / 2.0
    for i in order:
        x0, y0, x1, y1 = segs[i]
        c = table[bands[i]]
        d.line((x0, y0, x1, y1), fill=c, width=iw)
        if iw > 3:
            d.ellipse((x1 - r, y1 - r, x1 + r, y1 + r), fill=c)
    return im.resize(size, Image.LANCZOS)
