import os
from pathlib import Path
import subprocess
import sys


def test_library_apply_navigation(tmp_path):
    subprocess.run(
        [sys.executable, __file__, str(tmp_path)],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"}, check=True, timeout=60,
    )


def exercise(root):
    from PySide6 import QtCore, QtTest, QtWidgets
    from inkstruct.application import InkStructWindow
    from inkstruct.editor.resource_apply import ResourceApplyDialog
    from inkstruct.fonts.importer import build_font
    from test_font_packages import recorded

    app = QtWidgets.QApplication([])
    QtCore.QSettings.setDefaultFormat(QtCore.QSettings.IniFormat)
    QtCore.QSettings.setPath(QtCore.QSettings.IniFormat, QtCore.QSettings.UserScope, str(root))
    window = InkStructWindow(workspace=root / "workspace")
    window.show()
    font = window.library.root / "navigation.inkfont"
    build_font(font, writer="fixture", name="Navigation", symbols=recorded(root))
    window.library.refresh(font)

    for tab, library in ((4, window.template_library), (2, window.library)):
        window.navigation_buttons[tab].click()
        library.list.setCurrentRow(0)
        assert window.tabs.currentIndex() == tab
        assert library.use_button.text() == '用于当前文档'
        for _ in range(500):
            if library.use_button.isEnabled():
                break
            QtTest.QTest.qWait(10)
        assert library.use_button.isEnabled()
        QtTest.QTest.mouseClick(library.use_button, QtCore.Qt.LeftButton)
        for _ in range(500):
            assert not isinstance(app.activeModalWidget(), ResourceApplyDialog)
            if window.tabs.currentWidget() is window.editor:
                break
            QtTest.QTest.qWait(10)
        assert window.tabs.currentWidget() is window.editor
        assert window.navigation_buttons[window.tabs.currentIndex()].isChecked()
    assert window.editor.run_path == str(font)
    window.editor.dirty = False
    window.close()
    QtCore.QThreadPool.globalInstance().waitForDone()


if __name__ == "__main__":
    exercise(Path(sys.argv[1]))
