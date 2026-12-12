"""Exercise plugin migration and management through the integrated navigation."""

import os
from pathlib import Path
import subprocess
import sys

import pytest


def test_missing_bundle_and_start_permission_do_not_mount_commands(tmp_path, monkeypatch):
    import json
    from inkstruct.editor import plugin_catalog as catalog

    bundled = catalog.BUNDLED
    monkeypatch.setattr(catalog, "BUNDLED", tmp_path / "missing")
    library = catalog.PluginCatalog(tmp_path)
    assert library.active() == ()
    entry, = library.entries.values()
    assert entry.name and "无法读取内置插件" in entry.reason

    def read(name):
        data = (bundled / name).read_bytes()
        if name == "resume.ui.json":
            ui = json.loads(data)
            ui["permissions"].remove("plotter.start_at.propose")
            return json.dumps(ui).encode()
        return data

    with pytest.raises(ValueError, match="起笔提案权限"):
        catalog.read_declaration(read)


def test_plugin_icon_filename_and_dimensions_are_bounded():
    from inkstruct.editor.plugin_catalog import BUNDLED, PNG_HEADER, read_icon

    data = (BUNDLED / "resume.png").read_bytes()
    assert read_icon(lambda _: data, "resume.png") == data
    assert read_icon(lambda _: pytest.fail("read outside package root"), "../resume.png") == b""
    oversized = PNG_HEADER + (257).to_bytes(4, "big") + data[20:]
    assert read_icon(lambda _: oversized, "resume.png") == b""
    assert read_icon(lambda _: b"not a PNG", "resume.png") == b""


@pytest.mark.skipif(sys.platform != "win32", reason="plotter UI integration is Windows-only")
def test_plugin_library_navigation_import_activation_and_removal(tmp_path):
    result = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", __file__, str(tmp_path)],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True, text=True, encoding="utf-8", timeout=85,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def exercise(folder):
    import json
    from unittest.mock import patch
    from zipfile import ZipFile

    from PySide6 import QtCore, QtTest, QtWidgets
    from inkstruct.application import InkStructWindow
    from inkstruct.editor.plugin_catalog import BUNDLED, PluginCatalog

    app = QtWidgets.QApplication([])
    QtCore.QSettings.setDefaultFormat(QtCore.QSettings.Format.IniFormat)
    QtCore.QSettings.setPath(QtCore.QSettings.Format.IniFormat, QtCore.QSettings.Scope.UserScope, str(folder))
    workspace = folder / "workspace"

    def plugin_file(path, plugin_id, command_id, name, *, with_icon=False):
        manifest = json.loads((BUNDLED / "plugin.json").read_bytes())
        manifest.pop("options_schema", None)
        manifest.update(id=plugin_id, name=name, author="示例开发者")
        if not with_icon:
            del manifest["icon"]
        ui = json.loads((BUNDLED / manifest["ui"]).read_bytes())
        ui["commands"][0].update(id=command_id, label=name)
        with ZipFile(path, "w") as package:
            package.writestr("plugin.json", json.dumps(manifest))
            package.writestr(manifest["ui"], json.dumps(ui))
            if with_icon:
                package.write(BUNDLED / manifest["icon"], manifest["icon"])

    plugins = workspace / "plugins"
    plugins.mkdir(parents=True)
    plugin_file(plugins / "legacy.inkplugin", "org.example.legacy", "legacy", "已安装的插件")
    imported = folder / "sample.inkplugin"
    plugin_file(imported, "org.example.imported", "imported", "新插件", with_icon=True)
    broken = plugins / "broken.inkplugin"
    broken.write_bytes(b"incomplete")

    window = InkStructWindow(workspace=workspace)
    window.resize(1000, 720)
    window.show()
    app.processEvents()
    library = window.plugin_library
    panel = window.editor.machine_panel

    def command(identifier):
        return panel.findChild(QtWidgets.QPushButton, f"plugin-{identifier}")

    def click(widget):
        QtTest.QTest.mouseClick(widget, QtCore.Qt.MouseButton.LeftButton)
        app.processEvents()

    try:
        nav = window.findChild(QtWidgets.QToolButton, "navigate_plugins")
        templates = window.findChild(QtWidgets.QToolButton, "navigate_templates")
        sidebar = window.shell_sidebar.layout()
        assert sidebar.indexOf(templates) < sidebar.indexOf(nav) < sidebar.indexOf(window.settings_button)
        click(nav)
        assert window.tabs.currentWidget() is library and library.rows.count() == 3
        assert command("resume") and command("legacy")
        assert panel.plugin_commands.menu.isEmpty()
        assert library.name.text() == "断墨续写"
        assert "使用入口" in library.usage.text() and "使用入口" not in library.metadata.text()
        assert "「开始书写」右侧" in library.usage.text() and "「更多」" in library.usage.text()
        assert library.description.y() < library.usage.y() < library.metadata.y()
        assert "InkStruct" in library.metadata.text() and "查看本页的笔画" in library.permissions.text()
        assert library.toggle.isChecked() and "断墨续写" in library.toggle.accessibleName()
        custom = library.rows.item(0).icon().pixmap(26, 26).toImage()
        legacy = next(library.rows.item(i) for i in range(library.rows.count())
                      if library.rows.item(i).text().startswith("已安装的插件"))
        fallback = legacy.icon().pixmap(26, 26).toImage()
        assert not custom.isNull() and not fallback.isNull() and custom != fallback
        assert not library.detail_icon.pixmap().isNull()
        QtTest.QTest.keyClick(library.toggle, QtCore.Qt.Key.Key_Space)
        assert not library.toggle.isChecked()
        assert not command("resume")
        assert library.usage.text().startswith("启用后可在")
        assert [x.plugin_id for x in PluginCatalog(workspace).active()] == ["org.example.legacy"]

        with patch.object(QtWidgets.QFileDialog, "getOpenFileName", return_value=(str(imported), "")):
            click(library.import_button)
        assert library.name.text() == "新插件" and not command("imported")
        assert "示例开发者" in library.metadata.text() and not library.toggle.isChecked()
        assert library.rows.currentItem().icon().pixmap(26, 26).toImage() == custom
        click(library.toggle)
        assert command("imported") and library.toggle.isChecked()
        with patch.object(QtWidgets.QMessageBox, "question", return_value=QtWidgets.QMessageBox.StandardButton.Yes):
            click(library.remove_button)
        assert imported.is_file() and not command("imported")
        assert not (plugins / "org.example.imported.inkplugin").exists()

        library.filter_box.setCurrentIndex(library.filter_box.findData("unavailable"))
        assert library.rows.count() == 1 and "无法读取插件包" in library.description.text()
        assert not library.usage.isVisible() and not library.usage.text()
        library.filter_box.setCurrentIndex(library.filter_box.findData("disabled"))
        assert library.rows.count() == 1 and library.name.text() == "断墨续写"
        library.search.setText("不存在的搜索项")
        assert library.rows.count() == 0 and not library.toggle.isVisible()
        assert not library.usage.isVisible()
        library.search.clear()
        window.tabs.setCurrentIndex(3)
        window.navigation_buttons[7].setFocus()
        QtTest.QTest.keyClick(nav, QtCore.Qt.Key.Key_Space)
        assert window.tabs.currentWidget() is library
        assert not command("resume") and command("legacy")
    finally:
        window.editor.timer.stop()
        if window.editor.cancelled:
            window.editor.cancelled.set()
        QtCore.QThreadPool.globalInstance().waitForDone()
        window.editor.dirty = False
        window.close()


if __name__ == "__main__":
    exercise(Path(sys.argv[1]))
