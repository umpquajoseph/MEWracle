"""The droop law's constants: the ONE place they are defined.

The free midspan droop of a fibre bridging an unsupported span is paper Eq (7),

    depth = c * span**2              (mm; no diameter term)

with `c = SAG_COEFF` (mm^-1). Two readers take their numbers from here and from
nowhere else:

  * `gcode_to_fibers.sag_depth`, the solver's built-in law -- what every path
    droops by when nothing installs a law through `set_sag_law` (the plain
    command line, physics off, the preview drape's default argument, the tools);
  * `mew_physics.Calibration.sag_coeff` / `sag_span_exp`, the defaults of the
    rig calibration the physics paths build their law from
    (`MEWModel.bridge_sag_depth`), which a c edited on the Physics card replaces.

So at the defaults the two are the same law by construction, not by two
literals agreeing. Until 2026-12-02 the solver's built-in law was a different
one, 0.01 * span**2 / d, left over from before the paper's law existed: at a
10 um fibre it drooped 2.9 times deeper, and the paths that installed nothing
(main's live preview among them) used it for five months unnoticed.

c is ONE rig calibration (a single-condition visual anchor), NOT fitted to sag
data; the span**2 exponent is grounded (a viscous catenary). The provenance and
the open fit are on `Calibration`'s sag block in `physics/mew_physics.py`.

Plain constants and no imports, so the numpy-free physics core and the
physics-free solver can both read it.
"""

# c in depth = c * span**2, mm^-1. 6 significant figures so it round-trips the
# profile store (= the old 0.004 / sag_diam_ref 0.01171, folded).
SAG_COEFF = 0.341588

# The span exponent. 2 = the viscous catenary: developed sag (>> d) is
# stretching-dominated. The solver's sampling step assumes it (SAG_STEP_D).
SAG_SPAN_EXP = 2.0
