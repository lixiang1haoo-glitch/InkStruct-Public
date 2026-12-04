from types import SimpleNamespace

import pytest

from inkstruct.fonts.publication_rules import PublicationRules
from inkstruct.generation_workflow import METHODS
from inkstruct.v634.recommend import catalog, package_evidence, recommend
from inkstruct.v634.workflow import adapt


def glyph(kind):
    return dict(
        character="明",
        category=kind,
        strokes=[
            dict(
                order=i,
                stroke_ref=f"stroke-{i}",
                points=[dict(x=0.3, y=0.2), dict(x=0.4, y=0.6)],
                dynamic_origin=dict(pressure="absent", time="absent", pen_state="absent"),
            )
            for i in (1, 2)
        ],
        sources=[
            dict(
                order=i,
                kind="reference"
                if kind == "S" or kind == "M" and i == 2
                else "author_complete_component",
                path="root",
                character="明" if kind == "R" else "月",
                slots=[i - 1],
                component=None,
            )
            for i in (1, 2)
        ],
    )


@pytest.mark.parametrize("kind", "RPMS")
def test_writing_category_survives_adaptation(kind):
    _, _, summary = adapt(glyph(kind))
    assert summary["generation_category"] == kind
    assert (kind in PublicationRules().generation_categories) == (kind in "RP")


def test_reject_mislabeled_reference():
    false = glyph("S")
    false["category"] = "P"
    with pytest.raises(ValueError):
        adapt(false)


def test_supplement_prefers_direct_and_companion_coverage():
    assert set(METHODS) == {"v636", "v636-strict", "v634"}
    assert len(catalog()) == 6866
    font = SimpleNamespace(
        records=[dict(character="的", candidate_id="one")],
        provenance={"one": {"generation_category": "R", "component_keys": []}},
    )
    order = recommend(font, 10, recorded={"了", "我"})
    assert len(order) == len(set(order)) == 10 and set(order).isdisjoint("的了我")
    assert recommend(font, 3, recorded={"了", "我"}) == order[:3]
    font.provenance["one"] = {"source_kind": "generated", "author_source_status": "complete"}
    assert package_evidence(font)[0]["的"] == "U"
