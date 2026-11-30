"""Commission via a relative move before using absolute device coordinates."""
import pytest

from inkstruct.plotter.grbl import (ControlEvidence, GrblLink, MachineError,
                                     MotionControl, PenDrive)
from inkstruct.plotter.physical import WorkArea
from test_plotter_machine import SimulatedGrbl


class ProbeController(SimulatedGrbl):
    def __init__(self, declared, actual):
        super().__init__()
        self.unit_setting = f"$13={declared}"
        self.scale = actual
        self.report = self.raw_report
        self.jog_effect = (1., 0., 0.)
        self.ignore_z = False
        self.jitter_on_lift = 0.
        self.reject_jog = False

    def raw_report(self, state, coords):
        raw = ",".join(f"{float(v)/self.scale:.3f}" for v in coords.split(","))
        if state == 'Run' and any(cmd.startswith(b'$J=') for cmd in self.commands[-2:]):
            state = 'Jog'
        return f"<{state}|MPos:{raw}|Bf:15,512|FS:0,0|WCO:0.000,0.000,0.000>"

    def write_line(self, data):
        if data.startswith(b"$J="):
            self.commands.append(data)
            if self.reject_jog:
                self.responses.append("error:20")
            else:
                assert data == b"$J=G91 G21 X1 F60\n"
                self.position[:] = [a+b for a,b in zip(self.position, self.jog_effect)]
                self.responses.append("ok")
                self.run_reports = 1
            return
        z = self.position[2]
        super().write_line(data)
        if data.startswith(b"G1 Z"):
            if self.ignore_z:
                self.position[2] = z
            if data.startswith(b"G1 Z0 "):
                self.position[1] += self.jitter_on_lift


@pytest.mark.parametrize("declared,actual", [(0, 1.), (1, 25.4), (1, 1.), (0, 25.4)])
@pytest.mark.parametrize("positive", [True, False])
def test_report_scale_evidence_reconnect_and_ordinary_motion(declared, actual, positive):
    serial = ProbeController(declared, actual)
    serial.position[:2] = (12., 24.)
    drive = PenDrive(positive=positive)
    link, control = GrblLink(serial, drive=drive), MotionControl(drive=drive)
    link.connect()
    assert not link.control_verified
    assert set(serial.commands) == {b"?", b"$$\n", b"$I\n"}
    for down in (True, False):
        link.probe_pen(down, control, height=drive.default)
    state = link.probe_units(control)
    assert state.position == pytest.approx((13., 24., 0.), abs=.014)
    assert link.mm_per_report_unit == actual
    assert not any(line.startswith(b"G1 X") for line in serial.commands)
    evidence = ControlEvidence(serial.firmware, link.declared_scale, actual, drive)
    serial.commands.clear()
    reopened = GrblLink(serial, drive=drive)
    assert reopened.connect(evidence).position == state.position
    assert reopened.control_verified and set(serial.commands) == {b"?", b"$$\n", b"$I\n"}
    reopened.jog((1., 0.), None, control)
    assert serial.position[:2] == pytest.approx((14., 24.), abs=.015)
    assert not any(cmd.startswith(b"$J") for cmd in serial.commands)
    serial.unit_setting = f"$13={1-declared}"
    changed = GrblLink(serial, drive=drive)
    changed.connect(evidence)
    assert not changed.control_verified
    serial.unit_setting = f"$13={declared}"
    serial.firmware = "[VER:different:]"
    changed.connect(evidence)
    assert not changed.control_verified


def test_com4_recorded_coordinates_lift_jitter_and_jog():
    # 0.1.163 session 2026-11-30 19:36:44, records 42, 56 and 58.
    # Only the initial/lift readings are captured. Pen-down and the relative
    # jog are simulated extensions, not observations from the physical machine.
    serial = ProbeController(1, 1.)
    serial.firmware = "[VER:1.1f.20240527:]"
    serial.position[:2] = (2.581, -.081)
    link, control = GrblLink(serial), MotionControl()
    assert link.connect().position[:2] == pytest.approx((65.5574, -2.0574))
    link.probe_pen(True, control, height=-1.6)
    serial.jitter_on_lift = .006
    link.probe_pen(False, control, height=-1.6)
    assert link.native_status.position == pytest.approx((2.581, -.075, 0.))
    assert link.probe_units(control).position == pytest.approx((3.581, -.075, 0.))
    assert not any(cmd.startswith(b"G1 X") for cmd in serial.commands)
    link.jog((0., -1.), None, control)
    assert all(b"X3.5810" in cmd for cmd in serial.commands if cmd.startswith(b"G1 X"))
    assert serial.position[:2] == pytest.approx((3.581, -1.075), abs=.008)


def test_ack_without_z_motion_cannot_enable_xy():
    serial = ProbeController(0, 1.)
    serial.ignore_z = True
    link, control = GrblLink(serial), MotionControl()
    link.connect()
    with pytest.raises(ValueError, match="稳定坐标"):
        link.probe_pen(True, control, height=-1.6)
    with pytest.raises(ValueError, match="先在测试纸"):
        link.probe_units(control)
    assert not any(cmd.startswith(b"$J") for cmd in serial.commands)


@pytest.mark.parametrize("failure", ["unsupported", "bad_distance", "range", "stop", "alarm"])
def test_no_absolute_fallback_on_inconclusive_or_failed_probe(failure):
    serial = ProbeController(1, 1.)
    link, control = GrblLink(serial), MotionControl()
    link.connect()
    link.probe_pen(True, control, height=-1.6)
    link.probe_pen(False, control, height=-1.6)
    area = None
    if failure == "unsupported":
        serial.reject_jog = True
    elif failure == "range":
        area = WorkArea(-1., -1., .5, 1.)
    elif failure == "stop":
        control.stop_requested.set()
    elif failure == "alarm":
        serial.responses.append("ALARM:1")
    else:
        serial.jog_effect = (0., 1., 0.)
    with pytest.raises((ValueError, MachineError)):
        link.probe_units(control, area)
    assert link.mm_per_report_unit == 25.4
    assert not any(cmd.startswith(b"G1 X") for cmd in serial.commands)
    if failure in {"range", "stop", "alarm"}:
        assert not any(cmd.startswith(b"$J=") for cmd in serial.commands)


def test_missing_unit_setting_uses_measured_unit_on_next_connect():
    serial = ProbeController(0, 25.4)
    serial.unit_setting = "$12=0.002"
    link, control = GrblLink(serial), MotionControl()
    link.connect(commissioning=True)
    assert link.declared_scale is None
    for down in (True, False):
        link.probe_pen(down, control, height=-1.6)
    link.probe_units(control)
    proof = ControlEvidence(serial.firmware, None, 25.4, link.drive)
    serial.commands.clear()
    other = GrblLink(serial)
    other.connect(proof, commissioning=True)
    assert other.control_verified and other.mm_per_report_unit == 25.4
    assert not any(cmd.startswith((b"$J=", b"G1 ")) for cmd in serial.commands)


@pytest.mark.parametrize("old_calibration", [False, True])
def test_cancel_missing_physical_pen_action_and_reopen_with_verified_device(tmp_path, old_calibration):
    from dataclasses import replace
    from inkstruct.plotter.profiles import DeviceDatum
    from time import monotonic, sleep
    from types import SimpleNamespace
    from PySide6 import QtWidgets
    from inkstruct.editor.machine_initialization import InitializationDialog
    from inkstruct.editor.machine_panel import MachinePanel
    from inkstruct.plotter.profiles import DeviceProfile
    from inkstruct.plotter.qt_connection import N1Worker

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    serial = ProbeController(1, 1.)
    def open_serial(_):
        serial.closed = False
        return serial
    def make_panel():
        p = MachinePanel(None, worker_factory=lambda w: N1Worker(w, serial_factory=open_serial),
                         ports=lambda: [SimpleNamespace(portName=lambda: "SIM", serialNumber=lambda: "test")])
        p.set_workspace(tmp_path)
        return p
    def wait():
        end = monotonic() + 7
        while panel.busy and monotonic() < end:
            app.processEvents()
            sleep(.003)
        app.processEvents()
        assert panel.busy is None, panel.report.text()
    panel = make_panel()
    try:
        profile = DeviceProfile.create("笔控测试", "SIM", "test")
        if old_calibration:
            serial.unit_setting = "$13=0"
            profile = replace(profile, datum=replace(DeviceDatum.create(profile, "停靠点"), boot_mode="zero"))
        panel.save_profile(profile)
        panel.toggle_connection()
        wait()
        assert not panel.submit("device-jog", (1.,0.), None, 2500)
        wizard = InitializationDialog(panel, panel)
        wizard.show()
        wizard.reverse.click()
        assert not wizard.advance.isEnabled()
        assert not any(cmd.startswith((b"G1 ", b"$J=")) for cmd in serial.commands)
        wizard.try_pen.click()
        wait()
        assert serial.position[2] == 4.
        wizard.try_pen.click()
        wait()
        assert serial.position[2] == 0.
        assert not any(cmd.startswith(b"$J=") for cmd in serial.commands)
        wizard.reject()
        assert panel.store.devices()[0].control_evidence is None
        wizard = InitializationDialog(panel, panel)
        wizard.show()
        wizard.reverse.click()
        wizard.up_z.setValue(.6)
        wizard.down_z.setValue(4.5)
        for button in (wizard.try_pen, wizard.try_pen, wizard.advance):
            button.click()
            wait()
        assert wizard.probe_step == "confirm" and panel.store.devices()[0].control_evidence is None
        wizard.advance.click()
        wait()
        assert panel.profile.pen_drive.positive and panel.profile.control_evidence.measured_scale == 1.
        assert panel.profile.datum == profile.datum and not panel.datum_located
        assert wizard.choice.isVisible() and not wizard.height_controls.isVisible()
        wizard.reject()
        # Independent tuning uses only Z and keeps the device calibration.
        serial.commands.clear()
        tuner = InitializationDialog(panel, panel, heights_only=True)
        tuner.show()
        plus = next(button for button in tuner.findChildren(QtWidgets.QPushButton)
                    if button.accessibleName() == "增大落笔 Z 坐标")
        plus.click()
        assert tuner.down_z.value() == 4.6 and serial.commands == []
        tuner.try_pen.click()
        wait()
        assert serial.position[2] == 4.6 and tuner.advance.isEnabled()
        tuner.up_z.setValue(.8)
        tuner.try_pen.click()
        wait()
        assert tuner.advance.isEnabled(), panel.report.text()
        tuner.advance.click()
        wait()
        assert panel.profile.pen_drive.up == .8 and panel.profile.writing_height == 4.6
        assert panel.profile.datum == profile.datum
        assert not any(cmd.startswith((b"$J", b"G1 X")) for cmd in serial.commands)
        # COM4 report: a valid 6/2 draft saves with no previous trial, or
        # directly after a down trial while the toggle offers "试抬笔".
        for test_down in (False, True):
            tuner = InitializationDialog(panel, panel, heights_only=True)
            tuner.show()
            tuner.down_z.setValue(5.9)
            tuner.up_z.setValue(2.)
            tuner.down_z.setValue(6.)
            serial.commands.clear()
            if test_down:
                tuner.try_pen.click()
                wait()
                assert tuner.try_pen.text() == "试抬笔" and serial.position[2] == 6.
            saved_at = list(serial.commands)
            assert saved_at == [] or test_down
            assert tuner.advance.isEnabled()
            tuner.advance.click()
            wait()
            assert tuner.result() == QtWidgets.QDialog.DialogCode.Accepted
            saved = panel.store.devices()[0]
            assert (saved.writing_height, saved.pen_drive.up) == (6., 2.)
            assert saved.control_evidence.measured_scale == 1. and saved.datum == profile.datum
            assert serial.commands == saved_at
        tuner = InitializationDialog(panel, panel, heights_only=True)
        tuner.show()
        tuner.down_z.setValue(1.)
        assert not tuner.advance.isEnabled()
        assert "至少相隔" in tuner.instructions.text()
        tuner.cancel.click()
        assert panel.store.devices()[0].writing_height == 6.
        panel.submit("disconnect")
        wait()
        panel.shutdown()
        panel.close()
        panel = make_panel()
        serial.commands.clear()
        panel.toggle_connection()
        wait()
        assert not panel.needs_control_probe
        assert set(serial.commands) == {b"?", b"$$\n", b"$I\n"}
        assert panel.submit("device-jog", (1.,0.), None, 1200)
        wait()
        assert serial.position == [2., 0., 2.] and panel.worker.drive.positive
    finally:
        panel.shutdown()
        panel.close()


@pytest.mark.parametrize("drive", [PenDrive(up=-.3, down=-1.3), PenDrive(True, up=.7, down=4.2)])
def test_saved_height_across_write_travel_pause_and_parking(drive):
    from inkstruct.plotter.physical import PaperRegistration, WorkArea, position_page
    from test_plotter_machine import page_fixture

    serial = SimulatedGrbl()
    link, control = GrblLink(serial, drive=drive), MotionControl(drive=drive)
    link.connect()
    area = WorkArea(-5, -5, 100, 100)
    page = position_page(page_fixture(), PaperRegistration((10, 20)))
    def heights():
        return [float(line.split()[1][1:]) for line in serial.commands if line.startswith(b"G1 Z")]
    for dry in (True, False):
        serial.commands.clear()
        link.run_page(page, area, control, dry_run=dry)
        assert set(heights()) == ({drive.up} if dry else {drive.up, drive.default})
        assert heights()[-1] == drive.up
    state = link.set_pen(True, None, control)
    assert control.request_idle_pause(drive.up)
    link.pen_state = lambda status: control.resume_idle() if status.position[2] == drive.up else None
    serial.commands.clear()
    link.manual_at_rest(state, control)
    assert heights() == [drive.up, drive.default]
    serial.commands.clear()
    end, parked = link.park_interrupted_page(state, control, area, (0, 0), 2500)
    assert parked and end.position == (0., 0., drive.up)
    assert set(heights()) == {drive.up}
    assert link.confirm_datum_position(control).position == end.position
