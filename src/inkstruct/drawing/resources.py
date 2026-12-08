"""Local resource overview and category details in application preferences."""
from dataclasses import dataclass
from pathlib import Path
from threading import Event
import shutil

from PySide6 import QtCore as C, QtWidgets as W

from ..capture_management import valid_writer
from ..resource_commands import ResourceCommandBar, bind_resource_menu
from ..sample_library import SampleGroup, SampleLibrary
from .models import FILES, TOTAL
from .resource_inventory import Scan, units
from .resource_widgets import CATEGORIES, CategoryRow, UsageBar, card, label, line


NOTES = {
    "采集任务": "删除任务只去掉采集计划和进度，已保存样本保留。",
    "样本": "重命名修改书写者显示名。删除只处理选中的汉字或符号样本组。要处理单份笔迹，请前往样本库。",
    "生成结果": "生成字形按批次管理，绘图线稿可回到绘图查看。",
    "字体": "统计字体库里的本地字体包。",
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
            "采集任务": [capture / "tasks", capture / "symbol_collection" / "tasks"],
            "样本": [capture / "samples", capture / "symbol_collection" / "samples",
                     capture / "revisions", capture / "symbol_collection" / "revisions"],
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
            QTreeWidget#inventory::item:selected {background:palette(highlight); color:palette(highlighted-text);}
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
        commands = ResourceCommandBar('模型管理操作')
        self.controls = {}

        def command_button(title, callback):
            button = W.QPushButton(title)
            button.clicked.connect(callback)
            self.controls[title] = commands.add_widget(button)
            return button

        command_button('下载模型', self.download).setProperty('inkRole', 'primary')
        command_button('暂停', self.tasks.stop)
        self.controls['移除模型…'] = commands.add_icon('移除模型…', 'remove', self.remove)
        for title, callback in (
            ('从本机导入…', self.local), ('更改存储位置…', self.move),
            ('校验文件', self.verify), ('重新从本机导入…', self.local),
        ):
            self.controls[title] = commands.menu_action(title, callback)
        self.import_ready = self.controls['重新从本机导入…']
        commands.add_more()
        commands.add_stretch()
        body.addWidget(commands)
        box = card()
        box.setContextMenuPolicy(C.Qt.ActionsContextMenu)
        box.addActions([self.controls['移除模型…'], *commands.menu.actions()])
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
        body.addSpacing(12)
        body.addWidget(label("模型存放位置", bold=True))
        location = line(body)
        self.location = label()
        self.location.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
        self.location.setWordWrap(True)
        self.location.setTextInteractionFlags(C.Qt.TextSelectableByMouse)
        location.addWidget(self.location, 1)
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
        self.filter = W.QLineEdit()
        self.filter.setClearButtonEnabled(True)
        self.filter.setPlaceholderText("搜索名称或书写者")
        self.kind_filter = W.QComboBox()
        self.kind_filter.setAccessibleName("筛选资源类型")
        self.listing = W.QTreeWidget()
        self.listing.setObjectName("inventory")
        self.listing.setRootIsDecorated(False)
        self.listing.setHeaderHidden(True)
        self.listing.setColumnCount(2)
        self.listing.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        commands = ResourceCommandBar('资源列表操作')
        self.entry_details = W.QPushButton('资源详情…')
        self.entry_details.clicked.connect(self.show_selected_details)
        commands.add_widget(self.entry_details)
        self.entry_rename = commands.add_icon('重命名资源…', 'rename', self.rename_selected_entry,
                                              view=self.listing, shortcut='F2')
        self.entry_delete = commands.add_icon('删除资源…', 'remove', self.delete_selected_entry,
                                              view=self.listing, shortcut='Delete')
        self.entry_open = commands.menu_action('前往对应管理页', self.open_selected_entry)
        commands.menu_action('刷新用量', self.scan)
        commands.add_more()
        commands.add_widget(self.filter, 1)
        commands.add_widget(self.kind_filter)
        body.addWidget(commands)
        bind_resource_menu(self.listing, self.entry_rename, self.entry_delete, self.entry_open)
        header = self.listing.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, W.QHeaderView.Stretch)
        header.setSectionResizeMode(1, W.QHeaderView.ResizeToContents)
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
        self.listing.itemActivated.connect(lambda *_: self.show_selected_details())
        self.listing.itemSelectionChanged.connect(self.update_entry_commands)
        self.update_entry_commands()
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
        self.scope.setText("统计 InkStruct 管理的本地文件，包含模型的下载进度。" +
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
        from ..resource_delete import delete_choice

        choice = delete_choice(self, "本地提线模型", "删除模型和下载进度。已有的线稿可继续打开和绘制。")
        if choice:
            self.tasks.start("移除模型", lambda p, s: self.store.remove(choice=choice))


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
                archived = False
                if identity and not archived:
                    stamp = path.stat().st_mtime_ns
                    if identity not in newest or stamp > newest[identity][0]:
                        newest[identity] = stamp, path
                rows.append((path, data, manifest))
            from ..fonts.management_ui import DEFAULT_FONT_ROLE
            defaults = {Path(lib.list.item(i).data(C.Qt.UserRole)) for i in range(lib.list.count())
                        if lib.list.item(i).data(DEFAULT_FONT_ROLE)}
            for path, data, manifest in rows:
                kind = "在库"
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
        elif key == "采集任务":
            for entry in self.host.collector.single_widget._capture_catalog.tasks():
                task = entry["task"]
                if task:
                    status = {"active": "进行中", "paused": "已暂停",
                              "cancelled": "已取消", "archived": "已暂停"}.get(entry["state"], "")
                    if task.is_complete:
                        status = "已完成"
                    yield Entry(task.name, f"{task.completed_count} / {len(task.items)} 份",
                                status, entry["path"].parent, entry)
        elif key == "生成结果":
            for batch in self.batches:
                title = batch["writer"] + " · " + batch["date"].strftime("%Y-%m-%d %H:%M")
                yield Entry(title, f"生成字形 · {len(batch['characters'])} 字", "生成字形",
                            batch["path"], batch["path"])
            for path in sorted(self.roots[key][1].glob("*/line.svg")):
                yield Entry("绘图线稿 · " + path.parent.name[:8], path.name,
                            "绘图线稿", path.parent, path)
        else:
            writers = self.capture_catalog.read()["writers"]
            for folder, kind, label_text in zip(self.roots[key], ("han", "symbol"), ("汉字", "符号")):
                for path in sorted(folder.glob("*")):
                    if path.is_dir() and not path.is_symlink() and not path.is_junction():
                        detail = "采集与导入的笔迹"
                        if key in self.sizes and self.dir_sizes.get(key, {}).get(path) is not None:
                            detail = f"{self.sample_counts.get(path, 0):,} 份 · " + detail
                        name = writers.get(path.name, {}).get("name", path.name)
                        if name != path.name:
                            detail += " · " + path.name
                        yield Entry(f"{name} · {label_text}样本", detail, label_text, path,
                                    SampleGroup(kind, path.name))
            import json

            for folder in self.roots[key][2:]:
                for marker in folder.glob("*/revision.json"):
                    try:
                        revision = json.loads(marker.read_bytes())
                        if revision.get("status") not in ("committed", "rolled_back"):
                            continue
                        writer = revision.get("writer_id", "书写者")
                        yield Entry(f"{writer} · 重录备份 {marker.parent.name[:8]}",
                                    f'{len(revision["samples"])} 份旧笔迹', "重录备份",
                                    marker.parent, folder)
                    except (OSError, ValueError, KeyError, TypeError):
                        continue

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
        selected = self.selected_entry()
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
        current = None
        for entry in rows:
            item = W.QTreeWidgetItem([entry.name + "\n" + entry.detail, self.size_text(entry)])
            item.setData(0, C.Qt.UserRole, entry)
            item.setSizeHint(0, C.QSize(0, 51))
            item.setTextAlignment(1, C.Qt.AlignRight | C.Qt.AlignVCenter)
            self.listing.addTopLevelItem(item)
            if selected and selected.path == entry.path and selected.kind == entry.kind:
                current = item
        self.filter_rows()
        if current is not None and not current.isHidden():
            self.listing.setCurrentItem(current)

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
        self.update_entry_commands()

    def selected_entry(self):
        return next((item.data(0, C.Qt.UserRole) for item in self.listing.selectedItems()
                     if not item.isHidden()), None)

    def entry_can_delete(self, entry):
        return bool(entry and (entry.kind == "重录备份" or self.managed_sample_group(entry) or (
            self.key in ("采集任务", "字体", "模板", "生成结果") and not entry.default)))

    def entry_can_rename(self, entry):
        return bool(entry and (self.managed_sample_group(entry)
                               or self.key in ("采集任务", "字体", "模板")))

    @staticmethod
    def managed_sample_group(entry):
        return isinstance(entry.value, SampleGroup) and valid_writer(entry.value.writer)

    @property
    def capture_catalog(self):
        return self.host.collector.single_widget._capture_catalog

    def update_entry_commands(self, *_):
        entry = self.selected_entry()
        self.entry_details.setEnabled(entry is not None)
        self.entry_rename.setEnabled(self.entry_can_rename(entry))
        self.entry_delete.setEnabled(self.entry_can_delete(entry))
        self.entry_open.setEnabled(bool(entry and entry.kind != "重录备份"))

    def show_selected_details(self):
        if entry := self.selected_entry():
            self.manage(entry)

    def open_selected_entry(self):
        if (entry := self.selected_entry()) and entry.kind != "重录备份":
            self.open_selected(entry.value)

    def delete_selected_entry(self):
        entry = self.selected_entry()
        if self.entry_can_delete(entry):
            self.delete_entry(entry, self)

    def rename_selected_entry(self):
        entry = self.selected_entry()
        if self.entry_can_rename(entry):
            self.rename_entry(entry, self)

    def rename_entry(self, entry, parent):
        try:
            if self.key == "采集任务":
                data = entry.value
                task = self.capture_target(data["kind"]).rename_managed_task(data, parent)
                if task is None:
                    return False
                entry.value = dict(data, task=task)
                name = task.name
            elif self.key == "字体":
                name = self.host.library.request_font_rename(entry.path, entry.name, parent)
            elif self.key == "样本":
                group = entry.value
                catalog = self.sample_group_catalog(entry)
                name = catalog.writers()[group.writer]["name"]
                text, ok = W.QInputDialog.getText(
                    parent, "重命名书写者", "显示名称会同时用于该书写者的汉字和符号样本。", text=name)
                text = text.strip()
                if not ok or not text or text == name:
                    return False
                catalog.rename_writer(group.writer, text)
                name = f"{text} · {entry.kind}样本"
                self.refresh_sample_views()
            else:
                name = self.host.template_library.request_template_rename(entry.value, parent)
                if name is not None:
                    entry.value = dict(entry.value, name=name)
            if name is None:
                return False
            entry.name = name
            self.show_entries()
            return True
        except (OSError, ValueError, TypeError, KeyError) as error:
            W.QMessageBox.warning(parent, "重命名资源", str(error))
            return False

    def capture_target(self, kind):
        collector = self.host.collector
        return collector.single_widget if kind == "han" else collector.symbol_widget

    def sample_group_catalog(self, entry):
        group = entry.value
        catalog = self.capture_catalog
        if entry.path != catalog.task_root(group.kind) / "samples" / group.writer:
            raise ValueError("采集数据目录已变化，请重新打开资源列表")
        return catalog

    def refresh_sample_views(self):
        collector = self.host.collector
        for target in (collector.single_widget, collector.symbol_widget):
            writer = target.task.writer_id if target.task else target.writer_edit.text()
            target.writer_picker.reload(writer)
            target.capture_workspace.recent_key = None
            target.refresh()
        browser = self.host.sample_library
        if self.host.tabs.currentWidget() is browser:
            browser.open_catalog(self.capture_catalog, browser.writer.text())

    def manage(self, entry):
        key = self.key
        dest = {"采集任务": "任务管理", "样本":"样本库", "生成结果":"绘图" if entry.kind=="绘图线稿" else "生成历史",
                "字体":"字体库", "模板":"模板库"}[key]
        dialog = W.QDialog(self)
        dialog.setWindowTitle(entry.name)
        body = W.QVBoxLayout(dialog)
        heading = label(entry.name, bold=True, size=14)
        body.addWidget(heading)
        form = W.QFormLayout()
        body.addLayout(form)
        fields = {}
        for name, value in (("资源类别",key), ("本机占用",self.size_text(entry)),
                            ("存放位置",str(entry.path)), ("状态 / 类型",entry.kind)):
            text = label(value)
            text.setTextInteractionFlags(C.Qt.TextSelectableByMouse)
            text.setWordWrap(True)
            form.addRow(name, text)
            fields[name] = text
        note = label(NOTES[key])
        note.setWordWrap(True)
        body.addWidget(note)
        bar = W.QDialogButtonBox()
        body.addWidget(bar)
        back = bar.addButton("返回", W.QDialogButtonBox.RejectRole)
        back.clicked.connect(dialog.reject)
        jump = bar.addButton("前往"+dest, W.QDialogButtonBox.AcceptRole)
        jump.clicked.connect(dialog.accept)
        jump.setVisible(entry.kind != "重录备份")

        def rename():
            if self.rename_entry(entry, dialog):
                heading.setText(entry.name)
                dialog.setWindowTitle(entry.name)

        def remove():
            if self.delete_entry(entry, dialog):
                fields["状态 / 类型"].setText("已删除")
                fields["本机占用"].setText("—")
                note.clear()
                for button in commands:
                    button.setEnabled(False)
                back.setFocus()

        commands = [jump]
        if self.entry_can_rename(entry):
            button = bar.addButton("重命名…", W.QDialogButtonBox.ActionRole)
            button.clicked.connect(rename)
            commands.append(button)
        if self.entry_can_delete(entry):
            button = bar.addButton("删除…", W.QDialogButtonBox.ActionRole)
            button.clicked.connect(remove)
            commands.append(button)
        dialog.resize(430, dialog.sizeHint().height())
        result = dialog.exec()
        dialog.deleteLater()
        if result == W.QDialog.Accepted:
            self.open_selected(entry.value)

    def delete_entry(self, entry, parent):
        from ..resource_delete import delete_choice, delete_resource

        key = self.key
        impact = {"样本": "删除历史重录备份。当前样本保留。", "字体": "删除库内字体包。已保存文档保留内嵌字形。",
                  "模板": "删除库内模板。外部原件和项目内嵌模板可继续使用。",
                  "生成结果": "删除该批次的本地结果。来源样本和已制作字体保留。"}
        try:
            if key == "采集任务":
                if not self.capture_target(entry.value["kind"]).delete_managed_task(entry.value, parent):
                    return False
            elif self.managed_sample_group(entry):
                group = entry.value
                catalog = self.sample_group_catalog(entry)
                target = self.capture_target(group.kind)
                if target.task and target.task.writer_id == group.writer:
                    raise ValueError("请先暂停这组样本正在使用的采集任务")
                choice = delete_choice(
                    parent, entry.name,
                    f"删除这一组所有{entry.kind}样本及同类兼容导出。其他样本、采集任务和已制字体保留。")
                if not choice:
                    return False
                SampleLibrary(catalog).delete_group(group, choice)
                self.refresh_sample_views()
            elif not (choice := delete_choice(parent, entry.name, impact[key])):
                return False
            elif key == "字体":
                lib = self.host.library
                if lib.job or lib.review_job:
                    raise ValueError("请等待字体操作完成")
                lib.clear_font_details()
                delete_resource(entry.path, lib.root, choice)
                lib.refresh()
            elif key == "模板":
                library = self.host.template_library
                library.store.delete(entry.value["id"], choice)
                library.refresh()
            elif entry.kind == "重录备份":
                import json

                revision = json.loads((entry.path / "revision.json").read_bytes())
                if revision.get("status") not in ("committed", "rolled_back"):
                    raise ValueError("此重录记录尚待恢复，暂不能删除")
                delete_resource(entry.path, entry.value, choice)
            else:
                kind = 1 if entry.kind == "绘图线稿" else 0
                worker = self.host.generator.centralWidget()
                if worker.busy:
                    raise ValueError("请等待生成任务完成")
                delete_resource(entry.path, self.roots[key][kind], choice)
                self.batches = [batch for batch in self.batches if batch["path"] != entry.path]
            self.show_entries()
            self.scan()
            return True
        except (OSError, ValueError, TypeError, KeyError) as error:
            W.QMessageBox.warning(parent, "删除资源", str(error))
            return False

    def open_selected(self, value):
        key = self.key
        host = self.host
        dialog = self.window()
        if isinstance(dialog, W.QDialog):
            dialog.reject()
            if dialog.isVisible():
                return
        if key == "采集任务":
            host.tabs.setCurrentIndex(0)
            target = self.capture_target(value["kind"])
            host.collector.tabs.setCurrentWidget(target)
            target.task_list()
        elif key == "样本":
            host.open_sample_library(value.writer)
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
