"""Exercise notebook turning through the real menu, alignment UI and simulated GRBL."""

from dataclasses import replace
from io import BytesIO
import json
from math import pi
from time import monotonic
from types import SimpleNamespace
from zipfile import ZipFile

from PySide6 import QtCore, QtTest, QtWidgets

from inkstruct.document.flow_template import FlowTemplate, PageLayout
from inkstruct.document.schema import PageProfile
from inkstruct.editor.machine_alignment import AlignmentDialog, PageOrientationDialog
from inkstruct.editor.machine_panel import MachinePanel
from inkstruct.editor.plot_task_preview import PlotTaskPreview
from inkstruct.editor.plugin_library import PluginLibrary
from inkstruct.editor.plugin_ui import PlotPluginDialog
from inkstruct.editor.position_markers import paper_landmarks
from inkstruct.plotter.physical import WorkArea
from inkstruct.plotter.page_orientation import ParityOrientation
from inkstruct.plotter.profiles import DeviceAxes, DeviceDatum, DeviceProfile, PageAlignment
from inkstruct.plotter.qt_connection import N1Worker
from inkstruct.scene.schema import LayoutSnapshot, Page, PaintOp
from test_plotter_machine import SimulatedGrbl


def orientation_package():
    declaration = {
        "manifest_version": 1, "id": "org.example.rotation", "name": "转向测试", "version": "1.0.0",
        "host": {"min": "0.2.10"}, "ui": "rotation.json",
    }
    ui = {
        "schema_version": 1, "permissions": ["ui.contribute", "plotter.plan.read", "plotter.orientation.propose"],
        "commands": [{"id": "turn", "label": "转向", "open_view": "rotation",
                      "placements": [{"surface": "plotter.menu", "anchor": "plotter.operations",
                                      "position": "within", "overflow": "more"}],
                      "enabled_when": ["plotter.page_ready"]}],
        "views": [{"id": "rotation", "kind": "plotter.page_orientation",
                   "title": "转向测试", "context": "plotter.page_task"}],
    }
    content = BytesIO()
    with ZipFile(content, "w") as package:
        package.writestr("plugin.json", json.dumps(declaration))
        package.writestr("rotation.json", json.dumps(ui))
    return content.getvalue()


def test_orientation_requires_new_alignment_and_trial_preserving_paint_order(tmp_path, monkeypatch):
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    sim = SimulatedGrbl()
    sim.xy_settings = ("$11=0.010", "$110=8000", "$111=8000", "$112=8000", "$120=3000", "$121=3000", "$122=3000")
    monkeypatch.setattr("inkstruct.editor.machine_panel.workspace_for", lambda _: tmp_path)
    panel = MachinePanel(None, worker_factory=lambda p: N1Worker(p, serial_factory=lambda _: sim),
                         ports=lambda: [SimpleNamespace(portName=lambda: "test")])
    library = PluginLibrary(tmp_path, panel)
    profile = DeviceProfile("test", "N1 模拟设备", "test")
    datum = replace(DeviceDatum.create(profile, "停靠点"), boot_mode="zero")
    panel.save_profile(replace(sim.verified_profile(profile), datum=datum))
    pages = tuple(Page(i, (), (PaintOp(f"{i}-a", ((8., 7.), (12., 9.)), .25),
                               PaintOp(f"{i}-b", ((42., 27.), (44., 31.)), .25))) for i in range(2))
    snapshot = LayoutSnapshot("rotation", "key", "doc", 0, PageProfile(70., 60., 5.),
                              pages, (), "resources", "test")
    panel.confirm = lambda *_: True
    paper_origin = (18., 16.)

    def wait(condition):
        end = monotonic() + 15
        while not condition():
            assert monotonic() < end, (panel.busy, panel.report.text(), panel.primary_hint.text())
            QtTest.QTest.qWait(10)

    def answer_orientation():
        dialog = app.activeModalWidget()
        assert isinstance(dialog, PageOrientationDialog)
        assert dialog.canvas.orientation == 180 and not dialog.canvas.plan.isEmpty()
        assert dialog.canvas.points == [("纸面原点", paper_origin)]
        assert dialog.canvas.orient(QtCore.QPointF(*paper_origin)) == QtCore.QPointF(52, 44)
        dialog.findChild(QtWidgets.QPushButton, "apply_page_orientation").click()

    def record_rotation(origin, angle, *, unmarked=False):
        dialog = app.activeModalWidget()
        assert isinstance(dialog, AlignmentDialog) and dialog.orientation == angle
        if unmarked:
            assert dialog.mark is None and not dialog.record.isEnabled()
        else:
            assert dialog.mark.a == origin
        dialog.canvas.view.zoom = 1.75
        click = dialog.canvas.drawing_transform().map(dialog.canvas.orient(QtCore.QPointF(*origin)))
        dialog.canvas.ink_clicked(click)
        assert dialog.mark.a == origin
        dialog.record.click()

    def rotate_alignment(origin, angle=180, *, unmarked=False):
        QtCore.QTimer.singleShot(35, lambda: record_rotation(origin, angle, unmarked=unmarked))
        panel.align_button.click()
        wait(lambda: panel.job and not panel.busy)

    try:
        panel.set_document(snapshot, 0, True)
        panel.show()
        panel.refresh_ports()
        panel.link_button.click()
        wait(lambda: panel.device and not panel.busy)
        panel.confirm_physical_dock()
        wait(lambda: panel.datum_located and not panel.busy)
        key = panel.sheet_context()[0]
        panel.measure_sheet(key, PageAlignment(paper_origin), panel.device)
        wait(lambda: panel.job and not panel.busy)
        place = panel.store.sheet(panel.profile, key)
        assert not any(action.text().startswith("转向") for action in panel.plugin_commands.menu.actions())
        library.install_online(orientation_package())
        assert not any(action.text().startswith("转向") for action in panel.plugin_commands.menu.actions())
        library.toggle.setChecked(True)
        action = next(action for action in panel.plugin_commands.menu.actions() if action.text() == "转向…")

        commands = len(sim.commands)
        QtCore.QTimer.singleShot(35, answer_orientation)
        action.trigger()
        assert len(sim.commands) == commands
        assert panel.page_orientation == 180 and panel.job is None and not panel.write_button.isEnabled()
        assert panel.task_summary.direction.isVisible()
        heading, = panel.studio_panel.orientation_menu.actions()
        assert heading.text() == "转向…" and heading.isEnabled()
        assert panel.orientation_reset.isVisible() and panel.align_button.text() == "重新对位…"
        rotate_alignment(paper_origin)
        job = panel.job
        mx, my = panel.registration.origin
        for placed, stroke in zip(job.strokes, panel.paper_page.strokes, strict=True):
            assert placed.name == stroke.stroke_id
            assert placed.points == tuple((mx + paper_origin[0] - x, my + paper_origin[1] - y)
                                          for x, y in stroke.points)
        landmarks = paper_landmarks(panel, panel.registration)
        assert panel.registration.place(landmarks["dock"].point) == panel.frame
        assert landmarks["tip"].point == paper_origin
        assert panel.store.sheet(panel.profile, key) == place
        assert panel.placement_details()["orientation"] == 180
        assert panel.orientation_trial_needed() and not panel.write_button.isEnabled()
        assert panel.next_action.text() == panel.dry_button.text()
        assert "请先" in panel.primary_hint.text() and "已完成" not in panel.primary_hint.text()
        panel.confirmed_area = WorkArea(-1, -1, 30, 30)
        assert not panel.run_job("dry")
        assert "超出" in panel.report.text()
        panel.confirmed_area = WorkArea(-60, -60, 72, 62)
        start = len(sim.commands)
        assert panel.run_job("dry")
        wait(lambda: not panel.busy)
        assert not panel.orientation_trial_needed() and panel.write_button.isEnabled(), (
            panel.report.text(), panel.primary_hint.text(), panel.device, panel.job)
        assert "试走已完成" in panel.primary_hint.text() and panel.write_button.icon().isNull()
        assert not any(row.startswith(b"G1 G90 Z-") for row in sim.commands[start:])
        panel.original_order.setChecked(True)
        assert panel.orientation_trial_needed() and not panel.write_button.isEnabled()
        assert tuple(stroke.name for stroke in panel.job.strokes) == tuple(stroke.stroke_id for stroke in panel.raw_page.strokes)
        assert panel.run_job("dry")
        wait(lambda: not panel.busy)
        expected = panel.job.strokes[1].points[0]
        lowers = []

        def record_write(command):
            if command.startswith(b"G1 G90 Z-"):
                lowers.append(tuple(sim.position[:2]))

        def select_resume():
            dialog = app.activeModalWidget()
            assert isinstance(dialog, PlotPluginDialog)
            dialog.findChild(QtWidgets.QSlider, "seek").setValue(2)
            preview = dialog.findChild(PlotTaskPreview, "preview")
            assert preview.selected == 1 and preview.transform().m11() < 0 and preview.transform().m22() < 0
            dialog.findChild(QtWidgets.QPushButton, "submit").click()

        sim.on_write = record_write
        QtCore.QTimer.singleShot(35, select_resume)
        panel.findChild(QtWidgets.QPushButton, "plugin-resume").click()
        wait(lambda: not panel.busy)
        assert lowers == [expected]
        assert panel.journal.read() == (2, False)
        assert json.loads(panel.journal.path.read_bytes())["placement"]["orientation"] == 180
        panel.follow_page(1)
        wait(lambda: panel.paper_page and panel.paper_page.index == 1)
        assert panel.page_orientation is None
        panel.follow_page(0)
        wait(lambda: panel.paper_page and panel.paper_page.index == 0)
        assert panel.page_orientation == 180 and panel.job is None
        assert panel.select_page_orientation(0)
        assert panel.job is None and not panel.write_button.isEnabled()
        assert panel.store.sheet(panel.profile, key) == place
        rotate_alignment(paper_origin, 0)
        assert panel.registration.cosine == 1 and panel.orientation_trial_needed()

        faces = tuple(PageLayout(key, key) for key in ("cover", "left", "right"))
        left_origin, right_origin = (11., 9.), (37., 22.)
        template = FlowTemplate(kind="custom", mode="preprinted", width_mm=70, height_mm=60,
                                layouts=faces, start_pages=("cover",), loop_pages=("left", "right"),
                                paper_origins=(("left", PageAlignment(left_origin)),
                                               ("right", PageAlignment(right_origin))))
        book = replace(snapshot, document_id="book", pages=tuple(
            replace(pages[i % 2], index=i) for i in range(5)))
        panel.set_document(book, 0, True, template)
        wait(lambda: panel.snapshot is book and panel.paper_page.index == 0)

        def choose_pattern():
            dialog = app.activeModalWidget()
            assert isinstance(dialog, PageOrientationDialog)
            assert dialog.canvas.points == []
            dialog.scopes.setCurrentIndex(dialog.scopes.findData("even"))
            assert dialog.loop_check.isVisible()
            dialog.loop_check.setChecked(True)
            assert dialog.rule == ParityOrientation("even", True) and dialog.canvas.orientation == 0
            dialog.findChild(QtWidgets.QPushButton, "apply_page_orientation").click()

        QtCore.QTimer.singleShot(35, choose_pattern)
        menu = panel.studio_panel.orientation_menu
        next(a for a in menu.actions() if a.text() == "转向…").trigger()
        assert panel.page_orientation is None

        def flagged():
            return [i+1 for i in range(panel.page_list.count()) if panel.page_list.item(i).font().bold()]

        assert flagged() == [2, 4]
        assert "旋转 180°" in panel.page_list.item(1).text()
        assert "旋转 180°" not in panel.page_list.item(2).text()
        panel.follow_page(1)
        wait(lambda: panel.paper_page.index == 1)
        assert panel.page_orientation == 180 and panel.job is None and not panel.write_button.isEnabled()
        panel.preview_button.click()
        assert panel.preview.coords is None and panel.preview.display_coords.cosine == -1
        assert panel.preview.mark_points == ((59., 51.),) and panel.preview.dock is None
        left_key = panel.sheet_context()[0]
        left_before = panel.store.sheet(panel.profile, left_key)
        assert left_before == {"mark": list(left_origin)}
        rotate_alignment(left_origin)
        assert panel.store.sheet(panel.profile, left_key) == left_before
        assert panel.preview.coords is panel.registration
        assert panel.preview.mark_points == (panel.registration.origin,) and panel.preview.dock == panel.frame
        assert panel.set_orientation_rule(ParityOrientation("odd", True))
        assert flagged() == [3, 5] and panel.page_orientation == 0 and panel.job is None
        panel.follow_page(2)
        wait(lambda: panel.paper_page.index == 2)
        assert panel.page_orientation == 180
        assert panel.turning_paper_mark().a == right_origin
        assert panel.preview.mark_points == ((33., 38.),)
        assert panel.set_orientation_rule(None)
        assert flagged() == [] and panel.page_orientation == 0 and panel.job is None

        panel.follow_page(0)
        wait(lambda: panel.paper_page.index == 0)
        assert panel.select_page_orientation(180)
        assert panel.preview.mark_points == ()
        rotate_alignment((20., 16.), unmarked=True)
        cover_registration = panel.registration
        assert panel.set_orientation_rule(ParityOrientation("even", True))
        assert panel.page_orientation == 180 and panel.registration is cover_registration
    finally:
        panel.shutdown()
        panel.close()
        library.close()


def test_placement_inverse_handles_rotated_swapped_and_scaled_device_axes():
    axes = DeviceAxes(x_scale=1.25, y_scale=.8, swap=True, mirror_y=True)
    registration = axes.register((30, 21), (55, 44), angle=pi, scale=1.1)
    assert registration.unplace(registration.origin) == (30, 21)
    for point in ((0, 0), (41, 69), (-10, 10)):
        assert registration.unplace(registration.place(point)) == point
