"""Author-independent checks on continuous pen-down geometry in reviewed structural roles."""

import numpy as np

from inkstruct.v631.alignment import normalized, stations
from inkstruct.v634.archive import Region, reference
from inkstruct.v636.singles import StrokePool, profile


def intervals(lines):
    for line in lines:
        pts = stations(line, 32)[0]
        for stride in (4, 8, 15, 24, 31):
            yield pts[:-stride], pts[stride:]


def part_complete(kind, lines):
    if not kind:
        return True
    all_points = np.vstack(lines)
    low = all_points.min(0)
    span = np.ptp(all_points, axis=0)
    if min(span) < 1e-8:
        return False
    scaled = [(line - low) / span[0] for line in lines]
    segments = list(intervals(scaled))
    a = np.vstack([v[0] for v in segments])
    b = np.vstack([v[1] for v in segments])
    dx, dy = (b - a).T
    bars = (dx > 0.43) & (abs(dy) < 0.72 * dx)
    if not bars.any():
        return False
    if kind == "two-bars":
        runs = []
        for line in scaled:
            pts = stations(line, 40)[0]
            vx, vy = np.diff(pts, axis=0).T
            forward = (vx > 0) & (abs(vy) < vx * 1.1)
            edges = np.flatnonzero(np.diff(np.r_[False, forward, False]))
            for start, end in edges.reshape(-1, 2):
                p, q = pts[start], pts[end]
                if q[0] - p[0] > 0.38:
                    runs.append((p, q))
        for i, (p, q) in enumerate(runs):
            for r, s in runs[:i]:
                left = max(p[0], r[0])
                right = min(q[0], s[0])
                if right - left < 0.25:
                    continue
                mid = (left + right) / 2
                y1 = np.interp(mid, [p[0], q[0]], [p[1], q[1]])
                y2 = np.interp(mid, [r[0], s[0]], [r[1], s[1]])
                if abs(y1 - y2) > 0.3 * span[1] / span[0]:
                    return True
        return False
    # Measure two distinct uprights across the writer's own top bar. The
    # residual relative to the slanted bar handles inclined handwriting.
    for i in np.flatnonzero(bars & (dx >= max(dx[bars]) * 0.87)):
        slope = dy[i] / dx[i]
        ra = a[:, 1] - a[i, 1] - slope * (a[:, 0] - a[i, 0])
        rb = b[:, 1] - a[i, 1] - slope * (b[:, 0] - a[i, 0])
        depth = 0.08 * span[1] / span[0]
        crosses = (
            (np.minimum(ra, rb) < -depth)
            & (np.maximum(ra, rb) > depth)
            & (abs(rb - ra) > 0.74 * abs(dx))
        )
        where = a[:, 0] - ra * dx / np.where(abs(rb - ra) > 1e-8, rb - ra, 1)
        where = where[crosses & (where >= a[i, 0] - 0.08) & (where <= b[i, 0] + 0.08)]
        if len(where) > 1 and np.ptp(where) > 0.24 and where.min() < 0.61 and where.max() > 0.42:
            return True
    return False


def frame_shape(line):
    pts = stations(line, 36)[0]
    size = np.ptp(pts, axis=0)
    if min(size) < 1e-7:
        return False
    x, y = ((pts - pts.min(axis=0)) / size).T
    corners = np.flatnonzero((x > 0.73) & (y < 0.30) & (x - x[0] > 0.44))
    if not len(corners) or y[0] > 0.40:
        return False
    stem = np.flatnonzero(y > 0.77)
    if not len(stem) or stem[0] <= corners[0]:
        return False
    side = x[corners[-1] : stem[0] + 1]
    return (
        len(side) > 1
        and side.min() > 0.57
        and np.maximum(np.diff(side), 0).sum() < 0.22
        and y[-1] > 0.42
        and size[0] > 0.20 * size[1]
        and size[1] > 0.16 * size[0]
    )


class FrameStrokePool(StrokePool):
    def __init__(self, records, samples, structures, strict, frame_slots):
        super().__init__(records, samples, structures, strict)
        self.frames = frame_slots
        self.frame_donors = []
        self.frame_choices = {}
        slots = {(digest, raw): slot for digest, raw, slot, _ in records}
        known = set()
        for region, center, radius in self.regions:
            slot = slots[region.sample["digest"], region.indices[0]]
            if (region.char, slot) in frame_slots and frame_shape(region.lines[0]):
                self.frame_donors.append((region, center, radius))
                known.add((region.sample["digest"], region.indices[0]))
        # A connected character can still contain a separate outer fold. Match that
        # physical path in the donor's complete character, including competing slots.
        frame_chars = {char for char, _ in frame_slots}
        for digest, sample in samples.items():
            char = sample["character"]
            if char not in frame_chars:
                continue
            graph = structures.graph(char)
            frame_indices = {i for i in range(len(graph.strokes)) if (char, i) in frame_slots}
            if not frame_indices:
                continue
            refs = np.asarray([stations(line, 16)[0] for line in reference(graph)])
            physical = [np.array(line)[:, :2] for line in sample["strokes"]]
            for raw, line in enumerate(normalized(physical)):
                if strict and (digest, raw) not in slots:
                    continue
                if (digest, raw) in known or not frame_shape(line):
                    continue
                gaps = np.linalg.norm(stations(line, 16)[0] - refs, axis=-1)
                costs = gaps.mean(1) + 0.25 * (gaps[:, 0] + gaps[:, -1])
                best = int(np.argmin(costs))
                if best not in frame_indices or costs[best] > 0.30 or gaps[best].max() > 0.37:
                    continue
                if len(costs) > 1 and np.partition(costs, 1)[1] - costs[best] < 0.055:
                    continue
                region = Region(sample, "single", [raw])
                _, center, radius = profile(region.lines[0])
                self.frame_donors.append((region, center, radius))
        self.frame_keys = {(r.sample["digest"], r.indices[0]) for r, _, _ in self.frame_donors}
        self.soil_slots = {}
        self.soil_donors = {}
        repo = structures.repo
        for (char, path), form in repo.shared_forms.items():
            if form == "soil-left":
                ids = repo.slots[char, path]
                if len(ids) == 3:
                    self.soil_slots.update({(char, i): pos for pos, i in enumerate(ids)})
        if self.soil_slots:
            soil_chars = {char for char, _ in self.soil_slots}
            for sample in samples.values():
                char = sample["character"]
                if char not in soil_chars:
                    continue
                graph = structures.graph(char)
                ids = [i for i in range(len(graph.strokes)) if (char, i) in self.soil_slots]
                if not ids:
                    continue
                refs = np.array([stations(l, 12)[0] for l in reference(graph)])
                lines = normalized([np.array(l)[:, :2] for l in sample["strokes"]])
                for i, line in enumerate(lines):
                    if strict and (sample["digest"], i) not in slots:
                        continue
                    pts = stations(line, 12)[0]
                    gaps = np.linalg.norm(pts - refs, axis=-1)
                    cost = gaps.mean(1) + 0.25 * (gaps[:, 0] + gaps[:, -1])
                    slot = int(np.argmin(cost))
                    if slot not in ids or cost[slot] > 0.24 or gaps[slot].max() > 0.25:
                        continue
                    raw, _, _ = profile(line)
                    error = np.linalg.norm(raw - profile(refs[slot])[0], axis=-1).mean()
                    if error < 0.35 and np.partition(cost, 1)[1] - cost[slot] > 0.045:
                        pos = self.soil_slots[char, slot]
                        self.soil_donors.setdefault(pos, []).append(
                            (error + cost[slot], Region(sample, "single", [i]))
                        )

    def choice(self, char, slot, median, target, variant):
        role = self.soil_slots.get((char, slot))
        pool = [v for v in self.soil_donors.get(role, ()) if v[1].char != char]
        if pool:
            _, reg = sorted(pool, key=lambda p: p[0])[variant % len(pool)]
            _, center, radius = profile(reg.lines[0])
            _, dest, size = profile(target)
            return reg, [(reg.lines[0] - center) * size / radius + dest]
        original = super().choice(char, slot, median, target, variant)
        if (char, slot) not in self.frames:
            return original
        if (
            variant == 0
            and original
            and (original[0].sample["digest"], original[0].indices[0]) in self.frame_keys
        ):
            return original
        key = char, slot
        if key not in self.frame_choices:
            shape, center, radius = profile(target)
            options = []
            fits = []
            for region, src_center, src_radius in self.frame_donors:
                if region.char == char:
                    continue
                native = (region.lines[0] - src_center) / src_radius
                extent = np.ptp(native, axis=0)
                ratios = np.ptp((target - center) / radius, axis=0) / np.maximum(extent, 1e-8)
                scales = np.clip(ratios, 0.65, 1.65)
                line = native * radius * scales + center
                fitted = (stations(line, 12)[0] - center) / radius
                error = np.linalg.norm(fitted - shape, axis=1)
                score = error.mean() + 0.25 * error[-1] + 0.04 * np.linalg.norm(np.log(scales))
                options.append((score, region, [line]))
                # A fold may hit the closing stroke at the bottom. Offer the
                # same pen path centred on the target box, with slight insets.
                middle = (target.max(0) + target.min(0)) / 2
                centered = line - (line.max(0) + line.min(0)) / 2
                for inset in (1.0, 0.94, 0.88):
                    fitted_line = centered * inset + middle
                    fits.append((score + 0.1 * (1 - inset), region, [fitted_line]))
            self.frame_choices[key] = (
                sorted(options, key=lambda item: item[0])[:3]
                + sorted(fits, key=lambda item: item[0])[:5]
            )
        options = self.frame_choices[key]
        return options[variant % len(options)][1:] if options else None
