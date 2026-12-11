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
    serial.position[1] += .006
    link.require_idle(control)
    assert link.native_status.position == pytest.approx((2.581, -.075, 0.))
    assert link.probe_units(control).position == pytest.approx((3.581, -.075, 0.))
    assert not any(cmd.startswith(b"G1 X") for cmd in serial.commands)
    link.jog((0., -1.), None, control)
    assert all(b"X3.5810" in cmd for cmd in serial.commands if cmd.startswith(b"G1 X"))
    assert serial.position[:2] == pytest.approx((3.581, -1.075), abs=.008)


def test_pen_down_cannot_start_unit_probe():
    serial = ProbeController(0, 1.)
    serial.position[2] = -1.6
    link, control = GrblLink(serial), MotionControl()
    link.connect()
    with pytest.raises(ValueError, match="先抬笔"):
        link.probe_units(control)
    assert not any(cmd.startswith((b"$J", b"G1 ")) for cmd in serial.commands)


@pytest.mark.parametrize("failure", ["unsupported", "bad_distance", "range", "stop", "alarm"])
def test_no_absolute_fallback_on_inconclusive_or_failed_probe(failure):
    serial = ProbeController(1, 1.)
    link, control = GrblLink(serial), MotionControl()
    link.connect()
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
    link.probe_units(control)
    proof = ControlEvidence(serial.firmware, None, 25.4, link.drive)
    serial.commands.clear()
    other = GrblLink(serial)
    other.connect(proof, commissioning=True)
    assert other.control_verified and other.mm_per_report_unit == 25.4
    assert not any(cmd.startswith((b"$J=", b"G1 ")) for cmd in serial.commands)


@pytest.mark.parametrize("old_calibration", [False, True])
def test_unit_probe_cancellation_and_reopen_without_pen_calibration(tmp_path, old_calibration):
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
        profile = replace(profile, pen_drive=PenDrive(True), pen_heights=(("old", 4.5),),
                          active_pen="old", writing_z_feed=2340)
        if old_calibration:
            serial.unit_setting = "$13=0"
            profile = replace(profile, datum=replace(DeviceDatum.create(profile, "停靠点"), boot_mode="zero"))
        panel.save_profile(profile)
        panel.toggle_connection()
        wait()
        assert not panel.submit("device-jog", (1.,0.), None, 2500)
        wizard = InitializationDialog(panel, panel)
        wizard.show()
        assert "核对方向" in wizard.heading.text()
        assert not any(cmd.startswith((b"G1 ", b"$J=")) for cmd in serial.commands)
        wizard.cancel.click()
        assert panel.store.devices()[0].control_evidence is None
        wizard = InitializationDialog(panel, panel)
        wizard.show()
        wizard.nudge.buttons[(1, 0)].click()
        wait()
        saved = panel.setup_profile
        assert saved.control_evidence.measured_scale == 1.
        assert saved.pen_drive == profile.pen_drive
        assert (saved.active_pen, saved.writing_height, saved.job_z_feed) == ("old", 4.5, 2340)
        assert panel.profile.datum == profile.datum and wizard.observed and not panel.datum_located
        assert not any(cmd.startswith(b"G1 ") for cmd in serial.commands)
        wizard.cancel.click()
        panel.submit("disconnect")
        wait()
        panel.shutdown()
        panel.close()
        panel = make_panel()
        serial.commands.clear()
        panel.toggle_connection()
        wait()
        assert panel.needs_control_probe
        assert set(serial.commands) == {b"?", b"$$\n", b"$I\n"}
        assert not panel.submit("device-jog", (1.,0.), None, 1200)
        assert serial.position == [1., 0., 0.] and panel.worker.drive.positive
    finally:
        panel.shutdown()
        panel.close()


@pytest.mark.parametrize("drive", [PenDrive(up=-.3, down=-1.3), PenDrive(True, up=.7, down=4.2),
                                   PenDrive(up=-1.57, down=-1.67), PenDrive(True, up=12., down=12.4)])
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


@pytest.mark.parametrize("report_machine_position", [True, False])
def test_corexy_reconnect_uses_fresh_offset_and_cartesian_motion(report_machine_position):
    from inkstruct.plotter.grbl import COREXY_MOTOR_REPORT
    from inkstruct.plotter.openink import SerialJob
    from test_plotter_machine import CoreXYGrbl

    serial = CoreXYGrbl()
    serial.report_machine_position = report_machine_position
    serial.position[:] = (15., 5., 4.)
    drive = PenDrive(True, up=4., down=5.)
    evidence = ControlEvidence(serial.firmware, 1., 1., drive, xy_report=COREXY_MOTOR_REPORT)
    link, control = GrblLink(serial, drive=drive), MotionControl(drive=drive)
    assert link.connect(evidence, confirm_stable=True).position == (15., 5., 4.)
    assert link.control_verified and not any(c.startswith((b"$J=", b"G1 ")) for c in serial.commands)
    session = SerialJob(link, control, None, 0, None)
    session.receive_line(serial.motor_report("Idle", "15,5,4"))
    assert b"WPos:15.0,5.0,4.0" in session.rx
    link.move_to((17., 6.), WorkArea(0, 0, 20, 20), control, feed=2500)
    assert serial.position == [17., 6., 4.]
    assert any(b"X17.0000 Y6.0000" in command for command in serial.commands)
    commands = len(serial.commands)
    serial.offset = (1., 0., 8.)
    with pytest.raises(MachineError, match="非零"):
        link.move_to((18., 6.), None, control, feed=2500)
    assert set(serial.commands[commands:]) <= {b"?"}


@pytest.mark.parametrize("fault", ["wrong_y", "changed_reference"])
def test_corexy_requires_independent_and_consistent_second_axis(fault):
    from inkstruct.plotter.qt_connection import N1Worker
    from test_plotter_machine import CoreXYGrbl

    serial = CoreXYGrbl()
    serial.position[:] = (15., 5., 0.)
    link, control = GrblLink(serial), MotionControl()
    link.connect(commissioning=True)
    worker = N1Worker()
    worker.needs_probe = True
    assert worker.probe_coordinates(link, control, None, True, (1., 0.)).position == (16., 5., 0.)
    assert worker.measured_control is None and worker.needs_probe
    serial.commands.clear()
    serial.bad_y = fault == "wrong_y"
    if fault == "changed_reference":
        serial.offset = (0., 0., 7.)
    with pytest.raises(MachineError):
        worker.probe_coordinates(link, control, None, True, (0., 1.))
    assert worker.measured_control is None and worker.needs_probe
    assert not any(c.startswith(b"G1 ") for c in serial.commands)
    if fault == "changed_reference":
        assert set(serial.commands) <= {b"?"}


def test_corexy_profile_keeps_legacy_device_catalogue_readable(tmp_path):
    from dataclasses import replace
    from inkstruct.plotter.grbl import COREXY_MOTOR_REPORT
    from inkstruct.plotter.profiles import DeviceProfile, PlotterProfiles

    catalogue = PlotterProfiles(tmp_path)
    drive = PenDrive()
    cartesian = replace(DeviceProfile.create("Cartesian", "COM81"),
                        control_evidence=ControlEvidence("[VER:1.1f:]", 1., 1., drive))
    motor = replace(DeviceProfile.create("CoreXY", "COM82"),
                    control_evidence=ControlEvidence("[VER:1.3a:]", 1., 1., drive, xy_report=COREXY_MOTOR_REPORT))
    catalogue.save(cartesian)
    catalogue.save(motor)
    legacy_records = catalogue.read()["devices"]
    assert "xy_report" not in legacy_records[cartesian.id]["control_evidence"]
    assert legacy_records[motor.id]["control_evidence"] is None
    assert {p.id: p.control_evidence for p in catalogue.devices()} == {
        cartesian.id: cartesian.control_evidence, motor.id: motor.control_evidence,
    }
    catalogue.remove_device(motor.id)
    assert motor.id not in catalogue.read().get("corexy_control", {})
