"""Place physical author strokes as intact parts; reference strokes fill remaining slots."""

from collections import defaultdict
from functools import lru_cache

import numpy as np

from ..v631.alignment import normalized
from ..v631.component_index import shape_descriptor
from ..v631.connected import fit_component, slots
from .archive import Region, Structures, part_key, reference
from .geometry import pack, relation


class Engine:
    def __init__(self, repo, archive):
        self.structures = Structures(repo)
        self.samples = {s["digest"]: s for s in archive["samples"]}
        self.by_char = defaultdict(list)
        for sample in self.samples.values():
            self.by_char[sample["character"]].append(sample)
        self.roots = archive["roots"]
        self.bank = defaultdict(list)
        for entry in archive["bank"]:
            self.bank[entry["key"]].append(entry)
        self.descriptor = lru_cache(4096)(self._descriptor)

    def _descriptor(self, char, path):
        graph = self.structures.graph(char)
        node = next(n for n in graph.components if n.path == path)
        a, b, c, d = node.bbox
        return shape_descriptor(graph, node), np.log(max(c - a, 1e-8) / max(d - b, 1e-8))

    def choices(self, char, graph, node, target):
        key = part_key(graph, node)
        entries = self.bank.get(key, ())
        bridge = self.structures.bridge(char, node.path)
        entries = [
            *entries,
            *(
                dict(
                    sample=digest,
                    indices=list(range(len(self.samples[digest]["strokes"]))),
                    path="root",
                    aligned=False,
                )
                for digest in self.roots.get(bridge, ())
            ),
        ]
        out, seen = [], set()
        span = np.ptp(np.vstack(target), axis=0)
        if min(span) < 1e-7:
            return []
        for entry in entries:
            sample = self.samples[entry["sample"]]
            uid = entry["sample"], tuple(entry["indices"])
            if sample["character"] == char or uid in seen:
                continue
            if entry["aligned"]:
                shape, aspect = self.descriptor(char, node.path)
                other, ratio = self.descriptor(sample["character"], entry["path"])
                if abs(aspect - ratio) > 0.7 or np.linalg.norm(shape - other, axis=-1).mean() > 0.18:
                    continue
            region = Region(sample, entry["path"], entry["indices"])
            source = np.ptp(np.vstack(region.lines), axis=0)
            if min(source) < 1e-7:
                continue
            mismatch = abs(np.log((source[0] / source[1]) / (span[0] / span[1])))
            if mismatch <= np.log(1.65):
                seen.add(uid)
                out.append((mismatch, region))
        return self._place(out, target)

    @staticmethod
    def _place(choices, target):
        selected = []
        seen = set()
        for _, region in choices[:2] + sorted(choices, key=lambda pair: pair[0])[:4]:
            uid = region.sample["digest"], tuple(region.indices)
            if uid not in seen:
                seen.add(uid)
                selected.append((region, pack(fit_component(region.lines, target))))
        return selected

    def generate(self, char, limit, replay):
        graph = self.structures.graph(char)
        refs = reference(graph)
        outputs = []
        if replay:
            for sample in self.by_char[char][:limit]:
                root = Region(sample, "root", list(range(len(sample["strokes"]))))
                outputs.append(
                    render(char, "R", [(list(range(len(refs))), None, root, normalized(root.lines))])
                )
        if len(outputs) >= limit:
            return outputs
        parts = []
        for node in graph.components:
            ids = sorted(slots(graph, node))
            if node.path == "root" or not 2 <= len(ids) < len(refs):
                continue
            target = [refs[i] for i in ids]
            choices = self.choices(char, graph, node, target)
            if choices:
                parts.append((ids, part_key(graph, node), pack(target), choices))
        parts.sort(key=lambda p: -len(p[0]))
        full = frozenset(range(len(refs)))
        checks = {}

        def compatible(i, j, choice, previous):
            key = i, j, choice, previous
            if key not in checks:
                a, b = parts[i], parts[j]
                checks[key] = relation(a[3][choice][1], b[3][previous][1]) <= relation(a[2], b[2])
            return checks[key]

        def partitions(remaining, plan):
            if not remaining:
                yield plan
                return
            first = min(remaining)
            for i, (ids, *_) in enumerate(parts):
                if first in ids and remaining.issuperset(ids):
                    yield from partitions(remaining.difference(ids), [*plan, i])

        for plan in partitions(full, []):
            order = sorted(plan, key=lambda i: len(parts[i][3]))
            budget = 96

            def search(level, chosen):
                nonlocal budget
                if level == len(order):
                    groups = []
                    for i, v in chosen:
                        ids, key, _, choices = parts[i]
                        region, placed = choices[v]
                        groups.append((ids, key, region, placed[0]))
                    outputs.append(render(char, "P", groups))
                    return
                i = order[level]
                for v in range(len(parts[i][3])):
                    if budget <= 0 or len(outputs) >= limit:
                        return
                    budget -= 1
                    if all(compatible(i, j, v, w) for j, w in chosen):
                        search(level + 1, [*chosen, (i, v)])

            search(0, [])
            if len(outputs) >= limit:
                break
        if outputs:
            return outputs
        for ids, key, base, choices in parts:
            remaining = sorted(full.difference(ids))
            outside = [pack([refs[j]]) for j in remaining]
            for region, placed in choices:
                if all(relation(placed, o) <= relation(base, o) for o in outside):
                    return [
                        render(
                            char,
                            "M",
                            [
                                (ids, key, region, placed[0]),
                                *(([j], None, None, [refs[j]]) for j in remaining),
                            ],
                        )
                    ]
        return [render(char, "S", [([i], None, None, [r]) for i, r in enumerate(refs)])]


def render(char, kind, groups):
    strokes, sources = [], []
    clock = 0
    for ids, key, region, placed in sorted(groups, key=lambda g: min(g[0])):
        indices = region.indices if region else range(len(placed))
        for i, xy in zip(indices, placed, strict=True):
            sample = region.sample if region else None
            raw = sample["strokes"][i] if sample else None
            points = []
            for j, (x, y) in enumerate(xy):
                point = {"x": float(x), "y": float(y)}
                if raw:
                    if sample.get("timing", True):
                        point["t_ms"] = clock + max(0, raw[j][3] - raw[0][3])
                    if sample["pressure"]:
                        point["pressure"] = raw[j][2]
                points.append(point)
            clock = points[-1].get("t_ms", clock) + 1
            order = len(strokes) + 1
            strokes.append(
                dict(
                    order=order,
                    stroke_ref=f"stroke-{order}",
                    points=points,
                    dynamic_origin={
                        "pressure": "inherited" if sample and sample["pressure"] else "absent",
                        "time": "inherited_retimed" if sample and sample.get("timing", True) else "absent",
                        "pen_state": "absent",
                    },
                )
            )
            sources.append(
                dict(
                    order=order,
                    kind=("reference" if not sample else "author_complete_component"),
                    character=sample["character"] if sample else "",
                    sample_id=sample["id"] if sample else "",
                    source_sha256=sample["digest"] if sample else "",
                    source_raw_order=i + 1 if sample else None,
                    component=key,
                    path=region.path if region else None,
                    slots=ids,
                )
            )
    return {"character": char, "category": kind, "strokes": strokes, "sources": sources}
