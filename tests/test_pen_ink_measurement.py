"""Exercise the installable measurement plugin and its actual .inkdraw output."""

from io import BytesIO
import os
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

import pytest


SOURCE = Path(__file__).resolve().parents[1] / "examples/plugins/pen-ink-measurement"


def package_bytes():
    target = BytesIO()
    with ZipFile(target, "w") as archive:
        for name in ("plugin.json", "measurement.ui.json", "measurement.png"):
            archive.writestr(name, (SOURCE / name).read_bytes())
    return target.getvalue()


def check_sheet(doc):
    from inkstruct.plotter.adapters import plan_from_snapshot

    assert (doc.width, doc.height) == (210, 297)
    assert len(doc.layers) == 1 and doc.layers[0].locked
    strokes = plan_from_snapshot(doc.snapshot()).pages[0].strokes
    assert len(strokes) == 160
    assert all(len(stroke.points) == 2 for stroke in strokes)
    total_mm = 0
    for index, stroke in enumerate(strokes):
        start, end = stroke.points
        assert (start[0], end[0]) == ((180, 30) if index % 2 else (30, 180))
        assert start[1] == end[1] == 18 + index // 10 * 16.5 + index % 10 * 1.5
        total_mm += abs(end[0] - start[0])
    assert total_mm == 24000


def test_default_grid_uses_separate_strokes_and_exact_distances():
    from inkstruct.drawing.line_grid import LineGrid
    from inkstruct.editor.plugin_catalog import read_archive

    plugin = read_archive(package_bytes())
    parameters = plugin.views["measurement-sheet"]["parameters"]
    grid = LineGrid.parse(parameters)
    assert grid.groups == 16 and grid.total_lines == 160 and grid.distance_mm == 24000
    check_sheet(grid.drawing(plugin.name))
    with pytest.raises(ValueError, match="留白"):
        LineGrid.parse({**parameters, "line_length_mm": 205})
    with pytest.raises(ValueError, match="完整横线"):
        LineGrid.parse({**parameters, "height_mm": 30})


def test_measurement_plugin_generates_and_opens_drawing_from_menu(tmp_path):
    result = subprocess.run([sys.executable, "-B", "-X", "utf8", __file__, str(tmp_path)],
                            env={**os.environ, "QT_QPA_PLATFORM": "offscreen"}, capture_output=True,
                            text=True, encoding="utf-8", timeout=75)
    assert result.returncode == 0, result.stdout + result.stderr


def exercise(root, *, demo=False):
    from unittest.mock import patch

    from PySide6 import QtCore, QtWidgets
    from inkstruct.application import InkStructWindow
    from inkstruct.drawing.document import Drawing
    from inkstruct.drawing.line_grid_dialog import LineGridDialog

    app = QtWidgets.QApplication([])
    QtCore.QSettings.setDefaultFormat(QtCore.QSettings.Format.IniFormat)
    QtCore.QSettings.setPath(QtCore.QSettings.Format.IniFormat, QtCore.QSettings.Scope.UserScope, str(root))
    window = InkStructWindow(workspace=root / "workspace")
    window.setAttribute(QtCore.Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    library = window.plugin_library
    source = root / "笔墨测量-1.0.0.inkplugin"
    source.write_bytes(package_bytes())
    path = root / "笔墨测量-A4-24m.inkdraw"

    def commands():
        return [action for action in window.drawing.file_menu.actions() if action.text() == "笔墨测量…"]

    try:
        window.navigation_buttons[7].click()
        with patch.object(QtWidgets.QFileDialog, "getOpenFileName", return_value=(str(source), "")):
            library.import_button.click()
        assert library.selected().name == "笔墨测量" and not library.toggle.isChecked()
        assert library.usage.isVisible() and "启用后可在绘图 → 文件" in library.usage.text()
        assert "绘图 → 文件" not in library.metadata.text() and not commands()
        library.toggle.click()
        assert "使用入口  绘图 → 文件 → 笔墨测量" in library.usage.text() and len(commands()) == 1
        assert not any(a.text() == "笔墨测量…" for a in window.editor.machine_panel.plugin_commands.menu.actions())
        window.navigation_buttons[6].click()
        window.drawing.paper_dialog.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Ok).click()
        results = []

        def inspect():
            dialog = app.activeModalWidget()
            try:
                assert isinstance(dialog, LineGridDialog)
                assert dialog.summary.text() == "共 16 组 · 160 条 · 每页落笔 24 m"
                control = dialog.inputs["line_length_mm"]
                control.setValue(200)
                assert not dialog.make.isEnabled()
                control.setValue(150)
                results.append(True)
                dialog.make.click()
            finally:
                if dialog.isVisible():
                    dialog.reject()

        QtCore.QTimer.singleShot(0, inspect)
        with patch.object(QtWidgets.QFileDialog, "exec", return_value=QtWidgets.QDialog.DialogCode.Accepted), \
                patch.object(QtWidgets.QFileDialog, "selectedFiles", return_value=[str(path)]):
            commands()[0].trigger()
        assert results == [True] and path.is_file(), window.drawing.status.text()
        assert window.drawing.path == path and window.drawing.doc is window.drawing.saved
        check_sheet(Drawing.load(path))
        assert "24 m" in window.drawing.status.text()
        if demo:
            window.statusBar().hide()
            app.processEvents()
            assert window.grab().save(str(root / "笔墨测量-预览.png"))
        else:
            window.navigation_buttons[7].click()
            library.toggle.click()
            assert not commands()
    finally:
        window.editor.timer.stop()
        if window.editor.cancelled:
            window.editor.cancelled.set()
        QtCore.QThreadPool.globalInstance().waitForDone()
        window.tabs.currentChanged.disconnect()
        window.editor.dirty = False
        window.close()


if __name__ == "__main__":
    exercise(Path(sys.argv[1]), demo="--demo" in sys.argv[2:])
