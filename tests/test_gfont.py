"""Synthetic interoperability fixtures; no user fonts are included."""
from io import BytesIO
from pathlib import Path
from struct import pack
from zipfile import ZipFile

import pytest

from inkstruct.assets.resolver import AssetResolver
from inkstruct.document.editing import SourceSession
from inkstruct.document.markdown import parse_markdown
from inkstruct.fonts import exchange_codec as codec
from inkstruct.fonts.core import FontPackage
from inkstruct.fonts.gfont import import_gfonts
from inkstruct.layout.blocks import layout_markdown
from inkstruct.plotter.adapters import plan_from_snapshot
from inkstruct.plotter.svg import page_svg


def glyph(char, points, ops):
    return (pack(">HI", ord(char), 2 * len(points))
            + b"".join(pack(">ff", x, y) for x, y in points)
            + pack(">I", len(ops)) + bytes(ops))


SAMPLES = {
    "一": glyph("一", [(-200, -180), (200, -180)], [0, 1]),
    "。": glyph("。", [(10, -5), (13, -7), (10, -5)], [0, 1, 1]),
    "g": glyph("g", [(-40, -160), (30, 45), (30, 45), (-15, 60)], [0, 1, 0, 1]),
}


def source(path, version=3, changes=None):
    glyphs = SAMPLES | (changes or {})
    if version == 3:
        prefix = pack(">I", 3) + b"\0\3syn" + pack(">I", 4) + bytes(6) + pack(">IIH", 650, len(glyphs), 0)
    else:
        # Independent v5 encoding of the same header (size 650, count 3).
        header = bytes.fromhex("22085162f990f3f6a0abeaa2aba5c4873cf71beaa5921455542010843fb173113a5cf3cb60336880")
        prefix = pack(">II", 5, len(header)) + header
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        for char, raw in glyphs.items():
            archive.writestr(str(ord(char)), raw)
    path.write_bytes(prefix + pack(">I", 1) + glyphs["一"] + data.getvalue())
    return path


def load(paths, root, merge=False):
    return import_gfonts(paths, root, lambda *_: None, merge=merge)


@pytest.mark.parametrize("version", [3, 5])
def test_scale_baseline_and_svg(tmp_path, version):
    path = source(tmp_path / "sample.gfont", version)
    result = load([path], tmp_path / "library")
    assert result["verification"]["candidates"] == 3
    package = FontPackage(result["path"])
    glyphs = {g.character: g for g in package.glyphs()}
    assert glyphs["一"].strokes[0][0] == pytest.approx((.5 - 200/470, -180/470))
    assert glyphs["。"].strokes[0][1] == pytest.approx((.5 + 13/470, -7/470))
    assert glyphs["g"].strokes[1][-1] == pytest.approx((.5 - 15/470, 60/470))
    with ZipFile(result["path"]) as archive:
        assert not set(archive.namelist()).intersection((codec.EXTENSIONS["pressure"], codec.EXTENSIONS["timing"]))
    layout = layout_markdown(parse_markdown(SourceSession("一。g")), AssetResolver(embedded=glyphs.values()))
    assert layout.plotter_exportable
    svg = page_svg(plan_from_snapshot(layout).pages[0])
    assert svg.count("<path ") == 4
    assert load([path], tmp_path / "library")["path"] == result["path"]


def test_union_order_boundaries_and_distinct_coordinates(tmp_path):
    a = source(tmp_path / "A.gfont")
    b = source(tmp_path / "B.gfont", changes={
        "一": glyph("一", [(200, -180), (-200, -180)], [0, 1]),
        "g": glyph("g", [(-40, -160), (30, 45), (30, 45), (-15, 60)], [0, 1, 1, 1]),
        "。": glyph("。", [(10, -5), (13.0001, -7), (10, -5)], [0, 1, 1]),
        "A": glyph("A", [(0, 0), (100, -200)], [0, 1]),
    })
    separate = load([a, b], tmp_path / "separate")
    assert len(separate["import_entries"]) == 2
    merged = load([a, a, b], tmp_path / "merged", True)
    font = FontPackage(merged["path"])
    assert {ch: len(ids) for ch, ids in font.pools.items()} == {"一": 2, "。": 2, "g": 2, "A": 1}


def test_corrupt_batch_preserves_library(tmp_path):
    a = source(tmp_path / "A.gfont")
    root = tmp_path / "library"
    existing = Path(load([a], root)["path"])
    original = existing.read_bytes()
    b = source(tmp_path / "B.gfont")
    c = source(tmp_path / "bad.gfont", changes={"g": SAMPLES["g"][:-1]})
    for merge in (False, True):
        with pytest.raises(ValueError, match="bad.gfont"):
            load([b, c], root, merge)
        assert list(root.glob("*.inkfont")) == [existing]
        assert existing.read_bytes() == original


def test_batch_publish_error_rolls_back_only_new_fonts(tmp_path, monkeypatch):
    from inkstruct.fonts import library

    paths = [source(tmp_path / f"{name}.gfont") for name in ("A", "B", "C")]
    root = tmp_path / "library"
    original = Path(load(paths[:1], root)["path"])
    before = original.read_bytes()
    publish = library.publish_exchange

    def fail_last(staged, target, content_hash):
        if target.parent == root and target != original and len(list(root.glob("*.inkfont"))) == 2:
            raise PermissionError("synthetic write failure")
        return publish(staged, target, content_hash)

    monkeypatch.setattr(library, "publish_exchange", fail_last)
    with pytest.raises(PermissionError, match="synthetic"):
        load(paths, root)
    assert list(root.glob("*.inkfont")) == [original]
    assert original.read_bytes() == before

@pytest.mark.parametrize("version", [3, 5])
def test_gfont_sample_library_to_author_font(tmp_path, version):
    from inkstruct.capture_management import CaptureCatalog
    from inkstruct.sample_library import open_source, SampleLibrary, inventory
    from inkstruct.samples import scan_samples
    from inkstruct.structures import build_database
    from inkstruct.generation_workflow import GenerationWorkflow
    from inkstruct.fonts.importer import build_font

    path = source(tmp_path / "我的样本.gfont", version)
    original = path.read_bytes()
    bundle = open_source(path)
    library = SampleLibrary(CaptureCatalog(tmp_path / "catalog"))
    review = library.review(bundle, "")
    assert review.create_writer and len(review.new) == 3
    assert library.import_confirmed(bundle, "", review) == 3
    writer = review.writer
    moved = path.rename(tmp_path / "renamed.gfont")
    assert len(library.review(open_source(moved), writer).duplicates) == 3
    assert moved.read_bytes() == original
    rows, errors = inventory(library.catalog, writer)
    assert not errors and sorted(r.kind for r in rows) == ["han", "symbol", "symbol"]
    folder = library.catalog.task_root("han") / "samples" / writer
    samples, errors, _ = scan_samples(folder, writer)
    assert not errors and len(samples) == 1 and not samples[0].pressure_available
    db = tmp_path / "structures.db"
    import json
    graphics, dictionary = tmp_path / "graphics", tmp_path / "dictionary"
    graphics.write_text(json.dumps(dict(character="一", strokes=[""], medians=[[[100,500],[850,500]]])), encoding="utf8")
    dictionary.write_text(json.dumps(dict(character="一", decomposition="一", radical="一", matches=[[]])), encoding="utf8")
    build_database(graphics, dictionary, db, source_version="fixture")
    flow = GenerationWorkflow(tmp_path / "gen", db)
    result = flow.generate(writer, folder, "v636", "一", candidate_limit=1, preparation=lambda *_: None)
    font = tmp_path / "result.inkfont"
    assert result["completed_count"] == 1 and set(result["categories"]) == {"R"}
    build_font(font, writer=writer, run=Path(result["output"]), name="原录")
    package = FontPackage(font)
    assert {rec["generation_category"] for rec in package.provenance.values()} == {"R"}
    glyph, = package.glyphs()
    assert glyph.strokes[0][0][0] < glyph.strokes[0][-1][0]
    from inkstruct.fonts.importer import generated_records
    [(candidate, _, _, _)] = list(generated_records(Path(result["output"]), writer, character="一"))
    for stroke in candidate["strokes"]:
        assert stroke["dynamic_origin"]["time"] == stroke["dynamic_origin"]["pressure"] == "absent"
        assert all("t_ms" not in point and "pressure" not in point for point in stroke["points"])
