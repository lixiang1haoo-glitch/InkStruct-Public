"""Studio source/object overlays leave layout, text undo and cached raster tiles alone."""

import os
import subprocess
import sys

import pytest


PROGRAM = r"""
import os, sys, time
from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from inkstruct.editor.mixed import MixedWindow
from inkstruct.document.source import scalar_to_utf16

QtCore.QSettings.setDefaultFormat(QtCore.QSettings.Format.IniFormat)
QtCore.QSettings.setPath(QtCore.QSettings.Format.IniFormat, QtCore.QSettings.Scope.UserScope, sys.argv[1])
app = QtWidgets.QApplication([])
source = "𠀀 12\r\n\r\n$$\r\n\\frac{1}{2}\r\n$$\r\n\r\n| 1 | 2 |\r\n| --- | --- |\r\n| 3 | $4$ |\r\n\r\n![1](plot.png)"
w = MixedWindow(source=source)
w.resize(1440, 900)
w.show()
c = w.canvas
links = w.source_links
labels = []
links.context_changed.connect(labels.append)

def wait():
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        app.processEvents()
        if (w.snapshot and c.isEnabled() and not w.timer.isActive() and not w.worker
                and c.viewport_ready() and not c._job and not c._timer.isActive()):
            w.recovery_timer.stop()
            return
        QtTest.QTest.qWait(10)
    raise AssertionError(w.status.text())

def move(text):
    cursor = w.editor.textCursor()
    cursor.setPosition(scalar_to_utf16(w.buffer.display, w.buffer.display.index(text)))
    w.editor.setTextCursor(cursor)
    app.processEvents()

def click(point):
    QtTest.QTest.mouseClick(c, QtCore.Qt.LeftButton, pos=point.toPoint())
    app.processEvents()

def highlighted():
    selections = w.editor.extraSelections()
    return selections[0].cursor.selectedText().replace("\u2029", "\n")

wait()
w.editor.setFocus()
app.processEvents()
before = (w.snapshot, w.revision, w.source_session.identity_record(), w.resolver.selection_records())
jobs = c.render_jobs
move("frac")
assert highlighted() == "$$\n\\frac{1}{2}\n$$"
assert labels[-1] == "公式 · 第 3–5 行 · 第 1 页", labels
assert w.editor.hasFocus() and not w.editor.textCursor().hasSelection()
formula = w.selected_fragment
assert formula.text == "1"
move("12")
assert not w.editor.extraSelections() and labels[-1].startswith("正文")
click(c.rect_for(formula).center())
assert w.editor.textCursor().selectedText() == "1" and highlighted().startswith("$$")
assert w.editor.hasFocus()
move("---")
assert labels[-1].startswith("表格") and highlighted().startswith("| 1")
table = links.active
index = links.index
move("$4$")
assert highlighted() == "$4$"
click(links.rect(0, table).topLeft() + QtCore.QPointF(9, 9))
assert links.active == table and w.element_inspector.selector.currentData() == table
assert w.properties_tabs.currentIndex() == 0 and w.editor.hasFocus()
move("plot.png")
assert highlighted() == "![1](plot.png)"
image = next(f for f in w.snapshot.fragments if f.status == "image-missing")
click(c.rect_for(image).center())
assert w.editor.textCursor().selectedText() == "![1](plot.png)"
assert links.index is index
assert (w.snapshot, w.revision, w.source_session.identity_record(), w.resolver.selection_records()) == before
assert c.render_jobs == jobs
move("frac")
pos = w.editor.textCursor().position()
app.sendEvent(w.editor, QtGui.QInputMethodEvent("ren", []))
assert w.editor.composing and w.buffer.raw == source
click(c.rect_for(image).center())
assert w.editor.textCursor().position() == pos and w.editor.composing
commit = QtGui.QInputMethodEvent()
commit.setCommitString("人")
app.sendEvent(w.editor, commit)
assert "人frac" in w.buffer.raw and not c.isEnabled()
assert links.index is None and not w.editor.extraSelections()
w.editor.undo()
wait()
assert w.buffer.raw == source
move("plot.png")
assert links.index is not index and highlighted() == "![1](plot.png)"
w.dirty = False
w.close()
"""


@pytest.mark.parametrize("scale", ["1", "1.5"])
def test_studio_semantic_links(tmp_path, scale):
    result = subprocess.run(
        [sys.executable, "-B", "-c", PROGRAM, str(tmp_path)],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_SCALE_FACTOR": scale,
             "INKSTRUCT_LAYOUT": "studio"},
        capture_output=True, text=True, timeout=65, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
