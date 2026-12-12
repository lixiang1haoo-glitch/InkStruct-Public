"""InkStruct integrated desktop: capture, generate, publish, compose."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from .fonts import APP_VERSION
from .global_defaults import GlobalDefaultsStore
from .theme import theme_preference, use_platform_theme
from .qt_locale import install_zh_cn


def resources_root():
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))


def database_path():
    root = resources_root()
    return (
        root / "data/characters.sqlite3"
        if getattr(sys, "frozen", False)
        else root / "artifacts/structures/characters.sqlite3"
    )


def workspace_path():
    location = QtCore.QStandardPaths.writableLocation(QtCore.QStandardPaths.GenericDataLocation)
    return Path(location) / "InkStruct" / "workspace"


def startup_card(icon, message):
    screen = QtGui.QGuiApplication.primaryScreen()
    scale = screen.devicePixelRatio() if screen else 1
    card = QtGui.QPixmap(round(344 * scale), round(148 * scale))
    card.setDevicePixelRatio(scale)
    card.fill(QtGui.QColor('#f4f8fd'))
    painter = QtGui.QPainter(card)
    icon.paint(painter, QtCore.QRect(28, 35, 72, 72))
    font = painter.font()
    font.setPointSize(19)
    font.setBold(True)
    painter.setFont(font)
    painter.setPen(QtGui.QColor('#102748'))
    painter.drawText(120, 68, 'InkStruct 墨构')
    font.setBold(False)
    font.setPointSize(11)
    painter.setFont(font)
    painter.drawText(120, 96, message)
    painter.end()
    return card


def startup_splash(icon):
    return QtWidgets.QSplashScreen(startup_card(icon, '正在启动…'))


def show_startup_window(window, splash, icon):
    editor = window.editor
    if editor.mode != "markdown" or window.tabs.tabText(window.tabs.currentIndex()) != "排版":
        window.show()
        splash.close()
        return

    deadline = QtCore.QTimer(window)
    deadline.setSingleShot(True)
    deadline.setTimerType(QtCore.Qt.TimerType.PreciseTimer)

    def dismiss():
        deadline.stop()
        editor.canvas.first_page_painted.disconnect(page_painted)
        splash.close()

    def page_painted(snapshot):
        if snapshot.revision == editor.revision and (
            snapshot is editor.snapshot or editor.partial_kind == "startup-page"
        ):
            # Close after the paint handler returns to Qt.
            deadline.start(0)

    editor.canvas.first_page_painted.connect(page_painted)
    deadline.timeout.connect(dismiss)
    splash.setPixmap(startup_card(icon, '正在准备首页…'))
    editor.begin_startup_preview()
    deadline.start(500)
    window.show()


class InkStructWindow(QtWidgets.QMainWindow):
    def __init__(self, *, workspace=None, database=None):
        app = QtWidgets.QApplication.instance()
        install_zh_cn(app)
        settings = GlobalDefaultsStore.make_settings()
        use_platform_theme(app, windows11_accents=True, mode=theme_preference(settings))
        super().__init__()
        from .collector import main as collector
        from .desktop import main as generator
        from .editor.mixed import MixedWindow
        from .fonts.ui import FontLibrary
        from .sample_library_ui import SampleLibraryPage

        self.workspace = Path(workspace) if workspace else workspace_path()
        self.workspace.mkdir(parents=True, exist_ok=True)
        preview = " · Layout Preview" if os.environ.get("INKSTRUCT_LAYOUT_PREVIEW") == "1" else ""
        self.setWindowTitle(f"InkStruct 墨构 · {APP_VERSION}" + preview)
        self.resize(1360, 900)
        self.tabs = QtWidgets.QTabWidget()
        self.tabs.setObjectName("inkstruct_modules")
        database = Path(database) if database else database_path()
        self.collector = collector(
            ["InkStruct"], create_only=True, workspace=self.workspace, database=database
        )
        self.generator = generator(
            ["InkStruct"], create_only=True, workspace=self.workspace, database=database
        )
        self.generator.centralWidget().writer.setText("")
        self.collector.writer_selected.connect(self.generator.centralWidget().capture_writer_chosen)
        self.editor = MixedWindow()
        if hasattr(self.editor, "machine_panel"):
            self.editor.machine_panel.set_workspace(self.workspace)
        self.generator.centralWidget().current_document_provider = lambda: (
            self.editor.editor.toPlainText(), self.editor.flow,
            {'kind': 'current-document', 'document_id': self.editor.source_session.document_id,
             'revision': self.editor.source_session.revision})
        self.generator.centralWidget().capture_root_provider = lambda: self.collector.output_root
        self.generator.centralWidget().writer.reload("")
        self.generator.centralWidget().refresh_sample_source()
        self.library = FontLibrary(self.workspace / "fonts")
        self.library.capture_root_provider = lambda: self.collector.output_root
        self.editor.settings_host = self
        from .editor.template_library import TemplateLibrary
        self.template_library = TemplateLibrary(self.editor)
        from .editor.plugin_library import PluginLibrary
        self.plugin_library = PluginLibrary(self.workspace, getattr(self.editor, "machine_panel", None))
        self.sample_library = SampleLibraryPage(self.collector.single_widget._capture_catalog)
        self.sample_library.replacement_requested.connect(self.rerecord_library_sample)
        from .drawing.page import DrawingPage
        self.drawing = DrawingPage(self)
        panel = self.drawing.panel

        def refresh_drawing_plugins():
            self.drawing.reload_plugin_commands(panel.mounted_plugins if panel else self.plugin_library.catalog.active())

        if panel:
            panel.machine_state.connect(refresh_drawing_plugins)
        else:
            self.plugin_library.plugins_changed.connect(refresh_drawing_plugins)
        refresh_drawing_plugins()
        from .editor.plugin_workbench import PluginWorkbench
        self.plugin_workbench = PluginWorkbench(self)
        self.sample_library_writer = None
        self.collector.open_sample_library = self.open_sample_library
        for title, widget in [
            ("采集", self.collector),
            ("生成", self.generator),
            ("字体库", self.library),
            ("排版", self.editor),
            ("模板库", self.template_library),
            ("样本库", self.sample_library),
            ("绘图", self.drawing),
            ("插件库", self.plugin_library),
        ]:
            if isinstance(widget, QtWidgets.QMainWindow):
                widget.setWindowFlags(QtCore.Qt.WindowType.Widget)
                widget.menuBar().setNativeMenuBar(False)
            if widget in (self.editor, self.template_library, self.sample_library, self.drawing, self.plugin_library):
                self.tabs.addTab(widget, title)
            else:
                # Large native control/font hints must not enlarge every tab or the window.
                scroll = QtWidgets.QScrollArea()
                scroll.setObjectName('module_scroll_' + title)
                scroll.setWidgetResizable(True)
                scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
                scroll.setWidget(widget)
                self.tabs.addTab(scroll, title)
            if isinstance(widget, QtWidgets.QMainWindow) and widget.windowHandle() is not None:
                # A formerly standalone window can retain its native QWindow after
                # reparenting on macOS. Its stale screen origin corrupts descendant
                # mapToGlobal()/mouse hit tests. Retire the native resources only;
                # the QWidget and its children remain owned by the module page.
                widget.destroy()
        self.tabs.setCurrentIndex(3)
        self.tabs.currentChanged.connect(self.sample_library_activated)
        from .settings_dialog import gear_button
        self.settings_button = gear_button(self, self.open_settings)
        # The integrated application owns the only settings entry point.
        self.editor.settings_button.hide()
        self.editor.settings_shortcut.setEnabled(False)
        self.editor.settings_host = self
        for action in self.collector.menuBar().actions():
            if action.text() == '设置':
                self.collector.menuBar().removeAction(action)
        self.library.use_requested.connect(self.choose_font_for_document)
        self.template_library.applied_to_document.connect(self.show_document)
        self.generator.centralWidget().publish_requested.connect(self.use_generated)
        self.generator.centralWidget().history_publish_requested.connect(self.publish_generated_batch)
        status = self.statusBar()
        status.setToolTip(str(self.workspace))
        status.addPermanentWidget(QtWidgets.QLabel(f"InkStruct  {APP_VERSION}   "))
        self.tabs.currentChanged.connect(
            lambda index: status.showMessage(f"{self.tabs.tabText(index)}    ·    Ctrl+, 设置    ·    F1 关于")
        )
        status.showMessage("排版    ·    Ctrl+, 设置    ·    F1 关于")
        about = QtGui.QAction("关于 InkStruct", self)
        about.triggered.connect(lambda: self.open_settings(category="about"))
        self.menuBar().addAction(about)
        from .app_shell import install_shell, style_module_pages
        style_module_pages(self)
        install_shell(self, about)
        self.tabs.currentChanged.connect(self.drawing.sync_workspace)
        available = self.screen().availableGeometry()
        self.resize(min(1360, available.width() - 32), min(900, available.height() - 64))
        self.move(available.center() - self.rect().center())

    def open_file(self, path):
        path = Path(path)
        suffix = path.suffix.lower()
        if suffix == ".inkdraw":
            if self.tabs.currentWidget() is not self.drawing and self.drawing.panel and self.drawing.panel.close_blocker():
                return False
            started = self.drawing.request_open_path(path)
            if started:
                self.tabs.setCurrentWidget(self.drawing)
            return started
        if suffix in {".inkdoc", ".inkreview", ".inktable"}:
            self.show_document()
            return self.editor.request_open_project(path)
        QtWidgets.QMessageBox.warning(self, "无法打开文件", f"无法打开此格式：{path.name}")
        return False

    def open_settings(self, *, category=None):
        from .settings_dialog import open_settings
        if category is None and self.tabs.currentIndex() == 0:
            category = 'capture'
        scope = "document" if category is None and self.tabs.currentWidget() is self.editor else "app"
        return open_settings(self.editor, self.collector, self, category=category, scope=scope)

    def sample_library_activated(self, index):
        if self.tabs.widget(index) is self.sample_library:
            writer, self.sample_library_writer = self.sample_library_writer, None
            self.sample_library.open_catalog(self.collector.single_widget._capture_catalog, writer)

    def rerecord_library_sample(self, row, item_id):
        target = self.collector.single_widget if row.kind == "han" else self.collector.symbol_widget
        catalog = self.sample_library.library.catalog
        try:
            if catalog.root != target._capture_catalog.root:
                raise ValueError("请先切换到此样本所属的采集目录")
            entry = next((e for e in catalog.tasks() if e["kind"] == row.kind and e["task"]
                          and e["task"].task_id == row.task and e["task"].writer_id == row.writer), None)
            if not entry:
                raise ValueError("此样本的原任务不在库中，可删除后另行采集")
            if entry["state"] in ("cancelled", "archived"):
                raise ValueError("请先在采集任务管理中恢复原任务")
            if not target._can_switch():
                return
            target.open_managed_task(entry, check_switch=False)
            target.start_replacement({item_id})
            self.tabs.setCurrentIndex(0)
            self.collector.tabs.setCurrentWidget(target)
        except (OSError, ValueError) as error:
            QtWidgets.QMessageBox.warning(self, "重录样本", str(error))

    def open_sample_library(self, writer):
        self.sample_library_writer = writer
        if self.tabs.currentWidget() is self.sample_library:
            self.sample_library_activated(self.tabs.currentIndex())
        else:
            self.tabs.setCurrentWidget(self.sample_library)

    def use_font(self, path):
        try:
            self.editor.use_font(path)
            self.tabs.setCurrentIndex(3)
        except (ValueError, OSError) as e:
            QtWidgets.QMessageBox.warning(self, "字体未载入", str(e))

    def choose_font_for_document(self, path):
        from .resources_ui import use_document_font
        use_document_font(self.editor, path, self, applied=self.show_document)

    def show_document(self):
        self.tabs.setCurrentWidget(self.editor)

    def use_generated(self):
        workflow = self.generator.centralWidget()
        path = getattr(workflow, "last_generated_run", None)
        if path:
            self.publish_generated_batch(path, workflow.last_generated_writer or workflow.writer.text())
        else:
            QtWidgets.QMessageBox.information(
                self, "生成结果", "请先生成，或在字体库中选择已有 v6.1/旧生成结果目录。"
            )

    def publish_generated_batch(self, path, writer):
        if self.library.job or self.library.review_job:
            QtWidgets.QMessageBox.information(self, "字体操作进行中", "请等待当前字体操作完成。")
            return
        self.tabs.setCurrentIndex(2)
        self.library.prepare_publication(path, writer)

    def closeEvent(self, event):
        workflow = self.generator.centralWidget()
        if self.sample_library.job:
            QtWidgets.QMessageBox.information(self, "样本库操作进行中", "请等待样本库操作完成后再退出。")
            event.ignore()
            return
        if self.library.job or self.library.review_job or getattr(workflow, "busy", False):
            QtWidgets.QMessageBox.information(
                self, "操作进行中", "请等待字体操作完成，或在生成页取消任务后再退出。"
            )
            event.ignore()
            return
        for capture in (self.collector.single_widget, self.collector.symbol_widget):
            if not capture._can_switch():
                event.ignore()
                return
        if self.drawing.tasks.worker:
            QtWidgets.QMessageBox.information(self, "绘图任务", "请先等待或取消当前模型操作。")
            event.ignore()
            return
        if not self.drawing.may_close():
            event.ignore()
            return
        if not self.editor.close():
            machine = getattr(self.editor, "machine_panel", None)
            if machine is not None and machine.close_blocker():
                self.tabs.setCurrentWidget(self.drawing if self.drawing.owns_panel else self.editor)
            event.ignore()
            return
        self.drawing.project_open.cancel()
        event.accept()


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--font", type=Path)
    parser.add_argument("file", nargs="?", type=Path)
    args = parser.parse_args(argv)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(["InkStruct"])
    install_zh_cn(app)
    app.setApplicationName("InkStruct")
    app.setOrganizationName("InkStruct")
    app.setApplicationVersion(APP_VERSION)
    app.setStyle("Fusion")
    icon = QtGui.QIcon(str(Path(__file__).parent / 'editor/resources/inkstruct.svg'))
    app.setWindowIcon(icon)
    splash = startup_splash(icon)
    splash.show()
    app.processEvents()
    window = InkStructWindow(workspace=args.workspace)
    if args.font:
        window.use_font(args.font)
    if args.file is not None:
        window.show()
        splash.close()
        QtCore.QTimer.singleShot(0, window, lambda: window.open_file(args.file))
    else:
        show_startup_window(window, splash, icon)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
