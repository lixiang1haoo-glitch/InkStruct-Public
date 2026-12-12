"""Bridge 6.3.8 interpolation to immutable batch and font provenance."""

from ..fonts.core import encoded, sha


def supplement(originals, target):
    from .interpolation import interpolated_candidates

    identities = {}
    for left, right, ratio, geometry in interpolated_candidates(originals, target):
        parents = []
        for index in (left, right):
            if index not in identities:
                identities[index] = sha(encoded(originals[index]))
            parents.append({"id": identities[index], "category": originals[index]["category"]})
        strokes, sources = [], []
        for line in geometry:
            order, other = line["order"], line["right_stroke_order"]
            a, b = originals[left]["sources"][order - 1], originals[right]["sources"][other - 1]
            strokes.append({
                "order": order, "stroke_ref": f"stroke-{order}", "points": line["points"],
                "dynamic_origin": {"pressure": "absent", "time": "absent", "pen_state": "absent"},
            })
            sources.append({
                "order": order, "kind": "interpolated", "slots": a["slots"],
                "right_order": other, "uses_reference": "reference" in (a["kind"], b["kind"]),
            })
        yield {
            "character": originals[left]["character"], "version": "6.3.8", "category": "I",
            "interpolation": {"parents": parents, "ratio": ratio},
            "strokes": strokes, "sources": sources,
        }


def validate_parents(candidates):
    """Every derived stroke must resolve to two earlier original candidates in this glyph."""
    originals = {}
    for candidate in candidates:
        if candidate["category"] != "I":
            originals[sha(encoded(candidate))] = candidate
            continue
        info = candidate["interpolation"]
        parents = info["parents"]
        if (len(parents) != 2 or parents[0]["id"] == parents[1]["id"]
                or type(info["ratio"]) not in (int, float) or not 0 < info["ratio"] < 1):
            raise ValueError("插值生成的父候选或比例无效")
        pair = [originals.get(parent["id"]) for parent in parents]
        if any(parent is None or parent["category"] != ref["category"]
               for ref, parent in zip(parents, pair)):
            raise ValueError("插值生成的父候选与本字原始记录不符")
        left, right = (parent["sources"] for parent in pair)
        sources = candidate["sources"]
        if (len(sources) != len(left) or len(left) != len(right)
                or sorted(s["right_order"] for s in sources) != list(range(1, len(right) + 1))):
            raise ValueError("插值生成的笔画对应不完整")
        for index, source in enumerate(sources):
            a, b = left[index], right[source["right_order"] - 1]
            if (source["kind"] != "interpolated" or source["slots"] != a["slots"]
                    or source["uses_reference"] != ("reference" in (a["kind"], b["kind"]))):
                raise ValueError("插值笔画的来源与父候选不符")
