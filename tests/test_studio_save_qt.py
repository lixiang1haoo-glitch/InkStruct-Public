"""Exercise saved/dirty feedback with queued completions and real temporary packages."""

import os
import subprocess
import sys


def test_save_feedback_is_bound_to_the_document_and_revision(tmp_path):
    result = subprocess.run(
        [sys.executable, "-B", __file__, str(tmp_path)],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen",
             "INKSTRUCT_LAYOUT_PREVIEW_HOME": str(tmp_path)},
        capture_output=True, text=True, timeout=45,
    )
    assert result.returncode == 0, result.stdout + result.stderr


if __name__ == "__main__":
    from pathlib import Path
    import stat
    from threading import Event
    from unittest.mock import patch

    from PySide6 import QtCore as C, QtTest, QtWidgets as W
    from inkstruct.document.package import load_package
    from inkstruct.editor import mixed

    root = Path(sys.argv[1])
    C.QSettings.setDefaultFormat(C.QSettings.IniFormat)
    C.QSettings.setPath(C.QSettings.IniFormat, C.QSettings.UserScope, str(root))
    app = W.QApplication([])
    w = mixed.MixedWindow()
    w.resize(1330, 800)
    w.show()
    w.activateWindow()
    ui = w.studio_workspace
    errors = []
    w.message_error = errors.append
    w.recovery_timer.setInterval(60000)
    original = mixed.save_package
    path = root / ("光电效应&预习报告" * 7 + ".inkdoc")
    other = root / "另一个项目.inkdoc"

    def wait(condition):
        for _ in range(800):
            if condition():
                return
            QtTest.QTest.qWait(10)
        raise AssertionError((w.status.text(), errors))

    def delayed_save(edit_while_saving, *, fail=False):
        entered, release = Event(), Event()

        def delay(*args, **kwargs):
            entered.set()
            assert release.wait(10)
            if fail:
                raise PermissionError("旧项目写入失败")
            return original(*args, **kwargs)

        with patch.object(mixed, "save_package", delay):
            try:
                assert w.request_project_save()
                wait(entered.is_set)
                assert ui.state.text() == "保存中…"
                edit_while_saving()
            finally:
                release.set()
            wait(lambda: w.project_save is None)

    try:
        app.processEvents()
        assert ui.title.text() == "未命名文档" and not ui.state.text()
        w.editor.insertPlainText("1")
        with patch.object(W.QFileDialog, "getSaveFileName", return_value=("", "")) as choose:
            QtTest.QTest.keyClick(w.editor, C.Qt.Key_S, C.Qt.ControlModifier)
            assert choose.call_count == 1 and ui.state.text() == "未保存" and not errors
        with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(path), "")):
            delayed_save(lambda: w.editor.insertPlainText("2"))
        assert w.dirty and w.session_path == path and ui.state.text() == "未保存"
        assert load_package(path).session.source == "1" and w.source_session.source == "12"
        assert ui.title.text().endswith(".inkdoc") and "…" in ui.title.text()
        assert ui.title.toolTip() == str(path)
        with patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Cancel) as prompt:
            assert not w.confirm_discard() and prompt.call_count == 1
        saved = path.read_bytes()
        path.write_bytes(saved + b"external edit")
        assert w.request_project_save()
        wait(lambda: w.project_save is None)
        assert path.read_bytes() == saved + b"external edit"
        assert ui.state.text() == "保存失败" and ui.retry.isVisible() and "修改" in errors.pop()
        path.write_bytes(saved)
        QtTest.QTest.mouseClick(ui.retry, C.Qt.LeftButton)
        wait(lambda: w.project_save is None)
        assert ui.state.text() == "已保存" and not ui.retry.isVisible() and not w.dirty
        assert load_package(path).session.source == "12"
        other.write_bytes(saved)
        for fail in (True, False):
            w.load_project_path(path)
            w.editor.insertPlainText("3")
            delayed_save(lambda: w.load_project_path(other), fail=fail)
            assert not errors and w.session_path == other and not w.dirty
            assert ui.state.text() == "已保存" and ui.title.text() == other.name
            assert w.source_session.source == "1" and other.read_bytes() == saved
        if sys.platform == "win32":
            path.chmod(stat.S_IREAD)
            w.load_project_path(path)
            assert ui.state.text() == "只读"
            dest = root / "校订稿.inkdoc"
            with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(dest), "")):
                assert w.save_project_as()
            assert w.session_path == dest and ui.state.text() == "已保存"
        w.document_panel.enabled.click()
        with patch.object(W.QFileDialog, "getSaveFileName", return_value=(str(root / "正文.md"), "")):
            w.save_text()
        assert (root / "正文.md").exists() and w.dirty and ui.state.text() == "未保存"
        assert not errors
    finally:
        if path.exists():
            path.chmod(stat.S_IWRITE | stat.S_IREAD)
        w.timer.stop()
        w.recovery_timer.stop()
        if w.cancelled:
            w.cancelled.set()
        w.pool.waitForDone()
        w.dirty = False
        w.close()
