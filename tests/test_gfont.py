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
