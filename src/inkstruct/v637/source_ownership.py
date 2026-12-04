"""Check distinctive features of extracted parts in the context of the donor character."""

import numpy as np

from inkstruct.v631.alignment import normalized, stations
from inkstruct.v634.archive import reference


def comb_indices(region):
    # The three bars can share a continuous zigzag. A disconnected trail
    # containing only a short upright or down-right flick cannot be a bar.
    lines = region.lines
    span = np.ptp(np.vstack(lines), axis=0)
    keep = []
    for index, line in zip(region.indices, lines):
        size = np.ptp(line, axis=0)
        if size[0] > 0.28 * span[0] and size[0] > 0.8 * size[1]:
            keep.append(index)
    if not keep:
        return []
    points = [np.array(region.sample["strokes"][i], float)[:, :2] for i in keep]
    lo = np.min(np.vstack(points), axis=0)
    size = np.maximum(np.ptp(np.vstack(points), axis=0), 1e-8)
    for fraction in (0.35, 0.5, 0.65):
        ys = []
        for line in points:
            norm = (line - lo) / size
            for a, b in zip(norm[:-1], norm[1:]):
                if (a[0] <= fraction < b[0]) or (b[0] <= fraction < a[0]):
                    ys.append(a[1] + (b[1] - a[1]) * (fraction - a[0]) / (b[0] - a[0]))
        levels = []
        for y in sorted(ys):
            if not levels or y > levels[-1] + 0.15:
                levels.append(y)
        if len(levels) >= 3:
            return keep
    return []


def has_crossbar(region):
    pts = np.vstack(region.lines)
    lo = pts.min(0)
    width, height = np.maximum(np.ptp(pts, axis=0), 1e-8)
    for line in region.lines:
        p = stations((line - lo) / [width, height], 30)[0]
        for i, start in enumerate(p[:-1]):
            delta = p[i + 1 :] - start
            if np.any(
                (delta[:, 0] > 0.55)
                & (abs(delta[:, 1]) < 0.34)
                & (start[1] < 0.48)
                & (p[i + 1 :, 1] < 0.5)
            ):
                return True
    return False


def leading_stroke_taken(region, repo):
    refs = reference(repo.get(region.char))
    slots = repo.slots[region.char, region.path]
    paths = normalized([np.array(z, float)[:, :2] for z in region.sample["strokes"]])
    own = [stations(paths[i], 48)[0] for i in region.indices]
    other = [stations(s, 48)[0] for i, s in enumerate(paths) if i not in region.indices]
    if not other or not slots:
        return False
    # Both groups are measured before scaling the part to its target box:
    # scaling a truncated part can hide the missing top of the original.
    ref = stations(refs[min(slots)], 18)[0]

    def gaps(traces):
        return np.linalg.norm(ref[:, None] - np.vstack(traces), axis=2).min(axis=1)

    selected, excluded = gaps(own), gaps(other)
    if np.mean((excluded < 0.13) & (selected > excluded + 0.045)) >= 0.50:
        return True
    if repo.rows[region.char][region.path][3] != "right":
        return False
    ink = np.vstack(own)
    left, top = ink.min(0)
    width, height = np.ptp(ink, axis=0)
    for line in other:
        # The other side finishes high inside the selected side. Its final
        # segment is also near the expected first stroke of the recipient.
        if (
            line[0, 0] < left + 0.08 * width
            and line[-1, 0] > left + 0.33 * width
            and line[-1, 1] < top + 0.06 * height
            and line[-1, 0] - line[0, 0] > 0.18
            and np.linalg.norm(ref[:, None] - line[-12:], axis=2).min() < 0.12
        ):
            return True
    return False


def verify_source(kind, region, repo):
    if kind == "three-levels":
        return comb_indices(region)
    if kind == "crossbar" and not has_crossbar(region):
        return []
    if kind in ("beggar-top", "west-top") and leading_stroke_taken(region, repo):
        return []
    return region.indices


def partial_tail(kind, region, repo):
    # For 乞, the identifiable tail is the single 乙. For 要 the missing
    # member is the crown horizontal; the remaining paths stay together.
    skip = {"beggar-top": 2, "west-top": 1}.get(kind)
    if not skip or not leading_stroke_taken(region, repo):
        return None
    ids = repo.slots[region.char, region.path][skip:]
    if not ids or (len(ids) == 1 and len(region.indices) != 1):
        return None
    refs = reference(repo.get(region.char))
    target = [refs[i] for i in ids]

    def normalize_box(lines):
        stack = np.vstack(lines)
        return [(line - stack.min(0)) / np.maximum(np.ptp(stack, axis=0), 1e-8) for line in lines]

    expected = [stations(l, 24)[0] for l in normalize_box(target)]
    actual = np.vstack([stations(l, 48)[0] for l in normalize_box(region.lines)])
    gaps = [np.linalg.norm(l[:, None] - actual, axis=2).min(1).mean() for l in expected]
    if max(gaps) > 0.24 or np.mean(gaps) > 0.15:
        return None
    return skip
