from dataclasses import replace
from types import SimpleNamespace

import pytest
from PySide6 import QtCore, QtWidgets

from inkstruct.assets.resolver import AssetResolver
from inkstruct.document.editing import SourceSession
from inkstruct.document.flow_template import FlowTemplate, NamedField, PageLayout, PaperGrid
from inkstruct.document.markdown import parse_markdown
from inkstruct.layout.blocks import layout_markdown
from inkstruct.document.package import load_package, package_bytes
from inkstruct.document.schema import PageProfile, StyleProfile
from inkstruct.document.styles import FlowStyle
from inkstruct.editor.document_settings import validate_body_margins
from inkstruct.global_defaults import GlobalDefaultsStore, LayoutDefaults
from inkstruct.settings_dialog import BodyPage
from test_flow_templates import frame, render, template


@pytest.mark.parametrize("mode", ["markdown", "plain-text"])
def test_mixed_frame_geometry_matches_hand_adjusted_free_frame(mode):
    free = frame(w=39, h=18)
    lined = replace(frame("lined", y=40, h=30, order=2), paper_grid=PaperGrid(7, 25, 3))
    cells = replace(frame("grid", y=80, h=30, order=3), paper_grid=PaperGrid(5, 25, 3, 8))
    layout = PageLayout("p1", "混合页", (free, lined, cells))
    paper = template(layouts=(layout,))
    style = FlowStyle(template=paper, content_mode=mode, body_margin_top_mm=2, body_margin_right_mm=5,
                      body_margin_bottom_mm=-3, body_margin_left_mm=-2)
    adjusted = replace(free, region=replace(free.region, x_mm=3, y_mm=7, width_mm=36, height_mm=19))
    expected = replace(paper, layouts=(replace(layout, frames=(adjusted, lined, cells)),))
    session = SourceSession("123 " * 380)
    document = parse_markdown(session, dialect=mode, field_blocks=mode == "markdown")
    result = layout_markdown(document, AssetResolver(builtin_numbers=True), flow=style)
    reference = layout_markdown(document, AssetResolver(builtin_numbers=True),
                                flow=FlowStyle(template=expected, content_mode=mode))
    assert len(result.pages) > 1 and result.exportable
    assert result.pages == reference.pages


def test_ordinary_page_free_margins_and_package_reopen(tmp_path):
    paper = FlowTemplate(width_mm=90, height_mm=120, margins_mm=(12, 12, 12, 12))
    profile = FlowStyle(template=paper, body_margin_top_mm=-2, body_margin_right_mm=9,
                        body_margin_bottom_mm=4, body_margin_left_mm=3)
    session = SourceSession("123 " * 240)
    resolver = AssetResolver(builtin_numbers=True)
    preview = render(session, paper, flow=profile, resolver=resolver)
    assert preview.pages == render(session, replace(paper, margins_mm=(10, 21, 16, 15))).pages
    path = tmp_path / "边距.inkdoc"
    path.write_bytes(package_bytes(session, resolver, paper.page, StyleProfile(), flow=profile))
    loaded = load_package(path)
    assert loaded.flow.body_margins == (-2, 9, 4, 3)
    assert render(loaded.session, loaded.flow.template, resolver=loaded.resolver, flow=loaded.flow) == preview


def test_fixed_fields_ignore_body_margins():
    paper = template(layouts=(PageLayout("p1", "页", (frame(), frame("field", y=45, field="a"))),),
                     fields=(NamedField("a", "姓名"),))
    session = SourceSession(":::field a\n123\n:::\n\n456")
    before = render(session, paper)
    after = render(session, paper, flow=FlowStyle(template=paper, body_margin_left_mm=-3,
                                                 body_margin_top_mm=4))
    def field_points(snap):
        return [op.points for p in snap.pages for op in p.paint_ops if op.execution_domain.startswith("template-field")]
    assert field_points(after) == field_points(before) and field_points(after)
    assert after.pages != before.pages


def test_validation_of_unusable_free_bounds():
    f = FlowStyle(body_margin_left_mm=-6)
    with pytest.raises(ValueError, match="超出纸张"):
        validate_body_margins(f, PageProfile(), StyleProfile(), template())
    with pytest.raises(ValueError, match="空间不足"):
        validate_body_margins(replace(f, body_margin_left_mm=50), PageProfile(), StyleProfile(), template())
    validate_body_margins(replace(f, body_margin_left_mm=-5), PageProfile(), StyleProfile(), template())


def test_qt_free_only_and_new_document_defaults(tmp_path, monkeypatch):
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    owner = SimpleNamespace(style=StyleProfile(), mode="plain-text", flow=FlowStyle())
    page = BodyPage(owner)
    page.show()
    app.processEvents()
    try:
        controls = page.body_margin_form.controls
        for side, value in (("left", -2), ("right", 3), ("top", 1), ("bottom", -4)):
            controls[f"body_margin_{side}_mm"].setValue(value)
        for columns in (0, 8):
            ruled = replace(frame(), paper_grid=PaperGrid(3, 15, 3, columns))
            page.update_paper(template(layouts=(PageLayout("p1", "页", (ruled,)),)))
            assert not page.body_margin_form.isVisible()
        page.update_paper(FlowTemplate())
        assert page.body_margin_form.isVisible()
        _, values = page.configuration()
        flow = replace(owner.flow, **values)
        assert flow.body_margins == (1, 3, -4, -2)
        monkeypatch.setattr(GlobalDefaultsStore, "make_settings", staticmethod(
            lambda: QtCore.QSettings(str(tmp_path / "defaults.ini"), QtCore.QSettings.IniFormat)))
        GlobalDefaultsStore().save(LayoutDefaults(flow=flow))
        defaults, message = GlobalDefaultsStore().for_new_document()
        assert not message and defaults.flow.body_margins == flow.body_margins
    finally:
        page.close()
