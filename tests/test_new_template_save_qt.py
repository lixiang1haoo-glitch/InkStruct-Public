"""Save a new workbench draft to the library or a user-selected JSON file."""
from PySide6 import QtCore, QtWidgets as W
from PySide6.QtTest import QTest
import pytest

from inkstruct.document.flow_template import FlowTemplate, PageLayout
from inkstruct.document.template_authoring import read_template
from inkstruct.editor.flow_template_designer import FlowTemplateDesigner
from inkstruct.editor import template_manager
from inkstruct.editor.template_creation import PaperWizard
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
    assert dialog.confirm.text() == "保存到模板库"
    assert dialog.confirm.property("inkRole") == "primary"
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
    save_as = next(b for b in dialog.findChildren(W.QPushButton) if b.isVisible() and b.text() == "另存文件并入库…")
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


@pytest.mark.parametrize("default", [False, True])
def test_picker_search_retains_suffix_and_confirms_from_keyboard(tmp_path, monkeypatch, default):
    app = W.QApplication.instance() or W.QApplication([])
    parent = W.QWidget()
    parent.workspace = tmp_path
    store = TemplateStore(tmp_path / "templates")
    monkeypatch.setattr(template_manager, "catalog_paths", lambda: [])
    for i in range(1, 23):
        store.create(FlowTemplate(name=f"大学物理实验报告纸（教务处统一印刷版）第{i}组"))
    picker = template_manager.TemplatePicker(FlowTemplate.ordinary(), parent, default=default)
    picker.show()
    app.processEvents()
    ok = picker.buttons.button(W.QDialogButtonBox.Ok)
    assert ok.isDefault() and ok.property("inkRole") == "primary"
    assert ok.text() == ("使用此默认模板" if default else "应用到当前文档")
    for width in (650, 1200):
        picker.resize(width, 420)
        app.processEvents()
        assert picker.list.horizontalScrollBar().maximum() == 0
        assert picker.import_button.width() == picker.import_button.sizeHint().width()
    picker.search.setFocus()
    picker.search.setText("不存在")
    assert not ok.isEnabled() and picker.template is None
    picker.search.clear()
    QTest.keyClicks(picker.search, "22")
    assert picker.template.name.endswith("第22组")
    assert picker.list.currentItem().text().splitlines() == [picker.template.name, "库内 · 修订 1"]
    QTest.keyClick(picker.search, QtCore.Qt.Key_Return)
    assert picker.result() == W.QDialog.Accepted
    parent.close()


def test_wizard_choices_are_compact_and_keyboard_accessible(monkeypatch):
    app = W.QApplication.instance() or W.QApplication([])
    wizard = PaperWizard()
    wizard.show()
    app.processEvents()
    compact = wizard.size()
    assert compact.width() < 700 and compact.height() < 350
    for width in (960, 1200):
        wizard.resize(width, 660)
        app.processEvents()
        for button in (wizard.import_button, wizard.blank_button):
            assert button.width() == button.sizeHint().width() and button.accessibleDescription()
    prompts = []
    monkeypatch.setattr(W.QFileDialog, "getOpenFileNames", lambda *_: (prompts.append("open") or [], ""))
    QTest.keyClick(wizard.import_button, QtCore.Qt.Key_Space)
    assert prompts == ["open"] and wizard.stack.currentIndex() == 0
    QTest.keyClick(wizard.blank_button, QtCore.Qt.Key_Space)
    assert wizard.stack.currentIndex() == 1 and wizard.bank.count() == 1
    assert wizard.width() > compact.width() and wizard.height() > compact.height()
    wizard.resize(740, 510)
    app.processEvents()
    editor_size = wizard.size()
    wizard.back.click()
    app.processEvents()
    assert wizard.size() == compact
    wizard.blank_button.click()
    app.processEvents()
    assert wizard.size() == editor_size
    wizard.reject()
