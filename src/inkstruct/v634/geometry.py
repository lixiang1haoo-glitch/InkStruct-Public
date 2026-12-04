"""Geometry tests used for intact pen trajectories and their structural witnesses."""

import itertools

import numpy as np

from ..trajectory_experiment import crossing_pairs
from ..v631.alignment import stations
from ..v631.connected import slots
from ..v631.contacts import contact_pairs


def split(g, parent, kids, lines, ids):
    lay = parent.layout
    if lay not in ("⿰", "⿱", "⿲", "⿳") or len(kids) not in (2, 3):
        return None
    ax = int(lay in ("⿱", "⿳"))

    def axis(indices):
        return np.concatenate([np.array(g.strokes[i].median)[:, ax] for i in indices])

    kids = sorted(kids, key=lambda p: np.mean(axis(slots(g, p))))
    regions = [axis(slots(g, p)) for p in kids]
    ref = np.concatenate(regions)
    den = np.ptp(ref)
    if den < 1e-06:
        return None
    pen = [(min(lines[i][:, ax]), max(lines[i][:, ax]), i) for i in ids]
    pen.sort()
    lo = pen[0][0]
    scale = max((v[1] for v in pen)) - lo
    if scale < 1e-06:
        return None
    gaps = []
    for i in range(1, len(pen)):
        a = max((v[1] for v in pen[:i]))
        b = pen[i][0]
        if b - a > 0.012 * scale:
            gaps.append((i, ((a + b) / 2 - lo) / scale))
    centers = [((a.max() + b.min()) / 2 - ref.min()) / den for a, b in zip(regions, regions[1:])]
    ways = [
        z
        for z in itertools.combinations(gaps, len(centers))
        if all((abs(v[1] - u) <= 0.12 for v, u in zip(z, centers)))
    ]
    if len(ways) != 1:
        return None
    borders = [0] + [v[0] for v in ways[0]] + [len(pen)]
    return [(p, sorted((v[2] for v in pen[a:b]))) for p, a, b in zip(kids, borders, borders[1:])]


def identity(g, p, parent):
    return (p.canonical, p.glyph_variant, p.role, parent.layout, len(slots(g, p)))


def has_contact(a, b):
    # A tap has a single recorded vertex. Give only the clearance check a zero-length segment.
    if len(a) == 1:
        a = np.repeat(a, 2, axis=0)
    if len(b) == 1:
        b = np.repeat(b, 2, axis=0)
    return (bool(contact_pairs([a, b], 1e-08)), bool(crossing_pairs([a, b])))


def bounds(ls):
    p = np.concatenate(ls)
    return (p.min(0), p.max(0))


def relation(A, B):
    ls, lo, hi = A
    rs, a, b = B
    if np.any(hi + 1e-08 < a) or np.any(b + 1e-08 < lo):
        return 0
    level = 0
    for l in ls:
        low, high = (l.min(0), l.max(0))
        for r in rs:
            if np.any(high + 1e-08 < r.min(0)) or np.any(r.max(0) + 1e-08 < low):
                continue
            hit, cross = has_contact(l, r)
            if cross:
                return 2
            if hit:
                level = 1
    return level


def pack(ls):
    return (ls, *bounds(ls))


def arc(lines, n=56):
    pos = []
    total = sum((max(np.linalg.norm(np.diff(l, axis=0), axis=1).sum(), 0.0001) for l in lines))
    for l in lines:
        d = np.r_[0, np.cumsum(np.linalg.norm(np.diff(l, axis=0), axis=1))]
        t = np.linspace(0, d[-1], max(3, round(n * d[-1] / total)))
        pos.append(np.stack([np.interp(t, d, l[:, k]) for k in [0, 1]], 1))
    return np.concatenate(pos)


def cloud(lines):
    v = arc(lines)
    lo = v.min(0)
    hi = v.max(0)
    q = max(hi - lo)
    if q < 1e-07:
        return np.zeros((1, 2))
    return (v - (lo + hi) * 0.5) / q


def distance(a, b):
    d = np.linalg.norm(a[:, None] - b, axis=-1)
    u = d.min(1)
    v = d.min(0)
    return (max(u.mean(), v.mean()), max(np.quantile(u, 0.9), np.quantile(v, 0.9)))


def clip(l, frac=0.7):
    if len(l) < 2:
        return l
    ar = np.r_[0, np.cumsum(np.linalg.norm(np.diff(l, axis=0), axis=1))]
    length = ar[-1] * frac
    stop = min(len(l) - 1, max(1, int(np.searchsorted(ar, length))))
    p = l[stop - 1] + (l[stop] - l[stop - 1]) * (
        (length - ar[stop - 1]) / max(1e-12, ar[stop] - ar[stop - 1])
    )
    return np.concatenate([l[:stop], p[None, :]])


def corrupt(ls):
    if len(ls) > 1:
        for j in range(len(ls)):
            yield ("drop", ls[:j] + ls[j + 1 :])
    j = int(np.argmax([np.linalg.norm(np.diff(l, axis=0), axis=1).sum() for l in ls]))
    yield ("trim", ls[:j] + [clip(ls[j])] + ls[j + 1 :])


def signature(lines):
    p = np.vstack(lines)
    span = np.ptp(p, axis=0).max()
    return np.asarray([stations((l - (p.min(0) + p.max(0)) / 2) / span, 16)[0] for l in lines])


def linecost(ls, ref):
    a = cloud(ls)
    b = cloud(ref)
    z = distance(a, b)
    return float(sum(z) * 0.5)


def families(g, n):
    by = {k.component_id: k for k in g.components}
    return [by[j] for j in n.children_ids]
