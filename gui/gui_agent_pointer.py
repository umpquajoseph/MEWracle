#!/usr/bin/env python3
"""gui_agent_pointer.py -- MODERN-UI ONLY: an agent's clicks and drags on
MEWracle's 3-D picture and drawing surfaces (part of `gui_agent`).

The tools that take their input from the mouse on a surface, not from a
field: Measure, click-to-select and the Move / Subsection gimbal on the
G-code window's 3-D picture; the custom outline of a Footprint and of a
Subsection; a Wave's shape; the mandrel's custom cell. An agent gives the
points as the surface's own coordinates (on the picture, a point of the
print in mm as the G-code places it), and

  click {points, surface?, clicks?, keys?, mode?}
  drag  {points | handle + by, surface?, keys?, mode?}

turn each point into the pixel it is drawn at and send the surface the
very events a mouse sends (`event_generate` of ButtonPress-1, B1-Motion,
ButtonRelease-1 on the widget the person clicks), so the surface's own
bindings run: `PreviewPanel._press/_release/_fire_pick` and Measure's
`ViewTools.click`, the gimbal's `_overlay_press/_gimbal_drag`,
`_shape_canvas_*`, `_linear_canvas_*`, `_cell_*`. Nothing is set behind the
surface's back, and a point the surface does not show (off the picture,
under the ViewCube, outside a canvas) is refused before any event is sent.

SURFACES and their coordinates:

  picture    the G-code window's 3-D picture: [x, y, z] mm of the print
             (`vtk_helpers.print_maps`: on a mandrel the rod's frame).
             Measure on (press "Measure (I)"): each click places a point,
             the reply carries the distance. Measure off: a click selects
             what lies under it (as `_gce_on_pick`); clicks 2 widens it to
             the layer; keys ctrl / shift as the person's. A drag by
             `handle` (center, x, y, z, xy, yz, zx, rz) and `by` ([dx, dy,
             dz] mm; degrees for rz) moves the Move or Subsection gimbal.
  footprint  the open Footprint form's custom outline: [x, y] mm about the
             scaffold's centre. mode add | remove (the form's radio).
  wave       the open Wave form's shape: [x along the fiber, y sideways].
  outline    the open Subsection's custom outline: [x, y] mm.
  cell       the mandrel page's custom cell: [u, v], fractions 0..1 of the
             cell, v up. mode node | edge | remove.

The ViewCube's clicks are capture_view's `face` (the same `cube.snap`). The
Simulation's own in-scene buttons are run_command simulation. Not reached:
the micrograph scale picker (a matplotlib window whose two clicks are on
image pixels, then a typed length) and the bed calibrator's datum picker
(its own process, outside the agent link).

READ BACK: the reply says where each point landed (a fiber with its layer
and g-code line, the plate, the rod, nothing; or the selection made), the
surface's data after (Measure's points and distance, the outline's or the
shape's points, the cell's graph), and, as every reply, the settings the
clicks changed. read_state carries `measure` while Measure is on."""

import time

#: the surfaces, in the order the catalog lists them
SURFACES = ("picture", "footprint", "wave", "outline", "cell")

#: Tk event state bits: Shift, Control, Button-1 held
_SHIFT, _CTRL, _B1 = 0x1, 0x4, 0x100

#: ms between two separate clicks (well past Tk's double-click time) and
#: between the two presses of a double-click
_APART_MS, _DOUBLE_MS, _MOVE_MS = 2000, 120, 16

POINTER_ABOUT = {
    "click": (
        "Click points on a surface, as the mouse does: Measure, "
        "click-to-select, drawing points. `points` are the surface's own "
        "coordinates. surface picture (default): the G-code window's 3-D "
        "picture, [x, y, z] mm of the print; with Measure on (press "
        "'Measure (I)') each click places a Measure point and the reply "
        "gives the distance, else a click picks the fiber's g-code line "
        "(clicks 2: its layer). surface footprint / outline: the open "
        "Footprint form's or Subsection's custom outline, [x, y] mm about "
        "the centre (mode add | remove); wave: the open Wave form's shape, "
        "[x along, y sideways] mm; cell: the mandrel's custom cell, [u, v] "
        "0..1 (mode node | edge | remove). A point not on screen is "
        "refused: aim with capture_view first.",
        {"points": "[[x, y, z], ...] mm (picture) or [[x, y], ...]",
         "surface": " | ".join(SURFACES), "clicks": "1 | 2",
         "keys": "[ctrl, shift]", "mode": "the surface's edit mode"}),
    "drag": (
        "Drag on a surface, as the mouse does: press at the first point, "
        "move through the rest, release at the last. On the picture, "
        "`handle` (center, x, y, z, xy, yz, zx, rz) and `by` ([dx, dy, dz] "
        "mm, or degrees for rz) drag the Move or Subsection gimbal; "
        "`points` there drag from a point of the print. On footprint, "
        "wave, outline and cell, a drag from a point moves it.",
        {"points": "[[...], ...] as click", "surface": " | ".join(SURFACES),
         "handle": "center | x | y | z | xy | yz | zx | rz",
         "by": "[dx, dy, dz] mm | degrees", "keys": "[ctrl, shift]",
         "mode": "the surface's edit mode"}),
}


def _r(v, n=4):
    return [round(float(x), n) for x in v]


class _AgentPointerMixin:
    """click and drag for `_AgentCommandsMixin` (which subclasses this)."""

    # ------------------------------------------------------------------ #
    # dispatch
    # ------------------------------------------------------------------ #
    def _agent_pointer(self, name, args):
        """Run click / drag; None for any other name."""
        if name not in POINTER_ABOUT:
            return None
        from gui_agent import AgentError
        surface = str(args.get("surface") or "picture").strip().lower()
        if surface not in SURFACES:
            raise AgentError("No surface %r. Surfaces: %s." % (
                surface, ", ".join(SURFACES)))
        mods = self._ptr_mods(args.get("keys"))
        if surface == "picture":
            return self._ptr_picture(name, args, mods)
        return self._ptr_flat(name, surface, args, mods)

    @staticmethod
    def _ptr_mods(keys):
        from gui_agent import AgentError
        if keys in (None, "", []):
            return 0
        if isinstance(keys, str):
            keys = [keys]
        bits = {"shift": _SHIFT, "ctrl": _CTRL, "control": _CTRL}
        out = 0
        for k in keys:
            b = bits.get(str(k).strip().lower())
            if b is None:
                raise AgentError("keys takes ctrl and shift, not %r." % k)
            out |= b
        return out

    @staticmethod
    def _ptr_points(args, n, need):
        """`points` read as a list of n-number points, at least `need`."""
        from gui_agent import AgentError
        pts = args.get("points")
        if not isinstance(pts, (list, tuple)) or len(pts) < need:
            raise AgentError("points needs %s[%s]." % (
                "at least %d points, each " % need if need > 1 else
                "a list of points, each ", ", ".join("xyz"[:n])
                if n != 2 else "x, y"))
        out = []
        for p in pts:
            if not isinstance(p, (list, tuple)) or len(p) != n:
                raise AgentError("Each point needs %d numbers; got %r."
                                 % (n, p))
            try:
                out.append([float(x) for x in p])
            except (TypeError, ValueError):
                raise AgentError("A point is numbers; got %r." % (p,))
        return out

    # -- the events a mouse sends --------------------------------------- #
    def _ptr_time(self, gap):
        """An event time `gap` ms after the last one sent, and never behind
        the system clock Tk stamps real events with, so two separate clicks
        are never read as a double-click."""
        now = int(time.monotonic() * 1000)
        t = max(now, getattr(self, "_agent_ptr_t", 0) + gap)
        self._agent_ptr_t = t
        return t

    def _ptr_send(self, widget, kind, x, y, mods, gap):
        seq, state = {"press": ("<ButtonPress-1>", mods),
                      "move": ("<B1-Motion>", mods | _B1),
                      "release": ("<ButtonRelease-1>", mods | _B1)}[kind]
        x, y = int(round(x)), int(round(y))
        widget.event_generate(seq, x=x, y=y, state=state,
                              rootx=widget.winfo_rootx() + x,
                              rooty=widget.winfo_rooty() + y,
                              time=self._ptr_time(gap))

    def _ptr_click(self, widget, px, mods, clicks):
        for k in range(clicks):
            gap = _APART_MS if k == 0 else _DOUBLE_MS
            self._ptr_send(widget, "press", px[0], px[1], mods, gap)
            self._ptr_send(widget, "release", px[0], px[1], mods, _MOVE_MS)

    def _ptr_drag(self, widget, pxs, mods):
        """Press at the first pixel, move through the rest in short steps
        (a drag the surface follows), release at the last."""
        self._ptr_send(widget, "press", pxs[0][0], pxs[0][1], mods,
                       _APART_MS)
        last = pxs[0]
        for p in pxs[1:]:
            d = max(abs(p[0] - last[0]), abs(p[1] - last[1]))
            n = max(1, int(d // 6))
            for k in range(1, n + 1):
                f = k / float(n)
                self._ptr_send(widget, "move",
                               last[0] + (p[0] - last[0]) * f,
                               last[1] + (p[1] - last[1]) * f, mods,
                               _MOVE_MS)
            last = p
        self._ptr_send(widget, "release", last[0], last[1], mods, _MOVE_MS)

    # ------------------------------------------------------------------ #
    # the 3-D picture
    # ------------------------------------------------------------------ #
    def _agent_print_actor(self, view="gcode"):
        """The actor drawing the print in the G-code window's picture when
        it is not drawn as the G-code places it (a mandrel's rod)."""
        scene = getattr(self, "_jet", None)
        if view in ("gcode", "calibration") and scene is not None and \
                getattr(scene, "mandrel", False):
            return getattr(scene, "fiber", None)
        return None

    def _ptr_picture(self, name, args, mods):
        from gui_agent import AgentError, _PENDING, _Wait
        handle = args.get("handle")
        if name == "drag" and handle is not None:
            handle = str(handle).strip().lower()
            if handle not in ("center", "x", "y", "z", "xy", "yz", "zx",
                              "rz"):
                raise AgentError("handle is center, x, y, z, xy, yz, zx or "
                                 "rz; got %r." % handle)
            by = args.get("by")
            try:
                by = float(by) if handle == "rz" else \
                    [float(v) for v in by]
            except (TypeError, ValueError):
                by = None
            if by is None or (handle != "rz" and len(by) != 3):
                raise AgentError("by needs %s." % (
                    "degrees about Z" if handle == "rz" else "[dx, dy, dz] mm"))
            pts = None
        else:
            pts = self._ptr_points(args, 3, 2 if name == "drag" else 1)
            by = None
        clicks = int(args.get("clicks") or 1)
        if clicks not in (1, 2):
            raise AgentError("clicks is 1 or 2.")
        if self._cat_view()[0] not in ("gcode", "calibration"):
            self._nav_select("gcode")
        t0 = time.monotonic()

        def poll():
            panel = self._cat_panel3d("gcode")
            wait = time.monotonic() - t0 < self.AGENT_REGEN_S
            if (panel is None or not self._cat_drawn(panel)
                    or self._agent_picture_busy()) and wait:
                return _PENDING
            if panel is None:
                raise AgentError("The G-code window's 3-D picture has not "
                                 "drawn: open or generate a design first.")
            if time.monotonic() - t0 < 0.3:
                return _PENDING          # a page just switched to draws first
            return self._ptr_picture_go(name, panel, pts, handle, by, mods,
                                        clicks)
        return _Wait(poll, 30.0 + self.AGENT_REGEN_S, "the " + name)

    def _ptr_pixel(self, panel, scene_pt):
        """A scene point -> (Tk x, y on the picture, VTK y), or None when it
        is behind the camera."""
        ren = panel._ren
        ren.SetWorldPoint(scene_pt[0], scene_pt[1], scene_pt[2], 1.0)
        ren.WorldToDisplay()
        x, y, z = ren.GetDisplayPoint()
        if not 0.0 <= z <= 1.0:
            return None
        h = max(panel._host.winfo_height(), 1)
        return (x, h - y, y)

    def _ptr_on_picture(self, panel, at, scene_pt, for_cube=False):
        """The Tk pixel a print point is drawn at; AgentError when the
        picture does not show it there to click."""
        from gui_agent import AgentError
        px = self._ptr_pixel(panel, scene_pt)
        w = panel._host.winfo_width()
        h = panel._host.winfo_height()
        aim = ("Aim with capture_view first (target the point, a distance, "
               "a face), then click.")
        if px is None or not (1 <= px[0] < w - 1 and 1 <= px[1] < h - 1):
            raise AgentError("%s is not in the picture now. %s"
                             % (_r(at, 3), aim))
        cube = getattr(panel, "_cube", None)
        if cube is not None and not for_cube:
            try:
                under = cube.pick(px[0], px[2])
            except Exception:  # noqa: BLE001
                under = None
            if under is not None:
                raise AgentError("%s is drawn under the ViewCube. %s"
                                 % (_r(at, 3), aim))
        return px

    def _ptr_picture_go(self, name, panel, pts, handle, by, mods, clicks):
        import vtk_helpers
        from gui_agent import AgentError
        to_scene, back = vtk_helpers.print_maps(self._agent_print_actor())
        host = panel._host
        view = panel._view() if hasattr(panel, "_view") else None
        measuring = bool(view is not None and view.measuring)
        before, _cat = self._agent_vocab()
        got = {"picked": [], "gimbal": None}
        # listen to the panel's seams while the events go in; the page's
        # own callbacks still run, unchanged
        on_pick, on_gimbal = panel.on_pick, panel.on_gimbal
        if on_pick is not None:
            def pick_seen(hit, _cb=on_pick):
                got["picked"].append(hit)
                return _cb(hit)
            panel.on_pick = pick_seen
        if on_gimbal is not None:
            def gimbal_seen(delta, done, _cb=on_gimbal):
                got["gimbal"] = (tuple(delta), bool(done))
                return _cb(delta, done)
            panel.on_gimbal = gimbal_seen
        landed = []
        try:
            if handle is not None:
                pxs = self._ptr_gimbal_path(panel, handle, by)
                self._ptr_drag(host, pxs, mods)
            elif name == "drag":
                pxs = [self._ptr_on_picture(panel, p, to_scene(p))
                       for p in pts]
                self._ptr_drag(host, [(q[0], q[1]) for q in pxs], mods)
            else:
                pxs = [self._ptr_on_picture(panel, p, to_scene(p))
                       for p in pts]       # every point checked first
                for p, q in zip(pts, pxs):
                    n0 = len(got["picked"])
                    last = view.probes[-1] if measuring and view.probes \
                        else None
                    self._ptr_click(host, (q[0], q[1]), mods, clicks)
                    row = {"at": _r(p), "pixel": [int(round(q[0])),
                                                  int(round(q[1]))]}
                    if measuring:
                        pr = view.probes[-1] if view.probes else None
                        row["landed"] = self._ptr_probe(
                            pr if pr is not None and pr is not last
                            else None, back)
                    elif on_pick is not None:
                        hits = got["picked"][n0:]
                        row["picked"] = self._ptr_hit(hits[-1]
                                                      if hits else None)
                    landed.append(row)
        finally:
            panel.on_pick, panel.on_gimbal = on_pick, on_gimbal

        def extra():
            out = {"surface": "picture",
                   "tool": "measure" if measuring else (
                       "gimbal" if got["gimbal"] else "select")}
            if landed:
                out["points"] = landed
            if got["gimbal"] is not None:
                d, done = got["gimbal"]
                out["gimbal"] = {"handle": handle, "moved": _r(d[:3]),
                                 "degrees": round(d[3], 3) if len(d) > 3
                                 else 0.0, "released": done}
            elif handle is not None:
                raise AgentError(
                    "The %s handle did not take the drag: no Move or "
                    "Subsection is open on the picture." % handle)
            m = self._agent_measure_state()
            if m is not None:
                out["measure"] = m
            if not measuring and not landed and handle is None:
                out["note"] = ("A drag that starts off the gimbal turns the "
                               "camera, as the mouse does.")
            return out
        return self._agent_after(name, extra=extra, before=before)

    def _ptr_probe(self, pr, back):
        """Where a Measure click landed, in the agent's words."""
        if pr is None:
            return {"on": "nothing", "note": "Nothing there to snap to: "
                    "the point was not placed."}
        out = {"on": pr["kind"], "point": _r(back(pr["point"]))}
        if pr["kind"] == "fiber" and hasattr(self, "_view_fiber_text"):
            try:
                out["fiber"] = self._view_fiber_text(pr["hit"]).rstrip(".")
            except Exception:  # noqa: BLE001 -- the words are a nicety
                pass
        return out

    @staticmethod
    def _ptr_hit(hit):
        if hit is None:
            return None
        keep = ("scaffold", "layer", "line", "first", "last", "label",
                "clicks")
        return {k: hit[k] for k in keep if hit.get(k) is not None}

    def _agent_measure_state(self):
        """Measure on the G-code window's picture, for replies and
        read_state: the points placed (print mm, what each is on) and, with
        two, the distance and its legs. None while Measure is off."""
        if not getattr(self, "_view_measuring", False):
            return None
        panel = getattr(self, "_gce_pv_panel", None)
        view = panel._view() if panel is not None else None
        if view is None:
            return None
        import vtk_helpers
        import view_tools
        _to, back = vtk_helpers.print_maps(self._agent_print_actor())
        pts = [self._ptr_probe(pr, back)
               for pr in view.probes[:len(view.pts)]]
        out = {"on": True, "points": pts}
        if len(view.pts) >= 2:
            nums = view_tools.measure_numbers(view.pts[0], view.pts[1],
                                              view.rod_radius())
            out.update({k: round(v, 5) for k, v in nums.items()})
            out["units"] = "mm"
        else:
            out["next"] = ("click a point" if not view.pts
                           else "click a second point")
        return out

    def _ptr_gimbal_path(self, panel, handle, by):
        """The pixels of a drag of gimbal `handle` by `by`: the press on a
        point of the handle the picture shows there (the gimbal's own hit
        test agrees), then the press point carried by `by` (or swung by
        `by` degrees round the ring), in VTK-y-up -> Tk pixels."""
        import math
        import move_gimbal
        from gui_agent import AgentError
        g = getattr(panel, "_gimbal", None)
        if g is None or not g.visible() or panel.on_gimbal is None:
            raise AgentError("No gimbal on the picture: open a Move "
                             "(Modify › Move) or a Subsection first.")
        g._place()
        o, L = tuple(g.origin), g.length
        shapes = move_gimbal.handle_shapes(o, L)
        h = max(panel._host.winfo_height(), 1)
        w = panel._host.winfo_width()
        if handle == "center":
            cands = [o]
        elif handle in move_gimbal.AXES:
            a, b = shapes[handle]
            cands = [tuple(a[i] + (b[i] - a[i]) * f for i in range(3))
                     for f in (0.5, 0.35, 0.65, 0.2, 0.8)]
        elif handle == "rz":
            cands = list(shapes["rz"])
        else:
            q = shapes[handle]
            c = tuple(sum(p[i] for p in q) / 4.0 for i in range(3))
            cands = [c] + [tuple(c[i] + (p[i] - c[i]) * 0.5
                                 for i in range(3)) for p in q]
        press = None
        for c in cands:
            x, y = g._project(c)
            if 1 <= x < w - 1 and 1 <= y < h - 1 and g.hit(x, y) == handle:
                press = (c, x, y)
                break
        ox, oy = g._project(o)
        if press is None and not (0 <= ox < w and 0 <= oy < h):
            import vtk_helpers
            _to, back = vtk_helpers.print_maps(self._agent_print_actor())
            raise AgentError("The gimbal is off the picture, at %s mm: "
                             "target it with capture_view first."
                             % _r(back(o), 3))
        if press is None:
            raise AgentError("The %s handle is not where a click can reach "
                             "it from this camera (edge-on or hidden): "
                             "turn the view with capture_view first."
                             % handle)
        c, x, y = press
        out = [(x, h - y)]
        if handle == "rz":
            a0 = math.atan2(c[1] - o[1], c[0] - o[0])
            r = math.hypot(c[0] - o[0], c[1] - o[1])
            n = max(2, int(abs(by) // 5) + 1)
            for k in range(1, n + 1):
                a = a0 + math.radians(by) * k / n
                p = (o[0] + r * math.cos(a), o[1] + r * math.sin(a), c[2])
                px, py = g._project(p)
                out.append((px, h - py))
            return out
        p0 = g.point(handle, x, y) or c
        p1 = tuple(p0[i] + by[i] for i in range(3))
        px, py = g._project(p1)
        if not (1 <= px < w - 1 and 1 <= py < h - 1):
            raise AgentError("A move of %s mm carries the handle off the "
                             "picture: zoom out with capture_view, or move "
                             "in steps." % _r(by, 3))
        out.append((px, h - py))
        return out

    # ------------------------------------------------------------------ #
    # the drawing surfaces
    # ------------------------------------------------------------------ #
    _FLAT = {
        # surface: (canvas key, transform key, editmode key, the modes,
        #           the data key, the switch that must be on and its words)
        "footprint": ("shape_preview_canvas", "shape_xform", "shape_editmode",
                      ("add", "remove"), "shape_polygon"),
        "outline": ("shape_preview_canvas", "shape_xform", "shape_editmode",
                    ("add", "remove"), "shape_polygon"),
        "wave": ("linear_preview_canvas", "linear_xform", "linear_editmode",
                 ("add", "remove"), "linear_pattern"),
    }

    def _ptr_surface_vars(self, surface):
        """The vars dict whose canvas is `surface`; AgentError naming the
        step that opens it when it is not open."""
        from gui_agent import AgentError
        if surface == "outline":
            d = getattr(self, "_sub_draft", None)
            v = d.get("outline") if d else None
            if v is None:
                raise AgentError("No Subsection is open: press Subsection "
                                 "(G-code window › Section) first.")
            if self._subsection_shape() != "outline":
                raise AgentError("The Subsection's shape is not outline: "
                                 "set it to Custom outline first.")
            return v
        want = {"footprint": "footprint", "wave": "wave"}[surface]
        fo = getattr(self, "_gce_d_form_open", None)
        if not fo or fo[1] != want:
            raise AgentError("The %s form is not open: press %s in the "
                             "G-code window's ribbon first." % (
                                 want.capitalize(),
                                 "Footprint" if want == "footprint"
                                 else "Wave"))
        v = fo[2]
        if surface == "footprint" and v["shape"].get() != "custom":
            raise AgentError("The footprint's shape is %s: its outline is "
                             "drawn only when the shape is custom."
                             % v["shape"].get())
        if surface == "wave" and not v["linear_on"].get():
            raise AgentError("The Wave is switched off: switch it on first.")
        return v

    def _ptr_flat(self, name, surface, args, mods):
        from gui_agent import AgentError
        pts = self._ptr_points(args, 2, 2 if name == "drag" else 1)
        self.root.update_idletasks()           # a canvas just shown sizes
        if surface == "cell":
            canvas = getattr(self, "_m_cell_canvas", None)
            if canvas is None or not canvas.winfo_exists() or \
                    not canvas.winfo_ismapped():
                raise AgentError("The mandrel's custom cell is not on screen: "
                                 "open Mandrel and its custom cell first.")
            modes, mode_var = ("node", "edge", "remove"), self.m_cell_editmode
            to_px = self._cell_to_px
            v = None
        else:
            v = self._ptr_surface_vars(surface)
            ck, xk, mk, modes, _dk = self._FLAT[surface]
            canvas = v.get(ck)
            if canvas is None or not canvas.winfo_exists() or \
                    not canvas.winfo_ismapped() or v.get(xk) is None:
                raise AgentError("The %s drawing is not on screen." % surface)
            x0, y0, sc, dleft, dtop = v[xk]
            mode_var = v[mk]

            def to_px(x, y, _t=(x0, y0, sc, dleft, dtop)):
                return (_t[0] + (x - _t[3]) * _t[2],
                        _t[1] + (_t[4] - y) * _t[2])
        mode = args.get("mode")
        if mode is not None:
            mode = str(mode).strip().lower()
            if mode not in modes:
                raise AgentError("mode is %s on the %s." % (
                    " | ".join(modes), surface))
        W, H = canvas.winfo_width(), canvas.winfo_height()
        pxs = []
        for p in pts:
            q = to_px(p[0], p[1])
            if not (0 <= q[0] < W and 0 <= q[1] < H):
                if surface == "cell":
                    (cx0, cy0), s = self._cell_origin, self._cell_side
                    lo = (-cx0 / s, 1.0 - (H - cy0) / s)
                    hi = ((W - cx0) / s, 1.0 + cy0 / s)
                else:
                    x0, y0, sc, dleft, dtop = v[xk]
                    lo = (dleft - x0 / sc, dtop - (H - y0) / sc)
                    hi = (dleft + (W - x0) / sc, dtop + y0 / sc)
                raise AgentError(
                    "%s is outside the %s drawing's frame, which shows x "
                    "%.3g to %.3g, y %.3g to %.3g: click inside it, or "
                    "press its Fit (or zoom out) first." % (
                        _r(p, 3), surface, lo[0], hi[0], lo[1], hi[1]))
            pxs.append(q)
        before, _cat = self._agent_vocab()
        data0 = self._ptr_flat_data(surface, v)
        if mode is not None:
            mode_var.set(mode)               # the form's own radio
        clicks = int(args.get("clicks") or 1)
        if name == "drag":
            self._ptr_drag(canvas, pxs, mods)
        else:
            for q in pxs:
                self._ptr_click(canvas, q, mods, clicks)

        def extra():
            out = {"surface": surface, "edit_mode": mode_var.get(),
                   "points": [{"at": _r(p), "pixel": [int(round(q[0])),
                                                      int(round(q[1]))]}
                              for p, q in zip(pts, pxs)]}
            now = self._ptr_flat_data(surface, v)
            out["drawing"] = now
            if now == data0:
                out["note"] = ("The drawing did not change: a click on a "
                               "point grabs it (add mode), and a click off "
                               "every point removes nothing.")
            return out
        return self._agent_after(name, extra=extra, before=before)

    def _ptr_flat_data(self, surface, v):
        """The surface's drawing as its data says it: the outline's or the
        shape's points, the cell's graph and its unjoined nodes."""
        if surface == "cell":
            out = {"graph": self.m_cell_graph.get()}
            orphan = getattr(self, "_m_cell_orphan", None)
            if orphan:
                out["unjoined_nodes"] = [_r(p) for p in orphan]
            try:
                out["size"] = self.m_cell_size.get()
            except Exception:  # noqa: BLE001
                pass
            return out
        key = self._FLAT[surface][4]
        return {"points": v[key].get()}
