"""Assemble complete author components before filling uncovered slots with independent strokes."""

import math
from collections import defaultdict
from functools import lru_cache

import numpy as np

from ..v631.alignment import normalized
from ..v631.component_index import shape_descriptor
from ..v634.archive import Region, Structures, part_key, reference
from ..v634.engine import render
from ..v634.geometry import bounds, pack, relation, slots
from .singles import StrokePool


def extra_crossings(candidate, base, neighbors):
    packed = pack(candidate)
    return sum(relation(packed, n) == 2 and relation(base, r) != 2 for n, r in neighbors)


class Engine:
    def __init__(self, repo, archive):
        self.structures = Structures(repo)
        self.samples = {r["digest"]: r for r in archive["samples"]}
        self.roots = archive["roots"]
        self.by_char = defaultdict(list)
        self.parts = defaultdict(list)
        self.bridges = defaultdict(list)
        for row in archive["samples"]:
            self.by_char[row["character"]].append(row)
        for ent in archive["bank"]:
            region = Region(self.samples[ent["sample"]], ent["path"], ent["indices"])
            canon, variant, role, layout, size = ent["key"].split(":")
            self.parts[canon, variant, int(size)].append((region, role, layout))
            bridge = self.structures.bridge(region.char, region.path)
            if bridge:
                self.bridges[bridge].append(region)
        self.strict = archive.get("strict", False)
        self.strokes = StrokePool(archive["singles"], self.samples, self.structures, self.strict)
        self.descriptor = lru_cache(8192)(self._descriptor)

    def _descriptor(self, char, path):
        graph = self.structures.graph(char)
        node = next(n for n in graph.components if n.path == path)
        shape = shape_descriptor(graph, node)
        span = np.maximum(np.ptp(shape.reshape(-1, 2), axis=0), 1e-8)
        return shape / span

    def components(self, char, g, node, ids, target, is_root):
        candidates = []
        if is_root:
            candidates.extend((region, 0.0) for region in self.bridges.get(char, ()))
        else:
            bridge = self.structures.bridge(char, node.path)
            for digest in self.roots.get(bridge, ()):
                sample = self.samples[digest]
                candidates.append((Region(sample, "root", range(len(sample["strokes"]))), 0.0))
            _, _, role, layout, _ = part_key(g, node).split(":")
            for region, source_role, source_layout in self.parts[
                node.canonical, node.glyph_variant, len(ids)
            ]:
                penalty = 0.0 if (role, layout) == (source_role, source_layout) else 0.09
                if penalty:
                    target_shape = self.descriptor(char, node.path)
                    source_shape = self.descriptor(region.char, region.path)
                    error = np.linalg.norm(target_shape - source_shape, axis=-1)
                    if error.mean() > (0.095 if self.strict else 0.14):
                        continue
                candidates.append((region, penalty))
        lo, hi = bounds(target)
        dest = hi - lo
        if min(dest) < 1e-7:
            return []
        out = []
        seen = set()
        for region, penalty in candidates:
            uid = region.sample["digest"], tuple(region.indices)
            if region.char == char or uid in seen:
                continue
            a, b = bounds(region.lines)
            if min(b - a) < 1e-7:
                continue
            seen.add(uid)
            axes = dest / (b - a)
            cost = penalty + abs(math.log(axes[0] / axes[1]))
            out.append((cost, region, axes, (a + b) / 2, (lo + hi) / 2))
        out.sort(key=lambda row: row[0])
        return out[:6]

    def generate(self, char, limit=1, replay=True, *, comparison_cap=None, distinct_plans=False):
        graph = self.structures.graph(char)
        refs = reference(graph)
        full = tuple(range(len(refs)))
        result = []
        if replay:
            for sample in self.by_char.get(char, ())[:limit]:
                region = Region(sample, "root", range(len(sample["strokes"])))
                result.append(
                    self.output(char, "R", [(full, None, region, normalized(region.lines))])
                )
        if len(result) >= limit:
            return result
        parts = []
        for node in graph.components:
            ids = tuple(sorted(slots(graph, node)))
            root = node.path == "root"
            if len(ids) < 2 or (not root and len(ids) == len(refs)):
                continue
            options = self.components(char, graph, node, ids, [refs[i] for i in ids], root)
            if options:
                key = "root:" + char if root else part_key(graph, node)
                parts.append((ids, key, options))
        # A slot can belong to both a parent and a child. Maximize intact coverage
        # across disjoint blocks, then prefer fewer joins and less deformation.
        masks = [sum(1 << i for i in p[0]) for p in parts]

        @lru_cache(None)
        def plan(mask):
            if not mask:
                return (0, 0, 0.0, ())
            bit = mask & -mask
            best = plan(mask ^ bit)
            for j, (ids, _, opts) in enumerate(parts):
                m = masks[j]
                if not (bit & m and mask & m == m):
                    continue
                count, num, cost, tail = plan(mask ^ m)
                v = count + len(ids), num - 1, cost - opts[0][0], tail + (j,)
                if v[:3] > best[:3]:
                    best = v
            return best

        chosen = plan((1 << len(refs)) - 1)[3]
        covered = {slot for j in chosen for slot in parts[j][0]}
        uncovered = [i for i in range(len(refs)) if i not in covered]
        seen_plans = set()
        for variant in range(limit - len(result)):
            choices = [
                self.strokes.choice(char, i, graph.strokes[i].median, refs[i], variant)
                for i in uncovered
            ]
            # Equal source and placed ink guarantee the exact same rendered candidate.
            # The first candidate alone may receive an additional reviewed correction:
            # keep its next occurrence too, at its original position.
            if distinct_plans and result:
                key = (
                    tuple(variant % len(parts[j][2]) for j in chosen),
                    tuple(
                        None
                        if choice is None
                        else (
                            choice[0].sample["digest"],
                            choice[0].path,
                            tuple(choice[0].indices),
                            tuple(line.tobytes() for line in choice[1]),
                        )
                        for choice in choices
                    ),
                )
                if key in seen_plans:
                    continue
                seen_plans.add(key)
            groups = []
            adjustable = []
            for j in chosen:
                ids, key, options = parts[j]
                _, region, axes, center, dest = options[variant % len(options)]
                if comparison_cap is not None:
                    axes = np.minimum(axes, min(axes) * comparison_cap)
                placed = [(v - center) * axes + dest for v in region.lines]
                if comparison_cap is None and max(axes) > min(axes) * 1.30:
                    adjustable.append((len(groups), region, axes, center, dest))
                groups.append((ids, key, region, placed))
            singles = missing = 0
            for slot, choice in zip(uncovered, choices, strict=True):
                ref = refs[slot]
                if choice:
                    region, lines = choice
                    groups.append(((slot,), None, region, lines))
                    singles += 1
                else:
                    groups.append(((slot,), None, None, [ref]))
                    missing += 1
            # Compare against the actually assembled neighbors. Prefer full fit on ties.
            for j, region, axes, center, dest in adjustable:
                ids, key, _, lines = groups[j]
                base = pack([refs[i] for i in ids])
                neighbors = []
                for k, (other, _, _, placed) in enumerate(groups):
                    if k != j:
                        neighbors.append((pack(placed), pack([refs[i] for i in other])))

                score = extra_crossings(lines, base, neighbors)
                for cap in (1.30, 1.0):
                    if not score:
                        break
                    alt = [
                        (v - center) * np.minimum(axes, axes.min() * cap) + dest
                        for v in region.lines
                    ]
                    trial = extra_crossings(alt, base, neighbors)
                    if trial < score:
                        lines, score = alt, trial
                groups[j] = ids, key, region, lines
            kind = ("S" if missing == len(refs) else "M") if missing else ("A" if singles else "P")
            result.append(self.output(char, kind, groups))
        return result

    @staticmethod
    def output(char, kind, groups):
        result = render(char, kind, groups)
        result["version"] = "6.3.6"
        for source in result["sources"]:
            source["slots"] = list(source["slots"])
            if source["path"] == "single":
                source["kind"] = "author_single_stroke"
        return result
