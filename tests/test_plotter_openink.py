"""Windows desktop worker, with a simulated controller and a temporary stroke journal."""
from dataclasses import replace
import re
import sys

import pytest

from inkstruct.plotter.grbl import GrblLink, MotionControl, PenDrive
from inkstruct.plotter.openink import write_page
from inkstruct.plotter.physical import PaperRegistration, position_page
from inkstruct.plotter.profiles import DeviceProfile, PlotterProfiles
from inkstruct.plotter.schema import PlotPage, PlotStroke
from inkstruct.plotter.write_session import ProgressFile
from test_plotter_machine import SimulatedGrbl

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows OpenInk DLL")


@pytest.mark.parametrize("up,down", [(0., -1.6), (0., 4.), (2., 6.), (-1.57, -1.67), (11., 11.4)])
@pytest.mark.parametrize("dry", [True, False])
def test_registered_geometry_and_physical_pen_settings(tmp_path, up, down, dry):
    drive = PenDrive(positive=down > up, up=up, down=down)
    transport = SimulatedGrbl()
    transport.position[:] = [10., 10., up]
    transport.report = lambda state, coords: f"<{state}|WPos:{coords},90|WCO:0,0,0,90|Pn:XYZ>"
    profile = replace(DeviceProfile.create("测试", "SIM"), pen_drive=drive,
                      pen_heights=(("测试笔", down),), active_pen="测试笔")
    PlotterProfiles(tmp_path).save(transport.verified_profile(profile))
    saved, = PlotterProfiles(tmp_path).devices()
    link = GrblLink(transport, drive=saved.pen_drive)
    link.connect(saved.control_evidence, commissioning=True)
    assert link.control_verified and saved.writing_height == down
    job = position_page(PlotPage(0, 20, 20, (PlotStroke("line", ((1., 2.), (2., 3.))),)),
                        PaperRegistration((10., 9.)))
    journal = ProgressFile(tmp_path / "progress.json", 1)
    result = write_page(link, job, None, MotionControl(), feed=903, height=saved.writing_height, z_feed=744,
                        journal=None if dry else journal, dry_run=dry)
    down_line = f"G1 G90 Z{down:.3f} F744\n".encode()
    assert (down_line in transport.commands) == (not dry)
    assert b"G1 X11.000 Y11.000 F903\n" in transport.commands
    assert result.position == (12., 12., up)
    if not dry:
        assert journal.read() == (1, False)
        assert journal.review_through() == 1


@pytest.mark.parametrize("dry", [True, False])
def test_corexy_native_page_sends_cartesian_commands(tmp_path, dry):
    from inkstruct.plotter.grbl import COREXY_MOTOR_REPORT, ControlEvidence
    from inkstruct.plotter.physical import WorkArea
    from test_plotter_machine import CoreXYGrbl

    wire = CoreXYGrbl()
    wire.position[:] = [15., 5., 4.]
    drive = PenDrive(positive=True, up=4., down=5.)
    proof = ControlEvidence(wire.firmware, 1., 1., drive, xy_report=COREXY_MOTOR_REPORT)
    link = GrblLink(wire, drive=drive)
    link.connect(proof, confirm_stable=True)
    page = PlotPage(0, 30, 30, (PlotStroke("line", ((16., 6.), (18., 8.))),))
    job = position_page(page, PaperRegistration((0., 0.)))
    journal = ProgressFile(tmp_path / "corexy-progress.json", 1)
    result = write_page(link, job, WorkArea(0, 0, 30, 30), MotionControl(drive=drive), feed=900,
                        height=5., z_feed=744, dry_run=dry, journal=None if dry else journal)
    assert result.position == (18., 8., 4.)
    assert b"G1 X16.000 Y6.000 F900\n" in wire.commands
    assert (b"G1 G90 Z5.000 F744\n" in wire.commands) == (not dry)
    assert journal.read() == ((0 if dry else 1), False)


def test_journal_preserves_admitted_strokes_separately_from_confirmed(tmp_path):
    journal = ProgressFile(tmp_path / "progress.json", 7)
    journal.save_range(2, 6)
    assert journal.read() == (2, True)
    assert journal.review_through() == 6
    journal.save(7, False)
    assert journal.read() == (7, False)


@pytest.mark.parametrize("start", [0, 1])
def test_duplicate_xy_targets_are_removed_only_inside_the_pen_down_phase(tmp_path, start):
    from inkstruct.plotter.motion_timing import openink_motion_command_suffix

    wire = SimulatedGrbl()
    wire.position[:] = [10., 10., 0.]
    confirmed = []
    link = GrblLink(wire, progress=lambda done, total: confirmed.append(done))
    link.connect()
    page = PlotPage(0, 40, 30, (
        PlotStroke("line", ((10., 10.), (11., 10.), (11.0001, 10.), (14., 10.), (11., 10.))),
        PlotStroke("dot", ((11., 10.),)),
        PlotStroke("next", ((11., 10.), (11., 10.), (11.0002, 10.), (12., 10.))),
    ))
    job = position_page(page, PaperRegistration((0., 0.)))
    journal = ProgressFile(tmp_path / "progress.json", 3)
    result = write_page(link, job, None, MotionControl(), start=start, feed=900, journal=journal)
    assert result.position == (12., 10., 0.)
    assert confirmed == list(range(start + 1, 4)) and journal.read() == (3, False)
    moves = [c for c in wire.commands if c.startswith(b"G1 ")]
    assert len(moves) == openink_motion_command_suffix(job.strokes[start:])[0]
    queue = [c for c in moves if c.startswith(b"G1 X")]
    expected = ([10, 11, 14, 11] if not start else []) + [11, 11, 11, 12]
    assert queue == [f"G1 X{x:.3f} Y10.000 F900\n".encode() for x in expected]


@pytest.mark.parametrize("dry_run", [False, True])
def test_native_single_points_are_counted_without_ink_xy_motion(tmp_path, dry_run):
    wire = SimulatedGrbl()
    wire.position[:] = [10., 10., 0.]
    progress = []
    link = GrblLink(wire, progress=lambda done, total: progress.append((done, total)))
    link.connect()
    page = PlotPage(0, 30, 30, (
        PlotStroke("dot", ((12., 13.),)),
        PlotStroke("line", ((14., 15.), (15., 15.))),
        PlotStroke("other-dot", ((18., 15.),)),
    ))
    job = position_page(page, PaperRegistration((0., 0.)))
    journal = ProgressFile(tmp_path / "dot-progress.json", 3)
    result = write_page(link, job, None, MotionControl(), feed=900, dry_run=dry_run,
                        journal=None if dry_run else journal)
    assert result.position == (18., 15., 0.)
    assert progress == [(1, 3), (2, 3), (3, 3)]
    lowered = [i for i, cmd in enumerate(wire.commands) if re.match(rb"G1 G90 Z-", cmd)]
    if dry_run:
        assert not lowered and journal.read() == (0, False)
    else:
        assert len(lowered) == 3
        for index in (lowered[0], lowered[2]):
            motion = [cmd for cmd in wire.commands[index + 1:] if cmd.startswith(b"G1 ")]
            assert motion[0].startswith(b"G1 G90 Z0.000 ")
        assert journal.read() == (3, False)


@pytest.mark.parametrize("interrupted", [False, True])
def test_docking_without_a_work_rectangle_keeps_one_continuous_xy_leg(interrupted):
    from inkstruct.plotter import openink

    wire = SimulatedGrbl()
    wire.position[:] = [10., 10., 0.]
    link = GrblLink(wire)
    link.motion_engine = openink
    state = link.connect()
    control = MotionControl()
    wire.commands.clear()
    if interrupted:
        result, parked = link.park_interrupted_page(state, control, None, (65., 35.), 900)
        assert parked
    else:
        result = link.move_to((65., 35.), None, control, feed=900)
    assert result.position == (65., 35., 0.)
    assert [c for c in wire.commands if c.startswith(b"G1 X")] == [b"G1 X65.0000 Y35.0000 F900\n"]

@pytest.mark.parametrize("with_area", [False, True])
def test_native_manual_travel_uses_one_straight_command(with_area):
    from inkstruct.plotter import openink
    from inkstruct.plotter.physical import WorkArea

    wire = SimulatedGrbl()
    wire.position[:] = [10., 10., 0.]
    link = GrblLink(wire)
    link.motion_engine = openink
    link.connect()
    wire.commands.clear()
    area = WorkArea(0, 0, 80, 80) if with_area else None
    result = link.jog((55., 25.), area, MotionControl(), feed=900)
    assert result.position == (65., 35., 0.)
    assert [c for c in wire.commands if c.startswith(b"G1 X")] == [b"G1 X65.0000 Y35.0000 F900\n"]
    assert all(not c.startswith((b"$1=", b"G1 Z", b"G1 G90 Z")) for c in wire.commands)


def test_native_travel_does_not_submit_a_target_outside_the_work_area():
    from inkstruct.plotter import openink
    from inkstruct.plotter.grbl import MachineError
    from inkstruct.plotter.physical import WorkArea

    wire = SimulatedGrbl()
    wire.position[:] = [10., 10., 0.]
    link = GrblLink(wire)
    link.motion_engine = openink
    state = link.connect()
    with pytest.raises(MachineError, match="outside the working area"):
        openink.travel(link, state, [(80.1, 10.)], WorkArea(0, 0, 80, 80), 600, 0., MotionControl())
    assert not any(command.startswith(b"G1 X") for command in wire.commands)


@pytest.mark.parametrize("fault", ["offset", "z", "deviation"])
def test_native_manual_travel_rejects_changed_reference_and_deviation(fault):
    from inkstruct.plotter import openink
    from inkstruct.plotter.grbl import MachineError
    from inkstruct.plotter.physical import WorkArea

    wire = SimulatedGrbl()
    wire.position[:] = [10., 10., 0.]
    link = GrblLink(wire)
    link.motion_engine = openink
    link.connect()

    def disturb(command):
        if not command.startswith(b"G1 X"):
            return
        if fault == "offset":
            wire.report = lambda state, coords: f"<{state}|WPos:{coords}|WCO:0,1,0>"
        else:
            wire.position[{"z": 2, "deviation": 1}[fault]] += 1.

    wire.on_write = disturb
    with pytest.raises(MachineError, match="outside the expected path"):
        link.jog((7., 0.), WorkArea(0, 0, 80, 80), MotionControl(), feed=600)
    assert not wire.closed
