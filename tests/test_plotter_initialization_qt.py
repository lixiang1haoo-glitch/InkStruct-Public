"""Exercise commissioning through the modal Windows/Qt device-management controls."""
import os
from time import monotonic, sleep
from math import dist
from types import SimpleNamespace

import pytest


@pytest.mark.parametrize("startup_moves,machine_only,kenjoy,corexy", [
    (False, False, False, False), (True, False, False, False), (False, True, False, False),
    (False, True, True, False), (False, False, False, True),
])
def test_guided_initialization_and_exclusive_axis_trial(tmp_path, startup_moves, machine_only, kenjoy, corexy, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtCore, QtWidgets
    from inkstruct.editor.machine_devices import DeviceDialog
    from inkstruct.editor.machine_initialization import InitializationDialog
    from inkstruct.editor.machine_panel import MachinePanel
    from dataclasses import replace
    from inkstruct.plotter.grbl import CARTESIAN_REPORT, COREXY_MOTOR_REPORT, GrblLink, PenDrive
    from inkstruct.plotter.profiles import DeviceProfile
    from inkstruct.plotter.qt_connection import N1Worker
    from test_plotter_machine import CoreXYGrbl, MachinePositionGrbl, SimulatedGrbl

    if os.name == "nt" and not machine_only:
        def legacy_motion(*_args, **_kwargs):
            raise AssertionError("Windows commissioning must use the OpenInk transport")
        for name in ("send_xy_packet", "raised_path", "run_page"):
            monkeypatch.setattr(GrblLink, name, legacy_motion)

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    port = SimpleNamespace(portName=lambda: "SIM", serialNumber=lambda: "wizard")
    if kenjoy:
        from test_plotter_handshake_recovery import KenjoyConnectionReplay
        controller = KenjoyConnectionReplay(needs_reset=True)
        monkeypatch.setattr("inkstruct.plotter.grbl.KENJOY_STABLE_SECONDS", .05)
    elif corexy:
        controller = CoreXYGrbl()
    else:
        controller = MachinePositionGrbl() if machine_only else SimulatedGrbl()
    controller.idle_delay = 42
    origin = (12., 18.)
    expected_dock = origin
    controller.position[:2] = origin
    def connect(_port):
        controller.closed = False
        return controller

    panel = MachinePanel(None, worker_factory=lambda parent: N1Worker(parent, serial_factory=connect),
                         ports=lambda: [port])
    panel.set_workspace(tmp_path)
    profile = DeviceProfile.create("模拟设备", "SIM", "wizard")
    panel.save_profile(replace(profile, pen_drive=PenDrive(positive=not startup_moves)))
    panel.confirm = lambda *_: True
    operations = []
    panel.worker.succeeded.connect(lambda kind, _state: operations.append(kind))
    manager = DeviceDialog(panel)
    manager.show()

    def wait():
        end = monotonic() + 12
        while panel.busy and monotonic() < end:
            app.processEvents()
            sleep(.002)
        assert panel.busy is None, panel.report.text()
        app.processEvents()

    def visit(interact, *, button=None):
        errors = []
        def drive():
            wizard = app.activeModalWidget()
            try:
                assert isinstance(wizard, InitializationDialog)
                interact(wizard)
            except Exception as error:
                errors.append(error)
                if wizard:
                    wait()
                    wizard.reject()
        QtCore.QTimer.singleShot(0, drive)
        (button or manager.datum_register).click()
        if errors:
            raise errors[0]

    def no_trial():
        before = list(controller.commands)
        assert not panel.submit("axis-trial", panel.profile.axes, panel.profile.feed)
        assert controller.commands == before
        assert all(b.text() != "试画 X/Y" for b in manager.findChildren(QtWidgets.QPushButton)
                   if b.isVisible())

    def commission(w):
        nonlocal expected_dock
        before = len(controller.commands)
        assert w.nudge.isVisible() and not w.trial_button.isVisible()
        assert not w.nudge.buttons[(0, 1)].isEnabled() and not w.lower_pen.isEnabled()
        def check_xy_controls():
            assert not w.z_step.isEnabled() and not w.z_feed.isEnabled()
            assert all(not b.isVisible() for b in (
                w.z_step, w.z_feed, w.z_up, w.z_down, w.raise_pen, w.lower_pen))
            assert w.stop.isVisible()
            if not panel.startup_pending:
                assert "试动前请确认笔尖已离纸" in w.instructions.text()
        check_xy_controls()
        assert w.guidance.target is (w.advance if startup_moves else w.nudge.buttons[(1, 0)])
        assert w.advance.isEnabled() == startup_moves
        def act(button):
            assert button.isEnabled(), (button.text(), w.instructions.text(), panel.report.text())
            button.click()
            wait()
            assert not w.fault, w.fault
        if startup_moves:
            assert not w.nudge.buttons[(1, 0)].isEnabled()
            assert not w.z_up.isEnabled()
            act(w.advance)
            assert set(controller.commands[before:]) <= {b"?"}
            check_xy_controls()
        act(w.nudge.buttons[(1, 0)])
        assert w.guidance.target is w.advance
        assert controller.commands[before:].count(b"$J=G91 G21 X1 F60\n") == 1
        assert panel.profile.control_evidence is None
        if corexy:
            assert panel.needs_control_probe and panel.setup_profile.control_evidence is None
        act(w.advance)
        check_xy_controls()
        act(w.nudge.buttons[(0, 1)])
        assert not panel.needs_control_probe
        if corexy:
            assert controller.commands[before:].count(b"$J=G91 G21 Y1 F60\n") == 1
            assert panel.device.position == (13., 19., 0.)
            assert panel.device.offset == (0., 0., 8.)
        act(w.opposite)
        assert not w.advance.isEnabled()
        act(w.nudge.buttons[(0, 1)])
        assert controller.position[1] == origin[1]
        check_xy_controls()
        act(w.advance)
        assert w.z_step.isEnabled() and w.z_feed.isEnabled() and not w.z_down.isEnabled()
        assert all(b.isVisible() for b in (w.z_step, w.z_feed, w.z_up, w.stop))
        assert all(not b.isVisible() for b in (w.z_down, w.raise_pen, w.lower_pen))
        if startup_moves:
            w.z_feed.setValue(10000)
        assert w.z_feed.speed() == (10000 if startup_moves else None)
        assert w.guidance.target is w.z_up
        assert w.z_step.currentData() == .1
        step = .5 if startup_moves else 1.
        w.z_step.setCurrentIndex(w.z_step.findData(step))
        act(w.z_up)
        assert controller.position[2] == (step if startup_moves else -step)
        act(w.opposite)
        before_z = len(controller.commands)
        act(w.z_up)
        manual_feed = 10000 if startup_moves else 5000
        prefix = b"G1 G90 Z" if os.name == "nt" else b"G1 Z"
        command = f"0 F{manual_feed}\n".encode()
        if machine_only:
            assert b"G1 G21 G91 G94 Z1.0000 F5000\n" in controller.commands[before_z:]
        else:
            assert prefix + command in controller.commands[before_z:]
        act(w.advance)
        assert "2 / 4" in w.heading.text()
        assert all(b.isVisible() for b in (w.z_step, w.z_feed, w.z_up, w.z_down, w.raise_pen, w.lower_pen, w.stop))
        assert w.z_step.currentData() == step
        w.z_step.setCurrentIndex(w.z_step.findData(.1))
        act(w.remember_up)
        act(w.z_down)
        act(w.remember_down)
        act(w.raise_pen)
        assert not w.lower_pen.isHidden()
        act(w.lower_pen)
        act(w.line)
        assert w.down == pytest.approx(.1 if startup_moves else -.1)
        assert w.up == 0.
        act(w.advance)
        before_back = len(controller.commands)
        act(w.back)
        act(w.back)
        assert w.advance.text() == "继续调整笔高"
        act(w.advance)
        assert w.up == 0. and w.down == pytest.approx(.1 if startup_moves else -.1)
        act(w.advance)
        assert w.stage == "dock" and len(controller.commands) == before_back
        assert w.dock_diagram.isVisible() and w.dock_diagram.accessibleName() == "示意图"
        assert "笔架停放的位置" in w.heading.text() and "右侧方向键" in w.instructions.text()
        assert w.dock_state.text() == "笔尖已离纸 · 设备已停稳"
        assert w.nudge.parentWidget() is w.dock_state.parentWidget()
        assert w.nudge.mapTo(w, QtCore.QPoint()).x() > w.dock_diagram.mapTo(w, QtCore.QPoint()).x()
        assert w.z_feed_row.isHidden() and w.lower_pen.isHidden() and "Z " not in w.position.text()
        # Return from the three-millimetre line and one-millimetre unit probe.
        for _ in range(4):
            act(w.nudge.buttons[(-1, 0)])
        assert controller.position[:2] == list(origin)
        operations.clear()
        w.advance.click()
        assert "正在读取" in w.heading.text()
        wait()
        assert operations == ["position-datum"]
        assert panel.dock_trial.origin == origin
        assert "停靠点已确认" in w.heading.text()
        assert w.trial_button.isVisible()
        assert w.dock_diagram.isHidden() and w.z_feed_row.isVisible()
        assert not w.advance.isEnabled()
        w.nudge.buttons[(0, 1)].click()
        wait()
        assert controller.position[:2] == [origin[0], origin[1] - 1]
        before = len(controller.commands)
        hint = "右和向下各有 100 mm"
        assert hint in w.instructions.text()
        confirmations = []
        def decline(_title, message):
            confirmations.append(message)
            return False
        panel.confirm = decline
        w.trial_button.click()
        assert len(confirmations) == 1 and "右方和下方各 100 mm" in confirmations[0]
        assert len(controller.commands) == before and not w.advance.isEnabled()
        panel.confirm = lambda *_: True
        w.trial_button.click()
        assert w.stop.isVisible()
        assert not w.close()
        wait()
        assert w.advance.isEnabled()
        down = .1 if startup_moves else -.1
        if machine_only:
            drawing = [(start, end) for cmd, start, end in controller.motion if b" X" in cmd and start[2] == -.1]
            assert any(dist(end, (12., -33., -.1)) < .001 for _start, end in drawing), drawing
            assert any(dist(start, (62., 17., -.1)) < .001 for start, _end in drawing), drawing
        elif os.name == "nt":
            speed = 10000 if startup_moves else 5000
            heights = [float(command.split()[2][1:]) for command in controller.commands[before:]
                       if command.startswith(b"G1 G90 Z") and command.endswith(f" F{speed}\n".encode())]
            assert any(height == pytest.approx(down) for height in heights)
            assert b"G1 X62.0000 Y17.0000 F5000\n" in controller.commands[before:]
            assert b"G1 X12.0000 Y-33.0000 F5000\n" in controller.commands[before:]
        else:
            assert any(cmd.startswith(f"G1 Z{down:g}".encode()) for cmd in controller.commands[before:])
        w.scales[0].setValue(40)
        before_back = len(controller.commands)
        act(w.back)
        assert not w.trial_button.isVisible() and w.advance.text() == "继续校准 X/Y"
        act(w.advance)
        assert w.advance.isEnabled() and w.scales[0].value() == 40
        assert controller.commands[before_back:] == []
        if startup_moves:
            act(w.back)
            act(w.nudge.buttons[(1, 0)])
            assert panel.dock_trial is None
            assert w.advance.text() == "确认当前位置，继续 X/Y 校准"
            expected_dock = tuple(controller.position[:2])
            assert expected_dock != origin
            act(w.advance)
            assert panel.dock_trial.origin == expected_dock and not w.advance.isEnabled()
            act(w.trial_button)
            w.scales[0].setValue(40)
        w.advance.click()
        wait()
        assert w.result() == QtWidgets.QDialog.DialogCode.Accepted

    try:
        controller.run_reports = int(startup_moves)
        manager.link.click()
        wait()
        if kenjoy:
            assert controller.line_changes == controller.resets == 1
        no_trial()
        visit(commission)
        no_trial()
        assert panel.datum_located and not panel.profile.axes.swap and panel.profile.axes.mirror_y
        assert panel.profile.axes.x_scale == 1.25 and not panel.profile.axes.mirror_x
        assert panel.profile.control_evidence.drive == panel.profile.pen_drive
        assert panel.profile.control_evidence.coordinate_space == ("machine" if machine_only else "work")
        assert panel.profile.control_evidence.xy_report == (COREXY_MOTOR_REPORT if corexy else CARTESIAN_REPORT)
        if corexy:
            assert panel.store.devices()[0].control_evidence.xy_report == COREXY_MOTOR_REPORT
        if machine_only:
            assert panel.device.offset is None and panel.can_reset_dock
        assert panel.store.devices()[0].writing_z_feed == (10000 if startup_moves else None)
        datum = panel.profile.datum
        assert not datum.restart_positions
        assert datum.boot_mode == ("moving" if startup_moves else "manual")
        assert not any("重启" in b.text() for b in manager.findChildren(QtWidgets.QPushButton))
        assert panel.frame == expected_dock
        def reinitialize(w):
            assert w.direction_box.isVisible() and "核对方向" in w.heading.text()
            assert not any("试落笔" in b.text() or "保存笔高" in b.text()
                           for b in w.findChildren(QtWidgets.QPushButton))
            w.cancel.click()
        visit(reinitialize)
        assert panel.datum_located and panel.profile.datum == datum
        def adjust_height(w):
            assert "调整落笔和抬笔" in w.heading.text()
            assert w.lower_pen.isEnabled() and w.raise_pen.isEnabled()
            w.numeric.click()
            w.value_z.setText("10.50" if w.positive else "-1.570")
            assert abs(controller.position[2]) < .01
            w.numeric_box.findChild(QtWidgets.QPushButton).click()
            wait()
            before_z = len(controller.commands)
            w.z_down.click()
            wait()
            target = 10.6 if w.positive else -1.67
            expected_feed = panel.profile.writing_z_feed or (300 if w.positive else 5000)
            assert controller.position[2] == target
            command_prefix = b"G1 G90 Z" if os.name == "nt" else b"G1 Z"
            if machine_only:
                assert f"G1 G21 G91 G94 Z-0.1000 F{expected_feed}\n".encode() in controller.commands[before_z:]
            else:
                assert command_prefix + f"{target:g} F{expected_feed}\n".encode() in controller.commands[before_z:]
            w.remember_down.click()
            wait()
            w.line.click()
            wait()
            assert not w.fault and controller.position[2] == w.up
            w.raise_pen.click()
            wait()
            w.advance.click()
        visit(adjust_height, button=manager.adjust_height)
        assert panel.store.devices()[0].datum == datum and panel.profile.writing_height == (10.6 if panel.profile.pen_drive.positive else -1.67)
        def check_directions(w):
            assert w.direction_box.isVisible()
            w.nudge.buttons[(1, 0)].click()
            wait()
            w.opposite.click()
            w.cancel.click()
        visit(check_directions, button=manager.check_directions)
        assert panel.profile.axes == datum.axes and panel.profile.control_evidence.drive == panel.profile.pen_drive
        no_trial()
    finally:
        manager.close()
        panel.shutdown()
        panel.close()


@pytest.mark.parametrize("stop_at", ["before_corner", "at_corner"])
def test_stop_axis_trial_at_or_before_corner(tmp_path, stop_at):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtWidgets
    from inkstruct.plotter.grbl import GrblLink
    from inkstruct.plotter.physical import WorkArea
    from inkstruct.plotter.profiles import DeviceAxes
    from inkstruct.plotter.qt_connection import N1Worker
    from test_plotter_machine import SimulatedGrbl

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    serial = SimulatedGrbl()
    serial.position[:] = (12., 18., 0.)
    worker = N1Worker(None, serial_factory=lambda _port: serial)
    results, failures = [], []
    worker.succeeded.connect(lambda kind, state: results.append((kind, state)))
    worker.failed.connect(lambda kind, detail, lost: failures.append((kind, detail, lost)))

    def wait_until(done):
        deadline = monotonic() + 12
        while not done() and monotonic() < deadline:
            app.processEvents()
            sleep(.002)
        assert done()

    worker.submit("connect", "SIM")
    worker.start()
    try:
        wait_until(lambda: results or failures)
        assert not failures and results[0][0] == "connect"
        corner = (GrblLink.xy_command((12, 18), 2500) + "\n").encode()
        interrupted = []

        def stop_on_corner(state, xyz):
            if not interrupted and state == "Idle" and xyz == "12.0,18.0,-1.6":
                interrupted.append(True)
                worker.control.stop_requested.set()
            return f"<{state}|WPos:{xyz}|WCO:0,0,0>"

        def stop_on_x(line):
            if not interrupted and line == corner and serial.position[2] == -1.6:
                # Simulate a Stop while the X leg is in flight. A native leg is
                # sent as one command so there may be no intermediate G-code.
                serial.position[0] = 37.
                interrupted.append(True)
                worker.control.stop_requested.set()

        if stop_at == "before_corner":
            serial.on_write = stop_on_x
        else:
            serial.report = stop_on_corner
        area = WorkArea(0, 0, 100, 100)
        worker.submit("axis-trial", DeviceAxes(), area, 2500, area, -1.6, 5000)
        wait_until(lambda: failures or len(results) > 1)
        assert interrupted and all(kind != "axis-trial" for kind, _ in results)
        assert failures[0][0] == "axis-trial" and "停止" in failures[0][1]
        assert b"!" in serial.commands and not serial.closed
        assert not any(line.startswith(b"G1 X") and line.split()[2] != b"Y18.0000"
                       for line in serial.commands)
    finally:
        worker.shutdown()
        assert worker.wait(5000)



@pytest.mark.parametrize("route", ["save", "cancel", "previously-held", "lost", "permanent-switch", "close"])
def test_stepper_hold_qt_controls(tmp_path, monkeypatch, route):
    from PySide6 import QtCore, QtWidgets
    from PySide6.QtTest import QTest
    from inkstruct.editor.machine_devices import DeviceDialog
    from inkstruct.editor.machine_initialization import InitializationDialog
    from inkstruct.editor.machine_panel import MachinePanel
    from inkstruct.plotter.profiles import DeviceProfile, PlotterProfiles
    from inkstruct.plotter.qt_connection import N1Worker
    from test_plotter_machine import SimulatedGrbl

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    serial = SimulatedGrbl()
    original_delay = 0 if route == "cancel" else 37
    serial.idle_delay = 255 if route == "previously-held" else original_delay

    def connect(_port):
        serial.closed = False
        return serial

    def writes():
        return [c for c in serial.commands if c.startswith(b"$1=")]

    port = SimpleNamespace(portName=lambda: "SIM", serialNumber=lambda: "stepper")
    panel = MachinePanel(None, worker_factory=lambda parent: N1Worker(parent, serial_factory=connect),
                         ports=lambda: [port])
    panel.set_workspace(tmp_path)
    panel.save_profile(serial.verified_profile(DeviceProfile.create("模拟设备", "SIM", "stepper")))
    panel.confirm = lambda *_: True
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning", lambda *_: None)
    manager = DeviceDialog(panel)
    manager.show()

    def wait():
        deadline = monotonic() + 12
        while panel.busy:
            app.processEvents()
            sleep(.002)
            assert monotonic() < deadline, panel.report.text()
        app.processEvents()

    def click(button):
        assert button.isVisible() and button.isEnabled(), button.text()
        if isinstance(button, QtWidgets.QCheckBox):
            QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton,
                             pos=QtCore.QPoint(10, button.height() // 2))
        else:
            QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
        wait()

    try:
        click(manager.link)
        assert manager.datum_register.text() == "开始初始化…"
        assert manager.datum_register.property("inkRole") == "primary"
        assert not manager.adjust_height.isVisible() and not manager.check_directions.isVisible()
        assert writes() == []
        if route == "close":
            before = serial.commands.copy()
            for close in (lambda: manager.findChild(QtWidgets.QDialogButtonBox).button(
                    QtWidgets.QDialogButtonBox.StandardButton.Close).click(), manager.close,
                    lambda: QTest.keyClick(manager, QtCore.Qt.Key.Key_Escape)):
                manager.show()
                app.processEvents()
                panel.busy = "write"
                manager.refresh()
                assert not manager.link.isEnabled() and not manager.stepper_hold.isEnabled()
                close()
                assert manager.isHidden() and panel.busy == "write" and panel.device
            assert serial.commands == before
            panel.busy = None
            return
        if route == "permanent-switch":
            click(manager.stepper_hold)
            assert panel.stepper_idle_delay == 255 and manager.stepper_hold.isChecked()
            assert panel.pending_stepper_restore is None
            click(manager.stepper_hold)
            assert panel.stepper_idle_delay == original_delay and not manager.stepper_hold.isChecked()
            assert writes() == [b"$1=255\n", b"$1=37\n"]
            return
        wizard = InitializationDialog(panel, manager, section="heights")
        wizard.show()
        click(wizard.spring_hold)
        if route == "previously-held":
            click(wizard.cancel)
            assert writes() == [] and serial.idle_delay == 255
            return
        assert writes() == [b"$1=255\n"]
        assert PlotterProfiles(tmp_path).stepper_record(panel.profile)["pending"] == original_delay
        assert panel.stepper_motion_blocker
        if route == "save":
            click(wizard.remember_up)
            click(wizard.z_down)
            click(wizard.remember_down)
            click(wizard.advance)
            assert wizard.released_calibration and serial.position[2] == 0
            assert writes() == [b"$1=255\n", b"$1=37\n"]
            click(wizard.advance)
            assert not wizard.isVisible() and panel.profile.z_hold_required
            assert panel.stepper_motion_blocker
        elif route == "lost":
            def lost(command):
                if command == b"$1=37\n":
                    serial.idle_delay = 255  # The controller did not accept the write.
                    serial.unavailable = True
                    raise OSError("USB lost during restore")
            serial.on_write = lost
            click(wizard.cancel)
            assert panel.device is None and panel.pending_stepper_restore == 37
            click(wizard.cancel)
            assert not wizard.isVisible()
            assert PlotterProfiles(tmp_path).stepper_record(panel.profile)["pending"] == 37
            assert manager.restore_stepper.isVisible() and not manager.restore_stepper.isEnabled()
            assert "$1=37" in manager.stepper_status.text()
            serial.unavailable = False
            serial.on_write = lambda _command: None
            previous_writes = writes()
            click(manager.link)
            assert panel.device is not None and serial.idle_delay == 255, (panel.report.text(), serial.commands[-12:])
            assert writes() == previous_writes and manager.restore_stepper.isEnabled()
            click(manager.restore_stepper)
            assert serial.idle_delay == 37 and panel.pending_stepper_restore is None
            assert writes() == previous_writes + [b"$1=37\n"]
            return
        else:
            click(wizard.cancel)
            assert not wizard.isVisible() and not panel.profile.z_hold_required
            assert writes() == [b"$1=255\n", b"$1=0\n"]
        assert panel.pending_stepper_restore is None
        assert serial.idle_delay == original_delay
    finally:
        if panel.busy == "write":
            panel.busy = None
        panel.shutdown()
        panel.close()
