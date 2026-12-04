"""Exercise acknowledged Z with the first segment already queued on a real page path."""
from collections import deque

import pytest

from inkstruct.plotter.grbl import GrblLink, MotionControl, MachineError, PageInterrupted, PenDrive
from inkstruct.plotter.physical import PaperRegistration, WorkArea, position_page
from inkstruct.plotter.schema import PlotPage, PlotStroke
from test_plotter_machine import SimulatedGrbl


@pytest.mark.parametrize("drive", [PenDrive(), PenDrive(positive=True, up=4., down=10.)])
@pytest.mark.parametrize("outcome", ["ok", "alarm", "wrong_z_moving", "wrong_xy", "z_rejected"])
def test_page_accepts_descent_only_at_entry_and_preserves_progress(drive, outcome):
    serial = SimulatedGrbl()
    serial.position[:] = [10., 10., drive.up]
    link = GrblLink(serial, drive=drive)
    link.connect()
    points = ((10., 10.), (10.5, 10.), (10.5, 11.), (11., 11.))
    placed = position_page(PlotPage(0, 30, 30, (PlotStroke("corner", points),)), PaperRegistration((0., 0.)))
    first = (link.xy_command(points[1], 5000) + "\n").encode()
    second = (link.xy_command(points[2], 5000) + "\n").encode()
    down = f"G1 Z{drive.default:g} F{drive.writing_z_feed}\n".encode()
    journal = []

    class Journal:
        def save(self, number, check):
            journal.append((number, check))

    delayed = deque()
    report = serial.report
    def on_write(cmd):
        if cmd == down:
            assert journal == [(0, True)]
            if outcome == "z_rejected":
                serial.responses[-1] = "error:20"
        if cmd == first:
            assert delayed == deque()
            middle = (drive.up + drive.default) / 2.
            delayed.append(report("Run", f"10,10,{middle}"))
            if outcome == "alarm":
                delayed.append("ALARM:1")
            elif outcome == "wrong_z_moving":
                delayed.append(report("Run", f"10.5,10,{middle}"))
            elif outcome == "wrong_xy":
                delayed.append(report("Run", f"10,9.5,{drive.default}"))

    serial.report = lambda state, xyz: delayed.popleft() if delayed else report(state, xyz)
    serial.on_write = on_write
    def write():
        link.run_page(placed, WorkArea(0, 0, 30, 30), MotionControl(drive=drive), feed=5000, journal=Journal())

    if outcome == "ok":
        write()
        between = serial.trace[serial.trace.index(first):serial.trace.index(second)]
        assert not any(isinstance(v, str) and f",{drive.default}|WCO:" in v for v in between)
        assert serial.position == [11., 11., drive.up]
        assert journal == [(0, True), (1, False)]
    else:
        with pytest.raises(MachineError):
            write()
        assert journal == [(0, True)]
        assert serial.commands.count(down) == 1
        if outcome != "z_rejected":
            # Segments can already be in the planner before the next report.
            assert second in serial.commands
            assert not any(c.startswith(b"G1 Z") for c in serial.commands[serial.commands.index(first):])
    if outcome == "z_rejected":
        assert first not in serial.commands
    else:
        index = serial.trace.index(down)
        assert serial.trace[index:index+3] == [down, "ok", first]


def test_stalled_lowering_drains_queued_segment_before_recoverable_fault():
    serial = SimulatedGrbl()
    serial.position[:] = [10., 10., 0.]
    link = GrblLink(serial)
    link.connect()
    first = b"G1 X11.0000 Y10.0000 F5000\n"
    clock = [0.]
    def stall(cmd):
        if cmd.startswith(b"G1 X") and first in serial.commands:
            serial.position[:] = [10., 10., -.5]
        if cmd == b"?" and first in serial.commands:
            clock[0] += .25
    serial.on_write = stall
    real_clock = link.motion_time
    link.motion_time = lambda: real_clock() + clock[0]
    stroke = PlotStroke("corner", ((10, 10), (11, 10), (11, 11)))
    page = position_page(PlotPage(0, 30, 30, (stroke,)), PaperRegistration((0.,0.)))
    with pytest.raises(PageInterrupted) as failure:
        link.run_page(page, None, MotionControl(), feed=5000)
    assert failure.value.anchor.position == (10., 10., -.5)
    assert b"G4 P0\n" in serial.commands[serial.commands.index(first):]
    assert b"G1 X11.0000 Y11.0000 F5000\n" in serial.commands
