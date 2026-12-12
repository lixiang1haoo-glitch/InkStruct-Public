"""N1 geometry and simulated transport checks. No serial device is opened."""

import math
import os
from collections import deque
from subprocess import run
import sys
from time import sleep

import pytest

from inkstruct.plotter.grbl import GrblLink, MachineError, MotionControl, PageStopped, PenDrive, Stopped, decode_status
from inkstruct.plotter.physical import PaperRegistration, WorkArea, axis_trial, position_page, registration_marks
from inkstruct.plotter.profiles import DeviceAxes
from inkstruct.plotter.schema import PlotPage, PlotStroke


class SimulatedGrbl:
    def __init__(self):
        self.responses = deque()
        self.commands = []
        self.packets = []
        self.position = [0., 0., 0.]
        self.held = False
        self.fail_next_motion = False
        self.unavailable = False
        self.on_write = lambda _data: None
        self.run_reports = 0
        self.closed = False
        self.trace = []
        self.unit_setting = "$13=0 (report inches, bool)"
        self.idle_delay = 255
        self.store_idle_delay = True
        self.firmware = "[VER:1.1f / CX-Elite V2.1.003:]"
        self.hard_limits = "$21=0"
        self.xy_settings = ()
        self.report = lambda state, coords: f"<{state}|WPos:{coords}|WCO:0,0,0>"

    def verified_profile(self, profile):
        from dataclasses import replace
        from inkstruct.plotter.grbl import ControlEvidence
        return replace(profile, control_evidence=ControlEvidence(self.firmware, 1., 1., profile.pen_drive))

    def write(self, data):
        self.packets.append(data)
        for line in data.splitlines(keepends=True):
            self.write_line(line)

    def write_line(self, data):
        assert not self.closed
        self.commands.append(data)
        self.trace.append(data)
        if data == b"?":
            if self.held:
                state = "Hold:0"
            elif self.run_reports:
                self.run_reports -= 1
                state = "Run"
            else:
                state = "Idle"
            coords = ",".join(map(str, self.position))
            self.responses.append(self.report(state, coords))
        elif data == b"!":
            self.held = True
        elif data == b"~":
            self.held = False
        elif data == b"\x18":
            self.held = False
            self.run_reports = 0
            self.responses.clear()
            self.responses.append("Grbl 1.1f")
        else:
            if data == b"$$\n":
                if self.idle_delay is not None:
                    self.responses.append(f"$1={self.idle_delay} (step idle delay, msec)")
                self.responses.extend((self.unit_setting, "$20=0", self.hard_limits, *self.xy_settings))
            elif data.startswith(b"$1=") and self.store_idle_delay:
                self.idle_delay = int(data[3:])
            elif data == b"$G\n":
                self.responses.append("[GC:G0 G54 G17 G21 G90 G94]")
            elif data == b"$I\n":
                self.responses.extend((self.firmware, "[OPT:VMPHL,15,1023]"))
            elif data == b"$J=G91 G21 X1 F60\n":
                self.position[0] += 1.
                self.run_reports = 2
            elif data.startswith(b"G1 "):
                if self.fail_next_motion:
                    self.unavailable = True
                    raise OSError("USB disconnected")
                for word in data.decode().split()[1:]:
                    if word[0] in "XYZ":
                        self.position["XYZ".index(word[0])] = float(word[1:])
                self.run_reports = 2
            self.responses.append("ok")
        self.on_write(data)

    def readline(self, timeout):
        if self.responses:
            line = self.responses.popleft()
            self.trace.append(line)
            return line
        sleep(min(.003, timeout))
        return None

    def close(self):
        self.closed = True


class CoreXYGrbl(SimulatedGrbl):
    """Simulated Cartesian command input and four-axis motor-basis output."""
    def __init__(self):
        super().__init__()
        self.firmware = "[VER:1.3a.20211103:]"
        self.report = self.motor_report
        self.offset = (0., 0., 8.)
        self.hide_offset_for = 3
        self.report_machine_position = True
        self.bad_y = False

    def motor_report(self, state, coords):
        self.hide_offset_for -= 1
        x, y, z = map(float, coords.split(","))
        key = "MPos" if self.report_machine_position else "WPos"
        if self.report_machine_position:
            x += self.offset[0]
            y += self.offset[1]
            z += self.offset[2]
        line = f"<{state}|{key}:{(x+y)/2:.3f},{(x-y)/2:.3f},{z:.3f},0.000|FS:0,0"
        if self.hide_offset_for <= 0:
            a, b, c = self.offset
            line += f"|WCO:{a:.3f},{b:.3f},{c:.3f},0.000"
        return line + ">"

    def write_line(self, data):
        if data.startswith(b"$J=G91 G21 Y"):
            self.commands.append(data)
            axis = 0 if self.bad_y else 1
            self.position[axis] += float(data.split()[2][1:])
            self.run_reports = 2
            self.responses.append("ok")
            return
        super().write_line(data)


class MachinePositionGrbl(SimulatedGrbl):
    def __init__(self):
        super().__init__()
        self.firmware = "[VER:1.1f.20240527:]"
        self.report = lambda state, coords: f"<{state}|MPos:{coords}|FS:0,0>"
        self.motion = []

    def write_line(self, data):
        if not data.startswith(b"G1 "):
            return super().write_line(data)
        assert not self.closed
        assert data.startswith(b"G1 G21 G91 G94 "), data
        self.commands.append(data)
        start = tuple(self.position)
        for word in data.decode().split()[4:]:
            if word[0] in "XYZ":
                axis = "XYZ".index(word[0])
                self.position[axis] = round(self.position[axis] + float(word[1:]), 6)
        self.motion.append((data, start, tuple(self.position)))
        self.run_reports = 2
        self.responses.append("ok")
        self.on_write(data)


def test_referenced_long_jog_rechecks_bounds_from_fresh_start():
    serial = SimulatedGrbl()
    serial.position[:] = (1., 2., 0.)
    link, control = GrblLink(serial), MotionControl()
    link.connect()
    link.confirm_datum_position(control)
    # The UI admitted an 8 mm jog to the edge. The next status differs by
    # 0.04 mm, within the continuity tolerance but now outside the bounds.
    serial.position[1] += .04
    with pytest.raises(ValueError, match="点动终点"):
        link.jog((0., 8.), WorkArea(0, 0, 10, 10), control, require_bounds=True)
    assert not any(line.startswith(b"G1 ") for line in serial.commands)


def page_fixture():
    return PlotPage(0, 100, 80, (
        PlotStroke("one", ((2, 3), (3, 3), (3, 4))),
        PlotStroke("two", ((8, 8), (9, 9))),
    ))


def test_machine_position_inches_are_measured_and_used_in_millimetres(monkeypatch):
    monkeypatch.setattr("inkstruct.plotter.grbl.WCO_WAIT_SECONDS", .03)
    serial = MachinePositionGrbl()
    serial.unit_setting = "$13=1"
    serial.position[:] = (20., 30., 7.25)
    serial.report = lambda state, _: (
        f"<{state}|MPos:" + ",".join(f"{axis / 25.4:.6f}" for axis in serial.position) + ">"
    )
    drive = PenDrive(up=7.25, down=6.75)
    link, control = GrblLink(serial, drive=drive), MotionControl(drive=drive)
    assert link.connect().position == pytest.approx((20., 30., 7.25), abs=.00002)
    assert link.probe_units(control).position == pytest.approx((21., 30., 7.25), abs=.00002)
    assert link.set_pen(True, None, control, height=drive.down).position == pytest.approx(
        (21., 30., 6.75), abs=.00002
    )


def test_machine_position_stop_drains_the_sent_path_before_lifting_and_parking(monkeypatch):
    monkeypatch.setattr("inkstruct.plotter.grbl.WCO_WAIT_SECONDS", .03)
    serial = MachinePositionGrbl()
    dock = (20., 30.)
    serial.position[:] = (*dock, 7.25)
    drive = PenDrive(up=7.25, down=6.75)
    link = GrblLink(serial, drive=drive)
    link.connect()
    area = WorkArea(0, 0, 60, 60)
    registration = PaperRegistration(dock)
    page = position_page(page_fixture(), registration)
    control = MotionControl(drive=drive)

    def stop_when_drawing(data):
        if b" X" in data and data.startswith(b"G1 ") and serial.position[2] == drive.down:
            control.park_on_stop = True
            control.stop_requested.set()

    serial.on_write = stop_when_drawing
    with pytest.raises(PageStopped) as stop:
        link.run_page(page, area, control, feed=300, height=drive.down)
    assert b"\x18" not in serial.commands
    assert stop.value.anchor.position[2] == drive.down
    count = len(serial.motion)
    recovery = MotionControl(drive=drive, returning_after_stop=True)
    anchor = link.verify_rest(recovery, stop.value.anchor)
    result, parked = link.park_interrupted_page(anchor, recovery, area, dock, 300)
    assert parked and result.position == (*dock, drive.up) and not serial.closed
    assert all(end[2] == drive.up for _, _start, end in serial.motion[count:])


def xy_feeds_by_pen(commands):
    feeds = {False: [], True: []}
    down = False
    for line in commands:
        if line.startswith(b"G1 Z"):
            down = float(line.split()[1][1:]) < 0
        elif line.startswith(b"G1 X"):
            feeds[down].append(int(line.split()[-1][1:]))
    return feeds


def test_registered_datum_rejects_idle_position_jump_before_sending_motion():
    serial = SimulatedGrbl()
    link = GrblLink(serial)
    link.connect()
    control = MotionControl()
    serial.position[:] = [21., 18., -1.6]
    with pytest.raises(ValueError, match="抬笔"):
        link.confirm_datum_position(control)
    serial.position[2] = 0.
    assert link.confirm_datum_position(control).position == (21., 18., 0.)
    serial.position[:] = [0., 0., 0.]  # Same WCO and still inside the software bounds.
    with pytest.raises(MachineError, match="待机期间"):
        link.move_to((30., 25.), WorkArea(-5, -5, 50, 50), control)
    assert not any(cmd.startswith(b"G1") for cmd in serial.commands)


def test_rigid_and_similarity_registration_share_frozen_geometry_and_test_marks():
    page = page_fixture()
    source = ((0, 0), (10, 0))
    target = ((40, 10), (40, 22))
    rigid = PaperRegistration.two_point(source, target)
    similarity = PaperRegistration.two_point(source, target, scale=True)
    assert rigid.place(source[0]) == target[0] and rigid.place(source[1]) == (40, 20)
    assert similarity.place(source[1]) == target[1]
    assert rigid.place((2, 3)) == (37, 12)
    assert similarity.place((2, 3)) == (36.4, 12.4)
    positioned = position_page(page, rigid)
    assert [stroke.name for stroke in positioned.strokes] == ["one", "two"]
    assert positioned.strokes[0].points == ((37, 12), (37, 13), (36, 13))
    assert page.strokes[0].points[0] == (2, 3)
    marks = registration_marks(page, similarity, ((5, 5), (10, 5), (5, 20)))
    for stroke, paper in zip(marks.strokes, ((5, 5), (10, 5), (5, 20)), strict=True):
        center = similarity.place(paper)
        assert stroke.points[0] == stroke.points[-1]
        assert all(math.isclose(math.dist(point, center), .5, abs_tol=.0001) for point in stroke.points)
    with pytest.raises(ValueError, match="独立核验"):
        registration_marks(page, rigid, ((5, 5), (10, 5), (15, 5)))


def test_axis_inversion_and_trial_use_the_same_logical_coordinates():
    axes = DeviceAxes(1.1, .9, mirror_x=True, swap=True)
    assert axes.map(5, 10) == (9, -5.5)
    assert axes.unmap(*axes.map(5, 10)) == (5, 10)
    registration = axes.register((6, 8), (30, 40), angle=math.pi / 2, scale=1.2)
    p, q = (6, 8), (16, 8)
    angle, scale = axes.measure((p, q), registration.place(p), registration.place(q))
    assert (angle, scale) == pytest.approx((math.pi / 2, 1.2))
    serial = SimulatedGrbl()
    link = GrblLink(serial)
    link.connect()
    serial.position[:] = [30., 40., 0.]
    with pytest.raises(ValueError, match="超出"):
        link.trial_axes(axes, WorkArea(0, 0, 80, 80), 2500, MotionControl())
    assert not any(command.startswith(b"G1 ") for command in serial.commands)
    area = WorkArea(0, -20, 85, 100)

    def report(state, xyz):
        pin = "|Pn:Y" if state == "Run" and xyz == "30.0,40.0,-1.6" else ""
        return f"<{state}|WPos:{xyz}{pin}>"

    serial.report = report
    link.trial_axes(axes, area, 2500, MotionControl(), confirmed_area=area)
    assert any(isinstance(event, str) and "Pn:Y" in event for event in serial.trace)
    assert (link.xy_command((30, -15), 2500) + "\n").encode("ascii") in serial.commands
    assert (link.xy_command((75, 40), 2500) + "\n").encode("ascii") in serial.commands
    serial.report = lambda state, xyz: f"<{state}|WPos:{xyz}>"
    previous = len(serial.commands)
    link.trial_axes(axes, None, 3150, MotionControl())
    feeds = xy_feeds_by_pen(serial.commands[previous:])
    assert set(feeds[False]) == set(feeds[True]) == {3150}


def test_trial_joins_both_fifty_mm_axes_with_a_confirmed_corner_before_lifting():
    serial = SimulatedGrbl()
    serial.position[:] = (12., 18., 0.)
    link = GrblLink(serial)
    link.connect()
    control = MotionControl()
    link.confirm_datum_position(control)
    origin, x_end, y_end = (12., 18.), (62., 18.), (12., 68.)
    page = axis_trial(PaperRegistration(origin))
    assert page.strokes[0].points == (x_end, origin, y_end)
    assert len(page.strokes) == 5
    assert math.dist(x_end, origin) == math.dist(origin, y_end) == 50

    result = link.trial_axes(DeviceAxes(), WorkArea(0, 0, 100, 100), 2500, control)
    trace = serial.trace
    x_arrival = trace.index("<Idle|WPos:62.0,18.0,0.0|WCO:0,0,0>")
    drop = trace.index(b"G1 Z-1.6 F5000\n", x_arrival)
    down = trace.index("<Idle|WPos:62.0,18.0,-1.6|WCO:0,0,0>", drop)
    first_move = next(n for n in range(drop+1, len(trace))
                      if isinstance(trace[n], bytes) and trace[n].startswith(b"G1 X"))
    assert down < first_move
    corner_cmd = trace.index((link.xy_command(origin, 2500) + "\n").encode(), first_move)
    corner = trace.index("<Idle|WPos:12.0,18.0,-1.6|WCO:0,0,0>", corner_cmd)
    assert any(isinstance(row, str) and row.startswith("<Run|WPos:12.0,18.0,-1.6")
               for row in trace[corner_cmd:corner])
    y_start = next(n for n in range(corner_cmd+1, len(trace))
                   if isinstance(trace[n], bytes) and trace[n].startswith(b"G1 X"))
    assert corner < y_start
    y_cmd = trace.index((link.xy_command(y_end, 2500) + "\n").encode(), y_start)
    y_arrival = trace.index("<Idle|WPos:12.0,68.0,-1.6|WCO:0,0,0>", y_cmd)
    lift = next(n for n in range(drop+1, len(trace))
                if isinstance(trace[n], bytes) and trace[n].startswith(b"G1 Z"))
    assert y_arrival < lift and trace[lift].startswith(b"G1 Z0 ")
    assert result.state == "Idle" and result.position[2] == 0.


@pytest.mark.parametrize("stage", ["lower", "corner", "offset"])
def test_trial_never_sends_a_leg_after_failed_confirmation(stage):
    serial = SimulatedGrbl()
    serial.position[:] = (12., 18., 0.)
    link = GrblLink(serial)
    link.connect()
    corner = (link.xy_command((12., 18.), 2500) + "\n").encode()

    def inject(line):
        if stage == "lower" and line.startswith(b"G1 Z-1.6"):
            serial.position[2] = 0.
            serial.run_reports = 0
        if line == corner and stage == "corner":
            serial.position[0] += 0.3
            serial.run_reports = 0
        if line == corner and stage == "offset":
            serial.report = lambda state, xyz: f"<{state}|WPos:{xyz}|WCO:1,0,0>"
    serial.on_write = inject
    with pytest.raises(MachineError):
        link.trial_axes(DeviceAxes(), None, 2500, MotionControl())
    if stage == "lower":
        assert not any(line.startswith(b"G1 X") for line in serial.commands[serial.commands.index(b"G1 Z-1.6 F5000\n") + 1:])
    else:
        assert not any(line.startswith(b"G1 X") for line in serial.commands[serial.commands.index(corner) + 1:])


def test_optional_jog_bounds_and_repeated_pin_without_a_range():
    serial = SimulatedGrbl()
    link = GrblLink(serial)
    link.connect()
    with pytest.raises(ValueError, match="超出"):
        link.jog((-1, 0), WorkArea(0, 0, 10, 10), MotionControl())
    area = WorkArea(0, 0, 10, 10)
    with pytest.raises(ValueError, match="超出"):
        link.jog((-1, 0), area, MotionControl())
    assert not any(line.startswith(b"G1") for line in serial.commands)
    link.jog((-1, 0), None, MotionControl(), feed=4250)
    assert serial.position == [-1, 0, 0]
    assert b"G1 X-1.0000 Y0.0000 F4250\n" in serial.commands
    serial.report = lambda state, coords: f"<{state}|WPos:{coords}|WCO:0,0,0>" if state != "Run" or coords.startswith("-1") else f"<{state}|WPos:{coords}|WCO:0,0,0|Pn:X>"
    assert link.jog((-1, 0), None, MotionControl()).position == (-2, 0, 0)


def test_range_off_manual_jog_uses_one_target_while_observing_a_pin_report():
    serial = SimulatedGrbl()
    link = GrblLink(serial)
    link.connect()
    sent_pin = False
    def report(state, xyz):
        nonlocal sent_pin
        if state == "Run" and float(xyz.split(",")[1]) != 0 and not sent_pin:
            sent_pin = True
            return f"<Run|WPos:{xyz}|Pn:Y>"
        return f"<{state}|WPos:{xyz}>"
    serial.report = report
    end = link.jog((0, 10), None, MotionControl(), feed=2000)
    assert sent_pin and end.position == (0, 10, 0)
    commands = [line for line in serial.commands if line.startswith(b"G1 X")]
    assert commands == [b"G1 X0.0000 Y10.0000 F2000\n"]
    assert not any(command.startswith(b"G1 Z") for command in serial.commands)


@pytest.mark.parametrize("signal", ["persistent", "idle", "alarm", "combined", "stalled", "adjacent"])
def test_range_off_jog_checks_motion_independently_of_pin_state(signal):
    serial = SimulatedGrbl()
    link = GrblLink(serial)
    link.connect()
    seen = set()
    def report(state, xyz):
        if float(xyz.split(",")[1]) != 0:
            if signal == "alarm":
                return "ALARM:1"
            if signal == "stalled":
                return "<Run|WPos:0,0,0|Pn:Y>"
            if signal == "combined":
                return f"<{state}|WPos:{xyz}|Pn:XY>"
            if signal == "persistent" or (signal == "idle" and state == "Idle"):
                return f"<{state}|WPos:{xyz}|Pn:Y>"
            if signal == "adjacent" and state == "Run" and xyz not in seen:
                seen.add(xyz)
                return f"<Run|WPos:{xyz}|Pn:Y>"
        return f"<{state}|WPos:{xyz}>"
    serial.report = report
    if signal in {"stalled", "alarm"}:
        with pytest.raises(MachineError, match="终点|ALARM"):
            link.jog((0, 10), None, MotionControl(), feed=2000)
        assert sum(cmd.startswith(b"G1 X") for cmd in serial.commands) == 1
    else:
        assert link.jog((0, 10), None, MotionControl(), feed=2000).position == (0, 10, 0)


@pytest.mark.parametrize("entry", ["return", "page", "dry"])
def test_range_off_automatic_raised_motion_still_checks_the_target(entry):
    serial = SimulatedGrbl()
    link = GrblLink(serial)
    link.connect()
    page = position_page(page_fixture(), PaperRegistration((0., 0.)))
    seen = []
    def report(state, xyz):
        if state == "Run" and xyz != "0.0,0.0,0.0" and not seen:
            seen.append(xyz)
            return f"<Run|WPos:{xyz}|Pn:X>"
        return f"<{state}|WPos:{xyz}>"
    serial.report = report
    if entry == "return":
        link.move_to((-3.9,-3.9), None, MotionControl(), feed=2000)
    else:
        link.run_page(page, None, MotionControl(), feed=2000, dry_run=entry == "dry")
    assert seen
    pulse = next(i for i, s in enumerate(serial.trace) if isinstance(s,str) and "Pn:X" in s)
    assert any(isinstance(event, str) and event.startswith("<Idle|") for event in serial.trace[pulse:])
    if entry == "return":
        assert len([command for command in serial.commands if command.startswith(b"G1 X")]) == 1


@pytest.mark.parametrize("pins", ["Y", "XY", "XYZPDHRS"])
def test_persistent_pins_through_connect_write_and_idle(pins):
    serial = SimulatedGrbl()
    serial.report = lambda state, xyz: f"<{state}|WPos:{xyz}|WCO:0,0,0|Pn:{pins}>"
    link = GrblLink(serial)
    assert link.connect().limits == pins
    page = position_page(page_fixture(), PaperRegistration((0., 0.)))
    end = link.run_page(page, None, MotionControl())
    assert end.limits == pins and end.state == "Idle" and end.position[2] == 0
    assert b"!" not in serial.commands and b"\x18" not in serial.commands


@pytest.mark.parametrize("case", ["persist", "boundary", "unknown", "alarm"])
def test_device_jog_respects_controller_fault_and_firmware_identity(case):
    serial = SimulatedGrbl()
    if case == "unknown":
        serial.firmware = "[VER:1.1f.20170801:]"
    serial.position[:] = [10., 10., 0.]
    link = GrblLink(serial)
    link.connect()

    def report(state, xyz):
        triggered = xyz == "10.0,13.0,0.0" and (state == "Run" or case == "persist")
        if triggered and case == "alarm":
            return "ALARM:1"
        return f"<{state}|WPos:{xyz}" + ("|Pn:Y>" if triggered else ">")

    serial.report = report
    area = WorkArea(0, 0, 30, 14 if case == "boundary" else 30)
    if case == "alarm":
        with pytest.raises(MachineError, match="限位|ALARM"):
            link.jog((0, 3), area, MotionControl())
    else:
        assert link.jog((0, 3), area, MotionControl()).position == (10, 13, 0)
    xy = [line for line in serial.commands if line.startswith(b"G1 X")]
    assert xy == [(link.xy_command((10, 13), 5000) + "\n").encode("ascii")]


def test_template_and_local_placement_persist_separately(tmp_path):
    from inkstruct.document.flow_template import FlowTemplate, PageLayout
    from inkstruct.document.template_authoring import parse_template, template_json
    from inkstruct.document.template_revision import version_template
    from inkstruct.editor.machine_alignment import page_context
    from inkstruct.plotter.profiles import DeviceProfile, PageAlignment, PlotterProfiles

    layouts = tuple(PageLayout(str(i), f"PDF {i}", source_page=i,
                               plotter_alignment=PageAlignment((5., i * 5.))) for i in range(1, 5))
    template = FlowTemplate(kind="custom", layouts=layouts, loop_pages=("1", "2", "3", "4"))
    saved = parse_template(template_json(version_template(template)))
    key, _, mark, _ = page_context(saved, index=0)
    for i in (4, 8):
        assert page_context(saved, index=i) == page_context(saved, index=0)
    other, _, other_mark, _ = page_context(saved, index=1)
    assert mark is other_mark is None and key != other
    mark, other_mark = (page_context(template, index=i)[2] for i in (0, 1))
    assert mark.a == (5., 5.) and other_mark.a == (5., 10.)
    store = PlotterProfiles(tmp_path)
    a = DeviceProfile.create("N1", "COM3", "first")
    b = DeviceProfile.create("工作室", "COM4", "second")
    store.save(a)
    store.save(b)
    store.import_marks(a, {key: mark.a})
    reopened = PlotterProfiles(tmp_path)
    assert reopened.devices() == [a, b]
    assert reopened.sheet(a, key) == {"mark": [5., 5.]}
    assert reopened.sheet(a, other) is None and reopened.sheet(b, key) is None
    assert '"point"' not in template_json(saved)


def test_qt_device_profile_and_one_point_alignment(tmp_path):
    code = r"""
import sys
from pathlib import Path
from time import monotonic, sleep
from types import SimpleNamespace
sys.path.insert(0, str(Path.cwd()/'tests'))
from test_plotter_machine import SimulatedGrbl, xy_feeds_by_pen
from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from inkstruct.document.flow_template import FlowTemplate
from inkstruct.editor.machine_alignment import AlignmentDialog, page_context
from inkstruct.editor.machine_devices import DeviceDialog
from inkstruct.editor.machine_panel import MachinePanel
from inkstruct.plotter.profiles import DeviceProfile, PageAlignment
from inkstruct.plotter.qt_connection import N1Worker
from inkstruct.scene.schema import LayoutSnapshot, Page, PaintOp

app = QtWidgets.QApplication([])
settings = QtCore.QSettings
settings.setDefaultFormat(settings.Format.IniFormat)
settings.setPath(settings.Format.IniFormat, settings.Scope.UserScope, sys.argv[1])
transport = SimulatedGrbl()
transport.position[:] = [35., 30., 0.]
transport.xy_settings = ("$110=12000.000", "$111=14000 (Y max rate)")
port = SimpleNamespace(portName=lambda: "COM3", serialNumber=lambda: "first")

def reopen(_port):
    transport.closed = False
    return transport

panel = MachinePanel(None, worker_factory=lambda parent: N1Worker(parent, serial_factory=reopen),
                     ports=lambda: [port])
panel.set_workspace(Path(sys.argv[1]))
def wait():
    deadline = monotonic() + 8
    while panel.busy is not None and monotonic() < deadline:
        app.processEvents()
        sleep(.01)
    assert panel.busy is None, panel.report.text()

try:
    panel.save_profile(transport.verified_profile(DeviceProfile.create("测试 N1", "COM3", "first")))
    setup = DeviceDialog(panel)
    assert setup.devices.count() == 1
    setup.link.click()
    wait()
    assert panel.device is not None and not panel.confirmed_area
    assert panel.nudge.isEnabled()
    def values(combo):
        return [combo.itemData(i) for i in range(combo.count())]
    def choose(combo, value):
        index = combo.findData(value)
        assert index >= 0
        combo.setCurrentIndex(index)
    assert values(setup.nudge.feed) == [200,500,1000,2000,2500,3500,5000,7500,10000,None,12000]
    assert values(panel.nudge.step) == [.1,.5,1,2,5,10,20,50,100]
    assert setup.nudge.feed.currentData() == panel.profile.feed == 5000
    assert "设备最高" in setup.nudge.feed.itemText(setup.nudge.feed.count()-1)
    get_int = QtWidgets.QInputDialog.getInt
    def custom_speed(*args):
        assert args[-1] == 12000
        return 8750, True
    QtWidgets.QInputDialog.getInt = custom_speed
    setup.nudge.feed.setCurrentIndex(setup.nudge.feed.count()-2)
    QtWidgets.QInputDialog.getInt = get_int
    assert setup.nudge.feed.currentData() == panel.nudge.feed.currentData() == panel.profile.feed == 8750
    assert panel.nudge.step.currentData() == 1
    assert [c for c in setup.findChildren(QtWidgets.QComboBox) if c.accessibleName()=="XY 运动速度"] == [setup.nudge.feed]
    from dataclasses import replace
    before = list(transport.commands)
    panel.save_profile(replace(panel.profile, feed=1800))
    assert panel.nudge.feed.currentText() == setup.nudge.feed.currentText() == "1800 mm/min（当前值）"
    assert panel.store.devices()[0].feed == 1800
    choose(panel.nudge.feed, 2500)
    assert setup.nudge.feed.currentData() == 2500 and setup.nudge.feed.findData(1800) == -1
    assert transport.commands == before
    ordinary_report = transport.report
    pulses = []
    def one_pulse(state, xyz):
        if not pulses and state == "Run" and float(xyz.split(",")[1]) > 30:
            pulses.append(xyz)
            return f"<Run|WPos:{xyz}|WCO:0,0,0|Pn:Y>"
        return ordinary_report(state, xyz)
    transport.report = one_pulse
    choose(setup.nudge.step, 10)
    setup.nudge.buttons[(0, 1)].click()
    wait()
    assert pulses and panel.device is not None and panel.nudge.isEnabled()
    assert transport.position == [35., 40., 0.] and "点动完成" in panel.report.text()
    transport.report = ordinary_report
    setup.nudge.buttons[(0, -1)].click()
    wait()
    assert transport.position == [35., 30., 0.]
    choose(setup.nudge.step, 50)
    assert panel.store.device_jog_step(panel.profile.id) == 50
    setup.nudge.buttons[(1, 0)].click()
    wait()
    assert transport.position == [85., 30., 0.]
    setup.nudge.buttons[(-1, 0)].click()
    wait()
    assert transport.position == [35., 30., 0.]
    assert set(xy_feeds_by_pen(transport.commands)[False]) == {2500}
    choose(setup.nudge.feed, 200)
    choose(setup.nudge.step, 50)
    before = len(transport.commands)
    setup.nudge.buttons[(1, 0)].click()
    assert isinstance(setup.stop.parentWidget(), QtWidgets.QDialogButtonBox)
    assert not setup.stop.isHidden()
    wait()
    assert transport.position == [85., 30., 0.] and not panel.profile.axes.swap
    assert b"G1 X85.0000 Y30.0000 F200\n" in transport.commands
    assert set(xy_feeds_by_pen(transport.commands[before:])[False]) == {200}
    assert panel.store.devices()[0].feed == panel.nudge.feed.currentData() == 200
    choose(setup.nudge.step, 50)
    setup.nudge.buttons[(-1, 0)].click()
    wait()
    choose(setup.nudge.step, 1)
    setup.nudge.buttons[(1, 0)].click()
    wait()
    assert transport.position == [36., 30., 0.]
    assert not any(command.startswith(b"G1 Z-") for command in transport.commands)
    # Commissioning jogs do not establish a paper measurement.
    assert not panel.datum_located and not panel.return_button.isEnabled()
    setup.close()
finally:
    panel.shutdown()
    panel.close()
"""
    result = run([sys.executable, "-c", code, str(tmp_path)],
                 env={**os.environ, "QT_QPA_PLATFORM": os.environ.get("INKSTRUCT_TEST_QT_PLATFORM", "offscreen")},
                 capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=35)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("delay", [0, 25, 255, None])
def test_grbl_reads_idle_delay_without_modifying_it_on_connect_or_reconnect(delay):
    serial = SimulatedGrbl()
    serial.idle_delay = delay
    for _ in range(2):
        serial.commands.clear()
        link = GrblLink(serial)
        assert link.connect(commissioning=True).position == (0., 0., 0.)
        assert link.reported_idle_delay == serial.idle_delay == delay
        assert serial.commands == [b"?", b"$$\n", b"$I\n", b"?"]


def test_explicit_grbl_idle_delay_write_and_verified_restore():
    serial = SimulatedGrbl()
    serial.idle_delay = 0
    link = GrblLink(serial)
    link.connect()
    for expected, value in ((0, 255), (255, 0), (0, 0)):
        serial.commands.clear()
        state = link.configure_idle_delay(value, expected, MotionControl())
        assert state.state == "Idle" and link.reported_idle_delay == value == serial.idle_delay
        writes = [item for item in serial.commands if item.startswith(b"$1=")]
        assert writes == ([f"$1={value}\n".encode()] if value != expected else [])
        if writes:
            assert serial.commands.index(writes[0]) < len(serial.commands)-1
            assert serial.commands[serial.commands.index(writes[0])+1] == b"$$\n"


@pytest.mark.parametrize("failure", ["missing", "not_saved", "rejected", "changed", "moving"])
def test_explicit_grbl_idle_delay_requires_idle_and_confirmed_value(failure):
    serial = SimulatedGrbl()
    serial.idle_delay = 25
    link = GrblLink(serial)
    link.connect()
    serial.idle_delay = {"missing": None, "changed": 42}.get(failure, 25)
    serial.store_idle_delay = False
    serial.run_reports = int(failure == "moving")
    def reject(command):
        if failure == "rejected" and command == b"$1=255\n":
            serial.responses.pop()
            serial.responses.append("error:3")
    serial.on_write = reject
    with pytest.raises((ValueError, MachineError), match={
        "missing": "未能核对", "not_saved": "读回 25", "rejected": "error:3",
        "changed": "已变化", "moving": "Idle"
    }[failure]):
        link.configure_idle_delay(255, 25, MotionControl())
    assert serial.commands.count(b"$1=255\n") == int(failure in {"not_saved", "rejected"})


@pytest.mark.parametrize("setting", ["$13=0", "$13=0 (report inches, bool)"])
def test_grbl_work_coordinates_use_offset_and_do_not_move_on_connect(setting):
    status = decode_status("<Idle|MPos:10,20,30,40|WCO:2,4,6,0>")
    assert status.position == (8, 16, 24)
    assert decode_status("<Run|MPos:11,22,33>", status.offset).position == (9, 18, 27)
    assert decode_status("<Idle|MPos:10,20,30>").position is None
    with pytest.raises(MachineError):
        decode_status("<Idle|WPos:nan,0,0>")
    serial = SimulatedGrbl()
    serial.unit_setting = setting
    link = GrblLink(serial)
    assert link.connect().position == (0, 0, 0)
    assert serial.commands == [b"?", b"$$\n", b"$I\n", b"?"]


def test_grbl_reconnect_discards_the_startup_ack_before_querying_units():
    serial = SimulatedGrbl()
    serial.responses.extend(("Grbl 1.1f ['$' for help]", "ok"))
    link = GrblLink(serial)
    assert link.connect().position == (0, 0, 0)
    assert serial.commands == [b"?", b"$$\n", b"$I\n", b"?"]
    assert not link.responses


@pytest.mark.parametrize("setting", ["$13=2", "$13=0.5", "$13=unknown", ""])
def test_grbl_connect_rejects_unknown_reporting_units(setting):
    serial = SimulatedGrbl()
    serial.unit_setting = setting
    with pytest.raises(MachineError, match="毫米"):
        GrblLink(serial).connect()
    assert serial.commands == [b"?", b"$$\n"]


@pytest.mark.parametrize("area", [None, WorkArea(0, 0, 100, 100)])
@pytest.mark.parametrize("dry_run", [True, False])
def test_ack_is_not_completion_and_dry_run_traverses_the_exact_written_path(dry_run, area):
    placed = position_page(page_fixture(), PaperRegistration((10, 20)))
    progress = []
    serial = SimulatedGrbl()
    serial.position[:] = [10, 20, 0]
    link = GrblLink(serial, progress=lambda n, total: progress.append((n, total)))
    link.connect()
    state = link.run_page(placed, area, MotionControl(), dry_run=dry_run, feed=900)
    xy = [command.decode().split()[1:3] for command in serial.commands if command.startswith(b"G1 X")]
    expected = [point for stroke in placed.strokes for point in stroke.points]
    if area is not None:
        assert xy == [[f"X{x:.4f}", f"Y{y:.4f}"] for x, y in expected]
    else:
        previous = (10.,20.)
        for words in xy:
            target = expected[0]
            current = tuple(float(word[1:]) for word in words)
            assert math.dist(previous,current)+math.dist(current,target) == pytest.approx(math.dist(previous,target),abs=.001)
            if current == target:
                expected.pop(0)
            previous = current
        assert not expected
    assert serial.commands.count(b"G1 Z-1.6 F5000\n") == (0 if dry_run else 2)
    feeds = xy_feeds_by_pen(serial.commands)
    assert set(feeds[False]) == {900} and set(feeds[True]) == (set() if dry_run else {900})
    actual_motion = [command for command in serial.commands if command.startswith(b"G1 ")]
    assert actual_motion[0] == actual_motion[-1] == b"G1 Z0 F5000\n"
    assert progress == [(1, 2), (2, 2)]
    final_xy = (link.xy_command((19, 29), 900) + "\n").encode("ascii")
    after_xy = serial.trace[serial.trace.index(final_xy):]
    tail = after_xy[after_xy.index(actual_motion[-1]):]
    assert any(str(value).startswith("<Run") for value in after_xy)
    assert tail[-1].startswith("<Idle") and any(value == "ok" for value in tail)
    assert state.state == "Idle" and state.position == (19, 29, 0)


def test_short_ink_segments_stream_on_ack_and_preserve_pen_order():
    serial = SimulatedGrbl()
    serial.position[:] = [10, 10, 0]
    link = GrblLink(serial)
    link.connect()
    points = tuple((10 + i / 2, 10.0) for i in range(15))
    page = PlotPage(0, 50, 50, (PlotStroke("dense", points),))
    link.run_page(position_page(page, PaperRegistration((0, 0))), WorkArea(0, 0, 50, 50), MotionControl(), feed=2500)
    packets = [p.splitlines() for p in serial.packets if p.startswith(b"G1 X")]
    assert [len(p) for p in packets] == [1] * 14
    assert [line for p in packets for line in p] == [link.xy_command(point, 2500).encode() for point in points[1:]]
    arm = serial.commands.index(b"G1 Z-1.6 F5000\n")
    assert b"G1 X10.5000 Y10.0000 F2500\n" in serial.commands[arm + 1:]


@pytest.mark.parametrize("pin", ["X", "Y"])
def test_single_axis_report_is_kept_in_motion_diagnostics(pin):
    serial = SimulatedGrbl()
    serial.position[:] = [10, 10, 0]
    link = GrblLink(serial)
    link.connect()
    def report(state, xyz):
        if xyz.startswith("12.") and state == "Run":
            return f"<Run|WPos:11,10,0|Pn:{pin}>"
        return f"<{state}|WPos:{xyz}>"
    serial.report = report
    status = link.move_to((12, 10), WorkArea(0, 0, 30, 30), MotionControl())
    assert status.position == (12, 10, 0) and status.limits == ""
    assert any(f"Pn:{pin}" in line for line in link.recent_reports)
    assert b"!" not in serial.commands and b"\x18" not in serial.commands


@pytest.mark.parametrize("case", ["persist", "boundary", "unknown", "hard_limits", "Z", "XY", "deviation"])
def test_pin_telemetry_and_independent_motion_checks(case):
    serial = SimulatedGrbl()
    serial.position[:] = [10, 10, 0]
    if case == "unknown":
        serial.firmware = "[VER:1.1f.20170801:]"
    if case == "hard_limits":
        serial.hard_limits = "$21=1"
    link = GrblLink(serial)
    link.connect()
    target = 12.0
    limits = case if case in {"Z", "XY"} else "Y"
    def report(state, xyz):
        triggered = xyz.startswith("12.") and (state == "Run" or case == "persist")
        if triggered and case == "deviation":
            xyz = "12,15,0"
        return f"<{state}|WPos:{xyz}" + (f"|Pn:{limits}>" if triggered else ">")
    serial.report = report
    area = WorkArea(0, 0, 13 if case == "boundary" else 30, 30)
    if case == "deviation":
        with pytest.raises(MachineError, match="轨迹|限位"):
            link.move_to((target, 10), area, MotionControl())
    else:
        assert link.move_to((target, 10), area, MotionControl()).position == (target, 10, 0)


def test_pin_telemetry_does_not_insert_an_extra_planner_barrier():
    serial = SimulatedGrbl()
    serial.position[:] = [10, 10, 0]
    link = GrblLink(serial)
    link.connect()
    link.motion_active = True
    def report(state, xyz):
        return f"<{state}|WPos:{xyz}" + ("|Pn:X>" if xyz.startswith("16.") and state == "Run" else ">")
    serial.report = report
    link.move_path(link.last_status, tuple((10 + i, 10.0) for i in range(1, 14)),
                   WorkArea(0, 0, 100, 100), 2500, 0, MotionControl())
    first = serial.trace.index(b"G1 X16.0000 Y10.0000 F2500\n")
    second = serial.trace.index(b"G1 X17.0000 Y10.0000 F2500\n")
    interval = serial.trace[first:second]
    assert any(isinstance(x, str) and x.endswith("|Pn:X>") for x in interval)
    assert not any(isinstance(x, str) and x.startswith("<Idle|WPos:16") for x in interval)


def test_joint_xy_report_on_diagonal_can_clear_but_alarm_still_aborts():
    serial = SimulatedGrbl()
    serial.position[:] = [10, 10, 0]
    link = GrblLink(serial)
    link.connect()
    def diagonal_report(state, xyz):
        if xyz.startswith("12.") and state == "Run":
            return "<Run|WPos:11,11,0|Pn:XY>"
        return f"<{state}|WPos:{xyz}>"
    serial.report = diagonal_report
    area = WorkArea(0, 0, 30, 30)
    assert link.move_to((12, 12), area, MotionControl()).position == (12, 12, 0)
    link.motion_active = False
    serial.report = lambda state, xyz: "ALARM:1" if state == "Run" and xyz.startswith("14.") else f"<{state}|WPos:{xyz}>"
    with pytest.raises(MachineError, match="ALARM:1"):
        link.move_to((14, 14), area, MotionControl())


def test_preflight_rejects_out_of_bounds_before_any_motion():
    serial = SimulatedGrbl()
    link = GrblLink(serial)
    link.connect()
    placed = position_page(page_fixture(), PaperRegistration((9, 9)))
    with pytest.raises(ValueError, match="超出"):
        link.run_page(placed, WorkArea(0, 0, 15, 15), MotionControl())
    assert all(command in {b"?", b"$$\n", b"$I\n"} for command in serial.commands)
    with pytest.raises(ValueError, match="点动终点"):
        link.jog((-1, 0), WorkArea(0, 0, 15, 15), MotionControl())
    assert all(command in {b"?", b"$$\n", b"$I\n"} for command in serial.commands)
    serial.position[2] = -5
    assert link.touch(WorkArea(0, 0, 15, 15), MotionControl()).position == (0., 0., link.drive.up)


def test_connect_reads_intermittent_work_offset_before_alignment():
    serial = SimulatedGrbl()
    reports = 0
    def report(state, coords):
        nonlocal reports
        reports += 1
        offset = "|WCO:0,0,0" if reports == 5 else ""
        return f"<{state}|WPos:{coords}{offset}>"
    serial.report = report
    assert GrblLink(serial).connect().offset == (0., 0., 0.)
    assert not any(line.startswith(b"G1") for line in serial.commands)


def test_unrequested_hold_still_interrupts_writing():
    serial = SimulatedGrbl()
    link = GrblLink(serial)
    link.connect()
    serial.on_write = lambda line: setattr(serial, "held", True) if line.startswith(b"G1 X") else None
    with pytest.raises(MachineError, match="外部暂停"):
        link.run_page(position_page(page_fixture(), PaperRegistration((10, 20))),
                      WorkArea(0, 0, 100, 100), MotionControl())
    assert b"~" not in serial.commands


def test_pause_consumes_the_hold_report_without_losing_the_pending_ack():
    serial, control, phases = SimulatedGrbl(), MotionControl(), []
    def phase(state):
        phases.append(state)
        if state == "paused":
            control.pause_requested.clear()
    link = GrblLink(serial, phase=phase)
    link.connect()
    at = b"G1 X13.0000 Y23.0000 F5000\n"
    def delay_resume(data):
        if data == at:
            control.pause_requested.set()
        elif data == b"~":
            for _ in range(3):
                serial.responses.append(serial.report("Hold:0", ",".join(map(str, serial.position))))
    serial.on_write = delay_resume
    placed = position_page(page_fixture(), PaperRegistration((10, 20)))
    link.run_page(placed, WorkArea(0, 0, 100, 100), control)
    first_xy = serial.commands.index(at)
    hold = serial.commands.index(b"!", first_xy)
    resume = serial.commands.index(b"~", hold)
    assert serial.commands[hold + 1:resume] == [b"?"]
    assert phases == ["running", "pausing", "paused", "running"]


def test_stop_clears_queued_motion():
    serial, control = SimulatedGrbl(), MotionControl()
    link = GrblLink(serial)
    link.connect()
    serial.on_write = lambda data: control.stop_requested.set() if data.startswith(b"G1 X") else None
    placed = position_page(page_fixture(), PaperRegistration((10, 20)))
    with pytest.raises(Stopped):
        link.run_page(placed, WorkArea(0, 0, 100, 100), control)
    link.abort()
    assert serial.commands[-3:] == [b"!", b"?", b"\x18"]
    assert serial.commands.count(b"G1 Z-1.6 F5000\n") == 0


@pytest.mark.parametrize("anchored_range", [True, False])
def test_qt_panel_writes_without_dry_run_and_disconnect_invalidates_registration(tmp_path, anchored_range):
    code = r"""
import sys
from pathlib import Path
from types import SimpleNamespace
from time import monotonic, sleep
sys.path.insert(0, str(Path.cwd()/'tests'))
from test_plotter_machine import SimulatedGrbl
from PySide6 import QtWidgets
from inkstruct.document.schema import PageProfile
from inkstruct.editor.machine_panel import MachinePanel
from inkstruct.plotter.physical import WorkArea
from inkstruct.plotter.profiles import DeviceAxes, DeviceProfile, PageAlignment
from inkstruct.plotter.qt_connection import N1Worker
from inkstruct.scene.schema import LayoutSnapshot, Page, PaintOp

app = QtWidgets.QApplication([])
transport = SimulatedGrbl()
transport.position[:] = [20., 20., 0.]
page = Page(index=0, fragments=(), paint_ops=(PaintOp("one", ((3.,4.), (5.,6.)), .3),))
snapshot = LayoutSnapshot("snapshot", "key", "document", 0, PageProfile(70, 60, 5),
                          (page,), (), "resource", "test")
worker = lambda parent: N1Worker(parent, serial_factory=lambda _port: transport)
ports = lambda: [SimpleNamespace(portName=lambda: "COM-test")]
dialog = MachinePanel(None, worker_factory=worker, ports=ports)
dialog.set_workspace(Path(sys.argv[1]))
profile = DeviceProfile("device", "N1", "COM-test", axes=DeviceAxes(mirror_x=True, swap=True),
                        area=WorkArea(0, 0, 100, 100), limit_area_enabled=True)
from dataclasses import replace
from inkstruct.plotter.profiles import DeviceDatum
datum = DeviceDatum.create(profile, "停靠点")
anchored_range = sys.argv[2] == "True"
body_area = datum.to_body_area(profile.area, (20., 20.)) if anchored_range else None
profile = replace(profile, datum=replace(datum, boot_mode="retained", area=body_area))
profile = transport.verified_profile(profile)
dialog.save_profile(profile)
dialog.confirm = lambda *_: True
dialog.set_document(snapshot, 0, True)
dialog.show()
try:
    assert not any("手动对位" in button.text() for button in dialog.findChildren(QtWidgets.QAbstractButton))
    def wait_for(condition):
        end = monotonic() + 8
        while monotonic() < end:
            app.processEvents()
            if condition():
                return
            sleep(.01)
        raise AssertionError(dialog.report.text())
    assert not dialog.write_button.isEnabled() and not dialog.dry_button.isEnabled()
    dialog.link_button.click()
    wait_for(lambda: dialog.device is not None and dialog.busy is None)
    assert transport.commands == [b"?", b"$$\n", b"$I\n", b"?", b"?"]
    assert dialog.nudge.isEnabled() and dialog.confirmed_area is None
    assert dialog.help_target is dialog.initialize_button and dialog.next_action.isVisible()
    assert dialog.next_action.text() == dialog.initialize_button.text()
    assert not dialog.manual_toggle.isChecked()
    dialog.manual_toggle.click()
    assert dialog.nudge.isVisible()
    dialog.apply_fixture()
    assert not dialog.job and not dialog.dry_button.isEnabled() and not dialog.write_button.isEnabled()
    assert not dialog.return_button.isEnabled()
    dialog._set_frame((20., 20.))
    assert dialog.nudge.isEnabled() and not dialog.initialize_button.isVisible()
    assert dialog.help_target is not dialog.initialize_button
    assert dialog.confirmed_area == (profile.area if anchored_range else None)
    if anchored_range:
        dialog.nudge.step.setCurrentIndex(dialog.nudge.step.findData(100))
        before = list(transport.commands)
        dialog.nudge.buttons[(1, 0)].click()
        assert transport.commands == before and "超出" in dialog.report.text()
    dialog.nudge.step.setCurrentIndex(dialog.nudge.step.findData(2))
    dialog.nudge.buttons[(1, 0)].click()
    assert not dialog.nudge.isEnabled() and dialog.stop_button.isVisible()
    wait_for(lambda: dialog.busy is None)
    assert transport.position == [20., 18., 0.]
    dialog.measure_sheet(dialog.sheet_context()[0], PageAlignment((2, 3)), dialog.device)
    placed = dialog.job
    dialog.preview_button.click()
    assert dialog.preview.job is placed and placed.strokes[0].points == ((21., 17.), (23., 15.))
    assert dialog.dry_button.isEnabled() and dialog.write_button.isEnabled()
    assert not any(command.startswith(b"G1 Z-") for command in transport.commands)
    dialog.confirm = lambda *_: True
    dialog.write_button.click()
    wait_for(lambda: "可以取纸" in dialog.report.text() and dialog.busy is None)
    assert b"G1 G90 Z-1.600 F5000\n" in transport.commands
    assert dialog.write_button.isEnabled()

    dialog.return_button.click()
    wait_for(lambda: dialog.busy is None)
    assert transport.position == [20., 20., 0.]

    transport.fail_next_motion = True
    dialog.dry_button.click()
    wait_for(lambda: dialog.device is None and dialog.busy is None)
    assert dialog.registration is None and dialog.confirmed_area is None
    assert not transport.closed and "重新连接" in dialog.report.text()
    assert dialog.release_port_button.isEnabled()
    dialog.release_port_button.click()
    wait_for(lambda: dialog.busy is None)
    assert transport.closed and not dialog.worker.retained_port
finally:
    dialog.shutdown()
    dialog.close()
"""
    result = run([sys.executable, "-c", code, str(tmp_path), str(anchored_range)],
                 env={**os.environ, "QT_QPA_PLATFORM": os.environ.get("INKSTRUCT_TEST_QT_PLATFORM", "offscreen"),
                      "PYTHONUTF8": "1"},
                 capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr

def test_qt_sidebar_preserves_views_and_writes_only_selected_page(tmp_path):
    code = r"""
import sys
from dataclasses import replace
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from time import monotonic, sleep
from unittest.mock import patch
sys.path.insert(0, str(Path.cwd()/'tests'))
from test_plotter_machine import SimulatedGrbl
from PySide6 import QtCore, QtWidgets
from inkstruct.document.schema import PageProfile
from inkstruct.editor import machine_panel, workspace
from inkstruct.editor.mixed import MixedWindow
from inkstruct.plotter.physical import WorkArea
from inkstruct.plotter.profiles import DeviceProfile, PageAlignment
from inkstruct.plotter.qt_connection import N1Worker
from inkstruct.scene.schema import LayoutSnapshot, Page, PaintOp

app = QtWidgets.QApplication([])
settings = QtCore.QSettings
settings.setDefaultFormat(settings.Format.IniFormat)
settings.setPath(settings.Format.IniFormat, settings.Scope.UserScope, sys.argv[1])
transport = SimulatedGrbl()
transport.position[2] = -1.6
factory = partial(N1Worker, serial_factory=lambda _port: transport)
ports = lambda: [SimpleNamespace(portName=lambda: "COM-test")]
panel = partial(machine_panel.MachinePanel, worker_factory=factory, ports=ports)
with patch.object(workspace, "sys", SimpleNamespace(platform="win32")), \
        patch.object(machine_panel, "MachinePanel", panel):
    w = MixedWindow(source="test source")
w.timer.stop()
w.resize(1350, 840)
w.show()
p = w.machine_panel
p.set_workspace(Path(sys.argv[1]))
profile = DeviceProfile("device", "N1", "COM-test", area=WorkArea(0, 0, 100, 100),
                        limit_area_enabled=True)
from inkstruct.plotter.profiles import DeviceDatum
profile = replace(profile, datum=replace(DeviceDatum.create(profile, "停靠点"), boot_mode="zero", area=profile.area))
profile = transport.verified_profile(profile)
p.save_profile(profile)
p.confirm = lambda *_: True
try:
    def wait_for(condition):
        end = monotonic() + 8
        while monotonic() < end:
            app.processEvents()
            if condition():
                return
            sleep(.005)
        raise AssertionError(p.report.text())
    assert set(w.tabifiedDockWidgets(w.machine_dock)) == {w.problems_dock, w.element_properties_dock}
    assert w.findChild(QtWidgets.QToolButton, "document_machine") is None
    assert not p.worker.isRunning()
    pages = tuple(Page(index, (), (PaintOp(str(index), ((3.,4.), (5.,6.)), .3),))
                  for index in range(2))
    snap = LayoutSnapshot("snapshot", "key", "document", 0, PageProfile(70, 60, 5),
                          pages, (), "resource", "test")
    w.snapshot = snap
    w.page_picker.setMaximum(2)
    p.set_document(snap, 0, True)
    w.workspace_views.set_mode("split", persist=False)
    app.processEvents()
    w.machine_dock.raise_()
    wait_for(lambda: p.page_list.count() == 2)
    # The dock resizes its scroll contents to fill the viewport. Its spare
    # height must never change the spacing between the directional buttons.
    for height in (620, 1080):
        w.resize(1350, height)
        app.processEvents()
        up, left, right, down = (p.nudge.buttons[direction].geometry()
                                 for direction in ((0, -1), (-1, 0), (1, 0), (0, 1)))
        horizontal_step = up.x() - left.x()
        assert horizontal_step == right.x() - up.x()
        assert left.y() - up.y() == horizontal_step, (height, up, left, down)
        assert down.y() - left.y() == horizontal_step
        assert p.nudge.rect().contains(down)
    w.resize(1350, 840)
    app.processEvents()
    before = w.workspace_views.splitter.sizes()
    p.page_list.setCurrentRow(1)
    assert w.page_picker.value() == 2 and p.paper_page.index == 1
    assert not hasattr(p, "scope") and p.page_list.isEnabled()
    p.link_button.click()
    wait_for(lambda: p.device is not None and p.busy is None)
    assert p.nudge.isEnabled() and p.confirmed_area is None and not p.write_button.isEnabled()

    p.confirm = lambda *_: True
    assert p.manual_toggle.isVisible() and not p.manual_toggle.isChecked()
    p.manual_toggle.click()
    assert p.pen_button.isVisible() and not p.pen_raised and p.link_button.isEnabled()
    p.pen_button.click()
    wait_for(lambda: p.pen_raised and p.busy is None)
    assert p.pen_button.isVisible() and p.pen_button.text() == "落笔"
    p._set_frame(transport.position[:2])
    p.measure_sheet(p.sheet_context()[0], PageAlignment((0, 0)), p.device)
    p.dry_button.click()
    wait_for(lambda: "抬笔试走完成" in p.report.text() and p.busy is None)

    p.write_button.click()
    assert p.is_moving and p.close_blocker()
    p.write_button.click()
    wait_for(lambda: "已暂停" in p.report.text())
    assert not w.close() and app.activeModalWidget() is None
    assert p.busy == "write" and p.stop_button.isEnabled()
    w.problems_dock.raise_()
    app.processEvents()
    w.element_properties_dock.raise_()
    app.processEvents()
    p.set_document(None, 0, False)
    assert p.snapshot is snap and p.busy == "write"
    w.machine_dock.raise_()
    app.processEvents()
    assert p.busy == "write" and p.write_button.text() == "继续书写"
    assert p.snapshot is snap
    assert w.editor.toPlainText() == "test source"
    assert w.workspace_views.mode == "split" and w.workspace_views.splitter.sizes() == before
    p.set_document(snap, 0, True)
    p.write_button.click()
    wait_for(lambda: p.busy is None)
    assert tuple(transport.position) == (0, 0, 0)
    assert p.page_list.currentRow() == 1 and p.completed_pages == {1}
    assert p.journal.read() == (1, False) and not p.close_blocker()
    previous = len(transport.commands)
    transport.on_write = lambda data: sleep(.05) if data.startswith(b"G1 ") else None
    p.write_button.click()
    wait_for(lambda: any(command.startswith(b"G1 ") for command in transport.commands[previous:]))
    p.stop_button.click()
    wait_for(lambda: p.busy is None)
    assert b"\x18" in transport.commands[previous:] and not transport.closed
    assert p.device.position == (0, 0, 0) and tuple(p.frame) == (0, 0), (p.device, p.frame, p.report.text())
    assert "回到停靠点" in p.report.text() and not p.worker.retained_port
    assert p.dry_button.isEnabled() and p.registration is not None
    assert p.journal.read() == (0, False)  # stopped during approach on the fresh sheet
    p.set_document(replace(snap, snapshot_id="new", revision=1), 0, True)
    assert p.snapshot.revision == 1
finally:
    p.shutdown()
    w.dirty = False
    w.close()
"""
    result = run([sys.executable, "-c", code, str(tmp_path)],
                 env={**os.environ, "QT_QPA_PLATFORM": os.environ.get("INKSTRUCT_TEST_QT_PLATFORM", "offscreen"),
                      "PYTHONUTF8": "1"},
                 capture_output=True, text=True, encoding="utf-8", timeout=35)
    assert result.returncode == 0, result.stdout + result.stderr

def test_confirmed_page_region_reviews_recorded_writing_signal():
    from inkstruct.plotter.grbl import XYWindow
    from inkstruct.plotter.physical import MachinePage, MachineStroke

    points = ((8.35, 2.94), (8.58, 3.29), (8.52, 4.87), (8.56, 5.03))
    page = MachinePage(3, (MachineStroke("6", points, .25),), PaperRegistration((0, 0)))
    start = (9.32, 3.93)
    area = page.clearance_box(start, 2.)
    assert all(area.contains(p, inset=2.) for p in (*points, start))
    target = (-10., 25.)
    assert not area.contains(target)
    with_return = page.clearance_box(start, 2., return_target=target)
    assert all(with_return.contains(p, inset=2.) for p in (*points, start, target))
    reports = ["<Run|WPos:8.580,3.290,-1.590,0.000|Bf:0,1023|FS:3451,0>",
               "<Run|WPos:8.520,4.870,-1.590,0.000|Bf:6,1023|FS:1191,0|Pn:Y|Ov:100,100,100>"]
    for confirmed in (False, True):
        window = XYWindow(area if confirmed else None, -1.59, [points[0]])
        window.arm(points[1:])
        for report in reports:
            window.observe(decode_status(report))
        assert window.progress > 0


def test_page_four_pin_frame_with_unregistered_work_area():
    from inkstruct.plotter.grbl import XYWindow
    serial = SimulatedGrbl()
    link = GrblLink(serial)
    link.connect()
    link.motion_active = True
    link.xy_window = XYWindow(None, -1.590, [(7.860, 3.650)])
    link.xy_window.arm([(7.800, 5.230)])
    frame = "<Run|WPos:7.800,5.230,-1.590,0.000|Bf:7,1023|FS:1279,0|Pn:Y>"
    serial.responses.append(frame)
    link.pump()
    assert link.last_status.limits == "Y" and link.last_status.state == "Run"
    assert link.xy_window.progress == pytest.approx(link.xy_window.distance)
    serial.responses.append("ALARM:1")
    with pytest.raises(MachineError, match="ALARM:1"):
        link.pump()


def test_old_two_point_fit_and_work_positions_are_not_docking_evidence(tmp_path):
    from dataclasses import asdict
    import json
    from inkstruct.plotter.profiles import DeviceDatum, DeviceProfile, PlotterProfiles

    store = PlotterProfiles(tmp_path)
    profile = DeviceProfile("first", "N1", "test")
    old = asdict(profile)
    old.update(datum=asdict(DeviceDatum.create(profile, "旧纸角")), return_after_page=True,
               paper_calibration=(math.pi / 2, 1.1))
    legacy = {"devices": {"first": old}, "selected": "first",
              "placements": {"example": {"point": [3, 7], "body_point": [20, 30]}}}
    store.legacy_path.write_text(json.dumps(legacy), encoding="utf-8")
    original = store.legacy_path.read_bytes()
    loaded, = store.devices()
    assert loaded.axes == profile.axes and loaded.datum is None
    store.save(loaded)
    assert store.sheets(loaded) == {} and store.exchange_checkpoint(loaded) is None
    assert store.devices() == [loaded] and store.legacy_path.read_bytes() == original


@pytest.mark.parametrize("settings,limit", [
    (("$110=12000.000", "$111=15000 (Y max rate)"), 12000),
    (("$110=12000.000",), None),
    (("$110=12000", "$110=9000", "$111=15000"), None),
    (("$110=12000", "$111=4250.95"), 4250),
])
def test_xy_rate_limit_is_read_and_enforced(settings, limit):
    serial = SimulatedGrbl()
    serial.xy_settings = settings
    link = GrblLink(serial)
    link.connect()
    assert link.max_xy_feed == limit
    cap = limit or 5000
    before = list(serial.commands)
    with pytest.raises(ValueError, match="上限"):
        link.jog((1, 0), None, MotionControl(), feed=cap+1)
    assert not any(line.startswith(b"G1") for line in serial.commands[len(before):])
    link.jog((1, 0), WorkArea(-1, -1, 5, 5), MotionControl(), feed=cap)
    assert any(cmd.startswith(b"G1 X") and cmd.endswith(f"F{cap}\n".encode())
               for cmd in serial.commands)
