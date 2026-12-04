"""Repairs for reviewed structural slots, derived solely from the current author's training ink."""

from collections import defaultdict
import numpy as np
from inkstruct.v634.archive import Region, reference
from inkstruct.v631.alignment import normalized, stations
from inkstruct.v634.geometry import bounds
from .reviewed_placement import grouped
from .common_ink import frame_shape
from inkstruct.v634.geometry import pack, relation


def boxfit(lines, targets, cap=2.5):
    lo, hi = bounds(lines)
    a, b = bounds(targets)
    scale = max(b - a) / max(max(hi - lo), 1e-8)
    axes = np.clip((b - a) / np.maximum(hi - lo, 1e-8), scale / cap, scale * cap)
    return [(l - (lo + hi) * 0.5) * axes + (a + b) * 0.5 for l in lines]


def signature(line):
    pts = stations(line, 24)[0]
    return (pts - (pts.max(0) + pts.min(0)) * 0.5) / max(np.ptp(pts, axis=0).max(), 1e-7)


def score(lines, goal):
    extent = max(np.ptp(goal, axis=0))
    error = np.linalg.norm(stations(lines[0], 24)[0] - stations(goal, 24)[0], axis=1) / max(
        extent, 1e-7
    )
    return float(error.mean() + 0.45 * (error[0] + error[-1]) + 0.25 * error.max())


def turns_x(line):
    # The short middle rightward stroke in 横折折撇 distinguishes it from 横撇.
    x = line[:, 0]
    direction = 1
    pivot = peak = x[0]
    lengths = []
    threshold = 0.095 * max(np.ptp(x), 1e-8)
    for v in x[1:]:
        if direction * (v - peak) >= 0:
            peak = v
        elif direction * (peak - v) > threshold:
            if direction * (peak - pivot) > threshold:
                lengths.append(direction)
            pivot, peak, direction = peak, v, -direction
    if direction * (peak - pivot) > threshold:
        lengths.append(direction)
    return lengths


class OutlineRepair:
    def __init__(self, engine, index=None):
        self.e = engine
        if index is not None:
            from .prepared import read_outline
            read_outline(self, index, engine.samples)
            return
        self.by_label = defaultdict(list)
        self.raw = []
        self.shapes = []
        self.source_shapes = []
        self.source_cost = []
        for sample in engine.samples.values():
            c = sample["character"]
            lines = normalized([np.array(l)[:, :2] for l in sample["strokes"]])
            refs = reference(engine.repo.get(c))
            expected = np.array([stations(l, 24)[0] for l in refs])
            for path, (_, label, *_) in engine.repo.rows[c].items():
                if label in ("羊", "辶", "尚"):
                    self.by_label[label].append(
                        (sample, path, engine.repo.slots[c, path])
                    )
            for i, line in enumerate(lines):
                if engine.strict and (sample["digest"], i) not in engine.strict_singles:
                    continue
                if len(line) < 2 or np.ptp(line, axis=0).max() < 0.025:
                    continue
                self.raw.append(Region(sample, "single", [i]))
                self.shapes.append(signature(line))
                pen = stations(line, 24)[0]
                gaps = np.linalg.norm(expected - pen, axis=-1)
                costs = gaps.mean(1) + 0.25 * (gaps[:, 0] + gaps[:, -1])
                best = np.argmin(costs)
                self.source_shapes.append(signature(refs[best]))
                self.source_cost.append(costs[best])
        self.shapes = np.array(self.shapes)
        self.source_shapes = np.array(self.source_shapes)
        self.source_cost = np.asarray(self.source_cost)
        self.double_fold = []
        self.frames = []
        for r in self.raw:
            l = r.lines[0]
            a = l.min(0)
            w, h = np.maximum(np.ptp(l, axis=0), 1e-8)
            self.double_fold.append(
                turns_x(l) == [1, -1, 1, -1]
                and l[-1, 1] > a[1] + 0.91 * h
                and l[-1, 0] < a[0] + 0.57 * w
            )
            self.frames.append(frame_shape(l))

    def single(self, c, goal, old, neighbors):
        if not self.raw:
            return None
        # Compare the ordered path and both ends. An enlarged dot whose
        # direction is wrong cannot qualify just by sharing a slot label.
        needs_double = turns_x(goal) == [1, -1, 1, -1] and goal[-1, 1] - goal[0, 1] > 0.28
        old_shape = not needs_double or old and turns_x(old[2][0]) == [1, -1, 1, -1]
        if old_shape and old and old[1] is not None and score(old[2], goal) < 0.30:
            return None
        s = signature(goal)
        span = np.maximum(np.ptp(self.shapes, axis=1), 1e-8)
        adjusted = self.shapes * np.clip(np.ptp(s, axis=0) / span, 1 / 2.8, 2.8)[:, None, :]
        dist = np.linalg.norm(adjusted - s, axis=-1)
        scores = dist.mean(1) + 0.40 * (dist[:, 0] + dist[:, -1]) + 0.22 * dist.max(1)
        source_gap = np.linalg.norm(self.source_shapes - s, axis=-1).mean(1)
        prior = 0.20 * np.minimum(source_gap, 0.8) + 0.20 * np.minimum(self.source_cost, 0.6)
        scores += prior
        if needs_double:
            scores = np.where(self.double_fold, scores, np.inf)
        elif frame_shape(goal) and any(self.frames):
            scores = np.where(self.frames, scores, np.inf)
        ranked = []
        for i in np.argsort(scores)[:50]:
            if not np.isfinite(scores[i]):
                break
            r = self.raw[i]
            if r.char == c:
                continue
            lines = boxfit(r.lines, [goal], 2.8)
            value = score(lines, goal) + 0.25 * scores[i] + prior[i]
            actual = pack(lines)
            value += 0.10 * sum(
                (relation(actual, other) == 2) != expect for other, expect in neighbors
            )
            ranked.append((value, r, lines))
        if not ranked:
            return None
        value, r, lines = min(ranked, key=lambda row: row[0])
        if (
            value > (1.05 if needs_double else 0.65)
            or old_shape
            and old
            and old[1]
            and score(old[2], goal) < score(lines, goal) + 0.06
        ):
            return None
        return ("单笔", r, lines)

    def admitted(self, c, label):
        for (key, variant, n), rows in self.e.parts.items():
            if key == label:
                for r, _, _ in rows:
                    if r.char != c:
                        yield r

    def options(self, c, role, ids, groups):
        goal = [self.e.active_refs[i] for i in ids]
        if role in ("whole-you", "cloth", "spread", "outer-box", "open-box"):
            label = {
                "whole-you": "又",
                "cloth": "巾",
                "spread": "大",
                "outer-box": "囗",
                "open-box": "囗",
            }[role]
            pool = list(self.admitted(c, label))
            if role == "cloth":
                pool = [
                    Region(s, "root", list(range(len(s["strokes"]))))
                    for s in self.e.by_char.get(label, [])
                    if s["character"] != c
                ]
            for r in pool:
                lines = r.lines
                if role == "spread":
                    # An independent 横、撇、捺 recording cannot carry a
                    # connected closing horizontal from the surrounding 囗.
                    if len(lines) != 3:
                        continue
                    if max(score(boxfit([l], [g]), g) for l, g in zip(lines, goal)) > 0.58:
                        continue
                if role in ("outer-box", "open-box"):
                    if len(lines) != 3:
                        continue
                    tail = signature(lines[-1])
                    if tail[-1, 0] - tail[0, 0] < 0.67 or abs(tail[-1, 1] - tail[0, 1]) > 0.36:
                        continue
                    if role == "open-box":
                        if not frame_shape(lines[1]):
                            continue
                        r = Region(r.sample, r.path + "/open", r.indices[:2])
                        lines = r.lines
                fitted = boxfit(lines, goal)
                if role == "whole-you":
                    # Require the top turn and the lower-right exit in the actual path.
                    p = np.vstack([stations(l, 24)[0] for l in fitted])
                    lo, hi = bounds(fitted)
                    u = (p - lo) / np.maximum(hi - lo, 1e-8)
                    if (
                        not ((u[:, 0] > 0.50) & (u[:, 1] < 0.32)).any()
                        or u[-1, 0] < 0.60
                        or u[-1, 1] < 0.54
                    ):
                        continue
                yield (
                    self.cloud_error(fitted, goal),
                    "冂" if role == "open-box" else label,
                    r,
                    fitted,
                )
        if role in ("walk", "sloping-sheep"):
            label = "辶" if role == "walk" else "羊"
            for s, path, slots in self.by_label[label]:
                if s["character"] == c or len(slots) != len(ids):
                    continue
                refs = reference(self.e.repo.get(s["character"]))
                lines = normalized([np.array(line)[:, :2] for line in s["strokes"]])
                local = [refs[i] for i in slots]
                if role == "sloping-sheep" and local[-1][0, 0] - local[-1][-1, 0] < 0.22:
                    continue
                for j, line in enumerate(lines):
                    p = stations(line, 32)[0]
                    if role == "walk":
                        # The continuous bend and sweep sits left of, then under, the interior.
                        if p[0, 0] > 0.37 or p[0, 1] < 0.26 or p[-1, 0] < 0.67 or p[-1, 1] < 0.65:
                            continue
                        if np.median(p[-12:, 1]) - 0.12 > p[-1, 1] or np.ptp(p[-12:, 1]) > 0.16:
                            continue
                        if p[:10, 0].max() > 0.48 or p[0, 1] + 0.24 > p[-1, 1]:
                            continue
                        # Preserve a genuinely separate dot if present in the source.
                        dot = local[0]
                        dotmid = dot.mean(0)
                        dots = [
                            k
                            for k, l in enumerate(lines)
                            if k != j
                            and np.ptp(l, axis=0).max() < 0.22
                            and np.linalg.norm(l.mean(0) - dotmid) < 0.14
                            and l.mean(0)[1] < p[0, 1]
                        ]
                        chosen = [*dots[:1], j]
                        target = goal if dots else goal[1:]
                    else:
                        if (
                            p[-1, 0] > p[0, 0] - 0.10
                            or p[-1, 1] - p[0, 1] < 0.45
                            or p[-1, 0] > 0.38
                        ):
                            continue
                        a, b = bounds(local)
                        if p[:, 0].min() < a[0] - 0.15 or p[:, 0].max() > b[0] + 0.15:
                            continue
                        chosen = [j]
                        target = goal
                    r = Region(s, path, chosen)
                    fit = boxfit(r.lines, target)
                    yield self.cloud_error(fit, target), label, r, fit

    @staticmethod
    def cloud_error(lines, target):
        ink = np.vstack([stations(l, 24)[0] for l in lines])
        goal = np.vstack([stations(l, 24)[0] for l in target])
        d = np.linalg.norm(ink[:, None] - goal, axis=-1)
        return float(d.min(1).mean() + d.min(0).mean())

    def crown(self, c, ids, groups):
        if ids not in groups:
            return False
        _, r, _ = groups[ids]
        if not r or len(r.indices) > 2:
            return False
        # A short crop ending at the 冖 is missing the 口. Keep only the
        # cap if its two paths occupy the upper portion of the donor.
        refs = reference(self.e.repo.get(r.char))
        slots = self.e.repo.slots[r.char, r.path]
        if len(slots) != 8:
            return False
        src = normalized([np.asarray(l)[:, :2] for l in r.sample["strokes"]])
        lo, hi = bounds([refs[i] for i in slots])
        raw_hi = max(src[i][:, 1].max() for i in r.indices)
        if raw_hi > hi[1] - 0.07 * (hi[1] - lo[1]):
            cap = stations(src[r.indices[-1]], 48)[0]
            cl, ch = bounds([cap])
            q = (cap - cl) / np.maximum(ch - cl, 1e-8)
            # A travelling cap can dip at its left tip. A middle mouth
            # would leave ink below the cover in the central columns too.
            if not (
                q[0, 0] < 0.22
                and q[-1, 0] > 0.80
                and not ((q[:, 0] > 0.37) & (q[:, 0] < 0.72) & (q[:, 1] > 0.7)).any()
            ):
                return False
        upper = ids[:5]
        mouth = ids[5:]
        goal = [self.e.active_refs[i] for i in mouth]
        opts = [
            (self.cloud_error(fit, goal), b, fit)
            for b in self.admitted(c, "口")
            for fit in [boxfit(b.lines, goal)]
        ]
        if not opts:
            return False
        _, b, fit = min(opts, key=lambda v: v[0])
        del groups[ids]
        groups[upper] = (
            "小字头与盖",
            Region(r.sample, r.path + "/cap", r.indices),
            boxfit(r.lines, [self.e.active_refs[i] for i in upper]),
        )
        groups[mouth] = ("口", b, fit)
        return True

    def apply(self, c, glyph):
        if glyph["category"] == "R":
            return glyph
        groups = grouped(glyph, self.e.samples)
        changed = []
        for role, ids in self.e.repo.outline_roles[c]:
            if role == "local-seat":
                continue
            if role == "single-shape":
                for i in ids:
                    if (i,) not in groups:
                        continue
                    goal = self.e.active_refs[i]
                    neighbors = [
                        (
                            pack(lines),
                            relation(pack([goal]), pack([self.e.active_refs[j] for j in key])) == 2,
                        )
                        for key, (_, _, lines) in groups.items()
                        if key != (i,)
                    ]
                    opt = self.single(c, goal, groups[i,], neighbors)
                    if opt:
                        groups[i,] = opt
                        changed.append(role)
                continue
            if role == "crown-mouth":
                if self.crown(c, ids, groups):
                    changed.append(role)
                continue
            whole = set(ids)
            touched = [key for key in groups if whole.intersection(key)]
            if not touched or any(not set(key) <= whole for key in touched):
                continue
            options = list(self.options(c, role, ids, groups))
            if not options:
                continue
            old = groups.get(ids)
            if old and old[1] and any(self.e.uid(opt[2]) == self.e.uid(old[1]) for opt in options):
                continue
            _, label, r, lines = min(options, key=lambda v: v[0])
            for key in touched:
                del groups[key]
            groups[ids] = (label, r, lines)
            changed.append(role)
        if not changed:
            return glyph
        kind = (
            "M"
            if any(not r for _, r, _ in groups.values())
            else "A"
            if any(r.path == "single" for _, r, _ in groups.values())
            else "P"
        )
        out = self.e.output(c, kind, [(ids, *v) for ids, v in sorted(groups.items())])
        out["local_repairs"] = list(dict.fromkeys([*glyph.get("local_repairs", []), *changed]))
        return out
