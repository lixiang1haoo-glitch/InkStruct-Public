"""The device manager keeps commands separate from position and calibration status."""

from dataclasses import replace
import os
from time import monotonic
from types import SimpleNamespace

from inkstruct.plotter.profiles import DeviceDatum, DeviceProfile, PageAlignment
from test_plotter_machine import SimulatedGrbl


def test_device_manager_operations_in_compact_window(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtCore, QtWidgets
    from PySide6.QtTest import QTest
    from inkstruct.editor.machine_alignment import FixturePlacement
    from inkstruct.editor.machine_devices import DeviceDialog
    from inkstruct.editor.machine_panel import MachinePanel
    from inkstruct.plotter.qt_connection import N1Worker

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    controller = SimulatedGrbl()
    controller.position[:] = [25., 35., 0.]
    port = SimpleNamespace(portName=lambda: "SIM", serialNumber=lambda: "test")
    panel = MachinePanel(None, ports=lambda: [port], worker_factory=lambda parent:
                         N1Worker(parent, serial_factory=lambda _: controller))
    panel.set_workspace(tmp_path)
    dialog = DeviceDialog(panel)
    dialog.resize(700, 460)
    dialog.show()

    def wait():
        deadline = monotonic() + 5
        while panel.busy and monotonic() < deadline:
            QTest.qWait(5)
        app.processEvents()
        assert not panel.busy, panel.report.text()

    def click(button):
        assert button.isVisible() and button.isEnabled()
        QTest.mouseClick(button, QtCore.Qt.LeftButton)
        wait()

    try:
        app.processEvents()
        assert dialog.empty_guide.isVisible() and dialog.editor.isHidden()
        assert dialog.add_button.property("inkRole") == "primary"
        profile = controller.verified_profile(DeviceProfile.create("测试写字机", "SIM", "test"))
        datum = replace(DeviceDatum.create(profile, "停靠点"), boot_mode="manual")
        panel.save_profile(replace(profile, datum=datum))
        dialog.reload()
        app.processEvents()
        assert dialog.editor.isVisible() and dialog.empty_guide.isHidden()
        assert dialog.link.property("inkRole") == "primary"
        click(dialog.link)
        assert dialog.sheet_restore.text() == "使用纸面原点恢复…"
        assert dialog.sheet_restore.isVisible()
        assert dialog.datum_status.text().startswith("已抬笔")
        assert "请抬笔" not in dialog.datum_status.text() and not dialog.raise_button.isVisible()
        for button in (dialog.check_directions, dialog.adjust_height):
            assert button.isEnabled() and not button.visibleRegion().isEmpty()
            assert button.x() < dialog.datum_register.x()
        assert dialog.physical_dock.text() == "确认当前位置就是原停靠点"
        assert dialog.physical_dock.visibleRegion().boundingRect().height() == dialog.physical_dock.height()
        click(dialog.physical_dock)
        assert panel.frame == (25., 35.)
        assert dialog.datum_reset.text() == "清除定位并重新核对"
        assert dialog.position_settings.isAncestorOf(dialog.datum_reset)
        assert dialog.position_settings.isAncestorOf(dialog.set_new_dock)
        assert not dialog.position_settings.isAncestorOf(dialog.datum_park)
        assert "取消临时对位" in dialog.datum_reset.accessibleDescription()
        assert dialog.datum_park.isVisible() and dialog.sheet_restore.isHidden()
        assert dialog.datum_park.property("inkRole") == "primary"
        assert dialog.datum_register.property("inkRole") == "link"
        assert dialog.scroll.verticalScrollBar().maximum() > 0
        dialog.scroll.ensureWidgetVisible(dialog.stepper_hold)
        app.processEvents()
        assert dialog.stepper_hold.visibleRegion().isEmpty() is False
        assert dialog.export_log.isVisible()
        dialog.scroll.ensureWidgetVisible(dialog.datum_reset)
        panel.temporary = ("sheet", FixturePlacement(PageAlignment((0., 0.)), panel.frame, "本张纸临时对位"))
        click(dialog.datum_reset)
        assert panel.frame is None and dialog.sheet_restore.isVisible()
        assert panel.temporary is None and not dialog.position_settings.isVisible()
        assert set(controller.commands) <= {b"?", b"$I\n", b"$$\n"}
        panel.toggle_pen()
        wait()
        assert not panel.busy and "已落笔" in dialog.datum_status.text()
        assert "点击「抬笔」" in dialog.datum_status.text()
        assert dialog.raise_button.isVisible() and not dialog.physical_dock.isEnabled()
        report = controller.report
        controller.report = lambda state, _: f"<{state}|WPos:25,35,-1.6|WCO:0,0,0>"
        click(dialog.raise_button)
        assert panel.pen_height_uncertain
        assert "笔高未确认" in dialog.datum_status.text() and "无法确认停靠点" in dialog.datum_status.text()
        assert not dialog.physical_dock.isEnabled()
        controller.report = report
        click(dialog.raise_button)
        assert dialog.datum_status.text().startswith("已抬笔") and dialog.physical_dock.isEnabled()
    finally:
        dialog.close()
        panel.shutdown()
        panel.close()
