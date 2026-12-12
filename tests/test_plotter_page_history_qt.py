"""Single-page job binding, physical return, reflow and session-only totals."""

from dataclasses import replace
from time import monotonic
from types import SimpleNamespace

import pytest
from PySide6 import QtCore, QtTest, QtWidgets

from inkstruct.document.schema import PageProfile
from inkstruct.editor.machine_alignment import AlignmentDialog
from inkstruct.editor.machine_panel import MachinePanel
from inkstruct.plotter.profiles import DeviceDatum, DeviceProfile, PageAlignment
from inkstruct.plotter.qt_connection import N1Worker
from inkstruct.scene.schema import LayoutSnapshot, Page, PaintOp
from test_plotter_machine import SimulatedGrbl


def document(count, *, blank=()):
    pages = tuple(Page(i, (), () if i in blank else (
        PaintOp(f"line-{i}", ((8., 7.), (11., 11.)), .25),
        PaintOp(f"dot-{i}", ((18., 20.),), .25),
    )) for i in range(count))
    return LayoutSnapshot("first", "key", "doc", 0, PageProfile(70., 60., 5.), pages, (), "resources", "test")


def wait_idle(panel):
    deadline = monotonic() + 12
    while panel.busy:
        assert monotonic() < deadline, (panel.busy, panel.report.text())
        QtTest.QTest.qWait(5)
    assert panel.device, panel.report.text()


def click(button):
    assert button.isVisible() and button.isEnabled(), button.text()
    QtTest.QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)


@pytest.fixture
def machine(tmp_path, monkeypatch):
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    serial = SimulatedGrbl()
    monkeypatch.setattr("inkstruct.editor.machine_panel.workspace_for", lambda _: tmp_path)
    panel = MachinePanel(None, worker_factory=lambda p: N1Worker(p, serial_factory=lambda _: serial),
                         ports=lambda: [SimpleNamespace(portName=lambda: "test")])
    panel.setAttribute(QtCore.Qt.WA_DontShowOnScreen)
    profile = DeviceProfile("test", "测试写字机", "test")
    datum = replace(DeviceDatum.create(profile, "停靠点"), boot_mode="zero")
    panel.save_profile(replace(serial.verified_profile(profile), datum=datum))
    calls = []
    submit = panel.worker.submit

    def track(kind, *args):
        if kind in ("dry", "write", "page-return"):
            calls.append((kind, None if kind == "page-return" else args[0].index))
        return submit(kind, *args)

    panel.worker.submit = track
    panel.confirm = lambda *_: True
    try:
        panel.resize(390, 960)
        panel.show()
        app.processEvents()
        panel.refresh_ports()
        panel.link_button.click()
        wait_idle(panel)
        panel.confirm_physical_dock()
        wait_idle(panel)
        yield panel, calls
    finally:
        panel.shutdown()
        panel.close()


def test_rotated_page_requires_new_trial_and_verified_return(machine):
    panel, calls = machine
    snapshot = document(2)
    panel.set_document(snapshot, 0, True)
    panel.page_list.setCurrentRow(1)
    assert panel.select_page_orientation(180)
    panel.page_list.setCurrentRow(0)
    panel.measure_sheet(panel.sheet_context()[0], PageAlignment((0., 0.)), panel.device)
    click(panel.write_button)
    assert panel.busy == "write"
    panel.follow_page(1)
    panel.page_list.setCurrentRow(1)
    panel.set_document(replace(snapshot, revision=1), 0, True)
    assert panel.job.index == panel.raw_page.index == panel.page_list.currentRow() == 0
    assert panel.snapshot is snapshot
    wait_idle(panel)
    first = panel.journal.path
    content = first.read_bytes()
    assert calls == [("write", 0), ("page-return", None)]
    assert panel.page_history.summary(panel).next_index == 1
    assert "待换纸" in panel.page_list.item(1).text()
    assert "180°" in panel.page_list.item(1).text()
    view = panel.studio_panel
    assert "换纸" in view.page_action.text()
    assert "180°" in view.description.text()
    click(view.page_action)
    assert panel.page_list.currentRow() == 1
    assert panel.page_orientation == 180
    assert not panel.job and "需重新对位" in panel.page_list.item(1).text()
    panel.measure_sheet(panel.sheet_context()[0], PageAlignment((0., 0.)), panel.device, orientation=180)
    assert panel.orientation_trial_needed() and not panel.run_job("write")
    assert panel.run_job("dry")
    wait_idle(panel)
    panel.select_page(1)
    assert calls[-1] == ("dry", 1) and not panel.orientation_trial_needed()
    click(panel.write_button)
    wait_idle(panel)
    assert calls == [("write", 0), ("page-return", None), ("dry", 1), ("write", 1), ("page-return", None)]
    assert first.read_bytes() == content and panel.completed_pages == {0, 1}
    summary = panel.page_history.summary(panel)
    assert summary.next_index is None and summary.current.orientation == 180
    assert summary.total_strokes == 4 and summary.distance_mm == pytest.approx(10)
    assert summary.elapsed_seconds > 0
    assert "汇总" in view.page_action.text(), view.title.text()
    click(view.page_action)
    assert "汇总" in view.title.text() and "完成作业" in view.page_action.text()
    click(view.inspect_page)
    assert panel.page_list.currentRow() == 1 and panel.page_history.summary(panel) == summary
    click(view.page_action)
    click(view.page_action)
    assert not panel.page_history.summary(panel).pages
    assert first.read_bytes() == content and panel.completed_pages == {0, 1}
    assert len(calls) == 5


@pytest.mark.parametrize("count, blank, selected", [
    (1, (), (0,)), (3, (), (0, 1, 2)), (3, (), (0, 2)), (3, (1,), (0, 2)),
])
def test_actual_completed_selection_rewrite_and_reflow(machine, count, blank, selected):
    panel, calls = machine
    snapshot = document(count, blank=blank)
    panel.set_document(snapshot, 0, True)
    panel.measure_sheet(panel.sheet_context()[0], PageAlignment((0., 0.)), panel.device)
    for number, index in enumerate(selected):
        panel.page_list.setCurrentRow(index)
        assert len(calls) == number * 2
        panel.start_writing()
        wait_idle(panel)
        assert calls[-2:] == [("write", index), ("page-return", None)]
        if blank and index == 0:
            assert panel.page_history.summary(panel).next_index == 2
    summary = panel.page_history.summary(panel)
    assert tuple(p.index for p in summary.pages) == selected and summary.next_index is None
    journals = {path: path.read_bytes() for path in panel.journal.path.parent.glob("*.json")}
    assert len(journals) == len(selected)
    prompts = []
    panel.confirm = lambda *args: prompts.append(args[0]) or False
    rewrite = panel.studio_panel.rewrite
    click(rewrite)
    assert prompts and "重写" in prompts[0] and len(calls) == 2 * len(selected)
    assert all(path.read_bytes() == data for path, data in journals.items())
    panel.confirm = lambda *_: True
    click(rewrite)
    wait_idle(panel)
    assert calls[-2:] == [("write", selected[-1]), ("page-return", None)]
    assert all(path.read_bytes() == data for path, data in journals.items() if path != panel.journal.path)
    rewritten = panel.page_history.summary(panel)
    assert rewritten.total_strokes == summary.total_strokes
    assert rewritten.distance_mm == pytest.approx(summary.distance_mm + 5.)
    assert rewritten.elapsed_seconds > summary.elapsed_seconds
    changed = replace(snapshot.pages[-1], paint_ops=(PaintOp("new", ((11., 14.),), .25),))
    panel.set_document(replace(snapshot, pages=(*snapshot.pages[:-1], changed), revision=1), count - 1, True)
    assert panel.completed_pages == set(selected[:-1])
    assert panel.page_history.summary(panel).current is None
    panel.set_document(replace(snapshot, document_id="another"), 0, True)
    assert not panel.page_history.summary(panel).pages and not panel.completed_pages


def test_return_not_submitted_never_shows_change_or_success(machine):
    panel, calls = machine
    panel.set_document(document(2), 0, True)
    panel.measure_sheet(panel.sheet_context()[0], PageAlignment((0., 0.)), panel.device)
    submit = panel.worker.submit
    panel.worker.submit = lambda kind, *args: False if kind == "page-return" else submit(kind, *args)
    click(panel.write_button)
    wait_idle(panel)
    assert calls == [("write", 0)] and panel.journal.read() == (2, False)
    assert not panel.page_history.summary(panel).pages
    assert "待换纸" not in panel.page_list.item(1).text()
    assert "未能开始" in panel.report.text()
    assert not panel.studio_panel.page_action.isVisible()


def test_reflow_during_motion_never_retargets_worker_or_completed_receipt(machine):
    panel, calls = machine
    snapshot = document(2)
    panel.set_document(snapshot, 0, True)
    panel.measure_sheet(panel.sheet_context()[0], PageAlignment((0., 0.)), panel.device)
    job, original = panel.job, panel.journal
    click(panel.write_button)
    changed = replace(snapshot.pages[0], paint_ops=(PaintOp("new", ((15., 16.),), .25),))
    incoming = replace(snapshot, pages=(changed, snapshot.pages[1]), revision=2)
    panel.set_document(incoming, 1, True)
    panel.follow_page(1)
    assert panel.job is job and panel.page_list.currentRow() == 0
    wait_idle(panel)
    assert original.read() == (2, False) and calls == [("write", 0), ("page-return", None)]
    assert panel.snapshot is incoming and panel.page_list.currentRow() == 1
    assert not panel.completed_pages and not panel.page_history.summary(panel).pages
    assert not panel.journal.path.exists()


def test_rotated_rewrite_realigns_and_tests_before_protected_start(machine):
    panel, calls = machine
    panel.set_document(document(1), 0, True)
    assert panel.select_page_orientation(180)
    panel.measure_sheet(panel.sheet_context()[0], PageAlignment((0., 0.)), panel.device, orientation=180)
    assert panel.run_job("dry")
    wait_idle(panel)
    click(panel.write_button)
    wait_idle(panel)
    assert panel.done == 2 and not panel.temporary and panel.help_target is panel.align_button
    saved = panel.journal.path.read_bytes()
    recorded = []

    def align():
        dialog = QtWidgets.QApplication.activeModalWidget()
        if isinstance(dialog, AlignmentDialog) and dialog.mark and dialog.record.isEnabled():
            recorded.append((dialog.orientation, dialog.mark.a))
            dialog.record.click()
        elif dialog:
            dialog.reject()

    QtCore.QTimer.singleShot(40, align)
    button = panel.studio_panel.rewrite
    assert "对位" in button.text()
    click(button)
    wait_idle(panel)
    assert recorded == [(180, (0., 0.))]
    assert panel.done == 2 and panel.help_target is panel.dry_button
    assert "试走" in button.text()
    click(button)
    wait_idle(panel)
    assert panel.done == 2 and not panel.orientation_trial_needed()
    assert calls == [("dry", 0), ("write", 0), ("page-return", None), ("dry", 0)]
    repeat = panel.studio_panel.rewrite
    prompts = []
    panel.confirm = lambda *args: prompts.append(args[0]) or False
    click(repeat)
    assert len(prompts) == 1 and "重写" in prompts[0] and len(calls) == 4
    assert panel.journal.path.read_bytes() == saved
    panel.confirm = lambda *_: True
    click(repeat)
    wait_idle(panel)
    assert calls[4:] == [("write", 0), ("page-return", None)]
    assert panel.page_history.summary(panel).current.orientation == 180
