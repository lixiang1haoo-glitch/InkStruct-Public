"""Verify that author-only stroke synthesis survives archiving and font conversion."""

import json
import lzma
from pathlib import Path

import pytest

from inkstruct.fonts.importer import generated_records, make_generated
from inkstruct.generation_workflow import GenerationWorkflow
from inkstruct.structures import build_database


@pytest.mark.parametrize("method", ["v636", "v636-strict", "v637", "v637-strict", "v638", "v638-strict"])
def test_zero_reference_single_strokes_survive_batch_roundtrip(tmp_path, method):
    graphics, dictionary = [], []
    for char, heights in [("二", [720, 300]), ("三", [720, 510, 300])]:
        medians = [[[220, y], [800, y]] for y in heights]
        graphics.append(dict(character=char, medians=medians, strokes=[""] * len(heights)))
        dictionary.append(
            dict(character=char, decomposition=char, radical="一", matches=[[] for _ in heights])
        )
    tables = []
    for name, rows in [("graphics", graphics), ("dictionary", dictionary)]:
        table = tmp_path / name
        table.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf8")
        tables.append(table)
    db = tmp_path / "struct.sqlite3"
    build_database(*tables, db, source_version="fixture")
    if method.startswith(("v637", "v638")):
        packed=Path(__file__).resolve().parents[1]/"packaging/generation-v2.sqlite3.xz"
        (tmp_path/"generation-v2.sqlite3").write_bytes(lzma.decompress(packed.read_bytes()))
    if method.startswith("v638"):
        (tmp_path/"generation-v2-638.sqlite3").write_bytes(lzma.decompress(packed.with_name("generation-v2-638.sqlite3.xz").read_bytes()))
    source = tmp_path / "samples"
    source.mkdir()
    strokes = [
        dict(points=[dict(x=20, y=y + 1, t_ms=t), dict(x=80, y=y, t_ms=t + 10)])
        for y, t in [(20, 0), (70, 20)]
    ]
    raw = dict(
        schema_version="handwriting_single_v1",
        character="二",
        writer_id="alice",
        sample_id="two",
        capture=dict(canvas_width=100, canvas_height=100),
        strokes=strokes,
    )
    (source / "two.json").write_text(json.dumps(raw), encoding="utf8")
    flow = GenerationWorkflow(tmp_path / "work", db)
    result = flow.generate(
        "alice",
        str(source),
        method,
        "二三",
        workers=1,
        candidate_limit=1,
        preparation=lambda *_: None,
    )
    assert result["failed_count"] == 0
    root = Path(result["output"])
    protocol = json.loads((root / "protocol.json").read_bytes())
    assert protocol["categories"] == {"二": ["R"], "三": ["A"]}
    [(glyph, row, payload, batch)] = list(generated_records(root, "alice", character="三"))
    assert all(
        s["kind"] == "author_single_stroke" and s["character"] == "二" for s in glyph["sources"]
    )
    summary = make_generated(glyph, row, payload, batch)[2]
    assert summary["author_strokes"] == [1, 2, 3] and not summary["reference_strokes"]
    expected = {"v636":"6.3.6", "v637":"6.3.7", "v638":"6.3.8"}[method.split("-")[0]]
    assert summary["generation_version"] == expected
    assert protocol["method"] == expected
