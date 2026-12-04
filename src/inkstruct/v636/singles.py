from collections import defaultdict
from functools import lru_cache

import numpy as np

from ..geometry import stroke_signature
from ..v631.alignment import normalized, stations
from ..v631.stroke_sources import stroke_class
from ..v634.archive import Region, aligned
from ..v634.geometry import slots


def slot_context(graph):
    contexts = [[] for _ in graph.strokes]
    for node in graph.components:
        indices = sorted(slots(graph, node))
        if 2 <= len(indices) <= 12:
            for position, index in enumerate(indices):
                contexts[index].append((node.canonical, node.glyph_variant, len(indices), position))
    return tuple(tuple(items) for items in contexts)


def profile(line):
    points = stations(np.asarray(line), 12)[0]
    center = points.mean(axis=0)
    radius = max(np.linalg.norm(points - center, axis=1).max(), 1e-8)
    return (points - center) / radius, center, radius


def directions(shape):
    vectors = np.diff(shape[[0, 2, 5, 8, 9, 11]], axis=0)
    return vectors / np.maximum(1e-8, np.linalg.norm(vectors, axis=1, keepdims=True))


def match(lines, refs, relaxed):
    limits = (0.04, 0.225, 0.18, 0.43, 0.45) if relaxed else (0.055, 0.195, 0.15, 0.38, 0.40)
    actual = normalized(lines)

    def features(curves):
        shapes = [stations(v, 18) for v in curves]
        pts = np.array([s[0] for s in shapes])
        centers = pts.mean(axis=1)
        radii = np.linalg.norm(pts - centers[:, None], axis=2).max(axis=1)
        return (
            pts,
            (pts - centers[:, None]) / np.maximum(radii[:, None, None], 1e-8),
            np.array([s[2] for s in shapes]),
        )

    a, x, l = features(actual)
    b, y, k = features(refs)

    def dist(u, v):
        return np.linalg.norm(u[:, None] - v[None, :], axis=-1)

    position = dist(a, b)
    shape = dist(x, y).mean(axis=2)
    length = np.abs(np.log(np.maximum(l[:, None], 1e-9) / np.maximum(k, 1e-9)))
    end = np.maximum(position[:, :, 0], position[:, :, -1])
    score = position.mean(axis=2) + 0.45 * end + 0.14 * shape + 0.06 * length
    for j, row in enumerate(score):
        i = int(row.argmin())
        if score[:, i].argmin() != j:
            continue
        margin = min(
            np.partition(row, 1)[1] - row[i] if len(row) > 1 else 1.0,
            np.partition(score[:, i], 1)[1] - row[i] if len(l) > 1 else 1.0,
        )
        if (
            margin >= limits[0]
            and row[i] <= limits[1]
            and end[j, i] <= limits[2]
            and shape[j, i] <= limits[3]
            and length[j, i] <= limits[4]
            and l[j] >= 0.055
            and position[j, i].max() <= 0.19
        ):
            yield j, i


def identify(root, graph, refs):
    used = {}
    mapped = aligned(graph, root)
    if mapped:
        orders, scores = mapped
        for slot, (raw, score) in enumerate(zip(orders, scores)):
            if (
                score >= 0.55
                and np.linalg.norm(
                    profile(root.lines[raw])[0] - profile(refs[slot])[0], axis=1
                ).mean()
                <= 0.65
            ):
                used[int(raw)] = slot
    taken = set(used.values())
    for raw, slot in used.items():
        yield raw, slot, True
    for relaxed in (False, True):
        for raw, slot in match(root.lines, refs, relaxed):
            if raw not in used and slot not in taken:
                used[raw] = slot
                taken.add(slot)
                yield raw, slot, not relaxed


class StrokePool:
    def __init__(self, records, samples, structures, strict=False):
        self.strict = strict
        self.authors_chars = {sample["character"] for sample in samples.values()}
        self.regions = []
        self.by_type = defaultdict(list)
        self.by_context = defaultdict(list)
        self.contexts = lru_cache(256)(lambda char: slot_context(structures.graph(char)))
        features = []
        for digest, j, i, strong in records:
            row = samples[digest]
            median = structures.graph(row["character"]).strokes[i].median
            sign = stroke_signature(median)
            region = Region(row, "single", [j])
            actual, center, radius = profile(region.lines[0])
            if radius <= 1e-8:
                continue
            standard = profile(median)[0]
            self.by_type[stroke_class(median)].append(len(features))
            if strong:
                for key in self.contexts(row["character"])[i]:
                    self.by_context[key].append(len(features))
            self.regions.append((region, center, radius))
            features.append((actual, standard, directions(actual), sign.hook, sign.turns, strong))
        self.features = [np.asarray(values) for values in zip(*features)]
        self.prepare_lookup()

    def prepare_lookup(self):
        self.indices = lru_cache(4096)(self._indices)
        self.by_author_char = defaultdict(list)
        for i, (region, _, _) in enumerate(self.regions):
            self.by_author_char[region.char].append(i)

    def _indices(self, points, excluded, contexts):
        if not self.features:
            return ()
        median = list(points)
        sig = stroke_signature(median)
        key = stroke_class(median)
        target = profile(median)[0]
        raw, ref, dirs, hook, turns, strong = self.features
        allowed = np.flatnonzero((hook == sig.hook) & (np.abs(turns - sig.turns) <= 1))
        same = np.asarray(self.by_type.get(key, []), dtype=int)
        if excluded is not None:
            eligible = np.ones(len(self.regions), dtype=bool)
            eligible[self.by_author_char.get(excluded, [])] = False
            allowed = allowed[eligible[allowed]]
            same = same[eligible[same]]
        # Prefer securely identified strokes of the same type before approximate matches.
        exact = same[strong[same]]
        if exact.size:
            cost = np.linalg.norm(ref[exact] - target, axis=-1).mean(1)
            return tuple(exact[np.argsort(cost, kind="stable")][:8])
        # Especially for connected writers, stroke-class codes can differ while
        # the same pen-down occupies the same position in the same component.
        local = np.asarray(
            sorted({i for key in contexts for i in self.by_context.get(key, ())}), dtype=int
        )
        local = np.intersect1d(local, allowed)
        if len(local):
            ref_error = np.linalg.norm(ref[local] - target, axis=-1)
            actual_error = np.linalg.norm(raw[local] - target, axis=-1).mean(1)
            direction = (
                (np.asarray([directions(r) for r in ref[local]]) * directions(target))
                .sum(-1)
                .min(1)
            )
            valid = np.flatnonzero(
                (ref_error.mean(1) <= 0.18)
                & (ref_error.max(1) <= 0.39)
                & (actual_error <= 0.35)
                & (direction >= 0.66)
            )
            if len(valid):
                cost = ref_error[valid].mean(1) + 0.4 * actual_error[valid]
                return tuple(local[valid[np.argsort(cost, kind="stable")][:8]])
        if not len(allowed):
            return ()
        shape_error = np.linalg.norm(raw[allowed] - target, axis=-1)
        reference_error = np.linalg.norm(ref[allowed] - target, axis=-1).mean(1)
        mean = shape_error.mean(1)
        angle = (dirs[allowed] * directions(target)).sum(-1).min(1)
        for secure, physical, structural, cosine in [
            (True, 0.20, 0.14, 0.72),
            (False, 0.32, 0.24, 0.48),
        ]:
            if self.strict and not secure:
                break
            ok = (
                (mean <= physical)
                & (reference_error <= structural)
                & (shape_error.max(1) < 0.69)
                & (angle >= cosine)
            )
            if secure:
                ok &= strong[allowed]
            inds = np.flatnonzero(ok)
            if len(inds):
                costs = mean[inds] + 0.45 * reference_error[inds]
                return tuple(allowed[inds[np.argsort(costs, kind="stable")][:8]])
        return ()

    def choice(self, char, slot, median, target, variant):
        choices = self.indices(
            tuple(map(tuple, median)),
            char if char in self.authors_chars else None,
            self.contexts(char)[slot],
        )
        if not choices:
            return None
        region, center, radius = self.regions[choices[variant % len(choices)]]
        _, dest, size = profile(target)
        return region, [(region.lines[0] - center) * (size / radius) + dest]
