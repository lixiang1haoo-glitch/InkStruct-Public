"""Two explicit, non-moving recovery choices in the writing dock."""

from dataclasses import replace
from types import SimpleNamespace

import pytest
from PySide6 import QtCore, QtWidgets

from inkstruct.editor.machine_alignment import AlignmentDialog
from inkstruct.editor.machine_panel import MachinePanel
from inkstruct.plotter.profiles import DeviceDatum, DeviceProfile, PageAlignment
from inkstruct.plotter.qt_connection import N1Worker
from inkstruct.document.schema import PageProfile
from inkstruct.scene.schema import LayoutSnapshot, Page, PaintOp
from test_plotter_checkpoint_qt import wait
from test_plotter_machine import SimulatedGrbl


def test_recovery_actions_read_without_motion(tmp_path, monkeypatch):
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    monkeypatch.setattr("inkstruct.editor.machine_panel.workspace_for", lambda _: tmp_path)
    transport = SimulatedGrbl()
    panel = MachinePanel(None, worker_factory=lambda p: N1Worker(p, serial_factory=lambda _: transport),
                         ports=lambda: [SimpleNamespace(portName=lambda: "test")])
    panel.setAttribute(QtCore.Qt.WA_DontShowOnScreen)
    panel.resize(336, 430)
    panel.confirm = lambda *_: True
    panel.show()
    try:
        profile = DeviceProfile("fixture", "模拟 N1", "test")
        panel.save_profile(replace(transport.verified_profile(profile),
                                   datum=replace(DeviceDatum.create(profile, "停靠点"), boot_mode="manual")))
        panel.refresh_ports()
        page = Page(0, (), (PaintOp("a", ((10., 10.), (12., 11.)), .25),))
        panel.set_document(LayoutSnapshot("s", "k", "d", 0, PageProfile(70, 60, 5),
                                          (page,), (), "r", "t"), 0, True)
        origin = panel.studio_panel.mark
        physical = panel.next_action
        assert not origin.isVisible() and physical.text() == "连接写字机"
        panel.next_action.click()
        wait(panel, lambda: panel.device and panel.busy is None)
        assert panel.studio_panel.title.text() == "恢复停靠点"
        assert origin.isVisible() and not origin.isEnabled()
        assert "没有可用" in panel.studio_panel.description.text()
        assert physical.text() == "确认当前位置就是原停靠点" and physical.isVisible()
        monkeypatch.setattr(panel, "open_devices", lambda: pytest.fail("不应打开设备管理"))
        physical.click()
        assert panel.busy == "position-datum"
        wait(panel, lambda: panel.datum_located and not panel.busy)
        assert panel.frame == (0., 0.) and not origin.isVisible()
        assert physical.text() == "设置纸面原点…"
        panel.measure_sheet(panel.sheet_context()[0], PageAlignment((5., 5.)), panel.device)
        panel.invalidate_datum()
        app.processEvents()
        assert origin.text() == "使用纸面原点恢复…" and origin.isVisible() and origin.isEnabled()
        for button in (origin, physical):
            assert panel.rect().contains(button.mapTo(panel, button.rect().center()))
        seen = []

        def select(_parent, title, _prompt, items, *_):
            seen.append(title)
            return items[0], True

        def accept():
            dialog = app.activeModalWidget()
            if isinstance(dialog, AlignmentDialog):
                seen.append(dialog.mark.a)
                dialog.record.click()
            elif dialog:
                dialog.reject()

        monkeypatch.setattr(QtWidgets.QInputDialog, "getItem", select)
        QtCore.QTimer.singleShot(20, accept)
        origin.click()
        wait(panel, lambda: panel.datum_located and panel.job is not None and not panel.busy)
        assert seen == ["使用纸面原点恢复", (5., 5.)]
        assert not origin.isVisible() and not physical.isVisible()
        assert panel.write_button.isVisible() and panel.write_button.isEnabled()
        assert panel.registration.anchor == (5., 5.)
        panel.link_button.click()
        wait(panel, lambda: panel.device is None and panel.busy is None)
        assert not origin.isVisible() and physical.text() == "连接写字机"
        assert not any(command.startswith((b"G1 ", b"$J=")) for command in transport.commands)
    finally:
        panel.shutdown()
        panel.close()
        app.processEvents()
