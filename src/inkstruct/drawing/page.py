"""Single-page drawing workspace sharing the production plotter controller."""

from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W

from ..app_shell import PaletteIcon, line_icon
from ..file_open import ProjectOpen
from ..plotter.adapters import plan_from_snapshot
from ..plotter.svg import page_svg
from .canvas import Canvas, DrawingMarkers
from .document import Drawing, Layer, bounds, rotate_layers, transform, write_atomic
from .extraction import Extraction
from .jobs import Tasks
from .layer_list import COLUMNS, TIPS, LayerList, thumbnail
from .line_grid_dialog import LineGridDialog
from .models import ModelStore


# Dimensions, not a preset identifier, are persisted in .inkdraw projects.
PAPER_PRESETS = {
    "A4 纵向": (210, 297),
    "A4 横向": (297, 210),
    "A5 纵向": (148, 210),
    "A5 横向": (210, 148),
    "A3 纵向": (297, 420),
    "A3 横向": (420, 297),
    "方形": (190, 190),
}


class DrawingPage(W.QWidget):

    def __init__(self, host):
        super().__init__()
        self.host = host
        self.store = ModelStore(host.workspace)
        self.tasks = Tasks(self)
        self.project_open = ProjectOpen(self)
        self.doc = Drawing(uuid4().hex)
        self.saved = self.doc
        self.path = None
        self.selected = set()
        self.undo_stack, self.redo_stack = [], []
        self.buttons = {}
        self.fields = {}
        self.panel = getattr(host.editor, "machine_panel", None)
        self.owns_panel = False
        self.snapshot_key = None
        self.layer_thumbnails = {}
        self.canvas = Canvas()
        outer = W.QVBoxLayout(self)
        top = W.QHBoxLayout()
        outer.addLayout(top)
        self.file_menu = W.QMenu("文件", self)
        self.edit_menu = W.QMenu("编辑", self)
        self.view_menu = W.QMenu("视图", self)
        for menu in (self.file_menu, self.edit_menu, self.view_menu):
            self.menu_button(top, menu)
        self.command(self.file_menu, "新建绘图", self.new, shortcut=G.QKeySequence.StandardKey.New)
        self.open_action = self.command(self.file_menu, "打开绘图…", self.open, shortcut=G.QKeySequence.StandardKey.Open)
        self.drawing_plugins = ()
        self.drawing_plugin_actions = []
        self.file_menu.aboutToShow.connect(self.refresh_drawing_plugin_actions)
        self.file_menu.addSeparator()
        self.command(self.file_menu, "保存", self.save, shortcut=G.QKeySequence.StandardKey.Save)
        self.command(self.file_menu, "另存为…", lambda: self.save(True), shortcut=G.QKeySequence.StandardKey.SaveAs)
        self.file_menu.addSeparator()
        self.title = W.QLabel()
        self.title.setProperty("inkRole", "title")
        self.title.setTextFormat(C.Qt.PlainText)
        self.title.setMinimumWidth(0)
        self.title.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
        top.addWidget(self.title, 1)
        self.button(top, "纸面…", self.open_paper)
        self.button(top, "导入素材…", self.import_dialog, glyph="import")
        self.export_action = self.command(self.file_menu, "导出单线 SVG…", self.export)
        self.action_button(top, self.export_action, glyph="export").setProperty("inkRole", "primary")

        nav = W.QHBoxLayout()
        outer.addLayout(nav)
        modes = G.QActionGroup(self)
        for label, hand in (("选择", False), ("平移", True)):
            tool = self.button(nav, label, lambda on=hand: self.canvas.set_hand(on))
            tool.defaultAction().setCheckable(True)
            modes.addAction(tool.defaultAction())
            tool.defaultAction().setChecked(not hand)
        self.button(nav, "−", lambda: self.canvas.zoom_by(0.8)).setAccessibleName("缩小")
        self.zoom = W.QComboBox()
        self.zoom.setAccessibleName("预览缩放")
        self.zoom.addItem("适合窗口", None)
        for percent in (50, 75, 100, 150, 200):
            self.zoom.addItem(f"{percent}%", percent)
        self.zoom.addItem("100%", -1)
        self.canvas.zoom_changed.connect(self.show_zoom)
        self.zoom.activated.connect(self.set_zoom)
        nav.addWidget(self.zoom)
        self.button(nav, "＋", lambda: self.canvas.zoom_by(1.25)).setAccessibleName("放大")
        self.command(self.view_menu, "适合窗口", self.canvas.fit)
        nav.addSpacing(10)
        nav.addWidget(W.QLabel("预览旋转"))
        for degrees, label, symbol in ((-90, "逆时针 90°", "ccw"), (90, "顺时针 90°", "cw")):
            motion = self.command(self.view_menu, label, lambda d=degrees: self.turn(d))
            self.action_button(nav, motion, glyph=symbol, compact=True)
        self.angle = W.QLabel("0°")
        self.angle.setMinimumWidth(self.fontMetrics().horizontalAdvance("270°"))
        nav.addWidget(self.angle)
        nav.addStretch()
        if self.panel is not None:
            shared = host.editor.canvas.position_markers
            markers = self.menu_button(nav, shared.menu)
            markers.setText("位置标记")
            self.canvas.position_markers = DrawingMarkers(self.canvas, self.panel, shared.menu, shared)
        self.preview_action = self.command(self.view_menu, "只看书写内容", self.toggle_preview)
        self.preview_action.setCheckable(True)
        self.action_button(nav, self.preview_action)

        context = W.QHBoxLayout()
        outer.addLayout(context)
        context.addWidget(W.QLabel("图层属性"))
        self.selection_label = W.QLabel()
        self.selection_label.setTextFormat(C.Qt.PlainText)
        self.selection_label.setMaximumWidth(150)
        context.addWidget(self.selection_label)
        self.properties = W.QWidget()
        prop = W.QHBoxLayout(self.properties)
        prop.setContentsMargins(0, 0, 0, 0)
        prop.setSpacing(4)
        for key, name in (("x", "X"), ("y", "Y"), ("w", "宽"), ("h", "高")):
            spin = self.field(name, -2000 if key in "xy" else 0.01, 2000)
            spin.editingFinished.connect(lambda k=key: self.guard(lambda: self.position(k)))
            self.fields[key] = spin
            prop.addWidget(W.QLabel(name))
            prop.addWidget(spin)
        prop.addWidget(W.QLabel("mm"))
        self.keep_aspect = self.button(prop, "锁定宽高比", glyph="link", compact=True)
        self.keep_aspect.defaultAction().setCheckable(True)
        self.keep_aspect.defaultAction().setChecked(True)
        self.layer_angle = self.field("图层旋转", -180, 180)
        self.layer_angle.setSuffix("°")
        self.layer_angle.setToolTip("绕选区中心顺时针旋转")
        self.layer_angle.editingFinished.connect(lambda: self.guard(self.rotate_selection))
        prop.addSpacing(7)
        prop.addWidget(W.QLabel("图层旋转"))
        prop.addWidget(self.layer_angle)
        context.addWidget(self.properties)
        context.addStretch()

        self.paper_dialog = W.QDialog(self)
        self.paper_dialog.setWindowTitle("纸面")
        self.paper_dialog.setWindowModality(C.Qt.WindowModal)
        paper_form = W.QFormLayout(self.paper_dialog)
        self.paper_preset = W.QComboBox()
        self.paper_preset.addItem("自定义")
        for name, (width, height) in PAPER_PRESETS.items():
            self.paper_preset.addItem(f"{name} · {width} × {height} mm")
        self.paper_preset.activated.connect(self.choose_paper)
        paper_form.addRow("纸张尺寸", self.paper_preset)
        for key, name in (("width", "纸宽"), ("height", "纸高"), ("pen", "笔宽")):
            spin = self.field(name, 0.01 if key == "pen" else 1, 10 if key == "pen" else 2000)
            spin.setSuffix(" mm")
            spin.setMaximumWidth(180)
            self.fields[key] = spin
            paper_form.addRow(name, spin)
            if key != "pen":
                spin.valueChanged.connect(self.match_paper_preset)
        accept = W.QDialogButtonBox(W.QDialogButtonBox.Ok | W.QDialogButtonBox.Cancel)
        accept.button(W.QDialogButtonBox.Ok).setText("应用")
        accept.accepted.connect(lambda: self.guard(self.apply_paper))
        accept.rejected.connect(self.paper_dialog.reject)
        paper_form.addRow(accept)

        split = W.QSplitter()
        split.setChildrenCollapsible(False)
        split.addWidget(self.canvas)
        outer.addWidget(split, 1)
        side = W.QWidget()
        tools = W.QVBoxLayout(side)
        tools.setContentsMargins(5, 4, 5, 4)
        layer_menu = W.QMenu("图层操作", self)
        undo = self.command(self.edit_menu, "撤销", lambda: self.history(False), shortcut=G.QKeySequence.StandardKey.Undo)
        redo = self.command(self.edit_menu, "重做", lambda: self.history(True), shortcut=G.QKeySequence.StandardKey.Redo)
        self.edit_menu.addSeparator()
        self.commands = {"撤销": undo, "重做": redo}
        for label, fn, key in (
            ("上移一层", lambda: self.order(-1), None), ("下移一层", lambda: self.order(1), None),
            ("编组", lambda: self.group(True), "Ctrl+G"), ("解组", lambda: self.group(False), None),
            ("复制图层", self.duplicate, None), ("移除图层", self.remove, "Delete"),
            ("图片提线…", self.extract, None),
        ):
            action = self.command(layer_menu, label, fn, shortcut=key)
            self.commands[label] = action
            self.edit_menu.addAction(action)
        heading = W.QHBoxLayout()
        heading.addWidget(W.QLabel("图层"))
        heading.addStretch()
        self.layer_count = W.QLabel()
        heading.addWidget(self.layer_count)
        more = self.menu_button(heading, layer_menu)
        more.setIcon(line_icon("more", self.palette().color(G.QPalette.ButtonText).name()))
        more.setText("")
        more.setAccessibleName("更多图层操作")
        more.setToolTip("更多图层操作")
        tools.addLayout(heading)
        self.list = LayerList()
        self.list.setContextMenuPolicy(C.Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(lambda pos: layer_menu.popup(self.list.viewport().mapToGlobal(pos)))
        self.list.reordered.connect(self.move_rows)
        tools.addWidget(self.list, 1)
        layer_tools = W.QHBoxLayout()
        self.button(layer_tools, "添加图层", self.import_dialog, glyph="add", compact=True)
        self.action_button(layer_tools, self.commands["编组"], glyph="group", compact=True)
        self.action_button(layer_tools, self.commands["移除图层"], glyph="remove", compact=True)
        layer_tools.addStretch()
        self.layer_help = W.QLabel("拖动排序 · Ctrl 多选")
        layer_tools.addWidget(self.layer_help)
        tools.addLayout(layer_tools)
        self.right_tabs = W.QTabWidget()
        self.right_tabs.addTab(side, "图层")
        self.machine_scroll = W.QScrollArea()
        self.machine_scroll.setWidgetResizable(True)
        self.machine_scroll.setFrameShape(W.QFrame.NoFrame)
        self.machine_scroll.setHorizontalScrollBarPolicy(C.Qt.ScrollBarAlwaysOff)
        if self.panel is not None:
            self.right_tabs.addTab(self.machine_scroll, "写字机")
            self.panel.status_changed.connect(self.machine_message)
        split.addWidget(self.right_tabs)
        split.setSizes([780, 330])
        split.setStretchFactor(0, 1)

        footer = W.QHBoxLayout()
        self.status = W.QLabel()
        self.status.setWordWrap(True)
        self.machine_status = W.QLabel()
        self.machine_status.setWordWrap(True)
        self.machine_status.hide()
        self.paper_status = W.QLabel()
        footer.addWidget(self.status, 2)
        footer.addWidget(self.machine_status, 1)
        footer.addWidget(self.paper_status)
        outer.addLayout(footer)
        self.canvas.picked.connect(self.select)
        self.canvas.dragged.connect(self.fill_geometry)
        self.canvas.moved.connect(lambda layers: self.guard(lambda: self.commit(replace(self.doc, layers=layers))))
        self.list.itemSelectionChanged.connect(self.list_selected)
        self.list.itemChanged.connect(self.toggle_cell)
        self.refresh()

    def command(self, menu, text, slot, *, shortcut=None):
        action = menu.addAction(text)
        action.triggered.connect(lambda checked=False: self.guard(slot))
        if shortcut:
            action.setShortcut(shortcut if isinstance(shortcut, G.QKeySequence.StandardKey)
                               else G.QKeySequence(shortcut))
            action.setShortcutContext(C.Qt.WidgetWithChildrenShortcut)
            self.addAction(action)
        return action

    @staticmethod
    def menu_button(row, menu):
        button = W.QToolButton()
        button.setText(menu.title())
        button.setMenu(menu)
        button.setPopupMode(W.QToolButton.InstantPopup)
        row.addWidget(button)
        return button

    def button(self, row, text, callback=None, *, glyph=None, compact=False):
        action = G.QAction(text, self)
        if callback is not None:
            action.triggered.connect(lambda checked=False: self.guard(callback))
        return self.action_button(row, action, glyph=glyph, compact=compact)

    def action_button(self, row, action, *, glyph=None, compact=False):
        button = W.QToolButton()
        button.setDefaultAction(action)
        if glyph:
            PaletteIcon(button, glyph, action=action)
            button.setToolButtonStyle(C.Qt.ToolButtonIconOnly if compact else C.Qt.ToolButtonTextBesideIcon)
        else:
            button.setToolButtonStyle(C.Qt.ToolButtonTextOnly)
        button.setAccessibleName(action.text())
        row.addWidget(button)
        self.buttons[action.text()] = button
        return button

    @staticmethod
    def field(name, low, high):
        spin = W.QDoubleSpinBox()
        spin.setRange(low, high)
        spin.setDecimals(2)
        spin.setKeyboardTracking(False)
        spin.setAccessibleName(name)
        spin.setMinimumWidth(66)
        spin.setMaximumWidth(95)
        return spin

    def show_zoom(self, percent):
        row = self.zoom.findData(percent)
        if row < 0:
            row = self.zoom.count() - 1
            self.zoom.setItemText(row, f"{percent}%")
        self.zoom.setCurrentIndex(row)

    def set_zoom(self, row):
        percent = self.zoom.itemData(row)
        if percent is None:
            self.canvas.fit()
        elif percent > 0:
            self.canvas.zoom_by(self.canvas.logicalDpiX() * percent / (2540 * self.canvas.scale_mm))

    def turn(self, degrees):
        self.canvas.turn(degrees)
        self.angle.setText(f"{self.canvas.angle}°")

    def toggle_preview(self):
        self.set_preview(self.preview_action.isChecked())

    def set_preview(self, enabled):
        self.canvas.cancel_drag()
        self.canvas.preview = enabled
        self.preview_action.setChecked(enabled)
        self.refresh()

    def open_paper(self):
        if self.job_blocks_edit():
            return
        for key in ("width", "height", "pen"):
            self.fields[key].setValue(getattr(self.doc, key))
        self.match_paper_preset()
        self.paper_dialog.open()

    def machine_message(self, text):
        if self.owns_panel:
            self.machine_status.setText(text)
            self.machine_status.setVisible(bool(text))



    def guard(self, callback):
        try:
            return callback()
        except (OSError, ValueError, RuntimeError) as exc:
            detail = str(exc)
            if "ink exceeds plot page bounds" in detail:
                detail = "笔迹超出纸面，请在编排中移动或缩小图层。"
            self.status.setText("未完成 · " + detail)

    def rotate_selection(self):
        selected = [i for i in self.doc.layers if i.id in self.selected]
        if selected and self.can_edit_selection():
            delta = self.layer_angle.value() - selected[0].angle
            if abs(delta) > 0.005:
                self.commit(replace(self.doc, layers=rotate_layers(self.doc.layers, self.selected, delta)))

    def can_edit_selection(self):
        return bool(self.selected) and not self.canvas.preview and not any(
            i.locked for i in self.doc.layers if i.id in self.selected)

    def group_ids(self, ids):
        groups = {i.group for i in self.doc.layers if i.id in ids and i.group}
        return {i.id for i in self.doc.layers if i.id in ids or i.group in groups}

    def select(self, ids):
        self.selected = self.group_ids(set(ids))
        self.refresh()

    def list_selected(self):
        self.select({item.data(0, C.Qt.UserRole) for item in self.list.selectedItems()})

    def toggle_cell(self, row, column):
        layer = next((i for i in self.doc.layers if i.id == row.data(0, C.Qt.UserRole)), None)
        if self.canvas.preview or layer is None or column not in COLUMNS:
            return
        key = COLUMNS[column]
        if key == "writable" and not layer.vector:
            return
        checked = row.checkState(column) == C.Qt.Checked
        if checked != getattr(layer, key):
            self.commit(replace(self.doc, layers=tuple(
                replace(i, **{key: checked}) if i is layer else i for i in self.doc.layers
            )))

    def move_rows(self, ids, row):
        ids = self.group_ids(ids)
        moved = [i for i in self.doc.layers if i.id in ids]
        if self.canvas.preview or not moved or any(i.locked for i in moved):
            return
        index = sum(i.id not in ids for i in self.doc.layers[:row])
        rest = [i for i in self.doc.layers if i.id not in ids]
        layers = tuple(rest[:index] + moved + rest[index:])
        self.commit(replace(self.doc, layers=layers), ids)

    def sync_layer_list(self):
        view = self.list
        layers = self.doc.layers
        active = view.currentItem()
        column = view.currentColumn()
        with C.QSignalBlocker(view):
            existing = {view.topLevelItem(n).data(0, C.Qt.UserRole): view.topLevelItem(n)
                        for n in range(view.topLevelItemCount())}
            live = {i.id for i in layers}
            for layer_id in existing.keys() - live:
                view.takeTopLevelItem(view.indexOfTopLevelItem(existing[layer_id]))
                self.layer_thumbnails.pop(layer_id, None)
            for index, layer in enumerate(layers):
                row = existing.get(layer.id)
                if row is None:
                    row = W.QTreeWidgetItem()
                    row.setData(0, C.Qt.UserRole, layer.id)
                    row.setSizeHint(0, C.QSize(0, 35))
                    view.insertTopLevelItem(index, row)
                elif view.indexOfTopLevelItem(row) != index:
                    view.takeTopLevelItem(view.indexOfTopLevelItem(row))
                    view.insertTopLevelItem(index, row)
                row.setText(0, layer.name)
                kind = "单线 SVG" if layer.vector else "参考图"
                row.setToolTip(0, f"{layer.name} · {kind}" + (" · 已编组" if layer.group else ""))
                icon_key = layer.data, layer.vector
                cached = self.layer_thumbnails.get(layer.id)
                if cached is None or cached[0] != icon_key:
                    cached = icon_key, thumbnail(layer)
                    self.layer_thumbnails[layer.id] = cached
                row.setIcon(0, cached[1])
                font = row.font(0)
                font.setItalic(bool(layer.group))
                row.setFont(0, font)
                flags = C.Qt.ItemIsEnabled | C.Qt.ItemIsSelectable | C.Qt.ItemIsUserCheckable
                if not self.canvas.preview and not layer.locked:
                    flags |= C.Qt.ItemIsDragEnabled
                row.setFlags(flags)
                for col, key in COLUMNS.items():
                    value = getattr(layer, key)
                    available = not self.canvas.preview and (key != "writable" or layer.vector)
                    label = TIPS[col][value] if key != "writable" or layer.vector else "参考图不参与书写"
                    row.setData(col, C.Qt.UserRole, available)
                    row.setCheckState(col, C.Qt.Checked if value else C.Qt.Unchecked)
                    row.setToolTip(col, label)
                    row.setData(col, C.Qt.AccessibleTextRole, f"{layer.name} · {label}")
            if active is not None and view.indexOfTopLevelItem(active) >= 0:
                view.setCurrentItem(active, column, C.QItemSelectionModel.NoUpdate)
            for row in range(view.topLevelItemCount()):
                item = view.topLevelItem(row)
                item.setSelected(item.data(0, C.Qt.UserRole) in self.selected)

    @staticmethod
    def layer_geometry(layers):
        if len(layers) == 1:
            i = layers[0]
            return i.x, i.y, i.w, i.h
        return bounds(layers)

    def fill_geometry(self, layers):
        for key, val in zip("xywh", self.layer_geometry(layers)):
            spin = self.fields[key]
            with C.QSignalBlocker(spin):
                spin.setValue(val)

    def refresh(self):
        title = self.path.stem if self.path else "未命名绘图"
        self.title.setText(title + (" *" if self.doc is not self.saved else ""))
        self.title.setToolTip(title)
        layers = self.doc.layers
        self.selected.intersection_update(i.id for i in layers)
        selected = [i for i in layers if i.id in self.selected]
        self.sync_layer_list()
        self.canvas.show_doc(self.doc, self.selected)
        editable = self.can_edit_selection()
        self.properties.setVisible(bool(selected))
        self.properties.setEnabled(editable)
        self.keep_aspect.setEnabled(editable and len(selected) == 1)
        label = (selected[0].name if len(selected) == 1 else f"{len(selected)} 个图层") if selected else "选择图层以编辑属性"
        if selected and not editable:
            label = "只看书写内容" if self.canvas.preview else "所选图层已锁定"
        self.selection_label.setText(self.fontMetrics().elidedText(label, C.Qt.ElideRight, 147))
        self.selection_label.setToolTip(label)
        self.layer_angle.setValue(selected[0].angle if selected else 0)
        self.fill_geometry(selected)
        self.layer_count.setText(f"{len(layers)} 个")
        for name in ("上移一层", "下移一层", "复制图层", "移除图层"):
            self.commands[name].setEnabled(editable)
        self.commands["编组"].setEnabled(editable and len(selected) > 1)
        self.commands["解组"].setEnabled(editable and any(i.group for i in selected))
        self.commands["图片提线…"].setEnabled(editable and len(selected) == 1 and not selected[0].vector)
        self.commands["撤销"].setEnabled(bool(self.undo_stack))
        self.commands["重做"].setEnabled(bool(self.redo_stack))
        count = sum(i.writable and i.vector for i in layers)
        self.export_action.setEnabled(bool(count))
        self.paper_status.setText(f"{self.doc.width:g} × {self.doc.height:g} mm · 笔宽 {self.doc.pen:g} mm")
        hidden = sum(i.writable and i.vector and not i.visible for i in layers)
        if self.canvas.preview and hidden:
            status = f"只看书写内容 · {hidden} 个隐藏图层仍参与书写"
        elif layers:
            status = f"{len(layers)} 个图层 · {count} 个参与书写"
        else:
            status = "导入单线 SVG 开始编排，也可以导入图片作为参考或提取线稿。"
        self.status.setText(status)
        if self.owns_panel:
            self.sync_drawing_snapshot()

    def job_blocks_edit(self):
        if self.owns_panel and (reason := self.panel.close_blocker()):
            self.status.setText(reason)
            return True
        return False

    def commit(self, doc, selection=None):
        if self.job_blocks_edit():
            self.canvas.sync_items(self.doc)
            self.refresh()
            self.status.setText(self.panel.close_blocker())
            return
        if doc != self.doc:
            self.undo_stack = (self.undo_stack + [(self.doc, self.selected.copy())])[-40:]
            self.redo_stack.clear()
            self.doc = doc
        if selection is not None:
            self.selected = set(selection)
        self.refresh()

    def history(self, redo):
        if self.job_blocks_edit():
            return
        src, dst = (
            (self.redo_stack, self.undo_stack) if redo else (self.undo_stack, self.redo_stack)
        )
        if src:
            dst.append((self.doc, self.selected.copy()))
            self.doc, self.selected = src.pop()
            self.refresh()

    def import_dialog(self):
        paths, _ = W.QFileDialog.getOpenFileNames(
            self, "导入素材", "", "绘图素材 (*.svg *.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff)"
        )
        self.import_paths(paths)

    def import_paths(self, paths):
        layers = tuple(Layer.read(p, (self.doc.width, self.doc.height)) for p in paths)
        if layers:
            self.set_preview(False)
            self.commit(replace(self.doc, layers=layers + self.doc.layers), {i.id for i in layers})

    def position(self, key):
        if not self.can_edit_selection():
            return
        selected = [i for i in self.doc.layers if i.id in self.selected]
        x, y, w, h = self.layer_geometry(selected)
        current = dict(x=x, y=y, w=w, h=h)[key]
        value = self.fields[key].value()
        if abs(current - value) < 0.0051:
            return
        if len(selected) == 1:
            layer = selected[0]
            change = {key: value}
            if key in "wh" and self.keep_aspect.isChecked():
                other = "h" if key == "w" else "w"
                change[other] = getattr(layer, other) * value / current
            layers = tuple(replace(i, **change) if i is layer else i for i in self.doc.layers)
        else:
            layers = transform(self.doc.layers, self.selected, value if key == "x" else x,
                               value if key == "y" else y, value / current if key in "wh" else 1)
        if any(max(i.w, i.h) > 2000 or min(i.w, i.h) < 0.01 for i in layers):
            self.fill_geometry(selected)
            raise ValueError("图层宽高应在 0.01 至 2000 mm 之间")
        self.commit(replace(self.doc, layers=layers))

    def choose_paper(self, index):
        if index == 0:
            self.fields["width"].setFocus()
            self.fields["width"].selectAll()
            return
        width, height = list(PAPER_PRESETS.values())[index - 1]
        self.fields["width"].setValue(width)
        self.fields["height"].setValue(height)

    def match_paper_preset(self):
        size = self.fields["width"].value(), self.fields["height"].value()
        self.paper_preset.setCurrentIndex(next(
            (index for index, dims in enumerate(PAPER_PRESETS.values(), 1) if dims == size), 0
        ))

    def apply_paper(self):
        if self.job_blocks_edit():
            return
        self.commit(replace(self.doc, **{key: self.fields[key].value() for key in ("width", "height", "pen")}))
        self.paper_dialog.accept()

    def group(self, enabled):
        if not self.can_edit_selection():
            return
        group = uuid4().hex if enabled else ""
        self.commit(
            replace(
                self.doc,
                layers=tuple(
                    replace(i, group=group) if i.id in self.selected else i for i in self.doc.layers
                ),
            )
        )

    def duplicate(self):
        if not self.can_edit_selection():
            return
        groups = {}
        copies = []
        for i in self.doc.layers:
            if i.id in self.selected:
                group = groups.setdefault(i.group, uuid4().hex) if i.group else ""
                copies.append(
                    replace(
                        i, id=uuid4().hex, name=i.name + " 副本", group=group, x=i.x + 2, y=i.y + 2
                    )
                )
        self.commit(
            replace(self.doc, layers=tuple(copies) + self.doc.layers), {i.id for i in copies}
        )

    def remove(self):
        if not self.can_edit_selection():
            return
        self.commit(
            replace(
                self.doc, layers=tuple(i for i in self.doc.layers if i.id not in self.selected)
            ),
            set(),
        )

    def order(self, direction):
        if not self.can_edit_selection():
            return
        layers = list(self.doc.layers)
        indices = range(1, len(layers)) if direction < 0 else reversed(range(len(layers) - 1))
        for idx in indices:
            if layers[idx].id in self.selected and layers[idx + direction].id not in self.selected:
                layers[idx], layers[idx + direction] = layers[idx + direction], layers[idx]
        self.commit(replace(self.doc, layers=tuple(layers)))

    def may_close(self):
        if self.doc is self.saved:
            return True
        answer = W.QMessageBox.question(
            self,
            "保存绘图",
            "保存当前绘图的更改？",
            W.QMessageBox.Save | W.QMessageBox.Discard | W.QMessageBox.Cancel,
            W.QMessageBox.Save,
        )
        return answer == W.QMessageBox.Discard or (
            answer == W.QMessageBox.Save and self.guard(self.save)
        )

    def reset(self, doc, path):
        if self.job_blocks_edit():
            return
        self.doc = self.saved = doc
        self.path = path
        self.undo_stack.clear()
        self.redo_stack.clear()
        self.selected.clear()
        self.canvas.cancel_drag()
        self.canvas.rasters.clear()
        self.refresh()
        self.canvas.fit()

    def new(self):
        if self.may_close():
            self.reset(Drawing(uuid4().hex), None)

    def reload_plugin_commands(self, plugins):
        contributions = tuple(
            (command, plugin.views[command["open_view"]], plugin)
            for plugin in plugins for command in plugin.commands
            if any(placement["surface"] == "drawing.file" for placement in command["placements"])
        )
        if contributions == self.drawing_plugins:
            return
        for action in self.drawing_plugin_actions:
            self.file_menu.removeAction(action)
            action.deleteLater()
        self.drawing_plugins = contributions
        self.drawing_plugin_actions.clear()
        for command, view, plugin in contributions:
            action = G.QAction(command["label"] + "…", self.file_menu)
            action.triggered.connect(
                lambda checked=False, item=view, owner=plugin: self.guard(lambda: self.open_grid_plugin(item, owner)))
            self.file_menu.insertAction(self.open_action, action)
            self.drawing_plugin_actions.append(action)
        self.refresh_drawing_plugin_actions()

    def refresh_drawing_plugin_actions(self):
        blocked = self.project_open.worker is not None or (
            self.owns_panel and bool(self.panel.close_blocker()))
        for action in self.drawing_plugin_actions:
            action.setEnabled(not blocked)

    def open_grid_plugin(self, view, plugin=None):
        if self.project_open.worker is not None or self.job_blocks_edit():
            return
        if plugin and plugin.options:
            settings = self.host.plugin_library.catalog.options_for(plugin)
            params = {**view["parameters"], **{key: value for key, value in settings.items()
                                               if key in view["parameters"]}}
            view = {**view, "parameters": params}
        dialog = LineGridDialog(self, view)
        try:
            if dialog.exec() != W.QDialog.DialogCode.Accepted or dialog.grid is None:
                return
            grid = dialog.grid
        finally:
            dialog.deleteLater()
        if self.job_blocks_edit() or not self.may_close():
            return
        folder = C.QStandardPaths.writableLocation(C.QStandardPaths.StandardLocation.DocumentsLocation)
        suggested = Path(folder or self.host.workspace) / "横线测量.inkdraw"
        save = W.QFileDialog(self, "保存测量绘图", str(suggested), "InkStruct 绘图 (*.inkdraw)")
        save.setAcceptMode(W.QFileDialog.AcceptMode.AcceptSave)
        save.setDefaultSuffix("inkdraw")
        try:
            if save.exec() != W.QDialog.DialogCode.Accepted or self.job_blocks_edit():
                return
            path = Path(save.selectedFiles()[0])
        finally:
            save.deleteLater()
        document = grid.drawing(view["title"])
        document.snapshot()
        document.save(path)
        self.reset(Drawing.load(path), path)
        self.status.setText(f"已生成 {grid.groups} 组 · {grid.total_lines} 条 · 每页落笔 {grid.distance_mm / 1000:g} m")

    def open(self):
        name, _ = W.QFileDialog.getOpenFileName(self, "打开绘图", "", "InkStruct 绘图 (*.inkdraw)")
        if name:
            self.request_open_path(name)

    def request_open_path(self, path):
        if self.project_open.worker is not None or self.job_blocks_edit() or not self.may_close():
            return False
        path = Path(path)
        return self.project_open.start(path, Drawing.load, lambda doc: self.reset(doc, path),
                                       lambda error: self.status.setText("无法打开绘图 · " + error))

    def save(self, choose=False):
        path = self.path
        if not path or choose:
            name, _ = W.QFileDialog.getSaveFileName(
                self, "保存绘图", str(path or "未命名绘图.inkdraw"), "InkStruct 绘图 (*.inkdraw)"
            )
            if not name:
                return False
            path = Path(name)
        self.doc.save(path)
        self.saved, self.path = self.doc, path
        self.refresh()
        return True

    def export(self):
        page = plan_from_snapshot(self.doc.snapshot()).pages[0]
        name, _ = W.QFileDialog.getSaveFileName(self, "导出单线 SVG", "绘图.svg", "SVG (*.svg)")
        if name:
            write_atomic(name, page_svg(page).encode())
            self.status.setText(f"已导出 {len(page.strokes)} 笔 · {name}")

    def extract(self):
        if not self.store.ready:
            if (
                W.QMessageBox.question(
                    self, "图片提线", "图片提线需要可选模型。打开资源设置以下载或从本机导入？"
                )
                == W.QMessageBox.Yes
            ):
                self.host.open_settings(category="resources")
            return
        if self.tasks.worker:
            raise ValueError("请等待当前模型操作完成")
        layer = next(i for i in self.doc.layers if i.id in self.selected)
        dlg = Extraction(self, layer)
        try:
            if dlg.exec() == W.QDialog.Accepted and dlg.result:
                result = Layer.read(dlg.result, (self.doc.width, self.doc.height))
                result = replace(
                    result, name=layer.name + " · 单线", x=layer.x, y=layer.y, w=layer.w, h=layer.h, angle=layer.angle
                )
                self.commit(replace(self.doc, layers=(result,) + self.doc.layers), {result.id})
        finally:
            dlg.deleteLater()

    def sync_drawing_snapshot(self):
        doc = self.doc
        key = (doc.id, doc.width, doc.height, doc.pen,
               tuple((i.id, i.data, i.x, i.y, i.w, i.h, i.angle) for i in doc.layers
                     if i.vector and i.writable))
        if self.snapshot_key != key:
            self.canvas.snapshot = doc.scene_snapshot()
            self.snapshot_key = key
        panel = self.panel
        if not panel.candidate or panel.candidate[0] is not self.canvas.snapshot:
            panel.candidate = self.canvas.snapshot, 0
            panel.candidate_template = None
            panel.refresh_document()
            panel.marker_context_changed.emit()

    def sync_workspace(self, index):
        if self.panel is None:
            return
        tabs, editor, panel = self.host.tabs, self.host.editor, self.panel
        if tabs.currentWidget() not in (self, editor):
            return
        entering = tabs.currentWidget() is self
        if entering == self.owns_panel:
            return
        if reason := panel.close_blocker():
            if self.owns_panel:
                tabs.setCurrentWidget(self)
                self.right_tabs.setCurrentWidget(self.machine_scroll)
                self.status.setText(reason)
            else:
                tabs.setCurrentWidget(editor)
                editor.machine_dock.show()
                editor.machine_dock.raise_()
                panel.message(reason)
            return
        self.owns_panel = entering
        if entering:
            prior = panel.candidate
            panel.layout_document = ((prior[0], prior[1], True, panel.candidate_template)
                                     if prior else (None, 0, False, None))
            self.sync_drawing_snapshot()
            self.machine_scroll.setWidget(panel)
            self.machine_message(panel.report.text())
        else:
            self.machine_status.hide()
            self.machine_scroll.takeWidget()
            restore = panel.layout_document
            del panel.layout_document
            panel.set_document(*restore)
            editor.machine_dock.setWidget(panel)
            panel.refresh_document()
        panel.show()
        panel.marker_context_changed.emit()
