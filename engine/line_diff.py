"""line_diff -- `difflib`'s line diff, the same answer, fast on big files. No Tk.

`opcodes(a, b)` returns exactly what
``difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()`` does:
the same matching blocks, so the same opcodes, for any two lists of
hashable items. It is the same algorithm, organised differently.

WHY. difflib finds the longest common run of lines, then does the same on the
two sides of it, and so on down. Each search walks every line of its stretch
against every place that line occurs in the other list. On a scaffold's
g-code most lines recur once per layer of the same angle, and the search
nearest the top covers nearly the whole file at every step down. The G-code
page's click-a-fiber map of a 100-layer, 200,000-line scaffold took 37 s
there (2026-12-02), and its picture waited for it.

HOW. A "run" is a stretch where a[i:i+k] == b[j:j+k] that cannot grow at
either end. difflib's longest match inside any stretch a[alo:ahi] x
b[blo:bhi] is always one of these runs cut to that stretch, ties going to the
smallest i, then the smallest j (`difflib.SequenceMatcher.
find_longest_match`'s own contract). So the runs are found once, for the
whole file, and each of difflib's searches becomes a pick among the runs
that reach into its stretch:

  * a run starts at (i, j) when a[i] == b[j] and the lines before them
    differ (or either is the first line); it ends where the lines after
    them differ. Grouping each line by its neighbour finds every start and
    every end without visiting the pairs inside a run, so the cost is the
    number of runs, not the number of equal-line pairs;
  * the k-th start and the k-th end on one diagonal (j - i) are one run;
  * the search tree is difflib's own (`get_matching_blocks`), with each
    stretch handed only the runs that reached into its parent's.

The run count is the size of the problem. A text whose lines repeat with no
structure (every line followed by a different one each time it appears)
has more runs than `RUN_BUDGET`; it goes to difflib itself, unchanged and
slow, rather than taking the memory.
"""

from __future__ import annotations

import difflib

import numpy as np

#: the most run starts (and as many ends) worked out before handing the
#: diff to difflib: each costs about 50 bytes while the runs are found.
RUN_BUDGET = 3_000_000


def opcodes(a, b):
    """``difflib.SequenceMatcher(None, a, b, autojunk=False)
    .get_opcodes()``, as a list of 5-tuples."""
    a, b = list(a), list(b)
    blocks = matching_blocks(a, b)
    if blocks is None:
        return [tuple(op) for op in difflib.SequenceMatcher(
            None, a, b, autojunk=False).get_opcodes()]
    i = j = 0
    ops = []
    for ai, bj, size in blocks:
        tag = ""
        if i < ai and j < bj:
            tag = "replace"
        elif i < ai:
            tag = "delete"
        elif j < bj:
            tag = "insert"
        if tag:
            ops.append((tag, i, ai, j, bj))
        i, j = ai + size, bj + size
        if size:
            ops.append(("equal", ai, i, bj, j))
    return ops


def matching_blocks(a, b):
    """difflib's `get_matching_blocks()` for lists `a` and `b` (adjacent
    blocks merged, the ``(len(a), len(b), 0)`` sentinel last), or None when
    the two have more runs than `RUN_BUDGET`."""
    la, lb = len(a), len(b)
    ids = {}
    ai = np.fromiter((ids.setdefault(x, len(ids)) for x in a), np.int64, la)
    get = ids.get
    bi = np.fromiter((get(x, -1) for x in b), np.int64, lb)
    found = []
    if la and lb:
        runs = _runs(ai, bi)
        if runs is None:
            return None
        found = _search(runs, la, lb)
    found.sort()
    i1 = j1 = k1 = 0
    out = []
    for i2, j2, k2 in found:
        if i1 + k1 == i2 and j1 + k1 == j2:
            k1 += k2
        else:
            if k1:
                out.append((i1, j1, k1))
            i1, j1, k1 = i2, j2, k2
    if k1:
        out.append((i1, j1, k1))
    out.append((la, lb, 0))
    return out


def _spans(lo, hi):
    """arange(lo[k], hi[k]) for every k, joined (hi >= lo)."""
    n = hi - lo
    total = int(n.sum())
    if not total:
        return np.zeros(0, np.int64)
    first = np.concatenate(([0], np.cumsum(n)[:-1]))
    return np.repeat(lo - first, n) + np.arange(total, dtype=np.int64)


def _pairs(ai, bi, na, nb, width):
    """Every (i, j) with ai[i] == bi[j] and na[i] != nb[j] -- the line is
    the same, its neighbour (na, nb) is not -- as two arrays, or None past
    `RUN_BUDGET`. `bi` is -1 where b's line is not in a; neighbours past an
    end are -2 in a and -3 in b, so they never agree."""
    jb = np.flatnonzero(bi >= 0)
    key = bi[jb] * width + (nb[jb] + 3)
    order = np.argsort(key, kind="stable")
    key, jb = key[order], jb[order]
    lo = np.searchsorted(key, ai * width, "left")
    hi = np.searchsorted(key, (ai + 1) * width, "left")
    mine = ai * width + (na + 3)
    s = np.searchsorted(key, mine, "left")
    e = np.searchsorted(key, mine, "right")
    n1, n2 = s - lo, hi - e
    if int(n1.sum()) + int(n2.sum()) > RUN_BUDGET:
        return None
    ia = np.arange(len(ai), dtype=np.int64)
    return (np.concatenate((np.repeat(ia, n1), np.repeat(ia, n2))),
            np.concatenate((jb[_spans(lo, s)], jb[_spans(e, hi)])))


def _runs(ai, bi):
    """Every run as (i0, j0, length) arrays, or None past `RUN_BUDGET`."""
    width = int(max(ai.max(), bi.max())) + 5
    starts = _pairs(ai, bi, np.concatenate(([-2], ai[:-1])),
                    np.concatenate(([-3], bi[:-1])), width)
    if starts is None:
        return None
    ends = _pairs(ai, bi, np.concatenate((ai[1:], [-2])),
                  np.concatenate((bi[1:], [-3])), width)
    if ends is None:
        return None
    si, sj = starts
    ei, ej = ends
    if len(si) != len(ei):          # a run has one start and one end
        raise AssertionError("line_diff: run starts and ends do not pair")
    o1 = np.lexsort((si, sj - si))
    o2 = np.lexsort((ei, ej - ei))
    si, sj = si[o1], sj[o1]
    return si, sj, ei[o2] - si + 1


def _search(runs, la, lb):
    """difflib's `get_matching_blocks` search, unmerged: in each stretch the
    longest run cut to it (smallest i, then smallest j, on a tie), then the
    stretches before and after it."""
    I0, J0, L = runs
    out = []
    stack = [(0, la, 0, lb, np.arange(len(I0), dtype=np.int64))]
    while stack:
        alo, ahi, blo, bhi, idx = stack.pop()
        i0, j0 = I0[idx], J0[idx]
        s = np.maximum(np.maximum(alo - i0, blo - j0), 0)
        n = np.minimum(np.minimum(ahi - i0, bhi - j0), L[idx]) - s
        inside = n > 0
        if not inside.any():
            continue
        idx, i0, j0, s, n = (idx[inside], i0[inside], j0[inside], s[inside],
                             n[inside])
        k = int(n.max())
        top = np.flatnonzero(n == k)
        i = i0[top] + s[top]
        top = top[i == i.min()]
        t = top[np.argmin(j0[top] + s[top])]
        i, j = int(i0[t] + s[t]), int(j0[t] + s[t])
        out.append((i, j, k))
        if alo < i and blo < j:
            stack.append((alo, i, blo, j, idx))
        if i + k < ahi and j + k < bhi:
            stack.append((i + k, ahi, j + k, bhi, idx))
    return out
