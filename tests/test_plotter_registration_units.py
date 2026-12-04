"""Registering an additional device and normalizing GRBL status units."""
from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace

import pytest
from PySide6 import QtCore, QtWidgets

from inkstruct.editor.machine_devices import AddDeviceDialog, DeviceDialog
from inkstruct.editor.machine_panel import MachinePanel
from inkstruct.plotter.communication import CommunicationLog
from inkstruct.plotter.docking import idle_checkpoint, restored_frame
from inkstruct.plotter.grbl import GrblLink, MachineError, MotionControl, PenDrive
from inkstruct.plotter.physical import WorkArea
from inkstruct.plotter.qt_connection import N1Worker
from test_dock_registration import device
from test_plotter_machine import SimulatedGrbl


@pytest.mark.parametrize("source", ["MPos", "WPos"])
@pytest.mark.parametrize("settings,scale", [("$13=1", 25.4), ("$13=0", 1.)])
def test_report_units_through_connection_pen_travel_limits_and_recovery(source, settings, scale):
    serial = SimulatedGrbl()
    serial.unit_setting = settings
    serial.position[:] = (25.4, 50.8, 0.)
    native_offset = [.5, -.25, 0.]
    count = 0
    def report(state, _):
        nonlocal count
        count += 1
        coords = [mm / scale for mm in serial.position]
        if source == "MPos":
            coords = [v + off for v, off in zip(coords, native_offset)]
        def vector(values):
            return ",".join(f"{v:.5f}" for v in values)
        # Initial WCO arrives before $$, then intermittently during the operation.
        wco = "|WCO:" + vector(native_offset) if count % 5 == 1 else ""
        return f"<{state}|{source}:{vector(coords)}{wco}|FS:0,0>"
    serial.report = report
    log = CommunicationLog()
    link = GrblLink(serial, trace=log)
    control = MotionControl()
    initial = link.connect()
    assert initial.position == pytest.approx((25.4, 50.8, 0.))
    assert initial.offset == pytest.approx(tuple(v * scale for v in native_offset))
    assert "每单位" in log.render() and set(serial.commands) == {b"?", b"$$\n", b"$I\n"}
    profile = device()
    proof = idle_checkpoint(profile, (5., 6.), initial)
    assert restored_frame(profile, proof, link.require_idle()) == (5., 6.)
    assert link.set_pen(True, None, control).position[2] == pytest.approx(-1.6, abs=.001)
    assert b"G1 Z-1.6 F5000\n" in serial.commands
    assert link.set_pen(False, None, control).position[2] == 0
    area = WorkArea(0, 0, 30, 60)
    final = link.jog((1., 0.), area, control)
    assert final.position == pytest.approx((26.4, 50.8, 0), abs=.001)
    assert b"G1 X26.4000 Y50.8000 F2500\n" in serial.commands
    assert b"G21 G90 G94\n" in serial.commands
    start = len(serial.commands)
    with pytest.raises(ValueError, match="工作范围"):
        link.jog((5., 0.), area, control)
    assert not any(c.startswith(b"G") for c in serial.commands[start:])
    native_offset[0] += 1.
    with pytest.raises(MachineError, match="偏置已变化"):
        for _ in range(5):
            link.status()


def test_inches_four_axis_and_offset_first_seen_late():
    serial = SimulatedGrbl()
    serial.unit_setting = "$13=1.000 (report inches, bool)"
    reports = iter(("<Idle|WPos:1,2,9,.25>", "<Idle|WPos:1,2,9,.25>"))
    serial.report = lambda *_: next(reports, "<Idle|MPos:2,3,9,.5|WCO:1,1,9,.25>")
    state = GrblLink(serial, drive=PenDrive(last_axis=True)).connect()
    assert state.position == pytest.approx((25.4, 50.8, 6.35))
    assert state.offset == pytest.approx((25.4, 25.4, 6.35))


def test_ambiguous_settings_do_not_authorize_motion():
    serial = SimulatedGrbl()
    def duplicate(cmd):
        if cmd == b"$$\n":
            serial.responses.appendleft("$13=1")
    serial.on_write = duplicate
    with pytest.raises(MachineError, match=r"\$13"):
        GrblLink(serial).connect()
    assert set(serial.commands) == {b"?", b"$$\n"}


def test_qt_register_during_motion_preserves_active_session_and_stop(tmp_path):
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    first = device()
    def port(name, uid):
        return SimpleNamespace(portName=lambda: name, serialNumber=lambda: uid, description=lambda: "USB Serial")
    serial = SimulatedGrbl()
    opened = []
    def open_serial(name):
        opened.append(name)
        return serial
    panel = MachinePanel(None, ports=lambda: [port(first.port,first.serial), port("COM4","")],
                         worker_factory=lambda p: N1Worker(p, serial_factory=open_serial))
    panel.set_workspace(tmp_path)
    first = serial.verified_profile(first)
    panel.save_profile(first)
    panel.confirm = lambda *_: True
    serial.position[:] = (12., 15., 0.)
    entered, release = Event(), Event()
    def wait_for(condition):
        until = monotonic() + 8
        while not condition() and monotonic() < until:
            app.processEvents()
            sleep(.003)
        assert condition(), panel.report.text()
    def during_motion(command):
        if command.startswith(b"G1 X") and not entered.is_set():
            entered.set()
            release.wait(8)
    try:
        panel.toggle_connection()
        wait_for(lambda: panel.busy is None and panel.device is not None)
        panel._set_frame((0., 0.))
        active = panel.connection_id, panel.frame, panel.device
        serial.on_write = during_motion
        assert panel.submit("device-jog", (1., 0.), None, first.feed)
        wait_for(entered.is_set)
        panel.manage_devices.click()
        manager = panel.findChild(DeviceDialog)
        assert manager and manager.isVisible() and manager.add_button.isEnabled()
        assert not manager.remove_button.isEnabled()
        manager.add_button.click()
        dialog = manager.findChild(AddDeviceDialog)
        assert dialog.isVisible() and not dialog.isModal() and manager.stop.isEnabled()
        dialog.ports.setCurrentItem(dialog.ports.topLevelItem(1).child(1))
        commands = list(serial.commands)
        dialog.buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).click()
        assert serial.commands == commands and opened == [first.port]
        assert panel.profile == first and (panel.connection_id, panel.frame, panel.device) == active
        assert panel.store.read()["selected"] == first.id and len(panel.store.devices()) == 2
        assert manager.devices.count() == 2 and not manager.devices.isEnabled()
        assert not panel.select_profile(panel.profiles[-1].id)
        manager.stop.click()
        assert panel.worker.control.stop_requested.is_set()
        release.set()
        wait_for(lambda: panel.busy is None)
        assert manager.add_button.isEnabled() and panel.worker.retained_port == first.port
        assert not panel.select_profile(panel.profiles[-1].id)
        assert panel.submit("disconnect")
        wait_for(lambda: panel.busy is None and panel.worker.retained_port is None)
        assert panel.select_profile(panel.profiles[-1].id) and panel.profile.port == "COM4"
        assert manager.devices.currentItem().text().endswith("COM4")
        panel.shutdown()
        assert not manager.isVisible()
    finally:
        release.set()
        if not panel.closing:
            panel.shutdown()
        panel.close()
