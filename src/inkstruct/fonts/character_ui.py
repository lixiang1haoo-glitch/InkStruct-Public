"""Character grid and sample details in the font library."""

from functools import lru_cache
from threading import Event

from PySide6 import QtCore, QtGui, QtWidgets

from .character_inventory import CHANNELS, character_inventory, character_samples
from .library import fingerprint
from .studio_glyphs import GlyphDelegate, GlyphGrid, StrokeStudy, sample_strip
from .management import GROUPS

INK_ROLE = QtCore.Qt.ItemDataRole.UserRole
FILTER_CHANNELS = ("", *(channel for channel, _, _ in CHANNELS))


@lru_cache(maxsize=384)
def ink_path(ink):
    path = QtGui.QPainterPath()
    for stroke in ink:
        points = tuple(zip(stroke[::2], stroke[1::2]))
        x, y = points[0]
        path.moveTo(x, y)
        if all(point == (x, y) for point in points):
            path.lineTo(x + .01, y)
        else:
            for point in points[1:]:
                path.lineTo(*point)
    return path


def paint_ink(painter, rect, ink, color, width):
    scale = min(rect.width(), rect.height()) / 255
    painter.save()
    painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    painter.translate(rect.center())
    painter.scale(scale, scale)
    painter.translate(-127.5, -127.5)
    pen = QtGui.QPen(color)
    pen.setCosmetic(True)
    pen.setWidthF(width)
    pen.setCapStyle(QtCore.Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(QtCore.Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.drawPath(ink_path(ink))
    painter.restore()


class CharacterModel(QtCore.QAbstractListModel):
    def __init__(self, parent):
        super().__init__(parent)
        self.rows = []

    def rowCount(self, parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role=QtCore.Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        char, tile = self.rows[index.row()]
        if role == INK_ROLE:
            return tile
        if role == QtCore.Qt.ItemDataRole.DisplayRole:
            return char
        if role in (QtCore.Qt.ItemDataRole.AccessibleTextRole, QtCore.Qt.ItemDataRole.ToolTipRole):
            extensions = [label for channel, _, label in CHANNELS if getattr(tile, channel)]
            return f"{char} · " + ("、".join(extensions) if extensions else "无压力或时间数据")
        return None

    def replace(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()


class CharacterBrowser(QtWidgets.QWidget):
    coverage_changed = QtCore.Signal(object)

    def __init__(self):
        super().__init__()
        self.font_key = None
        self.inventory = None
        self.inventory_job = self.sample_job = None
        self.inventory_work = self.sample_work = None
        self.sample_request = self.samples_key = None
        self.cancel_inventory = Event()
        self.samples = []
        self.anchor = None
        self.filter_positions = {}
        self.active_filter = None
        # Keep at least two rows of glyphs and a readable sample on short windows.
        self.setMinimumHeight(396)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 8, 0, 0)
        self.split = QtWidgets.QSplitter()
        self.split.setHandleWidth(9)
        self.split.setChildrenCollapsible(False)
        layout.addWidget(self.split, 1)
        listing = QtWidgets.QWidget()
        listing_col = QtWidgets.QVBoxLayout(listing)
        listing_col.setContentsMargins(0, 0, 0, 0)
        self.search = QtWidgets.QLineEdit()
        self.search.setAccessibleName("查找字体中的字符")
        self.search.setPlaceholderText("搜索字符或 Unicode，如 孔、A、U+2218")
        self.search.setClearButtonEnabled(True)
        listing_col.addWidget(self.search)
        filters = QtWidgets.QHBoxLayout()
        filters.setSpacing(4)
        self.category = QtWidgets.QComboBox()
        self.category.setAccessibleName("字符类别")
        self.category.addItems(GROUPS)
        filters.addWidget(self.category)
        self.extension_group = QtWidgets.QButtonGroup(self)
        for i, label in enumerate(("全部", *("含" + title for _, _, title in CHANNELS))):
            button = QtWidgets.QToolButton()
            button.setProperty("inkRole", "compact")
            button.setText(label)
            button.setCheckable(True)
            button.setChecked(i == 0)
            button.setEnabled(False)
            button.setFocusPolicy(QtCore.Qt.StrongFocus)
            self.extension_group.addButton(button, i)
            filters.addWidget(button)
        self.extension_group.idToggled.connect(self.filter_changed)
        filters.addStretch(1)
        listing_col.addLayout(filters)

        self.model = CharacterModel(self)
        self.grid = GlyphGrid()
        self.grid.setAccessibleName("字体字符网格")
        self.grid.setModel(self.model)
        self.grid.setItemDelegate(GlyphDelegate(self.grid))
        self.grid.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.grid.setViewMode(QtWidgets.QListView.ViewMode.IconMode)
        self.grid.setMovement(QtWidgets.QListView.Movement.Static)
        self.grid.setResizeMode(QtWidgets.QListView.ResizeMode.Adjust)
        self.grid.setGridSize(QtCore.QSize(70, 76))
        self.grid.setUniformItemSizes(True)
        self.grid.setLayoutMode(QtWidgets.QListView.LayoutMode.Batched)
        self.grid.setBatchSize(256)
        self.grid.setMouseTracking(True)
        self.grid.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.grid.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        listing_col.addWidget(self.grid, 1)
        self.status = QtWidgets.QLabel()
        self.status.setProperty("inkRole", "hint")
        self.status.setWordWrap(True)
        listing_col.addWidget(self.status)
        self.split.addWidget(listing)

        detail = QtWidgets.QWidget()
        details = QtWidgets.QVBoxLayout(detail)
        details.setContentsMargins(3, 0, 0, 0)
        details.setSpacing(8)
        self.heading = QtWidgets.QLabel()
        self.heading.setProperty("inkRole", "panelTitle")
        self.heading.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.heading.setWordWrap(True)
        self.preview = StrokeStudy()
        title = QtWidgets.QHBoxLayout()
        title.addWidget(self.heading, 1)
        title.addWidget(self.preview.play)
        details.addLayout(title)
        details.addWidget(self.preview, 1)
        self.sample_select = QtWidgets.QComboBox()
        self.sample_select.setAccessibleName("选择字符样本")
        self.sample_select.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        details.addWidget(self.sample_select)
        self.strip = sample_strip()
        self.strip.currentRowChanged.connect(self.sample_select.setCurrentIndex)
        details.addWidget(self.strip)
        tip = QtWidgets.QLabel("切换样本仅供比较，不会更改文档。")
        tip.setProperty("inkRole", "hint")
        tip.setWordWrap(True)
        details.addWidget(tip)
        self.source = QtWidgets.QLabel()
        self.source.setWordWrap(True)
        details.addWidget(self.source)
        self.channel_labels = {}
        for channel, _, label in CHANNELS:
            header = QtWidgets.QLabel(label)
            header.setProperty("inkRole", "sectionTitle")
            details.addWidget(header)
            value = QtWidgets.QLabel()
            value.setWordWrap(True)
            value.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
            details.addWidget(value)
            self.channel_labels[channel] = (header, value)
        details.addStretch()
        scroll = QtWidgets.QScrollArea()
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setWidget(detail)
        scroll.setMinimumWidth(218)
        self.split.addWidget(scroll)
        self.split.setStretchFactor(0, 3)
        self.split.setStretchFactor(1, 2)
        self.split.setSizes([560, 285])

        for signal in (self.search.textChanged, self.category.currentIndexChanged):
            signal.connect(self.filter)
        self.grid.selectionModel().currentChanged.connect(self.choose_character)
        self.sample_select.currentIndexChanged.connect(self.show_sample)
        self.clear_sample("选择一个字符查看样本")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        orientation = QtCore.Qt.Orientation.Horizontal if event.size().width() >= 520 else QtCore.Qt.Orientation.Vertical
        if orientation != self.split.orientation():
            self.split.setOrientation(orientation)
            self.split.setSizes([560, 285] if orientation == QtCore.Qt.Orientation.Horizontal else [270, 310])

    def set_font(self, path, *, start=True):
        key = (path, fingerprint(path)) if path else None
        if key == self.font_key:
            return
        self.cancel_inventory.set()
        self.font_key = key
        self.inventory = None
        self.anchor = None
        self.filter_positions.clear()
        self.active_filter = None
        for button in self.extension_group.buttons():
            button.setEnabled(False)
        self.extension_group.button(0).setChecked(True)
        self.sample_request = self.samples_key = None
        self.model.replace([])
        self.clear_sample("选择一个字符查看样本")
        self.coverage_changed.emit(None)
        self.status.setToolTip("")
        self.status.setText("正在读取字符笔迹和扩展数据…" if key else "")
        if path and start:
            self.start_inventory()

    def start_inventory(self):
        if self.inventory_job or not self.font_key or (self.inventory and self.inventory.font):
            return
        from .ui import Job

        self.inventory_work = self.font_key
        path, stamp = self.inventory_work
        self.cancel_inventory = Event()
        flag = self.cancel_inventory
        self.inventory_job = Job(lambda show_grid: character_inventory(path, stamp, flag.is_set, show_grid))
        self.inventory_job.signals.progress.connect(self.inventory_grid_ready)
        self.inventory_job.signals.completed.connect(self.inventory_ready)
        self.inventory_job.signals.failed.connect(self.inventory_failed)
        QtCore.QThreadPool.globalInstance().start(self.inventory_job)

    def inventory_ready(self, result):
        self.inventory_job = None
        if self.inventory_work == self.font_key and result is not None:
            self.use_inventory(result)
        elif self.font_key:
            self.start_inventory()

    def inventory_grid_ready(self, result):
        if self.inventory_work == self.font_key and not self.cancel_inventory.is_set():
            self.inventory = result
            self.filter()

    def use_inventory(self, result):
        self.inventory = result
        for button in self.extension_group.buttons():
            button.setEnabled(True)
        self.coverage_changed.emit(result)
        # Geometry is identical to the first pass. Publish the marks without resetting scroll.
        if self.model.rows:
            category = self.category.currentText()
            self.model.rows = [(char, result.characters[char][category]) for char, _ in self.model.rows]
            self.model.dataChanged.emit(self.model.index(0), self.model.index(self.model.rowCount() - 1))
            self.status.setText(f"{self.model.rowCount():,} 个字符")
        else:
            self.filter()
        self.start_samples()

    def inventory_failed(self, error):
        self.inventory_job = None
        if self.inventory_work == self.font_key:
            self.status.setText("无法读取字符数据。请刷新字体列表后重试。")
            self.clear_sample("样本暂不可用")
            self.status.setToolTip(error)
            self.coverage_changed.emit(False)
        elif self.font_key:
            self.start_inventory()

    def filter_changed(self, _index, checked):
        if checked:
            self.filter()

    def select_coverage(self, channel):
        index = FILTER_CHANNELS.index(channel)
        self.extension_group.button(0 if self.extension_group.checkedId() == index else index).setChecked(True)

    def filter(self, *_):
        if self.inventory is None:
            return
        previous = self.anchor
        query = self.search.text().strip()
        if query[:2].upper() == "U+":
            try:
                query = chr(int(query[2:], 16))
            except (ValueError, OverflowError):
                query = None
        category, required = self.category.currentText(), FILTER_CHANNELS[self.extension_group.checkedId()]
        rows = []
        for char, groups in self.inventory.characters.items():
            tile = groups.get(category)
            if tile is None or query is None or (query and char not in query):
                continue
            if required in ("pressure", "time") and not getattr(tile, required):
                continue
            rows.append((char, tile))
        if category == "全部":
            rows.sort(key=lambda pair: "汉字" not in self.inventory.characters[pair[0]])
        if self.active_filter:
            self.filter_positions[self.active_filter] = self.grid.verticalScrollBar().value()
            if len(self.filter_positions) > 32:
                self.filter_positions.pop(next(iter(self.filter_positions)))
        self.active_filter = (category, required, query)
        self.model.replace(rows)
        self.status.setToolTip("")
        if rows:
            suffix = "" if self.inventory.font else " · 正在统计压力和时间"
            self.status.setText(f"{len(rows):,} 个字符{suffix}")
            row = next((row for row, (char, _) in enumerate(rows) if char == previous), 0)
            # Preserve the chosen character through empty or excluding filters.
            with QtCore.QSignalBlocker(self.grid.selectionModel()):
                self.grid.setCurrentIndex(self.model.index(row))
            self.choose_character(self.grid.currentIndex(), remember=False)
            self.grid.scrollTo(self.grid.currentIndex())
            if self.active_filter in self.filter_positions:
                self.grid.verticalScrollBar().setValue(self.filter_positions[self.active_filter])
        else:
            self.status.setText("没有匹配的字符" if self.inventory.characters else "此字体没有可用字符")
            self.choose_character(QtCore.QModelIndex())

    def clear_sample(self, message):
        self.heading.setText(message)
        self.heading.setToolTip("")
        self.preview.set_ink(())
        self.preview.hide()
        self.source.clear()
        self.sample_select.hide()
        with QtCore.QSignalBlocker(self.strip):
            self.strip.clear()
        self.strip.hide()
        with QtCore.QSignalBlocker(self.sample_select):
            self.sample_select.clear()
        for header, value in self.channel_labels.values():
            header.hide()
            value.clear()
            value.hide()

    def choose_character(self, current, *_, remember=True):
        if not current.isValid() or not self.font_key:
            self.sample_request = self.samples_key = None
            self.clear_sample("选择一个字符查看样本")
            return
        char = current.data()
        if remember:
            self.anchor = char
        key = (*self.font_key, char, self.category.currentText())
        if key == self.samples_key or key == self.sample_request:
            return
        self.sample_request = key
        self.samples_key = None
        self.clear_sample(f"{char} · U+{ord(char):04X}\n正在读取样本…")
        self.start_samples()

    def start_samples(self):
        if (self.sample_job or self.sample_request is None or self.sample_request == self.samples_key
                or self.inventory is None or self.inventory.font is None):
            return
        from .ui import Job

        self.sample_work = self.sample_request
        font = self.inventory.font
        _, stamp, char, category = self.sample_work
        self.sample_job = Job(lambda _: character_samples(font, stamp, char, category))
        self.sample_job.signals.completed.connect(self.samples_ready)
        self.sample_job.signals.failed.connect(self.samples_failed)
        QtCore.QThreadPool.globalInstance().start(self.sample_job)

    def samples_ready(self, samples):
        self.sample_job = None
        if self.sample_work != self.sample_request:
            self.start_samples()
            return
        self.samples_key = self.sample_work
        self.samples = samples
        required = FILTER_CHANNELS[self.extension_group.checkedId()]
        default = 0
        with QtCore.QSignalBlocker(self.sample_select):
            for number, sample in enumerate(samples, 1):
                active = [channel for channel, _, _ in CHANNELS if sample["channels"][channel].points]
                suffix = " · ".join(label for channel, _, label in CHANNELS if channel in active)
                label = f"样本 {number} / {len(samples)}" + (f" · {suffix}" if suffix else "")
                item = QtWidgets.QListWidgetItem(label)
                item.setToolTip(label + " · " + sample["origin"])
                item.setData(QtCore.Qt.UserRole, sample["ink"])
                self.strip.addItem(item)
                self.sample_select.addItem(label)
            matching = [i for i, sample in enumerate(samples) if required and sample["channels"][required].points]
            if matching:
                default = matching[0]
            self.sample_select.setCurrentIndex(default)
        self.show_sample(default if samples else -1)

    def samples_failed(self, error):
        self.sample_job = None
        if self.sample_work == self.sample_request:
            self.sample_request = None
            self.clear_sample("无法读取这个字符的样本")
            self.heading.setToolTip(error)
        else:
            self.start_samples()

    def show_sample(self, index):
        if index < 0 or self.samples_key is None:
            return
        char = self.samples_key[2]
        sample = self.samples[index]
        self.heading.setText(f"{char} · U+{ord(char):04X}")
        self.heading.setToolTip("")
        self.preview.set_ink(sample["ink"])
        self.preview.show()
        self.sample_select.show()
        self.strip.setVisible(len(self.samples) > 1)
        with QtCore.QSignalBlocker(self.strip):
            self.strip.setCurrentRow(index)
        self.strip.scrollToItem(self.strip.item(index))
        origin = sample["origin"]
        if origin == "独立录制":
            origin = "同字原录"
        elif origin == "生成":
            origin = {"R": "整字回放", "P": "部件生成", "A": "原录含单笔",
                      "M": "混合生成", "S": "仅参考字形"}.get(sample.get("generation_category"), origin)
        self.source.setText(f'{sample["group"]} · {origin}')
        for channel, (header, value) in self.channel_labels.items():
            data = sample["channels"][channel]
            content = "此样本无数据"
            if data.points:
                low, high = data.value_range
                span = f"范围 {low:.3g}–{high:.3g}" if channel == "pressure" else f"记录跨度 {high-low:.3g} ms"
                origins = "、".join(f"{origin} {n} 笔" for origin, n in data.origins.items())
                content = (f'{data.strokes} / {sample["strokes"]} 笔 · {data.points} / {sample["points"]} 个采样点\n'
                           f'{origins}\n{span}')
            value.setText(content)
            header.show()
            value.show()
