"""The editor's temporary punctuation pixels must give way to authoritative layout."""
import os
import subprocess
import sys

import pytest

from inkstruct.assets.resolver import AssetResolver
from inkstruct.document.editing import SourceSession
from inkstruct.document.markdown import parse_markdown
from inkstruct.document.package import save_package
from inkstruct.document.schema import PageProfile, StyleProfile
from inkstruct.layout.blocks import layout_markdown
from test_document_layout import provider


@pytest.mark.parametrize("dpr", ["1", "1.5"])
def test_period_edit_and_undo_reuse_pixels(tmp_path, dpr):
    pytest.importorskip("PySide6")
    session = SourceSession("人。\r\n\r\n人人。")
    resolver = AssetResolver(generated=provider("人。"))
    page, style = PageProfile(120, 125, 10), StyleProfile()
    layout_markdown(parse_markdown(session), resolver, page=page, style=style)
    project = tmp_path / "punctuation.inkdoc"
    save_package(project, session, resolver, page, style)
    program = r"""
import sys
import time
from dataclasses import replace
from pathlib import Path
from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from inkstruct.editor.continuous_preview import FULL
from inkstruct.editor.mixed import MixedWindow
from inkstruct.editor.preview_backend import CpuRaster
from inkstruct.renderers.pages import draw_screen_svg, page_draw

project = Path(sys.argv[1])
QtCore.QSettings.setDefaultFormat(QtCore.QSettings.Format.IniFormat)
QtCore.QSettings.setPath(QtCore.QSettings.Format.IniFormat, QtCore.QSettings.Scope.UserScope,
                         str(project.parent))
app = QtWidgets.QApplication([])
window = MixedWindow()
window.resize(1100, 750)
window.show()
window.load_project_path(project)
canvas = window.canvas

def wait(predicate):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(.002)
    raise AssertionError((window.status.text(), canvas._errors))

def confirmed():
    return window.snapshot and window.snapshot.revision == window.revision and canvas.viewport_ready()

def pixels():
    raster = CpuRaster()
    spec = canvas._spec()
    draw = page_draw(window.snapshot, 0, False)
    image = canvas.preview_cache.get(canvas._key(0, FULL))
    expected = raster.image(raster.svg(draw_screen_svg(draw, spec, accelerate=canvas.render_acceleration).encode()),
                            *spec, 0, 0, image.width(), image.height())
    # Qt's antialiasing can round a cropped edge one channel value differently.
    if image != expected:
        import numpy as np
        actual = np.frombuffer(image.constBits(), dtype=np.uint8).astype(int)
        full = np.frombuffer(expected.constBits(), dtype=np.uint8).astype(int)
        assert np.max(np.abs(actual - full)) <= 1

def ink_ready(index):
    return canvas._ink_pages.get(canvas._ink_key(index)) is not None

wait(lambda: confirmed() and ink_ready(0))
baseline = window.snapshot
jobs = canvas.render_jobs
cursor = window.editor.textCursor()
cursor.setPosition(2)
window.editor.setTextCursor(cursor)
QtTest.QTest.keyClick(window.editor, QtCore.Qt.Key.Key_Backspace)
assert window.buffer.raw == "人\r\n\r\n人人。"
patch = canvas.period_patch
assert patch and window.snapshot is baseline and not canvas.isEnabled()
wait(confirmed)
assert patch.matches(baseline.pages[0], window.snapshot.pages[0])
assert canvas.period_patch is None and canvas.render_jobs == jobs
pixels()

QtTest.QTest.keyClick(window.editor, QtCore.Qt.Key.Key_Z, QtCore.Qt.KeyboardModifier.ControlModifier)
assert canvas.period_patch and canvas.period_patch.adding
wait(confirmed)
assert canvas.render_jobs == jobs
pixels()

# Rapid edits and a superseding edit cannot publish a temporary snapshot.
wait(lambda: ink_ready(0))
cursor = window.editor.textCursor()
cursor.setPosition(2)
window.editor.setTextCursor(cursor)
QtTest.QTest.keyClick(window.editor, QtCore.Qt.Key.Key_Backspace)
assert canvas.period_patch
QtTest.QTest.keyClick(window.editor, QtCore.Qt.Key.Key_Z, QtCore.Qt.KeyboardModifier.ControlModifier)
assert canvas.period_patch is None
wait(confirmed)
assert window.buffer.raw == "人。\r\n\r\n人人。"

# Punctuation in the middle of a line follows the normal reflow path.
window.replace_text("人。人")
wait(lambda: confirmed() and ink_ready(0))
cursor = window.editor.textCursor()
cursor.setPosition(2)
window.editor.setTextCursor(cursor)
QtTest.QTest.keyClick(window.editor, QtCore.Qt.Key.Key_Backspace)
assert canvas.period_patch is None
wait(confirmed)
assert window.buffer.raw == "人人"
cursor = window.editor.textCursor()
cursor.movePosition(QtGui.QTextCursor.MoveOperation.End)
window.editor.setTextCursor(cursor)
commit = QtGui.QInputMethodEvent()
commit.setCommitString("。")
QtCore.QCoreApplication.sendEvent(window.editor, commit)
wait(confirmed)
assert window.buffer.raw == "人人。" and window.snapshot.fragments[-1].text == "。"

# The viewport straddles the page break, with the edited stop on the other page.
two_pages = "人人。\n\n\\newpage\n\n人。"
window.replace_text(two_pages)
wait(lambda: confirmed() and len(window.snapshot.pages) == 2)
window.scroll.verticalScrollBar().setValue(0)
wait(lambda: ink_ready(0) and ink_ready(1))
visible = canvas.viewport_rect()
assert canvas.page_at(visible.center().y()) == 0
assert canvas.rect_for(window.snapshot.pages[1].fragments[-1]).intersects(visible)
cursor = window.editor.textCursor()
cursor.movePosition(QtGui.QTextCursor.MoveOperation.End)
window.editor.setTextCursor(cursor)
QtTest.QTest.keyClick(window.editor, QtCore.Qt.Key.Key_Backspace)
assert canvas.period_patch and canvas.period_patch.index == 1
assert "已局部更新" in window.status.text()
wait(confirmed)
assert window.buffer.raw == two_pages[:-1]
window.editor.undo()
wait(confirmed)
assert window.buffer.raw == two_pages

# Even without the prepared backdrop, the held layout gets a local crop first.
canvas._ink_pages.clear()
QtTest.QTest.keyClick(window.editor, QtCore.Qt.Key.Key_Backspace)
assert canvas._period_request is not None
assert canvas.period_preview_revision() == window.revision
window.timer.stop()
window.launch_layout()
assert window.worker is None and window.timer.isActive()
window.timer.stop()
wait(lambda: canvas.period_patch is not None)
assert canvas.period_patch.index == 1 and window.snapshot.revision != window.revision
assert "已局部更新" in window.status.text()
window.current_key, window.worker = "early-page-test", object()
partial = replace(window.snapshot, revision=window.revision, pages=window.snapshot.pages[:1])
window.publish_first_page((window.current_key, window.revision, partial))
assert canvas.snapshot is window.snapshot and len(canvas.snapshot.pages) == 2
assert canvas.period_patch and canvas.period_patch.index == 1
window.worker = None
window.timer.start(0)
wait(confirmed)
assert window.buffer.raw == two_pages[:-1]

window.editor.undo()
wait(confirmed)
canvas._ink_pages.clear()
QtTest.QTest.keyClick(window.editor, QtCore.Qt.Key.Key_Backspace)
assert canvas._period_request is not None
window.editor.undo()
assert canvas._period_request is None
wait(lambda: confirmed() and canvas._period_worker is None)
assert canvas.period_patch is None and window.buffer.raw == two_pages
window.recovery_timer.stop()
window.dirty = False
window.close()
"""
    result = subprocess.run(
        [sys.executable, "-B", "-c", program, str(project)],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_SCALE_FACTOR": dpr,
             "INKSTRUCT_LAYOUT_PREVIEW_HOME": str(tmp_path)},
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=45,
    )
    assert result.returncode == 0, result.stdout + result.stderr
