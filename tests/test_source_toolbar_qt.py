"""Workspace toolbar uses reversible source edits and the existing field form."""

import os
import subprocess
import sys

import pytest

from inkstruct.document.editing import SourceSession
from inkstruct.document.markdown import parse_markdown
from inkstruct.document.paragraph_commands import apply_alignment, paragraph_selection, source_blocks


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
def test_split_alignment_preserves_unselected_paragraphs_and_source_identities(newline):
    original = newline.join((r"\begin{paragraphalign}{center}", "第一段", "", "第二段𠮷", "",
                             "第三段", r"\end{paragraphalign}", "", "正文"))
    session = SourceSession(original)
    before = session.identity_record()
    start = original.index("二")
    selection = paragraph_selection(original, source_blocks(original), start, start + 1)
    target = apply_alignment(session, selection, "right")
    assert session.source[target.start:target.end] == "第二段𠮷"
    paragraph_modes = [dict(node.attributes).get("paragraph_align") for node in parse_markdown(session).nodes]
    assert paragraph_modes == ["center", "right", "center", None]
    for value in ("第一段", "第二段𠮷", "第三段", "正文"):
        a = original.index(value)
        b = session.source.index(value)
        assert tuple(before["atom_ids"][a:a+len(value)]) == session.atom_ids[b:b+len(value)]
    assert session.undo() and session.source == original


@pytest.mark.parametrize("source", [":::field key\n内容\n:::", "|头|\n|---|\n|值|", "\x60\x60\x60\n内容\n\x60\x60\x60"])
def test_alignment_rejects_non_body(source):
    with pytest.raises(ValueError):
        paragraph_selection(source, source_blocks(source, fields=True), 0, len(source))


PROGRAM = r'''
import os, sys, time
from dataclasses import replace
from pathlib import Path
from PySide6 import QtCore, QtTest, QtWidgets
sys.path.insert(0, str(Path.cwd() / "packaging"))
os.environ["INKSTRUCT_LAYOUT_PREVIEW_HOME"] = str(Path(sys.argv[1]) / "private")
from inkstruct_layout_launcher import configure_preview
configure_preview()
os.environ.pop("INKSTRUCT_LAYOUT_PREVIEW", None)
from inkstruct.assets.resolver import AssetResolver
from inkstruct.document.flow_template import FlowTemplate, NamedField, PageLayout, TextFrame
from inkstruct.document.schema import SourceSpan
from inkstruct.document.template import Region
from inkstruct.editor.mixed import MixedWindow
app = QtWidgets.QApplication([])
source = ":::field field_60d06071\n\n:::\n\n123\n\n456"
w = MixedWindow(source=source)
body = TextFrame("body", "正文", Region("body", 10, 35, 175, 235))
field = TextFrame("name-frame", "学生姓名", Region("name-frame", 10, 10, 65, 15),
                  role="field", field_id="field_60d06071")
template = FlowTemplate(kind="custom", layouts=(PageLayout("front", "首页", (field, body)),),
                        fields=(NamedField("field_60d06071", "学生姓名"),), loop_pages=("front",))
w.flow = replace(w.flow, template=template)
w.resolver = AssetResolver(builtin_numbers=True)
w.resize(1360, 900)
w.show()
w.workspace_views.set_mode("split", persist=False)
w.schedule_layout()
toolbar = w.source_toolbar
def wait(condition):
    end = time.monotonic() + 15
    while time.monotonic() < end:
        app.processEvents()
        if condition():
            return
        time.sleep(.01)
    raise AssertionError(w.status.text())
wait(lambda: w.snapshot and w.canvas.isEnabled() and not w.worker)
toolbar.refresh()
assert any(chip.text()=="学生姓名" and chip.isVisible() for chip in toolbar.chips)
assert w.menuBar().actions()[2].text()=="视图" and w.mode_picker.isVisible()
assert w.mode_picker.parentWidget() is toolbar
assert not any(b.text()=="大纲" for b in w.findChildren(QtWidgets.QToolButton))
outline = next(a for menu in w.menuBar().findChildren(QtWidgets.QMenu) if menu.title()=="视图"
               for a in menu.actions() if a.text()=="大纲")
outline.trigger()
app.processEvents()
assert w.block_picker.isVisible()
split = w.workspace_views.splitter
split.moveSplitter(440, 1)
app.processEvents()
assert toolbar.align_buttons["center"].isVisible()
index = source.index("123")
w.navigate_span(SourceSpan(index+1,index+2))
QtTest.QTest.mouseClick(toolbar.align_buttons["center"], QtCore.Qt.MouseButton.LeftButton)
assert "\\begin{paragraphalign}{center}\n123\n\\end{paragraphalign}" in w.source_session.source
assert w.editor.textCursor().selectedText()=="123"
QtTest.QTest.keyClick(w.editor, QtCore.Qt.Key.Key_Z, QtCore.Qt.KeyboardModifier.ControlModifier)
assert w.source_session.source == source
split.moveSplitter(210, 1)
app.processEvents()
toolbar.refresh()
controls = [w.mode_picker, toolbar.fields, toolbar.paste]
assert all(b.isVisible() and toolbar.rect().contains(b.geometry()) for b in controls)
assert max(b.geometry().center().y() for b in controls)-min(b.geometry().center().y() for b in controls) <= 1
if toolbar.align_menu.isVisible():
    w.navigate_span(SourceSpan(index+1,index+2))
    toolbar.align_menu.menu().actions()[1].trigger()
    assert "\\begin{paragraphalign}{center}" in w.source_session.source
    w.editor.undo()
    assert w.source_session.source == source
w.mode_picker.setCurrentIndex(w.mode_picker.findData("plain-text"))
assert w.source_session.source == source and not toolbar.fields.isEnabled()
toolbar.refresh()
assert toolbar.align_buttons["center"].isEnabled()
assert "行首空格" in toolbar.align_buttons["center"].toolTip()
assert not toolbar.more.isEnabled()
w.mode_picker.setCurrentIndex(w.mode_picker.findData("markdown"))
wait(lambda: w.canvas.isEnabled() and not w.worker and not w.timer.isActive())
toolbar.refresh()
regions=toolbar.preview_fields(0,w.canvas.page_rect(0))
assert len(regions)==1 and regions[0][2]
QtTest.QTest.mouseDClick(w.canvas,QtCore.Qt.MouseButton.LeftButton,pos=regions[0][1].center().toPoint())
app.processEvents()
from inkstruct.editor.template_field_form import FieldFormDialog
form = toolbar.inline_field_form
assert isinstance(form, FieldFormDialog) and app.activeModalWidget() is None
item = form.inputs["field_60d06071"]
assert item.hasFocus()
item.setPlainText("789")
form.accept()
assert toolbar.inline_field_form is None and ":::field field_60d06071\n789\n:::" in w.source_session.source
w.dirty=False
w.close()
app.processEvents()
QtCore.QThreadPool.globalInstance().waitForDone()
'''


def test_source_toolbar_and_empty_preview_field(tmp_path):
    result = subprocess.run(
        [sys.executable, "-c", PROGRAM, str(tmp_path)],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True, text=True, timeout=45, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
