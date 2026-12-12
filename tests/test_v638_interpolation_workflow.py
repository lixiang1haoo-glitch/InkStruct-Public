import gzip
import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

from inkstruct.fonts import exchange_codec
from inkstruct.fonts.core import FontPackage
from inkstruct.fonts.importer import build_font
from inkstruct.fonts.library import fingerprint
from inkstruct.fonts.character_inventory import character_samples
from inkstruct.fonts.publication import review_selection
from inkstruct.fonts.publication_rules import PublicationRules
from inkstruct.generation_history import inspect_candidates
from inkstruct.v634 import workflow
from inkstruct.v638.interpolation_sources import validate_parents


def original(char, category, y):
    return {
        "version": "6.3.8", "category": category, "character": char,
        "strokes": [{
            "order": 1, "stroke_ref": "stroke-1",
            "points": [{"x": x, "y": y, "pressure": .4} for x in (.1, .8)],
            "dynamic_origin": {"pressure": "inherited", "time": "absent", "pen_state": "absent"},
        }],
        "sources": [{
            "order": 1, "kind": "author_complete_component",
            "character": char if category == "R" else "三", "slots": [0], "path": "root",
            "sample_id": "sample", "source_sha256": "f" * 64, "source_raw_order": 1,
            "component": None,
        }],
    }


def engine(candidates):
    return SimpleNamespace(generate=lambda char, limit, replay: candidates[:limit])


def test_originals_survive_rejections(monkeypatch):
    first, second = [original("一", "R", y) for y in (.3, .4)]
    assert workflow.compute(engine([]), "一", 4, True)[-1]
    for items, target, expected in (([first], 4, 1), ([first, second], 2, 2), ([first, first], 4, 1)):
        assert workflow.compute(engine(items), "一", target, True)[1] == ["R"] * expected
    invalid = deepcopy(first)
    invalid["strokes"][0]["points"] = []
    monkeypatch.setattr("inkstruct.v638.interpolation_sources.supplement", lambda *_: [invalid])
    data, kinds, _, error = workflow.compute(engine([first, second]), "一", 4, True)
    assert error is None and kinds == ["R", "R"]
    assert json.loads(gzip.decompress(data)) == [first, second]


def test_filtered_package_keeps_real_parents_and_synthesized_origin(tmp_path, monkeypatch):
    first, second = original("一", "R", .3), original("一", "P", .4)
    computed = workflow.compute(engine([first, second]), "一", 4, True)
    assert computed[1:] == (["R", "P", "I", "I"], [["R", "P"], ["R", "P"]], None)
    assert computed == workflow.compute(engine([first, second]), "一", 4, True)
    pool = json.loads(gzip.decompress(computed[0]))
    assert pool[:2] == [first, second]
    for glyph in pool[2:]:
        assert glyph["strokes"][0]["dynamic_origin"] == {"pressure": "absent", "time": "absent", "pen_state": "absent"}
        assert all(p.keys() == {"x", "y"} for p in glyph["strokes"][0]["points"])
    corrupted = deepcopy(pool)
    corrupted[-1]["interpolation"]["parents"][0]["category"] = "S"
    with pytest.raises(ValueError, match="父候选"):
        validate_parents(corrupted)
    run = tmp_path / "run"
    monkeypatch.setattr(workflow, "results", lambda *_: [("一", computed)])
    result = workflow.run(run, "writer", ["一"], None, {"method": "v638", "workflow_version": "6.3.8"},
                          None, lambda: False, {}, 4, True)
    assert result["interpolation"] == {
        "original_candidates": 2, "attempted_characters": 1, "supplemented_characters": 1,
        "filled_characters": 1, "expected_candidates": 4,
    }
    history = list(inspect_candidates(dict(path=run, writer="writer"), "一"))
    assert [item[1][0].kind for item in history] == ["整字回放", "部件复用", "插值生成", "插值生成"]
    for enabled, n in (({"R"}, 1), ({"P"}, 1), ({"R", "P"}, 4)):
        rules = PublicationRules(generation_categories=frozenset(enabled))
        review = review_selection("writer", run, None, "demo", {"han"}, rules=rules)
        assert review["coverage"]["han", "generated", "一"] == n
        path = tmp_path / ("".join(sorted(enabled)) + ".inkfont")
        build_font(path, writer="writer", name="demo", package_kind="user", run=run, rules=rules)
        font = FontPackage(path)
        assert len(font.records) == n
    common = tmp_path / "v1.inkfont"
    exchange_codec.convert(path, common, extensions=("provenance",))
    for path in (path, common):
        font = FontPackage(path)
        summaries = [font.provenance[r["candidate_id"]] for r in font.records]
        parent_ids = {r["candidate_id"] for r in font.records[:2]}
        for summary in summaries[2:]:
            assert summary["source_kind"] == "generated" and summary["generation_mode"] == "interpolation"
            assert {p["candidate_id"] for p in summary["interpolation"]["parents"]} == parent_ids
        samples = character_samples(font, fingerprint(path), "一", "全部")
        assert "插值生成" in samples[2]["origin"] and "样本" in samples[2]["origin"]
