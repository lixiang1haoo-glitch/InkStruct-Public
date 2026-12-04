"""Paper-first custom template creation, fixed page limits, and draft preservation."""

from dataclasses import replace
from types import SimpleNamespace

import pytest
from PIL import Image
from PySide6 import QtWidgets

from inkstruct.document.flow_template import FlowTemplate, PageLayout, PaperGrid
from inkstruct.document.template_authoring import parse_template, template_json
from inkstruct.document.template_geometry import resize_paper
from inkstruct.editor.template_creation import PaperWizard, fill_layout, load_pages
from inkstruct.editor.template_marks import PendingMark, save_marks
from inkstruct.editor.machine_alignment import page_context
from inkstruct.plotter.adapters import plan_from_snapshot
from test_flow_templates import frame, render


def test_fixed_pages_partial_document():
    cover = PageLayout("front", "封面")
    body = PageLayout("a", "答题纸", (frame(w=35, h=15),))
    template = FlowTemplate(
        kind="custom", layouts=(cover, body), start_pages=("front", "a", "a", "a")
    )
    short = render("123", template)
    assert len(short.pages) == 4
    assert not short.pages[0].fragments
    source = "1 2 3 4 5 6 7 8 9 " * 55
    snapshot = render(source, template)
    assert len(snapshot.pages) == 4
    issue = next(d for d in snapshot.diagnostics if d.code == "template-body-no-progress")
    assert "正文超出第 4 页" in issue.message
    placed = [f.span for f in snapshot.fragments if f.text.strip()]
    assert max(s.end for s in placed) <= issue.span.start < len(source)
    with pytest.raises(ValueError):
        plan_from_snapshot(snapshot)
    assert parse_template(template_json(template)).start_pages == template.start_pages
    with pytest.raises(IndexError):
        template.layout(4)


def test_resize_selected_and_unused_layouts():
    grid = replace(frame(), paper_grid=PaperGrid(3, 18, 4, 5))
    layout = PageLayout("a", "a", (grid,))
    other = replace(layout, layout_id="b")
    t = FlowTemplate(kind="custom", layouts=(layout, other), loop_pages=("a",))
    scaled = resize_paper(t, 105, 148.5)
    assert scaled.layouts[1].frames[0].paper_grid == PaperGrid(1.5, 9, 4, 5)
    assert resize_paper(scaled, 210, 297) == t


def test_blank_and_image_entry(tmp_path):
    from threading import Event

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    wizard = PaperWizard()
    wizard.show()
    wizard.blank_button.click()
    assert wizard.rows()[0][1] == 1
    start, loop = wizard.groups
    wizard.transfer(loop, 0, start, 0)
    assert wizard.sequence.text().endswith("结束")
    page = wizard.selected()
    frames, fields = fill_layout(page, 210, 297)
    assert len(frames) == 1 and not fields
    image = tmp_path / "reference.png"
    Image.new("RGB", (200, 300), "white").save(image)
    pages = load_pages([image], Event())
    wizard.add_pages(pages)
    assert wizard.rows() == [(page.layout_id, 0)]
    wizard.transfer(wizard.bank, 1, start, 0)
    assert wizard.rows()[0][0] == pages[0].layout_id
    wizard.transfer(start, 0, wizard.bank, 0)
    assert wizard.bank.count() == 2
    assert [tuple(row) for row in wizard.rows()] == [(page.layout_id, 0)]
    wizard.reject()
    assert wizard.result_template is None


def test_pending_mark_bound_to_final_family_and_local_device():
    from inkstruct.document.template_revision import version_template
    from unittest.mock import Mock

    profile = SimpleNamespace(id="device", datum=None, stop_generation=1)
    store = Mock()
    store.devices.return_value = [profile]
    store.sheet.return_value = None
    layout = PageLayout("fixed", "封面")
    t = FlowTemplate(kind="custom", layouts=(layout,), start_pages=("fixed",))
    key = page_context(t, layout=layout)[0]
    owner = SimpleNamespace(
        template=t,
        pending_marks={("device", "fixed"): PendingMark(key, profile, store, (14, 28), None)},
    )
    final = version_template(t)
    save_marks(owner, final)
    assert store.save_sheet.call_args.args[:4] == (
        profile,
        page_context(final, layout=layout)[0],
        (14, 28),
        None,
    )
    assert "14,28" not in template_json(final).replace(" ", "")
    store.save_sheet.reset_mock()
    owner.template = resize_paper(t, 105, 148.5)
    save_marks(owner, owner.template)
    store.save_sheet.assert_not_called()


def test_real_controls_measure_selected_mark_without_sending_motion(tmp_path):
    from types import SimpleNamespace
    from PySide6 import QtCore
    from inkstruct.editor.machine_alignment import AlignmentCanvas
    from inkstruct.editor.template_marks import choose_mark
    from inkstruct.plotter.profiles import DeviceProfile, PlotterProfiles
    from unittest.mock import Mock

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    class Panel(QtWidgets.QWidget):
        machine_state = QtCore.Signal()

    dialog = QtWidgets.QDialog()
    dialog.error = QtWidgets.QLabel()
    panel = Panel()
    profile = DeviceProfile.create("模拟设备", "COM-test")
    store = PlotterProfiles(tmp_path / "local")
    store.save(profile)
    # The panel's existing checked position read supplies a simulated stable report.
    datum = Mock()
    datum.to_body.return_value = (81.0, 95.0)
    panel.profile = SimpleNamespace(
        id=profile.id, name=profile.name, datum=datum, stop_generation=0
    )
    panel.connection_id = "connected"
    panel.busy = None
    panel.datum_located = panel.pen_raised = True
    panel.device = object()
    panel.store = store
    panel.jog = Mock()
    panel.motion_controls = lambda cb: QtWidgets.QWidget()
    panel.refresh_motion_controls = lambda *args: None
    panel._require_datum_reading = Mock(return_value=(21.0, 35.0))
    panel.frame = object()
    panel.capture_position = lambda callback, datum: callback(panel.device)
    dialog.editor_context = SimpleNamespace(machine_panel=panel)
    dialog.pending_marks = {}
    page = PageLayout("fixed", "封面")
    dialog.template = FlowTemplate(kind="custom", layouts=(page,), start_pages=("fixed",))
    dialog.current_layout = lambda: page

    def use_dialog():
        window = app.activeModalWidget()
        window.findChild(AlignmentCanvas).picked.emit(13.0, 23.0)
        buttons = {b.text(): b for b in window.findChildren(QtWidgets.QPushButton)}
        buttons["读取笔尖位置"].click()
        buttons["采用此原点"].click()

    QtCore.QTimer.singleShot(20, use_dialog)
    choose_mark(dialog)
    record = dialog.pending_marks[(profile.id, "fixed")]
    assert (record.point, record.virtual) == ((13.0, 23.0), (81.0, 95.0))
    panel.jog.assert_not_called()
    panel._require_datum_reading.assert_called_once_with(panel.device)
    assert not store.sheets(profile)


def test_detected_field_accepts_default_handwriting_line():
    from PIL import ImageDraw
    from inkstruct.document.form_recognition import recognize
    from inkstruct.document.schema import StyleProfile
    from inkstruct.document.template_authoring import pack_reference_image

    image = Image.new("RGB", (840, 1188), "white")
    painter = ImageDraw.Draw(image)
    words = []
    for x, label in ((230, "姓名"), (490, "得分")):
        painter.rectangle((x - 22, 190, x - 6, 202), fill="black")
        painter.line((x, 204, x + 110, 204), fill="black", width=2)
        words.append((label, x - 22, 190, 17, 13))
    frames, fields = recognize(pack_reference_image(image), 210, 297, lambda _: words)
    assert [f.label for f in fields] == ["姓名", "得分"]
    assert all(not f.required for f in fields)
    assert all(
        f.region.height_mm >= StyleProfile().line_height_mm for f in frames if f.role == "field"
    )
