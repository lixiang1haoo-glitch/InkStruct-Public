from dataclasses import asdict, replace
import json
from uuid import uuid4

import pytest

from inkstruct.document.schema import digest
from inkstruct.drawing.document import Drawing
from inkstruct.drawing.paper import DrawingPapers, PRESETS
from inkstruct.editor.machine_alignment import page_context
from inkstruct.plotter.profiles import DeviceProfile, PlotterProfiles


def test_reuse_and_isolation_across_projects(tmp_path):
    papers = DrawingPapers(tmp_path)
    profiles = PlotterProfiles(tmp_path)
    device = DeviceProfile.create("A", "COM1")
    other = DeviceProfile.create("B", "COM2")
    custom = papers.custom("左挡边", 210, 297)
    other_stock = papers.custom("右挡边", 210, 297)
    for stock in (PRESETS[0], PRESETS[1], custom):
        first = Drawing(uuid4().hex, width=stock.width, height=stock.height, paper=stock)
        second = replace(first, id=uuid4().hex, pen=1.2)
        path = tmp_path / (stock.id + ".inkdraw")
        first.save(path)
        reopened = Drawing.load(path)
        assert first == reopened
        assert "mark" not in json.loads(path.read_bytes())["paper"]
        for doc in (first, second, reopened):
            assert page_context(doc.paper, doc.scene_snapshot())[0] == stock.sheet_key
        assert profiles.sheet(device, stock.sheet_key) is None
        profiles.save_sheet(device, stock.sheet_key, (12, 18), None, 1)
        assert profiles.sheet(device, second.paper.sheet_key)["mark"] == [12, 18]
        assert profiles.sheet(other, stock.sheet_key) is None
        assert profiles.sheet(device, other_stock.sheet_key) is None
    assert custom == DrawingPapers(tmp_path).custom("左挡边", 210, 297)
    assert custom != other_stock and custom != PRESETS[0]
    with pytest.raises(ValueError, match="尺寸"):
        replace(first, width=198)


def test_legacy_measured_drawing_keeps_its_original_key(tmp_path):
    doc = Drawing(uuid4().hex, width=210., height=297)
    path = tmp_path / "已实测的图纸.inkdraw"
    doc.save(path)
    before = path.read_bytes()
    store = PlotterProfiles(tmp_path)
    device = DeviceProfile.create("A", "COM1")
    key = digest([doc.id, "", asdict(doc.scene_snapshot().page_profile), None])
    store.save_sheet(device, key, (13, 7), None, 1)
    papers = DrawingPapers(tmp_path)
    migrated = papers.for_existing(Drawing.load(path), path, store)
    assert migrated.name == path.stem and migrated.sheet_key == key
    assert migrated in DrawingPapers(tmp_path).entries()
    assert store.sheet(device, migrated.sheet_key)["mark"] == [13, 7]
    unrelated = replace(doc, id=uuid4().hex)
    assert papers.for_existing(unrelated, path, store) == PRESETS[0]
    assert store.sheet(device, PRESETS[0].sheet_key) is None
    assert path.read_bytes() == before
