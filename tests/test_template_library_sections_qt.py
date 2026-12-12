"""Template library navigation, disclosure and conditional actions in a real Qt widget."""
import time
from pathlib import Path

from PySide6 import QtCore, QtTest, QtWidgets

from inkstruct.document.flow_template import FlowTemplate, PageLayout
from inkstruct.document.template_authoring import template_json
from inkstruct.editor import template_library


def test_template_sections_actions_and_preview_order(tmp_path, monkeypatch):
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    # The library scans real files in this temporary workspace, including a vanished recent file.
    editor = QtWidgets.QWidget()
    editor.workspace = tmp_path
    external = tmp_path / "实验用纸.json"
    lost = tmp_path / "已移动.json"
    layouts = tuple(PageLayout(key, name) for key, name in (
        ("spare", "备用"), ("later", "续页"), ("first", "首页")))
    template = FlowTemplate(name="报告", kind="custom", layouts=layouts,
                            start_pages=("first",), loop_pages=("later",))
    external.write_text(template_json(template), encoding="utf-8")
    monkeypatch.setattr(template_library, "catalog_paths", lambda: [external, lost])
    monkeypatch.setattr(template_library.GlobalDefaultsStore, "make_settings", staticmethod(
        lambda: QtCore.QSettings(str(tmp_path / "settings.ini"), QtCore.QSettings.IniFormat)))
    library = template_library.TemplateLibrary(editor)
    library.resize(720, 390)
    library.show()

    def settled():
        deadline = time.monotonic() + 8
        while library.preview_jobs or library.metadata_jobs:
            app.processEvents()
            assert time.monotonic() < deadline
            time.sleep(.01)
        app.processEvents()

    def key(widget, keycode=QtCore.Qt.Key_Space):
        widget.setFocus()
        QtTest.QTest.keyClick(widget, keycode)
        app.processEvents()

    def select_path(path):
        for i in range(library.list.count()):
            item = library.list.item(i)
            if Path(item.data(QtCore.Qt.UserRole)["path"]) == path:
                library.list.setCurrentItem(item)
                return
        raise AssertionError(path)

    try:
        settled()
        assert library.selected()["builtin"] and library.layout_name.isVisible()
        assert not library.layouts.isVisible() and library.preview.isVisible()
        assert not library.kind.isVisible() and not library.info.isVisible()
        assert not library.more_button.menu().isVisible()
        key(library.filters_toggle)
        library.kind.setCurrentIndex(2)
        key(library.filters_toggle)
        assert "自定义模板" in library.filters_toggle.text() and "自定义模板" in library.page_meta.text()
        assert library.clear_filters_button.isVisible() and not library.use_button.isEnabled()
        key(library.clear_filters_button)
        assert library.filters_toggle.text() == "筛选" and library.selected()["builtin"]
        assert library.use_button.isEnabled() and not library.clear_filters_button.isVisible()
        key(library.filters_toggle)
        key(library.recent)
        select_path(external)
        settled()
        assert library.layouts.isVisible() and not library.layout_name.isVisible()
        assert [library.layouts.itemData(i) for i in range(3)] == ["first", "later", "spare"]
        key(library.layouts, QtCore.Qt.Key_Down)
        settled()
        assert library.layouts.currentData() == "later" and library.preview.isVisible()
        assert library.add_recent.isVisible() and library.use_button.isEnabled()
        key(library.info_toggle)
        assert str(external) in library.info.toPlainText()
        menu = library.more_button.menu()
        shown = []
        def dismiss_menu():
            shown.append([action.text() for action in menu.actions()])
            menu.hide()
        menu.aboutToShow.connect(lambda: QtCore.QTimer.singleShot(0, dismiss_menu))
        key(library.more_button)
        assert shown and library.export_button.text() in shown[0]
        assert library.default_button.isEnabled()
        assert all(not action.isEnabled() for action in library.managed_actions)
        assert not library.migrate_action.isEnabled()
        library.add_recent.click()
        settled()
        assert library.selected()["managed"] and all(a.isEnabled() for a in library.managed_actions)
        assert not library.add_recent.isVisible()

        from inkstruct import resource_delete
        prompted = []
        def keep(parent, name, impact):
            prompted.append(name)
            return None
        monkeypatch.setattr(resource_delete, "delete_choice", keep)
        library.activateWindow()
        library.list.setFocus()
        app.processEvents()
        QtTest.QTest.keyClick(library.list, QtCore.Qt.Key_Delete)
        settled()
        assert prompted and library.selected()["managed"] and library.use_button.isEnabled()

        select_path(lost)
        settled()
        assert library.template is None and not library.use_button.isEnabled()
        assert "读取失败" in library.preview_status.text() and library.folder_action.isEnabled()
        assert not library.copy_button.isEnabled() and not library.add_recent.isEnabled()
        library.search.setText("没有这样的模板")
        assert library.selected() is None and "没有匹配" in library.summary.text()
        assert not library.more_button.isEnabled() and not library.add_recent.isVisible()
        library.search.clear()
        assert library.selected()["builtin"] and library.use_button.isEnabled()
        monkeypatch.setattr(QtWidgets.QInputDialog, "getItem", lambda *args: ("简单模板", True))

        def save_new():
            dialog = app.activeModalWidget()
            dialog.name.setText("新建信纸")
            QtTest.QTest.mouseClick(dialog.confirm, QtCore.Qt.LeftButton)

        QtCore.QTimer.singleShot(30, save_new)
        create = next(b for b in library.findChildren(QtWidgets.QPushButton) if b.text() == "新建模板…")
        QtTest.QTest.mouseClick(create, QtCore.Qt.LeftButton)
        settled()
        assert library.selected()["managed"]["name"] == "新建信纸"
        assert library.template.revision.number == 1
    finally:
        settled()
        library.close()
        editor.close()
