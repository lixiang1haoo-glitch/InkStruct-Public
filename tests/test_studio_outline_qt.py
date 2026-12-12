"""Navigate from the actual View menu, then inspect the current document's settings."""

import os
import subprocess
import sys
from pathlib import Path

import pytest


def test_studio_outline_and_document_properties(tmp_path):
    pytest.importorskip("PySide6")
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", INKSTRUCT_WORKSPACE=str(tmp_path / "workspace"),
               INKSTRUCT_LAYOUT_PREVIEW_HOME=str(tmp_path / "private"))
    subprocess.run([sys.executable, "-B", __file__, str(tmp_path)], env=env, check=True, timeout=55)


def exercise(folder):
    from dataclasses import replace
    from time import monotonic

    from PySide6 import QtCore as C, QtWidgets as W
    from PySide6.QtTest import QTest

    from inkstruct.document.markdown import parse_markdown
    from inkstruct.editor.mixed import MixedWindow
    from inkstruct.editor.outline import outline_entries
    from inkstruct.studio_tokens import HEIGHT, WIDTH
    from inkstruct.theme import use_platform_theme

    fields = parse_markdown(":::field exp\n123\n:::\n\n正文", field_blocks=True)
    assert [text for _, text, _ in outline_entries(fields, {"exp": "实验名称"})] == [
        "字段 · 实验名称", "正文 · 正文"]
    table = parse_markdown("<table>\n<tr><th>时间</th><th>读数</th></tr>\n</table>")
    assert next(outline_entries(table, {}))[1] == "表格 1 · 时间 · 读数"

    C.QSettings.setDefaultFormat(C.QSettings.IniFormat)
    C.QSettings.setPath(C.QSettings.IniFormat, C.QSettings.UserScope, folder)
    app = W.QApplication([])
    use_platform_theme(app, windows11_accents=True, mode="dark")
    source = "# 𠀀实验\r\n\r\n正文\r\n\r\n|测量值|\r\n|---|\r\n|123|\r\n\r\n![插图](figure.png)\r\n\r\n## 总结"
    w = MixedWindow(source=source)

    def ready():
        end = monotonic() + 10
        while monotonic() < end:
            QTest.qWait(20)
            if w.snapshot and w.canvas.isEnabled() and not w.timer.isActive() and not w.worker:
                return
        raise AssertionError(w.status.text())

    try:
        w.resize(1320, 760)
        w.show()
        ready()
        assert w.studio_workspace.panel.size() == C.QSize(HEIGHT["control"], HEIGHT["control"])
        menu = next(m for m in w.menuBar().findChildren(W.QMenu) if m.title() == "视图")
        action = next(a for a in menu.actions() if a.text() == "大纲")
        action.trigger()
        app.processEvents()
        outline = w.block_picker
        tabs = w.problems_dock.widget()
        assert tabs.tabText(1) == "大纲" and tabs.currentWidget() is outline and outline.hasFocus()
        assert [outline.item(i).text() for i in range(outline.count())] == [
            "标题 · 𠀀实验", "表格 1 · 测量值", "图片 · 插图", "标题 · 总结"]
        assert outline.currentRow() == 0
        for expected in ("|测量值|", "![插图]", "## 总结"):
            QTest.keyClick(outline, C.Qt.Key_Down)
            assert outline.hasFocus() and w.editor.textCursor().selectedText().startswith(expected)
        tabs.setCurrentIndex(0)
        action.trigger()
        assert outline.currentRow() == 3
        cursor = w.editor.textCursor()
        cursor.setPosition(0)
        w.editor.setTextCursor(cursor)
        assert outline.currentRow() == 0 and w.source_session.source == source and not w.dirty
        point = outline.visualItemRect(outline.item(2)).center()
        QTest.mouseClick(outline.viewport(), C.Qt.LeftButton, pos=point)
        assert w.editor.textCursor().selectedText() == "![插图](figure.png)"
        w.mode_picker.setCurrentIndex(w.mode_picker.findData("plain-text"))
        ready()
        assert outline.isEnabled() and outline.item(0).text() == "正文 · # 𠀀实验"
        assert all(outline.item(i).text().startswith("正文") for i in range(outline.count()))
        w.mode_picker.setCurrentIndex(w.mode_picker.findData("markdown"))
        ready()
        dock = w.element_properties_dock
        dock.show()
        dock.raise_()
        app.processEvents()
        assert abs(dock.width() - WIDTH["inspector"]) <= 2, dock.width()
        w.resizeDocks([dock], [WIDTH["inspectorMin"]], C.Qt.Horizontal)
        app.processEvents()
        panel = w.document_panel
        panel.refresh()
        assert w.template_fit_button.isVisible() and w.template_fit_button.isEnabled()
        assert w.template_fit_button.parentWidget() is panel
        assert panel.extra.width() == panel.rows["body"].width()
        QTest.mouseClick(panel.extra, C.Qt.LeftButton, pos=C.QPoint(panel.extra.width() - 12, 15))
        app.processEvents()
        assert w.template_content_panel.isVisible() and panel.extra.isChecked() and not panel.extra.icon().isNull()
        scroll = w.properties_tabs.widget(2)
        assert scroll.horizontalScrollBar().maximum() == 0
        bar = scroll.verticalScrollBar()
        bar.setValue(80)
        seen = []

        def cancel():
            dialog = app.activeModalWidget()
            seen.append((dialog.scope, dialog.selected[dialog.scope]))
            dialog.reject()

        for category in ("body", "math"):
            before = bar.value()
            C.QTimer.singleShot(100, cancel)
            QTest.mouseClick(panel.rows[category], C.Qt.LeftButton)
            app.processEvents()
            assert seen[-1] == ("document", category)
            assert before > 0 and bar.value() == before
        w.flow = replace(w.flow, paragraph_align="justify",
                         math=replace(w.flow.math, em_mm=7.5, display_align="left"))
        panel.refresh()
        assert "两端对齐" in panel.rows["body"].summary.text()
        assert "7.5 mm · 独立公式左对齐" == panel.rows["math"].summary.text()
    finally:
        w.dirty = False
        w.close()
        app.processEvents()
        C.QThreadPool.globalInstance().waitForDone()


if __name__ == "__main__":
    exercise(str(Path(sys.argv[1])))
