"""Handwriting follows the physical rows in the current body frame."""
from dataclasses import replace
from types import SimpleNamespace

import pytest
from PySide6 import QtWidgets

from test_document_layout import provider
from test_template_paper_grid import find
from inkstruct.assets.resolver import AssetResolver
from inkstruct.document.flow_template import FlowTemplate, PageLayout, PaperGrid, TextFrame
from inkstruct.document.markdown import parse_markdown
from inkstruct.document.schema import StyleProfile
from inkstruct.document.styles import FlowStyle
from inkstruct.document.template import Region
from inkstruct.layout.blocks import layout_markdown
from inkstruct.settings_dialog import BodyPage


def paper(grid, *, two_frames=False):
    frame = TextFrame("first", "正文一", Region("body", 12.544, 45.255, 163.637, 201.24), paper_grid=grid)
    frames = (frame,)
    if two_frames:
        frames += (replace(frame, frame_id="second", label="正文二", order=2,
                           region=replace(frame.region, y_mm=255)),)
    return FlowTemplate(kind="custom", width_mm=210, height_mm=480 if two_frames else 297,
                        layouts=(PageLayout("paper", "信纸", frames),), loop_pages=("paper",))


def write(source, template, *, line_height=5.5, mode="markdown", **settings):
    return layout_markdown(parse_markdown(source, dialect=mode),
                           AssetResolver(generated=provider("甲乙")),
                           style=StyleProfile(em_mm=5, line_height_mm=line_height),
                           flow=FlowStyle(template=template, content_mode=mode, **settings))


@pytest.mark.parametrize("line_height", (5.5, 10))
@pytest.mark.parametrize("two_frames", (False, True))
def test_last_of_22_printed_lines_used_before_continuation(line_height, two_frames):
    result = write("  \n".join(["甲"] * 23), paper(PaperGrid(9, 198, 22), two_frames=two_frames),
                   line_height=line_height, paragraph_gap_mm=30)
    chars = [f for f in result.fragments if f.text == "甲"]
    assert result.exportable and len(chars) == 23
    assert [f.baseline_mm for f in chars[:22]] == pytest.approx([45.255 + 9*n for n in range(1, 23)])
    assert chars[-1].page_index == (0 if two_frames else 1)
    assert chars[-1].baseline_mm == pytest.approx(264 if two_frames else 54.255)


@pytest.mark.parametrize("alignment, x", (("left", 2), ("right", 19), ("center", 10)))
def test_grid_first_indent_and_alignment_stay_on_whole_cells(alignment, x):
    sheet = paper(PaperGrid(5, 195, 20, 20))
    result = write("甲", sheet, grid_first_indent=2, grid_align=alignment, first_line_indent_mm=60)
    assert result.exportable
    cell = 163.637 / 20
    assert find(result, "甲").x_mm == pytest.approx(12.544 + x*cell)
    plain = write("  甲", sheet, mode="plain-text", grid_first_indent=3, grid_align="right")
    assert find(plain, "甲").x_mm == pytest.approx(12.544 + 2*cell)


def test_settings_follow_each_used_template_type_and_keep_free_values():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    lined = paper(PaperGrid(9, 198, 22))
    cells = paper(PaperGrid(5, 195, 20, 20))
    free = paper(None)
    unused = replace(free.layouts[0], layout_id="unused")
    unused_free = replace(lined, layouts=(*lined.layouts, unused))
    mixed = replace(unused_free, start_pages=("unused",))
    owner = SimpleNamespace(mode="markdown", style=StyleProfile(line_height_mm=10),
                            flow=FlowStyle(template=unused_free, paragraph_gap_mm=13))
    page = BodyPage(owner)
    page.show()
    app.processEvents()
    height = page.style.controls["line_height_mm"]
    gap = page.flow.controls["paragraph_gap_mm"]
    try:
        assert not height.isVisible() and not gap.isVisible()
        assert "22 行 · 行距 9 mm" in page.paper_info.text()
        assert page.paragraph_align.isVisible() and not page.grid_align.isVisible()
        page.update_paper(mixed)
        assert height.isVisible() and gap.isVisible()
        assert "自由正文" in page.style.layout().labelForField(height).text()
        page.update_paper(cells)
        assert page.grid_align.isVisible() and not height.isVisible()
        assert not page.paragraph_align.isVisible() and not page.han_spacing_strength.isVisible()
        page.cell_indents["grid_first_indent"].setValue(2)
        page.update_paper(free)
        style, options = page.configuration()
        assert height.isVisible() and not page.grid_align.isVisible()
        assert (style.line_height_mm, options["paragraph_gap_mm"], options["grid_first_indent"]) == (10,13,2)
    finally:
        page.close()


def test_mixed_document_flows_from_free_into_lined_then_cells():
    sheet = paper(PaperGrid(9, 198, 22))
    base = sheet.layouts[0].frames[0]
    free = replace(base, region=Region("body", 10, 5, 80, 10), paper_grid=None)
    lined = replace(base, frame_id="lined", order=2, region=Region("body", 10, 20, 80, 29),
                    paper_grid=PaperGrid(8, 26, 3))
    cells = replace(base, frame_id="cells", order=3, region=Region("body", 10, 60, 80, 30),
                    paper_grid=PaperGrid(5, 25, 3, 8))
    sheet = replace(sheet, layouts=(replace(sheet.layouts[0], frames=(free, lined, cells)),))
    result = write("  \n".join(["甲"] * 6), sheet, line_height=10, paragraph_gap_mm=13)
    chars = [f for f in result.fragments if f.text == "甲"]
    assert result.exportable and len(result.pages) == 1
    assert [f.baseline_mm for f in chars[1:4]] == pytest.approx([28,37,46])
    assert all(f.x_mm == 10 for f in chars[4:])
    assert chars[5].baseline_mm - chars[4].baseline_mm == pytest.approx(10)

@pytest.mark.parametrize("grid", (None, PaperGrid(5, 25, 3, 9)))
def test_free_and_cell_frames_can_leave_just_one_line_on_next_page(grid):
    sheet = paper(grid)
    base = sheet.layouts[0]
    frame = replace(base.frames[0], region=Region("body", 5, 5, 90, 30))
    sheet = replace(sheet, layouts=(replace(base, frames=(frame,)),))
    result = write("  \n".join(["甲"]*4), sheet, line_height=10)
    assert result.exportable
    assert [len([f for f in page.fragments if f.text == "甲"]) for page in result.pages] == [3,1]
