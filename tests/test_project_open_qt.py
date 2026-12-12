"""The ordinary project and shell-open routes keep the Qt event loop alive."""

import os
from pathlib import Path
import subprocess
import sys


def test_open_projects_in_background(tmp_path):
    result = subprocess.run([sys.executable, "-B", __file__, str(tmp_path)], capture_output=True,
                            text=True, encoding="utf-8", errors="replace", timeout=45,
                            env={**os.environ, "QT_QPA_PLATFORM": "offscreen",
                                 "INKSTRUCT_LAYOUT_PREVIEW_HOME": str(tmp_path)})
    assert result.returncode == 0, result.stdout + result.stderr


def exercise(root):
    from threading import Event, get_ident
    from uuid import uuid4
    from unittest.mock import patch
    from PySide6 import QtCore, QtTest, QtWidgets

    from inkstruct.application import InkStructWindow
    from inkstruct.assets.resolver import AssetResolver
    from inkstruct.document.editing import SourceSession
    from inkstruct.document.package import save_package
    from inkstruct.document.schema import PageProfile, StyleProfile
    from inkstruct.drawing.document import Drawing
    from inkstruct.editor import mixed

    app = QtWidgets.QApplication([])
    QtCore.QSettings.setDefaultFormat(QtCore.QSettings.Format.IniFormat)
    QtCore.QSettings.setPath(QtCore.QSettings.Format.IniFormat, QtCore.QSettings.Scope.UserScope, str(root))
    window = InkStructWindow(workspace=root / "workspace")
    window.show()
    path = root / "示例 一个文档.inkdoc"
    draw = root / "示例 一个绘图.inkdraw"
    save_package(path, SourceSession("新的正文"), AssetResolver(), PageProfile(), StyleProfile())
    Drawing(uuid4().hex, width=123).save(draw)
    read_project = mixed.read_project
    gui = get_ident()
    release, entered = Event(), Event()

    def delayed(path):
        assert gui != get_ident()
        entered.set()
        assert release.wait(8)
        return read_project(path)

    def wait(check):
        for _ in range(500):
            if check():
                return
            QtTest.QTest.qWait(10)
        assert check()

    try:
        with patch.object(mixed, 'read_project', delayed):
            assert window.open_file(path)
            dialog = window.editor.project_open.dialog
            assert dialog.isVisible() and "正在打开" in dialog.labelText()
            wait(entered.is_set)
            assert window.editor.source_session.source == ""
            # A previously placed Qt timer still runs while the file reader is blocked.
            tick = []
            QtCore.QTimer.singleShot(0, lambda: tick.append(True))
            wait(lambda: tick)
            dialog.findChild(QtWidgets.QPushButton).click()
            release.set()
            wait(lambda: window.editor.project_open.worker is None)
            assert window.editor.source_session.source == ""

        with patch.object(QtWidgets.QFileDialog, "getOpenFileName", return_value=(str(path), "")):
            window.editor.open_project()
            wait(lambda: window.editor.session_path == path)
        assert window.tabs.currentWidget() is window.editor
        assert window.editor.source_session.source == "新的正文"
        errors = []
        window.editor.message_error = errors.append
        assert window.open_file(root / "不存在.inkdoc")
        wait(lambda: errors)
        assert window.editor.session_path == path
        assert window.open_file(draw)
        wait(lambda: window.drawing.path == draw)
        assert window.tabs.currentWidget() is window.drawing
        assert window.drawing.doc.width == 123
    finally:
        release.set()
        window.close()


if __name__ == "__main__":
    exercise(Path(sys.argv[1]))
