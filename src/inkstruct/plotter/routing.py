"""Deterministic pen-up routing; drawing points and stroke segmentation stay intact."""

from __future__ import annotations

import math
from dataclasses import dataclass

from .schema import PathPoints, Point
from .routing_fast import greedy as _greedy, grid_order, two_opt as _two_opt


@dataclass(frozen=True)
class Route:
    paths: tuple[PathPoints, ...]
    source_indices: tuple[int, ...]
    reversed_paths: tuple[bool, ...]
    before_mm: float
    after_mm: float

    @property
    def saved_percent(self) -> float:
        return 100 * (self.before_mm - self.after_mm) / self.before_mm if self.before_mm else 0.0


def travel_distance(paths: tuple[PathPoints, ...], start: Point = (0.0, 0.0)) -> float:
    """Distance from the page origin to first stroke and between strokes; no return home."""
    total = 0.0
    for path in paths:
        total += math.dist(start, path[0])
        start = path[-1]
    return total


def _orient(paths, order, start):
    """Dynamic program: optimal forward/reverse choices for a fixed path order."""
    if not order:
        return []
    previous = [0.0, 0.0]
    parents = []
    for position, index in enumerate(order):
        costs, links = [], []
        for reverse in (False, True):
            entry = paths[index][-1] if reverse else paths[index][0]
            if not position:
                costs.append(math.dist(start, entry))
                links.append(0)
                continue
            prior = paths[order[position - 1]]
            candidates = [
                (previous[r] + math.dist(prior[0] if r else prior[-1], entry), r) for r in (0, 1)
            ]
            cost, link = min(candidates)
            costs.append(cost)
            links.append(link)
        parents.append(links)
        previous = costs
    state = min(range(2), key=lambda r: (previous[r], r))
    result = []
    for position in range(len(order) - 1, -1, -1):
        result.append((order[position], bool(state)))
        state = parents[position][state]
    return list(reversed(result))


def _cost(paths, order, start):
    total = 0.0
    for i, rev in order:
        total += math.dist(start, paths[i][-1] if rev else paths[i][0])
        start = paths[i][0] if rev else paths[i][-1]
    return total


def optimize_paths(
    paths: tuple[PathPoints, ...], *, allow_reverse: bool = True, start: Point = (0.0, 0.0),
) -> Route:
    """Heuristic order search, guaranteed not to exceed original pen-up distance.

    Reversal preserves the drawn polyline, but can change physical pen dynamics.
    No stroke is joined, split, simplified, translated or resampled.
    """
    if len(start) != 2 or not all(math.isfinite(v) for v in start):
        raise ValueError("无效的空行程起点")
    for path in paths:
        if len(path) < 2 or not all(math.isfinite(v) for p in path for v in p):
            raise ValueError("路径需包含至少两个有限坐标点")
    paths = tuple(tuple(path) for path in paths)
    original = [(i, False) for i in range(len(paths))]
    best = original
    before = travel_distance(paths, start)
    best_cost = before
    forward = _greedy(paths, False, start)
    candidates = [forward]
    if allow_reverse:
        reverse_greedy = _greedy(paths, True, start)
        candidates.extend(
            _orient(paths, [i for i, _ in order], start)
            for order in (original, forward, reverse_greedy)
        )
    for candidate in candidates:
        cost = _cost(paths, candidate, start)
        if cost < best_cost - 1e-9:
            best, best_cost = candidate, cost
    if allow_reverse and paths:
        # Spatial sweeps explore alternatives to source-order block boundaries.
        seeds = [best]
        centers = [((p[0][0] + p[-1][0]) / 2, (p[0][1] + p[-1][1]) / 2) for p in paths]
        for axis in (0, 1):
            sweep = sorted(
                range(len(paths)), key=lambda i: (centers[i][axis], centers[i][1 - axis], i)
            )
            seeds.append(_orient(paths, sweep, start))
            if len(paths) > 512:
                spatial = _greedy(paths, True, start, sweep)
                seeds.append(_orient(paths, [i for i, _ in spatial], start))
        # Refine three distinct initial routes. For large jobs prefer the
        # cheapest seeds; each search is independently bounded.
        seeds = list(dict.fromkeys(tuple(seed) for seed in seeds))
        seeds = sorted(seeds, key=lambda order: _cost(paths, order, start))[:3]
        for seed in seeds:
            candidate = seed
            for _ in range(2):
                candidate = _two_opt(paths, candidate, start)
                candidate = _orient(paths, [i for i, _ in candidate], start)
            cost = _cost(paths, candidate, start)
            if cost < best_cost - 1e-9:
                best, best_cost = candidate, cost
        if len(paths) > 1:
            candidate = _orient(paths, grid_order(paths, start), start)
            for step in range(3):
                cost = _cost(paths, candidate, start)
                if cost < best_cost - 1e-9:
                    best, best_cost = candidate, cost
                if step < 2:
                    candidate = _two_opt(paths, candidate, start, budget=18_000_000, wide=True)
                    candidate = _orient(paths, [i for i, _ in candidate], start)
    return Route(
        tuple(paths[i][::-1] if rev else paths[i] for i, rev in best),
        tuple(i for i, _ in best),
        tuple(rev for _, rev in best),
        before,
        best_cost,
    )
