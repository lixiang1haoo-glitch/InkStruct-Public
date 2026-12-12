"""Writing stays controllable across the drawing sidebar's tabs and narrow mode."""

import os
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.skipif(sys.platform != "win32", reason="Windows machine panel")
def test_drawing_job_controls(tmp_path):
    subprocess.run(
        [sys.executable, "-B", __file__, str(tmp_path)], check=True, timeout=45,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
    )


def exercise(root):
    from dataclasses import replace
    from threading import Event
    from time import monotonic, sleep
    from types import SimpleNamespace
    from PySide6 import QtCore as C, QtWidgets as W, QtTest
    from inkstruct.application import InkStructWindow
    from inkstruct.plotter.profiles import DeviceProfile, DeviceDatum, PageAlignment
    from test_plotter_machine import SimulatedGrbl

    app = W.QApplication([])
    C.QSettings.setDefaultFormat(C.QSettings.IniFormat)
    C.QSettings.setPath(C.QSettings.IniFormat, C.QSettings.UserScope, str(root))
    w = InkStructWindow(workspace=root / "workspace")
    drawing, panel, nav = w.drawing, w.editor.machine_panel, w.studio_navigation
    wire = SimulatedGrbl()
    panel.ports = lambda: [SimpleNamespace(portName=lambda: "test")]
    panel.worker.serial_factory = lambda _: wire
    panel.confirm = lambda *_: True
    gate, release = Event(), Event()

    def suspend(cmd):
        if not gate.is_set() and cmd.startswith(b"G1 X"):
            gate.set()
            assert release.wait(15)

    def wait(condition):
        deadline = monotonic() + 10
        while not condition():
            assert monotonic() < deadline, (panel.busy, panel.report.text())
            app.processEvents()
            sleep(.005)
        app.processEvents()

    def click(button):
        assert button.isEnabled() and button.visibleRegion().boundingRect() == button.rect()
        QtTest.QTest.mouseClick(button, C.Qt.LeftButton)
        app.processEvents()

    try:
        w.resize(1366, 768)
        w.show()
        w.tabs.setCurrentWidget(drawing)
        drawing.paper_dialog.findChild(W.QDialogButtonBox).button(W.QDialogButtonBox.Ok).click()
        source = root / "lines.svg"
        lines = " ".join(f"M2 {i} L20 {i}" for i in range(1, 19))
        source.write_text('<svg width="30mm" height="20mm" viewBox="0 0 30 20">'
                          f'<path d="{lines}" fill="none" stroke="black"/></svg>')
        drawing.import_paths([source])
        app.processEvents()
        click(drawing.prepare)
        profile = wire.verified_profile(DeviceProfile("test", "模拟 N1", "test"))
        panel.save_profile(replace(profile, datum=replace(DeviceDatum.create(profile, "停靠点"), boot_mode="zero")))
        panel.refresh_ports()
        wait(panel.current_page_ready)
        click(panel.next_action)
        wait(lambda: panel.device and not panel.busy)
        panel.confirm_physical_dock()
        wait(lambda: panel.datum_located and not panel.busy)
        panel.measure_sheet(panel.sheet_context()[0], PageAlignment((0, 0)), panel.device)
        wait(panel.write_button.isEnabled)
        # The longest feed must fit the scroll viewport even when its vertical bar is present.
        panel.manual_toggle.click()
        panel.nudge.display_feed(10000, 10000)
        assert "设备最高" in panel.nudge.feed.currentText()
        assert not panel.device_picker.isEnabled()
        for width in (293, 316, 352):
            drawing.right_tabs.setFixedWidth(width)
            QtTest.QTest.qWait(40)
            assert not panel.scroll.horizontalScrollBar().maximum()
            view = panel.scroll.viewport()
            for field in (panel.nudge.feed, panel.nudge.step, panel.studio_panel.z_speed,
                          panel.position_label, panel.pen_row, panel.connection_hint):
                left = field.mapTo(view, C.QPoint()).x()
                assert 0 <= left and left + field.width() <= view.width()
            feed = panel.nudge.feed
            option = W.QStyleOptionComboBox()
            feed.initStyleOption(option)
            assert option.currentText == "10000 mm/min" and "设备最高" in panel.nudge.speed_title.text()
            field = feed.style().subControlRect(W.QStyle.CC_ComboBox, option, W.QStyle.SC_ComboBoxEditField, feed)
            assert field.width() >= option.fontMetrics.horizontalAdvance(option.currentText)
        drawing.right_tabs.setMaximumWidth(16777215)
        drawing.right_tabs.setMinimumWidth(293)
        panel.manual_toggle.click()
        panel.refresh_buttons()
        wire.on_write = suspend
        click(panel.write_button)
        wait(gate.is_set)
        w.resize(920, 650)
        app.processEvents()
        assert w.size() == C.QSize(920, 650)
        assert panel.parentWidget() is drawing.machine_tab
        for button in (panel.finish_stroke, panel.write_button, panel.stop_button):
            assert button.visibleRegion().boundingRect() == button.rect()
        click(drawing.prepare)
        wait(nav.job_pause.isVisible)
        assert drawing.prepare.text() == "返回作业"
        click(nav.job_pause)
        assert panel.worker.control.pause_at_idle.is_set()
        release.set()
        wait(lambda: panel.motion_phase == "paused" and nav.job_pause.text() == "继续书写")
        click(drawing.prepare)
        assert panel.isVisible() and "暂停" in panel.task_summary.status.text()
        click(drawing.buttons["图层"])
        assert drawing.layer_panel.isVisible() and drawing.inspector.isVisible()
        assert not panel.isVisible() and drawing.prepare.text() == "返回作业"
        click(drawing.prepare)
        assert panel.isVisible()
        click(drawing.prepare)
        wait(nav.job_stop.isVisible)
        click(nav.job_stop)
        wait(lambda: not panel.busy)
        assert drawing.prepare.text() == "书写准备" and panel.done < 18
    finally:
        release.set()
        drawing.saved = drawing.doc
        w.editor.dirty = False
        panel.shutdown()
        w.close()


if __name__ == "__main__":
    exercise(Path(sys.argv[1]))
