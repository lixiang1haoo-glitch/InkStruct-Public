"""Pen drive compatibility and support exports, without opening a machine port."""
from dataclasses import asdict, replace
from queue import Queue
from types import SimpleNamespace
from time import monotonic, sleep

import pytest
from PySide6 import QtCore, QtWidgets

from inkstruct.editor.machine_devices import DeviceDialog
from inkstruct.editor.machine_panel import MachinePanel
from inkstruct.plotter.communication import CommunicationLog
from inkstruct.plotter.docking import reconnect_key
from inkstruct.plotter.grbl import GrblLink, MachineError, MotionControl, PenDrive, decode_status
from inkstruct.plotter.physical import PaperRegistration, WorkArea, position_page
from inkstruct.plotter.profiles import DeviceProfile
from inkstruct.plotter.qt_connection import N1Worker
from test_dock_registration import device
from test_plotter_machine import SimulatedGrbl, page_fixture


def test_four_axis_selection_applies_to_position_and_offset():
    line = "<Idle|MPos:11,22,34,45|WCO:1,2,3,4>"
    assert decode_status(line).position == (10, 20, 31)
    last = decode_status(line, last_axis=True)
    assert last.position == (10, 20, 41) and last.offset == (1, 2, 4)
    assert decode_status("<Idle|MPos:12,24,56,48>", last.offset, last_axis=True).position == (11, 22, 44)
    assert decode_status("<Idle|WPos:1,2,3,4>", last_axis=True).position == (1, 2, 4)


def test_profiles_remain_compatible_and_new_drive_is_device_local():
    original = replace(device(), pen_heights=(("P", -1.1),), active_pen="P")
    legacy = asdict(original)
    del legacy["pen_drive"]
    assert DeviceProfile.from_storage(legacy) == original
    positive = replace(original, pen_drive=PenDrive(True, True))
    assert positive.writing_height == 4 and original.writing_height == -1.1
    assert reconnect_key(original) != reconnect_key(positive)
    assert DeviceProfile.from_storage(asdict(positive)) == positive
    legacy.pop("writing_z_feed")
    assert DeviceProfile.from_storage(legacy).job_z_feed == 5000
    assert positive.job_z_feed == 3000
    explicit = replace(positive, writing_z_feed=1200)
    assert DeviceProfile.from_storage(asdict(explicit)).job_z_feed == 1200
    assert reconnect_key(explicit) == reconnect_key(positive)
    with pytest.raises(ValueError):
        replace(positive, writing_z_feed=-1)


@pytest.mark.parametrize("positive", [False, True])
def test_print_page_uses_selected_physical_z_and_keeps_xy_checks(positive):
    drive = PenDrive(positive=positive)
    serial = SimulatedGrbl()
    link = GrblLink(serial, drive=drive)
    link.connect()
    page = position_page(page_fixture(), PaperRegistration((0, 0)))
    link.run_page(page, None, MotionControl())
    z = [c for c in serial.commands if c.startswith(b"G1 Z")]
    assert z.count(b"G1 Z4 F3000\n" if positive else b"G1 Z-1.6 F5000\n") == len(page.strokes)
    assert z[-1] == (b"G1 Z0 F3000\n" if positive else b"G1 Z0 F5000\n")
    serial.commands.clear()
    link.run_page(page, None, MotionControl(), z_feed=1200)
    assert all(c.endswith(b"F1200\n") for c in serial.commands if c.startswith(b"G1 Z"))
    link.referenced_idle_xy = (100., 100.)
    start = len(serial.commands)
    with pytest.raises(MachineError, match="待机期间"):
        link.run_page(page, None, MotionControl())
    assert not any(c.startswith(b"G1") for c in serial.commands[start:])


@pytest.mark.parametrize(("offset", "lost"), [(.02, False), (.2, True)])
def test_manual_height_uses_no_xy_or_paper_bounds(offset, lost):
    serial = SimulatedGrbl()
    link, control = GrblLink(serial), MotionControl()
    link.connect()
    link.referenced_idle_xy = (0, 0)
    serial.on_write = lambda c: serial.position.__setitem__(0, offset) if c.startswith(b"G1 Z") else None
    status = link.set_pen(True, WorkArea(5, 5, 10, 10), control)
    assert status.position == (offset, 0, -1.6)
    assert control.manual_reference_lost is lost
    assert (link.referenced_idle_xy is None) is lost
    assert [c for c in serial.commands if c.startswith(b"G1 ")] == [b"G1 Z-1.6 F5000\n"]


@pytest.mark.parametrize("mode", ["delayed-z", "stuck", "rejected", "alarm", "unplug", "xy-only", "silent"])
def test_worker_export_identifies_stage_and_actual_outcome(mode):
    serial = SimulatedGrbl()
    original_report = serial.report
    if mode == "xy-only":
        serial.report = lambda *_: "<Idle|WPos:12,34>"
    elif mode == "silent":
        serial.report = lambda *_: ""
    if mode == "unplug":
        serial.fail_next_motion = True
    def simulate(command):
        if command.startswith(b"G1 G90 Z"):
            if mode in {"stuck", "delayed-z"}:
                previous = serial.position[2]
                ticks = iter((0, 0, 0, 0))
                def report(state, coords):
                    z = next(ticks, previous) if mode == "delayed-z" else 0
                    return f"<{state}|WPos:0,0,{z}|WCO:0,0,0>"
                serial.report = report
            elif mode in {"rejected", "alarm"}:
                serial.responses.clear()
                serial.responses.append("error:20" if mode == "rejected" else "ALARM:1")
    serial.on_write = simulate
    worker = N1Worker(serial_factory=lambda _: serial)
    results = Queue()
    direct = QtCore.Qt.ConnectionType.DirectConnection
    worker.succeeded.connect(lambda kind, state: results.put((True, state)), direct)
    worker.failed.connect(lambda kind, detail, lost: results.put((False, detail)), direct)
    worker.start()
    try:
        worker.submit("connect", "sim")
        connected, first = results.get(timeout=6)
        if mode in {"xy-only", "silent"}:
            assert not connected
            log = worker.trace.render()
            assert ("只报告 X/Y" if mode == "xy-only" else "未返回 Grbl 状态") in log
            assert not any(c.startswith(b"G") for c in serial.commands)
            return
        assert connected
        worker.submit("pen", True, None)
        success, result = results.get(timeout=8)
        assert success == (mode == "delayed-z")
        log = worker.trace.render()
        for term in ("115200", serial.firmware, "落笔", "G1 G90 Z-1.6 F5000", "TX完成", "RX"):
            assert term in log
        if mode == "stuck":
            assert "上报 Z=0" in log and "目标为 -1.6" in log and "ok" in log
            assert b"\x18" not in serial.commands and worker.retained_port is None
            assert worker.control.manual_reference_lost and worker.pen_observed.position == (0, 0, 0)
            serial.report = original_report
            serial.on_write = lambda _: None
            worker.submit("pen", False, None)
            assert results.get(timeout=4)[0]
        elif not success:
            assert {"unplug": "USB disconnected", "rejected": "error:20", "alarm": "ALARM:1"}[mode] in log
            assert worker.retained_port == "sim"
    finally:
        worker.shutdown()
        assert worker.wait(5000)


def test_trace_bounded_and_manual_exchange_survives_writing():
    log = CommunicationLog()
    for op, slot in (("connect", "连接"), ("pen", "落笔"), ("pen", "抬笔")):
        log.begin(op, slot, slot)
        log.record("RX", b"ok\r\n\xff")
        log.end()
    log.begin("write")
    for _ in range(5000):
        log.record("TX", b"?")
    report = log.render()
    assert len(log.events) == 2048 and len(log.saved) == 3
    assert report.count("ok\\r\\n\\xff") == 3 and "已滚动移出" in report


def test_qt_device_setup_click_both_pens_and_export_after_disconnect(tmp_path):
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    serial = SimulatedGrbl()
    serial.report = lambda state, coords: f"<{state}|WPos:0,0,30,{serial.position[2]}|WCO:0,0,0,0>"
    port = SimpleNamespace(portName=lambda: "sim", serialNumber=lambda: "usb-id")
    panel = MachinePanel(None, ports=lambda: [port],
                         worker_factory=lambda parent: N1Worker(parent, serial_factory=lambda _: serial))
    panel.set_workspace(tmp_path)
    panel.save_profile(replace(device(), pen_drive=PenDrive(True, True)))
    panel.confirm = lambda *_: True
    panel.show()
    def wait(predicate):
        until = monotonic() + 8
        while not predicate() and monotonic() < until:
            app.processEvents()
            sleep(.003)
        assert predicate(), panel.report.text()
    dialog = DeviceDialog(panel)
    try:
        dialog.show()
        app.processEvents()
        labels = [button.text() for button in dialog.findChildren(QtWidgets.QPushButton)]
        assert not any("调整升降笔" in text or "笔具试写" in text for text in labels)
        assert not any(group.title() in {"安全工作范围", "设备回报格式", "升降笔设置"}
                       for group in dialog.findChildren(QtWidgets.QGroupBox))
        controls = (dialog.nudge.step, dialog.nudge.feed, dialog.z_feed)
        assert all(control.parentWidget() is dialog.nudge for control in controls)
        bounds = [control.geometry() for control in controls]
        assert len({rect.left() for rect in bounds}) == len({rect.width() for rect in bounds}) == 1
        assert all(upper.bottom() < lower.top() for upper, lower in zip(bounds, bounds[1:]))
        assert "保存设备设置" not in labels
        calibration_row = dialog.datum_register.parentWidget()
        assert calibration_row.width() == dialog.nudge.width() < dialog.editor.width()
        assert dialog.adjust_height.isVisible() and dialog.check_directions.isVisible()
        assert dialog.check_directions.x() < dialog.adjust_height.x() < dialog.datum_register.x()
        init_edge = dialog.datum_register.mapTo(dialog, dialog.datum_register.rect().topRight()).x()
        assert init_edge == dialog.z_feed.mapTo(dialog, dialog.z_feed.rect().topRight()).x()
        from PySide6.QtTest import QTest
        dialog.z_feed.setFocus()
        dialog.z_feed.selectAll()
        QTest.keyClicks(dialog.z_feed.lineEdit(), "2340")
        assert panel.store.devices()[0].writing_z_feed is None
        QTest.keyClick(dialog.z_feed.lineEdit(), QtCore.Qt.Key.Key_Return)
        assert panel.store.devices()[0].job_z_feed == panel.profile.job_z_feed == 2340
        assert dialog.isVisible()
        assert panel.profile.pen_drive == PenDrive(True, True)
        dialog.link.click()
        wait(lambda: panel.busy is None and panel.device is not None)
        dialog.close()
        assert not panel.datum_located
        for height in (4, 0):
            assert panel.pen_button.isEnabled()
            panel.pen_button.click()
            wait(lambda: panel.busy is None)
            assert panel.device.position == (0, 0, height)
        assert [c for c in serial.commands if c.startswith(b"G1 ")] == [b"G1 G90 Z4 F2340\n", b"G1 G90 Z0 F2340\n"]
        normal_report = serial.report
        serial.report = lambda state, _: f"<{state}|WPos:0,0,30,0|WCO:0,0,0,0>"
        panel.pen_button.click()
        wait(lambda: panel.busy is None)
        assert panel.pen_height_uncertain and "抬笔" in panel.pen_button.text()
        assert "上报 Z=0" in panel.report.text() and "笔高未确认" in panel.position_label.text()
        serial.report = normal_report
        panel.pen_button.click()
        wait(lambda: panel.busy is None)
        assert not panel.pen_height_uncertain and panel.pen_raised
        dialog.show()
        dialog.open_diagnostics()
        console = dialog.diagnostics
        session = panel.connection_id
        console.take_control.click()
        wait(lambda: console.active)
        assert not panel.submit("jog", (1, 0), None)
        console.hex_mode.setChecked(True)
        console.entry.setPlainText("3f")
        before = len(serial.commands)
        console.send_entry()
        wait(lambda: b"?" in serial.commands[before:])
        console.take_control.click()
        wait(lambda: panel.busy is None)
        assert panel.connection_id == session and not serial.closed
        console.take_control.click()
        console.hex_mode.setChecked(False)
        console.entry.setPlainText("G1 G90 Z0 F8750")
        console.send_entry()
        wait(lambda: b"G1 G90 Z0 F8750\n" in serial.commands)
        wait(lambda: "G1 G90 Z0 F8750" in console.trace.toPlainText())
        assert console.follow.isChecked() and console.trace.textCursor().atEnd()
        console.reject()
        wait(lambda: panel.busy is None)
        assert panel.connection_id != session and not serial.closed
        panel.link_button.click()
        wait(lambda: panel.busy is None and panel.device is None)
        QTest.mouseClick(panel.pen_button, QtCore.Qt.MouseButton.LeftButton)
        dialog.show()
        before = list(serial.commands)
        dialog.export_log.click()
        chooser = dialog.findChild(QtWidgets.QFileDialog)
        assert chooser is not None
        path = tmp_path / "control.txt"
        chooser.selectFile(str(path))
        chooser.accept()
        wait(lambda: path.is_file() and "已保存到" in dialog.error.text())
        log = path.read_text(encoding="utf-8-sig")
        from inkstruct.fonts import APP_VERSION

        assert log.startswith(f"InkStruct {APP_VERSION} ")
        for term in ("G1 G90 Z4 F2340", "G1 G90 Z0 F2340", "正向", "点击被拦截", "请先连接", "已断开"):
            assert term in log
        assert serial.commands == before
        dialog.save_log(str(tmp_path / "absent" / "failed.txt"))
        wait(lambda: "未保存" in dialog.error.text())
    finally:
        dialog.close()
        panel.shutdown()
        panel.close()


def test_native_receive_preserves_fragments_before_decode():
    from collections import deque
    from inkstruct.plotter.qt_connection import N1Serial

    chunks = deque([b"o", b"k\r\n\xff", b"x\n"])
    serial = N1Serial.__new__(N1Serial)
    serial.buffer = bytearray()
    serial.port = SimpleNamespace(bytesAvailable=lambda: len(chunks[0]), readAll=chunks.popleft)
    serial.trace = CommunicationLog()
    assert serial.readline(.5) == "ok"
    assert serial.readline(.5) == "\ufffdx"
    report = serial.trace.render()
    assert all("RX " + repr(raw) in report for raw in (b"o", b"k\r\n\xff", b"x\n"))


def test_export_in_flight_does_not_hold_up_stop(tmp_path, monkeypatch):
    from threading import Event
    from inkstruct.editor.machine_devices import LogExport

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    panel = MachinePanel(None, ports=lambda: [])
    panel.set_workspace(tmp_path)
    dialog = DeviceDialog(panel)
    started, release, done = Event(), Event(), Event()
    def slow_save(self, path, content):
        started.set()
        release.wait(5)
        done.set()
    monkeypatch.setattr(LogExport, "save", slow_save)
    try:
        dialog.save_log(str(tmp_path / "support.txt"))
        assert started.wait(2)
        panel.worker.control = MotionControl()
        panel.busy = "jog"
        panel.stop()
        assert panel.worker.control.stop_requested.is_set() and not done.is_set()
    finally:
        release.set()
        assert done.wait(2)
        panel.busy = None
        dialog.close()
        panel.shutdown()
        panel.close()
