import os
import subprocess
import sys

import pytest


@pytest.mark.skipif(sys.platform != "win32", reason="Windows local MCP companion")
def test_assistant_settings_discovers_real_local_tools(tmp_path):
    program = r'''
import sys
from pathlib import Path
from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from inkstruct.assistant_settings import AssistantPage, WORKSPACE_KEY
from inkstruct.editor.mixed import MixedWindow
from inkstruct.settings_dialog import SettingsDialog
from inkstruct.theme import use_platform_theme
from inkstruct_smoke import verify_assistant_page

out = Path(sys.argv[1])
app = QtWidgets.QApplication([])
app.setFont(QtGui.QFont("Microsoft YaHei UI"))
QtCore.QSettings.setDefaultFormat(QtCore.QSettings.Format.IniFormat)
QtCore.QSettings.setPath(QtCore.QSettings.Format.IniFormat, QtCore.QSettings.Scope.UserScope, str(out))
use_platform_theme(app, mode="dark")
editor = MixedWindow(source="12")
dialog = SettingsDialog(editor, category="assistant")
dialog.show()
assert verify_assistant_page(dialog, app, out)["local_discovery"]
original = dialog.preferences.value(WORKSPACE_KEY)
reopened = AssistantPage(dialog.preferences)
assert reopened.folder_field.text() == original and reopened.test.isEnabled()
Path(original).rmdir()
QtTest.QTest.mouseClick(reopened.test, QtCore.Qt.MouseButton.LeftButton)
assert "找不到原工作文件夹" in reopened.folder_note.text()
assert reopened.connection.isHidden()
assert not reopened.test.isEnabled()
dialog.reject()
editor.timer.stop()
if editor.cancelled:
    editor.cancelled.set()
editor.pool.waitForDone()
editor.dirty = False
editor.close()
'''
    result = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", "-c", program, str(tmp_path)],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"}, capture_output=True,
        text=True, encoding="utf-8", timeout=35,
    )
    assert result.returncode == 0, result.stdout + result.stderr
