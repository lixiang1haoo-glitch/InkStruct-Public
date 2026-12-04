"""Windows desktop worker, with a simulated controller and a temporary stroke journal."""
from dataclasses import replace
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


def test_journal_preserves_admitted_strokes_separately_from_confirmed(tmp_path):
    journal = ProgressFile(tmp_path / "progress.json", 7)
    journal.save_range(2, 6)
    assert journal.read() == (2, True)
    assert journal.review_through() == 6
    journal.save(7, False)
    assert journal.read() == (7, False)
