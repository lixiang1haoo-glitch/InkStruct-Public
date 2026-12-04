"""Local resource overview and category details in application preferences."""
from dataclasses import dataclass
from pathlib import Path
from threading import Event
import shutil

from PySide6 import QtCore as C, QtWidgets as W

from .models import FILES, TOTAL
from .resource_inventory import Scan, units
from .resource_widgets import CATEGORIES, CategoryRow, UsageBar, card, label, line


NOTES = {
    "样本": "选择样本组可前往样本库核对和导出原始笔迹。",
    "生成结果": "生成字形按批次管理，绘图线稿可回到绘图查看。",
    "字体": "已移出库的字体文件仍计入本机占用。",
    "模板": "仅统计已入库的本地副本；最近打开的外部模板按原处保存。",
}


@dataclass
class Entry:
    name: str
    detail: str
    kind: str
    path: Path
    value: object
    default: bool = False


class ResourcesPage(W.QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.store, self.tasks = host.drawing.store, host.drawing.tasks
        self.root = Path(host.workspace)
        capture = Path(host.collector.output_root)
        self.roots = {
            "模型": [self.store.root],
            "样本": [capture / "samples", capture / "symbol_collection" / "samples"],
            "生成结果": [self.root / "generation" / "outputs", self.root / "drawing-results"],
            "字体": [host.library.root],
            "模板": [host.template_library.store.root],
        }
        self.key = ""
        self.sizes, self.dir_sizes, self.batches = {}, {}, []
        self.scan_stop = None
        self.sample_counts = {}
        self.last_busy = False
        outer = W.QHBoxLayout(self)
        outer.setContentsMargins(12, 10, 12, 10)
        content = W.QWidget()
        content.setMaximumWidth(980)
        outer.addWidget(content, 1, C.Qt.AlignTop)
        content.setSizePolicy(W.QSizePolicy.Expanding, W.QSizePolicy.Preferred)
        # A bounded reading width keeps controls close to the associated values.
        outer.setAlignment(content, C.Qt.AlignTop)
        layout = W.QVBoxLayout(content)
        layout.setSpacing(10)
        self.setStyleSheet("""
            QFrame#resourceCard, QTreeWidget#inventory { background:palette(alternate-base);
                border:1px solid palette(mid); border-radius:6px; }
            QPushButton#resourceRow {background:transparent; border:none;
                border-bottom:1px solid palette(mid); border-radius:0; padding:0px; min-height:55px;}
            QPushButton#resourceRow:hover,QPushButton#resourceRow:focus {background:palette(alternate-base)}
            QLabel#resourceIcon {border:1px solid palette(mid); border-radius:5px; background:palette(alternate-base)}
            QPushButton#resourceCrumb {color:palette(link); background:transparent; border:none; padding:2px 0;}
        """)
        self.crumb = W.QWidget()
        row = W.QHBoxLayout(self.crumb)
        row.setContentsMargins(0, 0, 0, 0)
        self.back = W.QPushButton("资源")
        self.back.setObjectName("resourceCrumb")
        self.back.setAccessibleName("返回资源总览")
        self.back.clicked.connect(self.overview)
        row.addWidget(self.back)
        self.trail = label()
        row.addWidget(self.trail)
        row.addStretch()
        layout.addWidget(self.crumb)
        title_row = line(layout)
        self.heading = label("资源", bold=True, size=18)
        title_row.addWidget(self.heading, 1)
        self.occupied = label()
        title_row.addWidget(self.occupied)
        self.stack = W.QStackedWidget()
        self.stack.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
        layout.addWidget(self.stack)
        self.home = W.QWidget()
        self.stack.addWidget(self.home)
        overview = W.QVBoxLayout(self.home)
        overview.setContentsMargins(0, 0, 0, 0)
        overview.setSpacing(0)
        box = card()
        overview.addWidget(box)
        summary = W.QVBoxLayout(box)
        summary.setContentsMargins(16, 14, 16, 14)
        row = line(summary)
        row.addWidget(label("本机资源占用", bold=True), 1)
        self.summary = label("统计中…", bold=True, size=17)
        row.addWidget(self.summary)
        self.meter = UsageBar()
        summary.addWidget(self.meter)
        self.scope = label()
        self.scope.setWordWrap(True)
        summary.addWidget(self.scope)
        overview.addSpacing(18)
        overview.addWidget(label("按类别管理", bold=True))
        self.tiles = {}
        for key in CATEGORIES:
            tile = CategoryRow(key)
            tile.clicked.connect(lambda checked=False, k=key: self.go(k))
            overview.addWidget(tile)
            self.tiles[key] = tile
        overview.addStretch()
        self.model = self.model_page()
        self.stack.addWidget(self.model)
        self.library = self.library_page()
        self.stack.addWidget(self.library)
        self.tasks.changed.connect(self.refresh)
        self.scan()
        self.overview()
        self.refresh()

    def model_page(self):
        panel = W.QWidget()
        body = W.QVBoxLayout(panel)
        body.setContentsMargins(0, 0, 0, 0)
        box = card()
        body.addWidget(box)
        form = W.QVBoxLayout(box)
        form.setContentsMargins(16, 14, 16, 14)
        row = line(form)
        row.addWidget(label("FLUX.2 klein 4B", bold=True), 1)
        self.state = label()
        row.addWidget(self.state)
        description = label("将彩色图片转换为线稿，供绘图使用。直接绘制单线 SVG 可跳过此模型。")
        description.setWordWrap(True)
        form.addWidget(description)
        self.progress = W.QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(8)
        form.addWidget(self.progress)
        self.bytes = label()
        form.addWidget(self.bytes)
        self.message = label()
        self.message.setWordWrap(True)
        form.addWidget(self.message)
        actions = line(form)
        self.controls = {}
        def button(row, title, callback):
            button = W.QPushButton(title)
            button.clicked.connect(callback)
            row.addWidget(button)
            self.controls[title] = button
            return button
        button(actions, "下载模型", self.download).setProperty("inkRole","primary")
        button(actions, "暂停", self.tasks.stop)
        button(actions, "移除模型…", self.remove)
        button(actions, "从本机导入…", self.local)
        actions.addStretch()
        body.addSpacing(12)
        body.addWidget(label("模型存放位置", bold=True))
        location = line(body)
        self.location = label()
        self.location.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
        self.location.setWordWrap(True)
        self.location.setTextInteractionFlags(C.Qt.TextSelectableByMouse)
        location.addWidget(self.location, 1)
        button(location, "更改存储位置…", self.move)
        body.addSpacing(8)
        self.disclosure = W.QToolButton()
        self.disclosure.setText("查看模型文件")
        self.disclosure.setToolButtonStyle(C.Qt.ToolButtonTextBesideIcon)
        self.disclosure.setCheckable(True)
        self.disclosure.setArrowType(C.Qt.RightArrow)
        body.addWidget(self.disclosure, 0, C.Qt.AlignLeft)
        self.files = card()
        details = W.QVBoxLayout(self.files)
        for spec in FILES:
            row = line(details)
            row.addWidget(label(spec.name), 1)
            row.addWidget(label(units(spec.size)))
        verify = line(details)
        button(verify, "校验文件", self.verify)
        self.import_ready = button(verify, "重新从本机导入…", self.local)
        verify.addStretch()
        body.addWidget(self.files)
        self.files.hide()
        self.disclosure.toggled.connect(self.files.setVisible)
        self.disclosure.toggled.connect(lambda expanded: self.disclosure.setArrowType(C.Qt.DownArrow if expanded else C.Qt.RightArrow))
        body.addStretch()
        return panel

    def library_page(self):
        panel = W.QWidget()
        body = W.QVBoxLayout(panel)
        body.setContentsMargins(0, 0, 0, 0)
        self.path_label = label()
        self.path_label.setTextInteractionFlags(C.Qt.TextSelectableByMouse)
        self.path_label.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
        self.path_label.setWordWrap(True)
        body.addWidget(self.path_label)
        filters = line(body)
        self.filter = W.QLineEdit()
        self.filter.setClearButtonEnabled(True)
        self.filter.setPlaceholderText("搜索名称或书写者")
        self.kind_filter = W.QComboBox()
        filters.addWidget(self.filter, 1)
        filters.addWidget(self.kind_filter)
        self.listing = W.QTreeWidget()
        self.listing.setObjectName("inventory")
        self.listing.setRootIsDecorated(False)
        self.listing.setHeaderHidden(True)
        self.listing.setColumnCount(3)
        header = self.listing.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, W.QHeaderView.Stretch)
        for col in (1, 2):
            header.setSectionResizeMode(col, W.QHeaderView.ResizeToContents)
        body.addWidget(self.listing)
        self.empty = label()
        self.empty.setAlignment(C.Qt.AlignCenter)
        body.addWidget(self.empty)
        self.note = label()
        self.note.setWordWrap(True)
        body.addWidget(self.note)
        body.addStretch()
        self.filter.textChanged.connect(self.filter_rows)
        self.kind_filter.currentTextChanged.connect(self.filter_rows)
        self.listing.itemActivated.connect(lambda item, col: self.manage(item.data(0, C.Qt.UserRole)))
        return panel

    def overview(self):
        self.key = ""
        self.crumb.hide()
        self.occupied.hide()
        self.heading.setText("资源")
        self.stack.setCurrentWidget(self.home)

    def go(self, key):
        self.key = key
        self.trail.setText(" /  " + key)
        self.heading.setText(key)
        self.crumb.show()
        self.occupied.show()
        self.update_sizes()
        self.stack.setCurrentWidget(self.model if key == "模型" else self.library)
        if key != "模型":
            self.path_label.setText(str(self.root if key == "生成结果" else
                Path(self.host.collector.output_root) if key == "样本" else self.roots[key][0]))
            self.note.setText(NOTES[key])
            self.filter.clear()
            self.show_entries()

    def scan(self):
        if self.scan_stop:
            self.scan_stop.set()
        stopped = self.scan_stop = Event()
        # Do not hold the page alive while walking a removed disk or a large collection.
        self.destroyed.connect(stopped.set)
        self.roots["模型"] = [self.store.root]
        self.sizes.clear()
        self.dir_sizes.clear()
        task = Scan(dict(self.roots), stopped)
        task.signals.category.connect(self.sized, C.Qt.QueuedConnection)
        self.scan_sender = task.signals
        C.QThreadPool.globalInstance().start(task)
        self.update_sizes()

    @C.Slot(str, object, object, object, object)
    def sized(self, key, amount, dirs, batches, counts):
        if self.sender() != self.scan_sender:
            return
        self.sizes[key] = amount
        self.dir_sizes[key] = dirs
        if key == "生成结果":
            self.batches = batches
        elif key == "样本":
            self.sample_counts = counts
        self.update_sizes()
        if key == self.key and key != "模型":
            self.show_entries()

    def update_sizes(self):
        self.meter.values = self.sizes
        self.meter.update()
        complete = len(self.sizes) == len(CATEGORIES)
        partial = None in self.sizes.values()
        total = units(sum(n or 0 for n in self.sizes.values()))
        self.summary.setText(("已统计 " if partial else "") + total if complete else "统计中…")
        self.scope.setText("统计 InkStruct 管理的本地文件，包含已下载的部分和已移出库的副本。" +
                           (" 部分目录暂不可读。" if partial else ""))
        for key, tile in self.tiles.items():
            tile.amount.setText(units(self.sizes[key]) if key in self.sizes else "统计中")
        if self.key:
            self.occupied.setText("本机占用  " + (units(self.sizes[self.key]) if self.key in self.sizes else "统计中"))

    def refresh(self):
        busy = bool(self.tasks.worker)
        ready, amount = self.store.ready, self.store.received()
        kind, message = self.tasks.kind, self.tasks.message
        stopped = not busy and message == "已暂停或取消"
        failed = not busy and bool(message) and message not in (kind+"完成", "已暂停或取消")
        transfer = busy and kind in ("获取模型", "校验模型", "迁移模型")
        status = "可用" if ready else "未下载"
        if amount and not ready:
            status = "已暂停"
        if busy and kind != "检测显卡":
            status = {"获取模型":"正在获取", "提线":"提线中", "校验模型":"正在校验",
                      "迁移模型":"正在迁移", "移除模型":"正在移除"}.get(kind, kind)
        elif failed and kind in ("获取模型", "校验模型","迁移模型"):
            status = "操作中断"
        self.state.setText(status)
        self.tiles["模型"].description.setText("本地图片提线 · "+status)
        self.location.setText(str(self.store.root))
        show_progress = transfer or (amount > 0 and not ready)
        self.progress.setVisible(show_progress)
        self.bytes.setVisible(show_progress)
        self.progress.setValue(int(1000 * amount / TOTAL))
        self.bytes.setText(units(amount) + " / " + units(TOTAL))
        self.message.setText("已保留下载进度。" if stopped and amount and not ready else message)
        self.message.setVisible(bool(self.message.text()) and kind != "检测显卡")
        for title, button in self.controls.items():
            button.setEnabled(not busy)
        get = self.controls["下载模型"]
        get.setText("重试下载" if failed and kind=="获取模型" else "继续下载" if amount else "下载模型 · "+units(TOTAL))
        get.setVisible(not ready and not busy)
        get.setEnabled(not ready and not busy)
        self.controls["从本机导入…"].setVisible(not ready and not busy)
        self.import_ready.setVisible(ready)
        self.controls["暂停"].setVisible(transfer)
        self.controls["暂停"].setEnabled(transfer)
        self.controls["移除模型…"].setText("移除模型…" if ready else "丢弃已下载部分…")
        self.controls["移除模型…"].setVisible(ready or (amount > 0 and not busy))
        self.controls["校验文件"].setEnabled(ready and not busy)
        if self.last_busy and not busy and kind != "检测显卡":
            self.scan()
        self.last_busy = busy

    def download(self):
        parent = self.store.root
        while not parent.exists() and parent != parent.parent:
            parent = parent.parent
        try:
            free = units(shutil.disk_usage(parent).free)
        except OSError:
            free = "暂不可读"
        if W.QMessageBox.question(self, "下载本地提线模型",
                f"待获取 {units(TOTAL-self.store.received())}，磁盘可用 {free}。\n保存到 {self.store.root}") == W.QMessageBox.Yes:
            self.tasks.start("获取模型", self.store.install)

    def local(self):
        path = W.QFileDialog.getExistingDirectory(self, "选择包含模型文件及 runtime.zip 的目录")
        if path:
            self.tasks.start("获取模型", lambda p, s: self.store.install(p, s, path))

    def move(self):
        path = W.QFileDialog.getExistingDirectory(self, "选择模型存储位置")
        if path:
            self.tasks.start("迁移模型", lambda p, s: self.store.migrate(path, p, s))

    def verify(self):
        self.tasks.start("校验模型", self.store.install)

    def remove(self):
        if W.QMessageBox.question(self, "移除本地提线模型",
                "移除模型及未完成的下载？已生成的线稿仍可编辑和绘制。") == W.QMessageBox.Yes:
            self.tasks.start("移除模型", lambda p, s: self.store.remove())


    def entries(self):
        key = self.key
        if key == "字体":
            lib = self.host.library
            catalog = lib.management.read()
            newest, rows = {}, []
            for path in sorted(lib.root.glob("*.inkfont")):
                data = catalog.get(path.name, {})
                manifest = (lib.metadata_for(path) or {}).get("manifest", {})
                identity = manifest.get("font_id")
                archived = data.get("archived")
                if identity and not archived:
                    stamp = path.stat().st_mtime_ns
                    if identity not in newest or stamp > newest[identity][0]:
                        newest[identity] = stamp, path
                rows.append((path, data, manifest))
            from ..fonts.management_ui import DEFAULT_FONT_ROLE
            defaults = {Path(lib.list.item(i).data(C.Qt.UserRole)) for i in range(lib.list.count())
                        if lib.list.item(i).data(DEFAULT_FONT_ROLE)}
            for path, data, manifest in rows:
                kind = "已移出" if data.get("archived") else "在库"
                identity = manifest.get("font_id")
                if kind == "在库" and identity and newest[identity][1] != path:
                    kind = "历史版本"
                detail = " · ".join(filter(None, (manifest.get("writer_alias"),
                    "内容版本 " + str(manifest["font_version"]) if manifest.get("font_version") else "",
                    "新建文档默认" if path in defaults else kind)))
                yield Entry(data.get("alias") or manifest.get("name") or path.stem,
                            detail, kind, path, path, path in defaults)
        elif key == "模板":
            store = self.host.template_library.store
            for row in store.entries():
                rev = row.get("revision") or {}
                kind = "已移出" if row["archived"] else "在库"
                detail = f"修订 {rev['number']} · {kind}" if rev else kind
                yield Entry(row["name"], detail, kind, store.path(row["id"]), row)
        elif key == "生成结果":
            for batch in self.batches:
                title = batch["writer"] + " · " + batch["date"].strftime("%Y-%m-%d %H:%M")
                yield Entry(title, f"生成字形 · {len(batch['characters'])} 字", "生成字形",
                            batch["path"], batch["path"])
            for path in sorted(self.roots[key][1].glob("*/line.svg")):
                yield Entry("绘图线稿 · " + path.parent.name[:8], path.name,
                            "绘图线稿", path.parent, path)
        else:
            for folder, kind in zip(self.roots[key], ("汉字","符号")):
                for path in sorted(folder.glob("*")):
                    if path.is_dir() and not path.is_symlink() and not path.is_junction():
                        detail = "采集与导入的笔迹"
                        if key in self.sizes and self.dir_sizes.get(key, {}).get(path) is not None:
                            detail = f"{self.sample_counts.get(path, 0):,} 份 · " + detail
                        yield Entry(path.name + " · " + kind + "样本", detail,
                                    kind, path, path.name)

    def size_text(self, entry):
        if entry.path in self.dir_sizes.get(self.key, {}):
            return units(self.dir_sizes[self.key][entry.path])
        try:
            if entry.path.is_file():
                return units(entry.path.stat().st_size)
        except OSError:
            return "暂不可读"
        return "统计中" if self.key not in self.sizes else "暂不可读"

    def show_entries(self):
        self.listing.clear()
        try:
            rows = list(self.entries())
        except (OSError, ValueError) as error:
            self.listing.hide()
            self.empty.setText("无法读取资源列表：" + str(error))
            self.empty.show()
            return
        selection = self.kind_filter.currentText()
        with C.QSignalBlocker(self.kind_filter):
            self.kind_filter.clear()
            self.kind_filter.addItems(["全部", *sorted({r.kind for r in rows})])
            self.kind_filter.setCurrentIndex(max(0, self.kind_filter.findText(selection)))
        for entry in rows:
            item = W.QTreeWidgetItem([entry.name + "\n" + entry.detail, self.size_text(entry), ""])
            item.setData(0, C.Qt.UserRole, entry)
            item.setSizeHint(0, C.QSize(0, 51))
            item.setTextAlignment(1, C.Qt.AlignRight | C.Qt.AlignVCenter)
            self.listing.addTopLevelItem(item)
            button = W.QPushButton("管理…")
            button.setAccessibleName("管理 " + entry.name)
            button.clicked.connect(lambda checked=False, e=entry: self.manage(e))
            cell = W.QWidget()
            layout = W.QHBoxLayout(cell)
            layout.setContentsMargins(8, 0, 8, 0)
            layout.addWidget(button)
            self.listing.setItemWidget(item, 2, cell)
        self.filter_rows()

    def filter_rows(self, *_):
        visible = 0
        for i in range(self.listing.topLevelItemCount()):
            item = self.listing.topLevelItem(i)
            entry = item.data(0, C.Qt.UserRole)
            show = (self.filter.text().strip().casefold() in item.text(0).casefold()
                    and self.kind_filter.currentText() in ("全部", entry.kind))
            item.setHidden(not show)
            visible += int(show)
        self.listing.setFixedHeight(4 + 51 * max(1, min(visible, 7)))
        self.empty.setVisible(not visible)
        self.listing.setVisible(bool(visible))
        self.empty.setText("没有匹配的资源" if self.listing.topLevelItemCount() else
                           "正在读取资源…" if self.key not in self.sizes else "此处还没有" + self.key)

    def manage(self, entry):
        key = self.key
        dest = {"样本":"样本库", "生成结果":"绘图" if entry.kind=="绘图线稿" else "生成历史",
                "字体":"字体库", "模板":"模板库"}[key]
        dialog = W.QDialog(self)
        dialog.setWindowTitle(entry.name)
        body = W.QVBoxLayout(dialog)
        body.addWidget(label(entry.name, bold=True, size=14))
        form = W.QFormLayout()
        body.addLayout(form)
        for name, value in (("资源类别",key), ("本机占用",self.size_text(entry)),
                            ("存放位置",str(entry.path)), ("状态 / 类型",entry.kind)):
            text = label(value)
            text.setTextInteractionFlags(C.Qt.TextSelectableByMouse)
            text.setWordWrap(True)
            form.addRow(name, text)
        note = label(NOTES[key])
        note.setWordWrap(True)
        body.addWidget(note)
        bar = W.QDialogButtonBox()
        body.addWidget(bar)
        back = bar.addButton("返回", W.QDialogButtonBox.RejectRole)
        back.clicked.connect(dialog.reject)
        if key in ("字体","模板") and not entry.default:
            archive = bar.addButton("恢复到库" if entry.kind=="已移出" else "移出库…", W.QDialogButtonBox.ActionRole)
            archive.clicked.connect(lambda: dialog.done(2))
        jump = bar.addButton("前往"+dest, W.QDialogButtonBox.AcceptRole)
        jump.clicked.connect(dialog.accept)
        dialog.resize(430, dialog.sizeHint().height())
        result = dialog.exec()
        dialog.deleteLater()
        if result == 2:
            self.archive(entry.value)
        elif result == W.QDialog.Accepted:
            self.open_selected(entry.value)

    def archive(self, data):
        key = self.key
        try:
            if key == "字体":
                lib = self.host.library
                if lib.job or lib.review_job:
                    raise ValueError("请等待字体操作完成")
                old = lib.management.read().get(data.name, {}).get("archived", False)
            else:
                old = data["archived"]
            if (
                not old
                and W.QMessageBox.question(
                    self, "移出" + key + "库", "移出所选资源？文件保留，可在已移出列表中恢复。"
                )
                != W.QMessageBox.Yes
            ):
                return
            if key == "字体":
                lib.management.update(data.name, archived=not old)
                lib.refresh()
            else:
                self.host.template_library.store.update(data["id"], archived=not old)
                self.host.template_library.refresh()
            self.show_entries()
        except (OSError, ValueError) as error:
            W.QMessageBox.warning(self, "资源管理", str(error))

    def open_selected(self, value):
        key = self.key
        host = self.host
        dialog = self.window()
        if isinstance(dialog, W.QDialog):
            dialog.reject()
            if dialog.isVisible():
                return
        if key == "样本":
            host.open_sample_library(value)
        elif key == "字体":
            host.tabs.setCurrentIndex(2)
            host.library.search.clear()
            host.library.writer_filter.setCurrentIndex(0)
            host.library.show_history.setChecked(True)
            host.library.show_archived.setChecked(
                bool(host.library.catalog.get(value.name, {}).get("archived"))
            )
            host.library.refresh(selected_path=value)
        elif key == "模板":
            host.tabs.setCurrentIndex(4)
            host.template_library.history.setChecked(True)
            host.template_library.archived.setChecked(bool(value["archived"]))
            host.template_library.select_entry(value)
        elif Path(value).suffix == ".svg":
            host.tabs.setCurrentWidget(host.drawing)
            host.drawing.import_paths([value])
        else:
            host.tabs.setCurrentIndex(1)
            generator = host.generator.centralWidget()
            generator.open_generation_history()
            generator.history_dialog.focus_batch(Path(value))
