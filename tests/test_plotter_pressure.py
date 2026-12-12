"""Pressure stays attached to placed strokes through routing and Z execution."""
from dataclasses import replace
import json

import pytest

from inkstruct.plotter.export import route_page
from inkstruct.plotter.grbl import GrblLink, MachineError, MotionControl, PenDrive, Status, XYWindow
from inkstruct.plotter.physical import PaperRegistration, WorkArea, position_page
from inkstruct.plotter.pressure import PressureHeights
from inkstruct.plotter.schema import PlotPage, PlotStroke

from test_plotter_machine import MachinePositionGrbl, SimulatedGrbl


def fixture_page():
    return PlotPage(0, 70, 40, (
        PlotStroke("vary", ((28., 10.), (14., 10.), (10., 10.), (8., 10.)),
                   pressures=(0., None, .5, 1.)),
        PlotStroke("fixed", ((34., 15.), (37., 18.))),
        PlotStroke("dot", ((40., 20.),) * 2, pressures=(.2, 1.)),
    ))


def test_pressure_moves_with_reversed_strokes_and_handles_missing_samples():
    page = fixture_page()
    routed = route_page(page, optimize=True).page
    variable = next(s for s in routed.strokes if s.stroke_id == "vary")
    assert variable.points == page.strokes[0].points[::-1]
    assert variable.pressures == (1., .5, None, 0.)
    placed = position_page(routed, PaperRegistration((0., 0.), (0., 0.)))
    heights = PressureHeights(-1., -2.)
    assert heights.for_stroke(next(s for s in placed.strokes if s.name == "vary")) == (-2., -1.5, -1.389, -1.)
    assert heights.for_stroke(next(s for s in placed.strokes if s.name == "dot")) == (-2.,)
    assert not heights.for_stroke(next(s for s in placed.strokes if s.name == "fixed"))


@pytest.mark.parametrize("simulator,drive,light,heavy", [
    (SimulatedGrbl, PenDrive(), -1.25, -2.0),
    (MachinePositionGrbl, PenDrive(positive=True), 3., 4.),
])
def test_pressure_serial_preserves_pen_up_travel_and_default_height(simulator, drive, light, heavy):
    serial = simulator()
    report = []
    link = GrblLink(serial, drive=drive, progress=lambda done, total: report.append((done, total)))
    link.connect()
    page = position_page(fixture_page(), PaperRegistration((0., 0.), (0., 0.)))
    area = WorkArea(-60., -60., 90., 90.)
    profile = PressureHeights(light, heavy)
    link.run_page(page, area, MotionControl(drive=drive), feed=600, pressure=profile, dry_run=True)
    assert not any(b" X" in command and b" Z" in command for command in serial.commands)
    serial.commands.clear()
    report.clear()
    link.run_page(page, area, MotionControl(drive=drive), feed=600, pressure=profile)
    mixed = [command for command in serial.commands if b" X" in command and b" Z" in command]
    assert len(mixed) == 4
    assert report == [(1, 3), (2, 3), (3, 3)]
    assert link.last_status.position[2] == drive.up
    assert any(b" Z" in command and b" X" not in command and f"Z{drive.default:g}".encode() in command
               for command in serial.commands)


def test_invalid_height_rejected_before_motion_and_feedback_checks_z():
    serial = SimulatedGrbl()
    link = GrblLink(serial)
    page = position_page(fixture_page(), PaperRegistration((0., 0.), (0., 0.)))
    with pytest.raises(ValueError, match="重笔"):
        link.run_page(page, None, MotionControl(), pressure=PressureHeights(-2., -1.))
    assert serial.commands == []
    window = XYWindow(WorkArea(-1., -1., 12., 2.), -2., [(0., 0.)], ramp_from=-1.)
    window.arm(((10., 0.),))
    correct = Status("Run", (5., 0., -1.5), (0., 0., 0.), "")
    window.observe(correct)
    assert window.progress == 5.
    with pytest.raises(MachineError, match="压力"):
        window.observe(replace(correct, position=(5., 0., -1.)))


def test_plugin_settings_and_native_serial_job(tmp_path, monkeypatch):
    from io import BytesIO
    from pathlib import Path
    from time import monotonic
    from types import SimpleNamespace
    from zipfile import ZipFile

    from PySide6 import QtCore, QtTest, QtWidgets

    from inkstruct.document.schema import PageProfile
    from inkstruct.editor.machine_panel import MachinePanel
    from inkstruct.editor.plugin_library import PluginLibrary
    from inkstruct.editor.pressure_dialog import PressureDialog
    from inkstruct.plotter.profiles import DeviceDatum, DeviceProfile, PageAlignment, PlotterProfiles
    from inkstruct.plotter.qt_connection import N1Worker
    from inkstruct.scene.schema import LayoutSnapshot, Page, PaintOp

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    source = Path(__file__).resolve().parents[1] / "examples/plugins/writing-pressure"
    package = BytesIO()
    with ZipFile(package, "w") as archive:
        for name in ("plugin.json", "pressure.ui.json"):
            archive.writestr(name, (source / name).read_bytes())
    wire = SimulatedGrbl()
    wire.xy_settings = ("$11=0.010", "$110=8000", "$111=8000", "$112=8000", "$120=3000", "$121=3000", "$122=3000")
    monkeypatch.setattr("inkstruct.editor.machine_panel.workspace_for", lambda _: tmp_path)
    panel = MachinePanel(None, worker_factory=lambda parent: N1Worker(parent, serial_factory=lambda _: wire),
                         ports=lambda: [SimpleNamespace(portName=lambda: "SIM")])
    library = PluginLibrary(tmp_path, panel)
    profile = DeviceProfile("test", "模拟设备", "SIM", pen_drive=PenDrive(down=-1.25))
    panel.save_profile(replace(wire.verified_profile(profile),
                               datum=replace(DeviceDatum.create(profile, "停靠点"), boot_mode="zero")))
    ops = tuple(PaintOp(stroke.stroke_id, stroke.points, stroke.width_mm, pressures=stroke.pressures)
                for stroke in fixture_page().strokes)
    snapshot = LayoutSnapshot("pressure", "key", "doc", 0, PageProfile(70., 40., 4.),
                              (Page(0, (), ops),), (), "resources", "test")
    accepted = []

    def confirm(title, text, checkbox=None):
        accepted.append(text)
        return True

    panel.confirm = confirm

    def wait(condition):
        end = monotonic() + 14
        while not condition():
            assert monotonic() < end, (panel.busy, panel.report.text(), panel.primary_hint.text())
            QtTest.QTest.qWait(10)

    def configure(*, save=True):
        dialog = app.activeModalWidget()
        try:
            assert isinstance(dialog, PressureDialog)
            assert dialog.apply.isEnabled() is (not save)
            assert not dialog.records["light"][1].isEnabled()
            assert not dialog.test_line.isEnabled()
            if save:
                x, y = panel.device.position[:2]
                dialog.xy.step.setCurrentIndex(dialog.xy.step.findData(2))
                dialog.xy.feed.setCurrentIndex(dialog.xy.feed.findData(500))
                dialog.xy.buttons[(1, 0)].click()
                wait(lambda: not dialog.pending and not panel.busy)
                dialog.xy.buttons[(0, 1)].click()
                wait(lambda: not dialog.pending and not panel.busy)
                assert panel.device.position[:2] == pytest.approx((x + 2, y + 2))
                assert panel.pen_raised
            start = len(wire.commands)
            dialog.normal.click()
            wait(lambda: not dialog.pending and not panel.busy)
            assert panel.device.position[2] == -1.25
            assert all(b" X" not in command and b" Y" not in command for command in wire.commands[start:])
            if save:
                x, y = panel.device.position[:2]
                assert dialog.test_line.isEnabled()
                original_area = panel.confirmed_area
                panel.confirmed_area = WorkArea(x - 1, y - 1, x + 2, y + 1)
                start = len(wire.commands)
                try:
                    dialog.test_line.click()
                    wait(lambda: not dialog.pending and not panel.busy)
                    assert "超出已确认的工作范围" in dialog.detail.text()
                    assert not dialog.records["light"][1].isEnabled()
                    assert not any(b" X" in command or b" Y" in command for command in wire.commands[start:])
                finally:
                    panel.confirmed_area = original_area
                dialog.normal.click()
                wait(lambda: not dialog.pending and not panel.busy)
                start = len(wire.commands)
                dialog.test_line.click()
                wait(lambda: not dialog.pending and not panel.busy)
                assert panel.device.position[:2] == pytest.approx((x + 3, y))
                assert panel.pen_raised and not dialog.test_line.isEnabled()
                assert any(b"F500" in command and b" X" in command for command in wire.commands[start:])
                assert dialog.written_height == -1.25
                dialog.records["light"][1].click()
                wait(lambda: not dialog.pending and not panel.busy)
                assert dialog.heights["light"] == -1.25
                dialog.normal.click()
                wait(lambda: not dialog.pending and not panel.busy)
            dialog.lower.click()
            wait(lambda: not dialog.pending and not panel.busy)
            assert panel.device.position[2] == -1.3
            dialog.records["heavy"][1].click()
            wait(lambda: not dialog.pending and not panel.busy)
            assert dialog.heights["heavy"] == -1.3
            assert dialog.apply.isEnabled()
            if not save:
                dialog.lower.click()
                wait(lambda: not dialog.pending and not panel.busy)
                dialog.records["heavy"][1].click()
                wait(lambda: not dialog.pending and not panel.busy)
                dialog.reject()
            else:
                dialog.apply.click()
            wait(lambda: not dialog.isVisible())
            assert panel.pen_raised and panel.device.position[2] == panel.profile.pen_drive.up
        except Exception as error:
            outcomes.append(error)
        finally:
            if isinstance(dialog, PressureDialog) and dialog.isVisible():
                dialog.done(QtWidgets.QDialog.DialogCode.Rejected)

    outcomes = []
    try:
        panel.show()
        library.show()
        panel.refresh_ports()
        library.install_online(package.getvalue())
        assert library.options_button.isVisible() and not library.options_button.isEnabled()
        assert not any("书写压力变换" in action.text() for action in panel.plugin_commands.menu.actions())
        library.toggle.setChecked(True)
        assert library.options_button.isEnabled()
        assert not any("书写压力变换" in action.text() for action in panel.plugin_commands.menu.actions())
        panel.link_button.click()
        wait(lambda: panel.device and not panel.busy)
        panel.confirm_physical_dock()
        wait(lambda: panel.datum_located and not panel.busy)
        assert panel.paper_page is None
        for save in (True, False):
            QtCore.QTimer.singleShot(30, lambda: configure(save=save))
            library.options_button.click()
            if outcomes:
                raise outcomes[0]
        stored = PlotterProfiles(tmp_path)
        owner = library.selected().contribution.plugin_id
        assert stored.pressure_mapping(panel.profile, owner) == PressureHeights(-1.25, -1.3)
        assert stored.pressure_mapping(replace(panel.profile, pen_drive=PenDrive(down=-1.1)), owner) is None
        panel.set_document(snapshot, 0, True)
        panel.measure_sheet(panel.sheet_context()[0], PageAlignment((0, 0)), panel.device)
        wait(lambda: panel.job and not panel.busy)
        assert panel.pressure_for(panel.job) == PressureHeights(-1.25, -1.3)
        start = len(wire.commands)
        panel.dry_button.click()
        wait(lambda: not panel.busy)
        assert not any(b" X" in command and b" Z" in command for command in wire.commands[start:])
        before = list(accepted)
        panel.write_button.click()
        wait(lambda: not panel.busy)
        assert any(b" X" in command and b" Z" in command for command in wire.commands[start:])
        assert panel.journal.read() == (3, False)
        assert panel.device.position[2] == panel.profile.pen_drive.up
        assert accepted == before
        library.toggle.setChecked(False)
        assert panel.pressure_for(panel.job) is None
    finally:
        panel.shutdown()
        library.close()
        panel.close()


def test_legacy_pressure_command_opens_from_settings():
    from inkstruct.editor.plugin_catalog import read_declaration

    manifest = {"id": "org.inkstruct.writing-pressure", "manifest_version": 1,
                "host": {"min": "0.2.12"}, "ui": "pressure.json"}
    view = {"id": "pressure", "kind": "plotter.pressure_mapping", "context": "plotter.page_task",
            "title": "书写压力变换"}
    ui = {"schema_version": 1, "permissions": ["ui.contribute", "plotter.plan.read", "plotter.pressure.propose"],
          "views": [view], "commands": [{"id": "writing-pressure", "label": "书写压力变换",
                                        "open_view": "pressure", "enabled_when": [],
                                        "placements": [{"surface": "plotter.menu", "anchor": "plotter.operations",
                                                        "position": "within", "overflow": "more"}]}]}
    files = {"plugin.json": manifest, "pressure.json": ui}
    plugin = read_declaration(lambda name: json.dumps(files[name]).encode())
    assert plugin.settings_view == view
    assert plugin.commands == ()
    view["context"] = "plugin.settings"
    ui["settings_view"] = "pressure"
    with pytest.raises(ValueError, match="只能从插件库打开"):
        read_declaration(lambda name: json.dumps(files[name]).encode())
