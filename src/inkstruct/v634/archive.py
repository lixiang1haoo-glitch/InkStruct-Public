"""Extract and corroborate intact physical pen paths before placing them in other words."""

from collections import defaultdict
from dataclasses import dataclass
from functools import cached_property, lru_cache

import numpy as np

from ..alignment import _resolve_equal_count_order
from ..v631.alignment import normalized
from ..v631.component_admission import ordered_root_correspondence
from ..v631.component_views import expand_views
from .geometry import arc, bounds, cloud, corrupt, distance, families, identity, signature, slots, split


class Structures:
    def __init__(self, repo):
        self.graph = lru_cache(256)(lambda c: self._expand(repo, c))
        self.bridge = lru_cache(8192)(self._bridge)

    @staticmethod
    def _expand(repo, char):
        base = repo.get(char)
        return expand_views(base, repo, allowed={n.canonical for n in base.components}, max_depth=2).graph

    def _bridge(self, char, path):
        graph = self.graph(char)
        node = next(n for n in graph.components if n.path == path)
        if node.confidence < 0.8 or node.canonical != node.glyph_variant:
            return None
        try:
            ordered_root_correspondence(self.graph(node.canonical), graph, node)
        except (KeyError, ValueError):
            return None
        return node.canonical


def part_key(graph, node):
    parent = next(p for p in graph.components if p.component_id == node.parent_id)
    return ":".join(map(str, identity(graph, node, parent)))


def reference(graph):
    return normalized([np.asarray(s.median, float) for s in graph.strokes])


@dataclass
class Region:
    sample: dict
    path: str
    indices: list

    @cached_property
    def lines(self):
        return [np.asarray(self.sample["strokes"][i], dtype=float)[:, :2] for i in self.indices]

    @cached_property
    def shape(self):
        return cloud(self.lines)

    @cached_property
    def damaged(self):
        return [cloud(lines) for _, lines in corrupt(self.lines)]

    @property
    def char(self):
        return self.sample["character"]


def corroborated(region, witnesses, limits=(0.070, 0.145)):
    best = None
    for other in witnesses:
        errors = distance(region.shape, other.shape)
        if all(e <= limit for e, limit in zip(errors, limits)):
            cost = sum(errors) / 2
            if best is None or cost < best[0]:
                best = cost, other
    return best is not None and all(
        sum(distance(region.shape, damaged)) / 2 > best[0] + 0.008 for damaged in best[1].damaged
    )


def soft_split(graph, children, lines, indices, refs):
    groups = [[refs[i] for i in slots(graph, child)] for child in children]
    lo, hi = bounds([lines[i] for i in indices])
    if min(hi - lo) < 1e-7:
        return []
    left, right = bounds(sum(groups, []))
    targets = [arc(group, 72) for group in groups]
    assigned = [[] for _ in children]
    for i in indices:
        probe = (arc([lines[i]], 23) - lo) / (hi - lo) * (right - left) + left
        gaps = np.stack(
            [np.linalg.norm(probe[:, None] - target, axis=-1).min(1) for target in targets], axis=1
        ) / max(right - left)
        means = gaps.mean(0)
        first, second = np.argsort(means)[:2]
        if (
            means[second] - means[first] < 0.045
            or means[first] > 0.24
            or (gaps[:, first] > gaps.min(1) + 0.045).mean() > 0.18
        ):
            return []
        assigned[first].append(i)
    return list(zip(children, assigned)) if all(assigned) else []


def regions(graph, root, refs, *, soft):
    def walk(parent, indices):
        children = families(graph, parent)
        if parent.layout not in ("⿰", "⿱", "⿲", "⿳") or len(children) not in (2, 3):
            return
        parts = [slots(graph, child) for child in children]
        if not all(parts) or sorted(i for subset in parts for i in subset) != sorted(slots(graph, parent)):
            return
        assigned = (
            soft_split(graph, children, root.lines, indices, refs)
            if soft
            else split(graph, parent, children, root.lines, indices)
        )
        for node, ids in assigned or ():
            if (
                len(slots(graph, node)) >= 2
                and min(np.ptp(np.vstack([root.lines[i] for i in ids]), axis=0)) > 1e-7
            ):
                yield node, Region(root.sample, node.path, ids)
            yield from walk(node, ids)

    yield from walk(next(n for n in graph.components if n.path == "root"), root.indices)


def aligned(graph, root):
    if len(root.lines) != len(graph.strokes):
        return None
    mapping, cost = _resolve_equal_count_order(
        [s.median for s in graph.strokes], [line.tolist() for line in normalized(root.lines)]
    )
    scores = np.exp(-3 * cost[np.arange(len(root.lines)), mapping.assignment]) * mapping.confidence
    if mapping.status != "ambiguous" and scores.min() >= 0.30:
        return mapping.assignment, scores


def child_ownership(graph, node, region, refs, witness_for):
    """A neighbour can own the missing half of a plausible one-pen parent."""
    children = families(graph, node)
    if len(region.indices) != 1 or len(children) != 2 or min(len(slots(graph, c)) for c in children) < 2:
        return node
    lines = [np.asarray(line)[:, :2] for line in region.sample["strokes"]]
    lo, hi = bounds(lines)
    rlo, rhi = bounds(refs)
    probes = [arc([(line - lo) / np.maximum(hi - lo, 1e-7) * (rhi - rlo) + rlo], 44) for line in lines]
    rest = [p for i, p in enumerate(probes) if i not in region.indices]
    if not rest:
        return node
    own, other = probes[region.indices[0]], np.vstack(rest)
    outside = [arc([line], 28) for i, line in enumerate(refs) if i not in slots(graph, node)]

    def nearest(points, bank):
        return np.linalg.norm(points[:, None] - bank, axis=-1).min(1)

    evidence = []
    for child in children:
        points = np.vstack([arc([refs[i]], 28) for i in slots(graph, child)])
        if outside:
            points = points[nearest(points, np.vstack(outside)) > 0.075]
        if len(points) < 7:
            return node
        a, b = nearest(points, own), nearest(points, other)
        evidence.append(
            (
                ((b + 0.025 < a) & (b < 0.12)).mean(),
                ((a + 0.025 < b) & (a < 0.12)).mean(),
                np.minimum(a, 0.30).mean(),
            )
        )
    if max(row[0] for row in evidence) < 0.30:
        return node
    for i, child in enumerate(children):
        external, covered, pos = evidence[i]
        if external > 0.10 or covered < 0.75 or pos + 0.015 >= evidence[1 - i][2]:
            continue

        def cost(part):
            return min((sum(distance(region.shape, w.shape)) / 2 for w in witness_for(part)), default=1.0)

        witnesses = witness_for(child)
        score = cost(child)
        if (
            score <= 0.10
            and score + 0.025 <= min(cost(node), cost(children[1 - i]))
            and corroborated(region, witnesses)
        ):
            return child
    return None


def extract(samples, structures, progress=lambda: None):
    standalone = defaultdict(list)
    clean, candidates, admitted, roots = defaultdict(list), [], [], defaultdict(list)
    for sample in samples:
        progress()
        char = sample["character"]
        try:
            graph = structures.graph(char)
        except KeyError:
            continue
        root = Region(sample, "root", list(range(len(sample["strokes"]))))
        standalone[char].append(root)
        refs = reference(graph)
        mapped = aligned(graph, root)
        root_ref = Region(
            {"character": char, "strokes": [r.tolist() for r in refs]}, "root", list(range(len(refs)))
        )
        if (mapped and mapped[1].mean() >= 0.55) or corroborated(root, [root_ref], (0.087, 0.17)):
            roots[char].append(root)
        regions_by_path = {}
        for node, part in regions(graph, root, refs, soft=False):
            regions_by_path[node.path] = node, part, "cut"
            clean[part_key(graph, node)].append(part)
        for node, part in regions(graph, root, refs, soft=True):
            regions_by_path.setdefault(node.path, (node, part, "soft"))
        for node, part, mode in regions_by_path.values():
            candidates.append((char, node.path, part, mode))
        if mapped:
            assignment, scores = mapped
            for node in graph.components:
                ids = list(slots(graph, node))
                if (
                    node.path == "root"
                    or node.children_ids
                    or node.confidence < 0.8
                    or len(ids) < 2
                    or scores[ids].mean() < 0.55
                ):
                    continue
                part = Region(sample, node.path, sorted(assignment[i] for i in ids))
                admitted.append((char, node, part, "aligned"))
    for char, path, part, mode in candidates:
        progress()
        graph = structures.graph(char)
        node = next(n for n in graph.components if n.path == path)

        def witnesses(n):
            return [
                w
                for w in (*clean[part_key(graph, n)], *standalone.get(structures.bridge(char, n.path), ()))
                if w.char != char
            ]

        chosen = child_ownership(graph, node, part, reference(graph), witnesses)
        if chosen is None:
            continue
        matches = witnesses(chosen)
        same_shape = mode == "cut" and any(
            len(w.lines) == len(part.lines)
            and np.linalg.norm(signature(w.lines) - signature(part.lines), axis=-1).mean(axis=-1).max()
            <= 0.08
            for w in matches
        )
        if chosen != node or same_shape or corroborated(part, matches):
            admitted.append((char, chosen, part, "intact"))
    bank = []
    seen = set()
    for char, node, part, mode in admitted:
        uid = (part.sample["digest"], node.path, tuple(part.indices), mode)
        if uid in seen:
            continue
        seen.add(uid)
        graph = structures.graph(char)
        bank.append(
            dict(
                key=part_key(graph, node),
                sample=uid[0],
                indices=part.indices,
                path=node.path,
                aligned=mode == "aligned",
            )
        )
    return bank, {c: [r.sample["digest"] for r in rs] for c, rs in roots.items()}
