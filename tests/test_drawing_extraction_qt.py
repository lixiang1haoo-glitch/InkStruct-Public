"""Exercise the original/result image bounds in the Qt extraction dialog."""

from types import SimpleNamespace

import pytest
from PySide6 import QtCore as C, QtGui as G, QtTest, QtWidgets as W

from inkstruct.drawing import extraction
from inkstruct.drawing.jobs import Tasks


@pytest.mark.parametrize(("width", "height"), [(1672, 941), (370, 840), (640, 640)])
def test_extraction_result_uses_the_source_preview_frame(tmp_path, monkeypatch, width, height):
    app = W.QApplication.instance() or W.QApplication([])
    page = W.QWidget()
    page.store = SimpleNamespace(workspace=tmp_path)
    page.tasks = Tasks(page)
    device = ("Vulkan0", "Test GPU", False)
    monkeypatch.setattr(extraction, "probe_devices", lambda _store: [device])
    monkeypatch.setattr(extraction, "recommend", lambda choices, _timings: choices[0])
    settings = C.QSettings(str(tmp_path / "preferences.ini"), C.QSettings.Format.IniFormat)
    monkeypatch.setattr(extraction.GlobalDefaultsStore, "make_settings", staticmethod(lambda: settings))

    raster = G.QImage(width, height, G.QImage.Format.Format_RGB32)
    raster.fill(C.Qt.GlobalColor.white)
    buffer = C.QBuffer()
    assert buffer.open(C.QIODevice.OpenModeFlag.WriteOnly) and raster.save(buffer, "PNG")
    layer = SimpleNamespace(data=bytes(buffer.data()))
    result = tmp_path / "result.svg"
    result.write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">'
        f'<rect width="{width}" height="{height}" fill="#123456"/></svg>',
        encoding="utf-8",
    )
    monkeypatch.setattr(extraction, "generate", lambda *_args: result)

    def wait_for_job():
        limit = C.QDeadlineTimer(3000)
        while page.tasks.worker and not limit.hasExpired():
            QtTest.QTest.qWait(10)
        app.processEvents()
        assert not page.tasks.worker, page.tasks.message

    dialog = extraction.Extraction(page, layer)
    try:
        dialog.show()
        wait_for_job()
        assert dialog.start.isEnabled()
        QtTest.QTest.mouseClick(dialog.start, C.Qt.MouseButton.LeftButton)
        wait_for_job()
        assert dialog.result == result and dialog.accept_result.isEnabled()
        before = dialog.before.pixmap()
        after = dialog.after.pixmap().toImage()
        assert after.size() == before.size()
        assert abs(after.width() * height / width - after.height()) <= max(1, height / width)
        for x, y in ((0, 0), (after.width() - 1, after.height() - 1)):
            assert after.pixelColor(x, y).name() == "#123456"
    finally:
        wait_for_job()
        dialog.close()
