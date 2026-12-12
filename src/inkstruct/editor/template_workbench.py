"""Three-pane template GUI over the existing immutable template draft operations."""

from dataclasses import replace
from uuid import uuid4

from PySide6 import QtCore, QtGui, QtWidgets

from ..document.flow_template import NamedField, PageLayout, PaperGrid, TextFrame
from ..document.template import Region
from ..document.template_authoring import parse_template, template_json


class FieldDeclarationDialog(QtWidgets.QDialog):
    def __init__(self, field, parent=None):
        super().__init__(parent)
        self.original = field
        self.setWindowTitle("字段声明 · 不填写文档内容")
        form = QtWidgets.QFormLayout(self)
        self.label = QtWidgets.QLineEdit(field.label)
        form.addRow("显示名称", self.label)
        self.kind = QtWidgets.QComboBox()
        for title, key in [
            ("Markdown", "markdown"),
            ("文本", "text"),
            ("数值", "number"),
            ("日期", "date"),
        ]:
            self.kind.addItem(title, key)
        self.kind.setCurrentIndex(self.kind.findData(field.value_type))
        form.addRow("内容类型", self.kind)
        self.required = QtWidgets.QCheckBox("必填")
        self.required.setChecked(field.required)
        form.addRow(self.required)
        identity = QtWidgets.QLabel(
            "稳定标识：" + field.field_id + "\n改显示名不改标识，也不自动推断正文对应。"
        )
        identity.setTextFormat(QtCore.Qt.PlainText)
        form.addRow(identity)
        self.error = QtWidgets.QLabel()
        self.error.setWordWrap(True)
        form.addRow(self.error)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def configuration(self):
        return replace(
            self.original,
            label=self.label.text(),
            value_type=self.kind.currentData(),
            required=self.required.isChecked(),
        )

    def accept(self):
        try:
            self.configuration()
        except (ValueError, TypeError) as error:
            self.error.setText(str(error))
            return
        super().accept()


class PageTree(QtWidgets.QTreeWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setHeaderHidden(True)
        self.setDragDropMode(QtWidgets.QAbstractItemView.InternalMove)
        self.setDefaultDropAction(QtCore.Qt.MoveAction)

    def dropEvent(self, event):
        target = self.itemAt(event.position().toPoint())
        source = self.owner.tree_data()
        if not source or target is None:
            event.ignore()
            return
        _, key, index = source
        data = target.data(0, QtCore.Qt.UserRole)
        if key == "unused" or (data != key and (not isinstance(data, tuple) or data[1] != key)):
            event.ignore()
            return
        if data == key:
            destination = 0
        else:
            destination = data[2] + (self.dropIndicatorPosition() == self.DropIndicatorPosition.BelowItem)
            destination -= index < destination
        if self.owner.tree_move(destination - index):
            event.acceptProposedAction()
        else:
            event.ignore()


def interactive_canvas(owner):
    from .flow_template_designer import FlowCanvas

    class Canvas(FlowCanvas):
        HANDLE_SIZE = 8
        HANDLE_HIT_SIZE = 16

        def __init__(self):
            super().__init__(owner)
            self.setFocusPolicy(QtCore.Qt.StrongFocus)
            self.setMouseTracking(True)
            self.start = self.original = self.ghost = None
            self.preview_frame = None
            self.resize_drag = False

        @property
        def template(self):
            return owner.template

        def paper_rect(self):
            scale = self.paper_scale()
            return QtCore.QRectF(10, 10, self.template.width_mm * scale, self.template.height_mm * scale)

        def to_widget(self, point):
            scale = self.paper_scale()
            return QtCore.QPointF(10 + point.x() * scale, 10 + point.y() * scale)

        def to_mm(self, point):
            return self.millimeters(point)

        def cancel_gesture(self):
            self.start = self.original = self.ghost = self.preview_frame = None
            self.resize_drag = False
            self.update()

        def millimeters(self, pos):
            scale = self.paper_scale()
            return QtCore.QPointF((pos.x() - 10) / scale, (pos.y() - 10) / scale)

        def handle(self, rect, size):
            scale = self.paper_scale()
            return QtCore.QRectF(10 + rect.right() * scale - size / 2,
                                 10 + rect.bottom() * scale - size / 2, size, size)

        def handle_at(self, pos):
            frame = owner.selected_frame()
            if owner.template.kind == 'custom' and not owner.draw_role and frame:
                r = frame.region
                rect = QtCore.QRectF(r.x_mm, r.y_mm, r.width_mm, r.height_mm)
                if self.handle(rect, self.HANDLE_HIT_SIZE).contains(pos):
                    return frame
            return None

        def display_frame(self, frame):
            if self.preview_frame is not None and frame.frame_id == self.preview_frame.frame_id:
                return self.preview_frame
            return frame

        def mousePressEvent(self, event):
            if (
                event.button() != QtCore.Qt.LeftButton
                or owner.template.kind != "custom"
                or not owner.flush()
            ):
                return
            self.setFocus()
            self.start = self.millimeters(event.position())
            if owner.draw_role:
                self.original = None
                return
            selected = self.handle_at(event.position())
            self.resize_drag = selected is not None
            if not selected:
                for frame in reversed(owner.current_layout().frames):
                    r = frame.region
                    if QtCore.QRectF(r.x_mm, r.y_mm, r.width_mm, r.height_mm).contains(self.start):
                        selected = frame
                        break
            owner.select_frame(selected.frame_id if selected else None)
            self.original = selected

        def mouseMoveEvent(self, event):
            if self.start is None:
                if self.handle_at(event.position()):
                    self.setCursor(QtCore.Qt.CursorShape.SizeFDiagCursor)
                else:
                    self.unsetCursor()
                return
            point = self.millimeters(event.position())
            if owner.draw_role:
                self.ghost = QtCore.QRectF(self.start, point).normalized()
            elif self.original:
                frame = self.original
                r, grid = frame.region, frame.paper_grid
                dx, dy = point.x() - self.start.x(), point.y() - self.start.y()
                if self.resize_drag:
                    # Keep at least the first paper line. Existing paper lines
                    # retain their positions when the bottom edge is dragged.
                    half_cell = grid.cell_height(r.height_mm) / 2 if grid and grid.columns else 0
                    height = max(round(max(0.1, r.height_mm + dy), 3), grid.first_mm + half_cell if grid else 0)
                    region = replace(r, width_mm=round(max(0.1, r.width_mm + dx), 3), height_mm=height)
                    if grid and height < grid.last_mm + half_cell:
                        baselines = [b for b in grid.baselines() if b + half_cell <= height + 1e-9]
                        grid = replace(grid, last_mm=baselines[-1], rows=len(baselines))
                else:
                    region = replace(r, x_mm=round(r.x_mm + dx, 3), y_mm=round(r.y_mm + dy, 3))
                self.preview_frame = replace(frame, region=region, paper_grid=grid)
                self.ghost = QtCore.QRectF(region.x_mm, region.y_mm, region.width_mm, region.height_mm)
            self.update()

        def mouseReleaseEvent(self, event):
            rect, frame = self.ghost, self.preview_frame
            self.start = self.ghost = None
            self.preview_frame = None
            if rect:
                values = [round(v, 3) for v in (rect.x(), rect.y(), rect.width(), rect.height())]
                if owner.draw_role:
                    role = owner.draw_role
                    owner.draw_role = None
                    owner.guard(lambda: owner.create_frame(role, values))
                elif frame:
                    owner.guard(lambda: owner.replace_frame(frame))
            self.original = None
            self.resize_drag = False
            if self.handle_at(event.position()):
                self.setCursor(QtCore.Qt.CursorShape.SizeFDiagCursor)
            else:
                self.unsetCursor()
            self.update()

        def keyPressEvent(self, event):
            if event.key() == QtCore.Qt.Key_Delete:
                owner.guard(owner.delete_selected_frame)
                return
            super().keyPressEvent(event)

        def paintEvent(self, event):
            super().paintEvent(event)
            frame = owner.selected_frame()
            rect = self.ghost
            if rect is None and frame:
                r = frame.region
                rect = QtCore.QRectF(r.x_mm, r.y_mm, r.width_mm, r.height_mm)
            if rect:
                painter = QtGui.QPainter(self)
                scale = self.paper_scale()
                painter.setPen(QtGui.QPen(QtGui.QColor("#1d4ed8"), 1))
                painter.drawRect(QtCore.QRectF(10 + rect.x() * scale, 10 + rect.y() * scale,
                                               rect.width() * scale, rect.height() * scale))
                if frame and not owner.draw_role:
                    painter.fillRect(self.handle(rect, self.HANDLE_SIZE), QtGui.QColor("#1d4ed8"))
                if self.resize_drag and self.preview_frame and self.preview_frame.paper_grid:
                    corner = self.handle(rect, self.HANDLE_SIZE).topLeft()
                    painter.drawText(QtCore.QRectF(corner.x() - 80, corner.y() - 21, 76, 18),
                                     QtCore.Qt.AlignmentFlag.AlignRight,
                                     f"{self.preview_frame.paper_grid.rows} 行")

    return Canvas()


class WorkbenchUI:
    def __init__(self, template=None, parent=None, *, editor=None, document_mode=True,
                 save_revision=None, initial_blank=None, create_mode=False):
        self.ui_ready = False
        self.ui_loading = False
        self.selected_frame_id = None
        self.draw_role = None
        self.page_selection = None
        self.pending_marks = {}
        self.defer_marks = False
        self.initial_template = template
        self.initial_blank = initial_blank
        self.editor_context = editor
        self.document_mode = document_mode
        self.save_revision = save_revision
        self.create_mode = create_mode
        self.saved_revision = None
        super().__init__(template, parent)
        self.setWindowTitle(
            "模板工作台 · 当前文档版式" if document_mode else
            "模板工作台 · 编辑现有模板" if save_revision is not None else "模板工作台 · 新建模板" if create_mode else "模板工作台 · 可复用模板副本"
        )
        # Retire the old tabbed forms but retain their draft commands for compatibility.
        self.tabs.hide()
        old = self.layout()
        footer = old.itemAt(old.count() - 1).layout()
        for i in range(footer.count()):
            if footer.itemAt(i).widget():
                footer.itemAt(i).widget().hide()
        root = QtWidgets.QWidget()
        col = QtWidgets.QVBoxLayout(root)
        heading = QtWidgets.QHBoxLayout()
        heading.addWidget(QtWidgets.QLabel("模板名称"))
        heading.addWidget(self.name, 1)
        self.name.editingFinished.connect(self.flush)
        for title, callback in [
            ("撤销", lambda: self.history(False)),
            ("重做", lambda: self.history(True)),
            ("试排当前文档" if editor else "示例预览", self.trial),
        ]:
            b = QtWidgets.QPushButton(title)
            b.clicked.connect(callback)
            heading.addWidget(b)
        more = QtWidgets.QToolButton()
        more.setText("更多操作")
        more.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        menu = QtWidgets.QMenu(more)
        if self.template.kind == "custom":
            menu.addAction("纸张与页序…", self.organize_pages)
            menu.addAction("重新识别本页…", self.detect_current)
            menu.addAction("设置纸面原点…", self.edit_paper_mark)
        menu.addAction("高级 JSON…", self.edit_json)
        if save_revision is None and not create_mode:
            menu.addAction("另存为新模板…", self.save)
        menu.addAction("导出 JSON…", self.export_json)
        menu.addAction(
            "复制全部字段骨架",
            lambda: QtWidgets.QApplication.clipboard().setText(self.template.skeleton()),
        )
        more.setMenu(menu)
        heading.addWidget(more)
        col.addLayout(heading)
        self.scope_label = QtWidgets.QLabel(
            "修改本份文档的页面版式，确认后可撤销。"
            if document_mode
            else "保存修改会更新当前模板。另存为新模板会创建独立副本。"
            if save_revision is not None
            else "保存到模板库即可使用。需要单独的 JSON 文件时，请选择「另存文件并入库…」。" if create_mode
            else "编辑模板副本，另存新文件；不改变当前文档和全局默认。"
        )
        self.scope_label.setProperty("inkRole", "hint")
        self.scope_label.setWordWrap(True)
        if self.template.migration:
            self.scope_label.setText(
                self.scope_label.text()
                + "\n迁移副本会复制页面版式，保留原正文与绑定。请核对锚点、倍率和页面策略。"
            )
        col.addWidget(self.scope_label)
        self.splitter = QtWidgets.QSplitter()
        col.addWidget(self.splitter, 1)
        left = QtWidgets.QWidget()
        left_col = QtWidgets.QVBoxLayout(left)
        left_col.addWidget(QtWidgets.QLabel("页面组织"))
        self.page_tree = PageTree(self)
        self.page_tree.currentItemChanged.connect(self.tree_selected)
        left_col.addWidget(self.page_tree, 1)
        row = QtWidgets.QHBoxLayout()
        self.page_moves = []
        for title, direction in [("上移", -1), ("下移", 1)]:
            b = QtWidgets.QPushButton(title)
            b.clicked.connect(lambda checked=False, step=direction: self.tree_move(step))
            self.page_moves.append(b)
            row.addWidget(b)
        left_col.addLayout(row)
        self.remove_reference = QtWidgets.QPushButton("从此页组移除")
        self.remove_reference.clicked.connect(self.tree_remove)
        left_col.addWidget(self.remove_reference)
        self.join_spare = QtWidgets.QPushButton("加入页组…")
        self.join_spare.clicked.connect(self.join_selected_layout)
        left_col.addWidget(self.join_spare)
        self.delete_spare = QtWidgets.QPushButton("删除备用版式")
        self.delete_spare.clicked.connect(self.tree_remove)
        left_col.addWidget(self.delete_spare)
        add = QtWidgets.QToolButton()
        add.setText("添加页面版式…")
        add.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        menu = QtWidgets.QMenu(add)
        menu.addAction("新增空白版式", self.new_layout)
        menu.addAction("引用现有页面版式", self.reference_layout)
        menu.addAction("复制为独立页面版式", self.duplicate_layout)
        menu.addAction("导入 PDF 页面…", self.import_pdf)
        add.setMenu(menu)
        left_col.addWidget(add)
        self.finish.setParent(left)
        self.finish.toggled.disconnect()
        self.finish.toggled.connect(self.finish_changed)
        self.finish.setToolTip("勾选后，即使正文已经结束，仍会生成本轮循环页组中剩余的页面。")
        left_col.addWidget(self.finish)
        self.loop_info = QtWidgets.QLabel("循环组末尾返回本组第一张页面版式。勾选末尾补齐后，正文结束仍生成本轮剩余页面。")
        self.loop_info.setWordWrap(True)
        left_col.addWidget(self.loop_info)
        self.splitter.addWidget(left)
        center = QtWidgets.QWidget()
        center_col = QtWidgets.QVBoxLayout(center)
        self.layout_heading = QtWidgets.QLabel()
        self.layout_heading.setTextFormat(QtCore.Qt.PlainText)
        center_col.addWidget(self.layout_heading)
        tools = QtWidgets.QHBoxLayout()
        for title, role in [
            ("选择", None),
            ("正文框", "body"),
            ("字段框", "field"),
            ("页码", "page_number"),
        ]:
            b = QtWidgets.QPushButton(title)
            b.clicked.connect(lambda checked=False, role=role: self.start_draw(role))
            tools.addWidget(b)
        center_col.addLayout(tools)
        self.interactive = interactive_canvas(self)
        self.interactive.setMinimumSize(20, 20)
        from .template_viewport import TemplateViewport
        self.canvas_view = TemplateViewport(self.interactive)
        center_col.addWidget(self.canvas_view, 1)
        zoom_bar = QtWidgets.QHBoxLayout()
        zoom_bar.addStretch()
        self.canvas_zoom = QtWidgets.QLabel("100%")
        self.canvas_view.zoom_changed.connect(lambda value: self.canvas_zoom.setText(f"{value:.0%}"))
        for label, name, fn in (
            ("−", "缩小", lambda: self.canvas_view.set_zoom(self.canvas_view.zoom / 1.2)),
            ("＋", "放大", lambda: self.canvas_view.set_zoom(self.canvas_view.zoom * 1.2)),
            ("适合页面", "适合页面", self.canvas_view.fit_page),
        ):
            if name == "放大":
                zoom_bar.addWidget(self.canvas_zoom)
            control = QtWidgets.QPushButton(label)
            control.setAccessibleName(name)
            control.setToolTip(name + ("（Ctrl＋滚轮）" if label != "适合页面" else ""))
            control.clicked.connect(fn)
            zoom_bar.addWidget(control)
        center_col.addLayout(zoom_bar)
        self.canvas = self.interactive
        self.hint = QtWidgets.QLabel("点击选择；拖动移动；右下角拖动调整尺寸。正文按编号连接。")
        self.hint.setWordWrap(True)
        center_col.addWidget(self.hint)
        self.splitter.addWidget(center)
        self.property_tabs = QtWidgets.QTabWidget()
        properties = QtWidgets.QWidget()
        self.property_form = QtWidgets.QVBoxLayout(properties)
        self.paper_box = QtWidgets.QGroupBox("纸张与页面版式")
        paper_form = QtWidgets.QFormLayout(self.paper_box)
        self.paper_form = paper_form
        for key, title in [
            ("width", "纸张宽度"),
            ("height", "纸张高度"),
            ("top", "上边距"),
            ("right", "右边距"),
            ("bottom", "下边距"),
            ("left", "左边距"),
        ]:
            paper_form.addRow(title, self.paper[key])
            self.paper[key].editingFinished.connect(self.flush)
        self.margin_rows = [self.paper[k] for k in ("top", "right", "bottom", "left")]
        self.mode_choice = QtWidgets.QComboBox()
        self.mode_choice.addItem("预印纸", "preprinted")
        self.mode_choice.addItem("空白纸", "blank")
        self.mode_choice.setToolTip("预印纸的背景仅参考；空白纸绘制明确配置的框线。")
        paper_form.addRow("用纸方式", self.mode_choice)
        self.mode_choice.currentIndexChanged.connect(self.flush)
        self.offset_controls = {}
        for key, title in [("offset_x_mm", "横向校准"), ("offset_y_mm", "纵向校准")]:
            c = QtWidgets.QDoubleSpinBox()
            c.setRange(-2000, 2000)
            c.setDecimals(4)
            c.setSuffix(" mm")
            c.editingFinished.connect(self.flush)
            self.offset_controls[key] = c
            paper_form.addRow(title, c)
        self.property_form.addWidget(self.paper_box)
        self.layout_box = QtWidgets.QGroupBox("当前页面版式")
        layout_form = QtWidgets.QVBoxLayout(self.layout_box)
        self.layout_label = QtWidgets.QLineEdit()
        self.layout_label.setPlaceholderText("页面版式名称")
        self.layout_label.editingFinished.connect(self.flush)
        layout_form.addWidget(self.layout_label)
        for title, callback in [
            ("选择图片背景…", self.import_image),
            ("清除背景", lambda: self.guard(lambda: self.update_layout(background=None))),
        ]:
            b = QtWidgets.QPushButton(title)
            b.clicked.connect(callback)
            layout_form.addWidget(b)
        self.property_form.addWidget(self.layout_box)
        self.frame_box = QtWidgets.QGroupBox("所选文本框")
        frame_form = QtWidgets.QFormLayout(self.frame_box)
        self.frame_form = frame_form
        self.frame_name = QtWidgets.QLineEdit()
        self.frame_name.editingFinished.connect(self.flush)
        frame_form.addRow("框名称", self.frame_name)
        self.frame_order = QtWidgets.QSpinBox()
        self.frame_order.setRange(1, 1000)
        self.frame_order.editingFinished.connect(self.flush)
        frame_form.addRow("正文顺序", self.frame_order)
        self.frame_flow = QtWidgets.QComboBox()
        self.frame_flow.addItem("按内容排版（默认）", "content")
        self.frame_flow.addItem("横线正文", "paper")
        self.frame_flow.addItem("方格正文", "cells")
        self.frame_flow.setToolTip("在设计预览中用蓝色虚线标出纸面基线。使用原字号，较高内容会占用多格。")
        self.frame_flow.currentIndexChanged.connect(self.frame_flow_changed)
        frame_form.addRow("排版方式", self.frame_flow)
        self.grid_first, self.grid_last = (QtWidgets.QDoubleSpinBox() for _ in range(2))
        for label, control in (("首行基线（距框顶）", self.grid_first), ("末行基线（距框顶）", self.grid_last)):
            control.setRange(0, 2000)
            control.setDecimals(4)
            control.setSuffix(" mm")
            control.editingFinished.connect(self.flush)
            frame_form.addRow(label, control)
        self.grid_rows = QtWidgets.QSpinBox()
        self.grid_rows.setRange(1, 1000)
        self.grid_rows.valueChanged.connect(self.update_grid_rows)
        self.grid_rows.editingFinished.connect(self.flush)
        frame_form.addRow("可用行数", self.grid_rows)
        self.grid_columns = QtWidgets.QSpinBox()
        self.grid_columns.setRange(1, 1000)
        self.grid_columns.editingFinished.connect(self.flush)
        frame_form.addRow("每行格数", self.grid_columns)
        self.grid_pitch = QtWidgets.QLabel()
        frame_form.addRow("行格间距", self.grid_pitch)
        self.new_field_button = QtWidgets.QPushButton("复用已有字段…")
        self.new_field_button.clicked.connect(self.reuse_field)
        frame_form.addRow(self.new_field_button)
        self.geometry_controls = {}
        for key, title in [
            ("x_mm", "左边位置"),
            ("y_mm", "上边位置"),
            ("width_mm", "宽度"),
            ("height_mm", "高度"),
        ]:
            c = QtWidgets.QDoubleSpinBox()
            c.setRange(0 if key in {"x_mm", "y_mm"} else 0.001, 2000)
            c.setDecimals(4)
            c.setSuffix(" mm")
            c.editingFinished.connect(self.flush)
            frame_form.addRow(title, c)
            self.geometry_controls[key] = c
        self.frame_list = QtWidgets.QListWidget()
        self.frame_list.setMaximumHeight(100)
        self.frame_list.currentRowChanged.connect(self.frame_list_selected)
        self.property_form.addWidget(self.frame_list)
        self.property_form.addWidget(self.frame_box)
        self.convert_button = QtWidgets.QPushButton()
        self.convert_button.clicked.connect(self.convert_frame)
        self.property_form.addWidget(self.convert_button)
        delete = QtWidgets.QPushButton("删除所选框")
        self.delete_frame_button = delete
        delete.clicked.connect(lambda: self.guard(self.delete_selected_frame))
        tools.addWidget(delete)
        for widget in (self.frame_list, self.canvas):
            remove = QtGui.QShortcut(QtGui.QKeySequence.StandardKey.Delete, widget)
            remove.setContext(QtCore.Qt.WidgetWithChildrenShortcut)
            remove.activated.connect(delete.click)
        self.property_form.addStretch()
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(properties)
        self.property_scroll = scroll
        self.property_tabs.addTab(scroll, "属性")
        declarations = QtWidgets.QWidget()
        declarations_col = QtWidgets.QVBoxLayout(declarations)
        declarations_col.addWidget(QtWidgets.QLabel("声明字段；文档内容在主界面填写。"))
        self.field_list = QtWidgets.QListWidget()
        declarations_col.addWidget(self.field_list)
        for title, callback in [
            ("新增字段声明…", lambda: self.declare_field(True)),
            ("编辑声明", lambda: self.declare_field(False)),
            ("删除字段", self.delete_declaration),
            ("复制字段写法", self.copy_declaration),
        ]:
            b = QtWidgets.QPushButton(title)
            b.clicked.connect(callback)
            declarations_col.addWidget(b)
        self.property_tabs.addTab(declarations, "字段声明")
        self.property_tabs.setMinimumWidth(340)
        self.splitter.addWidget(self.property_tabs)
        self.splitter.setSizes([240, 580, 290])
        self.template_status = QtWidgets.QLabel()
        self.template_status.setWordWrap(True)
        col.addWidget(self.template_status)
        self.error.setParent(root)
        col.addWidget(self.error)
        bottom = QtWidgets.QHBoxLayout()
        bottom.addStretch()
        cancel = QtWidgets.QPushButton("取消")
        cancel.clicked.connect(self.reject)
        bottom.addWidget(cancel)
        if save_revision is not None or create_mode:
            save_as = QtWidgets.QPushButton("另存文件并入库…" if create_mode else "另存为新模板…")
            save_as.clicked.connect(self.save)
            bottom.addWidget(save_as)
        self.confirm = QtWidgets.QPushButton(
            "应用到当前文档" if document_mode else "保存修改" if save_revision is not None
            else "保存到模板库" if create_mode else "另存为新模板…"
        )
        self.confirm.setProperty("inkRole", "primary")
        self.confirm.clicked.connect(self.accept)
        bottom.addWidget(self.confirm)
        col.addLayout(bottom)
        old.addWidget(root, 1)
        self.ui_root, self.left_panel, self.center_tools = root, left, tools
        self.ui_ready = True
        for button in self.ui_root.findChildren(QtWidgets.QPushButton):
            button.setAutoDefault(False)
        self.refresh()

    def finish_changed(self, value):
        if not self.ui_loading and self.flush():
            self.commit(replace(self.template, finish_cycle=value))

    def organize_pages(self):
        from .template_creation import create_custom_template
        if self.flush():
            candidate = create_custom_template(self, self.template)
            if candidate:
                self.commit(candidate)

    def detect_current(self):
        from .template_creation import fill_layout
        page = self.current_layout()
        if not self.flush() or not page or not page.background:
            self.error.setText("请选择有底图的页面。")
            return
        if QtWidgets.QMessageBox.question(self, "重新识别本页",
                "替换本页的正文框和字段框？可以撤销。") != QtWidgets.QMessageBox.Yes:
            return
        def detect():
            current = self.current_layout()
            frames, fields = fill_layout(current, self.template.width_mm, self.template.height_mm)
            # Reuse the declaration of an unchanged caption so existing values still bind.
            old = {}
            declarations = {f.field_id: f for f in self.template.fields}
            for frame in current.frames:
                if frame.role == "field":
                    old.setdefault(declarations[frame.field_id].label, []).append(frame.field_id)
            ids = {}
            for field in fields:
                if old.get(field.label):
                    ids[field.field_id] = old[field.label].pop(0)
            frames = tuple(replace(f, field_id=ids[f.field_id]) if f.field_id in ids else f for f in frames)
            frames += tuple(f for f in current.frames if f.role == "page_number")
            added = tuple(f for f in fields if f.field_id not in ids)
            layouts = tuple(replace(p, frames=frames) if p == current else p for p in self.template.layouts)
            self.selected_frame_id = None
            self.commit(replace(self.template, layouts=layouts, fields=(*self.template.fields, *added)))
        self.guard(detect)

    def convert_frame(self):
        if not self.flush():
            return
        page, frame = self.current_layout(), self.selected_frame()
        if not frame or frame.role not in {"body", "field"}:
            return
        fields = self.template.fields
        if frame.role == "body":
            field = self.ask_field(NamedField("field_" + uuid4().hex[:12], "新字段"))
            if not field:
                return
            updated = replace(frame, label=field.label, role="field", field_id=field.field_id, paper_grid=None)
            fields = (*fields, field)
        else:
            updated = replace(frame, label="正文框", role="body", field_id="",
                              order=max((f.order for f in page.body_frames), default=0)+1)
        def apply():
            frames = tuple(updated if f == frame else f for f in page.frames)
            layouts = tuple(replace(p, frames=frames) if p == page else p for p in self.template.layouts)
            self.commit(replace(self.template, fields=fields, layouts=layouts))
        self.guard(apply)

    def edit_paper_mark(self):
        from .template_marks import choose_mark
        if self.flush():
            choose_mark(self)

    def save_marks(self, template):
        from .template_marks import save_marks
        save_marks(self, template)

    def import_pdf(self):
        if self.flush():
            super().import_pdf()

    def commit(self, template):
        if self.initial_blank is not None and any(
            p.layout_id == self.initial_blank.layout_id and p != self.initial_blank
            for p in getattr(template, "layouts", ())
        ):
            self.initial_blank = None
        super().commit(template)

    def import_image(self):
        if self.flush():
            super().import_image()

    def guard(self, call):
        if not self.ui_ready or self.flush():
            super().guard(call)

    def refresh(self):
        self.ui_loading = True
        super().refresh()
        if not self.ui_ready:
            self.ui_loading = False
            return
        t = self.template
        layout = self.current_layout()
        chosen = layout.layout_id if layout else None
        spare = next((self.page_tree.topLevelItem(i) for i in range(self.page_tree.topLevelItemCount())
                      if self.page_tree.topLevelItem(i).data(0, QtCore.Qt.UserRole) == "unused"), None)
        spare_expanded = spare is not None and spare.isExpanded()
        self.page_tree.clear()
        used = (*t.start_pages, *t.loop_pages)
        by_id = {p.layout_id: p for p in t.layouts}
        fallback = selected = None
        for key, title, ids in [
            ("start_pages", "起始页组 · 顺序出现一次", t.start_pages),
            ("loop_pages", "循环页组 · 顺序循环", t.loop_pages),
            (
                "unused",
                "备用版式（未加入页组）",
                tuple(p.layout_id for p in t.layouts if p.layout_id not in used),
            ),
        ]:
            if not ids:
                continue
            group = QtWidgets.QTreeWidgetItem([title])
            group.setData(0, QtCore.Qt.UserRole, key)
            group.setFlags(group.flags() & ~QtCore.Qt.ItemIsDragEnabled)
            self.page_tree.addTopLevelItem(group)
            for index, identity in enumerate(ids):
                p = by_id[identity]
                count = used.count(identity)
                item = QtWidgets.QTreeWidgetItem(
                    [p.label + (f" · 共用 {count} 处" if count > 1 else "")]
                )
                data = (identity, key, index)
                item.setData(0, QtCore.Qt.UserRole, data)
                item.setFlags(
                    (item.flags() | QtCore.Qt.ItemIsDragEnabled) & ~QtCore.Qt.ItemIsDropEnabled
                )
                group.addChild(item)
                if data == self.page_selection:
                    selected = item
                if fallback is None and identity == chosen:
                    fallback = item
            group.setExpanded(key != "unused" or spare_expanded)
        item = selected or fallback
        self.page_tree.setCurrentItem(item)
        self.page_selection = self.tree_data()
        if item:
            item.parent().setExpanded(True)
            self.select_layout_id(self.page_selection[0])
            layout = self.current_layout()
        self.update_page_actions()
        self.finish.setVisible(bool(t.loop_pages))
        if t.kind == "custom":
            self.loop_info.setText("循环组末尾返回组内第一页。" if t.loop_pages else
                                   f"固定 {len(t.start_pages)} 页，写满后结束。")
        self.left_panel.setVisible(t.kind == "custom")
        self.property_tabs.setTabVisible(1, t.kind == "custom")
        self.layout_box.setVisible(t.kind == "custom")
        self.frame_list.setVisible(t.kind == "custom")
        for i in range(self.center_tools.count()):
            self.center_tools.itemAt(i).widget().setVisible(t.kind == "custom")
        self.layout_heading.setText(
            (
                "重复单页 · 正文自动分页"
                if t.kind == "simple"
                else f"页面版式：{layout.label} · 修改影响全部引用"
            )
            if layout
            else ""
        )
        self.layout_label.setText(layout.label if layout else "")
        self.layout_initial = self.layout_label.text()
        self.mode_choice.setCurrentIndex(self.mode_choice.findData(t.mode))
        self.paper_initial = {k: c.value() for k, c in self.paper.items()}
        self.offset_initial = {}
        for k, c in self.offset_controls.items():
            c.setValue(getattr(t, k))
            self.offset_initial[k] = c.value()
        self.frame_list.clear()
        if layout:
            for f in layout.frames:
                self.frame_list.addItem(
                    (
                        f"{f.order}. 正文 · "
                        if f.role == "body"
                        else "字段 · "
                        if f.role == "field"
                        else "页码 · "
                    )
                    + f.label
                )
        self.field_list.clear()
        for f in t.fields:
            self.field_list.addItem(f.label + (" *" if f.required else "") + f" · {f.field_id}")
        self.update_frame_controls()
        self.template_status.setText("页面版式结构有效。实际内容、字形与越框问题可通过试排检查。")
        self.hint.setText(
            "简单模板只设置纸张与边距。预览采用当前排版样式；字号、行距仍由排版设置管理。"
            if t.kind == "simple"
            else "点击选择；拖动移动；右下角拖动调整尺寸。正文按编号连接。"
        )
        self.ui_loading = False
        self.canvas.view_changed.emit()
        self.canvas.update()

    def selected_frame(self):
        p = self.current_layout()
        return (
            next((f for f in p.frames if f.frame_id == self.selected_frame_id), None) if p else None
        )

    def update_frame_controls(self):
        frame = self.selected_frame()
        self.convert_button.setVisible(bool(frame and frame.role in {"field", "body"}))
        self.convert_button.setText("改为字段框…" if frame and frame.role == "body" else "改为正文框")
        self.frame_box.setVisible(frame is not None and self.template.kind == "custom")
        self.paper_box.setVisible(frame is None)
        self.layout_box.setVisible(frame is None and self.template.kind == "custom")
        self.delete_frame_button.setEnabled(frame is not None and self.template.kind == "custom")
        for control in self.margin_rows:
            control.setVisible(self.template.kind == "simple")
            self.paper_form.labelForField(control).setVisible(self.template.kind == "simple")
        if frame:
            self.frame_box.setTitle("内容框" if frame.role == "body" else "所选文本框")
            field = next((f for f in self.template.fields if f.field_id == frame.field_id), None)
            self.frame_form.labelForField(self.frame_name).setText("字段名称" if field else "框名称")
            self.frame_name.setText(field.label if field else frame.label)
            self.frame_order.setValue(frame.order)
            for key, c in self.geometry_controls.items():
                c.setValue(getattr(frame.region, key))
            self.geometry_initial = {k: c.value() for k, c in self.geometry_controls.items()}
            self.frame_list.setCurrentRow(
                next(
                    i
                    for i, f in enumerate(self.current_layout().frames)
                    if f.frame_id == frame.frame_id
                )
            )
            self.frame_order.setEnabled(frame.role == "body")
            self.frame_form.setRowVisible(self.frame_flow, frame.role == "body")
            self.frame_flow.setCurrentIndex(2 if frame.paper_grid and frame.paper_grid.columns else 1 if frame.paper_grid else 0)
            height = frame.region.height_mm
            first = min(7, height / 3)
            last = height - min(2, height / 5)
            rows = max(2, round((last - first) / 9) + 1)
            if last - first < .1:
                last, rows = first, 1
            grid = frame.paper_grid
            self.grid_first.setValue(grid.first_mm if grid else first)
            self.grid_last.setValue(grid.last_mm if grid else last)
            self.grid_rows.setValue(grid.rows if grid else rows)
            self.grid_columns.setValue(grid.columns if grid and grid.columns else 20)
            self.grid_initial = self.grid_values()
            self.update_grid_rows()
            self.new_field_button.setVisible(frame.role == "field")

    def grid_values(self):
        first = self.grid_first.value()
        rows = self.grid_rows.value()
        columns = self.grid_columns.value() if self.frame_flow.currentData() == "cells" else 0
        return first, first if rows == 1 else self.grid_last.value(), rows, columns

    def update_grid_rows(self):
        frame = self.selected_frame()
        show = frame is not None and frame.role == "body" and self.frame_flow.currentData() != "content"
        first, last, rows, columns = self.grid_values()
        self.frame_form.setRowVisible(self.grid_columns, show and bool(columns))
        for control, which in ((self.grid_first, "首行"), (self.grid_last, "末行")):
            self.frame_form.labelForField(control).setText(which + ("中心（距框顶）" if columns else "基线（距框顶）"))
        for control in (self.grid_first, self.grid_rows):
            self.frame_form.setRowVisible(control, show)
        for control in (self.grid_last, self.grid_pitch):
            self.frame_form.setRowVisible(control, show and rows > 1)
        if rows > 1:
            self.grid_pitch.setText(f"{(last - first) / (rows - 1):.3f} mm")

    def frame_flow_changed(self):
        if self.ui_ready and not self.ui_loading:
            self.update_grid_rows()
            self.flush()

    def flush(self):
        if not self.ui_ready or self.ui_loading:
            return True
        try:
            t = self.template
            changes = {"name": self.name.text()}
            for k, dest in [("width", "width_mm"), ("height", "height_mm")]:
                if self.paper[k].value() != self.paper_initial[k]:
                    changes[dest] = self.paper[k].value()
            margins = list(t.margins_mm)
            for i, k in enumerate(("top", "right", "bottom", "left")):
                if self.paper[k].value() != self.paper_initial[k]:
                    margins[i] = self.paper[k].value()
            changes["margins_mm"] = tuple(margins)
            changes["mode"] = self.mode_choice.currentData()
            changes.update(
                {
                    k: c.value()
                    for k, c in self.offset_controls.items()
                    if c.value() != self.offset_initial[k]
                }
            )
            p = self.current_layout()
            frame = self.selected_frame()
            if p and t.kind == "custom":
                frames = p.frames
                if frame:
                    values = {
                        k: c.value()
                        for k, c in self.geometry_controls.items()
                        if c.value() != self.geometry_initial[k]
                    }
                    paper_grid = None
                    if frame.role == "body" and self.frame_flow.currentData() != "content":
                        grid_values = self.grid_values()
                        paper_grid = (frame.paper_grid if frame.paper_grid and grid_values == self.grid_initial
                                      else PaperGrid(*grid_values))
                    name = self.frame_name.text().strip()
                    frame_label = name
                    if frame.role == "field":
                        old_field = next(f for f in t.fields if f.field_id == frame.field_id)
                        if name == old_field.label:
                            frame_label = frame.label  # Preserve legacy drafts until explicitly renamed.
                        else:
                            changes["fields"] = tuple(
                                replace(f, label=name) if f.field_id == frame.field_id else f
                                for f in t.fields
                            )
                    updated = replace(
                        frame,
                        label=frame_label,
                        order=self.frame_order.value() if frame.role == "body" else frame.order,
                        region=replace(frame.region, **values),
                        paper_grid=paper_grid,
                    )
                    # A claimed body number swaps with its previous occupant.
                    # Update both in the same draft so the uniqueness invariant holds.
                    frames = tuple(
                        updated if f.frame_id == frame.frame_id else
                        replace(f, order=frame.order) if (
                            frame.role == f.role == "body" and updated.order != frame.order
                            and f.order == updated.order
                        ) else f for f in frames
                    )
                updated_layout = replace(p, label=self.layout_label.text(), frames=frames)
                changes["layouts"] = tuple(
                    updated_layout if q.layout_id == p.layout_id else q for q in t.layouts
                )
            from ..document.template_geometry import resize_paper
            width = changes.pop("width_mm", t.width_mm)
            height = changes.pop("height_mm", t.height_mm)
            if t.kind == "simple":
                candidate = replace(t, width_mm=width, height_mm=height, **changes)
            else:
                candidate = resize_paper(replace(t, **changes), width, height)
            if candidate != t:
                self.commit(candidate)
            self.error.clear()
            return True
        except (ValueError, TypeError) as error:
            self.error.setText(
                "尚未应用的无效输入：" + str(error) + "。请修正后继续，或取消整个草稿。"
            )
            return False

    def select_frame(self, identity):
        if not self.flush():
            return
        self.ui_loading = True
        self.selected_frame_id = identity
        self.update_frame_controls()
        self.ui_loading = False
        if identity:
            self.property_tabs.setCurrentIndex(0)
            self.property_scroll.ensureWidgetVisible(self.frame_box)
        self.canvas.update()

    def frame_list_selected(self, index):
        if not self.ui_loading and 0 <= index < len(self.current_layout().frames):
            self.select_frame(self.current_layout().frames[index].frame_id)

    def tree_selected(self, item, previous=None):
        if self.ui_loading or item is None or item.parent() is None:
            if not self.ui_loading:
                self.update_page_actions()
            return
        data = item.data(0, QtCore.Qt.UserRole)
        if not self.flush():
            self.ui_loading = True
            self.page_tree.setCurrentItem(previous)
            self.ui_loading = False
            return
        if self.current_layout().layout_id != data[0]:
            self.selected_frame_id = None
        self.page_selection = data
        self.refresh()

    def select_layout_id(self, identity):
        for i, layout in enumerate(self.template.effective_layouts):
            if layout.layout_id == identity:
                self.layouts.setCurrentRow(i)
                break

    def tree_data(self):
        item = self.page_tree.currentItem()
        return item.data(0, QtCore.Qt.UserRole) if item and item.parent() else None

    def update_page_actions(self):
        data = self.tree_data()
        spare = bool(data and data[1] == "unused")
        key, index = (data[1], data[2]) if data and not spare else (None, -1)
        count = len(getattr(self.template, key)) if key else 0
        for button, enabled in zip(self.page_moves, (index > 0, 0 <= index < count - 1)):
            button.setEnabled(enabled)
        self.remove_reference.setVisible(not spare)
        self.remove_reference.setEnabled(bool(key and len(self.template.start_pages) + len(self.template.loop_pages) > 1))
        self.join_spare.setVisible(spare)
        self.delete_spare.setVisible(spare)

    def tree_move(self, direction):
        data = self.tree_data()
        if data and data[1] != "unused" and self.flush():
            identity, key, index = data
            values = list(getattr(self.template, key))
            destination = index + direction
            if 0 <= destination < len(values) and destination != index:
                values.insert(destination, values.pop(index))
                try:
                    candidate = replace(self.template, **{key: tuple(values)})
                except ValueError as error:
                    self.error.setText(str(error))
                    return False
                self.page_selection = (identity, key, destination)
                self.commit(candidate)
                return True
        return False

    def tree_remove(self):
        data = self.tree_data()
        if not data or not self.flush():
            return
        identity, key, index = data
        if key == "unused":
            self.page_selection = None
            self.selected_frame_id = None
            self.commit(replace(self.template, layouts=tuple(
                p for p in self.template.layouts if p.layout_id != identity
            ), paper_origins=tuple(pair for pair in self.template.paper_origins if pair[0] != identity)))
        else:
            values = list(getattr(self.template, key))
            values.pop(index)
            other = "start_pages" if key == "loop_pages" else "loop_pages"
            if not values and not getattr(self.template, other):
                return
            candidate = replace(self.template, **{key: tuple(values)})
            if values:
                index = min(index, len(values) - 1)
                self.page_selection = (values[index], key, index)
            else:
                self.page_selection = (getattr(candidate, other)[0], other, 0)
            self.selected_frame_id = None
            self.commit(candidate)

    def append_page_reference(self, key, layout, *, add_layout=False):
        pages = getattr(self.template, key)
        candidate = replace(
            self.template,
            layouts=(*self.template.layouts, layout) if add_layout else self.template.layouts,
            **{key: (*pages, layout.layout_id)},
        )
        self.page_selection = (layout.layout_id, key, len(pages))
        self.selected_frame_id = None
        self.commit(candidate)

    def join_selected_layout(self):
        data = self.tree_data()
        if data and data[1] == "unused" and self.flush():
            key = self.destination_group()
            if key:
                self.guard(lambda: self.append_page_reference(key, self.current_layout()))

    def destination_group(self):
        value, ok = QtWidgets.QInputDialog.getItem(
            self, "加入页组", "放置位置", ["循环页组", "起始页组"], 0, False
        )
        return ("loop_pages" if value == "循环页组" else "start_pages") if ok else None

    def new_layout(self):
        if not self.flush():
            return
        key = self.destination_group()
        if key:
            p = PageLayout(
                "layout-" + uuid4().hex[:12], "页面版式 " + str(len(self.template.layouts) + 1)
            )
            self.guard(lambda: self.append_page_reference(key, p, add_layout=True))

    def reference_layout(self):
        if not self.flush():
            return
        layouts = self.template.layouts
        labels = [f"{p.label} · {p.layout_id}" for p in layouts]
        value, ok = QtWidgets.QInputDialog.getItem(
            self, "引用共用页面版式", "修改该版式将影响全部引用", labels, 0, False
        )
        key = self.destination_group() if ok else None
        if key:
            p = layouts[labels.index(value)]
            self.guard(lambda: self.append_page_reference(key, p))

    def duplicate_layout(self):
        if not self.flush():
            return
        p = self.current_layout()
        key = self.destination_group()
        if key and p:
            duplicate = replace(p, layout_id="layout-" + uuid4().hex[:12], label=p.label + " 副本")
            self.guard(lambda: self.append_page_reference(key, duplicate, add_layout=True))

    def start_draw(self, role):
        if self.flush():
            self.draw_role = role
            self.hint.setText(
                "在画布拖出新框；点击“选择”退出绘制。"
                if role
                else "点击选框，拖动移动或调整右下角尺寸。"
            )

    def reuse_field(self):
        if not self.flush():
            return
        frame = self.selected_frame()
        if not frame or frame.role != "field":
            return
        fields = tuple(f for f in self.template.fields if f.field_id != frame.field_id)
        if not fields:
            self.error.setText("这个模板还没有其他字段可复用。")
            return
        names = [f"{f.label} · {f.field_id}" for f in fields]
        value, ok = QtWidgets.QInputDialog.getItem(self, "复用已有字段", "选择要共享的字段", names, 0, False)
        if ok:
            field = fields[names.index(value)]
            self.guard(lambda: self.replace_frame(replace(frame, field_id=field.field_id, label=field.label)))

    def create_frame(self, role, values):
        fid = ""
        fields = self.template.fields
        label = "正文框" if role == "body" else "页码框"
        if role == "field":
            taken = {f.label for f in fields}
            number = next(i for i in range(1, len(taken) + 2) if f"字段 {i}" not in taken)
            label = f"字段 {number}"
            fid = "field_" + uuid4().hex[:12]
            fields = (*fields, NamedField(fid, label))
        p = self.current_layout()
        key = "frame-" + uuid4().hex[:12]
        order = max((f.order for f in p.body_frames), default=0) + 1
        frame = TextFrame(
            key,
            label,
            Region(key, *values),
            role,
            order,
            fid,
        )
        updated = replace(p, frames=(*p.frames, frame))
        candidate = replace(self.template, fields=fields, layouts=tuple(
            updated if layout.layout_id == p.layout_id else layout for layout in self.template.layouts
        ))
        self.selected_frame_id = key
        self.commit(candidate)

    def replace_frame(self, frame):
        self.update_layout(
            frames=tuple(
                frame if f.frame_id == frame.frame_id else f for f in self.current_layout().frames
            )
        )

    def delete_selected_frame(self):
        if self.flush() and self.selected_frame():
            selected = self.selected_frame_id
            self.selected_frame_id = None
            self.update_layout(frames=tuple(
                f for f in self.current_layout().frames if f.frame_id != selected
            ))

    def ask_field(self, field):
        dialog = FieldDeclarationDialog(field, self)
        try:
            if dialog.exec() == QtWidgets.QDialog.Accepted:
                return dialog.configuration()
        finally:
            dialog.deleteLater()
        return None

    def declare_field(self, new, *, bind=False):
        if not self.flush():
            return None
        index = self.field_list.currentRow()
        if not new and index < 0:
            self.error.setText("请先选择字段声明。")
            return None
        field = (
            NamedField("field_" + uuid4().hex[:8], "新字段") if new else self.template.fields[index]
        )
        try:
            field = self.ask_field(field)
            if field:
                fields = (
                    (*self.template.fields, field)
                    if new
                    else tuple(
                        field if i == index else f for i, f in enumerate(self.template.fields)
                    )
                )
                selected = self.selected_frame()
                changes = {"fields": fields}
                if bind:
                    if not selected or selected.role != "field":
                        raise ValueError("请先选择要绑定的字段框。")
                    p = self.current_layout()
                    p = replace(
                        p,
                        frames=tuple(
                            replace(f, field_id=field.field_id)
                            if f.frame_id == selected.frame_id
                            else f
                            for f in p.frames
                        ),
                    )
                    changes["layouts"] = tuple(
                        p if q.layout_id == p.layout_id else q for q in self.template.layouts
                    )
                self.commit(replace(self.template, **changes))
                return field
        except (ValueError, TypeError) as error:
            self.error.setText(str(error))
        return None

    def delete_declaration(self):
        index = self.field_list.currentRow()
        if index >= 0 and self.flush():
            key = self.template.fields[index].field_id
            if any(f.field_id == key for p in self.template.layouts for f in p.frames):
                self.error.setText("该字段仍被文本框引用，请先调整引用。")
            else:
                self.commit(
                    replace(
                        self.template,
                        fields=tuple(f for f in self.template.fields if f.field_id != key),
                    )
                )

    def copy_declaration(self):
        from ..document.named_fields import field_example

        index = self.field_list.currentRow()
        if index >= 0:
            QtWidgets.QApplication.clipboard().setText(
                field_example(self.template.fields[index].field_id)
            )

    def edit_json(self):
        if not self.flush():
            return
        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle("高级 JSON · 保留完整协议校验")
        dialog.resize(800, 650)
        col = QtWidgets.QVBoxLayout(dialog)
        text = QtWidgets.QPlainTextEdit(template_json(self.template))
        col.addWidget(text)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        col.addWidget(buttons)
        try:
            if dialog.exec() == QtWidgets.QDialog.Accepted:
                self.guard(lambda: self.commit(parse_template(text.toPlainText())))
        finally:
            dialog.deleteLater()

    def trial(self):
        if not self.flush():
            return
        from .template_trial import TemplateTrialDialog

        try:
            dialog = TemplateTrialDialog(self.template, self.editor_context, self)
            if dialog.exec() == QtWidgets.QDialog.Accepted and dialog.selected_diagnostic:
                diagnostic = dialog.selected_diagnostic
                target = getattr(diagnostic, "target", None)
                if target:
                    self.focus_target(target)
                elif self.editor_context:
                    self.editor_context.navigate_span(diagnostic.span)
            dialog.deleteLater()
        except (ValueError, TypeError) as error:
            self.error.setText(str(error))

    def save(self):
        if not self.flush():
            return False
        from .template_manager import copy_template_as

        try:
            path = copy_template_as(self, self.editor_context or self, self.template)
            if not path:
                return False
            if self.pending_marks:
                from ..document.template_authoring import read_template
                self.save_marks(read_template(path))
            self.error.setText("已复制并加入模板库 · " + path)
            if self.create_mode:
                QtWidgets.QDialog.accept(self)
            return True
        except (ValueError, OSError) as error:
            self.error.setText(str(error))
            return False

    def export_json(self):
        if not self.flush():
            return
        from .template_manager import export_template_json

        self.guard(lambda: export_template_json(self, self.template))

    def configuration(self):
        if not self.flush():
            raise ValueError(self.error.text())
        return self.template

    def focus_target(self, target):
        self.page_selection = None
        super().focus_target(target)
        p = self.current_layout()
        self.selected_frame_id = (
            next(
                (
                    f.frame_id
                    for f in p.frames
                    if f.frame_id == target.region or f.field_id == target.slot_id
                ),
                None,
            )
            if p
            else None
        )
        self.refresh()
        if target.slot_id and not self.selected_frame_id:
            self.property_tabs.setCurrentIndex(1)

    def history(self, redo):
        if self.ui_ready:
            # Undo also discards a currently invalid property draft explicitly.
            self.ui_loading = True
            super().history(redo)
            self.refresh()
        else:
            super().history(redo)

    def accept(self):
        if not self.flush():
            return
        if self.save_revision is not None:
            try:
                if not self.pending_marks or self.template != self.initial_template:
                    self.saved_revision = self.save_revision(self.template)
                self.save_marks(self.template)
            except (OSError, ValueError, TypeError, KeyError) as error:
                self.error.setText(str(error))
                return
        elif self.create_mode:
            from ..resource_catalog import TemplateStore, workspace_for

            store = TemplateStore(workspace_for(self.editor_context or self) / 'templates')
            try:
                self.saved_revision = store.create(self.template)
            except (OSError, ValueError, TypeError) as error:
                self.error.setText(str(error))
                return
            if self.pending_marks:
                try:
                    self.save_marks(store.read(self.saved_revision))
                except (OSError, ValueError, TypeError, KeyError) as error:
                    QtWidgets.QMessageBox.warning(self, "模板已保存", f"纸面原点保存失败。{error}")
        elif not self.document_mode and not self.save():
            return
        if self.document_mode and self.pending_marks and not self.defer_marks:
            try:
                self.save_marks(self.template)
            except (ValueError, OSError) as error:
                self.error.setText(str(error))
                return
        QtWidgets.QDialog.accept(self)
