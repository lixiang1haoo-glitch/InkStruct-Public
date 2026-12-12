"""Exercise shell ownership and panel state across launches."""
import os
import subprocess
import sys

import pytest


@pytest.mark.skipif(sys.platform != "win32", reason="Windows machine panel")
def test_navigation_and_panel_persistence_across_launches(tmp_path):
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    for mode in ("studio", "restored"):
        subprocess.run([sys.executable, "-B", __file__, str(tmp_path), mode],
                       check=True, timeout=45, env=env)


if __name__ == "__main__":
    from pathlib import Path
    from unittest.mock import patch
    from uuid import uuid4
    from PySide6 import QtCore as C, QtGui as G, QtWidgets as W, QtTest
    from inkstruct.application import InkStructWindow
    from inkstruct.drawing.document import Drawing
    from inkstruct.drawing.paper import PRESETS
    C.QSettings.setDefaultFormat(C.QSettings.IniFormat)
    C.QSettings.setPath(C.QSettings.IniFormat, C.QSettings.UserScope, sys.argv[1])
    app = W.QApplication([])
    w = InkStructWindow(workspace=Path(sys.argv[1]) / "workspace")
    w.resize(1366, 768)
    w.show()
    app.processEvents()
    editor = w.editor
    current = sys.argv[2]
    if current == "studio":
        editor.editor.setPlainText("# 123\n\n𠀀 $45$\n\n$$\n3+2\n$$")
        app.processEvents()
        doc = editor.editor.document()
        assert doc.firstBlock().layout().formats()
        assert doc.findBlockByNumber(2).layout().formats()[0].start == 3
        assert doc.findBlockByNumber(5).layout().formats()
        revision = editor.source_session.identity_record(), editor.edit_generation
        palette = editor.editor.palette()
        palette.setColor(G.QPalette.Base, G.QColor("#101010"))
        editor.editor.setPalette(palette)
        assert revision == (editor.source_session.identity_record(), editor.edit_generation)
        panel = editor.machine_panel
        assert w.tabs.currentWidget() is editor
        assert [b.text() for b in w.studio_navigation.order[:8]] == [
            "采集", "生成", "排版", "绘图", "样本库", "字体库", "模板库", "插件库"]
        assert w.shell_sidebar.findChild(W.QToolButton, "studio_job") is None
        assert not w.studio_navigation.job.isVisible()
        nav = w.studio_navigation
        assert nav.order[0].y() <= 15 and not hasattr(nav, "mark")
        nav.order[0].setFocus()
        for item in (*nav.order[1:8], w.settings_button):
            QtTest.QTest.keyClick(app.focusWidget(), C.Qt.Key_Tab)
            assert app.focusWidget() is item, (item.objectName(), app.focusWidget().objectName())
        w.resize(1366, 488)
        app.processEvents()
        assert nav.more.isVisible() and all(not w.navigation_buttons[i].isVisible() for i in nav.extra)
        assert w.shell_sidebar.rect().contains(w.settings_button.geometry())
        nav.extra[5].trigger()
        app.processEvents()
        assert w.tabs.currentIndex() == 5 and nav.more.text() == "样本库"
        w.resize(1366, 768)
        app.processEvents()
        assert w.tabs.currentIndex() == 5 and all(b.isVisible() for b in w.navigation_buttons.values())
        assert not nav.more.isVisible()
        w.tabs.setCurrentWidget(w.template_library)
        with patch.object(panel, "busy", "write"), patch.object(panel, "submit") as submit:
            panel.machine_state.emit()
            assert w.studio_navigation.job.isVisible()
            w.tabs.setCurrentWidget(w.drawing)
            assert w.tabs.currentWidget() is editor and not w.drawing.owns_panel
            w.tabs.setCurrentIndex(0)
            w.studio_navigation.job.click()
            app.processEvents()
            submit.assert_not_called()
            assert w.tabs.currentWidget() is editor and not panel.worker.isRunning()
            assert panel.isVisible()
        panel.machine_state.emit()
        assert not w.studio_navigation.job.isVisible()
        path = Path(sys.argv[1]) / "插图.inkdraw"
        paper = PRESETS[0]
        Drawing(uuid4().hex, width=paper.width, height=paper.height, paper=paper).save(path)
        assert w.open_file(path)
        for _ in range(300):
            if not w.drawing.project_open.worker:
                break
            QtTest.QTest.qWait(10)
        assert w.drawing.path == path and w.drawing.owns_panel
        with patch.object(panel, "busy", "dry"), patch.object(panel, "submit") as submit:
            panel.machine_state.emit()
            w.tabs.setCurrentWidget(editor)
            assert w.tabs.currentWidget() is w.drawing and w.drawing.owns_panel
            w.tabs.setCurrentWidget(w.template_library)
            assert nav.job.isVisible() and nav.job.text().startswith("试走中")
            nav.job.click()
            app.processEvents()
            assert w.tabs.currentWidget() is w.drawing and panel.isVisible()
            assert panel.parentWidget() is w.drawing.machine_tab and w.drawing.owns_panel
            submit.assert_not_called()
        panel.machine_state.emit()
        w.tabs.setCurrentWidget(editor)
        assert not w.drawing.owns_panel and editor.machine_dock.widget() is panel
        editor.machine_dock.raise_()
        app.processEvents()
        editor.resizeDocks([editor.machine_dock], [398], C.Qt.Horizontal)
        app.processEvents()
        editor.studio_workspace.panel.click()
        editor.workspace_views.actions["preview"].trigger()
    else:
        assert w.shell_sidebar.width() == 72
        ui = editor.studio_workspace
        assert editor.workspace_views.mode == "preview" and not ui.panel.isChecked()
        ui.panel.click()
        app.processEvents()
        assert ui.active is editor.machine_dock and not ui.active.visibleRegion().isEmpty()
        assert abs(ui.active.width() - 398) < 4, ui.active.width()
    editor.timer.stop()
    editor.recovery_timer.stop()
    if editor.cancelled:
        editor.cancelled.set()
    C.QThreadPool.globalInstance().waitForDone()
    editor.canvas.stop_rendering()
    editor.dirty = False
    w.close()
