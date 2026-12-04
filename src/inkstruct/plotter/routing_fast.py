"""Spatial seeds and vectorized endpoint search for open routes."""

import math

import numpy as np


def greedy(paths, allow_reverse, start, order=None):
    indices = range(len(paths)) if order is None else order
    starts = np.array([complex(*path[0]) for path in paths])
    ends = np.array([complex(*path[-1]) for path in paths])
    current = complex(*start)
    route = []
    for offset in range(0, len(indices), 512):
        ids = np.array(sorted(indices[offset:offset + 512]))
        first, last = starts[ids], ends[ids]
        visited = np.zeros(len(ids), dtype=bool)
        for _ in ids:
            distance = np.abs(first - current)
            if allow_reverse:
                backward = np.abs(last - current)
                reversals = backward < distance
                distance = np.minimum(distance, backward)
            distance[visited] = np.inf
            chosen = int(distance.argmin())
            reverse = allow_reverse and bool(reversals[chosen])
            route.append((int(ids[chosen]), reverse))
            current = first[chosen] if reverse else last[chosen]
            visited[chosen] = True
    return route


def grid_order(paths, start):
    """Nearest endpoint seed with adjacent grid cells and a global fallback."""
    pairs = [(path[0], path[-1]) for path in paths]
    ends = [p[0] for p in pairs] + [p[1] for p in pairs]
    xmin, ymin = map(min, zip(*ends))
    xmax, ymax = map(max, zip(*ends))
    padding = (xmax - xmin + ymax - ymin) / 200
    if not padding:
        return list(range(len(paths)))
    count = len(paths)
    bins = 4 + math.isqrt(count // 25)
    xmin -= padding
    ymin -= padding
    dx = (xmax + padding - xmin) / bins
    dy = (ymax + padding - ymin) / bins

    def locate(point):
        x, y = point
        return (max(0, min(bins - 1, math.floor((x - xmin) / dx))),
                max(0, min(bins - 1, math.floor((y - ymin) / dy))))

    cells = {}
    locations = []
    for index, point in enumerate(ends):
        cell = locate(point)
        locations.append(cell)
        cells.setdefault(cell, set()).add(index)
    remaining = set(range(2 * count))
    position = start
    order = []
    for _ in paths:
        x, y = locate(position)
        nearby = [index for cy in range(y - 1, y + 2) for cx in range(x - 1, x + 2)
                  for index in cells.get((cx, cy), ())]
        closest = min(nearby or remaining, key=lambda i: (math.dist(position, ends[i]), i))
        index = closest % count
        order.append(index)
        position = ends[index + count] if closest == index else ends[index]
        for endpoint in (index, index + count):
            remaining.remove(endpoint)
            cells[locations[endpoint]].remove(endpoint)
    return order


def two_opt(paths, order, start, budget=1_000_000, *, wide=False):
    """Refine a route by scoring the two boundary edges of each reversal."""
    nodes = np.array([2 * i + int(reverse) for i, reverse in order], dtype=int)
    endpoints = np.array([complex(*point) for path in paths for point in (path[0], path[-1])])
    n = len(nodes)
    span = (n if n <= 3000 else 512) if wide else (n if n <= 512 else 128)
    for _ in range(4):
        improved = False
        for i in range(n):
            if budget <= 0:
                break
            after = min(n, i + span, i + budget)
            budget -= after - i
            exits = endpoints[nodes[i:after] ^ 1]
            prior = endpoints[nodes[i - 1] ^ 1] if i else complex(*start)
            entry = endpoints[nodes[i]]
            gains = np.abs(prior - exits) - abs(prior - entry)
            following = endpoints[nodes[i + 1:min(after + 1, n)]]
            gains[:len(following)] += np.abs(entry - following) - np.abs(exits[:len(following)] - following)
            best = int(gains.argmin())
            if gains[best] < -1e-9:
                nodes[i:i + best + 1] = nodes[i:i + best + 1][::-1] ^ 1
                improved = True
        if not improved or budget <= 0:
            break
    return [(int(node) // 2, bool(node % 2)) for node in nodes]
