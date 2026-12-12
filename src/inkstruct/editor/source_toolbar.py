"""Source-only actions and display names for the document's named fields."""

from PySide6 import QtCore, QtGui, QtWidgets

from ..document.paragraph_commands import apply_alignment, paragraph_selection, source_blocks
from ..document.plain_alignment import align_plain_lines
from ..document.source import utf16_to_scalar


ALIGNMENTS = (("left", "左对齐"), ("center", "居中对齐"), ("right", "右对齐"))


def alignment_icon(mode, palette):
    icon = QtGui.QIcon()
    for state, group in ((QtGui.QIcon.Mode.Normal, QtGui.QPalette.ColorGroup.Active),
                         (QtGui.QIcon.Mode.Disabled, QtGui.QPalette.ColorGroup.Disabled)):
        pixmap = QtGui.QPixmap(20, 20)
        pixmap.fill(QtCore.Qt.GlobalColor.transparent)
        with QtGui.QPainter(pixmap) as painter:
            painter.setPen(QtGui.QPen(palette.color(group, QtGui.QPalette.ColorRole.ButtonText), 1.5))
            for row in range(4):
                width = 14 if row % 2 == 0 else 8
                start = {"left": 3, "center": (20 - width) // 2, "right": 17 - width}[mode]
                painter.drawLine(start, 4 + row * 4, start + width, 4 + row * 4)
        icon.addPixmap(pixmap, state)
    return icon


class SourceToolbar(QtWidgets.QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.editor = window.editor
        self.key = None
        self.blocks = []
        self.field_values = {}
        self.chips = []
        self.setObjectName("source_toolbar")
        row = QtWidgets.QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(3)
        self.mode = window.mode_picker
        self.mode.setAccessibleName("内容模式")
        self.mode.setToolTip("内容模式")
        row.addWidget(self.mode)
        self.align_buttons = {}
        for key, title in ALIGNMENTS:
            button = self.button(row, title, "source_align_" + key)
            button.setIcon(alignment_icon(key, self.palette()))
            button.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonIconOnly)
            button.setCheckable(True)
            button.clicked.connect(lambda checked=False, mode=key: self.align(mode))
            self.align_buttons[key] = button
        self.more = self.button(row, "更多对齐操作", "source_align_more")
        menu = QtWidgets.QMenu(self.more)
        self.restore = menu.addAction("恢复文档默认", lambda: self.align(""))
        self.more.setText("")
        self.more.setArrowType(QtCore.Qt.DownArrow)
        self.more.setStyleSheet("QToolButton::menu-indicator { image: none; width: 0; }")
        self.more.setMenu(menu)
        self.more.setPopupMode(QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup)
        self.align_menu = self.button(row, "对齐", "source_align_menu")
        self.align_menu.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        compact = QtWidgets.QMenu(self.align_menu)
        self.align_menu.setMenu(compact)
        for button in self.align_buttons.values():
            action = compact.addAction(button.icon(), button.text(), button.click)
            action.setCheckable(True)
            action.setEnabled(button.isEnabled())
            button.toggled.connect(action.setChecked)
        compact.addSeparator()
        compact.addAction(self.restore)
        self.align_menu.hide()
        self.fields = self.button(row, "填写字段…", "source_fill_fields")
        self.fields.clicked.connect(lambda: self.open_fields())
        self.paste = self.button(row, "粘贴", "paste_source")
        from ..app_shell import PaletteIcon
        PaletteIcon(self.fields, "fields")
        self.fields.setToolButtonStyle(QtCore.Qt.ToolButtonTextOnly)
        PaletteIcon(self.paste, "paste")
        self.paste.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.paste.setToolTip("粘贴到光标处或替换选中文字，可撤销")
        self.paste.clicked.connect(self.paste_source)
        row.addStretch(1)
        self.context = QtWidgets.QLabel()
        self.context.setObjectName("source_toolbar_context")
        self.context.setWordWrap(True)
        # The visible set adapts to the splitter, without imposing the full
        # toolbar's minimum width on the page preview.
        self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)

        self.parse_timer = QtCore.QTimer(self)
        self.parse_timer.setInterval(100)
        self.parse_timer.setSingleShot(True)
        self.parse_timer.timeout.connect(self.refresh)
        self.editor.textChanged.connect(self.invalidate)
        self.editor.selectionChanged.connect(self.refresh_selection)
        self.editor.cursorPositionChanged.connect(self.refresh_selection)
        self.editor.composition_finished.connect(self.invalidate)
        self.editor.updateRequest.connect(self.show_field_names)
        self.editor.viewport().installEventFilter(self)

    @staticmethod
    def button(row, title, name):
        button = QtWidgets.QToolButton()
        button.setObjectName(name)
        button.setText(title)
        button.setAccessibleName(title)
        button.setToolTip(title)
        row.addWidget(button)
        return button

    def resizeEvent(self, event):
        super().resizeEvent(event)
        width = event.size().width()
        fixed = sum(b.sizeHint().width() for b in (
            self.mode, *self.align_buttons.values(), self.more, self.paste
        )) + self.layout().spacing() * 6
        metrics = self.fields.fontMetrics()
        label = self.fields.accessibleName()
        available = width - fixed - 14
        self.fields.setText(label if available >= metrics.horizontalAdvance(label) else "字段")
        self.fields.setToolButtonStyle(QtCore.Qt.ToolButtonTextOnly if available >= metrics.horizontalAdvance("字段")
                                       else QtCore.Qt.ToolButtonIconOnly)
        compact = width < fixed + self.fields.sizeHint().width()
        for button in (*self.align_buttons.values(), self.more):
            button.setVisible(not compact)
        self.align_menu.setVisible(compact)

    def field_definitions(self):
        flow = self.window.flow
        return flow.template.fields if self.window.mode == "markdown" and flow.named_fields else ()

    def source_key(self):
        w = self.window
        return w.source_session, w.source_session.revision, w.mode, w.flow.named_fields, self.field_definitions()

    def invalidate(self):
        if self.key == self.source_key():
            return
        self.blocks = []
        self.field_values = {}
        self.show_field_names()
        self.refresh_selection()
        self.parse_timer.start()

    def refresh(self):
        w = self.window
        self.key = self.source_key()
        self.blocks = []
        self.field_values = {}
        self.offsets = w.buffer.boundaries()
        if w.mode == "markdown" and not w.editor.composing and not w.source_error:
            try:
                self.blocks = source_blocks(w.source_session.source, fields=w.flow.named_fields)
            except ValueError:
                pass  # The existing preview reports malformed or oversized content.
        if w.editor.composing:
            self.key = None
        for block in self.blocks:
            if block.field_id:
                self.field_values[block.field_id] = block.span
        self.refresh_selection()
        self.show_field_names()
        w.canvas.update()



    def selection_bounds(self):
        w = self.window
        if w.editor.composing or w.source_error or w.editor.isReadOnly():
            raise ValueError("请先完成当前源码编辑。")
        cursor = self.editor.textCursor()
        display = w.buffer.display
        offsets = w.buffer.boundaries() if w.mode == "plain-text" else self.offsets
        return (offsets[utf16_to_scalar(display, cursor.selectionStart())],
                offsets[utf16_to_scalar(display, cursor.selectionEnd())])

    def selection(self):
        w = self.window
        if self.key != self.source_key():
            raise ValueError("正在检查当前正文。")
        return paragraph_selection(w.source_session.source, self.blocks, *self.selection_bounds())

    def refresh_selection(self):
        w = self.window
        enabled = bool(self.field_definitions()) and not self.editor.isReadOnly() and not self.editor.composing
        self.fields.setEnabled(enabled)
        self.fields.setToolTip("按名称选择字段，或在页面预览中双击要填写的区域"
                               if enabled else "当前模板没有可填写的 Markdown 字段")
        plain = w.mode == "plain-text"
        hint, mode = "", ""
        if plain:
            if self.editor.isReadOnly() or self.editor.composing or w.source_error:
                hint = "请先完成当前源码编辑。"
        else:
            try:
                mode = self.selection().mode
            except (ValueError, IndexError) as error:
                hint = str(error)
        action = "通过调整行首空格对齐" if plain else "整个段落"
        for key, title in ALIGNMENTS:
            button = self.align_buttons[key]
            button.setEnabled(not hint)
            button.setChecked(mode == key)
            button.setToolTip(f"{title}（{action}）" + (f"\n{hint}" if hint else ""))
        self.context.setText(hint or (action if plain else "当前段落 · " + dict(ALIGNMENTS).get(mode, "文档默认")))
        self.more.setEnabled(not plain and not hint)
        self.align_menu.setEnabled(not hint)
        self.align_menu.setToolTip(hint or "段落对齐")
        self.restore.setEnabled(not hint and bool(mode))

    def align(self, mode):
        w = self.window
        plain = w.mode == "plain-text"
        skipped = 0
        try:
            if plain:
                first, last = self.selection_bounds()
                if w.snapshot is None or w.snapshot.revision != w.revision or not w.canvas.isEnabled():
                    raise ValueError("请等当前预览更新后再对齐。")
                span, skipped = align_plain_lines(w.source_session, w.snapshot, first, last, mode)
            else:
                span = apply_alignment(w.source_session, self.selection(), mode)
        except (ValueError, IndexError) as error:
            self.refresh_selection()
            w.status.setText(str(error))
            return
        if span is not None:
            w.template_content_panel.source_edited()
            w._display_session()
            w.mark_dirty()
            w.schedule_layout()
            w.navigate_span(span)
            self.refresh()
        else:
            self.refresh_selection()
        message = "行首空格已更新，可撤销。" if plain else "段落对齐已更新，可撤销。"
        if skipped:
            notice = f"保留了 {skipped} 行。请先手动分行，再对齐。"
            self.context.setText(notice)
            message = (message if span else "") + notice
        if span is not None or skipped:
            w.status.setText(message)

    def open_fields(self, field_id=None):
        if self.fields.isEnabled() and not self.editor.composing:
            self.window.template_content_panel.edit(field_id=field_id)

    def open_inline_field(self, field_id):
        w = self.window
        if not self.fields.isEnabled() or self.editor.composing:
            return
        current = getattr(self, "inline_field_form", None)
        if current is not None:
            if current.source_field_id == field_id or current.configuration() != current.original:
                current.focus_field(current.source_field_id)
                return
            current.reject()
        from .template_field_form import FieldFormDialog

        view = w.workspace_views
        if view.mode != "split":
            view.set_mode("split", persist=False)
        session, revision, template = w.source_session, w.source_session.revision, w.flow.template
        form = FieldFormDialog(template, session.source, view.source_pane, only=field_id)
        form.setWindowFlags(QtCore.Qt.WindowType.Widget)
        form.setMaximumHeight(235)
        form.source_button.hide()
        layout = view.source_pane.layout()
        layout.insertWidget(layout.indexOf(self) + 1, form)
        self.inline_field_form = form
        w.canvas.active_field_id = field_id

        def finish(result):
            self.inline_field_form = None
            w.canvas.active_field_id = None
            form.hide()
            try:
                if result != QtWidgets.QDialog.DialogCode.Accepted:
                    return
                if w.source_session is not session or session.revision != revision or w.flow.template is not template:
                    w.status.setText("文档已变化，请重新选择字段后再填写。")
                    return
                if session.apply_preserving(form.configuration()):
                    w.template_content_panel.source_edited()
                    w._display_session()
                    w.mark_dirty()
                    w.schedule_layout()
            finally:
                layout.removeWidget(form)
                form.deleteLater()
                w.canvas.update()

        form.finished.connect(finish)
        form.show()
        form.focus_field(field_id)
        w.canvas.update()

    def paste_source(self):
        self.window.workspace_views.focus_source()
        self.editor.paste()

    def show_field_names(self, *_):
        for chip in self.chips:
            chip.hide()
        definitions = {field.field_id: field.label for field in self.field_definitions()}
        if not definitions or self.key != self.source_key():
            return
        editor = self.editor
        w = self.window
        viewport = editor.viewport()
        block = editor.firstVisibleBlock()
        used = 0
        while block.isValid():
            cursor = QtGui.QTextCursor(block)
            cursor.movePosition(QtGui.QTextCursor.MoveOperation.EndOfBlock)
            rect = editor.cursorRect(cursor)
            if rect.top() >= viewport.height():
                break
            parts = block.text().split()
            if len(parts) == 2 and parts[0] == ":::field" and parts[1] in definitions:
                field_id = parts[1]
                span = self.field_values.get(field_id)
                if span is not None and w.buffer.raw_to_display(span.start) == utf16_to_scalar(w.buffer.display, block.position()):
                    if used == len(self.chips):
                        chip = QtWidgets.QToolButton(viewport)
                        chip.setAutoRaise(True)
                        chip.setProperty("inkTone", "quiet")
                        chip.clicked.connect(lambda checked=False, b=chip: self.open_fields(b.property("fieldId")))
                        self.chips.append(chip)
                    chip = self.chips[used]
                    text = definitions[field_id]
                    if sum(label == text for label in definitions.values()) > 1:
                        text += f" · {list(definitions).index(field_id) + 1}"
                    chip.setText(text)
                    chip.setToolTip(f"填写{text}")
                    chip.setProperty("fieldId", field_id)
                    size = chip.sizeHint()
                    x = rect.right() + 8
                    next_block = block.next()
                    if x + size.width() > viewport.width() and next_block.isValid() and not next_block.text():
                        rect = editor.cursorRect(QtGui.QTextCursor(next_block))
                        x = rect.left() + 8
                    if x + size.width() <= viewport.width() and 0 <= rect.center().y() < viewport.height():
                        chip.setGeometry(x, rect.center().y() - size.height() // 2, size.width(), size.height())
                        chip.show()
                        used += 1
            block = block.next()

    def eventFilter(self, watched, event):
        if event.type() == QtCore.QEvent.Type.ToolTip:
            block = self.editor.cursorForPosition(event.pos()).block()
            text = block.text().split()
            if len(text) == 2 and text[0] == ":::field":
                label = next((field.label for field in self.field_definitions() if field.field_id == text[1]), "")
                if label:
                    QtWidgets.QToolTip.showText(event.globalPos(), label, watched)
                    return True
        return super().eventFilter(watched, event)

    def preview_fields(self, index, page):
        if self.key != self.source_key() or not self.field_definitions():
            return ()
        template = self.window.flow.template
        scale = self.window.canvas.scale
        source = self.window.source_session.source
        result = []
        for frame in template.layout(index).frames:
            if frame.role != "field":
                continue
            region = frame.region
            box = QtCore.QRectF(
                page.x() + (region.x_mm + template.offset_x_mm) * scale,
                page.y() + (region.y_mm + template.offset_y_mm) * scale,
                region.width_mm * scale, region.height_mm * scale,
            ).intersected(page)
            span = self.field_values.get(frame.field_id)
            empty = span is None or not any(
                line.strip() for line in source[span.start:span.end].splitlines()[1:-1]
            )
            result.append((frame.field_id, box, empty))
        return result
