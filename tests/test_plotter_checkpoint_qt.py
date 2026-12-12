"""Built-in interruption review, independent of the optional manual restart plugin."""

from dataclasses import replace
import json
from time import monotonic, sleep
from types import SimpleNamespace

import pytest
from PySide6 import QtCore, QtWidgets

from inkstruct.document.schema import PageProfile
from inkstruct.editor.machine_checkpoint import CheckpointDialog
from inkstruct.editor.machine_panel import MachinePanel
from inkstruct.plotter.profiles import DeviceDatum, DeviceProfile, PageAlignment
from inkstruct.plotter.qt_connection import N1Worker
from inkstruct.scene.schema import LayoutSnapshot, Page, PaintOp
from test_plotter_machine import SimulatedGrbl


def wait(panel, predicate, seconds=15):
    end = monotonic() + seconds
    while not predicate():
        assert monotonic() < end, (panel.busy, panel.report.text(), panel.primary_hint.text())
        QtWidgets.QApplication.processEvents()
        sleep(.003)
    QtWidgets.QApplication.processEvents()


def connect(panel):
    panel.link_button.click()
    wait(panel, lambda: panel.device and panel.busy is None)
    if not panel.datum_located:
        panel.confirm_physical_dock()
        wait(panel, lambda: panel.datum_located and panel.busy is None)
    panel.measure_sheet(panel.sheet_context()[0], PageAlignment((0, 0)), panel.device)
    wait(panel, lambda: panel.busy is None and panel.job and panel.write_button.isEnabled())


@pytest.fixture
def ready(tmp_path, monkeypatch):
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    monkeypatch.setattr("inkstruct.editor.machine_panel.workspace_for", lambda _: tmp_path)
    transport = SimulatedGrbl()
    panel = MachinePanel(None, worker_factory=lambda p: N1Worker(p, serial_factory=lambda _: transport),
                         ports=lambda: [SimpleNamespace(portName=lambda: "test")])
    panel.setAttribute(QtCore.Qt.WA_DontShowOnScreen)
    panel.confirm = lambda *_: True
    panel.show()
    try:
        profile = DeviceProfile("fixture", "测试 N1", "test")
        panel.save_profile(replace(transport.verified_profile(profile),
                                   datum=replace(DeviceDatum.create(profile, "停靠点"), boot_mode="zero")))
        panel.refresh_ports()
        strokes = tuple(PaintOp(str(i), ((6. + i * 5, 7.), (8. + i * 5, 6.)), .25) for i in range(5))
        panel.set_document(LayoutSnapshot("s", "k", "d", 0, PageProfile(70, 60, 5),
                           (Page(0, (), strokes), Page(1, (), strokes)), (), "r", "t"), 1, True)
        connect(panel)
        panel.confirm = lambda *_: False
        yield panel, transport
    finally:
        panel.shutdown()
        panel.close()
        app.processEvents()


def moves(transport):
    return [command for command in transport.commands if command.startswith(b"G1 ")]


def pending(panel, done, through=None):
    panel.journal.save_range(done, done + 1 if through is None else through)
    panel.change_page()
    wait(panel, lambda: panel.job and panel.uncertain and panel.write_button.isEnabled())
    return panel.journal.path.read_bytes()


def review(panel, action):
    errors = []
    visited = []

    def click():
        dialog = QtWidgets.QApplication.activeModalWidget()
        try:
            assert isinstance(dialog, CheckpointDialog)
            visited.append(True)
            assert dialog.preview.selected == panel.done
            assert dialog.preview.strokes[panel.done][0].pen().color().name() == "#087ada"
            action(dialog)
            assert not dialog.isVisible()
        except Exception as error:
            errors.append(error)
            if dialog:
                dialog.reject()

    QtCore.QTimer.singleShot(10, click)
    panel.write_button.click()
    if errors:
        raise errors[0]
    assert visited


@pytest.mark.parametrize("complete", [False, True])
def test_pending_preview_cancel_and_submit_once(ready, complete):
    panel, transport = ready
    before = pending(panel, 1)
    motions = moves(transport)
    start = 1 + int(complete)
    previous_control = panel.worker.control

    def choose(dialog):
        (dialog.advance if complete else dialog.rewrite).click()
        assert dialog.preview.selected == start and dialog.start == start
        assert f"共 {5 - start} 笔" in dialog.instruction.text()
        assert panel.journal.path.read_bytes() == before
        assert moves(transport) == motions

    def cancel(dialog):
        choose(dialog)
        dialog.cancel.click()

    def submit(dialog):
        choose(dialog)
        panel.start_writing()  # Nested click while the dialog is still active.
        dialog.confirm.click()
        dialog.confirm.click()

    review(panel, cancel)
    assert panel.journal.path.read_bytes() == before
    review(panel, submit)
    assert panel.busy == "write" and panel.run_start == start
    panel.worker._page_progress.emit(previous_control, 5, 5)
    assert panel.done == start
    panel.start_writing()
    wait(panel, lambda: panel.busy is None)
    assert panel.journal.read() == (5, False)
    assert sum(command.startswith(b"G1 G90 Z-") for command in transport.commands) == 5 - start


def test_review_range_and_last_stroke_save_failure(ready, monkeypatch):
    panel, transport = ready
    before = pending(panel, 0, 5)
    motions = moves(transport)

    def last(dialog):
        assert dialog.ordinal.minimum() == 1 and dialog.ordinal.maximum() == 5
        dialog.rewrite.click()
        assert dialog.start == 0 and dialog.preview.selected == 0
        dialog.back.click()
        dialog.ordinal.setValue(5)
        dialog.advance.click()
        assert dialog.preview.selected == 4 and "本页已写完" in dialog.confirm.text()
        dialog.confirm.click()

    def fail(*args):
        raise PermissionError("测试拒绝写入")

    with monkeypatch.context() as patch:
        patch.setattr("inkstruct.plotter.write_session.atomic_json", fail)
        review(panel, last)
        assert panel.journal.path.read_bytes() == before
        assert "无法保存" in panel.report.text() and panel.uncertain
    review(panel, last)
    assert panel.journal.read() == (5, False)
    assert panel.done == 5 and not panel.uncertain and moves(transport) == motions


@pytest.mark.parametrize("attribute", ["connection_id", "job", "profile", "snapshot", "orientation", "page", "record"])
def test_review_refuses_stale_context(ready, attribute):
    panel, transport = ready
    before = pending(panel, 2)
    motions = moves(transport)
    journal = panel.journal

    def invalidate(dialog):
        dialog.advance.click()
        if attribute == "orientation":
            panel.page_orientations[panel.orientation_page] = 180
        elif attribute == "page":
            panel.page_list.setCurrentRow(0)
        elif attribute == "record":
            journal.save(3, False)
        elif attribute == "profile":
            panel.profile = replace(panel.profile, id="replacement")
        elif attribute == "connection_id":
            panel.connection_id = "reconnected"
        else:
            setattr(panel, attribute, replace(getattr(panel, attribute)))
        dialog.confirm.click()

    review(panel, invalidate)
    assert moves(transport) == motions and panel.busy is None
    assert "已变化" in panel.report.text()
    if attribute != "record":
        assert journal.path.read_bytes() == before


def test_unreadable_and_old_record_do_not_start_or_overwrite(ready):
    panel, transport = ready
    valid = json.loads(pending(panel, 2))
    motions = moves(transport)
    path = panel.journal.path
    for bad in (b"invalid", b"[]", json.dumps(dict(valid, review_through=6)).encode(),
                json.dumps(dict(valid, route_version="obsolete")).encode()):
        path.write_bytes(bad)
        panel.change_page()
        assert panel.progress_error or panel.outdated_progress
        panel.start_writing()
        assert path.read_bytes() == bad and panel.busy is None and moves(transport) == motions
