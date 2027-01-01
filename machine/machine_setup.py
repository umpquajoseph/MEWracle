"""machine_setup.py -- what is set up on the Machine & collector page, and what
is not. No Tk: the page reads its vars into a plain dict and asks this module.

The page's Checklist section shows every item's status, and the section list
beside it counts the items that are not set (`not_set`). Both read
`setup_steps`. See docs/archive/MACHINE_SETUP_PLAN.md s2 for how the items were
chosen.

`values` is keyed by the page's PERSIST keys (`machine.x_stl`, `rotary.j1_pivot`,
...) because those are the stable names every preset already uses. `defaults`
is the same mapping at the page's factory values; an item whose fields all
still equal them reads "Default" (there is no approving it: change a value, or
leave the ? as the reminder it is).

`mode` is the collector toggle: "plate" (3 axis), "mandrel" (4 axis) or
"surface" (5 axis).
"""
import os
from collections import namedtuple

DONE, MISSING, AUTO, DEFAULT, WAITING, OPTIONAL = (
    "done", "missing", "auto", "default", "waiting", "optional")

#: an item's status in the checklist, in words
WORD = {DONE: "Set", MISSING: "Not set", AUTO: "Found automatically",
        DEFAULT: "Default", WAITING: "Needs its STL first", OPTIONAL: "Optional"}

TIP_AUTO = ("Found automatically from the STL. Pick it by hand if the "
            "simulation looks wrong.")
TIP_DEFAULT = ("Still the value MEWracle starts with. Check it matches your "
               "printer.")
#: A value that came from a SHIPPED example printer preset is a default too: it
#: was measured on somebody else's printer, so "Done" would tell a stranger the
#: lab's numbers are theirs.
TIP_EXAMPLE = ("From the example printer preset that came with the app, not "
               "from your printer. Check it matches your setup.")
TIP_MISSING = "Not set yet."
TIP_OPTIONAL = "Optional. Only needed to see your printer in the simulation."

Item = namedtuple("Item", "key label state tip card")

#: One section of the page: its key, its title and its items, in the order a
#: first print needs them. `for_print` is False for the two sections only the
#: simulation reads.
Step = namedtuple("Step", "key title state items card for_print")

MODES = ("plate", "mandrel", "surface")

#: the kinematics chain is a default-able choice in every mode
_KINEMATICS_KEYS = ("machine.kinematics",)
_PLATE_KEYS = ("plate.shape", "plate.x", "plate.y", "plate.diameter",
               "plate.thickness")
_POSITION_KEYS = ("slide.offset_x", "slide.offset_y")
_ZERO_PLATE_KEYS = ("origin.face", "origin.anchor", "origin.custom")
_ROD_KEYS = ("rotary.rod_length", "rotary.rod_x")
_ZERO_ROD_KEYS = ("rotary.origin_axial", "rotary.origin_radial",
                  "rotary.origin_custom")


def _txt(values, key):
    v = values.get(key, "")
    text = "" if v is None else str(v).strip()
    if key == "origin.gcode_rules" and text == "[]":
        return ""
    return text


def _file_item(key, label, values, pkey, required, file_exists, card):
    path = _txt(values, pkey)
    if not path:
        return Item(key, label, MISSING if required else OPTIONAL,
                    TIP_MISSING if required else TIP_OPTIONAL, card)
    if not file_exists(path):
        # An OPTIONAL model part whose file is not on this computer stays
        # optional: a shipped preset can carry another lab's path, and then
        # "Next: Printhead STL (step 1)" once sent a newcomer after a file the
        # first print does not need, ahead of the collector it does.
        return Item(key, label, MISSING if required else OPTIONAL,
                    "File not found: %s" % os.path.basename(path)
                    + ("" if required else ". " + TIP_OPTIONAL), card)
    return Item(key, label, DONE, "", card)


def _default_item_ex(key, label, values, defaults, pkeys, card,
                     example=None):
    """Default while every field still equals the factory value, or the value
    the loaded example preset (`example`, keyed like `values`) put there."""
    same = all(_txt(values, k) == _txt(defaults, k) for k in pkeys)
    if same:
        return Item(key, label, DEFAULT, TIP_DEFAULT, card)
    if example and all(k in example and _txt(values, k) == _txt(example, k)
                       for k in pkeys):
        return Item(key, label, DEFAULT, TIP_EXAMPLE, card)
    return Item(key, label, DONE, "", card)


def _pick_item(key, label, values, pkey, prereq, prereq_name, card):
    """A calibrator pick stored whole as one "z,x,y" string."""
    if prereq is not None and not prereq:
        return Item(key, label, WAITING,
                    "Load the %s STL first, in Printer model." % prereq_name,
                    card)
    got = _txt(values, pkey)
    ok = len([p for p in got.split(",") if p.strip()]) == 3
    return Item(key, label, DONE if ok else MISSING,
                "" if ok else TIP_MISSING, card)


def _loaded(values, pkey, file_exists):
    path = _txt(values, pkey)
    return bool(path) and file_exists(path)


def step_state(items):
    """The worst item wins: Missing, then Waiting, then Auto / Default. A step
    with nothing but optional items left blank is Optional."""
    states = [i.state for i in items]
    for s in (MISSING, WAITING, AUTO, DEFAULT):
        if s in states:
            return s
    if states and all(s == OPTIONAL for s in states):
        return OPTIONAL
    return DONE


def setup_steps(values, mode, defaults=None, file_exists=os.path.isfile,
                example=None):
    """The sections for `mode`, each with its items. `example` is the field
    values a shipped example printer preset loaded (None when the loaded preset
    is the user's own).

    THE PRINTER MODEL IS OPTIONAL IN EVERY MODE. Its STLs and alignment feed
    only the simulation (`_machine_args`, the player's --machine profile); a
    mandrel's g-code needs its rotary axis letter, not the holder's STL, and
    generates without one. A mandrel item still reads Missing when its file
    IS loaded and its pick is not, because then the simulation would place
    the stage wrongly."""
    if mode not in MODES:
        mode = "plate"
    defaults = defaults or {}

    def _default_item(key, label, values, defaults, pkeys, card):
        return _default_item_ex(key, label, values, defaults, pkeys, card,
                                example)
    flat = mode == "plate"
    head = _loaded(values, "machine.x_stl", file_exists)

    # -- Printer model ------------------------------------------------------- #
    m = "machine"
    s0 = []                     # Motion and limits
    s1 = [_file_item("printhead", "Printhead STL", values, "machine.x_stl",
                     mode == "surface", file_exists, m)]
    if mode == "mandrel":
        s1.append(_file_item("holder", "Mandrel holder STL", values,
                             "machine.z_stl", False, file_exists, m))
    else:
        s1.append(_file_item("bed", "Bed STL", values, "machine.z_stl", False,
                             file_exists, m))
    if mode != "surface" and not head:
        s1.append(Item("kinematics", "How it moves", OPTIONAL, TIP_OPTIONAL, m))
    else:
        s1.append(_default_item("kinematics", "How it moves", values, defaults,
                                _KINEMATICS_KEYS, m))
    if mode == "mandrel":
        s0.append(Item("letter", "Rotary axis letter",
                       DONE if _txt(values, "rotary.word") else MISSING,
                       "" if _txt(values, "rotary.word") else TIP_MISSING,
                       "limits"))
    if mode == "surface":
        for n in (1, 2):
            it = _file_item("joint%d" % n, "Joint %d body" % n, values,
                            "rotary.j%d_stl" % n, True, file_exists, m)
            if it.state == DONE and not (
                    _txt(values, "rotary.j%d_word" % n)
                    and _txt(values, "rotary.j%d_axis" % n)):
                it = it._replace(state=MISSING,
                                 tip="Set the joint's letter and the axis it "
                                     "turns about.")
            s1.append(it)

    # -- Alignment ----------------------------------------------------- #
    c = "calibrate"
    tip_set = all(_txt(values, "machine.tip_" + a) for a in "xyz")
    if not head:
        surface = mode == "surface"
        s2 = [Item("tip", "Nozzle", WAITING if surface else OPTIONAL,
                   "Load the printhead STL first, in Printer model."
                   if surface else TIP_OPTIONAL, c)]
    else:
        s2 = [Item("tip", "Nozzle", DONE if tip_set else AUTO,
                   "" if tip_set else TIP_AUTO, c)]
    datum_set = all(_txt(values, k) for k in ("bed.datum_z", "bed.corner_x",
                                              "bed.corner_y"))
    bed = _loaded(values, "machine.z_stl", file_exists)
    if mode == "plate":
        if not bed:
            s2.append(Item("bed_face", "Bed top face", OPTIONAL, TIP_OPTIONAL,
                           c))
        else:
            s2.append(Item("bed_face", "Bed top face",
                           DONE if datum_set else AUTO,
                           "" if datum_set else TIP_AUTO, c))
    elif mode == "mandrel":
        if not bed:
            s2.append(Item("mandrel_axis", "Mandrel axis", OPTIONAL,
                           TIP_OPTIONAL, c))
        else:
            s2.append(Item("mandrel_axis", "Mandrel axis",
                           DONE if datum_set else MISSING,
                           "" if datum_set else TIP_MISSING, c))
    else:
        for n in (1, 2):
            s2.append(_pick_item(
                "joint%d_axis" % n, "Joint %d axis" % n, values,
                "rotary.j%d_pivot" % n,
                _loaded(values, "rotary.j%d_stl" % n, file_exists),
                "joint %d body" % n, c))

    # -- Collector ----------------------------------------------------- #
    k = "collector"

    def position(label):
        # the offset places the collector under the PRINTER MODEL and reaches
        # nothing else (gui_buildplate._machine_args): with no printhead STL
        # it changes no output, so it is not a thing to check yet
        if not head:
            return Item("position", label, OPTIONAL, TIP_OPTIONAL, k)
        return _default_item("position", label, values, defaults,
                             _POSITION_KEYS, k)
    if mode == "plate":
        s3 = [_default_item("plate", "Plate", values, defaults, _PLATE_KEYS, k),
              position("Position on bed"),
              _default_item("zero_plate", "G-code zero", values, defaults,
                            _ZERO_PLATE_KEYS, k)]
    elif mode == "mandrel":
        s3 = [_default_item("rod", "Mandrel", values, defaults, _ROD_KEYS, k),
              position("Position on axis"),
              _default_item("zero_rod", "G-code zero", values, defaults,
                            _ZERO_ROD_KEYS, k)]
    else:
        j1 = _loaded(values, "rotary.j1_stl", file_exists)
        s3 = [_pick_item("seat", "Collector seat", values, "rotary.j1_seat",
                         j1, "joint 1 body", k),
              _pick_item("zero_pick", "G-code zero", values, "rotary.home",
                         j1, "joint 1 body", k)]

    s4 = [_default_item("gcode_flavor", "Flavor", values, defaults,
                        ("origin.gcode_flavor",), "gcode"),
          _default_item("gcode_blocks", "Header and footer", values, defaults,
                        ("origin.gcode_start", "origin.gcode_end"), "blocks"),
          _default_item("gcode_rules", "Automatic commands", values, defaults,
                        ("origin.gcode_rules",), "scripts")]
    out = [Step("collector", "Collector", step_state(s3), tuple(s3),
                "collector", True),
           Step("gcode", "G-code", step_state(s4), tuple(s4), "gcode", True)]
    if s0:
        out.append(Step("limits", "Motion and limits", step_state(s0),
                        tuple(s0), "limits", True))
    return out + [
        Step("machine", "Printer model", step_state(s1), tuple(s1), "machine",
             False),
        Step("calibrate", "Alignment", step_state(s2), tuple(s2), "calibrate",
             False)]


def not_set(steps, card=None):
    """The labels of the items that must be set and are not, for one section
    or (None) the whole page."""
    return [it.label for st in steps for it in st.items
            if it.state == MISSING and card in (None, it.card)]


def to_check(steps):
    """The labels still holding a default or an automatic answer."""
    return [it.label for st in steps for it in st.items
            if it.state in (AUTO, DEFAULT)]


def card_summary(steps, card):
    """What one section holds in this mode, a line per item with its status:
    the section's tooltip in the list."""
    return "\n".join("%s: %s" % (it.label, WORD[it.state].lower())
                     for st in steps for it in st.items if it.card == card)


def item(steps, key):
    for st in steps:
        for it in st.items:
            if it.key == key:
                return it
    return None
