from collections import defaultdict

import numpy as np

from ..v631.alignment import stations
from ..v634.archive import Region, child_ownership, extract, part_key, reference, regions
from ..v634.geometry import bounds, slots
from .singles import identify

COMPLEX = frozenset("⿴⿵⿶⿸⿹⿺⿻")


def arc(line, count):
    return stations(line, count)[0]


def children(g, n):
    return [c for c in g.components if c.parent_id == n.component_id]


def split(g, n, ids, raw, refs):
    cs = children(g, n)
    parts = [sorted(slots(g, c)) for c in cs]
    if (
        len(parts) < 2
        or any(not v for v in parts)
        or sorted(i for part in parts for i in part) != sorted(slots(g, n))
    ):
        return
    targets = [np.vstack([arc(refs[i], 22) for i in v]) for v in parts]
    ls = [raw[i] for i in ids]
    l, h = bounds(ls)
    s, t = bounds([refs[i] for v in parts for i in v])
    if min(*(h - l), *(t - s)) < 1e-5:
        return
    stacks = [[] for _ in cs]
    span = max(t - s)
    for j in ids:
        q = (arc(raw[j], 32) - l) / (h - l) * (t - s) + s
        dist = np.array(
            [np.linalg.norm(q[:, None] - pts, axis=-1).min(axis=1) / span for pts in targets]
        )
        order = np.argsort(dist.mean(axis=1))
        best = order[0]
        second = order[1]
        if dist[best].mean() > 0.16 or (dist[second] - dist[best]).mean() < 0.048:
            return
        if np.mean(dist[best] > dist.min(axis=0) + 0.055) > 0.12:
            return
        stacks[best].append(j)
    if not all(stacks):
        return
    # Check that each child's distinctive reference territory is represented by some assigned ink.
    for k, js in enumerate(stacks):
        pts = np.vstack([(arc(raw[j], 32) - l) / (h - l) * (t - s) + s for j in js])
        rivals = np.vstack([v for b, v in enumerate(targets) if b != k])
        for ix in parts[k]:
            rr = arc(refs[ix], 16)
            unique = np.linalg.norm(rr[:, None] - rivals, axis=-1).min(axis=1) / span > 0.085
            if (
                unique.sum() >= 3
                and (
                    np.linalg.norm(rr[:, None] - pts, axis=-1).min(axis=1)[unique] / span < 0.15
                ).mean()
                < 0.50
            ):
                return
    return [(c, jj) for c, jj in zip(cs, stacks)]


def add_components(graph, root, refs, seen, bank, strict):
    sample = root.sample

    # Keep whole pen-down paths. Ambiguous parent/child ownership still vetoes admission.
    def admit(node, region):
        uid = sample["digest"], node.path, tuple(region.indices)
        if uid in seen or node.confidence < 0.8 or len(slots(graph, node)) < 2:
            return
        if min(np.ptp(np.vstack(region.lines), axis=0)) < 1e-7:
            return
        if child_ownership(graph, node, region, refs, lambda n: []) != node:
            return
        seen.add(uid)
        bank.append(
            {
                "key": part_key(graph, node),
                "sample": uid[0],
                "path": node.path,
                "indices": list(region.indices),
                "aligned": False,
            }
        )

    for soft in () if strict else (False, True):
        for node, region in regions(graph, root, refs, soft=soft):
            admit(node, region)

    def walk(node, indices, enclosed):
        enclosed = enclosed or node.layout in COMPLEX
        for sub, ids in split(graph, node, indices, root.lines, refs) or ():
            if enclosed:
                admit(sub, Region(sample, sub.path, ids))
            walk(sub, ids, enclosed)

    walk(graph.components[0], root.indices, False)


def build(samples, structures, progress=lambda: None, *, strict=False):
    bank, _ = extract(samples, structures, progress)
    seen = {(b["sample"], b["path"], tuple(b["indices"])) for b in bank}
    roots = defaultdict(list)
    singles = []
    for sample in samples:
        progress()
        try:
            graph = structures.graph(sample["character"])
        except KeyError:
            continue
        root = Region(sample, "root", list(range(len(sample["strokes"]))))
        roots[root.char].append(sample["digest"])
        refs = reference(graph)

        add_components(graph, root, refs, seen, bank, strict)
        for raw, slot, strong in identify(root, graph, refs):
            if strict and not strong:
                continue
            singles.append([sample["digest"], raw, slot, strong])
    return {
        "samples": samples,
        "roots": dict(roots),
        "bank": bank,
        "singles": singles,
        "strict": strict,
    }
