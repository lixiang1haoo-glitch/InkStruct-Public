"""Rank additional recordings by their direct replay and their shared component gaps."""

import csv
from collections import defaultdict
from functools import lru_cache
from hashlib import sha256

from ..generation_workflow import resources


@lru_cache(maxsize=1)
def catalog():
    path = resources() / "configs/collection/research_v1/component634.csv"
    raw = path.read_bytes().replace(b"\r\n", b"\n")
    if sha256(raw).hexdigest() != "4a1d99a9d6c631db48f84fc0f1472a5dbac68828d8a10e4a3316cb4b321e85b3":
        raise ValueError("6.3.4 推荐字表校验失败")
    return {
        row["character"]: (
            int(row["bcc_count"]),
            int(row["recording_rank"] or 0),
            frozenset(row["components"].split()),
            frozenset(row["whole_bridges"].split()),
            tuple(frozenset(p.split("+")) for p in row["plans"].split()),
        )
        for row in csv.DictReader(raw.decode("utf8").splitlines())
    }


def recorded_order():
    return sorted((c for c, row in catalog().items() if row[1]), key=lambda c: catalog()[c][1])


def package_evidence(font):
    categories, components = {}, set()
    rank = {"R": 5, "P": 4, "A": 3, "M": 2, "U": 1, "S": 0}
    for row in font.records:
        if not row.get("enabled", True):
            continue
        c = row["character"]
        summary = font.provenance[row["candidate_id"]]
        kind = summary.get("generation_category")
        if kind not in rank:
            if (
                summary.get("generation_mode") == "same_character"
                or summary.get("source_kind") == "recorded"
            ):
                kind = "R"
            else:
                kind = {"partial": "M", "reference_only": "S"}.get(summary.get("author_source_status"), "U")
        if rank[kind] > rank.get(categories.get(c), -1):
            categories[c] = kind
        components.update(summary.get("component_keys", ()))
    return categories, components


def recommend(font, count, recorded=(), cancelled=lambda: False):
    """A new whole is certain. Other words benefit only if a complete structural plan is plausible."""
    if type(count) is not int or count < 1:
        raise ValueError("请填写正整数补录字数")
    rows = catalog()
    kinds, known = package_evidence(font)
    already = set(recorded) | {c for c, k in kinds.items() if k == "R"}
    for c in already & rows.keys():
        known.update(rows[c][3])
    # Missing glyphs and reference-only glyphs have full direct value. Partial and
    # unclassified historical candidates still benefit from guaranteed whole replay.
    weights = {
        c: max(1, row[0]) * ({"M": 0.70, "U": 0.45, "A": 0.30}.get(kinds.get(c), 1.0))
        for c, row in rows.items()
        if c not in already and kinds.get(c) != "P"
    }
    donors = {c: row[2] | row[3] for c, row in rows.items() if c not in already}
    remaining_plans = {c: [p - known for p in rows[c][4]] for c in weights}
    affected = defaultdict(set)
    for c, plans in remaining_plans.items():
        for p in plans:
            for key in p:
                affected[key].add(c)
    scores = {c: weights.get(c, 0.0) for c in donors}
    # Credit near-complete plans. As each recording is selected, withdraw the old
    # credits, then compute the new gaps and avoid counting the same target twice.
    by_key = defaultdict(set)
    for c, keys in donors.items():
        for k in keys - known:
            by_key[k].add(c)

    def credits(target):
        best = {}
        weight = weights[target]
        for missing in remaining_plans[target]:
            if not missing:
                return {}
            if len(missing) > 3:
                continue
            for key in missing:
                for c in by_key[key]:
                    if c != target:
                        supplied = len(donors[c] & missing)
                        best[c] = max(best.get(c, 0.0), weight * 0.30 * supplied / len(missing) ** 2)
        return best

    old = {}
    for c in weights:
        if cancelled():
            return []
        old[c] = credits(c)
        for donor, v in old[c].items():
            scores[donor] += v
    selected = []
    projected = set()
    for _ in range(min(count, len(donors))):
        if cancelled():
            return []
        chosen = max(scores, key=lambda c: (scores[c], rows[c][0], -ord(c)))
        if scores[chosen] <= 0:
            break
        selected.append(chosen)
        scores.pop(chosen)
        new = donors[chosen] - known
        known.update(new)
        targets = {chosen}.union(*(affected.pop(k, set()) for k in new))
        for target in targets:
            for donor, v in old.pop(target, {}).items():
                if donor in scores:
                    scores[donor] -= v
            if target not in weights or target in selected:
                continue
            remaining_plans[target] = [p - new for p in remaining_plans[target]]
            if target in scores and target not in projected and any(not p for p in remaining_plans[target]):
                scores[target] -= 0.30 * weights[target]
                projected.add(target)
            old[target] = credits(target)
            for donor, v in old[target].items():
                if donor in scores:
                    scores[donor] += v
    return selected
