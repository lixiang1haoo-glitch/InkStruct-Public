"""Pressure and timing coverage reflect executable samples in both package formats."""

import json
from types import SimpleNamespace

import pytest

from inkstruct.fonts.character_inventory import character_inventory, character_samples, describe_sample
from inkstruct.fonts.importer import build_font
from inkstruct.fonts.library import fingerprint, import_font
from test_symbol_provider import specimen


@pytest.mark.parametrize("exchange", [False, True])
def test_coverage_matches_sample_and_style(tmp_path, exchange):
    symbols = tmp_path / "symbols"
    symbols.mkdir()
    for index, char in enumerate(("A", "A", "B")):
        sample = specimen(char, f"sample-{index}")
        sample["variant"] = {"letter_style": "upright" if index == 0 else "italic"}
        if index:
            sample["capture"]["pressure_available"] = False
        (symbols / f"{index}.json").write_text(json.dumps(sample), encoding="utf-8")

    package = tmp_path / "fixture.inkfont"
    build_font(package, writer="fixture", name="Fixture", symbols=symbols)
    if exchange:
        package = type(package)(import_font(package, tmp_path / "library", include_dynamics=True)["path"])
    stamp = fingerprint(package)
    initial = []
    inventory = character_inventory(package, stamp, lambda: False, initial.append)
    assert set(inventory.characters) == {"A", "B"}
    assert initial[0].characters["A"]["全部"].ink
    assert not initial[0].characters["A"]["全部"].pressure
    assert inventory.samples == 3
    assert inventory.character_coverage == {"pressure": 1, "time": 2}
    assert inventory.sample_coverage == {"pressure": 1, "time": 3}
    assert inventory.characters["A"]["英文正体"].pressure
    assert not inventory.characters["A"]["英文斜体"].pressure
    upright, = character_samples(inventory.font, stamp, "A", "英文正体")
    italic, = character_samples(inventory.font, stamp, "A", "英文斜体")
    assert upright["channels"]["pressure"].origins == {"原始采集": 1}
    assert italic["channels"]["pressure"].points == 0
    assert italic["channels"]["time"].value_range == (0, 50)
    assert fingerprint(package) == stamp


def test_partial_samples_report_origins_per_stroke():
    strokes = [
        {"dynamic_origin": {"pressure": "measured", "time": "inherited_retimed"},
         "points": [{"pressure": 0, "t_ms": 0}, {"t_ms": 4}]},
        {"dynamic_origin": {"pressure": "inherited", "time": "synthesized"},
         "points": [{"pressure": .5, "t_ms": 6}, {}]},
        {"dynamic_origin": {"pressure": "unknown", "time": "absent"},
         "points": [{"pressure": 1}, {}]},
        {"dynamic_origin": {"pressure": "absent", "time": "absent"}, "points": [{}]},
    ]
    glyph = SimpleNamespace(strokes=(((0., 0.),),), font_core={
        "trajectory": {"strokes": strokes},
        "record": {"character": "A", "letter_style": "upright"},
        "summary": {"source_kind": "recorded"},
    })
    sample = describe_sample(glyph)
    assert (sample["strokes"], sample["points"]) == (4, 7)
    pressure, timing = (sample["channels"][key] for key in ("pressure", "time"))
    assert (pressure.strokes, pressure.points) == (3, 3)
    assert pressure.origins == {"原始采集": 1, "继承": 1, "来源未知": 1}
    assert (timing.strokes, timing.points) == (2, 3)
    assert timing.origins == {"时间重排": 1, "合成": 1}
