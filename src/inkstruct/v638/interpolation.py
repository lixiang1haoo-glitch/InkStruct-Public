"""Fill a 6.3.8 candidate shortfall with intermediate pen trajectories in em space."""

from dataclasses import dataclass
from itertools import combinations, pairwise
import math

import numpy as np

from ..alignment import _minimum_cost_assignment
from ..renderers.preview_paths import simplify_stroke


STATIONS = 33
MIN_DISTANCE_EM = .01


def _sample(points, arc, targets):
    return np.column_stack([np.interp(targets, arc, points[:, dim]) for dim in (0, 1)])


@dataclass
class Stroke:
    points: np.ndarray
    arc: np.ndarray
    samples: np.ndarray
    corners: list

    @classmethod
    def read(cls, stroke):
        raw = [(p["x"], p["y"]) for p in stroke["points"]]
        points = np.asarray(raw, dtype=float)
        if not raw or not np.isfinite(points).all():
            raise ValueError("Invalid pen trajectory")
        arc = np.r_[0., np.linalg.norm(np.diff(points, axis=0), axis=1).cumsum()]
        length = arc[-1]
        samples = _sample(points, arc, np.linspace(0, length, STATIONS))

        # Locate the original turning vertex, using a simplified copy only to
        # measure its angle. Arc-length interpolation still uses the full ink.
        outline = simplify_stroke(raw, max(.006, .025 * length) ** 2)
        corners = []
        index = 0
        for a, b, c in zip(outline, outline[1:], outline[2:]):
            index = raw.index(b, index + 1)
            u, v = np.subtract(b, a), np.subtract(c, b)
            arms = min(math.hypot(*u), math.hypot(*v))
            angle = math.atan2(u[0] * v[1] - u[1] * v[0], u @ v)
            if arms >= max(.011, .04 * length) and abs(angle) >= math.radians(50):
                corners.append((arc[index] / length, angle, arms))
        return cls(points, arc, samples, corners)


def _assignment_cost(left, right):
    # Each stroke contributes equally, including short strokes and taps.
    return np.square(left[:, None] - right[None, :]).sum(axis=3).mean(axis=2)


def _align_stroke(a, b):
    la, lb = a.arc[-1], b.arc[-1]
    if max(la, lb) < 1e-9:
        return a.points[:1], b.points[:1], []
    if min(la, lb) < .20 * max(la, lb):
        return None
    # Compare directions across the stroke, including hooked/closed strokes
    # whose start-to-end direction alone may be uninformative.
    va, vb = a.samples[4:] - a.samples[:-4], b.samples[4:] - b.samples[:-4]
    agreement = (va * vb).sum() / max(1e-12, np.linalg.norm(va) * np.linalg.norm(vb))
    if agreement < .30:
        return None

    # Match major turns in temporal order. A small extra flick may be ignored,
    # a pronounced turn without a corresponding turn in the other pen may not.
    anchors = [(0., 0.)]
    last = -1
    used = set()
    for at, angle, arm in a.corners:
        options = [(abs(at - bt) + .08 * abs(angle - other), j)
                   for j, (bt, other, _) in enumerate(b.corners)
                   if j > last and angle * other > 0 and abs(at - bt) <= .36]
        if options:
            _, last = min(options)
            used.add(last)
            anchors.append((at, b.corners[last][0]))
        elif _major_turn(at, angle, arm, la):
            return None
    if any(_major_turn(at, angle, arm, lb) for i, (at, angle, arm) in enumerate(b.corners) if i not in used):
        return None
    anchors.append((1., 1.))
    left, right, ends = [], [], []
    size = 0
    for (a0, b0), (a1, b1) in pairwise(anchors):
        count = max(2, math.ceil(max(a1 - a0, b1 - b0) * (STATIONS - 1)) + 1)
        start = int(bool(left))
        left.append(_sample(a.points, a.arc, np.linspace(a0 * la, a1 * la, count)[start:]))
        right.append(_sample(b.points, b.arc, np.linspace(b0 * lb, b1 * lb, count)[start:]))
        size += count - start
        ends.append(size - 1)
    return np.vstack(left), np.vstack(right), ends[:-1]


def _major_turn(at, angle, arm, length):
    # A short terminal hook can distinguish two otherwise straight strokes.
    relative_arm = .06 if at >= .80 else .12
    return abs(angle) >= math.radians(70) and arm >= max(.020, length * relative_arm)


def _pair(left, right, ls, rs):
    if len(left) != len(right):
        return None
    cost = _assignment_cost(ls, rs)
    order, best = _minimum_cost_assignment(cost)
    # Check all ambiguous assignments, including cycles of three strokes. If
    # every changed row would cost more than the margin, no such tie exists.
    matched = cost[:, order]
    alternative = matched.copy()
    np.fill_diagonal(alternative, np.inf)
    margin = 2 * .004 ** 2
    for index in np.flatnonzero(alternative.min(axis=1) <= matched.diagonal() + margin):
        forbidden = cost.copy()
        forbidden[index, order[index]] = np.inf
        _, second = _minimum_cost_assignment(forbidden)
        if second <= best + margin:
            return None
    aligned = []
    for i, j in enumerate(order):
        segment = _align_stroke(left[i], right[j])
        if segment is None:
            return None
        aligned.append(segment)
    return order, aligned


def _spacing(samples):
    # Endpoints can have different x positions. Compare the perpendicular
    # separation of two nearly straight strokes inside their shared span.
    start, end = samples[:, 0], samples[:, -1]
    chord = end - start
    length = np.linalg.norm(chord, axis=1)
    unit = chord / np.maximum(length[:, None], 1e-12)
    normal = np.stack((-unit[:, 1], unit[:, 0]), axis=1)
    straight = length >= .85 * np.linalg.norm(np.diff(samples, axis=1), axis=2).sum(axis=1)
    parallel = abs(unit @ unit.T) > .93
    along = (start[None, :] - start[:, None]) * unit[:, None]
    along = along.sum(axis=2)
    reach = unit @ chord.T
    lo = np.maximum(0., np.minimum(along, along + reach))
    hi = np.minimum(length[:, None], np.maximum(along, along + reach))
    comparable = (parallel & straight[:, None] & straight[None, :]
                  & (hi - lo >= np.maximum(.015, .5 * np.minimum(length[:, None], length[None, :]))))
    at = np.divide((hi + lo) * .5 - along, reach, out=np.zeros_like(reach), where=abs(reach) > 1e-9)
    delta = start[None, :] + at[:, :, None] * chord[None, :] - start[:, None]
    spacing = (delta * normal[:, None]).sum(axis=2)
    return comparable, spacing


def _distinct(samples, existing):
    threshold_sq = (MIN_DISTANCE_EM - 1e-12) ** 2
    for other in existing:
        if len(other) != len(samples):
            continue
        costs = _assignment_cost(samples, other)
        if costs.min(axis=1).mean() >= threshold_sq:
            continue
        _, squared_total = _minimum_cost_assignment(costs)
        if squared_total / len(samples) < threshold_sq:
            return False
    return True


def _retains_corners(line, a, b, corners):
    for i in corners:
        # Two short arms can cancel even when the much longer remainder of
        # the stroke has matching direction and length.
        arm = min(3, i, len(line) - i - 1)
        turns = []
        lengths = []
        for path in (a, b, line):
            u, v = path[i] - path[i - arm], path[i + arm] - path[i]
            turns.append(math.atan2(u[0] * v[1] - u[1] * v[0], u @ v))
            lengths.append([math.hypot(*u), math.hypot(*v)])
        if np.any(np.asarray(lengths[2]) < .5 * np.minimum(lengths[0], lengths[1])):
            return False
        if turns[0] * turns[1] > 0 and min(abs(turns[0]), abs(turns[1])) >= math.radians(40):
            if turns[2] * turns[0] <= 0 or abs(turns[2]) < .5 * min(abs(turns[0]), abs(turns[1])):
                return False
    return True


def interpolated_candidates(originals, target):
    """Yield original indices, blend ratio, and strokes. Input must be same-author, same-character."""
    if not 2 <= len(originals) < target:
        return
    prepared = [[Stroke.read(s) for s in glyph["strokes"]] for glyph in originals]
    existing = [np.array([s.samples for s in glyph]) for glyph in prepared]
    remaining = target - len(originals)
    for i, j in combinations(range(len(originals)), 2):
        if not prepared[i] or originals[i]["character"] != originals[j]["character"]:
            continue
        pair = _pair(prepared[i], prepared[j], existing[i], existing[j])
        if pair is None:
            continue
        order, aligned = pair
        p, q = existing[i], existing[j][order]
        pa, da = _spacing(p)
        pb, db = _spacing(q)
        separate = pa & pb & (np.minimum(abs(da), abs(db)) > .008)
        if np.any(separate & (da * db < 0)):
            continue
        # Spread multiple requested variants over the available interval.
        # The midpoint is also tried for a narrow interval with room for one.
        parent_distance = np.sqrt(np.square(p - q).sum(axis=2).mean())
        slots = min(remaining, max(1, math.floor(parent_distance / MIN_DISTANCE_EM + 1e-9) - 1))
        ratios = dict.fromkeys([k / (slots + 1) for k in range(1, slots + 1)] + [.5])
        for ratio in ratios:
            lines = [a + ratio * (b - a) for a, b, _ in aligned]
            if any(not _retains_corners(line, *section) for line, section in zip(lines, aligned)):
                continue
            all_samples = []
            for line, a, b in zip(lines, prepared[i], (prepared[j][k] for k in order)):
                arc = np.r_[0., np.linalg.norm(np.diff(line, axis=0), axis=1).cumsum()]
                if arc[-1] < .60 * min(a.arc[-1], b.arc[-1]):
                    break
                all_samples.append(_sample(line, arc, np.linspace(0., arc[-1], STATIONS)))
            if len(all_samples) != len(lines):
                continue
            samples = np.asarray(all_samples)
            comparable, gap = _spacing(samples)
            if np.any(separate & comparable & (abs(gap) < .45 * np.minimum(abs(da), abs(db)))):
                continue
            if not _distinct(samples, existing):
                continue
            existing.append(samples)
            yield i, j, ratio, [
                {"order": k + 1, "right_stroke_order": order[k] + 1,
                 "points": [{"x": float(x), "y": float(y)} for x, y in line]}
                for k, line in enumerate(lines)
            ]
            remaining -= 1
            if not remaining:
                return
