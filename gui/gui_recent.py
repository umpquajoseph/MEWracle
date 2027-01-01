#!/usr/bin/env python3
"""gui_recent.py -- MODERN-UI ONLY: keeps Home's list of recent work
(`engine/recent_designs.py`) and opens what Home offers.

Work joins the list when a design preset is loaded, saved or renamed
(`_preset_load`, `_commit_presets`, `_preset_rename`) or a g-code file is opened
(`_gce_load_file`). Its picture is the Design page's own preview
(`_gce_pv_apply`), redrawn small on a thread by `engine/design_picture.py`, and
only while the page holds no unsaved changes. A curved design's comes from the
Scaffold designer (`_surface_apply_result`).

A new design or an example opens tied to no preset, so Ctrl+S asks for a name
instead of offering to overwrite it.

Only the real app keeps the list (`GW_INTERACTIVE`): a test or a hidden window
must not write into the researcher's own."""

from gui_common import *

import math

import numpy as np

import design_picture
import recent_designs

#: a stored picture is this many times the size Home shows it at 100 % scaling,
#: for screens scaled up to 200 %
PIC_SCALE = 2
PIC_SIZE = (208, 132)
#: fibers are drawn in the app's accent; Home lightens it for the dark theme
PIC_INK = "#2f6fd6"
EXAMPLE_PREFIX = "Demo: "
#: Home's Examples, one shipped design for each kind of print: (preset, name on
#: the tile, view). The view is the eye's (azimuth, elevation) and the share of
#: the width drawn; None is the usual view of the whole print.
EXAMPLES = (
    ("Demo: Graded pore size", "Graded pore size", ((0.0, 90.0), 1.0)),
    ("Demo: Wavy fibers", "Wavy fibers", ((0.0, 90.0), 0.45)),
    ("Demo: Square pores below, triangles above",
     "Square pores below, triangles above", ((0.0, 90.0), 0.45)),
    ("Demo: Two tubes on a mandrel", "Two tubes on a mandrel", None))


def _num(x):
    """"10.0" -> "10", "0.50" -> "0.5"; anything else as it is."""
    try:
        return "%g" % float(str(x).strip())
    except ValueError:
        return str(x or "").strip()


def design_facts(data):
    """One line for a saved design, read from its preset: "10 × 10 mm,
    10 layers", "2 tubes on Ø3 mm", "Dome, R 10 mm"."""
    mode = str(data.get("s.collector") or "plate")
    pre = "gce.s1." if "gce.s1.width" in data else "s."
    try:
        n = max(1, int(float(data.get("gce.count") or data.get("s.count")
                             or 1)))
    except ValueError:
        n = 1
    layers = _num(data.get(pre + "layers"))
    lay = "%s layer%s" % (layers, "" if layers == "1" else "s") \
        if layers else ""
    if mode == "mandrel":
        d = _num(data.get("m.diameter"))
        if n > 1:
            return "%d tubes, Ø%s mm" % (n, d)
        ln = _num(data.get("gce.s1.m_length") or data.get("m.length"))
        return ", ".join(x for x in ("Ø%s × %s mm" % (d, ln), lay) if x)
    if n > 1:
        return "%d scaffolds" % n
    w, h = _num(data.get(pre + "width")), _num(data.get(pre + "height"))
    if str(data.get(pre + "shape")) == "circle":
        size = "Ø%s mm" % w
    else:
        size = "%s × %s mm" % (w, h)
    return ", ".join(x for x in (size, lay) if x)


class _RecentMixin:
    # ------------------------------------------------------------------ #
    # the list
    # ------------------------------------------------------------------ #
    @property
    def _recent(self):
        r = self.__dict__.get("_recent_store")
        if r is None:
            r = self.__dict__["_recent_store"] = \
                recent_designs.RecentDesigns(USER_DATA_DIR)
        return r

    def _recent_on(self):
        return bool(getattr(self, "GW_INTERACTIVE", False)) \
            and not getattr(self, "_recent_quiet", False)

    def _recent_own(self):
        """{name: file time} of the researcher's own designs."""
        st = (getattr(self, "_pstores", None) or {}).get("scaffold")
        out = {}
        for p in (st or {}).get("presets", ()):
            if p.get("_src") != "user" or not p.get("_file"):
                continue
            try:
                out[p["name"]] = os.path.getmtime(
                    os.path.join(st["dir"], p["_file"]))
            except OSError:
                out[p["name"]] = 0.0
        return out

    def recent_items(self):
        """What Home lists, newest first: dicts of kind, ref, name, facts,
        when, mode, missing."""
        st = (getattr(self, "_pstores", None) or {}).get("scaffold")
        out = []
        for e in self._recent.merged(self._recent_own()):
            it = dict(kind=e["kind"], ref=e["ref"],
                      when=float(e.get("when") or 0.0), missing=False,
                      mode="plate")
            if e["kind"] == "design":
                idx = self._preset_name_index("scaffold", e["ref"]) \
                    if st else None
                if idx is None:
                    continue            # deleted: nothing to open
                p = st["presets"][idx]
                data = p.get("data") or {}
                it.update(name=p["name"], facts=design_facts(data),
                          mode=str(data.get("s.collector") or "plate"))
            else:
                folder, name = os.path.split(e["ref"])
                it.update(name=name, facts=folder, mode="file",
                          missing=not os.path.isfile(e["ref"]))
            out.append(it)
        return out

    def example_items(self):
        """Home's Examples, in the order of EXAMPLES."""
        st = (getattr(self, "_pstores", None) or {}).get("scaffold")
        out = []
        have = {p["name"]: p for p in (st or {}).get("presets", ())}
        for ref, name, _shot in EXAMPLES:
            if ref not in have:
                continue
            data = have[ref].get("data") or {}
            out.append(dict(kind="example", ref=ref, name=name,
                            facts=design_facts(data), when=0.0, missing=False,
                            mode=str(data.get("s.collector") or "plate")))
        return out

    @staticmethod
    def example_picture_path(name):
        slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
        return resource_path(os.path.join("assets", "home", slug + ".png"))

    def recent_picture(self, item):
        """The file of an item's picture, or None."""
        if item["kind"] == "file":
            p = self._recent.picture("file", item["ref"])
            try:        # a file changed since its picture was drawn has none
                return p if p and os.path.getmtime(p) >= \
                    os.path.getmtime(item["ref"]) else None
            except OSError:
                return p
        idx = self._preset_name_index("scaffold", item["ref"])
        return None if idx is None else self.design_picture(
            self._pstores["scaffold"]["presets"][idx])

    def design_picture(self, preset):
        """The file of a design preset's picture as it is saved now, the
        researcher's own or a shipped one, or None (`recent_designs`)."""
        stamp = recent_designs.design_stamp(preset.get("data") or {})
        return self._recent.design_picture(stamp) \
            or self._shipped_pictures().get(stamp)

    def _shipped_pictures(self):
        """{stamp: file} of the pictures that ship, read once."""
        d = self.__dict__.get("_shipped_pics")
        if d is None:
            d = self.__dict__["_shipped_pics"] = recent_designs.stamped_in(
                resource_path(os.path.join("assets", "home")))
        return d

    # ------------------------------------------------------------------ #
    # what puts work on it
    # ------------------------------------------------------------------ #
    def _recent_touch(self, kind, ref):
        if not self._recent_on():
            return
        self._recent.touch(kind, ref)
        # once this event is done, so the page has settled on what was saved
        self.root.after_idle(self._recent_capture)

    def _preset_load(self, kind):
        idx = self._selected_preset_index(kind) if kind == "scaffold" \
            else None
        r = super()._preset_load(kind)
        if idx is not None and r:
            name = self._pstores[kind]["presets"][idx]["name"]
            if not name.startswith(EXAMPLE_PREFIX):
                self._recent_touch("design", name)
        return r

    def _commit_presets(self, kind, idx, msg=None, *a, **k):
        r = super()._commit_presets(kind, idx, msg, *a, **k)
        if kind == "scaffold" and isinstance(msg, str) \
                and msg.startswith(("Saved ", "Updated ")):
            try:
                self._recent_touch(
                    "design", self._pstores[kind]["presets"][idx]["name"])
            except (IndexError, KeyError, TypeError):
                pass
        return r

    def _preset_rename(self, kind):
        idx = self._selected_preset_index(kind) if kind == "scaffold" \
            else None
        ps = self._pstores[kind]["presets"]
        old = ps[idx]["name"] if idx is not None else None
        r = super()._preset_rename(kind)
        if old is not None and self._recent_on():
            names = [p["name"] for p in self._pstores[kind]["presets"]]
            if old not in names and idx < len(names):
                self._recent.rename("design", old, names[idx])
        return r

    def _gce_load_file(self, path):
        r = super()._gce_load_file(path)
        doc = getattr(self, "_gce_doc", None) or {}
        if doc.get("source") == self._GCE_FILE and doc.get("path") \
                and os.path.isfile(doc["path"]):
            self._recent_touch("file", os.path.abspath(doc["path"]))
        return r

    # ------------------------------------------------------------------ #
    # its pictures
    # ------------------------------------------------------------------ #
    def _gce_pv_apply(self, paths, meta, err):
        super()._gce_pv_apply(paths, meta, err)
        if not err and meta and not meta.get("provisional"):
            # note which text this picture is of: Design and Calibrate share one,
            # and it stays up while the next is built
            self._recent_shown = (
                paths, (getattr(self, "_gce_pv_sent", None) or (None,))[0])
            self._recent_capture()

    def _recent_work(self):
        """(kind, ref) of the saved work on the Design page, or None: a
        starting design, an unsaved one or a page still building."""
        if not hasattr(self, "gce") or getattr(self, "_gw_base", None) is None:
            return None
        if getattr(self, "_cal_on", False):
            return None                 # the page holds a calibration print
        if self.s_collector.get() == "surface":
            return None                 # its picture: `_surface_apply_result`
        if self._gw_dirty() or getattr(self, "_gw_rebase_wait", False):
            return None
        if self._gw_is_file():
            p = self._gce_doc.get("path")
            return ("file", os.path.abspath(p)) if p else None
        name = (getattr(self, "_gw_tie", None) or {}).get("name")
        return ("design", name) if name else None

    def _recent_capture(self, tries=4):
        """Draw the page's work small, on a thread, if it is saved work whose
        picture is on the page."""
        if not self._recent_on():
            return
        if self.s_collector.get() == "surface":
            return self._recent_capture_curved()
        full = getattr(self, "_gce_pv_full", None)
        try:
            work = self._recent_work()
        except Exception:  # noqa: BLE001 -- a picture never stops the page
            return
        building = getattr(self, "_gce_pv_active", False) or (
            full is not None and full[1].get("provisional"))
        if full is None or work is None or building:
            # a load still settling: look again shortly, a few times
            if tries > 0:
                self.root.after(900, lambda: self._recent_capture(tries - 1))
            return
        shown = getattr(self, "_recent_shown", None)
        if shown is None or shown[0] is not full[0] \
                or shown[1] != self.gce.get_text():
            return      # another design's picture: this one's own comes later
        self._recent_draw(work, *full)

    def _recent_draw(self, work, paths, meta):
        """Draw saved work's picture on a thread, unless it has one of this
        version already."""
        store, stamp, live = self._recent, None, ()
        if work[0] == "design":
            idx = self._preset_name_index("scaffold", work[1])
            if idx is None:
                return
            presets = self._pstores["scaffold"]["presets"]
            have = self.design_picture(presets[idx])
            if have and recent_designs.read_stamp(have)[1] \
                    == design_picture.STYLE:
                return
            live = [recent_designs.design_stamp(p.get("data") or {})
                    for p in presets]
            stamp = live[idx]
        mark = (work, stamp, id(paths))
        if getattr(self, "_recent_drawn", None) == mark:
            return
        self._recent_drawn = mark
        done = []

        def draw():
            try:
                im = picture_of(paths, meta)
                if im is not None and stamp:
                    store.save_design_picture(stamp, im, live)
                elif im is not None:
                    store.save_picture(work[0], work[1], im)
            except Exception:  # noqa: BLE001 -- the tile shows its icon
                pass
            done.append(True)

        def landed():
            if not done:
                self.root.after(150, landed)
                return
            sync = getattr(self, "_gce_preset_tiles_sync", None)
            if sync is not None:
                sync()                  # the open Presets panel shows it
        threading.Thread(target=draw, daemon=True, name="HomePicture").start()
        self.root.after(150, landed)

    def _surface_apply_result(self, gen, paths, meta, err):
        """A curved design is drawn on the Scaffold designer: take its picture
        there, while the page is that saved design."""
        super()._surface_apply_result(gen, paths, meta, err)
        if err is None and self._recent_on():
            self._recent_capture_curved()

    def _recent_capture_curved(self):
        name = self._preset_current("scaffold")
        st = self._surface_state()
        if name and st.get("paths") \
                and st.get("gen_done") == self._sf_pv_gen \
                and self.s_collector.get() == "surface" \
                and not self._preset_edited_keys("scaffold"):
            self._recent_draw(("design", name), st["paths"], st["meta"])

    # ------------------------------------------------------------------ #
    # what Home opens
    # ------------------------------------------------------------------ #
    def home_open(self, item):
        """Open one tile. The page asks first when it holds unsaved work."""
        if item["kind"] == "example":
            return self._home_open_starting(item["ref"])
        if item["kind"] == "file":
            if not os.path.isfile(item["ref"]):
                messagebox.showinfo(
                    "File not found",
                    "%s is no longer in\n%s" % (item["name"], item["facts"]))
                return False
            if self._gw_is_file() and os.path.normcase(os.path.abspath(
                    self._gce_doc.get("path") or "")) == \
                    os.path.normcase(item["ref"]):
                self._nav_select("gcode")       # on the page already
                return True
            if not self._gw_confirm_replace("open another file"):
                return False
            self._nav_select("gcode")
            self.in_var.set(item["ref"])
            if not self._gw_open_prepared(item["ref"]):
                self._gw_confirmed = True
                try:
                    self._gce_load_file(item["ref"])
                finally:
                    self._gw_confirmed = False
            return True
        tie = (getattr(self, "_gw_tie", None) or {}).get("name")
        if tie and tie.lower() == item["ref"].lower() \
                and not self._gw_is_file():
            self._home_show_design()   # on the page, with any changes to it
            return True
        if not self._home_load(item["ref"]):
            return False
        self._home_show_design()
        return True

    def _home_load(self, name):
        """Load a design preset by name, the way its row's Load does."""
        idx = self._preset_name_index("scaffold", name)
        st = self._pstores["scaffold"]
        iid = (st.get("parent_iid") or {}).get(idx)
        if st.get("table") is None or not iid:
            self._refresh_preset_list("scaffold", select=idx)
            iid = (st.get("parent_iid") or {}).get(idx)
        table = st.get("table")
        if idx is None or table is None or not iid:
            return False
        table.selection_set(iid)
        table.focus(iid)
        return bool(self._preset_load("scaffold"))

    def _home_open_starting(self, name):
        """Load `name` as a design to start from: tied to no preset."""
        self._recent_quiet = True
        try:
            if not self._home_load(name):
                return False
        finally:
            self._recent_quiet = False
        self._home_untie(name)
        self._home_show_design()
        return True

    def _home_show_design(self):
        self._nav_select("gcode")

    def _home_untie(self, name):
        """The page's design is a starting point, not that preset."""
        idx = self._preset_name_index("scaffold", name) if name else None
        self._gw_tie = None
        self._gw_fresh = True
        self._boot_design_preset = \
            self._pstores["scaffold"]["presets"][idx] \
            if idx is not None else None
        self._gw_label_refresh()

    def home_new(self, mode):
        """New: that collector's default design, untied. The page's own
        untouched starting design is used as it stands."""
        st = self._pstores["scaffold"]
        name = st["defaults"].get(mode if self._is_per_axis(st) else None)
        if name and self._preset_name_index("scaffold", name) is None:
            name = None
        boot = getattr(self, "_boot_design_preset", None)
        if self.s_collector.get() == mode:
            if boot and boot.get("name") == name and not self._gw_is_file() \
                    and getattr(self, "_gw_tie", None) is None \
                    and not self._gw_dirty(fresh=True):
                self._home_show_design()
                return True
            if name:
                return self._home_open_starting(name)
            self._home_show_design()   # no default design: the page's own
            return True
        self._recent_quiet = True
        try:
            self.s_collector.set(mode)
            self._collector_mode_chosen()
        finally:
            self._recent_quiet = False
        if self.s_collector.get() != mode:
            return False                # the unsaved-work question said no
        if name:
            self._home_untie(name)
        self._home_show_design()
        return True


def _facing(paths):
    """The eye (azimuth, elevation) that sees a curved print from its open
    side: a patch on a dome's flank is edge-on from the usual one."""
    pts = np.concatenate([np.asarray(p, float)[:, :3] for p in paths])
    pts = pts[::max(1, len(pts) // 4000)]
    n = np.linalg.svd(pts - pts.mean(axis=0), full_matrices=False)[2][2]
    n = n if n[2] >= 0 else -n
    up = math.degrees(math.asin(min(1.0, float(n[2]))))
    round_ = math.degrees(math.atan2(n[0], -n[1])) if up < 80 else 0.0
    return round_ - 24.0, up - 38.0 if up > 50 else up + 15.0


def picture_of(paths, meta, shot=None):
    """The stored picture of a preview's (paths, meta), PIL RGBA. `shot` is an
    example's own (view, share of the width drawn), see EXAMPLES."""
    tube = "radius" in meta
    view, share = shot or (None, 1.0)
    if view is None and "reproject" in meta:    # a curved collector's print
        view = _facing(paths)
    box = None if tube else meta.get("frame_bbox")
    if box is not None and share < 1.0:
        # a window of the picture's shape, about the middle of the print
        mid = [(box[0][k] + box[1][k]) / 2.0 for k in (0, 1)]
        half = share * (box[1][0] - box[0][0]) / 2.0
        r = (half, half * PIC_SIZE[1] / PIC_SIZE[0])
        box = ([mid[k] - r[k] for k in (0, 1)],
               [mid[k] + r[k] for k in (0, 1)])
    size = tuple(PIC_SCALE * v for v in PIC_SIZE)
    return design_picture.render(
        paths, float(meta.get("fiber_diameter") or 0.02), size, ink=PIC_INK,
        box=box, tube=tube, view=view, thinnest=PIC_SCALE * design_picture.MIN_W)
