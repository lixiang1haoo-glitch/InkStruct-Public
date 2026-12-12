"""Verify the declared resume command against the real Qt panel and simulated serial."""

import os
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.parametrize("original", [False, True])
def test_resume_plugin_starts_at_the_previewed_stroke(tmp_path, original):
    result = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", __file__, str(tmp_path), str(int(original))],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"}, capture_output=True, text=True, encoding="utf-8", timeout=75,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def exercise(folder, original):
    from dataclasses import replace
    import json
    from math import isclose
    from time import monotonic
    from types import SimpleNamespace
    from unittest.mock import patch
    from zipfile import ZipFile
    from PySide6 import QtCore, QtTest, QtWidgets
    from inkstruct.document.schema import PageProfile
    from inkstruct.editor.machine_alignment import AlignmentDialog
    from inkstruct.editor.machine_panel import MachinePanel
    from inkstruct.editor.plugin_catalog import BUNDLED, read_declaration
    from inkstruct.editor.plugin_library import PluginLibrary
    from inkstruct.editor.plugin_ui import PlotPluginDialog
    from inkstruct.editor.plot_task_preview import PlotTaskPreview
    from inkstruct.plotter.grbl import ControlEvidence, PenDrive
    from inkstruct.plotter.profiles import DeviceDatum, DeviceProfile, PageAlignment
    from inkstruct.plotter.qt_connection import N1Worker
    from inkstruct.plotter.schema import PlotPage, PlotStroke
    from inkstruct.scene.schema import LayoutSnapshot, Page, PaintOp
    from test_plotter_machine import SimulatedGrbl

    app = QtWidgets.QApplication([])
    QtCore.QSettings.setDefaultFormat(QtCore.QSettings.Format.IniFormat)
    QtCore.QSettings.setPath(QtCore.QSettings.Format.IniFormat, QtCore.QSettings.Scope.UserScope, str(folder))
    mock = SimulatedGrbl()
    mock.xy_settings = ("$11=0.010", "$110=8000", "$111=8000", "$112=8000", "$120=3000", "$121=3000", "$122=3000")
    with patch("inkstruct.editor.machine_panel.workspace_for", return_value=folder):
        p = MachinePanel(None, worker_factory=lambda parent: N1Worker(parent, serial_factory=lambda _: mock),
                         ports=lambda: [SimpleNamespace(portName=lambda: "test")])
    if original:
        manifest = json.loads((BUNDLED / "plugin.json").read_bytes())
        manifest.pop("options_schema", None)
        manifest["id"] = "org.example.other-command"
        ui = json.loads((BUNDLED / manifest["ui"]).read_bytes())
        command = ui["commands"][0]
        command["id"] = "example-command"
        command["label"] = "选择本页需要续写的笔画"
        command["placements"][0]["position"] = "before"
        command["placements"].append({"surface": "plotter.menu", "anchor": "plotter.operations",
                                      "position": "within", "overflow": "more"})
        plugins = folder / "plugins"
        plugins.mkdir(exist_ok=True)
        with ZipFile(plugins / "example-command.inkplugin", "w") as package:
            package.writestr("plugin.json", json.dumps(manifest))
            package.writestr(manifest["ui"], json.dumps(ui))
    p.set_workspace(folder)
    known = DeviceProfile("id", "N1", "test")
    datum = replace(DeviceDatum.create(known, "停靠点"), boot_mode="zero")
    p.save_profile(replace(known, control_evidence=ControlEvidence(mock.firmware, 1., 1., PenDrive(), "work"),
                           datum=datum))
    p.confirm = lambda *_: True
    points = [(12, 12), (54, 45), (14, 13), (48, 42), (17, 12), (45, 44), (19, 14), (40, 41)]
    selected = (Page(index=0, fragments=(), paint_ops=tuple(
        PaintOp(f"table:border:{i}", ((x, y), (x + 1, y + .5)), .25)
        for i, (x, y) in enumerate(points))),)

    def wait(condition):
        deadline = monotonic() + 20
        while not condition():
            assert monotonic() < deadline, p.report.text()
            QtTest.QTest.qWait(15)

    try:
        p.set_document(LayoutSnapshot("s", "k", "d", 0, PageProfile(70, 60, 5), selected, (), "r", "t"), 0, True)
        p.show()
        p.refresh_ports()
        p.link_button.click()
        wait(lambda: p.device and not p.busy)
        p.confirm_physical_dock()
        wait(lambda: p.datum_located and not p.busy)
        align = AlignmentDialog(p, p.sheet_context()[0], (70., 60.), PageAlignment((5., 5.)), "PDF 第 1 页")
        align.show()
        align.record.click()
        wait(lambda: p.job and not p.busy)
        p.original_order.setChecked(original)
        expected = p.job.strokes[3]
        raw_order = tuple(s.stroke_id for s in p.raw_page.strokes)
        execution_order = tuple(s.name for s in p.job.strokes)
        assert (raw_order == execution_order) == original
        button = p.findChild(QtWidgets.QPushButton, "plugin-resume")
        assert button.isEnabled()
        assert p.plugin_commands.row.indexOf(button) == p.plugin_commands.row.indexOf(p.write_button) + 1
        if original:
            other = p.findChild(QtWidgets.QPushButton, "plugin-example-command")
            assert other.isEnabled()
            assert p.plugin_commands.row.indexOf(other) == p.plugin_commands.row.indexOf(p.write_button) - 1
            assert any(action.text() == "选择本页需要续写的笔画…" for action in p.plugin_commands.menu.actions())
            p.resize(680, 750)
            QtTest.QTest.qWait(25)
            assert other.isVisible() and button.isVisible()
            for _ in range(5):
                p.refresh_buttons()
            p.resize(285, 720)
            QtTest.QTest.qWait(25)
            assert p.plugin_commands.extra.isVisible()
            actions = [a for a in p.plugin_commands.menu.actions() if a.text() == button.text()]
            assert len(actions) == 1 and actions[0].isVisible() and not button.isVisible()
            assert actions[0].isEnabled() and p.write_button.isVisible()

        def cancel():
            box = app.activeModalWidget()
            assert isinstance(box, PlotPluginDialog)
            box.findChild(QtWidgets.QPushButton, "cancel").click()

        start_motion = len(mock.commands)
        QtCore.QTimer.singleShot(30, cancel)
        if original:
            actions[0].trigger()
            p.resize(680, 750)
            QtTest.QTest.qWait(25)
            assert button.isVisible() and not actions[0].isVisible()
        else:
            QtTest.QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
        assert not p.journal.path.exists()
        assert not any(row.startswith(b"G1 ") for row in mock.commands[start_motion:])

        # A modal may outlive its device, a rerouted job, or even the entire plugin mount.
        rejected = []
        for attr in ("connection_id", "job"):
            previous = getattr(p, attr)

            def stale():
                box = app.activeModalWidget()
                try:
                    setattr(p, attr, None)
                    box.refresh()
                    submit = box.findChild(QtWidgets.QPushButton, "submit")
                    rejected.append(not submit.isEnabled() and bool(box.detail.text()))
                    submit.click()
                finally:
                    setattr(p, attr, previous)
                    box.close()

            QtCore.QTimer.singleShot(30, stale)
            button.click()
            assert not p.busy and not p.journal.path.exists()
        assert rejected == [True, True]
        assert not any(row.startswith(b"G1 ") for row in mock.commands[start_motion:])

        # Disabling and re-enabling the same package invalidates the old dialog too.
        library = PluginLibrary(folder, p)
        def remount():
            box = app.activeModalWidget()
            try:
                library.toggle.click()
                library.toggle.click()
                box.refresh()
                submit = box.findChild(QtWidgets.QPushButton, "submit")
                rejected.append(not submit.isEnabled() and "插件" in box.detail.text())
                submit.click()
            finally:
                box.reject()

        QtCore.QTimer.singleShot(30, remount)
        button.click()
        assert rejected == [True, True, True]
        assert not p.busy and not p.journal.path.exists()
        button, = p.findChildren(QtWidgets.QPushButton, "plugin-resume")

        def choose():
            box = app.activeModalWidget()
            slider = box.findChild(QtWidgets.QSlider, "seek")
            slider.setValue(3)
            box.findChild(QtWidgets.QToolButton, "next").click()
            assert slider.value() == 4
            assert box.findChild(PlotTaskPreview, "preview").selected == 3
            box.findChild(QtWidgets.QPushButton, "submit").click()

        lowerings = []
        def watch(command):
            if command.startswith(b"G1 G90 Z-"):
                lowerings.append(tuple(mock.position[:2]))

        mock.on_write = watch
        submitted = p.submit
        speeds = []

        def observe(kind, *args):
            if kind == "write":
                speeds.append((args[2], args[3]["z_feed"]))
            return submitted(kind, *args)

        p.submit = observe
        p.set_plugin_feed(1200, 300)
        QtCore.QTimer.singleShot(30, choose)
        QtTest.QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
        assert p.busy == "write"
        assert library.selected().name == "断墨续写"
        library.toggle.click()
        assert "本页作业结束后停用" in library.state.text()
        assert "本页作业结束后将移除" in library.usage.text()
        assert p.findChild(QtWidgets.QPushButton, "plugin-resume") is button
        wait(lambda: not p.busy)
        assert speeds == [(1200, 300)] and p.plugin_feed is None
        assert p.done == len(raw_order), p.report.text()
        assert len(lowerings) == len(raw_order) - 3, mock.commands[start_motion:]
        assert all(isclose(a, b, abs_tol=.001) for a, b in zip(lowerings[0], expected.points[0]))
        assert p.journal.skipped_prefix == 3
        assert p.journal.read() == (len(raw_order), False)
        assert p.confirmed_stroke_text(p.done).endswith("已确认书写 5 笔")
        p.prepare_session()
        assert p.journal.skipped_prefix == 3 and p.done == len(raw_order)
        assert p.findChild(QtWidgets.QPushButton, "plugin-resume") is None
        library.show_selection()
        assert library.usage.text().startswith("启用后可在")
        library.toggle.click()
        assert p.findChild(QtWidgets.QPushButton, "plugin-resume") is not None
        assert library.usage.text().startswith("使用入口")

        # Use the interaction brief's long page and check the actual preview items.
        dense = PlotPage(0, 210, 297, tuple(
            PlotStroke(str(i), ((20 + i % 185, 20 + i // 185 * 15), (20.2 + i % 185, 20.2 + i // 185 * 15)))
            for i in range(1639)))
        spec = read_declaration(lambda name: (BUNDLED / name).read_bytes())
        dialog = PlotPluginDialog(p, spec.views["resume-dialog"], dense, lambda: "", "原笔顺")
        dialog.show()
        preview = dialog.findChild(PlotTaskPreview, "preview")
        slider = dialog.findChild(QtWidgets.QSlider, "seek")
        slider.setValue(879)
        dialog.findChild(QtWidgets.QToolButton, "next").click()
        assert slider.value() == 880 and preview.selected == 879
        colors = [preview.strokes[i][0].pen().color().name() for i in (878, 879, 880)]
        assert colors == ["#161616", "#ce242e", "#a3a3a3"]
        preview.scale(2., 2.)
        preview.pad_scene()
        dialog.findChild(QtWidgets.QToolButton, "follow-stroke").click()
        scale = preview.transform().m11()
        slider.setValue(1639)
        mapped = preview.mapFromScene(preview.strokes[-1][0].path().boundingRect().center())
        error = mapped - preview.viewport().rect().center()
        assert preview.transform().m11() == scale and error.manhattanLength() <= 4
        assert not dialog.findChild(QtWidgets.QToolButton, "next").isEnabled()
        dialog.reject()
    finally:
        p.shutdown()
        p.close()


if __name__ == "__main__":
    exercise(Path(sys.argv[1]), bool(int(sys.argv[2])))
