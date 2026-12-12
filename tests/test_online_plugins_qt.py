"""Test directory refresh, offline cache and verified import through the Qt library."""

from base64 import b64encode
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

import pytest


def fixtures():
    from inkstruct.editor.plugin_catalog import BUNDLED
    from inkstruct.editor.plugin_registry import REPOSITORY
    manifest = json.loads((BUNDLED / "plugin.json").read_bytes())
    manifest.pop("options_schema", None)
    manifest.update(id="org.example.from-online", name="在线测试", version="1.0.0")
    ui = json.loads((BUNDLED / manifest["ui"]).read_bytes())
    ui["commands"][0].update(id="online-example", label=manifest["name"])
    icon = (BUNDLED / manifest["icon"]).read_bytes()
    archive = BytesIO()
    with ZipFile(archive, "w") as out:
        out.writestr("plugin.json", json.dumps(manifest))
        out.writestr(manifest["ui"], json.dumps(ui))
        out.writestr(manifest["icon"], icon)
    content = archive.getvalue()
    entry = {key: manifest[key] for key in ("id", "version", "name", "author", "description", "host")}
    entry.update(url=f"{REPOSITORY}/releases/download/test-v1/test.inkplugin",
                 permissions=ui["permissions"], icon=b64encode(icon).decode("ascii"),
                 sha256=sha256(content).hexdigest(), size=len(content))
    return entry, content


def test_online_accepts_only_the_pinned_compatible_package():
    from inkstruct.editor.plugin_registry import download_package, parse_catalog
    manifest, content = fixtures()

    def parse(entry):
        return next(iter(parse_catalog(json.dumps({"schema_version": 1, "plugins": [entry]}).encode()).values()))

    expected = parse(manifest)
    assert expected.compatible and expected.icon and download_package(expected, lambda *_: content) == content
    with pytest.raises(ValueError, match="校验值"):
        download_package(expected, lambda *_: b"x" * expected.size)
    with pytest.raises(ValueError, match="清单"):
        download_package(parse({**manifest, "id": "org.example.wrong"}), lambda *_: content)
    assert not parse({**manifest, "host": {"min": "9.0.0"}}).compatible
    with pytest.raises(ValueError, match="下载"):
        parse({**manifest, "url": "https://example.com/redirected.inkplugin"})


@pytest.mark.skipif(sys.platform != "win32", reason="plotter host is Windows-only")
def test_online_library_import_through_qt(tmp_path):
    result = subprocess.run([sys.executable, "-B", "-X", "utf8", __file__, str(tmp_path)],
                            env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
                            capture_output=True, text=True, encoding="utf-8", timeout=85)
    assert result.returncode == 0, result.stdout + result.stderr


def exercise(root, *, live=False):
    from threading import get_ident
    from time import monotonic
    from PySide6 import QtCore, QtTest, QtWidgets
    from inkstruct.application import InkStructWindow
    from inkstruct.editor.plugin_registry import CATALOG_URL

    app = QtWidgets.QApplication([])
    QtCore.QSettings.setDefaultFormat(QtCore.QSettings.Format.IniFormat)
    QtCore.QSettings.setPath(QtCore.QSettings.Format.IniFormat, QtCore.QSettings.Scope.UserScope, str(root))
    workspace = root / "workspace"
    manifest, content = fixtures()
    raw = json.dumps({"schema_version": 1, "plugins": [manifest]}).encode()
    window = InkStructWindow(workspace=workspace)
    library = window.plugin_library
    online = library.online
    main_thread = get_ident()
    switch = {"offline": False, "corrupt": False}
    requested = []

    def simulated_transfer(url, limit):
        assert get_ident() != main_thread
        requested.append(url)
        if switch["offline"]:
            raise OSError("network unavailable")
        if url == CATALOG_URL:
            assert len(raw) <= limit
            return raw
        assert url == manifest["url"] and limit == len(content)
        return content if not switch["corrupt"] else b"x" * len(content)

    if not live:
        online.transfer = simulated_transfer
    window.setAttribute(QtCore.Qt.WidgetAttribute.WA_DontShowOnScreen)
    if live:
        window.statusBar().hide()
    window.resize(1050, 720)
    window.show()
    window.navigation_buttons[7].click()
    assert library.tabs.currentIndex() == 0 and online.task is None
    library.tabs.setCurrentWidget(online)
    name = "书写笔序预览" if live else manifest["name"]
    identity = "org.inkstruct.stroke-preview" if live else manifest["id"]

    def wait():
        limit = monotonic() + 35
        while online.task is not None and monotonic() < limit:
            QtTest.QTest.qWait(15)
        assert online.task is None, online.notice.text()

    try:
        wait()
        assert online.cache.is_file(), online.notice.text()
        assert online.rows.count() == (2 if live else 1), online.notice.text()
        online.search.setText(name)
        assert online.rows.count() == 1 and online.selected().id == identity
        assert online.download_button.isEnabled()
        assert online.download_button.minimumWidth() >= 144
        if not live:
            switch["corrupt"] = True
            online.download_button.click()
            wait()
            assert not library.installed_plugin(identity) and "校验值" in online.notice.text()
            switch.update(corrupt=False, offline=True)
            online.refresh_button.click()
            wait()
            assert "上次成功加载" in online.notice.text() and online.selected().id == identity
            assert online.cache.read_bytes() == raw
            switch["offline"] = False
        else:
            image = window.grab()
            assert image.save(str(root / "online-plugins.png"))
        online.download_button.click()
        wait()
        assert library.tabs.currentIndex() == 0, online.notice.text()
        assert not library.installed_plugin(identity).enabled and library.selected().contribution.plugin_id == identity
        library.toggle.click()
        assert library.installed_plugin(identity).enabled
        panel = window.editor.machine_panel
        if live:
            assert any(name in action.text() for action in panel.plugin_commands.menu.actions())
        else:
            assert panel.findChild(QtWidgets.QPushButton, "plugin-online-example")
            assert requested == [CATALOG_URL, manifest["url"], CATALOG_URL, manifest["url"]]
        library.tabs.setCurrentWidget(online)
        assert online.download_button.text() == "已安装" and not online.download_button.isEnabled()
        print(f"Qt online download, local import and activation verified for {identity}")
    finally:
        window.editor.timer.stop()
        if window.editor.cancelled:
            window.editor.cancelled.set()
        QtCore.QThreadPool.globalInstance().waitForDone()
        window.tabs.currentChanged.disconnect()
        window.editor.dirty = False
        window.close()


if __name__ == "__main__":
    exercise(Path(sys.argv[1]), live="--live" in sys.argv[2:])
