"""Exercise the drawing toolbar and rotation editor through a real Qt window."""

from dataclasses import replace
import os
from pathlib import Path
import subprocess
import sys


def exercise(root):
    from PIL import Image
    from PySide6 import QtCore as C, QtTest, QtWidgets as W
    from inkstruct.application import InkStructWindow

    app = W.QApplication([])
    C.QSettings.setDefaultFormat(C.QSettings.IniFormat)
    C.QSettings.setPath(C.QSettings.IniFormat, C.QSettings.UserScope, str(root))
    window = InkStructWindow(workspace=root)
    window.resize(1300, 800)
    window.show()
    window.navigation_buttons[6].click()
    page = window.drawing
    assert QtTest.QTest.qWaitForWindowActive(page.paper_dialog)
    page.paper_dialog.findChild(W.QDialogButtonBox).button(W.QDialogButtonBox.Ok).click()
    canvas = page.canvas
    mouse = C.Qt.LeftButton
    qt = QtTest.QTest
    viewport = canvas.viewport()

    def canvas_top():
        app.processEvents()
        return viewport.mapTo(window, C.QPoint(0, 0)).y()

    def enter(spin, text, *, paste=False, tab=False):
        spin.setFocus()
        spin.selectAll()
        if paste:
            app.clipboard().setText(text)
            qt.keyClick(spin, C.Qt.Key_V, C.Qt.ControlModifier)
        else:
            qt.keyClicks(spin, text)
        assert spin.cleanText() == text.replace("−", "-")
        qt.keyClick(spin, C.Qt.Key_Tab if tab else C.Qt.Key_Return)
        app.processEvents()

    def exported():
        path = root / "export.svg"
        W.QFileDialog.getSaveFileName = lambda *_: (str(path), "")
        page.export_action.trigger()
        return path.read_bytes()

    top = canvas_top()
    assert page.empty_import.isVisible() and not page.machine_status.isVisible()
    assert page.prepare.property("inkRole") != "primary"
    bitmap = root / "reference.png"
    Image.new("RGB", (90, 120), "lightblue").save(bitmap)
    W.QFileDialog.getOpenFileNames = lambda *_: ([str(bitmap)], "")
    qt.mouseClick(page.empty_import, mouse)
    assert not page.empty_import.isVisible() and "参考图" in page.status.text()
    assert page.prepare.property("inkRole") != "primary" and not page.export_action.isEnabled()
    assert page.extract_button.isVisible() and page.extract_button.isEnabled()
    assert page.extract_button.defaultAction() is page.commands["图片提线…"]
    assert canvas_top() == top
    page.buttons["只看书写内容"].click()
    assert canvas_top() == top and not page.extract_button.isVisible()
    page.buttons["只看书写内容"].click()
    assert canvas_top() == top
    asset = root / "asymmetric.svg"
    asset.write_text('<svg width="80mm" height="40mm" viewBox="0 0 80 40">'
                     '<path d="M1 2 L65 35 L25 5 Z" fill="none" stroke="black"/></svg>')
    page.import_paths([asset])
    assert page.prepare.property("inkRole") == "primary" and page.export_action.isEnabled()
    assert canvas_top() == top and not page.extract_button.isVisible()
    original = page.doc
    source = original.layers[0]
    page.select({source.id})
    assert page.layer_panel.isVisible() and page.inspector.isVisible()
    def check_dock():
        app.processEvents()
        assert page.layer_panel.isVisible() and page.inspector.isVisible()
        assert canvas.mapTo(page, C.QPoint(canvas.width(), 0)).x() <= page.list.mapTo(page, C.QPoint()).x()
        assert page.layer_panel.mapTo(page, C.QPoint(0, page.layer_panel.height())).y() < (
            page.inspector.mapTo(page, C.QPoint()).y())
        assert page.inspector.horizontalScrollBar().maximum() == 0

    check_dock()
    window.resize(1000, 720)
    check_dock()
    page.edit_split.setSizes([170, 360])
    sizes = page.edit_split.sizes()
    page.prepare.click()
    assert canvas.preview and page.machine_tab.isVisible() and not page.layer_panel.isVisible()
    page.prepare.click()
    check_dock()
    assert not canvas.preview and page.edit_split.sizes() == sizes
    page.buttons["图层"].click()
    app.processEvents()
    assert page.inspector.isVisible() and not page.layer_panel.isVisible()
    page.prepare.click()
    page.prepare.click()
    assert page.inspector.isVisible() and not page.layer_panel.isVisible()
    page.buttons["属性"].click()
    assert not page.right_tabs.isVisible()
    page.buttons["图层"].click()
    assert page.layer_panel.isVisible() and not page.inspector.isVisible()
    page.buttons["属性"].click()
    check_dock()
    window.resize(1300, 800)
    check_dock()
    assert page.doc is original and page.selected == {source.id}
    page.select(set())
    assert canvas_top() == top
    page.select({source.id})
    w, h = page.fields["w"], page.fields["h"]
    assert w.x() < page.keep_aspect.x() < h.x()
    enter(w, "120")
    assert (page.doc.layers[0].w, page.doc.layers[0].h) == (120, 60)
    enter(h, "45")
    assert (page.doc.layers[0].w, page.doc.layers[0].h) == (90, 45)
    page.keep_aspect.click()
    enter(h, "40")
    assert (page.doc.layers[0].w, page.doc.layers[0].h) == (90, 40)

    page.reset(original, None)
    page.select({source.id})
    for button, hand in (("平移", True), ("选择", False)):
        tool = page.buttons[button]
        qt.mouseClick(tool, mouse)
        assert tool.isChecked() and not page.buttons["选择" if hand else "平移"].isChecked()
        assert not tool.icon().isNull() and tool.toolButtonStyle() == C.Qt.ToolButtonIconOnly
        assert tool.accessibleName() == button and button in tool.toolTip()
        point = C.QPointF(source.x + 25, source.y + 15)
        start = canvas.mapFromScene(point)
        stop = start + C.QPoint(18, 13)
        qt.mousePress(viewport, mouse, pos=start)
        qt.mouseMove(viewport, stop)
        qt.mouseRelease(viewport, mouse, pos=stop)
        app.processEvents()
        if hand:
            assert page.doc == original and canvas.mapFromScene(point) != start
        else:
            assert page.doc.layers[0].x != source.x and page.doc.layers[0].y != source.y

    angle = page.layer_angle
    for number, expected, paste, tab in (
        ("9999", 279, False, False), ("−9999", 81, True, True),
        ("9999.25", 279.25, True, False), ("-0.25", 359.75, False, True),
        ("360", 0, False, False), ("720", 0, True, True), ("−360", 0, True, False),
    ):
        history = len(page.undo_stack)
        previous = page.doc.layers[0].angle % 360
        view_angle = canvas.angle
        enter(angle, number, paste=paste, tab=tab)
        assert page.doc.layers[0].angle % 360 == expected and angle.value() == expected
        assert angle.cleanText() == f"{expected:.2f}"
        assert canvas.angle == view_angle and len(page.undo_stack) == history + (previous != expected)

    page.reset(original, None)
    page.select({source.id})
    enter(angle, "9999")
    result = exported()
    tilted = page.doc
    page.commands["撤销"].trigger()
    assert page.doc == original
    enter(angle, "279")
    assert page.doc == tilted and exported() == result
    saved = root / "signed-angle.inkdraw"
    page.doc.save(saved)
    page.reset(type(original).load(saved), saved)
    page.select({source.id})
    assert page.doc.layers[0].angle == -81 and angle.value() == 279
    assert exported() == result

    # Distinct centres and starting angles make a group rotation observable.
    other = replace(source, id=original.layers[1].id, x=source.x-12, y=source.y+8, angle=35)
    group = replace(original, layers=(source, other))
    page.reset(group, None)
    page.select({source.id, other.id})
    enter(angle, "9999")
    first, second = page.doc.layers
    assert (first.angle, second.angle) == (-81, -46)
    assert (first.x, first.y) != (source.x, source.y) and (second.x, second.y) != (other.x, other.y)
    assert abs((first.x-second.x)**2+(first.y-second.y)**2 - (12**2+8**2)) < 1e-8
    result = exported()
    page.commands["撤销"].trigger()
    assert page.doc == group
    enter(angle, "279")
    assert exported() == result
    page.saved = page.doc
    window.editor.dirty = False
    window.close()


def test_drawing_workspace_controls(tmp_path):
    subprocess.run(
        [sys.executable, "-B", __file__, str(tmp_path)], check=True,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"}, timeout=60,
    )


if __name__ == "__main__":
    exercise(Path(sys.argv[1]))
