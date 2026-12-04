"""Localized author-ink placement for explicitly reviewed target roles."""

from collections import defaultdict
from contextlib import closing
from itertools import product
import json
import sqlite3

import numpy as np

from .feedback_engine import FeedbackEngine, trajectory
from inkstruct.v634.archive import Region, reference
from inkstruct.v631.alignment import stations
from inkstruct.v634.geometry import bounds, pack, relation
from inkstruct.v636.engine import Engine
from .v2_engine import geometry_cost


def grouped(glyph, samples):
    entries = defaultdict(list)
    for source, stroke in zip(glyph["sources"], glyph["strokes"], strict=True):
        entries[tuple(source["slots"])].append((source, trajectory(stroke)))
    result = {}
    for slots, rows in entries.items():
        source = rows[0][0]
        region = None
        if source["source_sha256"]:
            region = Region(
                samples[source["source_sha256"]],
                source["path"],
                [s["source_raw_order"] - 1 for s, _ in rows],
            )
        result[slots] = (source["component"], region, [p for _, p in rows])
    return result


def fit(lines, targets, blend):
    lo, hi = bounds(lines)
    a, b = bounds(targets)
    size = np.maximum(hi - lo, 1e-8)
    uniform = max(b - a) / max(size)
    # Thin near-vertical and near-horizontal trajectories retain their small deviations.
    axes = np.where(
        (b - a) > 0.025 * max(b - a), np.maximum((b - a) / size, uniform * 0.12), uniform
    )
    scale = uniform * (np.clip(axes / uniform, 0.12, 8.0) ** blend)
    return [(line - (lo + hi) / 2) * scale + (a + b) / 2 for line in lines]


def outline_error(lines, targets):
    return float(np.mean([geometry_cost(a, b) for a, b in zip(lines, targets, strict=True)]))


def outer_fits(region, target):
    """Try a single affine transform of the recorded contour; keep every pen-down point."""
    fitted = fit(region.lines, target, 1.0)
    actual = np.vstack([stations(line, 24)[0] for line in fitted])
    desired = np.vstack([stations(line, 24)[0] for line in target])
    a, b = actual.mean(axis=0), desired.mean(axis=0)
    matrix = np.linalg.lstsq(actual - a, desired - b, rcond=0.02)[0]
    if np.linalg.det(matrix) <= 0:
        return
    matrix = np.clip(matrix, [-0.75, -0.75], [1.35, 1.35])
    matrix[0, 0], matrix[1, 1] = np.clip(np.diag(matrix), 0.7, 1.35)
    matrix[0, 1], matrix[1, 0] = np.clip([matrix[0, 1], matrix[1, 0]], -0.75, 0.75)
    for fraction in (0.65, 1.0):
        transform = np.eye(2) * (1 - fraction) + fraction * matrix
        if np.linalg.det(transform) > 0.35:
            yield [(line - a) @ transform + b for line in fitted]


class ReviewedPlacementEngine(FeedbackEngine):
    def __init__(self, baseline, archive, rules, database, profile):
        super().__init__(baseline, archive, rules)
        self.profile = profile
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            rows = db.execute(
                "SELECT character,kind,explanation,operations_json FROM feedback_placement_rules WHERE profile_sha256=?",
                (profile,),
            )
            self.plans = {c: (k, why, json.loads(ops)) for c, k, why, ops in rows}
            self.recordings = {}
            if self.plans:
                for char, prefix in db.execute("SELECT * FROM feedback_recording_keys"):
                    [row] = [
                        s
                        for key, s in baseline.samples.items()
                        if key.startswith(prefix) and s["character"] == char
                    ]
                    self.recordings[char] = row

    def options(self, op, groups):
        ids = tuple(i - 1 for i in op["slots"])
        for offer in op["offers"]:
            if offer == "keep":
                yield groups[ids][1]
            elif offer.startswith("part:"):
                [(_, parent, _)] = [g for slots, g in groups.items() if set(ids) <= set(slots)]
                indices = [parent.indices[int(i) - 1] for i in offer[5:].split(",")]
                yield Region(
                    parent.sample,
                    "single" if len(ids) == 1 else parent.path + "/reviewed/" + op["role"],
                    indices,
                )
            else:
                row = self.recordings[offer[0]]
                indices = [int(i) - 1 for i in offer[1:].split(",")]
                path = op.get("source_path") or (
                    "single" if len(ids) == 1 else "reviewed/" + op["role"]
                )
                yield Region(row, path, indices)

    def refine(self, char, original):
        if char not in self.plans:
            return super().refine(char, original)
        if original["category"] == "R":
            return original, None
        refs = reference(self.baseline.structures.graph(char))
        groups = grouped(original, self.baseline.samples)
        _, _, operations = self.plans[char]
        affected = {i - 1 for op in operations for i in op["slots"]}
        assert all(not (affected & set(ids)) or set(ids) <= affected for ids in groups)
        keep = {ids: g for ids, g in groups.items() if not (set(ids) & affected)}
        fixed = [(pack(lines), pack([refs[i] for i in ids])) for ids, (_, _, lines) in keep.items()]
        options = []
        for op in operations:
            ids = tuple(i - 1 for i in op["slots"])
            target = [refs[i] for i in ids]
            base = pack(target)
            choices = []
            for region in self.options(op, groups):
                variants = [(fit(region.lines, target, b), b) for b in (0.8, 1.0, 0.55)]
                if op.get("placement") == "uniform":
                    slo, shi = bounds(region.lines)
                    tlo, thi = bounds(target)
                    scale = min((thi - tlo) / (shi - slo))
                    variants = [
                        (
                            [
                                (line - (slo + shi) / 2) * scale + (tlo + thi) / 2
                                for line in region.lines
                            ],
                            1.0,
                        )
                    ]
                moves = [(0.0, 0.0), (-0.018, 0.0), (0.018, 0.0), (0.0, -0.018), (0.0, 0.018)]
                if char in "丐氛抛旭周":
                    variants.extend((lines, 0.8) for lines in outer_fits(region, target))
                    moves.extend(
                        (x, y) for x in (-0.08, -0.04, 0.0, 0.04, 0.08) for y in (-0.05, 0.0, 0.05)
                    )
                for fitted, blend in variants:
                    for dx, dy in moves:
                        placed = [line + (dx, dy) for line in fitted]
                        geom = pack(placed)
                        mismatches = [
                            int(relation(geom, a) == 2) - int(relation(base, b) == 2)
                            for a, b in fixed
                        ]
                        extra = mismatches.count(1)
                        missed = mismatches.count(-1)
                        error = (
                            outline_error(placed, target)
                            + 0.16 * (abs(dx) + abs(dy))
                            + 0.003 * (1 - blend)
                        )
                        choices.append(
                            (extra, missed, error, ids, region, placed, geom, base, op["role"])
                        )
            # Keep several different positions for checking mutual intersections.
            choices.sort(key=lambda row: (row[0], row[2] + 0.024 * row[1]))
            options.append(choices[:8])
        best = None
        for combo in product(*options):
            extra = sum(c[0] for c in combo)
            cost = sum(c[2] + 0.024 * c[1] for c in combo)
            for j, a in enumerate(combo):
                for b in combo[:j]:
                    actual, expected = relation(a[6], b[6]), relation(a[7], b[7])
                    extra += int(actual == 2 and expected != 2)
                    cost += 0.024 * (actual != 2 and expected == 2)
            if best is None or (extra, cost) < best[0]:
                best = (extra, cost), combo
        chosen = list((ids, *g) for ids, g in keep.items())
        trace = []
        for _, _, _, ids, region, lines, _, _, role in best[1]:
            chosen.append((ids, role, region, lines))
            trace.append((ids, role, region.char, [i + 1 for i in region.indices]))
        has_reference = any(region is None for _, _, region, _ in chosen)
        has_single = any(region and region.path == "single" for _, _, region, _ in chosen)
        kind = "M" if has_reference else "A" if has_single else "P"
        result = Engine.output(char, kind, chosen)
        result["version"] = "6.3.7"
        return result, trace
