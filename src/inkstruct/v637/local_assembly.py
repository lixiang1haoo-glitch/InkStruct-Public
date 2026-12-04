"""Use the drawn local support and verify the provenance of connected lower strokes."""

import numpy as np

from inkstruct.v631.alignment import normalized, stations
from inkstruct.v634.archive import Region, reference
from inkstruct.v634.geometry import bounds


def sample(line, n=48):
    return stations(line, n)[0]


def takes_roof(region, repo):
    slots = repo.slots[region.char, region.path]
    if len(slots) != 5 or min(slots) < 3:
        return False
    refs = reference(repo.get(region.char))
    ink = normalized([np.asarray(line)[:, :2] for line in region.sample["strokes"]])
    roof = np.vstack([sample(refs[i]) for i in (slots[0] - 2, slots[0] - 1)])
    foot = np.vstack([sample(refs[i]) for i in slots])
    # Test the travel in the source word before any vertical compression.
    for i in region.indices:
        p = sample(ink[i])
        dr = np.linalg.norm(p[:, None] - roof, axis=-1).min(1)
        df = np.linalg.norm(p[:, None] - foot, axis=-1).min(1)
        if np.count_nonzero((dr < 0.09) & (df > dr + 0.05)) >= 5 and df[-1] < 0.15:
            return True
    return False


def rejected_roof_crops(archive, samples, repo):
    result = []
    for entry in archive["bank"]:
        region = Region(samples[entry["sample"]], entry["path"], entry["indices"])
        if repo.shared_forms.get((region.char, region.path)) == "ding-foot" and takes_roof(
            region, repo
        ):
            result.append((entry["sample"], entry["path"], entry["indices"]))
    return result


def walk_donors(samples, repo):
    offers = []
    for row in samples:
        c = row["character"]
        for path, (_, label, _, position, *_) in repo.rows[c].items():
            ids = repo.slots[c, path]
            if (
                label != "走"
                or position not in ("surround-bottom-left", "lower-left")
                or len(ids) != 7
            ):
                continue
            ref = reference(repo.get(c))
            tail = ids[2:]
            other = np.vstack([sample(l) for j, l in enumerate(ref) if j not in tail])
            anchors = [sample(ref[i]) for i in tail]
            raw = normalized([np.asarray(l)[:, :2] for l in row["strokes"]])
            for j, line in enumerate(raw):
                p = sample(line, 60)
                d = np.array([np.linalg.norm(a[:, None] - p, axis=-1).min(1) for a in anchors])
                own = np.linalg.norm(p[:, None] - np.vstack(anchors), axis=-1).min(1)
                rival = np.linalg.norm(p[:, None] - other, axis=-1).min(1)
                # Starts on the long horizontal, ends under the enclosed
                # part, and visits all five slots without taking its ink.
                if (
                    np.linalg.norm(p[0] - anchors[0][0]) < 0.18
                    and np.linalg.norm(p[-1] - anchors[-1][-1]) < 0.17
                    and p[-1, 0] - p[0, 0] > 0.50
                    and p[-1, 1] > p[0, 1] + 0.11
                    and d.mean(1).max() < 0.14
                    and (rival + 0.055 < own).mean() < 0.12
                ):
                    offers.append((float(d.mean()), Region(row, path + "/last-five", [j])))
    return sorted(offers, key=lambda v: v[0])


def attach_feet(engine, groups, upper, lower, label):
    if upper not in groups or lower not in groups or len(lower) != 2:
        return False
    _, carrier, lines = groups[upper]
    key, region, feet = groups[lower]
    if not carrier or not region or len(feet) != 2 or len(lines) < 2:
        return False
    # Identify the lower subcomponent on actual pen lifts. A stroke that
    # spans both parts of 音 must not be silently cut at the boundary.
    if carrier.path == "root":
        ids = [
            p
            for p, r in engine.repo.rows[carrier.char].items()
            if r[1] == label and r[3] == "bottom"
        ]
        if not ids:
            return False
    sorted_lines = sorted(lines, key=lambda l: (l[:, 1].min() + l[:, 1].max()) / 2)
    cuts = [
        (
            min(l[:, 1].min() for l in sorted_lines[i:])
            - max(l[:, 1].max() for l in sorted_lines[:i]),
            i,
        )
        for i in range(1, len(sorted_lines))
    ]
    gap, cut = max(cuts)
    review_seat = any(
        role == "local-seat" for role, _ in engine.repo.outline_roles.get(engine.active_char, ())
    )
    # Two separately drawn halves can overlap in height when the roof is
    # slanted. Confirm that the lower half is distinctly below the upper.
    separate_pair = (
        review_seat
        and len(lines) == 2
        and carrier.path == "root"
        and np.mean(sorted_lines[1][:, 1]) - np.mean(sorted_lines[0][:, 1]) > 0.16
    )
    if gap < -0.015 and not separate_pair:
        return False
    day = np.vstack([sample(l, 96) for l in sorted_lines[cut:]])
    lo, hi = day.min(0), day.max(0)
    refs = [engine.active_refs[i] for i in lower]
    rlo, rhi = bounds(refs)
    height = rhi[1] - rlo[1]
    # A short isolated left leg sitting well below its neighbor is the
    # failure under review. Preserve joined and already seated renderings.
    outside_left = review_seat and feet[0][0, 0] < lo[0] - 0.12 * (hi[0] - lo[0])
    if min(hi - lo) < 0.04 or (
        not outside_left
        and (feet[0][0, 1] - feet[1][0, 1] < 0.22 * height or np.ptp(feet[0][:, 1]) > 0.72 * height)
    ):
        return False
    day_refs = [engine.active_refs[i] for i in upper[-4:]]
    src_lo, src_hi = bounds(day_refs)
    placed = []
    for leg, ref in zip(feet, refs):
        frac = np.clip((ref[0, 0] - src_lo[0]) / (src_hi[0] - src_lo[0]), 0.12, 0.75)
        x = lo[0] + frac * (hi[0] - lo[0])
        near = day[abs(day[:, 0] - x) < 0.14 * (hi[0] - lo[0])]
        if not len(near):
            return False
        anchor = np.array([x, np.quantile(near[:, 1], 0.96) + 0.006])
        # Seat each pen-down at the local lower contour, retaining the lower
        # envelope of the target and the original shape of the author's leg.
        side = np.argmin(ref[:, 0]) if len(placed) == 0 else np.argmax(ref[:, 0])
        dx = leg[:, 0].min() - leg[0, 0] if not placed else leg[:, 0].max() - leg[0, 0]
        dy = leg[:, 1].max() - leg[0, 1]
        if abs(dx) < 1e-6 or dy < 1e-6:
            return False
        axes = np.clip(
            [(ref[side, 0] - anchor[0]) / dx, (ref[:, 1].max() - anchor[1]) / dy], 0.55, 2.5
        )
        axes = np.minimum(axes, axes.min() * 1.3)
        placed.append((leg - leg[0]) * axes + anchor)
    groups[lower] = (key, region, placed)
    return True


def assemble(engine, graph, glyph):
    c = graph.character
    if glyph["category"] == "R":
        return glyph
    attachments = engine.repo.attachments.get(c, ())
    targets = [
        tuple(engine.repo.slots[c, n.path])
        for n in graph.components
        if engine.walk_tails
        and n.glyph_variant == "shi-foot"
        and len(engine.repo.slots[c, n.path]) == 5
        and engine.repo.rows[c][engine.repo.rows[c][n.path][0]][3] == "surround-bottom-left"
    ]
    if not attachments and not targets:
        return glyph
    from .reviewed_placement import grouped

    groups = grouped(glyph, engine.samples)
    changes = []
    for u, l, label in attachments:
        if attach_feet(
            engine, groups, tuple(engine.repo.slots[c, u]), tuple(engine.repo.slots[c, l]), label
        ):
            changes.append("儿的两个起笔接到日的下沿")
    for ids in targets:
        if not all((i,) in groups for i in ids):
            continue
        region = next((reg for _, reg in engine.walk_tails if reg.char != c), None)
        if region is None:
            continue
        low, high = bounds(region.lines)
        a, b = bounds([engine.active_refs[i] for i in ids])
        axes = (b - a) / np.maximum(high - low, 1e-8)
        placed = [(l - (low + high) / 2) * axes + (a + b) / 2 for l in region.lines]
        for i in ids:
            del groups[(i,)]
        groups[ids] = ("承托下部五笔", region, placed)
        changes.append("采用包围结构中从横到末捺的完整连续原迹")
    if not changes:
        return glyph
    kind = (
        "M"
        if any(r is None for _, r, _ in groups.values())
        else "A"
        if any(r.path == "single" for _, r, _ in groups.values())
        else "P"
    )
    result = engine.output(c, kind, [(ids, *value) for ids, value in groups.items()])
    result["local_repairs"] = changes
    return result
