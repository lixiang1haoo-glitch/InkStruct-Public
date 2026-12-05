"""Regression coverage for persistent pen-on-paper checkpoints and conservative routing."""

import pytest

from inkstruct.plotter.grbl import GrblLink, MotionControl
from inkstruct.plotter.export import route_page
from inkstruct.plotter.physical import PaperRegistration, position_page
from inkstruct.plotter.schema import PlotPage, PlotStroke
from inkstruct.plotter.write_session import ProgressFile, lengths
from test_plotter_machine import SimulatedGrbl


def sample():
    return PlotPage(0, 70, 60, tuple(
        PlotStroke(str(i), ((x, y), (x + 1, y)), execution_domain="drawing" if 0 < i < 5 else str(i))
        for i, (x, y) in enumerate(((5, 5), (40, 5), (7, 6), (39, 6), (8, 6), (45, 5)))))


def test_routing_preserves_text_and_segments():
    page = sample()
    result = route_page(page, optimize=True).page
    assert lengths(result.strokes)[0] < lengths(page.strokes)[0]
    assert (result.strokes[0], result.strokes[-1]) == (page.strokes[0], page.strokes[-1])
    geometry = lambda p: {s.stroke_id: frozenset(s.points) for s in p.strokes}
    assert geometry(page) == geometry(result)


@pytest.mark.parametrize("already_complete", [False, True])
def test_dropped_connection_reopen_and_resume(tmp_path, already_complete):
    page = sample()
    machine = position_page(route_page(page, optimize=True).page, PaperRegistration((0, 0)))
    args = tmp_path, "document", page, "pdf", "device"
    first = ProgressFile.for_page(*args)
    transport = SimulatedGrbl()
    link = GrblLink(transport)
    link.connect()
    def drop(data):
        if data.startswith(b"G1 Z-") and first.read() == (3, True):
            raise OSError("USB removed")
    transport.on_write = drop
    with pytest.raises(OSError, match="USB removed"):
        link.run_page(machine, None, MotionControl(), journal=first)
    journal = ProgressFile.for_page(*args)
    assert journal.read() == (3, True)
    assert ProgressFile.for_page(tmp_path,"edited",page,"pdf","device").read() == (0, False)
    start = 3 + int(already_complete)
    resumed = SimulatedGrbl()
    second = GrblLink(resumed)
    second.connect()
    second.run_page(machine, None, MotionControl(), journal=journal, start=start, height=-.8)
    assert journal.read() == (len(page.strokes), False)
    assert resumed.commands.count(b"G1 Z-0.8 F5000\n") == len(page.strokes) - start
    targets = []
    down = False
    for command in resumed.commands:
        if command.startswith(b"G1 Z"):
            down = command.startswith(b"G1 Z-")
        elif down and command.startswith(b"G1 X"):
            targets.append(command)
    expected = [second.xy_command(s.points[-1], 5000).encode() + b"\n" for s in machine.strokes[start:]]
    assert targets == expected


def test_discard_incomplete_page_clears_only_its_resume_record(tmp_path, monkeypatch):
    from PySide6 import QtWidgets
    from inkstruct.editor.machine_panel import MachinePanel
    from inkstruct.plotter.profiles import DeviceProfile

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    panel = MachinePanel(None, ports=lambda: [])
    panel.set_workspace(tmp_path)
    profile = DeviceProfile.create("N1", "SIM")
    panel.save_profile(profile)
    page = sample()
    current = ProgressFile.for_page(tmp_path, "doc", page, "first", profile.id)
    other = ProgressFile.for_page(tmp_path, "doc", page, "repeat", profile.id)
    current.save(2, True)
    other.save(1, False)
    panel.raw_page = page
    panel.prepared = (current, route_page(page, optimize=True).page)
    panel.prepare_session()
    panel.refresh_buttons()
    assert panel.incomplete_job and not panel.discard_job_button.isHidden()
    monkeypatch.setattr(panel, "confirm", lambda *_: False)
    panel.discard_job_button.click()
    assert current.read() == (2, True)
    monkeypatch.setattr(panel, "confirm", lambda *_: True)
    panel.discard_job_button.click()
    assert not current.path.exists() and (panel.done, panel.uncertain) == (0, False)
    assert other.read() == (1, False)
    assert panel.discard_job_button.isHidden() and panel.original_order.isEnabled()
    panel.shutdown()
    panel.close()
    app.processEvents()
