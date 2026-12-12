"""The expanded layout borrows the live controls without sending device commands."""
from time import monotonic

import pytest
from PySide6 import QtCore, QtWidgets

from inkstruct.document.schema import PageProfile
from inkstruct.editor.machine_panel import MachinePanel
from inkstruct.editor.machine_panel_preparation import PreparationDialog
from inkstruct.plotter.qt_connection import N1Worker
from inkstruct.scene.schema import LayoutSnapshot, Page, PaintOp
from test_plotter_machine import SimulatedGrbl


@pytest.mark.parametrize("drawing", (False, True))
def test_transfer_single_job_without_motion(tmp_path, monkeypatch, drawing):
    monkeypatch.setattr("inkstruct.editor.machine_panel.workspace_for", lambda _: tmp_path)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    wire = SimulatedGrbl()
    host = QtWidgets.QScrollArea() if drawing else QtWidgets.QDockWidget()
    host.setAttribute(QtCore.Qt.WA_DontShowOnScreen)
    host.resize(350, 600)
    panel = MachinePanel(host, ports=lambda: (), worker_factory=lambda p: N1Worker(p, serial_factory=lambda _: wire))
    host.setWidget(panel)
    host.show()
    pages = tuple(Page(i, (), (PaintOp(str(i), ((6., 7.), (50., 8.)), .25),)) for i in range(2))
    snapshot = LayoutSnapshot("snapshot", "key", "doc", 0, PageProfile(70, 60, 5), pages, (), "r", "t")

    def wait(predicate):
        deadline = monotonic() + 5
        while not predicate():
            assert monotonic() < deadline
            app.processEvents()
        app.processEvents()

    def inspect(dialog):
        dialog.setAttribute(QtCore.Qt.WA_DontShowOnScreen)
        dialog.show()
        app.processEvents()
        assert dialog.pages.currentIndex().row() == 0
        assert panel.preview.isVisible() and not panel.page_list.isVisible()
        dialog.pages.setCurrentIndex(dialog.pages.model().index(1, 0))
        wait(lambda: panel.paper_page is not None and panel.paper_page.index == 1)
        assert panel.preview.job.index == 1
        assert "第 2 页" in dialog.caption.text()
        assert not panel.write_button.isEnabled()
        assert "70 × 60 mm" in panel.task_summary.status.text()
        dialog.scale_preview(1.25)
        assert panel.preview.minimumWidth() > 0
        assert not dialog.grab().isNull()
        dialog.reject()

    monkeypatch.setattr(PreparationDialog, "exec", inspect)
    try:
        panel.set_document(snapshot, 0, True)
        wait(lambda: panel.current_page_ready())
        if drawing:
            panel.layout_document = None
        assert not panel.scroll.isAncestorOf(panel.progress)
        assert panel.next_action.text() == "添加设备…"
        assert panel.help_target is panel.manage_devices
        panel.open_preparation()
        app.processEvents()
        assert panel.page_list.currentRow() == 1
        assert host.widget() is panel and panel.page_list.isHidden()
        panel.task_summary.choice.click()
        assert panel.page_list.isVisible()
        assert panel.preview.isHidden() and panel.scroll.isAncestorOf(panel.preview)
        assert panel.snapshot is snapshot and panel.busy is None
        assert not wire.commands
    finally:
        panel.shutdown()
        host.close()
