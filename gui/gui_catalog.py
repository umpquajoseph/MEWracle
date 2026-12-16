#!/usr/bin/env python3
"""gui_catalog.py -- MODERN-UI ONLY: MEWracle's catalog of its settings.

One vocabulary for everything that names a setting or a control from
outside the window: the MCP (`gui_agent`), the activity feed (`gui_feed`)
and anything a client builds on them. A setting is named by its
persist-map key (`gce.s1.stepover`), the same key a preset, Print History
and an autosave hold, and described by:

  label   the words on screen ("Fiber spacing, scaffold 1"), from the
          Ctrl+F finder's index (`gui_finder.index`), mapped to keys
          through each control's Tk variable (and `gui_units`' display
          variables). A key no control names takes its Parameters row's
          label (gce.s<n>.*), a fixed label (`CAT_KEY_LABELS`,
          `CAT_SCAFFOLD_LABELS`), or one made from its name, with `help`
          saying no field shows those words (`x.from_name`).
  unit    the unit the value is held in (the setting's canonical unit,
          `gui_units`), not the unit a field may display.
  where   "Page › Card", as the finder says it.
  x       MEWracle's extras: `computed` for a greyed value the app works
          out (the physics' fiber diameter); `display` for a setting that
          only changes what is on screen (`display_only`), never what is
          generated, saved or sent; `preference` for one that is the app's
          preference or the person's acknowledgement (`preference`), which
          changes neither the design nor any file the app writes.

Settings that share a label get distinct ones (`unique_labels`: the
scaffold, the unit, where each sits), so a label names one setting.

The state is every persist-map key (`_persist_map`) except whole
documents (`CAT_BLOB_KEYS`: the G-code window's edits are commands, not a
setting), values the app derives (`CAT_DERIVED_KEYS`), the legacy Scaffold
designer's own copies of the G-code window's per-scaffold settings
(`designer_copy`), and the G-code window's spare scaffold slots past its
count.

It also names where a control sits (`_cat_panel`: "G-code window ›
Ribbon › Transform", a dialog by its title) and what a control is called
(`_cat_name`), and says which page is up (`_cat_view`). Everything here
reads; nothing writes a Tk variable."""

import re
import tkinter as tk
from tkinter import ttk

import gui_finder
import gui_units


#: settings that only change what is on screen: the preview's and the
#: Calibrate picture's toggles, the viewer colours, which parts of the
#: collector and the printer model are drawn. Choosing one is looking at
#: the design, not changing it. A control that keeps no setting and only
#: changes what is on screen (a Find box, a display quality list) carries
#: `_mew_view_only = True` where it is built.
DISPLAY_PREFIXES = ("pv.", "sw.show_")
DISPLAY_SUFFIXES = (".color",)
DISPLAY_KEYS = frozenset((
    "plate.show", "machine.show", "machine.hide_head",
    "machine.hide_gantry", "machine.hide_bed", "machine.hide_frame",
    "sim.taylor_cone"))

#: the preview toggles under the G-code window's picture: where they sit,
#: and the words that tell its three "Collector" boxes apart
DISPLAY_STRIP = "G-code window › Display"
DISPLAY_STRIP_LABELS = {
    "pv.show_plate_on": "Collector, plate",
    "pv.show_collector": "Collector, mandrel",
}


def display_only(key):
    """True for a setting that only changes what is on screen."""
    return (key.startswith(DISPLAY_PREFIXES) or key.endswith(DISPLAY_SUFFIXES)
            or key in DISPLAY_KEYS)


#: settings that are the app's preferences or the person's
#: acknowledgements, not the design: what Save stops to ask about ("Save,
#: don't ask again" on the Before you save list, or "Ask before Save" on
#: Printer & collector's G-code card). It rides the machine preset, but
#: changes neither the design nor a byte of any file the app writes. A
#: question's own "Don't ask again" box keeps no setting (`gui_prefs`).
PREFERENCE_KEYS = frozenset(("origin.preflight_accepted",))


def preference(key):
    """True for a setting that is a preference or an acknowledgement."""
    return key in PREFERENCE_KEYS


def mark(key, meta):
    """`meta` with x.display set for a display-only setting and
    x.preference for a preference."""
    if not meta:
        return meta
    extra = {}
    if display_only(key):
        extra["display"] = True
    if preference(key):
        extra["preference"] = True
    if not extra:
        return meta
    return dict(meta, x=dict(meta.get("x") or {}, **extra))


#: the inputs whose value is a setting: a click in them is not a command
_INPUT_CLASSES = {"TEntry", "Entry", "TSpinbox", "Spinbox", "TCombobox",
                  "Text", "Listbox", "TScale", "Scale"}
_TYPED_CLASSES = {"TEntry", "Entry", "TSpinbox", "Spinbox", "TCombobox"}
_BUTTON_CLASSES = {"TButton", "Button", "TMenubutton", "Menubutton"}
_TOGGLE_CLASSES = {"TCheckbutton", "Checkbutton", "TRadiobutton",
                   "Radiobutton"}

#: label styles that carry a warning on screen
_WARN_STYLES = {"Warn.TLabel", "BarWarn.TLabel"}
_SCAFFOLD_N = re.compile(r"s(\d+)\.")     # the designer's scaffold N: s2.speed


def like_cells(w):
    """The row of like cells `w` is one of (a measured diameter per line),
    left to right; [] for a control that stands alone. The row is the one
    its maker marked (`_mew_cells`, `gui_calibration._fit_rep_cells`)."""
    cells = getattr(w, "_mew_cells", None)
    return list(cells) if cells and len(cells) > 1 else []


CELL_RE = re.compile(r"^(.*?)\s*#(\d+)\s*$")
#: a measurement table's cell: "label #row" or "label #row.reading"
TABLE_CELL_RE = re.compile(r"^(.*?)\s*#(\d+)(?:\.(\d+))?\s*$")
_FORM_TAG = "_form"                 # gui_form.TAG: what a Form made a widget


def _is_table(w):
    return getattr(w, _FORM_TAG, None) == "table"


def _grid_at(w):
    try:
        info = w.grid_info()
        return int(info["row"]), int(info["column"])
    except (tk.TclError, KeyError, ValueError, TypeError):
        return None


def _caption(table):
    """The caption a Form slotted over `table` (its nearest "colhead"
    label above it), or ""."""
    at = _grid_at(table)
    best, text = None, ""
    try:
        kids = table.master.winfo_children()
    except tk.TclError:
        return ""
    for k in kids:
        if k is table or getattr(k, _FORM_TAG, None) != "colhead":
            continue
        kat = _grid_at(k)
        if kat is None or (at is not None and kat[0] >= at[0]):
            continue
        if best is None or kat[0] > best:
            try:
                best, text = kat[0], " ".join(str(k.cget("text")).split())
            except tk.TclError:
                pass
    return text


def form_tables(table):
    """Every measurement table shown in the form `table` is in, itself
    included, top to bottom."""
    try:
        kids = table.master.winfo_children()
    except tk.TclError:
        return [table]
    tabs = [(_grid_at(k), k) for k in kids if _is_table(k)]
    return [k for at, k in sorted((t for t in tabs if t[0] is not None),
                                  key=lambda t: t[0])] or [table]


def _qualifier(table):
    """A table's own name when its form shows more than one ("Junctions",
    "Walls": Fusion's), from its caption; else ""."""
    if len(form_tables(table)) < 2:
        return ""
    cap = _caption(table)
    return re.split(r"[:,]", cap, maxsplit=1)[0].strip()


def table_columns(table):
    """{column name: [its cells, top to bottom]} of a Calibrate
    measurement table (a frame `gui_form.mark`ed "table", heads marked
    "colhead"), the rows a person sees. A column is named by its head
    ("Commanded R (mm)"); a column of readings headed by a bare number
    (Fiber Ø per line, Midspan sag per reading) by the caption over the
    table and the number, "Fiber Ø (µm) .2", so a cell is "label #row"
    or "caption #row.reading". In a form with two tables each column
    leads with its table's name: "Junctions > Layers N"."""
    heads, cells = {}, {}
    try:
        kids = table.winfo_children()
    except tk.TclError:
        return {}
    for k in kids:
        at = _grid_at(k)
        if at is None:
            continue                     # not shown (a row put away)
        if getattr(k, _FORM_TAG, None) == "colhead":
            try:
                heads[at[1]] = " ".join(str(k.cget("text")).split())
            except tk.TclError:
                pass
        elif k.winfo_class() in _TYPED_CLASSES:
            cells.setdefault(at[1], []).append((at[0], k))
    # "Fiber Ø (µm): one cell per line on that temperature's slide"
    caption = _caption(table).split(":")[0].strip()
    qual = _qualifier(table)
    out = {}
    for col, rows in cells.items():
        head = heads.get(col, "")
        if not head:
            continue
        name = ("%s .%s" % (caption, head)) if head.isdigit() and caption \
            else head
        if qual:
            name = "%s > %s" % (qual, name)
        out[name] = [w for _r, w in sorted(rows, key=lambda rw: rw[0])]
    return out


#: a row's own button drawn as a glyph, by what it does
_ROW_GLYPHS = {"−": "Remove row", "-": "Remove row", "×": "Remove row",
               "✕": "Remove row"}


def table_buttons(table):
    """{name: [its buttons, top to bottom]}: a measurement table's buttons
    that act on their own row (Jet lag's and Fusion's "−"), pressed as
    "Remove row #n"."""
    out = {}
    try:
        kids = table.winfo_children()
    except tk.TclError:
        return {}
    rows = {}
    for k in kids:
        at = _grid_at(k)
        if at is None or k.winfo_class() not in _BUTTON_CLASSES:
            continue
        try:
            text = " ".join(str(k.cget("text")).split())
        except tk.TclError:
            continue
        rows.setdefault(_ROW_GLYPHS.get(text, text), []).append((at[0], k))
    qual = _qualifier(table)
    for name, col in rows.items():
        if qual:
            name = "%s > %s" % (qual, name)
        out[name] = [w for _r, w in sorted(col, key=lambda rw: rw[0])]
    return out


def table_cell(w):
    """(label, row, reading) naming Entry `w` of a measurement table, as
    change_settings takes it back ("Commanded R (mm) #3", "Fiber Ø (µm)
    #2.4"), or None for a control in no table."""
    table = getattr(w, "master", None)
    if table is None or not _is_table(table):
        return None
    for name, col in table_columns(table).items():
        if any(c is w for c in col):
            row = next(i for i, c in enumerate(col, 1) if c is w)
            label, dot, reading = name.rpartition(" .")
            if dot and reading.isdigit():
                return label, row, int(reading)
            return name, row, None
    return None


def table_cell_label(label, row, reading):
    return ("%s #%d.%d" % (label, row, reading) if reading
            else "%s #%d" % (label, row))


def control_name(hits, w):
    """A control that keeps no setting, named as change_settings takes it:
    (name, label, where, cell) from the Ctrl+F finder's hit for it; `cell`
    (1, 2, ...) and " #n" in the name when it is one of a row of like cells
    that share one label, " #row" or " #row.reading" when it is a cell of
    a measurement table (`table_cell`). None when the finder has no hit
    for it."""
    tc = table_cell(w)
    if tc is not None:
        form = {str(t) for t in form_tables(w.master)}
        h = next((h for h in hits
                  if str(getattr(h.widget, "master", "")) in form), None)
        if h is not None:
            label = table_cell_label(*tc)
            return "%s @ %s" % (label, h.where), tc[0], h.where, tc[1]
    cells = like_cells(w)
    # the finder indexes a row by one of its cells; any of them names it
    row = [h for h in hits if h.widget is w] + [
        h for h in hits if any(h.widget is c for c in cells)]
    if not row:
        return None
    h = row[0]
    cell = next(i for i, c in enumerate(cells, 1) if c is w) if cells else None
    label = h.label if cell is None else "%s #%d" % (h.label, cell)
    return "%s @ %s" % (label, h.where), h.label, h.where, cell


def unnamed(cat, key):
    """True for a setting with no label of the app's own words: none at
    all, or one made from its name (`_cat_label_from_name`), which the
    field that sets it replaces when it is used."""
    meta = cat.get(key)
    return meta is None or bool((meta.get("x") or {}).get("from_name"))


def unique_labels(cat, only=None):
    """Give settings that share a label distinct ones, in place; returns
    {key: meta} for each label changed. Settings may change only when in
    `only` (default: all), so a label already written into the log stays.

    A shared label reads as one setting in a step log ("Print speed" in
    mm/min and in × CTS; "Sag solver" of the G-code window and of the
    designer). Told apart, in order, by: the designer's scaffold number;
    the unit, when units differ; the shallowest part of where each sits
    that no other in the group shares; and last, the setting's name."""
    quals = {}

    def label(k):
        m = cat[k]
        q = quals.get(k)
        return "%s (%s)" % (m["label"], ", ".join(q)) if q else m["label"]

    def groups():
        g = {}
        for k, m in cat.items():
            if m.get("label"):
                g.setdefault(label(k), []).append(k)
        return [ks for ks in g.values() if len(ks) > 1
                and (only is None or any(k in only for k in ks))]

    def free(ks):
        return [k for k in ks if only is None or k in only]

    for ks in groups():
        for k in free(ks):
            n = _SCAFFOLD_N.match(k)
            if n and "scaffold" not in cat[k]["label"]:
                cat[k] = dict(cat[k], label="%s, scaffold %s" % (
                    cat[k]["label"], n.group(1)))
                quals.setdefault(k, [])
    for ks in groups():
        if len({cat[k].get("unit") or "" for k in ks}) > 1:
            for k in free(ks):
                if cat[k].get("unit"):
                    quals.setdefault(k, []).append(cat[k]["unit"])
    for _round in range(8):
        moved = False
        for ks in groups():
            parts = {k: [p.strip() for p in str(cat[k].get("where") or "")
                         .split("›")] for k in ks}
            for d in range(max(len(v) for v in parts.values())):
                vals = {k: parts[k][d] if d < len(parts[k]) else ""
                        for k in ks}
                seen = {}
                for v in vals.values():
                    seen[v] = seen.get(v, 0) + 1
                lone = [k for k in free(ks) if vals[k] and seen[vals[k]] == 1]
                if lone:
                    for k in lone:
                        quals.setdefault(k, []).append(vals[k])
                    moved = True
                    break
        if not moved:
            break
    for ks in groups():
        for k in free(ks):
            quals.setdefault(k, []).append(k)
    out = {}
    for k in quals:
        new = label(k)
        cat[k] = dict(cat[k], label=new)
        out[k] = cat[k]
    return out


def _tool_of(w):
    """The ribbon ToolButton `w` is part of (gui_gcode_cad), or None."""
    p = w
    for _ in range(3):
        if p is None:
            break
        if hasattr(p, "_cmd") and hasattr(p, "_menu") and hasattr(p, "_text"):
            return p
        p = getattr(p, "master", None)
    return None

#: the Scaffold designer's settings (s.*, s2.* ...; s.count)
_DESIGNER_KEY = re.compile(r"s\d*\.")

#: the G-code window's per-scaffold settings, with the scaffold's number
_GCE_SLOT = re.compile(r"gce\.s(\d+)\.")


def designer_copy(key, pmap):
    """True for the Scaffold designer's own copy of a per-scaffold setting
    (s.diameter, s3.speed; its scaffold count). The modern UI designs on the
    G-code window, which keeps its own copies (gce.s<n>.*); the designer is
    a legacy page out of the recorded design, and its copies change only as
    the app re-derives them (a Calibrate Apply recomputes every fiber
    diameter). Settings the two share (s.collector, s.stab_*, s.sag_*: no
    page copy) stay."""
    if key == "s.count":
        return True
    m = re.match(r"s(\d*)\.(.+)$", key)
    if m is None:
        return False
    # scaffolds 2.. exist only per scaffold; scaffold 1's keys (s.*) are
    # partly the shared ones
    return bool(m.group(1)) or "gce.s1." + m.group(2) in pmap


def _cell_label(w, near):
    """A field in a table (Layer angles' rows, Wave's points) has only its
    row's number beside it ("2:", "Pt 1:"): name it by its column's
    heading too ("Angle°, row 2"). Any other field keeps `near`."""
    row_only = sum(ch.isalpha() for ch in near) < 2 or \
        re.match(r"^\w{0,3}\s*\d+:?$", near.strip())
    if not row_only:
        return near
    try:
        if w.winfo_manager() != "grid":
            return near
        info = w.grid_info()
        col, row = int(info["column"]), int(info["row"])
        head = None
        for s in w.master.grid_slaves(column=col):
            if s.winfo_class() not in ("TLabel", "Label"):
                continue
            r = int(s.grid_info()["row"])
            t = _one_line(str(s.cget("text"))).rstrip(":")
            if r < row and sum(ch.isalpha() for ch in t) >= 2 and (
                    head is None or r > head[0]):
                head = (r, t)
    except (tk.TclError, ValueError, KeyError):
        return near
    if head is None:
        return near
    which = near.strip().rstrip(":")
    if which.isdigit():
        which = "row " + which
    return "%s, %s" % (head[1], which) if which else head[1]


def _row_name(tree, iid):
    """A tree row's own words: its text before the gap that leads to its
    line range ("Layer 1      21–224" -> "Layer 1"), or its first cells."""
    import re
    text = str(tree.item(iid, "text") or "").strip()
    if not text:
        text = " ".join(str(v) for v in (tree.item(iid, "values") or ())[:2])
    return re.split(r"\s{3,}|\t", text.strip())[0]


def _one_line(text):
    return " ".join(str(text or "").split()).replace(" ▾", "").strip()


def _split_unit(label):
    """("Print speed", "mm/min") from "Print speed (mm/min)"."""
    label = (label or "").strip().rstrip(":").strip()
    text, unit = gui_units.split_label(label, None)
    if unit:
        return text.strip().rstrip(":").strip(), unit
    import re
    m = re.search(r"\s*\(([^()]{1,12})\)\s*$", label or "")
    if m and not any(c.isdigit() for c in m.group(1)):
        return label[:m.start()].strip(), m.group(1)
    return (label or "").strip(), ""


def _disabled(w):
    try:
        if hasattr(w, "instate"):
            return bool(w.instate(["disabled"]))
        return str(w.cget("state")) == "disabled"
    except (tk.TclError, AttributeError):
        return False


class _CatalogMixin:
    """MEWracle's catalog: its settings and controls by name, label, unit
    and place. `catalog_now()` is the entry point; the rest is how it is
    read off the live window."""

    # ------------------------------------------------------------------ #
    # the catalog, kept
    # ------------------------------------------------------------------ #
    def catalog_now(self, fresh=False):
        """(state, catalog): every persisted setting's value, and its
        {label, unit, where, help?, x?}. The catalog is read off the window
        once (`_cat_index`) and kept; settings that appear later (a scaffold
        added) are named as they appear (`_cat_learn_keys`). `fresh` reads
        the window again (a page built since has its own labels)."""
        if fresh or getattr(self, "_cat_catalog", None) is None:
            self._cat_state(fresh=True)
            old = getattr(self, "_cat_catalog", None)
            cat, feats = self._cat_index()
            self._cat_features = feats
            if old is not None:
                moved = {k: m for k, m in cat.items() if old.get(k) != m}
                if moved:
                    self._cat_described(moved)
        state = self._cat_state()
        cat = self._cat_catalog
        for k in state:
            if k not in cat:
                meta = self._cat_label_for(k)
                if meta:
                    cat[k] = meta
        return state, dict(cat)

    def _cat_described(self, metas):
        """Labels named or renamed after the catalog was first read
        ({key: meta}). Nothing here; the activity feed reports them."""

    def catalog_label(self, key):
        """{label, unit, where} of one setting, or {}."""
        cat = getattr(self, "_cat_catalog", None)
        if cat is None:
            _state, cat = self.catalog_now()
        return dict(cat.get(key) or {})

    # ------------------------------------------------------------------ #
    # the names: the finder's index
    # ------------------------------------------------------------------ #
    def _cat_index(self):
        """catalog {key: {label, unit, group}} and features [{id, label,
        ...}] from the Ctrl+F finder's index; also the maps the click and
        panel names are read from."""
        try:
            hits = gui_finder.index(self)
        except Exception:  # noqa: BLE001
            hits = []
        pmap = self._cat_pmap or {}
        var2key = {}
        for k, v in pmap.items():
            try:
                var2key[str(v)] = k
            except Exception:  # noqa: BLE001
                pass
        units = {}
        for b in getattr(gui_units, "_bindings", ()):
            try:
                units[str(b.var)] = b.canonical
            except Exception:  # noqa: BLE001
                pass
        self._cat_var2key = var2key
        self._cat_byw = {}
        self._cat_trails = {}
        catalog, features = {}, []

        def key_of(w):
            # a few settings persist the widget itself, not a variable
            # (scaffold 1's layer-rotation combobox): its path is the key
            if str(w) in var2key:
                return var2key[str(w)], str(w)
            names = []
            for opt in ("textvariable", "variable"):
                try:
                    n = str(w.cget(opt))
                except (tk.TclError, AttributeError):
                    continue
                if n:
                    names.append(n)
            var = getattr(w, "_var", None)
            if var is not None:
                names.append(str(var))
            for n in names:
                canon = gui_units.canonical_name(n)
                if canon in var2key:
                    return var2key[canon], canon
            return None, None

        for h in hits:
            w = h.widget
            if w is None:
                continue
            path = str(w)
            self._cat_byw.setdefault(path, h)
            for anc in (getattr(w, "master", None),):
                if anc is not None:
                    self._cat_trails.setdefault(str(anc), h.where)
            key, canon = key_of(w)
            # the schema's feature keys; MEWracle's own go under "x"
            feat = {"id": key or "%s/%s" % (h.where, h.label),
                    "label": h.label, "where": h.where,
                    "x": {"kind": h.kind}}
            if h.aliases:
                feat["keywords"] = [str(a) for a in h.aliases]
            if h.blocked:
                feat["x"]["needs"] = str(h.blocked)
            features.append(feat)
            if key is None or key in catalog:
                continue
            label = h.label
            try:
                if w.winfo_class() in ("TRadiobutton", "Radiobutton"):
                    label = gui_finder._nearest_label(w) or label
            except tk.TclError:
                pass
            label, unit = _split_unit(label)
            catalog[key] = {"label": label, "unit": units.get(canon) or unit,
                            "where": h.where}
            if h.blocked is None and _disabled(w):
                # greyed with no switch to free it: the app works it out
                # (the physics' fiber diameter), so a change to it is the
                # app's, following whatever drove it
                catalog[key]["x"] = {"computed": True}
        # keys no indexed control names: the nearest caption to any widget
        # bound to them (a hidden subtree, scaffold 2..5's copies)
        missing = set(pmap) - set(catalog)
        self._cat_warn_labels = []
        todo = [self.root]
        seen = 0
        while todo and seen < 40000:
            w = todo.pop()
            seen += 1
            try:
                kids = w.winfo_children()
                cls = w.winfo_class()
            except tk.TclError:
                continue
            todo.extend(kids)
            if cls == "TLabel":
                try:
                    if str(w.cget("style")) in _WARN_STYLES:
                        self._cat_warn_labels.append(w)
                except tk.TclError:
                    pass
            if not missing:
                continue
            key, canon = key_of(w)
            if key in missing:
                # (an entry's "text" is Tk's abbreviation of -textvariable:
                # its variable's name, never a label)
                label = (gui_finder._widget_text(w)
                         if cls not in _INPUT_CLASSES else "") or \
                    gui_finder._nearest_label(w)
                if label and label.startswith("PY_VAR"):
                    label = ""
                if label:
                    label, unit = _split_unit(label)
                    catalog[key] = {"label": label,
                                    "unit": units.get(canon) or unit,
                                    "where": self._cat_panel(w)}
                    missing.discard(key)
        # the G-code window's per-scaffold keys, by their Parameters row
        self._cat_catalog = catalog
        for key in list(missing):
            meta = self._cat_label_for(key)
            if meta:
                catalog[key] = meta
        self._cat_display_strip(catalog, var2key)
        for key in catalog:
            catalog[key] = mark(key, catalog[key])
        unique_labels(catalog)
        return catalog, features

    def _cat_display_strip(self, catalog, var2key):
        """The preview toggles under the G-code window's picture are the
        designer's own variables, and the finder indexes them only on the
        Scaffold designer: name each by the place it is used."""
        todo = [w for w in (getattr(self, "_gce_disp", None),) if w is not None]
        while todo:
            w = todo.pop()
            try:
                todo.extend(w.winfo_children())
                if w.winfo_class() not in _TOGGLE_CLASSES:
                    continue
                key = var2key.get(str(w.cget("variable")))
                text = _one_line(w.cget("text"))
            except tk.TclError:
                continue
            if key and display_only(key) and text:
                catalog[key] = {
                    "label": DISPLAY_STRIP_LABELS.get(key, text), "unit": "",
                    "where": DISPLAY_STRIP}

    def _cat_page(self, w):
        """(page id, page label) of the page `w` is on, or (None, None)."""
        p = w
        pid_of = getattr(self, "_nav_pid_of", {})
        while p is not None:
            pid = pid_of.get(str(p))
            if pid is not None:
                if pid == "gcode" and getattr(self, "_cal_on", False):
                    return "calibration", self._cat_page_label("calibration")
                return pid, self._cat_page_label(pid)
            p = getattr(p, "master", None)
        return None, None

    def _cat_page_label(self, pid):
        labels = getattr(self, "_page_labels", {})
        if pid == "calibration":
            return labels.get("calibration", "Calibrate")
        return labels.get(pid, pid)

    def _cat_panel(self, w):
        """A stable, human name for the panel or menu `w` sits in."""
        try:
            top = w.winfo_toplevel()
        except (tk.TclError, AttributeError):
            return "window"
        if top is not self.root:
            try:
                title = top.title()
            except tk.TclError:
                title = ""
            return "Window › " + (title or top.winfo_class())
        path = str(w)
        strip = getattr(self, "_gce_disp", None)
        if strip is not None and path.startswith(str(strip) + "."):
            return DISPLAY_STRIP
        for attr, name in (("_nav_row", "Top row"),
                           ("_shell_bar", "Bottom bar")):
            bar = getattr(self, attr, None)
            if bar is not None and (path == str(bar)
                                    or path.startswith(str(bar) + ".")):
                return name
        _pid, page = self._cat_page(w)
        if w is getattr(self, "_gce_tree", None):
            return "%s › Browser" % (page or "window")
        if self._cat_is_picture(w):
            return page or "window"
        # a ribbon group (gui_gcode_cad.ribbon_group), or a panel floating
        # over the picture, by its own title
        p = w
        for _ in range(40):
            if p is None or p is self.root:
                break
            rg = getattr(p, "_rg", None)
            if isinstance(rg, dict) and rg.get("title"):
                return "%s › Ribbon › %s" % (page or "window", rg["title"])
            gcp = getattr(self, "_gcp", None)
            if isinstance(gcp, dict) and p is gcp.get("box"):
                return "%s › %s" % (page or "window", "Layer parameters"
                                    if gcp.get("mode") == "layer"
                                    else "Parameters")
            if p is getattr(self, "_gce_form", None):
                title = str(getattr(self, "_gce_form_title", "") or "")
                return "%s › %s" % (page or "window",
                                    title.split(" · ")[0] or "Edit")
            try:
                placed = p.winfo_manager() == "place"
            except tk.TclError:
                placed = False
            if placed:
                title = self._cat_title_in(p)
                if title:
                    return "%s › %s" % (page or "window", title)
            p = getattr(p, "master", None)
        p = w
        for _ in range(8):
            if p is None:
                break
            where = self._cat_trails.get(str(p))
            if where:
                return where
            p = getattr(p, "master", None)
        return page or "window"

    @staticmethod
    def _cat_title_in(box):
        """The section title a floating panel shows (a MewSection label
        within its top three levels, with words in it), or ""."""
        todo = [(box, 0)]
        while todo:
            w, depth = todo.pop(0)
            try:
                if depth < 3:
                    todo.extend((c, depth + 1) for c in w.winfo_children())
                if w.winfo_class() in ("TLabel", "Label") and \
                        "MewSection" in str(w.cget("font")):
                    text = _one_line(w.cget("text"))
                    if any(ch.isalpha() for ch in text):
                        return text.split(" · ")[0]
            except tk.TclError:
                continue
        return ""

    def _cat_name(self, w):
        """(label, where, hit or None) for the control `w` is part of."""
        tool = _tool_of(w)
        if tool is not None:             # a ribbon tool: its caption
            try:
                return (_one_line(tool._text.cget("text")),
                        self._cat_panel(tool), None)
            except tk.TclError:
                pass
        if w is getattr(self, "_sum_box", None) or getattr(
                w, "master", None) is getattr(self, "_sum_box", None):
            return "Design summary", "Top row", None
        for btn in (getattr(self, "_nav_btns", None) or {}).values():
            # a top-row button by its own words ("Design"), which press
            # takes back, not the page's name ("G-code window")
            if w is btn or str(w).startswith(str(btn) + "."):
                try:
                    text = _one_line(gui_finder._widget_text(btn) or "")
                except (tk.TclError, AttributeError):
                    text = ""
                if text:
                    return text, "Top row", None
                break
        if w is getattr(self, "_gce_tree", None):
            return "Browser", self._cat_panel(w), None
        icon = getattr(w, "_icon", None)
        if icon and hasattr(w, "_icon_px"):   # a glyph button: Undo, Redo
            return (str(icon).replace("_", " ").capitalize(),
                    self._cat_panel(w), None)
        if isinstance(w, ttk.Treeview):        # a list: its first heading
            try:
                head = str(w.heading("#0", "text") or "").strip()
                if not head and w["columns"]:
                    head = str(w.heading(w["columns"][0], "text")).strip()
                if head:
                    return "%s list" % head, self._cat_panel(w), None
            except (tk.TclError, IndexError):
                pass
        p = w
        for _ in range(4):
            if p is None:
                break
            h = getattr(self, "_cat_byw", {}).get(str(p))
            if h is not None and p is not w:
                try:          # a card's title, yes; a whole panel's, no
                    if len(p.winfo_children()) > 4:
                        h = None
                except tk.TclError:
                    h = None
            if h is not None:
                body = getattr(h.widget, "body", None)
                inside = body is not None and (
                    str(w) == str(body) or str(w).startswith(str(body) + "."))
                if not inside:
                    return h.label, h.where, h
            p = getattr(p, "master", None)
        try:
            cls = w.winfo_class()
            # (an entry's "text" is its -textvariable's name, PY_VAR12)
            text = gui_finder._widget_text(w) if cls not in _INPUT_CLASSES \
                else ""
            if text and text.startswith("PY_VAR"):
                text = ""
            if not text and cls not in _BUTTON_CLASSES:
                text = _cell_label(w, gui_finder._nearest_label(w) or "")
        except (tk.TclError, AttributeError):
            text = ""
        return text, self._cat_panel(w), None

    # ------------------------------------------------------------------ #
    # the state
    # ------------------------------------------------------------------ #
    _cat_pmap = None

    #: persisted values that are a whole structure (the G-code window's
    #: edits as JSON, its subsections): recorded as commands, one per edit
    #: (gui_feed_gcode), not as one setting holding a document
    CAT_BLOB_KEYS = frozenset(("gce.document", "gce.subsections"))

    #: persisted values the app works out from others, never typed.
    #: Recorded, they would read as changes nobody made.
    CAT_DERIVED_KEYS = frozenset()

    #: how many scaffolds a design has (the G-code window's, the designer's)
    CAT_COUNT_KEYS = ("gce.count", "s.count")

    #: a setting that mirrors another: {mirror: the one it follows}
    CAT_MIRRORS = {"sw.cal_tab": "sw.kind"}

    #: a scaffold's setting the app works out from another of the same
    #: scaffold, by the last part of their keys: {worked out: from}. A
    #: custom outline sets Width and Length to its bounding box
    #: (`_sync_shape_bbox`), in the G-code window (gce.s1.*) and the
    #: designer (s.*) alike.
    CAT_WORKED_OUT = {"width": "shape_polygon", "height": "shape_polygon"}

    def _cat_state(self, fresh=False):
        """Every persisted setting, {key: value} as the presets hold it."""
        # Inside the G-code window's scopes the designer's own attributes
        # point at the page's variables for a moment (gui_gcode_twodesigns
        # `_gce_page_scope` / `_gce_preset_scope`): a map built there read
        # the page as the designer. The map holds the variables themselves,
        # so one built outside reads right inside.
        scoped = getattr(self, "_gce_in_page_scope", False) or \
            getattr(self, "_gce_in_preset_scope", False)
        if self._cat_pmap is None or (not scoped and (
                fresh or self._cat_pmap_stale())):
            pmap = self._persist_map()
            self._cat_pmap = {k: v for k, v in pmap.items()
                              if k not in self.CAT_BLOB_KEYS
                              and k not in self.CAT_DERIVED_KEYS
                              and not designer_copy(k, pmap)}
            self._cat_pmap_n = self._cat_pmap_count()
            self._cat_learn_keys()
        out = {}
        # the G-code window keeps settings for scaffolds its design does not
        # have (slots 2.. while it has one): not in the design, so not in
        # the record; they come in with New scaffold, following the count
        try:
            have = int(self._cat_pmap["gce.count"].get())
        except Exception:  # noqa: BLE001
            have = None
        for k, v in self._cat_pmap.items():
            if have is not None:
                n = _GCE_SLOT.match(k)
                if n and int(n.group(1)) > have:
                    continue
            try:
                out[k] = v.get()
            except Exception:  # noqa: BLE001 -- a numeric field mid-edit
                try:
                    out[k] = self.root.globalgetvar(str(v))
                except Exception:  # noqa: BLE001
                    out[k] = None
        if scoped:
            # the designer's own variables carry the page's design for the
            # scope's length and get theirs back after: not a change of the
            # designer's, so its settings read as last committed
            last = getattr(self, "_cat_last_state", None) or {}
            for k in out:
                if _DESIGNER_KEY.match(k) and k in last:
                    out[k] = last[k]
        else:
            self._cat_last_state = out
        return out

    def _cat_pmap_count(self):
        """How many scaffolds have settings: the G-code window's grows with
        New scaffold, and each new one brings keys of its own."""
        return (len(getattr(self, "gce_scaf_vars", ()) or ()),
                len(getattr(self, "scaf_vars", ()) or ()))

    def _cat_pmap_stale(self):
        return getattr(self, "_cat_pmap_n", None) != self._cat_pmap_count()

    def _cat_learn_keys(self):
        """Keys the catalog does not name yet (a scaffold added since it was
        built): their variable joins the click map, and their labels are
        announced (`_cat_described`)."""
        var2key = getattr(self, "_cat_var2key", None)
        cat = getattr(self, "_cat_catalog", None)
        if var2key is None or cat is None:
            return
        for k, v in self._cat_pmap.items():
            try:
                var2key.setdefault(str(v), k)
            except Exception:  # noqa: BLE001
                pass
        new = {}
        for k in self._cat_pmap:
            if k not in cat:
                meta = self._cat_label_for(k)
                if meta:
                    new[k] = meta
        if new:
            cat.update(new)
            new.update(unique_labels(cat, only=set(new)))
            self._cat_described(new)

    def _cat_label_for(self, key):
        """`_cat_label_row`, with a display-only setting or a preference
        marked."""
        return mark(key, self._cat_label_row(key))

    def _cat_label_row(self, key):
        """{label, unit, where} for a key no control named at Start. The
        G-code window's per-scaffold keys (gce.s<n>.<k>) take the label of
        their row in its Parameters table, or of the same setting in the
        Scaffold designer, with the scaffold's number."""
        if key in self.CAT_COUNT_KEYS:
            return {"label": "Scaffolds", "unit": "",
                    "where": "G-code window" if key.startswith("gce.")
                    else "Scaffold designer"}
        fixed = self.CAT_KEY_LABELS.get(key)
        if fixed is not None:
            return {"label": fixed[0], "unit": "", "where": fixed[1]}
        m = re.match(r"gce\.s(\d+)\.(.+)$", key) or \
            re.match(r"s(\d+)\.(.+)$", key)
        if m is None:
            return self._cat_label_from_name(key)
        n, k = int(m.group(1)), m.group(2)
        rows = getattr(self, "_cat_param_rows", None)
        if rows is None:
            rows = self._cat_param_rows = {}
            try:
                import gui_gcode_params as gp
                used = {}
                # (the Layer parameters view's rows last: its "Spacing where
                # it ends" and "Grade direction" are on no other table)
                for r in tuple(gp.PARAM_ROWS) + tuple(gp.TUBE_PARAM_ROWS) \
                        + tuple(getattr(gp, "LAYER_ROWS", ())):
                    var = getattr(gp, "_TUBE_VAR", {}).get(r[2], r[2])
                    if var in rows:
                        continue
                    label = r[1]
                    # one row, two variables (Print speed in mm/min or
                    # × CTS): the second says its unit
                    if used.get(label, var) != var and r[3]:
                        label = "%s (%s)" % (label, r[3])
                    used.setdefault(r[1], var)
                    rows[var] = (label, r[3])
            except Exception:  # noqa: BLE001
                pass
        cat = getattr(self, "_cat_catalog", {})
        label, unit = rows.get(k, (None, ""))
        where = "G-code window › Parameters" if key.startswith("gce.") \
            else "Scaffold designer"
        if label is None:
            base = cat.get("s." + k) or {}
            label, unit = base.get("label"), base.get("unit", "")
        if label is None:
            label = self.CAT_SCAFFOLD_LABELS.get(k)
        if label is None:
            meta = self._cat_label_from_name(key)
            meta["label"] = "%s, scaffold %d" % (meta["label"], n)
            meta["where"] = where
            return meta
        return {"label": "%s, scaffold %d" % (label, n), "unit": unit or "",
                "where": where}

    #: per-scaffold settings no table row names, in the words of the place
    #: that edits them (the Layer angles table's title and columns, the
    #: Layer parameters view)
    CAT_SCAFFOLD_LABELS = {
        "angle_pattern": "Layer angles",
        "angle_stepover_pattern": "Layer angles: Spacing",
        "angle_offset_pattern": "Layer angles: Offset",
        "layer_overrides": "Layer parameters",
        "m_layer_overrides": "Layer parameters (tube)",
    }

    #: settings outside the scaffolds that no control names, by the words
    #: of the control that sets them
    CAT_KEY_LABELS = {
        "sw.kind": ("Calibration type", "Calibrate › Ribbon › Calibrate"),
        "sw.cal_tab": ("Calibration type (its page)", "Calibrate"),
        # (Apply writes it, with the value it applied: named after the act
        # it would read "Apply", which is the press, not the setting)
        "cal.measured": ("Values Calibrate applied", "Physics › Calibration"),
        # (the box "Ask before Save ..." and the Before you save list's
        # "Save, don't ask again" both set it; its words as a preset's
        # changes list them, `gui_presets`)
        "origin.preflight_accepted": ("Save does not ask about",
                                      "Printer & collector › G-code"),
    }

    #: where each settings family lives, for a label made from a name
    CAT_KEY_AREAS = (
        ("gce.", "G-code window"), ("sw.", "Calibrate"),
        ("cal.", "Physics › Calibration"), ("origin.", "Setup › G-code"),
        ("rotary.", "Setup › Rotary axes"), ("pv.", "Preview"),
        ("m.", "Scaffold designer › Mandrel"), ("g.", "G-code to STL"),
        ("s", "Scaffold designer"))

    def _cat_label_from_name(self, key):
        """A label made from a setting's name, for one no control, table
        row or known place names: its help says so, so a reader does not
        look for those words on screen."""
        words = key.rsplit(".", 1)[-1].replace("_", " ").strip()
        where = next((w for pre, w in self.CAT_KEY_AREAS
                      if key.startswith(pre)), "")
        return {"label": (words[:1].upper() + words[1:]) or key, "unit": "",
                "where": where,
                "help": "No field shows this setting; this label is made "
                        "from its name (%s)." % key,
                "x": {"from_name": True}}

    def _cat_control(self, w, label=None):
        """A control as the feed and the MCP name it: {id, label, panel}."""
        name, where, _h = self._cat_name(w)
        key = self._cat_var2key.get(str(w))   # a widget persisted as itself
        try:
            for opt in ("textvariable", "variable"):
                n = str(w.cget(opt)) if key is None else ""
                if n:
                    key = self._cat_var2key.get(gui_units.canonical_name(n))
                    if key:
                        break
        except (tk.TclError, AttributeError):
            pass
        label = label or name or ""
        panel = self._cat_panel(w)
        return {"id": key or ("%s › %s" % (panel, label) if label
                              else str(w)),
                "label": label, "panel": panel}

    def _cat_is_picture(self, w):
        for p in getattr(self, "_embed_panels", {}).values():
            if w is getattr(p, "viewport", None):
                return True
        for name in ("_gce_pv_panel", "_pv_panel"):
            p = getattr(self, name, None)
            host = getattr(p, "_host", None)
            if host is not None and (w is host or str(w).startswith(
                    str(host) + ".")):
                return True
        return False

    # -- views ---------------------------------------------------------------- #
    def _cat_view(self):
        """(view id, its label): the page on top; Calibrate for the CAD page
        in Calibrate mode."""
        try:
            pid = self._nav_pid_of.get(self.nb.select())
        except (AttributeError, tk.TclError):
            pid = None
        if pid == "gcode" and getattr(self, "_cal_on", False):
            pid = "calibration"
        return pid or "window", self._cat_page_label(pid)

    def _cat_panel3d(self, view):
        """The in-process 3-D picture a view shows, if it has drawn."""
        name = {"gcode": "_gce_pv_panel", "calibration": "_gce_pv_panel",
                "scaffold": "_pv_panel"}.get(view)
        p = getattr(self, name, None) if name else None
        if p is None or getattr(p, "_win", None) is None \
                or getattr(p, "_ren", None) is None:
            return None
        return p

    @staticmethod
    def _cat_drawn(panel):
        """The picture shows the print: its fiber mapper has geometry (on
        a first visit the window exists before the design lands)."""
        try:
            data = panel._mapper.GetInput()
            return data is not None and data.GetNumberOfPoints() > 0
        except Exception:  # noqa: BLE001 -- cannot tell: take it as drawn
            return True

    def _cat_viewer_shown(self):
        """The embedded viewer on screen, running, or None."""
        for p in getattr(self, "_embed_panels", {}).values():
            try:
                s = p.session
                if s is not None and s.alive() and p.viewport.shown():
                    return p
            except (AttributeError, tk.TclError):
                continue
        return None
