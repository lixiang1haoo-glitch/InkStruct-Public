"""Exercise the font manager's disclosures, tabs and file actions in a small window."""
import time

from PySide6 import QtCore, QtTest, QtWidgets

from inkstruct.fonts.importer import build_font
from inkstruct.fonts.ui import FontLibrary
from test_font_packages import recorded


def wait_for(app, check):
    deadline = time.monotonic() + 8
    while not check():
        assert time.monotonic() < deadline
        app.processEvents()
        time.sleep(.01)


def test_font_manager_small_window_and_conditional_actions(tmp_path):
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    root = tmp_path / 'fonts'
    root.mkdir()
    font = root / 'Fixture.inkfont'
    build_font(font, writer='fixture', name='用于测试', symbols=recorded(tmp_path), package_kind='user')
    library = FontLibrary(root)
    library.resize(580, 360)
    library.show()
    try:
        wait_for(app, lambda: library.use_button.isEnabled() and library.metadata_for(font))
        assert library.use_button.width() >= library.use_button.fontMetrics().horizontalAdvance(library.use_button.text()) + 26
        assert not library.writer_filter.isVisible() and not library.more_button.menu().isVisible()
        assert library.import_button.menu().actions()[0].text() == '导入旧字体并携带压力与时间…'
        assert library.create_button.isVisible()
        library.filter_toggle.setFocus()
        QtTest.QTest.keyClick(library.filter_toggle, QtCore.Qt.Key_Space)
        library.writer_filter.setCurrentIndex(library.writer_filter.findData('fixture'))
        assert library.selected() == font and library.list.count() == 1
        library.details_tabs.setCurrentIndex(3)
        wait_for(app, lambda: library.file_verify.isVisible())
        assert 'font_id' in library.file_info.toPlainText() and '读取与验证' in library.file_info.toPlainText()
        commands = library.more_button.menu()
        shown = []
        def dismiss_menu():
            shown.append([action.text() for action in commands.actions()])
            commands.hide()
        commands.aboutToShow.connect(lambda: QtCore.QTimer.singleShot(0, dismiss_menu))
        library.more_button.setFocus()
        QtTest.QTest.keyClick(library.more_button, QtCore.Qt.Key_Space)
        assert shown and library.default_button.text() in shown[0]
        assert library.export_button.isEnabled() and library.verify_button.isEnabled()
        assert library.convert_action.isEnabled() and library.refresh_button in commands.actions()
        assert library.detail_scroll.verticalScrollBar().maximum() > 0
        picked = []
        library.use_requested.connect(picked.append)
        library.use_button.setFocus()
        QtTest.QTest.keyClick(library.use_button, QtCore.Qt.Key_Space)
        assert picked == [str(font)]
        # A structurally unreadable package keeps its file-management actions.
        bad = root / 'Broken.inkfont'
        bad.write_bytes(b'not a font')
        library.writer_filter.setCurrentIndex(0)
        library.refresh(str(bad))
        wait_for(app, library.retry_button.isVisible)
        assert library.font_title.text() == 'Broken'
        assert not library.use_button.isEnabled() and not library.export_button.isEnabled()
        assert library.folder_action.isEnabled() and library.rename_action.isEnabled()
        library.search.setText('没有此字体')
        assert library.empty_title.text() == '没有匹配的字体'
        assert not library.retry_button.isVisible() and not library.archive_action.isEnabled()
    finally:
        QtCore.QThreadPool.globalInstance().waitForDone()
        app.processEvents()
        library.close()
