"""Save a new workbench draft to the library or a user-selected JSON file."""
from PySide6 import QtCore, QtWidgets as W
from PySide6.QtTest import QTest
import pytest

from inkstruct.document.flow_template import FlowTemplate, PageLayout
from inkstruct.document.template_authoring import read_template
from inkstruct.editor.flow_template_designer import FlowTemplateDesigner
from inkstruct.editor import template_manager
from inkstruct.resource_catalog import TemplateStore


@pytest.mark.parametrize("template", [
    FlowTemplate(),
    FlowTemplate(kind="custom", layouts=(PageLayout("cover", "封面"),), start_pages=("cover",)),
])
def test_save_new_template_directly(tmp_path, monkeypatch, template):
    app = W.QApplication.instance() or W.QApplication([])
    dialog = FlowTemplateDesigner(template, document_mode=False, create_mode=True)
    dialog.workspace = tmp_path
    dialog.show()
    app.processEvents()
    dialog.name.setFocus()
    dialog.name.setText("华科信纸")
    assert dialog.confirm.text() == "保存模板"
    monkeypatch.setattr(W.QFileDialog, "getSaveFileName", lambda *args: pytest.fail("Unexpected file dialog"))
    QTest.mouseClick(dialog.confirm, QtCore.Qt.LeftButton)
    assert dialog.result() == W.QDialog.Accepted
    store = TemplateStore(tmp_path / "templates")
    assert store.entries() == [dialog.saved_revision]
    saved = store.read(dialog.saved_revision)
    assert (saved.kind, saved.name, saved.start_pages) == (template.kind, "华科信纸", template.start_pages)
    assert saved.revision.number == 1
    same_name = store.create(FlowTemplate(name="华科信纸"))
    assert store.read(same_name).revision.template_id != saved.revision.template_id


def test_save_as_filename_visible_and_cancel_retry(tmp_path, monkeypatch):
    app = W.QApplication.instance() or W.QApplication([])
    dialog = FlowTemplateDesigner(FlowTemplate(), document_mode=False, create_mode=True)
    dialog.workspace = tmp_path
    dialog.show()
    app.processEvents()
    save_as = next(b for b in dialog.findChildren(W.QPushButton) if b.isVisible() and b.text() == "另存为新模板…")
    chooser = W.QFileDialog.getSaveFileName
    names = []
    target = tmp_path / "另选文件名.json"
    def choose(parent, title, suggestion, file_filter):
        def inspect():
            picker = app.activeModalWidget()
            field = picker.findChild(W.QLineEdit, "fileNameEdit")
            names.append(field.text())
            if len(names) == 1:
                picker.reject()
            else:
                picker.setDirectory(str(tmp_path))
                field.setText(target.name)
                picker.accept()
        QtCore.QTimer.singleShot(50, inspect)
        return chooser(parent, title, suggestion, file_filter, options=W.QFileDialog.DontUseNativeDialog)

    monkeypatch.setattr(W.QFileDialog, "getSaveFileName", choose)
    monkeypatch.setattr(template_manager, "remember_template", lambda path: None)
    store = TemplateStore(tmp_path / "templates")
    dialog.name.setText("华科信纸")
    QTest.mouseClick(save_as, QtCore.Qt.LeftButton)
    assert dialog.isVisible() and not store.entries()
    dialog.name.setText("第二版：华科信纸")
    QTest.mouseClick(save_as, QtCore.Qt.LeftButton)
    assert names == ["华科信纸.json", "第二版：华科信纸.json"]
    assert dialog.result() == W.QDialog.Accepted
    entry, = store.entries()
    assert read_template(target) == store.read(entry)
    assert read_template(target).name == "第二版：华科信纸"


@pytest.mark.parametrize(("name", "expected"), [
    ("试卷.json", "试卷.json"), ("院系/专业", "院系_专业.json"), ("CON", "_CON.json"),
])
def test_suggested_filename(name, expected):
    assert template_manager.template_filename(name) == expected
