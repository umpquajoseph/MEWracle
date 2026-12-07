#!/usr/bin/env python3
"""gui_fiber_target.py -- MODERN-UI ONLY: Fiber target, the process settings
that make the fiber a researcher asks for.

A researcher starts from the scaffold they want ("15 um fibers"), not from
machine settings. The panel runs the app's own physics backwards
(`mew_target`, which bisects `MEWModel.solve` itself) and draws it as ONE
chart:

  * **The window.** A min and a max for pressure, melt temperature and
    speed: the settings the researcher is willing to print at. Blank is the
    printer's process limit (shown grey in the field), so the window starts
    as the whole printer; min equal to max pins a setting. A bound past the
    printer's limit is cut back to it, with a note.
  * **Lines** (Temperature / Pressure / Speed, temperature by default): which
    setting is held on each line. Holding one, the other two that give the
    target form a line (`mew_target.AXES`): temperature lines are speed (x)
    by pressure (y), straight through the origin with the shipped laws;
    pressure lines are speed by temperature; speed lines are temperature by
    pressure. The lines are round steps across the window plus the current
    value, labelled at their end.
  * **Grey** outside the window and where the fiber coils (below CTS, at the
    highlighted line); a line is dashed there and solid where it prints.
  * **One row per line** under the chart: the span of the other two settings
    that prints the target on it, inside the window ("90 °C: 0.6–1.2 psi at
    480–960 mm/min"). A row click picks that line at the point nearest the
    current x setting; a click on a solid line picks that point.
  * **The answer**, before any pick and whichever Lines are drawn, keeps
    the scaffold's speed, stays nearest the current melt temperature and
    lets the pressure follow (`_ft_default`): with the target in reach at
    the current settings, the pressure that gives it there. The speed moves
    only when no temperature in the window gives the fiber at it. Out of reach, the result row names the
    thinnest (or thickest) fiber the window makes and each bound that,
    moved, reaches the target (`mew_target.reach`).

Apply writes the pressure / temperature to the Physics page, the needle bore
to its Material card, and the speed to the chosen scaffold(s) of the G-code
window's design. With "Fiber diameter from physics" on (the default) the
diameter then follows by itself; with it off, Apply also writes the target
into the scaffold's typed diameter. "Put back" undoes it. Every scaffold in
scope gets the answer's speed, so "All scaffolds" leaves none at another
speed (pressure and temperature are one setting for the print).

ON A MANDREL (4-axis) each page scaffold is a tube, and its Speed row is the
deposition-SURFACE speed, the scalar the diameter and CTS laws take, so the
panel solves and applies it the same way; the chart's axis says "Surface
speed". The rig's Advanced settings can make that dishonest, and the panel
says so instead of writing a wrong value (`_ft_mandrel_speed`): fixed Feeds
on a split-feed flavor (F and E set every move, so the Speed row prints
nothing) offers no answer; the omega speed policy (the surface speed rises
layer by layer) is a note that the answer is the first layer's.

Reachable from both places a researcher looks for it: the G-code window's
ribbon (Modify -> Fiber target, in the page's floating edit box, NARROW) and
the Physics page (its own card, WIDE). One panel class, built in each; both
read and write the same App vars, so the two can never disagree.

The printer's PROCESS LIMITS (pressure, print speed, melt temperature) are
rig facts, so they live on Setup > Printer model beside the acceleration
limits and ride the printer preset (`_ft_range_vars`; persist keys
`machine.range_<knob>_<min|max>`). The window is the session's own and is
not saved.

LAYOUT. The chart is the point of the panel, so it must be on screen when
the panel opens, at 1366x768 too: `_TargetChart.fit()` sizes it to the room
left in its scrolling ancestor, between a floor and its full height."""
from gui_common import *
import dataclasses
import math
import types

import gui_fonts
import gui_form
import gui_tips
import gui_units
import gui_widgets

try:
    import mew_target
    from mew_physics import Nozzle  # noqa: F401  (the physics is importable)
    _HAVE = True
except Exception:  # noqa: BLE001
    _HAVE = False

PSI_TO_PA = 6894.76
#: canonical units: psi, mm/min, degC. Generic until the user sets theirs.
DEFAULT_RANGES = {"pressure": (0.5, 15.0), "speed": (60.0, 3000.0),
                  "temperature": (70.0, 110.0)}
#: how near the current settings must already be to say so, fraction
_ALREADY = 0.005
#: the Lines choices, (value, label): the setting held on each line
LINES = (("temperature", "Temperature"), ("pressure", "Pressure"),
         ("speed", "Speed"))
#: the three settings, each with a window
KNOBS = ("pressure", "speed", "temperature")
#: a setting, in a sentence
_WORD = {"pressure": "pressure", "speed": "speed",
         "temperature": "melt temperature"}
#: the most lines the chart draws (the current one aside)
_MAX_LINES = 6
#: samples along each line's x axis
_N_PTS = 64


def _to_model(knob, x):
    """Canonical (psi, mm/min, degC) -> model (Pa, mm/s, degC)."""
    return {"pressure": x * PSI_TO_PA, "speed": x / 60.0}.get(knob, x)


def _same_value(a, b):
    """Two held values one line: the answer's line is a round step to
    within bisection noise."""
    return abs(a - b) <= 1e-6 * max(1.0, abs(b))


def _to_canon(knob, x):
    return {"pressure": x / PSI_TO_PA, "speed": x * 60.0}.get(knob, x)


def _hex(c):
    return tuple(int(c[i:i + 2], 16) for i in (1, 3, 5))


def _mix(a, b, t):
    a, b = _hex(a), _hex(b)
    return "#%02x%02x%02x" % tuple(int(round(x + (y - x) * t))
                                   for x, y in zip(a, b))


def _nice_ticks(lo, hi, n=5):
    span = hi - lo
    if not span > 0:
        return [lo]
    raw = span / n
    mag = 10 ** math.floor(math.log10(raw))
    step = mag
    for m in (1, 2, 2.5, 5, 10):
        step = m * mag
        if span / step <= n:
            break
    t = math.ceil(lo / step - 1e-9) * step
    out = []
    while t <= hi + 1e-9 * step:
        out.append(round(t, 10))
        t += step
    return out


def _g(x, sig=3):
    """A number for a sentence: `sig` significant figures, no exponent."""
    if x is None or not math.isfinite(x):
        return "–"
    s = "%.*g" % (sig, x)
    if "e" in s:
        s = ("%.*f" % (max(0, sig - 1 - int(math.floor(math.log10(abs(x))))),
                       x)) if x else "0"
    return s


def _same(s, t):
    """Two Settings equal to the four figures Apply writes."""
    return (abs(s.pressure - t.pressure) <= 1e-3 * max(t.pressure, 1.0)
            and abs(s.speed - t.speed) <= 1e-3 * max(t.speed, 1e-6)
            and abs(s.temperature - t.temperature) <= 0.05
            and abs(s.bore - t.bore) <= 1e-9)


class _Answer:
    """The answer: the settings, the jet they give, and whether it is offered
    (`ok`) or why not (`why`, `limit` naming the process limit it broke)."""

    def __init__(self, key, settings=None, jet=None, ok=False, why=""):
        self.key = key
        self.settings, self.jet = settings, jet
        self.ok, self.why = ok, why
        self.limit = None


class _FiberTargetMixin:

    # ------------------------------------------------------------------ #
    # state shared by every panel
    # ------------------------------------------------------------------ #
    def _ft_vars(self):
        st = self.__dict__.get("_ft")
        if st is not None:
            return st
        st = self.__dict__["_ft"] = {
            "d": tk.StringVar(value=""),          # target diameter, mm
            "lines": tk.StringVar(value="temperature"),   # LINES
            "needle": tk.StringVar(value=""),     # combobox text
            "scope": tk.StringVar(value=""),      # "Scaffold n" / "All scaffolds"
            "undo": None,
            # the picked point, (lines, line value, x) in model units, or
            # None for the default (`_ft_answer`)
            "pick": None,
            "rev": tk.IntVar(value=0),            # bumped to make panels redraw
        }
        # the window: the settings the researcher will print at, canonical
        # units (psi, mm/min, degC); blank is the printer's limit
        for knob in KNOBS:
            for end in ("lo", "hi"):
                st["w_%s_%s" % (knob, end)] = tk.StringVar(value="")
        # the printer's limits are the Printer model card's vars, the same
        # objects: the panel never keeps a copy of its own
        for (knob, end), var in self._ft_range_vars().items():
            st["r_%s_%s" % (knob, end)] = var
        return st

    def _ft_window_vars(self):
        st = self._ft_vars()
        return [st["w_%s_%s" % (k, e)] for k in KNOBS for e in ("lo", "hi")]

    def _ft_range_vars(self):
        """{(knob, "lo"|"hi"): StringVar} -- the printer's PROCESS LIMITS.

        Fields of Setup > Printer & collector > Printer model ("Process
        limits"), saved with the printer preset (`_ft_machine_keys`) and the
        session (`_ft_persist_entries`). They are rig facts -- what the
        regulator, the stage and the heater can hold -- so they sit with the
        acceleration limits, not in the panel that reads them. Canonical
        units psi, mm/min, degC; the form shows the user's units."""
        rv = self.__dict__.get("_ft_rv")
        if rv is None:
            rv = self.__dict__["_ft_rv"] = {}
            for knob, (lo, hi) in DEFAULT_RANGES.items():
                rv[(knob, "lo")] = tk.StringVar(value=_g(lo, 6))
                rv[(knob, "hi")] = tk.StringVar(value=_g(hi, 6))
        return rv

    @staticmethod
    def _ft_range_key(knob, end):
        return "machine.range_%s_%s" % (knob, "min" if end == "lo" else "max")

    def _ft_persist_entries(self):
        return {self._ft_range_key(k, e): v
                for (k, e), v in self._ft_range_vars().items()}

    def _ft_machine_keys(self):
        """The persist keys the MACHINE preset owns (gui_buildplate)."""
        return tuple(self._ft_range_key(k, e) for k in DEFAULT_RANGES
                     for e in ("lo", "hi"))

    def _build_machine_process_limits(self, parent, row):
        """The Printer model card's "Process limits" block, from `row` of
        `parent`: one row per knob, lowest and highest side by side."""
        rv = self._ft_range_vars()
        F = gui_form.Form(parent, row=row)
        F.section("Process limits", first=(row == 0))
        first = None
        for knob, label, unit, tip in (
                ("pressure", "Pressure", "psi",
                 "The air pressures your regulator holds steadily."),
                ("speed", "Print speed", "mm/min",
                 "The stage speeds your printer moves at cleanly."),
                ("temperature", "Melt temperature", "°C",
                 "The melt temperatures your heater holds.")):
            tip += (" Fiber target (Physics page, and the G-code window's "
                    "ribbon) shows a setting outside this range as out of "
                    "reach instead of offering it.")
            r = F.entry(label + ", from", rv[(knob, "lo")], tip, unit=unit)
            r.add_entry("to", rv[(knob, "hi")], tip, unit=unit)
            if first is None:
                first = r.field
        F.live(None, text=("Generic values until you set your printer's. "
                           "They ride the printer preset."))
        focus = getattr(self, "_setup_focus", None)
        if isinstance(focus, dict) and first is not None:
            focus["process_limits"] = first
        return F

    def _ft_open_limits(self):
        """The panel's "Change…": the Printer model card, on the limits."""
        try:
            self._nav_select("machine")
            self._setup_go("machine", "process_limits")
        except Exception:  # noqa: BLE001
            return
        field = getattr(self, "_setup_focus", {}).get("process_limits")
        if field is None:
            return

        def _show():
            # the rows sit under the STL and acceleration rows, below the
            # fold of the card at 1366x768: focus alone left them unseen
            try:
                from gui_finder import _scroll_into_view
                _scroll_into_view(field)
            except Exception:  # noqa: BLE001
                pass
        try:
            self.root.after(60, _show)
        except (tk.TclError, AttributeError):
            _show()

    def _ft_ranges(self):
        """{knob: (lo, hi)} canonical (psi, mm/min, degC); a bad field falls
        back to the default for that knob."""
        st = self._ft_vars()
        out = {}
        for knob, dflt in DEFAULT_RANGES.items():
            try:
                lo = float(st["r_%s_lo" % knob].get())
                hi = float(st["r_%s_hi" % knob].get())
                if not (math.isfinite(lo) and math.isfinite(hi) and hi > lo
                        and (lo >= 0 or knob == "temperature")):
                    raise ValueError
            except (ValueError, tk.TclError):
                lo, hi = dflt
            out[knob] = (lo, hi)
        return out

    # ------------------------------------------------------------------ #
    # the model, the current settings, the scaffolds
    # ------------------------------------------------------------------ #
    def _ft_page_scaffolds(self):
        try:
            n = self._gce_scaffold_count()
            sv = self.gce_scaf_vars
            return sv[:max(1, min(n, len(sv)))]
        except Exception:  # noqa: BLE001
            return list(getattr(self, "scaf_vars", [])[:1])

    def _ft_scope_indices(self):
        """The page scaffolds Apply sets the speed of."""
        sv = self._ft_page_scaffolds()
        text = self._ft_vars()["scope"].get()
        if text == "All scaffolds":
            return list(range(len(sv)))
        try:
            i = int(text.split()[-1]) - 1
        except (ValueError, IndexError):
            i = 0
        return [max(0, min(i, len(sv) - 1))]

    def _ft_scope_even(self):
        """True when every scaffold in scope is at the same speed (one
        scaffold always is). The answer is worked at the first one's."""
        sv = self._ft_page_scaffolds()
        speeds = set()
        for i in self._ft_scope_indices():
            try:
                speeds.add(round(float(sv[i]["speed"].get()), 6))
            except (ValueError, tk.TclError, KeyError, IndexError):
                return False
        return len(speeds) <= 1

    def _ft_scope_values(self):
        n = len(self._ft_page_scaffolds())
        vals = ["Scaffold %d" % (i + 1) for i in range(n)]
        return vals + (["All scaffolds"] if n > 1 else [])

    def _ft_context(self):
        """(TargetModel, Settings now) or (None, reason)."""
        if not _HAVE:
            return None, "The physics modules are not installed."
        try:
            models = self._calibration_models()
        except Exception:  # noqa: BLE001
            models = None
        if models is None:
            return None, "The Physics page's values are not readable."
        material, nozzle, calibration = models
        try:
            gap = float(self.sim_standoff.get())
            volt = float(self.sim_voltage.get())
            t = float(self.sim_temperature.get())
            try:
                p = float(self.sim_pressure.get()) * PSI_TO_PA
            except ValueError:
                # a filament print hides the pressure: it does not enter
                if self._feed_mode() == "pressure":
                    raise
                p = 0.0
        except (ValueError, tk.TclError, AttributeError):
            return None, ("Fill in the Physics page's Process parameters "
                          "(gap, voltage, pressure, temperature).")
        sv = self._ft_page_scaffolds()
        i = self._ft_scope_indices()[0]
        try:
            v = float(sv[i]["speed"].get()) / 60.0
        except (ValueError, tk.TclError, KeyError, IndexError):
            return None, "Scaffold %d's print speed is not a number." % (i + 1)
        if not (gap > 0 and v > 0):
            return None, "The gap and the print speed must be above zero."
        try:
            tm = mew_target.TargetModel(material, nozzle, calibration, gap,
                                        volt)
        except Exception as exc:  # noqa: BLE001
            return None, str(exc)
        return tm, mew_target.Settings(p, v, t, nozzle.inner_radius)

    def _ft_provenance(self):
        """Where the melt viscosity and Ea came from, in the Physics page's
        words ("default", "measured", "from preset", "edited"), or ""."""
        fn = getattr(self, "_cal_provenance", None)
        if fn is None:
            return ""
        try:
            return fn("cal.mat_viscosity_ref", "cal.mat_activation_energy")
        except Exception:  # noqa: BLE001
            return ""

    def _ft_needles(self, tm, now):
        """[(label, needle radius mm)]: the current needle first, then stock
        gauges, each saying the pressure it needs at the current speed."""
        out = [("Current · %s mm inner diameter" % _g(2 * now.bore, 3),
                now.bore)]
        d = self._ft_target_d()
        p_unit = gui_units.unit("pressure")
        for gauge, idia in mew_target.NEEDLE_GAUGES:
            r = idia / 2.0
            if abs(r - now.bore) < 1e-6:
                continue
            need = ""
            if d is not None and tm is not None:
                s = tm.pressure_for(d, now.speed, now.temperature, r)
                if s is not None:
                    need = " · %s %s" % (_g(self._ft_p_show(s.pressure)),
                                         p_unit)
            out.append(("%d G · %s mm inner diameter%s"
                        % (gauge, _g(idia, 3), need), r))
        return out

    def _ft_needle_bore(self, tm, now):
        text = self._ft_vars()["needle"].get()
        for label, r in self._ft_needles(tm, now):
            if text and text.split(" · ")[0] == label.split(" · ")[0]:
                return r
        return now.bore

    # -- display units ------------------------------------------------------ #
    @staticmethod
    def _ft_p_show(pa):
        return pa / PSI_TO_PA * gui_units.factor(
            "pressure", "psi", gui_units.unit("pressure"))

    @staticmethod
    def _ft_v_show(mm_s):
        return mm_s * 60.0 * gui_units.factor(
            "speed", "mm/min", gui_units.unit("speed"))

    @staticmethod
    def _ft_d_show(mm):
        return mm * gui_units.factor("fiber_d", "mm", gui_units.unit("fiber_d"))

    def _ft_target_d(self):
        try:
            d = float(self._ft_vars()["d"].get())
        except (ValueError, tk.TclError):
            return None
        return d if math.isfinite(d) and d > 0 else None

    def _ft_on_mandrel(self):
        try:
            return self.s_collector.get() == "mandrel"
        except (AttributeError, tk.TclError):
            return False

    def _ft_speed_word(self):
        """What the speed is called where it is written: on a mandrel it is
        the tube's surface speed (its Speed row), not an X-axis rate."""
        return "surface speed" if self._ft_on_mandrel() else "print speed"

    def _ft_mandrel_speed(self):
        """(why_not, note) for a 4-axis (mandrel) design, ("", "") otherwise.

        A tube's Speed row is the deposition-SURFACE speed -- the scalar the
        diameter and CTS laws take (`scaffold_gcode.
        generate_mandrel_blocks_gcode`), so the panel solves it as it solves
        a plate's print speed. Two of the rig's
        settings (Advanced) change what that row means:

          * Feeds "fixed" on a printer whose flavor splits the feed
            (Aerotech): the typed F and E set every move and the Speed row
            sets none, so no speed the panel solves or holds is the one
            printed -> `why_not`, and nothing is offered.
          * Speed policy "omega": the angular rate is held, so the surface
            speed is the Speed row on the first layer and rises by
            (R0 + h)/R0 outward; the answer is the first layer's -> `note`."""
        if not self._ft_on_mandrel():
            return "", ""
        why = note = ""
        try:
            if self.m_feed_mode.get() == "fixed":
                import mew_gcode
                if getattr(self, "gce_flavor", None) is not None:
                    name = self.gce_flavor_name()
                else:
                    name = self._machine_flavor_name()
                if mew_gcode.get_flavor(name).rotary_feed == "split":
                    why = ("Feeds are fixed (Advanced): your own F and E set "
                           "every move of the tube, so its Speed is not what "
                           "prints and no answer here would be. Set Feeds to "
                           "auto to use Fiber target.")
        except Exception:  # noqa: BLE001
            pass
        try:
            if self.m_speed_mode.get() == "omega":
                note = ("Speed policy is omega (Advanced): this is the first "
                        "layer's surface speed. Each layer out runs faster, "
                        "by (R0 + h)/R0, so the outer layers print thinner "
                        "than the target.")
        except (AttributeError, tk.TclError):
            pass
        return why, note

    # ------------------------------------------------------------------ #
    # the window, the lines, the answer
    # ------------------------------------------------------------------ #
    def _ft_show(self, knob):
        """(model value -> shown value, unit) for one knob."""
        return {"pressure": (self._ft_p_show, gui_units.unit("pressure")),
                "speed": (self._ft_v_show, gui_units.unit("speed")),
                "temperature": (lambda x: x, "°C")}[knob]

    def _ft_fmt(self, knob, x, sig=3):
        """One model-unit value as it is shown: "1.2 psi", "90 °C"."""
        show, unit = self._ft_show(knob)
        return "%s %s" % (_g(show(x), 4 if knob == "temperature" else sig),
                          unit)

    def _ft_window(self):
        """({knob: (lo, hi)} canonical, why, note): the window cut to the
        printer's limits. A blank field is the limit; `why` names a field
        that cannot be read (no window then); `note` says a typed bound went
        past the printer's limit and was cut back."""
        st = self._ft_vars()
        rng = self._ft_ranges()
        out, cut = {}, []
        for knob in KNOBS:
            plo, phi = rng[knob]
            vals = []
            for end, dflt in (("lo", plo), ("hi", phi)):
                text = st["w_%s_%s" % (knob, end)].get().strip()
                if not text:
                    vals.append(dflt)
                    continue
                try:
                    x = float(text)
                except ValueError:
                    x = float("nan")
                if not math.isfinite(x) or (knob != "temperature" and x < 0):
                    return None, ("Type the %s window as numbers, or leave a "
                                  "field blank for your printer's limit."
                                  % _WORD[knob]), ""
                vals.append(x)
            lo, hi = vals
            if lo > hi:
                return None, ("The %s window's min is above its max."
                              % _WORD[knob]), ""
            elo, ehi = max(lo, plo), min(hi, phi)
            if elo > ehi:
                show = self._ft_show(knob)
                return None, ("Your %s window lies outside your printer's "
                              "limits, %s–%s %s." % (
                                  _WORD[knob],
                                  _g(show[0](_to_model(knob, plo))),
                                  _g(show[0](_to_model(knob, phi))),
                                  show[1])), ""
            if (elo, ehi) != (lo, hi):
                cut.append(_WORD[knob])
            out[knob] = (elo, ehi)
        note = ("The %s window goes past your printer's limits; it stops at "
                "them." % " and ".join(cut)) if cut else ""
        return out, "", note

    @staticmethod
    def _ft_axis(knob, box):
        """The chart's span of one knob: the window and a margin, so what
        lies just outside it shows grey."""
        lo, hi = getattr(box, knob)
        span = hi - lo
        pad = 0.08 * span if span > 0 else (
            5.0 if knob == "temperature" else 0.2 * abs(lo))
        a = lo - pad
        if knob != "temperature":
            a = max(a, 0.0)
        return a, hi + pad

    def _ft_line_values(self, mode, box, now, extra=None):
        """The held values the chart draws a line at (model units): round
        steps across the window, at most `_MAX_LINES`, plus the current
        value and `extra` (the answer's line) when inside it. Ascending."""
        lo, hi = getattr(box, mode)
        out = [lo]
        if hi > lo:
            f = self._ft_show(mode)[0](1.0)     # all three shows are linear
            out = []
            for n in (5, 4, 3, 2):
                ticks = _nice_ticks(lo * f, hi * f, n)
                ticks = [t for t in ticks if lo * f - 1e-9 <= t
                         <= hi * f + 1e-9]
                if 2 <= len(ticks) <= _MAX_LINES:
                    out = [t / f for t in ticks]
                    break
            if not out:
                out = [lo, hi]
        more = [getattr(now, mode)]
        if extra is not None:
            more.append(extra)
        for v in more:
            if lo - 1e-9 * max(1.0, abs(lo)) <= v <= hi + 1e-9 * max(
                    1.0, abs(hi)) \
                    and not any(_same_value(v, x) for x in out):
                out.append(v)
        return sorted(out)

    def _ft_line(self, R, value, xs, mode=None):
        """`mew_target.line` for one held value of `mode` (the panel's Lines
        by default), memoised per context."""
        tm = R.tm
        mode = mode or R.lines
        yk = mew_target.AXES[mode][1]
        key = (repr(tm.material), repr(tm.nozzle), repr(tm.calibration),
               tm.gap, tm.voltage, R.d, R.bore, mode, round(value, 9),
               tuple(xs), R.box)
        memo = self.__dict__.setdefault("_ft_memo", {})
        got = memo.get(key)
        if got is None:
            pts, spans = mew_target.line(tm, R.d, mode, value, xs, R.bore,
                                         R.box)
            ys = []
            for xa, xb in spans:
                for x in (xa, xb):
                    s = mew_target.point(tm, R.d, mode, value, x, R.bore)
                    if s is not None:
                        ys.append(getattr(s, yk))
            ys += [getattr(s, yk) for x, s, ok in pts
                   if ok and any(xa <= x <= xb for xa, xb in spans)]
            got = types.SimpleNamespace(
                value=value, pts=pts, spans=spans,
                x_span=(min(a for a, _b in spans), max(b for _a, b in spans))
                if spans else None,
                y_span=(min(ys), max(ys)) if ys else None)
            if len(memo) > 64:
                memo.clear()
            memo[key] = got
        return got

    def _ft_solve(self):
        """Everything a panel draws, as one namespace: the window (`win`
        canonical, `box` model units), the lines (`lines_data`, one per held
        value, each with its points and the spans inside the window), the
        highlighted line `hl` and the answer `chosen`."""
        R = types.SimpleNamespace(
            tm=None, now=None, why="", d=None, bore=None,
            ranges=self._ft_ranges(), win=None, box=None,
            lines="temperature", xk="speed", yk="pressure", xr=None,
            yr=None, lines_data=[], hl=None, chosen=None, already=False,
            now_jet=None, note="")
        lock, R.note = self._ft_mandrel_speed()
        tm, now = self._ft_context()
        if tm is None:
            R.why = now
            return R
        R.tm, R.now = tm, now
        R.bore = bore = self._ft_needle_bore(tm, now)
        R.now_jet = tm.jet(now)
        st = self._ft_vars()
        mode = st["lines"].get()
        if mode not in dict(LINES):
            mode = "temperature"
        R.lines = mode
        R.xk, R.yk = mew_target.AXES[mode]
        if lock:
            R.why = lock
            return R
        win, why, note = self._ft_window()
        if note:
            R.note = (R.note + " " + note).strip()
        if why:
            R.why = why
            return R
        R.win = win
        R.box = box = mew_target.Ranges(**{
            k: tuple(_to_model(k, x) for x in win[k]) for k in KNOBS})
        d = R.d = self._ft_target_d()
        if d is None:
            R.why = "Type the fiber diameter you want."
            return R
        if self._feed_mode() != "pressure":
            return self._ft_solve_feed(R, tm, now, d)
        R.xr = self._ft_axis(R.xk, box)
        R.yr = self._ft_axis(R.yk, box)
        pick = st["pick"]
        if pick is not None and pick[0] != mode:
            pick = st["pick"] = None
        default = None if pick is not None else self._ft_default(R)
        extra = pick[1] if pick is not None else (
            getattr(default, mode) if default is not None else None)
        xs = self._ft_xs(R.xk, R.xr, box)
        for v in self._ft_line_values(mode, box, now, extra):
            R.lines_data.append(self._ft_line(R, v, xs))
        self._ft_answer(R, pick, default)
        self._ft_cut_y(R)
        return self._ft_already(R, now, d, bore)

    @staticmethod
    def _ft_cut_y(R):
        """Cut the y axis down to the lines (and now, and the answer) when
        they all sit well below the window's top, so a thin fiber's lines
        are not squeezed against the floor of a wide pressure window."""
        xl, xh = R.xr
        ys = [getattr(s, R.yk) for L in R.lines_data for x, s, _ok in L.pts
              if s is not None and xl <= x <= xh]
        if xl <= getattr(R.now, R.xk) <= xh:
            ys.append(getattr(R.now, R.yk))
        a = R.chosen
        if a is not None and a.settings is not None:
            ys.append(getattr(a.settings, R.yk))
        lo, hi = R.yr
        if ys:
            top = max(ys)
            top += 0.1 * (top - lo)
            if lo < top < hi:
                R.yr = (lo, top)

    @staticmethod
    def _ft_xs(knob, span, box):
        """The samples along a line: `_N_PTS` across `span`, plus the
        window's two bounds of that knob."""
        lo, hi = span
        xs = [lo + (hi - lo) * i / (_N_PTS - 1) for i in range(_N_PTS)]
        xs = sorted(set(xs) | set(getattr(box, knob)))
        return xs if knob == "temperature" else [x for x in xs if x > 0]

    def _ft_default(self, R):
        """The answer before any pick, the same whichever Lines are drawn:
        keep the scaffold's speed (cut into the window), stay nearest the
        current melt temperature, and let the pressure follow. Only when no
        temperature in the window gives the fiber at that speed does the
        speed move, to the nearest one that does. None: out of reach."""
        lo, hi = R.box.speed
        v0 = min(max(R.now.speed, lo), hi)
        speeds = [v0] + sorted(
            (v for v in self._ft_line_values("speed", R.box, R.now)
             if abs(v - v0) > 1e-9 * v0), key=lambda v: abs(v - v0))
        ts = self._ft_xs("temperature", R.box.temperature, R.box)
        t0 = R.now.temperature
        tl, th = R.box.temperature
        coarse = sorted({tl + (th - tl) * i / 12 for i in range(13)})

        def works(v):
            for t in coarse:
                s = mew_target.point(R.tm, R.d, "speed", v, t, R.bore)
                if s is not None and mew_target.ok_in(R.tm, s, R.box):
                    return True
            return False
        for v in speeds:
            L = self._ft_line(R, v, ts, mode="speed")
            if not L.spans:
                continue
            if v != v0:
                # the nearest speed that works lies between v0 and this
                # round step: bisect to it, so the speed moves no further
                # than it must
                bad, good = v0, v
                for _ in range(18):
                    mid = 0.5 * (bad + good)
                    if works(mid):
                        good = mid
                    else:
                        bad = mid
                L2 = self._ft_line(R, good, ts, mode="speed")
                if L2.spans:
                    v, L = good, L2
            t = None
            for ta, tb in L.spans:
                c = min(max(t0, ta), tb)
                if t is None or abs(c - t0) < abs(t - t0):
                    t = c
            s = mew_target.point(R.tm, R.d, "speed", v, t, R.bore)
            if s is not None and mew_target.ok_in(R.tm, s, R.box):
                return s
            oks = [(abs(x - t0), ps) for x, ps, ok in L.pts if ok]
            if oks:
                return min(oks, key=lambda q: q[0])[1]
        return None

    def _ft_answer(self, R, pick, default):
        """The answer: the picked point (the line nearest the pick, at the
        point of its span nearest the picked x), else `default`
        (`_ft_default`), which sits on a drawn line of its own."""
        a = R.chosen = _Answer(R.lines)
        if pick is None and default is not None:
            R.hl = getattr(default, R.lines)
            a.settings, a.jet, a.ok = default, R.tm.jet(default), True
            return
        lines = [L for L in R.lines_data if L.spans]
        want_v = pick[1] if pick is not None else getattr(R.now, R.lines)
        want_x = pick[2] if pick is not None else getattr(R.now, R.xk)
        if not lines:
            if R.lines_data:
                R.hl = min(R.lines_data,
                           key=lambda L: abs(L.value - want_v)).value
            a.why = self._ft_reach_why(R, a)
            return
        L = min(lines, key=lambda L: abs(L.value - want_v))
        R.hl = L.value
        x = None
        for xa, xb in L.spans:
            c = min(max(want_x, xa), xb)
            if x is None or abs(c - want_x) < abs(x - want_x):
                x = c
        s = mew_target.point(R.tm, R.d, R.lines, L.value, x, R.bore)
        if s is None or not mew_target.ok_in(R.tm, s, R.box):
            # between two samples the span is taken as printable; where it
            # is not, the nearest printable sample stands in
            oks = [(abs(px - want_x), ps) for px, ps, ok in L.pts if ok]
            s = min(oks, key=lambda t: t[0])[1] if oks else None
        if s is None:
            a.why = "the model has no answer there"
            return
        a.settings, a.jet, a.ok = s, R.tm.jet(s), True

    def _ft_reach_why(self, R, a):
        """Why no line has a point in the window, as one sentence: the
        thinnest (or thickest) fiber the window makes and each single bound
        that, moved, reaches the target. A bound past the printer's own
        limit says so, and offers the limits (`a.limit`)."""
        rc = mew_target.reach(R.tm, R.d, R.now, R.box)
        if not rc.side:
            return "no straight fiber inside your window gives it"
        s, dd = rc.thin if rc.side == "thin" else rc.thick
        du = gui_units.unit("fiber_d")
        txt = ("the %s fiber your window gives is %s %s, at %s" % (
            "thinnest" if rc.side == "thin" else "thickest",
            _g(self._ft_d_show(dd)), du, self._ft_settings_text(s)))
        if rc.side == "thick" and s.speed > R.box.speed[0] * (1 + 1e-6):
            txt += " (slower coils the fiber, below CTS)"
        ways = []
        for knob, val, lim in rc.needs:
            end = "min" if val < lim else "max"
            way = "%s %s to %s" % (_WORD[knob], end, self._ft_fmt(knob, val))
            plo, phi = R.ranges[knob]
            cv = _to_canon(knob, val)
            if cv < plo * (1 - 1e-9) or cv > phi * (1 + 1e-9):
                way += " (past your printer's limit)"
                a.limit = knob
            ways.append(way)
        if ways:
            txt += ". To reach %s %s, move one bound: %s" % (
                _g(self._ft_d_show(R.d)), du, "; or ".join(ways))
        return txt

    def _ft_settings_text(self, s):
        return "%s, %s, %s" % (self._ft_fmt("pressure", s.pressure),
                               self._ft_fmt("speed", s.speed),
                               self._ft_fmt("temperature", s.temperature))

    def _ft_already(self, R, now, d, bore):
        """Mark `R.already` when Apply has nothing left to change."""
        a = R.chosen
        if a is None:
            pass
        elif not self._ft_scope_even():
            pass                     # Apply still has scaffolds to bring in
        elif a.settings is not None and a.ok and _same(a.settings, now):
            R.already = True         # e.g. just applied
        elif R.now_jet is not None and bore == now.bore \
                and R.box is not None and R.box.why_outside(now) is None \
                and R.now_jet.straight_fibre \
                and abs(R.now_jet.fiber_diameter - d) <= _ALREADY * d:
            R.already = True
        return R

    def _ft_solve_feed(self, R, tm, now, d):
        """A filament-fed print (Physics › Process parameters): the diameter
        is mass conservation, so there is no chart. A speed-command feeder
        gives d at a speed through one number, the Feeder rate:
        (pi/4) d^2 v = filament area x feed; temperature and the needle do
        not enter. Per line (E) gives d at ANY speed: (d / d_fil)^2 mm of
        filament per mm of fiber, which Save writes from the scaffold's
        diameter. The answer is said in the result row, and Apply writes
        it (`R.feed_apply`)."""
        mode = self._feed_mode()
        v = now.speed
        R.tm = None                         # no pressure chart to draw
        model = tm.model()
        st = self._ft_vars()
        try:
            if mode == "speed":
                n = model.feed_setting_for(0.25 * math.pi * d * d * v)
            else:
                ratio = model.e_per_mm_for(d)
        except ValueError as exc:
            R.why = "Setup › Material delivery: %s." % exc
            return R
        d_txt = "%s %s" % (_g(self._ft_d_show(d)), gui_units.unit("fiber_d"))
        idx = self._ft_scope_indices()
        sv = self._ft_page_scaffolds()

        def done(undo, said):
            st["undo"] = undo
            try:
                self.status.set("Fiber target: set %s." % said)
            except AttributeError:
                pass
            st["rev"].set(st["rev"].get() + 1)
        if mode == "speed":
            R.why = ("Feeder rate %s gives %s at %s %s. The melt temperature "
                     "and the needle do not change it: the feeder sets the "
                     "flow." % (_g(n, 4), d_txt, _g(self._ft_v_show(v)),
                                gui_units.unit("speed")))
            var = self.cal_vars.get("cal.feed_setting")
            if var is None or not n > 0.0:
                return R

            def apply_speed():
                undo = [(var, var.get())]
                var.set("%.5g" % n)
                done(undo, "the Feeder rate to %s" % _g(n, 4))
            R.feed_apply = apply_speed
            return R
        R.why = ("%s mm of filament per mm of fiber gives %s at any speed. "
                 "Save writes it as E from the scaffold's fiber diameter."
                 % (_g(ratio, 4), d_txt))

        def apply_e():
            undo = []
            for i in idx:
                undo.append((sv[i]["diameter"], sv[i]["diameter"].get()))
                sv[i]["diameter"].set("%.4g" % d)
            done(undo, "fiber diameter %s" % d_txt)
        R.feed_apply = apply_e if idx else None
        return R

    # ------------------------------------------------------------------ #
    # apply, and put back
    # ------------------------------------------------------------------ #
    def _ft_apply(self, R):
        a = R.chosen
        if a is None or not a.ok:
            return
        s, now = a.settings, R.now
        st = self._ft_vars()
        sv = self._ft_page_scaffolds()
        idx = self._ft_scope_indices()
        undo = []

        def put(var, text):
            undo.append((var, var.get()))
            var.set(text)
        said = []
        if abs(s.pressure - now.pressure) > 1e-4 * max(now.pressure, 1.0):
            put(self.sim_pressure, "%.4g" % (s.pressure / PSI_TO_PA))
            said.append("pressure %s %s" % (_g(self._ft_p_show(s.pressure)),
                                           gui_units.unit("pressure")))
        if abs(s.temperature - now.temperature) > 1e-6:
            put(self.sim_temperature, "%.4g" % s.temperature)
            said.append("temperature %s °C" % _g(s.temperature))
        if abs(s.bore - now.bore) > 1e-9:
            var = self.cal_vars.get("cal.noz_inner_diameter")
            if var is not None:
                put(var, "%.4g" % (2 * s.bore))
                said.append("needle inner diameter %s mm" % _g(2 * s.bore))
        # every scaffold in scope gets the answer's speed, not only those
        # still at the first one's: pressure and temperature are one setting
        # for the whole print, so a scaffold left at another speed would
        # print another fiber
        text = "%.4g" % (s.speed * 60.0)
        moved = False
        for i in idx:
            try:
                same = abs(float(sv[i]["speed"].get()) / 60.0 - s.speed) \
                    <= 1e-9 + 1e-4 * s.speed
            except (ValueError, tk.TclError):
                same = False
            if not same:
                put(sv[i]["speed"], text)
                moved = True
        # what went to the scaffolds is said "for" them; the rest is the
        # whole print's
        per = []
        if moved:
            per.append("%s %s %s" % (
                self._ft_speed_word(), _g(self._ft_v_show(s.speed)),
                gui_units.unit("speed")))
        if not self._diam_is_physics():
            for i in idx:
                put(sv[i]["diameter"], "%.4g" % R.d)
            per.append("fiber diameter %s %s" % (
                _g(self._ft_d_show(R.d)), gui_units.unit("fiber_d")))
        st["undo"] = undo
        who = ("all scaffolds" if len(idx) > 1 and len(idx) == len(sv)
               else "scaffold %d" % (idx[0] + 1))
        parts = []
        if said:
            parts.append(", ".join(said))
        if per:
            parts.append("%s for %s" % (", ".join(per), who))
        try:
            self.status.set("Fiber target: set %s. The G-code window "
                            "regenerates with it." % "; ".join(parts))
        except AttributeError:
            pass
        st["rev"].set(st["rev"].get() + 1)

    def _ft_put_back(self):
        st = self._ft_vars()
        undo, st["undo"] = st["undo"], None
        for var, val in reversed(undo or ()):
            try:
                var.set(val)
            except tk.TclError:
                pass
        try:
            self.status.set("Fiber target: put the settings back as they were.")
        except AttributeError:
            pass
        st["rev"].set(st["rev"].get() + 1)

    # ------------------------------------------------------------------ #
    # entry points
    # ------------------------------------------------------------------ #
    def _ft_open_cad(self):
        """The G-code window's ribbon tool: the panel in the page's floating
        edit box, applying to the selected scaffold."""
        if not hasattr(self, "_gce_host_open"):
            return
        host, body = self._gce_host_open("Fiber target")
        st = self._ft_vars()
        i = None
        try:
            i = self._gce_d_target()
        except Exception:  # noqa: BLE001
            pass
        if isinstance(i, int):
            st["scope"].set("Scaffold %d" % (i + 1))
        elif st["scope"].get() not in self._ft_scope_values():
            st["scope"].set("Scaffold 1")
        panel = FiberTargetPanel(self, body, wide=False)
        panel.grid(row=0, column=0, sticky="ew")
        body.columnconfigure(0, weight=1)
        close = ttk.Frame(host)
        close.grid(row=3, column=0, sticky="e", pady=(6, 0))
        ttk.Button(close, text="Close", command=self._gce_host_close).pack(
            side="right")
        try:
            self._gce_host_keys(host, ok=lambda: None,
                                esc=self._gce_host_close)
        except Exception:  # noqa: BLE001
            pass
        panel.focus_target()

    def _ft_build_physics_card(self, grid):
        """The Physics page's card: the same panel, the full page wide."""
        card = grid.add(
            "target", "Fiber target",
            info=("Type the fiber you want and the window of settings you "
                  "will print at: every point on a solid line prints it."))
        card.body.columnconfigure(0, weight=1)
        self._ft_vars()["scope"].set("Scaffold 1")
        FiberTargetPanel(self, card.body, wide=True).grid(
            row=0, column=0, sticky="nsew")
        self._ft_card = card
        # the line also reads the G-code window's scaffold speeds, which come
        # and go with its scaffolds: settle it whenever the card is shown
        try:
            card.bind("<Map>", lambda _e: self._refresh_phys_summaries(),
                      add="+")
        except (AttributeError, tk.TclError):
            pass
        return card

    def _ft_summary_vars(self):
        """The vars the Physics card's one-line summary reads, beyond the
        Physics page's own (gui_pages watches these)."""
        st = self._ft_vars()
        out = [st["d"], st["lines"], st["needle"], st["scope"], st["rev"]]
        out += self._ft_window_vars()
        out += list(self._ft_range_vars().values())
        out += [getattr(self, n, None) for n in (
            "s_collector", "m_speed_mode", "m_feed_mode", "gcode_flavor")]
        return [v for v in out if v is not None]

    def _summary_phys_target(self):
        d = self._ft_target_d()
        if d is None:
            return "Type a fiber diameter; get the settings that make it"
        R = self._ft_solve()
        a = R.chosen
        dtxt = "%s %s" % (_g(self._ft_d_show(d)), gui_units.unit("fiber_d"))
        if a is None and R.why:
            # no answer was sought (e.g. fixed feeds on a mandrel): its
            # reason's head, not "out of reach"
            return "%s: %s" % (dtxt, R.why.split(". ")[0].split(":")[0])
        if a is None or not a.ok:
            return "%s: out of reach on this printer" % dtxt
        s = a.settings
        return "%s → %s %s at %s %s, %s °C" % (
            dtxt, _g(self._ft_p_show(s.pressure)), gui_units.unit("pressure"),
            _g(self._ft_v_show(s.speed)), gui_units.unit("speed"),
            _g(s.temperature))



# ====================================================================== #
# the panel
# ====================================================================== #
class FiberTargetPanel(ttk.Frame):
    """The Fiber target panel, built into any parent. Reads and writes the
    App's vars (`_FiberTargetMixin._ft_vars`), so two of them stay in step.

    Four rows: the inputs, the chart, one row per line, the result. Wide
    (the Physics card) the window is one row and the line rows two columns;
    narrow (the G-code window's edit box, ~530 px) each setting's window is
    its own row, the line rows one column, and the result's buttons go under
    its numbers."""

    def __init__(self, app, parent, wide=False):
        super().__init__(parent)
        self.app = app
        self.wide = wide
        self.columnconfigure(0, weight=1)
        self._traces = []
        self._pending = None
        self._R = None
        st = app._ft_vars()
        sp = gui_fonts.SP
        # -- the inputs ----------------------------------------------------
        hint = ttk.Label(self, style="Hint.TLabel", text=(
            "Set min and max to the same value to hold constant."))
        gui_form.mark(hint, "live")
        hint.grid(row=0, column=0, sticky="w", padx=gui_form.PAD["padx"],
                  pady=(0, sp["xs"]))
        top = ttk.Frame(self)
        top.grid(row=1, column=0, sticky="w")
        F = gui_form.Form(top)
        r = F.group("Target", None)
        self._d_entry = r.add_entry(
            "Fiber diameter", st["d"],
            "The deposited fiber diameter you want. It is set by the melt "
            "flow and the print speed: d = √(4Q/(πv)).", unit="mm")
        needle_tip = (
            "The needle the chart and the answer use. Each stock gauge says "
            "the pressure it needs at your print speed. Inner diameters "
            "are nominal regular-wall sizes: measure yours, flow goes as its "
            "fourth power.")
        if wide:
            r.add_label("Needle")
            r2 = r
        else:
            r2 = F.group("Needle", None)
        self._needle_cb = r2.add_combo("", st["needle"], (), needle_tip,
                                       width=30)
        win_tip = (
            "The settings you are willing to print at. Blank is your "
            "printer's limit (shown grey; Setup › Printer model), so the "
            "window starts as the whole printer. Narrow it to what you "
            "trust, e.g. a melt temperature of 80–95 °C; min equal to max "
            "pins the setting. The chart greys everything outside it, and "
            "the rows say what prints the fiber inside it.")
        self._win = {}
        hr = F.group("Window", win_tip) if wide else None
        for knob, label, unit in (("pressure", "Pressure", "psi"),
                                  ("temperature", "Temperature", "°C"),
                                  ("speed", "Speed", "mm/min")):
            if wide:
                elo = hr.add_entry(label, st["w_%s_lo" % knob], win_tip,
                                   unit=unit, width=6)
            else:
                hr = F.group(label, win_tip, unit=unit)
                elo = hr.add_entry("", st["w_%s_lo" % knob], win_tip,
                                   unit=unit, width=7)
            hr.add_label("to")
            ehi = hr.add_entry("", st["w_%s_hi" % knob], win_tip, unit=unit,
                               width=6 if wide else 7)
            self._win[knob] = [
                (elo, gui_form.show_placeholder(elo, st["w_%s_lo" % knob],
                                                "")),
                (ehi, gui_form.show_placeholder(ehi, st["w_%s_hi" % knob],
                                                ""))]
        hr.add_button("Reset", self._clear_window, tip=(
            "Empty the six fields: the window goes back to your printer's "
            "limits."), style="Link.TButton")
        r3 = F.group("Lines", None)
        self._bar = gui_widgets.SegmentedBar(
            r3.host(), LINES, st["lines"], command=self._lines_clicked)
        r3.add_widget(self._bar, tip=(
            "Which setting each line holds. Temperature lines: speed across, "
            "pressure up. Pressure lines: speed across, melt temperature up. "
            "Speed lines: melt temperature across, pressure up. Every point "
            "on a solid line prints the fiber."))
        # a note (the mandrel speed policy, a window cut to the limits)
        self._note = ttk.Label(top, style="Hint.TLabel", wraplength=500,
                               justify="left")
        gui_form.mark(self._note, "live")
        self._note_row = F.row
        F.row += 1
        self._needle_cb.bind("<<ComboboxSelected>>",
                             lambda _e: self._soon(), add="+")
        # -- the chart -----------------------------------------------------
        self._full_h = 560 if wide else 300
        self._min_h = 240 if wide else 200
        self.chart = _TargetChart(self, self, width=900 if wide else 520,
                                  height=self._full_h)
        self.chart.grid(row=2, column=0, sticky="ew", pady=(sp["xs"], 0))
        # -- one row per line ------------------------------------------------
        self._rows = ttk.Frame(self)
        self._rows.grid(row=3, column=0, sticky="ew", pady=(sp["xs"], 0))
        # -- the result ----------------------------------------------------
        bot = self._bot = ttk.Frame(self)
        bot.grid(row=4, column=0, sticky="ew", pady=(sp["s"], 0))
        bot.columnconfigure(1, weight=1)
        res = ttk.Frame(bot)
        res.grid(row=0, column=0, sticky="w")
        self._dot = tk.Canvas(res, width=12, height=12, highlightthickness=0,
                              bd=0)
        self._dot.pack(side="left", padx=(0, sp["s"]))
        self._res = ttk.Frame(res)
        self._res.pack(side="left")
        self._limits_btn = ttk.Button(res, text="Limits…", style="Link.TButton",
                                      command=app._ft_open_limits)
        gui_tips.Tooltip(self._limits_btn, (
            "Opens Setup > Printer & collector > Printer model, where your "
            "printer's process limits are kept with the printer preset."))
        acts = ttk.Frame(bot)
        if wide:
            acts.grid(row=0, column=1, sticky="w", padx=(sp["l"], 0))
        else:
            acts.grid(row=1, column=0, columnspan=2, sticky="w",
                      pady=(sp["xs"], 0))
        self._scope_lbl = ttk.Label(acts, text="Apply to")
        self._scope_cb = ttk.Combobox(acts, textvariable=st["scope"],
                                      state="readonly", width=14)
        self._scope_cb.bind("<<ComboboxSelected>>", lambda _e: self._soon(),
                            add="+")
        gui_tips.Tooltip(self._scope_cb, (
            "Which scaffolds of the G-code window's design take the speed "
            "(on a mandrel, each tube's surface speed). Pressure, "
            "temperature and the needle are one setting for the whole "
            "print, so every scaffold chosen gets the same speed."))
        self._apply = ttk.Button(acts, text="Apply", style="Primary.TButton",
                                 command=self._do_apply)
        self._apply.pack(side="left")
        gui_tips.Tooltip(self._apply, (
            "Sets the pressure and temperature on the Physics page, the "
            "needle's inner diameter on its Material card and the print "
            "speed of the "
            "G-code window's design. With Fiber diameter from physics off, "
            "it also types the target into the scaffold's fiber diameter."))
        self._back = ttk.Button(acts, text="Put back",
                                command=app._ft_put_back)
        self._back.pack(side="left", padx=(sp["xs"], 0))
        gui_tips.Tooltip(self._back, "Undo the last Apply.")
        prov = ttk.Frame(bot)
        if wide:
            prov.grid(row=0, column=2, sticky="e", padx=(sp["l"], 0))
        else:
            prov.grid(row=2, column=0, columnspan=2, sticky="w",
                      pady=(sp["xs"], 0))
        self._prov = ttk.Label(prov, style="Hint.TLabel")
        gui_form.mark(self._prov, "live")
        self._prov.pack(side="left")
        cal = ttk.Button(prov, text="Calibrate", style="Link.TButton",
                         command=lambda: app._goto_calibration_page(
                             "viscosity"))
        cal.pack(side="left", padx=(sp["xs"], 0))
        gui_tips.Tooltip(cal, (
            "Every line rests on the melt's viscosity and its temperature "
            "sensitivity Ea: they set the pressure each fiber needs and how "
            "far apart the temperature lines sit. Calibrate › Viscosity "
            "measures yours."))
        self._watch()
        self.bind("<Map>", lambda _e: self._soon(), add="+")
        self.bind("<Destroy>", self._on_destroy, add="+")
        self._rt = gui_widgets.register(_PanelRetheme(self))
        self._soon()

    # -- wiring --------------------------------------------------------- #
    def _watch(self):
        app = self.app
        st = app._ft_vars()
        vs = [st["d"], st["lines"], st["needle"], st["scope"], st["rev"]]
        vs += app._ft_window_vars()
        vs += [st["r_%s_%s" % (k, e)] for k in DEFAULT_RANGES
               for e in ("lo", "hi")]
        for name in ("sim_pressure", "sim_temperature", "sim_voltage",
                     "sim_standoff", "sim_diam_override", "s_collector",
                     "m_speed_mode", "m_feed_mode", "gce_flavor",
                     "gcode_flavor"):
            v = getattr(app, name, None)
            if v is not None:
                vs.append(v)
        vs += list(getattr(app, "cal_vars", {}).values())
        # the G-code window's design only once it exists: asking for it
        # here would build it at boot, before the default preset has loaded
        cnt = app.__dict__.get("_gce_count")
        if cnt is not None:
            vs.append(cnt)
        for v in app.__dict__.get("_gce_sv") or ():
            vs.append(v.get("speed"))
        seen = {id(v) for v, _n in self._traces}
        for v in vs:
            if v is None or id(v) in seen:
                continue
            seen.add(id(v))
            try:
                self._traces.append((v, v.trace_add(
                    "write", lambda *_a: self._soon())))
            except (tk.TclError, AttributeError):
                pass

    def _on_destroy(self, e):
        if e.widget is not self:
            return
        for v, name in self._traces:
            try:
                v.trace_remove("write", name)
            except (tk.TclError, ValueError):
                pass
        self._traces = []

    def focus_target(self):
        try:
            self._d_entry.focus_set()
        except (AttributeError, tk.TclError):
            pass

    def _soon(self, *_a):
        if self._pending is not None:
            return
        try:
            self._pending = self.after(60, self._refresh)
        except tk.TclError:
            pass

    def _lines_clicked(self):
        """Another Lines choice: a pick on the old lines means nothing on
        the new ones."""
        self.app._ft_vars()["pick"] = None
        self._soon()

    def _clear_window(self):
        for var in self.app._ft_window_vars():
            var.set("")
        self._soon()

    def _do_apply(self):
        if self._R is not None:
            fn = getattr(self._R, "feed_apply", None)
            if fn is not None:
                fn()
            else:
                self.app._ft_apply(self._R)

    def pick(self, value, x):
        """Pick the point of the line held at `value` nearest `x` (model
        units); None for x picks the point nearest the current setting."""
        R = self._R
        if R is None or R.now is None:
            return
        st = self.app._ft_vars()
        if x is None:
            x = getattr(R.now, R.xk)
        st["pick"] = (R.lines, value, x)
        st["rev"].set(st["rev"].get() + 1)     # every panel redraws

    # -- drawing --------------------------------------------------------- #
    def _refresh(self):
        self._pending = None
        try:
            if not self.winfo_exists() or not self.winfo_ismapped():
                return
        except tk.TclError:
            return
        app = self.app
        st = app._ft_vars()
        self._watch()             # scaffolds added since the last refresh
        R = self._R = app._ft_solve()
        self._draw_window(R)
        self._note.configure(text=R.note)
        if R.note:
            self._note.grid(row=self._note_row, column=0, columnspan=4,
                            sticky="w", padx=gui_form.PAD["padx"],
                            pady=(0, gui_fonts.SP["xs"]))
        else:
            self._note.grid_remove()
        vals = app._ft_scope_values()
        self._scope_cb.configure(values=vals)
        many = len(vals) > 1
        if many and not self._scope_cb.winfo_ismapped():
            self._scope_lbl.pack(side="left", before=self._apply)
            self._scope_cb.pack(side="left", padx=(gui_fonts.SP["xs"],
                                                   gui_fonts.SP["s"]),
                                before=self._apply)
        elif not many:
            self._scope_lbl.pack_forget()
            self._scope_cb.pack_forget()
        if R.tm is not None:
            needles = app._ft_needles(R.tm, R.now)
            labels = [n for n, _r in needles]
            self._needle_cb.configure(values=labels)
            cur = st["needle"].get().split(" · ")[0]
            match = next((n for n in labels if n.split(" · ")[0] == cur),
                         labels[0])
            if st["needle"].get() != match:
                st["needle"].set(match)
        self._draw_rows(R)
        self._draw_result(R)
        prov = app._ft_provenance()
        self._prov.configure(text=("Viscosity and Ea (%s)" % prov) if prov
                             else "Viscosity and Ea")
        self.update_idletasks()
        self.chart.fit(self._full_h, self._min_h,
                       below=self._bot.winfo_reqheight()
                       + self._rows.winfo_reqheight() + gui_fonts.SP["l"])
        self.chart.draw(R)
        ok = ((R.chosen is not None and R.chosen.ok and not R.already)
              or getattr(R, "feed_apply", None) is not None)
        self._apply.state(["!disabled"] if ok else ["disabled"])
        self._back.state(["!disabled"] if st["undo"] else ["disabled"])

    def _draw_window(self, R):
        """Each blank window field greys the printer's limit it stands
        for."""
        rng = R.ranges
        for knob, fields in self._win.items():
            show = self.app._ft_show(knob)[0]
            for (e, ph), lim in zip(fields, rng[knob]):
                try:
                    ph.configure(text=_g(show(_to_model(knob, lim)),
                                         4 if knob == "temperature" else 3))
                except tk.TclError:
                    pass

    def _draw_rows(self, R):
        """One row per line: what prints the fiber on it inside the window.
        A click picks that line at the point nearest the current x
        setting; the answer's line is marked."""
        for w in self._rows.winfo_children():
            w.destroy()
        if R.tm is None or R.d is None or not R.lines_data:
            return
        app = self.app
        ncol = 2 if self.wide else 1
        for c in range(ncol):
            self._rows.columnconfigure(c, weight=1, uniform="ftrows")
        hl = R.hl
        for i, L in enumerate(sorted(R.lines_data, key=lambda L: L.value)):
            head = app._ft_fmt(R.lines, L.value)
            is_hl = hl is not None and _same_value(L.value, hl)
            if L.x_span is None:
                text = "%s: nothing inside your window" % head
                w = ttk.Label(self._rows, text=text, style="Hint.TLabel")
            else:
                (ya, yb), (xa, xb) = L.y_span, L.x_span
                text = "%s: %s at %s" % (
                    head, self._span(R.yk, ya, yb), self._span(R.xk, xa, xb))
                w = ttk.Button(self._rows, text=("● " if is_hl else "")
                               + text, style="Link.TButton",
                               command=lambda v=L.value: self.pick(v, None))
                gui_tips.Tooltip(w, (
                    "Use this line: the point on it nearest your current "
                    "%s." % _WORD[R.xk]))
            gui_form.mark(w, "live")
            w.grid(row=i // ncol, column=i % ncol, sticky="w",
                   padx=(gui_form.PAD["padx"], 0))

    def _span(self, knob, a, b):
        show, unit = self.app._ft_show(knob)
        sig = 4 if knob == "temperature" else 3
        sa, sb = _g(show(a), sig), _g(show(b), sig)
        return ("%s %s" % (sa, unit)) if sa == sb else (
            "%s–%s %s" % (sa, sb, unit))

    def _draw_result(self, R):
        """The one result row: the answer's settings, the changed ones in
        bold, and what the jet does there -- or one line saying why not."""
        app = self.app
        for w in self._res.winfo_children():
            w.destroy()
        self._limits_btn.pack_forget()
        pal = gui_widgets.palette()
        try:
            bg = ttk.Style().lookup("TFrame", "background") or pal["bg"]
        except tk.TclError:
            bg = pal["bg"]
        dot = self._dot
        dot.configure(background=bg)
        dot.delete("all")
        a = R.chosen
        parts = []                  # (text, emphasised)
        if R.tm is None or R.d is None or a is None:
            parts = [(R.why, False)]
        elif R.already:
            j = R.now_jet
            parts = [("Your settings already give %s %s"
                      % (_g(app._ft_d_show(j.fiber_diameter)),
                         gui_units.unit("fiber_d")), False),
                     ("lag %s mm" % _g(j.lag_distance), False),
                     ("%s × CTS" % _g(j.speed_ratio), False)]
            dot.create_oval(2, 2, 11, 11, fill=pal["select_bg"],
                            outline="")
        elif a.settings is None or not a.ok:
            parts = [("Out of reach: " + a.why + ".", False)]
            if a.limit is not None:
                self._limits_btn.pack(side="left", padx=(gui_fonts.SP["s"],
                                                          0))
            dot.create_oval(2, 2, 11, 11, outline=pal["hint"], width=1.5)
        else:
            s, n, j = a.settings, R.now, a.jet
            parts = [
                (app._ft_fmt("pressure", s.pressure),
                 abs(s.pressure - n.pressure) > 1e-6 * n.pressure),
                (app._ft_fmt("speed", s.speed),
                 abs(s.speed - n.speed) > 1e-9 * n.speed),
                (app._ft_fmt("temperature", s.temperature),
                 abs(s.temperature - n.temperature) > 1e-6)]
            if abs(s.bore - n.bore) > 1e-9:
                parts.append(("%s mm needle" % _g(2 * s.bore), True))
            parts += [("lag %s mm" % _g(j.lag_distance), False),
                      ("%s × CTS" % _g(j.speed_ratio), False)]
            dot.create_oval(2, 2, 11, 11, fill=pal["select_bg"],
                            outline="")
        for i, (text, strong) in enumerate(parts):
            if i:
                ttk.Label(self._res, text="·", style="Hint.TLabel").pack(
                    side="left", padx=gui_fonts.SP["xs"])
            lb = ttk.Label(self._res, text=text,
                           font="MewSection" if strong else "MewBody",
                           wraplength=760 if self.wide else 460)
            gui_form.mark(lb, "live")
            lb.pack(side="left")


class _PanelRetheme:
    def __init__(self, panel):
        self.panel = panel

    def __hash__(self):
        return id(self)

    def retheme(self):
        p = self.panel
        try:
            if p.winfo_exists():
                p._soon()
        except tk.TclError:
            pass


# ====================================================================== #
# the chart
# ====================================================================== #
class _TargetChart(tk.Canvas):
    """One line per held value of the Lines setting, the other two on the
    axes (`mew_target.AXES`): every point on a line gives the target fiber
    at that value and needle. Grey outside the window and where the fiber
    coils; a ring for now, the accent dot for the answer."""

    PAD_L, PAD_R, PAD_T, PAD_B = 54, 64, 24, 40
    #: how near the pointer must be to a line to snap to it, px
    SNAP = 14

    def __init__(self, panel, parent, width, height):
        super().__init__(parent, width=width, height=height,
                         highlightthickness=0, borderwidth=0,
                         cursor="crosshair")
        self.panel = panel
        self.H = height
        self._R = None
        self._ax = None
        self._lines = []          # [(value, [(x, y, px, py, ok), ...])]
        self._pad_r = self.PAD_R
        self.bind("<Motion>", self._on_motion, add="+")
        self.bind("<Leave>", lambda _e: self.delete("hover"), add="+")
        self.bind("<Button-1>", self._on_click, add="+")
        self.bind("<Configure>", self._on_configure, add="+")

    # -- geometry --------------------------------------------------------- #
    def _width(self):
        w = self.winfo_width()
        return w if w > 50 else int(self.cget("width"))

    def _on_configure(self, e):
        if self._R is not None and abs(e.width - getattr(self, "_drawn_w", 0)) > 1:
            self.draw(self._R)

    def fit(self, full_h, min_h, below=0):
        """Take the height left between the chart's top and the bottom of
        whatever scrolls it (the page, or the G-code window's edit box), less
        `below` for the result row under it -- `full_h` at most, `min_h` at
        least, so the chart is on screen when the panel opens."""
        h = full_h
        try:
            anc = self.master
            while anc is not None and not isinstance(anc, tk.Canvas):
                anc = anc.master
            if anc is not None:
                bottom = anc.winfo_rooty() + anc.winfo_height()
                room = bottom - self.winfo_rooty() - below
                if room > 0:
                    h = max(min_h, min(full_h, room))
        except tk.TclError:
            pass
        if h != self.H:
            self.H = h
            self.configure(height=h)

    def _plot(self):
        return (self.PAD_L, self.PAD_T, self._width() - self._pad_r,
                self.H - self.PAD_B)

    def _to_px(self, x, y):
        x0, y0, x1, y1 = self._plot()
        xl, xh, yl, yh = self._ax
        return (x0 + (x - xl) / (xh - xl) * (x1 - x0),
                y1 - (y - yl) / (yh - yl) * (y1 - y0))

    def _from_px(self, px, py):
        x0, y0, x1, y1 = self._plot()
        xl, xh, yl, yh = self._ax
        return (xl + (px - x0) / (x1 - x0) * (xh - xl),
                yl + (y1 - py) / (y1 - y0) * (yh - yl))

    def _settings(self, R, value, x, y):
        """The Settings at a chart point on the line held at `value`."""
        return dataclasses.replace(
            mew_target.Settings(1.0, 1.0, 20.0, R.bore),
            **{R.lines: value, R.xk: x, R.yk: y})

    # -- what is printable ------------------------------------------------ #
    def _why_not(self, R, s):
        """Why `s` cannot be printed, in a few words, or ""."""
        cts = R.tm.cts(s.pressure, s.temperature, R.bore)
        if cts is not None and s.speed < cts:
            return "the fiber coils here (below CTS)"
        out = R.box.why_outside(s)
        if out is not None:
            return "outside your %s window" % _WORD[out[0]]
        return ""

    # -- drawing ---------------------------------------------------------- #
    def _colours(self):
        pal = gui_widgets.palette()
        try:
            bg = ttk.Style().lookup("TFrame", "background") or pal["bg"]
        except tk.TclError:
            bg = pal["bg"]
        surf = pal.get("card", "#ffffff")
        hint = pal.get("hint", "#646a71")
        dark = sum(_hex(surf)) / 3 < 110
        return dict(bg=bg, surf=surf, fg=pal.get("fg", "#1c1e21"), hint=hint,
                    hair=pal.get("hairline", "#d9dce1"),
                    grid=_mix(surf, pal.get("hairline", "#d9dce1"), 0.6),
                    grey=_mix(surf, hint, 0.20 if dark else 0.13),
                    line=_mix(surf, hint, 0.85),
                    acc=pal.get("select_bg", "#2f6fd6"))

    def _axis_word(self, knob):
        app = self.panel.app
        word = {"pressure": "Pressure",
                "speed": app._ft_speed_word().capitalize(),
                "temperature": "Melt temperature"}[knob]
        return "%s (%s)" % (word, app._ft_show(knob)[1])

    def draw(self, R):
        self._R = R
        self._drawn_w = self._width()
        c = self._colours()
        self.configure(background=c["bg"])
        self.delete("all")
        self._lines = []
        x0, y0, x1, y1 = self._plot()
        self.create_rectangle(x0, y0, x1, y1, fill=c["surf"], outline="")
        if R.tm is None or R.now is None or R.xr is None:
            self.create_text((x0 + x1) / 2, (y0 + y1) / 2, text=R.why,
                             fill=c["hint"], font="MewHint",
                             width=max(80, x1 - x0 - 20))
            self.create_rectangle(x0, y0, x1, y1, outline=c["hair"])
            return
        self._ax = xl, xh, yl, yh = R.xr + R.yr
        app = self.panel.app
        # room on the right for the longest line label ("3000 mm/min")
        import tkinter.font as tkfont
        try:
            f = tkfont.nametofont("MewSection")
            w = max((f.measure(app._ft_fmt(R.lines, L.value))
                     for L in R.lines_data), default=0)
        except tk.TclError:
            w = 0
        pad = max(self.PAD_R, w + 12)
        if pad != self._pad_r:
            self._pad_r = pad
            self.delete("all")
            x0, y0, x1, y1 = self._plot()
            self.create_rectangle(x0, y0, x1, y1, fill=c["surf"],
                                  outline="")
        xshow = app._ft_show(R.xk)[0]
        yshow = app._ft_show(R.yk)[0]
        fx, fy = xshow(1.0), yshow(1.0)          # all three are linear
        xt = _nice_ticks(xl * fx, xh * fx, 6)
        yt = _nice_ticks(yl * fy, yh * fy, 5)
        for t in xt:
            x, _y = self._to_px(t / fx, yl)
            if x0 < x < x1:
                self.create_line(x, y0, x, y1, fill=c["grid"])
        for t in yt:
            _x, y = self._to_px(xl, t / fy)
            if y0 < y < y1:
                self.create_line(x0, y, x1, y, fill=c["grid"])
        self._draw_grey(R, c)
        self.create_rectangle(x0, y0, x1, y1, outline=c["hair"])
        for t in xt:
            x, _y = self._to_px(t / fx, yl)
            self.create_text(x, y1 + 4, text=_g(t, 4), anchor="n",
                             fill=c["hint"], font="MewHint")
        for t in yt:
            _x, y = self._to_px(xl, t / fy)
            self.create_text(x0 - 6, y, text=_g(t, 4), anchor="e",
                             fill=c["hint"], font="MewHint")
        self.create_text((x0 + x1) / 2, self.H - 2, anchor="s",
                         fill=c["hint"], font="MewHint",
                         text=self._axis_word(R.xk))
        self.create_text(10, (y0 + y1) / 2, angle=90, fill=c["hint"],
                         font="MewHint", text=self._axis_word(R.yk))
        if R.d is None:
            return
        self._draw_lines(R, c)
        # now, and the answer
        n = R.now
        if R.bore == n.bore:
            x, y = self._to_px(getattr(n, R.xk), getattr(n, R.yk))
            if x0 <= x <= x1 and y0 <= y <= y1:
                self.create_oval(x - 5, y - 5, x + 5, y + 5, fill=c["surf"],
                                 outline=c["fg"], width=2)
                left = x > x1 - 40
                self.create_text(x - 8 if left else x + 8, y + 3, text="now",
                                 anchor="ne" if left else "nw", fill=c["fg"],
                                 font="MewHint")
        a = R.chosen
        if a is not None and a.settings is not None and a.ok \
                and not R.already:
            x, y = self._to_px(getattr(a.settings, R.xk),
                               getattr(a.settings, R.yk))
            if x0 - 1 <= x <= x1 + 1 and y0 - 1 <= y <= y1 + 1:
                self.create_oval(x - 6, y - 6, x + 6, y + 6, fill=c["acc"],
                                 outline=c["surf"], width=2)

    def _boxed(self, x, y, text, anchor, fill, surf, font="MewHint",
               tags=()):
        tid = self.create_text(x, y, text=text, anchor=anchor, fill=fill,
                               font=font, tags=tags)
        bb = self.bbox(tid)
        if bb:
            r = self.create_rectangle(bb[0] - 2, bb[1], bb[2] + 2, bb[3],
                                      fill=surf, outline="", tags=tags)
            self.tag_lower(r, tid)
        return tid

    def _draw_grey(self, R, c):
        """Grey outside the window, and where the fiber coils (below CTS)
        on the highlighted line."""
        x0, y0, x1, y1 = self._plot()
        xl, xh, yl, yh = self._ax
        grey = c["grey"]
        bx, by = getattr(R.box, R.xk), getattr(R.box, R.yk)

        def rect(xa, xb, ya, yb):
            xa, xb = max(xa, xl), min(xb, xh)
            ya, yb = max(ya, yl), min(yb, yh)
            if xb <= xa or yb <= ya:
                return None
            pa, qa = self._to_px(xa, yb)
            pb, qb = self._to_px(xb, ya)
            self.create_rectangle(pa, qa, pb, qb, fill=grey, outline="")
            return pa, qa, pb, qb
        bands = [rect(bx[1], xh, yl, yh), rect(xl, bx[0], yl, yh),
                 rect(xl, xh, by[1], yh), rect(xl, xh, yl, by[0])]
        # the coil region, sampled on cells: CTS depends on pressure and
        # temperature, so on some charts it is no band
        hl = R.hl if R.hl is not None else getattr(R.now, R.lines)
        nx, ny = 60, 36
        cw, ch = (x1 - x0) / nx, (y1 - y0) / ny
        coil = []
        for j in range(ny):
            run = None
            for i in range(nx + 1):
                hit = False
                if i < nx:
                    x, y = self._from_px(x0 + (i + 0.5) * cw,
                                         y0 + (j + 0.5) * ch)
                    s = self._settings(R, hl, x, y)
                    if s.pressure > 0 and s.speed > 0:
                        cts = R.tm.cts(s.pressure, s.temperature, R.bore)
                        hit = cts is not None and s.speed < cts
                if hit and run is None:
                    run = i
                elif not hit and run is not None:
                    self.create_rectangle(x0 + run * cw, y0 + j * ch,
                                          x0 + i * cw + 0.5,
                                          y0 + (j + 1) * ch + 0.5,
                                          fill=grey, outline="")
                    coil.append((x0 + run * cw, y0 + j * ch, x0 + i * cw,
                                 y0 + (j + 1) * ch))
                    run = None
        if coil:
            ca = min(b[0] for b in coil)
            cb = max(b[2] for b in coil)
            ya = min(b[1] for b in coil)
            yb = max(b[3] for b in coil)
            for text in ("fiber coils\n(below CTS)", "coils"):
                tid = self.create_text((ca + cb) / 2, ya + 8, anchor="n",
                                       text=text, justify="center",
                                       fill=c["hint"], font="MewHint")
                bb = self.bbox(tid)
                if bb and bb[2] - bb[0] <= cb - ca - 8 \
                        and bb[3] - bb[1] <= yb - ya - 8:
                    break
                self.delete(tid)
        # say what the widest window band is, where there is room
        best = max((b for b in bands if b is not None),
                   key=lambda b: (b[2] - b[0]) * (b[3] - b[1]),
                   default=None)
        if best is not None:
            w, h = best[2] - best[0], best[3] - best[1]
            text = "outside your\nwindow" if w < 140 else \
                "outside your window"
            tid = self.create_text((best[0] + best[2]) / 2,
                                   (best[1] + best[3]) / 2, text=text,
                                   justify="center", fill=c["hint"],
                                   font="MewHint")
            bb = self.bbox(tid)
            if not bb or bb[2] - bb[0] > w - 6 or bb[3] - bb[1] > h - 4:
                self.delete(tid)

    def _draw_lines(self, R, c):
        x0, y0, x1, y1 = self._plot()
        app = self.panel.app
        hl, now_v = R.hl, getattr(R.now, R.lines)

        def same(a, b):
            return b is not None and _same_value(a, b)
        order = sorted(R.lines_data, key=lambda L: (same(L.value, hl),
                                                    same(L.value, now_v)))
        labels = []               # (edge, pos, text, colour, font)
        for L in order:
            is_hl, is_now = same(L.value, hl), same(L.value, now_v)
            colour = c["acc"] if is_hl else (c["fg"] if is_now
                                             else c["line"])
            width = 2.5 if is_hl else (1.75 if is_now else 1.25)
            pts = []
            for x, s, ok in L.pts:
                if s is None:
                    continue
                px, py = self._to_px(x, getattr(s, R.yk))
                pts.append((x, getattr(s, R.yk), px, py, ok))
            runs = self._clip(pts, y0, y1)
            if not runs:
                continue
            self._lines.append((L.value, [q for r in runs for q in r]))
            for run in runs:
                cur = [run[0]]
                for q in run[1:]:
                    if q[4] != cur[-1][4]:
                        cur.append(q)
                        self._polyline(cur, colour, width, cur[0][4])
                        cur = [q]
                    else:
                        cur.append(q)
                self._polyline(cur, colour, width, cur[0][4])
            text = app._ft_fmt(R.lines, L.value)
            font = "MewSection" if is_hl else "MewHint"
            last, first = runs[-1][-1], runs[0][0]
            if last[3] <= y0 + 0.5:
                labels.append(("top", last[2], text, colour, font))
            elif last[2] >= x1 - 0.5:
                labels.append(("right", last[3], text, colour, font))
            elif first[3] <= y0 + 0.5:
                labels.append(("top", first[2], text, colour, font))
            else:
                # leaves through the bottom: its name by its last point
                self._boxed(last[2] + 4, last[3] - 4, text, "sw", colour,
                            c["surf"], font=font)
        self._place_labels(labels, c)

    @staticmethod
    def _clip(pts, y0, y1):
        """Runs of a polyline inside y0..y1 (px), cut where it crosses."""
        runs, cur = [], []

        def cut(a, b, yc):
            t = (a[3] - yc) / (a[3] - b[3])
            return (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]),
                    a[2] + t * (b[2] - a[2]), yc, a[4])
        for i, q in enumerate(pts):
            inside = y0 <= q[3] <= y1
            if i and inside != (y0 <= pts[i - 1][3] <= y1):
                p = pts[i - 1]
                yc = y0 if (q[3] < y0 or p[3] < y0) else y1
                e = cut(p, q, yc)
                if inside:
                    cur = [e]
                else:
                    cur.append(e)
                    runs.append(cur)
                    cur = []
            if inside:
                cur.append(q)
        if len(cur) >= 2:
            runs.append(cur)
        return [r for r in runs if len(r) >= 2]

    def _polyline(self, run, colour, width, ok):
        if len(run) < 2:
            return
        xy = [q for r in run for q in (r[2], r[3])]
        if ok:
            self.create_line(*xy, fill=colour, width=width, capstyle="round",
                             joinstyle="round")
        else:
            self.create_line(*xy, fill=colour, width=max(1.0, width - 0.75),
                             dash=(4, 3))

    def _place_labels(self, labels, c):
        """Each line's temperature at its end: above the plot for a line
        leaving through the top, right of it for one leaving at the side,
        nudged apart so none overlap."""
        x0, y0, x1, y1 = self._plot()
        tops = sorted((l for l in labels if l[0] == "top"), key=lambda l: l[1])
        last = -1e9
        for _e, x, text, colour, font in tops:
            tid = self.create_text(0, 0, text=text, font=font, anchor="s")
            bb = self.bbox(tid)
            w = (bb[2] - bb[0]) if bb else 30
            x = max(x, last + w / 2 + 6 if last > -1e9 else x)
            x = min(x, x1 + self._pad_r - w / 2 - 2)
            self.coords(tid, x, y0 - 3)
            self.itemconfigure(tid, fill=colour)
            last = x + w / 2
        sides = sorted((l for l in labels if l[0] == "right"),
                       key=lambda l: l[1])
        ys = []
        for _e, y, text, colour, font in sides:
            ys.append(max(y, (ys[-1] + 15) if ys else y))
        # push the stack back up if it ran off the bottom
        over = (ys[-1] - (y1 + 6)) if ys else 0
        if over > 0:
            ys = [y - over for y in ys]
            for i in range(len(ys) - 2, -1, -1):
                ys[i] = min(ys[i], ys[i + 1] - 15)
        for (_e, _y, text, colour, font), y in zip(sides, ys):
            self.create_text(x1 + 5, y, text=text, anchor="w", fill=colour,
                             font=font)

    # -- the pointer ------------------------------------------------------ #
    def _snap(self, px, py):
        """(value, x, y, sx, sy) of the nearest line point within SNAP px,
        or None."""
        best = None
        for value, pts in self._lines:
            for a, b in zip(pts, pts[1:]):
                dx, dy = b[2] - a[2], b[3] - a[3]
                L = dx * dx + dy * dy
                t = 0.0 if L == 0 else max(0.0, min(1.0, (
                    (px - a[2]) * dx + (py - a[3]) * dy) / L))
                sx, sy = a[2] + t * dx, a[3] + t * dy
                dist = math.hypot(px - sx, py - sy)
                if best is None or dist < best[0]:
                    best = (dist, value, a[0] + t * (b[0] - a[0]),
                            a[1] + t * (b[1] - a[1]), sx, sy)
        if best is None or best[0] > self.SNAP:
            return None
        return best[1:]

    def _readout(self, x, y, text, colour):
        """A small boxed note by the pointer, kept inside the chart."""
        c = self._colours()
        tid = self.create_text(0, 0, text=text, anchor="nw", fill=colour,
                               font="MewHint", tags="hover")
        bb = self.bbox(tid)
        w = (bb[2] - bb[0]) if bb else 120
        h = (bb[3] - bb[1]) if bb else 14
        tx = x + 14 if x + 14 + w + 6 < self._width() else x - 14 - w
        ty = y - 14 - h if y - 14 - h > 2 else y + 14
        self.coords(tid, tx, ty)
        r = self.create_rectangle(tx - 5, ty - 3, tx + w + 5, ty + h + 3,
                                  fill=c["surf"], outline=c["hair"],
                                  tags="hover")
        self.tag_lower(r, tid)

    def _on_motion(self, e):
        R = self._R
        self.delete("hover")
        if R is None or R.tm is None or self._ax is None or R.xr is None:
            return
        x0, y0, x1, y1 = self._plot()
        if not (x0 <= e.x <= x1 and y0 <= e.y <= y1):
            return
        c = self._colours()
        app = self.panel.app
        hit = self._snap(e.x, e.y) if R.d is not None else None
        if hit is not None:
            value, x, y, sx, sy = hit
            self.create_oval(sx - 6, sy - 6, sx + 6, sy + 6,
                             outline=c["acc"], width=2, tags="hover")
            s = self._settings(R, value, x, y)
            why = self._why_not(R, s)
            text = app._ft_settings_text(s)
            text += ("\nCan't print: " + why) if why else "\nClick to pick"
            self._readout(sx, sy, text, c["fg"])
            return
        x, y = self._from_px(e.x, e.y)
        hl = R.hl if R.hl is not None else getattr(R.now, R.lines)
        s = self._settings(R, hl, x, y)
        head = "%s · %s" % (app._ft_fmt(R.xk, x), app._ft_fmt(R.yk, y))
        j = R.tm.jet(s) if s.pressure > 0 and s.speed > 0 else None
        if j is None:
            text = head
        else:
            why = self._why_not(R, s)
            text = "%s\n%s %s fiber at %s" % (
                head, _g(app._ft_d_show(j.fiber_diameter)),
                gui_units.unit("fiber_d"), app._ft_fmt(R.lines, hl))
            if why:
                text += " · " + why
        self._readout(e.x, e.y, text, c["hint"])

    def _on_click(self, e):
        R = self._R
        if R is None or R.tm is None or R.d is None or self._ax is None \
                or R.xr is None:
            return
        hit = self._snap(e.x, e.y)
        if hit is None:
            return
        value, x, y, _sx, _sy = hit
        if self._why_not(R, self._settings(R, value, x, y)):
            return
        self.panel.pick(value, x)
