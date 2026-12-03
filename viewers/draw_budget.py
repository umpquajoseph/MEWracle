"""draw_budget.py -- the ONE rule for how much a picture of a design may cost.

Every place that draws a design asks this module, and nothing else, whether a
picture fits: the G-code window's and the Scaffold designer's live preview
(`gui_preview`), the mandrel and five-axis previews, and the Simulation
(`gcode_player`, its own process). Generate and the files it writes never ask:
they are always built in full, whatever the size.

THE RULE
--------
A picture may use `SHARE` of the memory this computer HAS (`budget_bytes`):
not the memory that happens to be free at the moment, so the same design does
the same thing every time on the same computer, and a computer with more
memory draws larger designs in full. A process inside a Windows job with a
memory cap (the test rig's `heavy_run`) takes the same share of that CAP when
it is the smaller: the job's fixed limit, never the room left in it, which
moves with the process's own memory and drew the same design two ways on two
runs (2026-12-02). Only the system's commit limit, where an allocation would
fail rather than page, can lower the share further (less `MARGIN_BYTES`). On
an ordinary desktop it is far away, so the budget is the share alone.

A live drape (the preview's sag) must also stay under `LIVE_DRAPE_SAMPLES`,
however much memory there is: its time grows with its samples, and past that
the picture is no longer live (`drape_fits`).

A design that does not fit is drawn at REDUCED QUALITY, in one order:

  1. its sag is skipped (the fibers are drawn where they were laid);
  2. then its tubes become lines;
  3. and only lines too many even for that are thinned.

Never the other way round: a preview never thins the fibers of a sagged
picture to keep its sag, which is what drew a 30-layer scaffold as "raw
spaghetti" (2026-12-01). The page then says `REDUCED_NOTE` (or
`reduced_note("simulation")`) in one line, with an override button.

THE OVERRIDE (`full`) lifts all of it: the sag is computed however long it
takes and however much memory it needs, and every tube is drawn. If that runs
the computer out of memory, the user chose it. Without the override the rule
never fills the computer. Each limit can also be lifted on its own: ticking
"Sagging" or "3-D tubes" on the preview's bottom bar after the rule unticked
it lifts that one (`gui_preview._PreviewMixin._pv_full_for`).

"Reduce detail away from the camera" (the preview's view-following detail,
`gui_preview.build_detail`) is not a reduction in this sense: it is a quality
setting of its own, on by default, that draws full detail where the camera
looks and fits the rest into the same budget. Turned off, every point is
drawn, so a large design is reduced sooner.

History. Until 2026-12-02 each picture read the memory free at the moment it
was built and took a share of it: half for the preview's drawing, the free
memory less 512 MB for its drape, three quarters for the Simulation, half
again for a tube switch in the panel, with a fixed 16 M-sample cap in the drape
that no button lifted. The same scaffold could be refused once and drawn the
next time, and a rebuild got half the room the last picture had, because the
last picture still held its memory when the new one was sized.
"""

import math

#: the share of the computer's memory one picture may use. A quarter, so the
#: Design page's picture, the Simulation's (its own process) and Generate can
#: be up at once and still leave the computer half its memory. 3.9 GB on a
#: 16 GB computer: a 20 x 20 mm, 30-layer, 10 um scaffold sags and is drawn
#: in full there, and its Simulation draws 12-sided fibers (2.9 GB).
SHARE = 0.25
#: what a hard limit (a job's cap, the commit limit) keeps back
MARGIN_BYTES = 512 * 2 ** 20
#: the most samples a live drape takes (one per half its raster cell, about a
#: microsecond each on the 2026 laptop this was measured on). Past it the
#: preview skips the sag unless full quality is asked for.
LIVE_DRAPE_SAMPLES = 32_000_000

#: the one line a reduced picture shows, in the words asked for (2026-12-02)
REDUCED_NOTE = ("Displaying at reduced quality because it may take a long "
                "time to compute the preview")
#: the button beside it, on every page that draws a design
FULL_BUTTON = "Draw full quality anyway"

_TOTAL = []


def machine_bytes():
    """The physical memory this computer has (bytes), or None where it
    cannot be read. Read once: it does not change while the app runs."""
    if not _TOTAL:
        import vtk_helpers
        st = vtk_helpers.memory_status()
        _TOTAL.append(None if st is None else int(st["total_phys"]))
    return _TOTAL[0]


def budget_bytes(held=0):
    """The bytes one picture may use now: `SHARE` of `machine_bytes`, or of
    a job's fixed memory cap when that is smaller (`vtk_helpers.memory_status`'s
    `cap_limit`); less only when the system's commit limit is nearer (its
    `commit_room` plus `held`, the bytes the picture being replaced holds and
    gives back first, less `MARGIN_BYTES`). None when the computer's memory
    cannot be read: then nothing is reduced, as on a computer with room."""
    total = machine_bytes()
    if total is None:
        return None
    import vtk_helpers
    st = vtk_helpers.memory_status() or {}
    cap = st.get("cap_limit")
    budget = SHARE * (total if cap is None else min(total, int(cap)))
    room = st.get("commit_room")
    if room is not None:
        budget = min(budget, room + max(0, int(held or 0)) - MARGIN_BYTES)
    return int(max(0, budget))


def hard_bytes(held=0):
    """The bytes one picture can take before an allocation FAILS: this
    process's `hard_room` (a job's cap less what the job holds, or the
    commit the system can still make), plus `held`, less `MARGIN_BYTES`.
    The override ("Draw full quality anyway") lifts `budget_bytes`'s share,
    not this: past it nothing is drawn at all. None when it cannot be read.

    Asked for 2026-12-02: the override builds "however much memory it
    needs". On 2026-12-03 a 100-layer override under a 3.5 GB cap tried to
    tube all 9.5 M points (25.7 GB), the allocation failed, and the page
    kept the old picture under the new status line."""
    import vtk_helpers
    st = vtk_helpers.memory_status() or {}
    room = st.get("hard_room")
    if room is None:
        room = st.get("commit_room")
    if room is None:
        return None
    return int(max(0, room + max(0, int(held or 0)) - MARGIN_BYTES))


def fits(need_bytes, held=0, full=False):
    """Whether a picture costing `need_bytes` may be drawn: inside the
    budget; with the override (`full`), inside what the process can take at
    all (`hard_bytes`: an allocation past it fails, and VTK's aborts the
    whole app); always when the memory cannot be read."""
    budget = hard_bytes(held) if full else budget_bytes(held)
    return budget is None or need_bytes <= budget


def drape_fits(samples, bytes_per_sample, held=0, full=False):
    """Whether a live drape of `samples` may run: under `LIVE_DRAPE_SAMPLES`,
    and its memory (`bytes_per_sample` each) inside the budget. With the
    override (`full`): any count, inside what the process can take at all
    (`fits`)."""
    if not full and samples > LIVE_DRAPE_SAMPLES:
        return False
    return fits(samples * float(bytes_per_sample), held, full=full)


def drape_samples(paths, diameter):
    """The samples a flat or unrolled drape of `paths` takes at its finest:
    one per half diameter of fiber laid (the raster cell is one diameter
    unless the print's area grows it, which only lowers this)."""
    import numpy as np
    laid = 0.0
    for q in paths:
        if len(q) > 1:
            q = np.asarray(q)[:, :2]
            laid += float(np.sqrt((np.diff(q, axis=0) ** 2).sum(axis=1)).sum())
    return int(math.ceil(laid / (0.5 * float(diameter))))


def reduced_note(what="preview"):
    """`REDUCED_NOTE`, for the preview or the simulation."""
    if what == "preview":
        return REDUCED_NOTE
    return REDUCED_NOTE[:-len("preview")] + what
