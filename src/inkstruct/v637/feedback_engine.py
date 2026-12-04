"""Scoped 6.3.7 repairs with hash-bound visual acceptance and 6.3.6 fallback."""

from contextlib import closing
from dataclasses import dataclass
from functools import cached_property
import json
import sqlite3

import numpy as np

from inkstruct.v631.alignment import stations
from inkstruct.v634.archive import Region, reference
from inkstruct.v634.geometry import bounds, pack, relation
from inkstruct.v636.engine import Engine, extra_crossings
from inkstruct.v636.singles import profile
from .v2_engine import geometry_cost


@dataclass(frozen=True)
class RepairTarget:
    rule: str
    slots: tuple
    source: str
    note: str


class RepairRules:
    def __init__(self, path):
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            self.semantics = {
                (ch, i - 1): kind
                for ch, i, kind in conn.execute("SELECT * FROM feedback_stroke_semantics")
            }
            self.align = {
                (sample, raw - 1): (ch, old - 1, new - 1)
                for ch, _, sample, raw, old, new in conn.execute(
                    "SELECT * FROM feedback_source_alignment"
                )
            }
            self.components = {
                (sample, path): (
                    ch,
                    tuple(i - 1 for i in json.loads(old)),
                    tuple(i - 1 for i in json.loads(new)),
                )
                for ch, path, sample, old, new, _ in conn.execute(
                    "SELECT * FROM feedback_component_extraction"
                )
            }
            self.targets = {
                ch: RepairTarget(rule, tuple(i - 1 for i in json.loads(slots)), source, note)
                for ch, rule, slots, source, note in conn.execute(
                    "SELECT * FROM feedback_repair_targets"
                )
            }


def trajectory(line):
    return np.asarray([(p["x"], p["y"]) for p in line["points"]])


def horizontal(line):
    dx, dy = line[-1] - line[0]
    return dx > 1e-6 and abs(dy) <= 0.28 * dx and np.ptp(line[:, 1]) <= 0.32 * dx


def vertical(line):
    dx, dy = line[-1] - line[0]
    # A narrow upright author stroke can return upward at the end.
    return dy > 1e-6 and abs(dx) <= 0.15 * dy and np.ptp(line[:, 0]) <= 0.20 * dy


def fitted_stroke(region, target):
    _, source_center, source_radius = profile(region.lines[0])
    _, target_center, target_radius = profile(target)
    return (region.lines[0] - source_center) * (target_radius / source_radius) + target_center


def ear_placements(line, target, neighbors):
    base = pack([target])
    yield line
    if not extra_crossings([line], base, neighbors):
        return
    initially_connected = [
        actual
        for actual, ref in neighbors
        if relation(base, ref) == 2 and relation(pack([line]), actual) == 2
    ]
    # Retry translations of the replaced stroke alone, preserving the required
    # intersections already present in the trial. Keep the original as a fallback.
    for dx in (-0.060, -0.045, -0.030, -0.015, 0.0, 0.015, 0.030, 0.045, 0.060):
        for dy in (0.0, 0.015, 0.030):
            if not dx and not dy:
                continue
            shifted = line + (dx, dy)
            if any(relation(pack([shifted]), actual) != 2 for actual in initially_connected):
                continue
            if not extra_crossings([shifted], base, neighbors):
                yield shifted


def fitted_component(region, target):
    lo, hi = bounds(target)
    source_lo, source_hi = bounds(region.lines)
    if min(source_hi - source_lo) <= 1e-7:
        return None
    axes = (hi - lo) / (source_hi - source_lo)
    return [
        (line - (source_lo + source_hi) * 0.5) * axes + (lo + hi) * 0.5 for line in region.lines
    ]


def lower_edge_coverage(lines, target):
    """Measure the middle of the target's bottom stroke on any pen-down path."""
    lo, hi = bounds(target)
    tolerance = max(hi - lo) * 0.115
    lower = stations(target[-1], 21)[0][3:-3]
    horizontal_trace = []
    for line in lines:
        xy, vec, _ = stations(line, 56)
        horizontal_trace.extend(xy[np.abs(vec[:, 0]) >= 0.76])
    if not horizontal_trace:
        return 0.0
    dist = np.linalg.norm(lower[:, None] - np.asarray(horizontal_trace)[None, :], axis=2)
    return float(np.mean(dist.min(axis=1) <= tolerance))


class FeedbackEngine:
    def __init__(self, baseline, archive, rules):
        self.baseline = baseline
        self.rules = rules
        self.singles = self.corrected_singles(archive["singles"])
        self.mouths = []
        for entry in archive["bank"]:
            if not entry["key"].startswith("口:mouth-top:"):
                continue
            review = rules.components.get((entry["sample"], entry["path"]))
            if review and tuple(entry["indices"]) == review[1] and not review[2]:
                continue
            self.mouths.append(
                Region(baseline.samples[entry["sample"]], entry["path"], entry["indices"])
            )

    def corrected_singles(self, records):
        output = []
        for digest, raw, ordinal, strong in records:
            sample = self.baseline.samples[digest]
            review = self.rules.align.get((digest, raw))
            if review:
                author_char, before, after = review
                if author_char != sample["character"] or before != ordinal:
                    raise ValueError("原录笔位与复核记录不一致")
                ordinal = after
            output.append((Region(sample, "single", [raw]), ordinal, strong))
        return output

    def refine(self, char, original):
        rule = self.rules.targets.get(char)
        if rule is None or original["category"] == "R":
            return original, None
        graph = self.baseline.structures.graph(char)
        refs = reference(graph)
        groups = {}
        for src, stroke in zip(original["sources"], original["strokes"], strict=True):
            ids = tuple(src["slots"])
            group = groups.setdefault(ids, [src, [], []])
            if src["source_raw_order"] is not None:
                group[1].append(src["source_raw_order"] - 1)
            group[2].append(trajectory(stroke))
        group = groups.get(rule.slots)
        if group is None or group[0]["character"] != rule.source:
            return original, None
        source, indices, ink = group
        target = [refs[slot] for slot in rule.slots]
        neighbors = [
            (pack(lines), pack([refs[i] for i in ids]))
            for ids, (_, _, lines) in groups.items()
            if ids != rule.slots
        ]
        if rule.rule in ("horizontal", "ear"):
            line = target[0]
            if rule.rule == "horizontal":
                assert self.rules.semantics[char, rule.slots[0]] == "横"
                eligible = self.horizontal_regions
            else:
                original_alignment = self.rules.align.get((source["source_sha256"], indices[0]))
                if original_alignment is None:
                    return original, None
                eligible = [
                    region
                    for region, ordinal, _ in self.singles
                    if region.sample["digest"] == source["source_sha256"]
                    and ordinal == original_alignment[1]
                    and vertical(region.lines[0])
                ]
            rank = []
            for region in eligible:
                fit = fitted_stroke(region, line)
                variants = ear_placements(fit, line, neighbors) if rule.rule == "ear" else (fit,)
                for placed in variants:
                    rank.append(
                        (
                            extra_crossings([placed], pack(target), neighbors),
                            geometry_cost(placed, line),
                            self.baseline.uid(region),
                            region,
                            [placed],
                        )
                    )
            if not rank:
                return original, None
            _, _, _, region, placed = min(rank, key=lambda row: row[:3])
            metric = None
        else:
            reviewed = self.rules.components.get((source["source_sha256"], source["path"]))
            if not reviewed or reviewed[:2] != (source["character"], tuple(indices)):
                return original, None
            corrected = Region(
                self.baseline.samples[source["source_sha256"]], source["path"], reviewed[2]
            )
            if rule.rule == "trim_component":
                region = corrected
                placed = fitted_component(region, target)
                metric = None
            else:
                assert not corrected.indices
                viable = []
                for region in self.mouths:
                    trial = fitted_component(region, target)
                    if trial is None:
                        continue
                    coverage = lower_edge_coverage(trial, target)
                    if coverage >= 0.65:
                        cost = sum(geometry_cost(a, b) for a, b in zip(trial, target)) / len(target)
                        viable.append(
                            (
                                extra_crossings(trial, pack(target), neighbors),
                                -coverage,
                                cost,
                                self.baseline.uid(region),
                                region,
                                trial,
                            )
                        )
                if not viable:
                    return original, None
                _, coverage, _, _, region, placed = min(viable, key=lambda row: row[:4])
                metric = dict(
                    bottom_before=round(lower_edge_coverage(ink, target), 3),
                    bottom_after=round(-coverage, 3),
                )
            if placed is None:
                return original, None
        changed = []
        for ids, (src, orders, lines) in groups.items():
            if ids == rule.slots:
                chosen, lines = region, placed
            else:
                chosen = (
                    Region(self.baseline.samples[src["source_sha256"]], src["path"], orders)
                    if orders
                    else None
                )
            changed.append((ids, src["component"], chosen, lines))
        fixed = Engine.output(char, original["category"], changed)
        fixed["version"] = "6.3.7"
        return fixed, dict(
            source=region.char,
            path=region.path,
            strokes=[i + 1 for i in region.indices],
            scope=rule.rule,
            measure=metric,
        )

    @cached_property
    def horizontal_regions(self):
        result = []
        for region, ordinal, strong in self.singles:
            graph = self.baseline.structures.graph(region.char)
            name = self.rules.semantics.get((region.char, ordinal))
            identified = (
                name == "横" if name else horizontal(np.asarray(graph.strokes[ordinal].median))
            )
            if strong and identified and horizontal(region.lines[0]):
                result.append(region)
        return result
