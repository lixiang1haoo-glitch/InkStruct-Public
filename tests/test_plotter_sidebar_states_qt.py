"""The visible task action and its explanation follow the same live writing session."""
from dataclasses import replace
from time import monotonic, sleep
from types import SimpleNamespace

from PySide6 import QtCore, QtTest, QtWidgets

from inkstruct.document.schema import PageProfile
from inkstruct.editor.machine_panel import MachinePanel
from inkstruct.plotter.physical import WorkArea
from inkstruct.plotter.profiles import DeviceDatum, DeviceProfile, PageAlignment
from inkstruct.plotter.qt_connection import N1Worker
from inkstruct.scene.schema import LayoutSnapshot, Page, PaintOp
from test_plotter_machine import SimulatedGrbl


def test_small_sidebar_keyboard_and_job_states(tmp_path, monkeypatch):
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    transport = SimulatedGrbl()
    monkeypatch.setattr("inkstruct.editor.machine_panel.workspace_for", lambda _: tmp_path)
    panel = MachinePanel(None, worker_factory=lambda p: N1Worker(p, serial_factory=lambda _: transport),
                         ports=lambda: [SimpleNamespace(portName=lambda: "test")])
    panel.setAttribute(QtCore.Qt.WA_DontShowOnScreen)
    panel.resize(345, 320)
    panel.show()
    panel.confirm = lambda *_: True

    def wait(predicate):
        end = monotonic() + 10
        while not predicate():
            assert monotonic() < end, (panel.busy, panel.report.text(), panel.primary_hint.text())
            app.processEvents()
            sleep(.003)
        app.processEvents()

    def blocked(reason):
        assert not panel.write_button.isEnabled()
        assert reason in panel.primary_hint.text()
        assert reason in panel.write_button.toolTip()

    try:
        blocked("设备管理")
        profile = DeviceProfile("fixture", "测试 N1", "test")
        panel.save_profile(replace(transport.verified_profile(profile), datum=replace(DeviceDatum.create(profile, "停靠点"), boot_mode="zero")))
        panel.refresh_ports()
        blocked("连接所选")
        snap = LayoutSnapshot("snapshot", "key", "document", 0, PageProfile(70, 60, 5),
                              (Page(0, (), ()), Page(1, (), tuple(PaintOp(str(i), ((6., 7.), (8., 6.)), .25)
                                                 for i in range(12))),), (), "r", "t")
        panel.set_document(snap, 1, True)
        panel.link_button.click()
        wait(lambda: panel.device and panel.busy is None)
        assert "开机期间请勿触碰笔架" in panel.connection_hint.text()
        assert not panel.datum_located
        panel.confirm_physical_dock()
        wait(lambda: panel.datum_located and panel.busy is None)
        blocked("纸面原点")
        assert "第 2 页" in panel.primary_hint.text() and panel.write_button.icon().isNull()
        assert panel.next_action.text() == panel.align_button.text() and panel.next_action.isVisible()
        panel.measure_sheet(panel.sheet_context()[0], PageAlignment((0, 0)), panel.device)
        wait(lambda: panel.busy is None and panel.write_button.isEnabled())
        assert panel.primary_hint.text() == "第 2 页 · 已就绪，可以开始书写。"
        assert panel.write_button.text() == "开始书写" and panel.write_button.icon().isNull()
        before = list(transport.commands)
        panel.confirmed_area = WorkArea(-1, -1, 1, 1)
        panel.apply_fixture()
        assert panel.job and not panel.write_button.isEnabled() and not panel.dry_button.isEnabled()
        assert "超出" in panel.studio_panel.description.text()
        assert "可以开始" not in panel.studio_panel.title.text()
        panel.confirmed_area = None
        panel.apply_fixture()
        assert panel.write_button.isEnabled() and panel.dry_button.isEnabled()
        assert transport.commands == before
        assert not panel.manual_toggle.isChecked() and not panel.scroll.isAncestorOf(panel.write_button)
        panel.manual_toggle.click()
        panel.manual_toggle.setFocus()
        QtTest.QTest.keyClick(panel.manual_toggle, QtCore.Qt.Key_Space)
        assert panel.nudge.isHidden()
        QtTest.QTest.keyClick(panel.manual_toggle, QtCore.Qt.Key_Space)
        assert panel.nudge.isVisible()
        panel.scroll.verticalScrollBar().setValue(panel.scroll.verticalScrollBar().maximum())
        assert panel.scroll.verticalScrollBar().value() > 0
        assert panel.rect().contains(panel.write_button.mapTo(panel, panel.write_button.rect().center()))
        panel.pen_button.click()
        wait(lambda: not panel.busy and not panel.pen_raised)
        blocked("抬笔")
        assert panel.dry_button.isEnabled()
        panel.next_action.click()
        wait(lambda: panel.busy is None and panel.write_button.isEnabled())

        transport.on_write = lambda data: sleep(.03) if data.startswith(b"G1") else None
        panel.write_button.click()
        assert panel.busy == "write", (panel.report.text(), panel.primary_hint.text(), panel.write_button.isEnabled())
        assert panel.align_toggle.isHidden() and not panel.align_toggle.isChecked()
        assert panel.page_list.isEnabled() is False and panel.pen_button.isVisible() and panel.moving_down.isVisible()
        assert panel.stop_button.isVisible() and panel.finish_stroke.isVisible()
        assert "书写中" in panel.page_list.item(1).text() and "书写中" not in panel.page_list.item(0).text()
        assert panel.write_icon.name == "pause" and not panel.write_button.icon().isNull()
        assert not panel.stop_button.icon().isNull() and "第 2 页" in panel.primary_hint.text()
        assert not panel.original_order.isEnabled()
        wait(lambda: any(c.startswith(b"G1 G90 Z-") for c in transport.commands))
        panel.write_button.click()
        wait(lambda: panel.motion_phase == "paused")
        assert "已暂停" in panel.primary_hint.text() and panel.write_button.text() == "继续书写"
        assert "已暂停" in panel.page_list.item(1).text()
        assert panel.write_icon.name == "play" and "第 2 页" in panel.primary_hint.text()
        panel.write_button.click()
        wait(lambda: panel.motion_phase == "running")
        assert panel.write_icon.name == "pause" and panel.write_button.text() == "暂停书写"
        panel.finish_stroke.click()
        wait(lambda: panel.busy is None)
        assert panel.write_button.isEnabled() and "续写" in panel.write_button.text()
        assert "续写" in panel.primary_hint.text()
        assert panel.write_button.icon().isNull() and "已确认完成" in panel.primary_hint.text()
        panel.write_button.click()
        wait(lambda: panel.busy is None)
        assert "换纸" in panel.primary_hint.text() and "重写" in panel.write_button.text()
        assert panel.write_button.icon().isNull()
        assert panel.journal.read() == (12, False)
        assert panel.studio_panel.page_action.isVisible()
        transport.fail_next_motion = True
        panel.dry_button.click()
        wait(lambda: panel.busy is None)
        assert panel.worker.retained_port and not transport.closed
        assert not panel.studio_panel.page_action.isVisible()
        assert panel.next_action.isVisible() and panel.help_target is panel.link_button
        assert "可以取" not in panel.studio_panel.description.text()
        blocked("重新读取")
        assert panel.release_port_button.isVisible() and panel.link_button.isEnabled()
        assert panel.preview_button.isEnabled() and not panel.dry_button.isEnabled()
    finally:
        panel.shutdown()
        panel.close()
