from threading import Event

from PySide6 import QtCore
from inkstruct.fonts import ui
from inkstruct.fonts.publication import publication_stamp
from inkstruct.fonts.review_progress import counted
from test_font_creation_dialog_qt import wait_for
from test_symbol_selection import app, captured


def test_counted_reports_only_completed_inputs():
    events = []
    work = counted(["first", "second"], "检查", lambda *args: events.append(args))
    assert next(work) == "first"
    assert events == [("检查", 0, 2)]
    assert list(work) == ["second"]
    assert events[-1] == ("检查", 2, 2)


def test_snapshot_includes_nested_compressed_and_changed_inputs(tmp_path):
    child = tmp_path / "inner"
    child.mkdir()
    source = child / "x.json.gz"
    source.write_bytes(b"first")
    before = dict(publication_stamp("writer", tmp_path, None))
    assert set(before) == {source, tmp_path}
    source.write_bytes(b"updated data")
    assert dict(publication_stamp("writer", tmp_path, None))[source] != before[source]


def test_progress_from_worker_and_discarded_review(app, tmp_path, monkeypatch):
    source = tmp_path / "samples"
    captured(source)
    entered, changed, returned = Event(), Event(), Event()
    real = ui.review_selection

    def review(*args, progress, **kwargs):
        if not entered.is_set():
            progress("验收阶段", 3, 8)
            entered.set()
            assert changed.wait(10)
            try:
                progress("已过期", 5, 8)
            finally:
                returned.set()
        return real(*args, progress=progress, **kwargs)

    monkeypatch.setattr(ui, "review_selection", review)
    library = ui.FontLibrary(tmp_path / "fonts")
    library.writer.setText("fixture")
    library.symbols.setText(str(source))
    library.create_button.click()
    try:
        wait_for(lambda: entered.is_set() and "3 / 8" in library.coverage_summary.text())
        assert (library.check_progress.value(), library.check_progress.maximum()) == (3, 8)
        assert library.check_progress.isVisible() and not library.build_button.isEnabled()
        library.name.setText("修改后的名称")
    finally:
        changed.set()
    wait_for(library.build_button.isEnabled)
    assert returned.is_set() and "已过期" not in library.coverage_summary.text()
    library.publication.reject()
    QtCore.QThreadPool.globalInstance().waitForDone()
