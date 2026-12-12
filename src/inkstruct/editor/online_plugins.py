"""Browse verified GitHub releases from the existing plugin library."""

from http.client import HTTPException
from urllib.error import HTTPError
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from ..app_shell import line_icon
from .plugin_catalog import PLUGIN_ERRORS, version_tuple
from .plugin_contract import PERMISSION_TEXT
from .plugin_registry import CATALOG_URL, LEGACY_CATALOG_URL, MAX_CATALOG_BYTES, REPOSITORY, download_package, fetch, parse_catalog
from .review import atomic_write, file_hash


def make_icon(data, palette):
    if data:
        image = QtGui.QImage.fromData(data, "PNG")
        if not image.isNull():
            return QtGui.QIcon(QtGui.QPixmap.fromImage(image))
    return line_icon("plugins", palette.color(QtGui.QPalette.ColorRole.WindowText).name())


def plain_label(text="", *, role=None):
    label = QtWidgets.QLabel(text)
    label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    if role:
        label.setProperty("inkRole", role)
    return label


class PluginResult(QtCore.QObject):
    finished = QtCore.Signal(object, str)


class PluginRequest(QtCore.QRunnable):
    def __init__(self, operation):
        super().__init__()
        self.result = PluginResult()
        self.operation = operation

    def run(self):
        try:
            value = self.operation()
        except (TypeError, KeyError, UnicodeError):
            self.result.finished.emit(None, "线上目录数据格式无效。")
        except (*PLUGIN_ERRORS, HTTPException) as error:
            self.result.finished.emit(None, str(error))
        else:
            self.result.finished.emit(value, "")


class OnlinePlugins(QtWidgets.QWidget):
    def __init__(self, workspace, installed, install, *, supported, transfer=fetch):
        super().__init__()
        self.setObjectName("online_plugins")
        self.cache = Path(workspace) / "plugin-online" / "catalog.json"
        self.installed, self.install, self.supported, self.transfer = installed, install, supported, transfer
        self.entries = {}
        self.started = False
        self.task = None

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(4, 8, 4, 4)
        toolbar = QtWidgets.QHBoxLayout()
        self.search = QtWidgets.QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText("搜索线上插件、作者或用途")
        self.search.setAccessibleName("搜索线上插件")
        self.search.textChanged.connect(self.update_rows)
        toolbar.addWidget(self.search, 1)
        self.refresh_button = QtWidgets.QPushButton("刷新目录")
        self.refresh_button.clicked.connect(self.refresh_catalog)
        toolbar.addWidget(self.refresh_button)
        repository = QtWidgets.QPushButton("打开 GitHub 仓库")
        repository.clicked.connect(lambda: QtGui.QDesktopServices.openUrl(QtCore.QUrl(REPOSITORY)))
        toolbar.addWidget(repository)
        root.addLayout(toolbar)
        self.notice = plain_label()
        root.addWidget(self.notice)

        split = QtWidgets.QSplitter()
        split.setChildrenCollapsible(False)
        self.rows = QtWidgets.QListWidget()
        self.rows.setObjectName("online_plugin_list")
        self.rows.setAccessibleName("线上插件列表")
        self.rows.setMinimumWidth(150)
        self.rows.setWordWrap(True)
        self.rows.setIconSize(QtCore.QSize(26, 26))
        self.rows.currentItemChanged.connect(self.show_selection)
        split.addWidget(self.rows)
        scroll = QtWidgets.QScrollArea()
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        detail = QtWidgets.QWidget()
        body = QtWidgets.QVBoxLayout(detail)
        body.setContentsMargins(16, 4, 8, 8)
        body.setSpacing(12)
        self.title = plain_label(role="panelTitle")
        self.description = plain_label()
        self.metadata = plain_label(role="hint")
        self.download_button = QtWidgets.QPushButton("下载并加入插件库")
        self.download_button.setObjectName("online_plugin_download")
        self.download_button.setProperty("inkRole", "primary")
        self.download_button.clicked.connect(self.download_selected)
        body.addWidget(self.title)
        body.addWidget(self.description)
        body.addWidget(self.download_button, 0, QtCore.Qt.AlignmentFlag.AlignLeft)
        body.addWidget(self.metadata)
        body.addStretch(1)
        scroll.setWidget(detail)
        split.addWidget(scroll)
        split.setSizes([275, 800])
        split.setStretchFactor(1, 1)
        root.addWidget(split, 1)
        self.show_selection()

    def showEvent(self, event):
        super().showEvent(event)
        if not self.started:
            self.started = True
            try:
                with self.cache.open("rb") as file:
                    self.entries = parse_catalog(file.read(MAX_CATALOG_BYTES + 1))
            except PLUGIN_ERRORS:
                self.entries = {}
            self.update_rows()
            self.refresh_catalog()
        else:
            self.update_rows()

    def selected(self):
        item = self.rows.currentItem()
        return self.entries.get(item.data(QtCore.Qt.ItemDataRole.UserRole)) if item else None

    def update_rows(self, *_):
        previous = self.selected()
        query = self.search.text().strip().casefold()
        with QtCore.QSignalBlocker(self.rows):
            self.rows.clear()
            for entry in self.entries.values():
                if query and query not in f"{entry.name} {entry.author} {entry.description} {entry.id}".casefold():
                    continue
                state, _ = self.availability(entry)
                row = QtWidgets.QListWidgetItem(make_icon(entry.icon, self.palette()),
                                               f"{entry.name}\n{entry.author} · {state}")
                row.setData(QtCore.Qt.ItemDataRole.UserRole, entry.id)
                self.rows.addItem(row)
                if previous and entry.id == previous.id:
                    self.rows.setCurrentItem(row)
            if self.rows.count() and self.rows.currentRow() < 0:
                self.rows.setCurrentRow(0)
        self.show_selection()

    def availability(self, entry):
        plugin = self.installed(entry.id)
        if plugin and plugin.path is None:
            return "随应用提供", False
        if not self.supported(entry.permissions):
            return "当前平台不支持", False
        if not entry.compatible:
            return "与当前版本不兼容", False
        if plugin:
            if version_tuple(entry.version) > version_tuple(plugin.contribution.version):
                return "更新至 " + entry.version + "…", True
            return "已安装", False
        return "可下载", True

    def show_selection(self, *_):
        entry = self.selected()
        self.download_button.setVisible(entry is not None)
        self.refresh_button.setEnabled(self.task is None)
        self.metadata.clear()
        self.description.clear()
        if entry is None:
            self.title.setText("没有符合条件的插件" if self.entries else "线上插件目录")
            return
        self.title.setText(entry.name)
        self.description.setText(entry.description)
        state, allowed = self.availability(entry)
        message = "下载并加入插件库" if state == "可下载" else state
        self.download_button.setText(message)
        self.download_button.setMinimumWidth(max(144, self.download_button.fontMetrics().horizontalAdvance(message) + 26))
        self.download_button.setEnabled(allowed and self.task is None)
        compatible = f"{entry.minimum} 起" + (f"，低于 {entry.maximum}" if entry.maximum else "")
        permissions = "\n".join(f"• {label}" for key, label in PERMISSION_TEXT.items() if key in entry.permissions)
        self.metadata.setText(f"开发者  {entry.author}\n版本  {entry.version}\n适用版本  {compatible}\n"
                              f"插件标识  {entry.id}\n\n权限\n{permissions}")

    def start(self, operation, complete, message):
        self.notice.setText(message)
        task = PluginRequest(operation)
        self.task = task
        # Use a bound QObject slot for completion; running jobs can finish safely after page destruction.
        self.on_completion = complete
        task.result.finished.connect(self.finish, QtCore.Qt.ConnectionType.QueuedConnection)
        self.show_selection()
        QtCore.QThreadPool.globalInstance().start(task)

    @QtCore.Slot(object, str)
    def finish(self, value, error):
        complete = self.on_completion
        self.on_completion = None
        self.task = None
        complete(value, error)
        self.show_selection()

    def refresh_catalog(self):
        if self.task:
            return
        transfer, cache = self.transfer, self.cache

        def load():
            try:
                raw = transfer(CATALOG_URL, MAX_CATALOG_BYTES)
            except HTTPError as error:
                if error.code != 404:
                    raise
                raw = transfer(LEGACY_CATALOG_URL, MAX_CATALOG_BYTES)
            entries = parse_catalog(raw)
            try:
                atomic_write(cache, raw, file_hash(cache))
            except (OSError, ValueError):
                return entries, False
            return entries, True

        self.start(load, self.catalog_received, "正在刷新线上插件目录…")

    def catalog_received(self, value, error):
        if error:
            suffix = "正在显示上次成功加载的目录。" if self.entries else "可稍后点击「刷新目录」重试。"
            self.notice.setText(f"无法连接线上插件目录。{suffix}\n{error}")
        else:
            self.entries, cached = value
            text = f"共 {len(self.entries)} 个线上插件" if self.entries else "线上目录暂时没有插件"
            self.notice.setText(text if cached else f"{text} · 本机缓存未保存")
            self.update_rows()

    def download_selected(self):
        entry = self.selected()
        if self.task or not entry or not self.availability(entry)[1]:
            return
        transfer = self.transfer
        self.start(lambda: download_package(entry, transfer), self.package_received, f"正在下载「{entry.name}」…")

    def package_received(self, content, error):
        installed = False
        if not error:
            try:
                installed = self.install(content) is not False
            except PLUGIN_ERRORS as failure:
                error = str(failure)
        self.notice.setText(f"插件下载或导入失败。\n{error}" if error else
                            "已更新插件库，可在「已安装」中查看。" if installed else "已取消更新。")
        self.update_rows()
