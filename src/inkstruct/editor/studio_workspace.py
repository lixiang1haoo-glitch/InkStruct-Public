"""Writing workspace chrome. No document mutations during view or task switches."""
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from ..studio_tokens import HEIGHT, TYPE, WIDTH, colors


def heading(label):
    font = label.font()
    font.setWeight(QtGui.QFont.Weight.DemiBold)
    label.setFont(font)
    return label


class LineNumbers(QtWidgets.QWidget):
    """A paint-only gutter which follows wrapped lines and composition edits."""

    def __init__(self, editor):
        super().__init__()
        self.editor = editor
        editor.blockCountChanged.connect(self.adjust_width)
        editor.updateRequest.connect(lambda *_: self.update())
        editor.cursorPositionChanged.connect(self.update)
        self.adjust_width()

    def adjust_width(self):
        digits = max(2, len(str(self.editor.blockCount())))
        self.setFixedWidth(self.fontMetrics().horizontalAdvance("0") * digits + 16)

    def paintEvent(self, event):
        e = self.editor
        if not e.isVisible():
            return
        painter = QtGui.QPainter(self)
        block = e.firstVisibleBlock()
        current = e.textCursor().blockNumber()
        start = e.viewport().mapTo(self.parentWidget(), QtCore.QPoint()).y() - self.y()
        while block.isValid():
            top = start + e.blockBoundingGeometry(block).translated(e.contentOffset()).top()
            if top > event.rect().bottom():
                break
            line = block.layout().lineAt(0) if block.layout().lineCount() else None
            if line and block.isVisible():
                color = self.palette().link() if current == block.blockNumber() else self.palette().placeholderText()
                painter.setPen(color.color())
                painter.drawText(0, round(top + line.y()), self.width() - 7, round(line.height()),
                                 QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter, str(block.blockNumber() + 1))
            block = block.next()


class PanelToggle(QtWidgets.QToolButton):
    def __init__(self):
        super().__init__()
        self.setObjectName("studio_panel_toggle")
        self.setFixedSize(HEIGHT["control"], HEIGHT["control"])
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.setCheckable(True)
        self.setStyleSheet("""
            QToolButton { background: transparent; padding: 0;
                          border: 2px solid transparent; border-radius: 6px; }
            QToolButton:hover { background: palette(alternate-base); }
            QToolButton:focus { border-color: palette(link); }
        """)

    def paintEvent(self, event):
        super().paintEvent(event)
        with QtGui.QPainter(self) as painter:
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
            color = self.palette().buttonText().color()
            painter.setPen(QtGui.QPen(color, 1.5))
            painter.drawRoundedRect(QtCore.QRectF(8, 9, 18, 16), 3, 3)
            painter.drawLine(20, 9, 20, 25)
            if self.isChecked():
                color.setAlpha(62)
                painter.fillRect(QtCore.QRectF(20.5, 10, 5, 14), color)


class StudioWorkspace(QtCore.QObject):
    def __init__(self, w, toolbar, footer, view_menu):
        super().__init__(w)
        self.owner = w
        self.views = w.workspace_views
        self.views.splitter.setHandleWidth(8)
        self.settings = self.views.settings
        self.initial_zoom = True
        self.compact = None
        self.adjusting = False
        hidden = self.settings.value("panel_hidden", False)
        self.manual_hide = hidden is True or hidden == "true"
        w.element_properties_dock.setWindowTitle("属性")
        self.docks = [w.problems_dock, w.element_properties_dock]
        if hasattr(w, "machine_dock"):
            self.docks.append(w.machine_dock)
        saved = self.settings.value("active_panel", "")
        self.active = next((d for d in self.docks if d.objectName() == saved), w.element_properties_dock)
        try:
            saved_width = int(self.settings.value("panel_width", WIDTH["inspector"]))
            self.width = max(WIDTH["inspectorMin"], saved_width)
        except (ValueError, TypeError, OverflowError):
            self.width = WIDTH["inspector"]
        self.width_timer = QtCore.QTimer(self, singleShot=True, interval=180)
        self.width_timer.timeout.connect(self.remember_width)

        self.title = heading(QtWidgets.QLabel())
        self.title.setProperty("inkRole", "panelTitle")
        self.title.setTextFormat(QtCore.Qt.PlainText)
        self.title.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        self.title.setObjectName("studio_document_title")
        self.title.installEventFilter(self)
        self.state = QtWidgets.QLabel()
        self.state.setObjectName("studio_save_status")
        self.state.setTextFormat(QtCore.Qt.PlainText)
        self.indicator = QtWidgets.QLabel()
        self.retry = QtWidgets.QToolButton()
        self.retry.setProperty("inkRole", "compact")
        self.retry.setText("重试")
        self.retry.setAccessibleName("重试保存项目")
        self.retry.clicked.connect(w.retry_project_save)
        toolbar.setSpacing(8)
        toolbar.insertWidget(0, self.title, 1)
        toolbar.insertWidget(1, self.indicator)
        toolbar.insertWidget(2, self.state)
        toolbar.insertWidget(3, self.retry)
        toolbar.insertStretch(4)
        w.export_button.setProperty("inkRole", "primary")
        self.panel = PanelToggle()
        self.panel.clicked.connect(self.toggle_panel)
        toolbar.addWidget(self.panel)
        view_menu.addSeparator()
        self.panel_action = view_menu.addAction("显示右侧面板")
        self.panel_action.setCheckable(True)
        self.panel_action.setShortcut(QtGui.QKeySequence("Ctrl+Shift+I"))
        self.panel_action.setAutoRepeat(False)
        self.panel_action.triggered.connect(self.toggle_panel)
        for dock in self.docks:
            title = QtWidgets.QWidget()
            title.setFixedHeight(0)
            dock.setTitleBarWidget(title)
            dock.visibilityChanged.connect(self.sync_panel)
            dock.installEventFilter(self)
        self.context = QtWidgets.QLabel()
        self.context.setProperty("inkRole", "hint")
        self.context.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Preferred)
        footer.insertWidget(0, self.context)
        self.set_context("")
        self.bound_path = None
        self.read_only = False
        self.sync_title()
        w.project_status_changed.connect(self.sync_title)
        w.windowTitleChanged.connect(self.sync_title)
        w.installEventFilter(self)

    def sync_title(self):
        w = self.owner
        path = w.session_path
        if path != self.bound_path:
            self.bound_path = path
            file = QtCore.QFileInfo(str(path)) if path else None
            self.read_only = bool(file and file.isFile() and not file.isWritable())
        name = Path(path).name if path else "未命名文档"
        self.title.setToolTip(str(path or name))
        metrics = self.title.fontMetrics()
        self.title.setMaximumWidth(metrics.horizontalAdvance(name) + 5)
        self.title.setText(metrics.elidedText(name, QtCore.Qt.ElideMiddle, max(0, self.title.width() - 2)))
        palette = colors(w.palette())
        color = palette["muted"]
        failure = w.project_save_failure
        icon, text = "", ""
        if w.project_save and w.project_save.epoch == w.recovery_epoch:
            icon, text = "saving", "保存中…"
        elif failure:
            icon, text = "failed", "保存失败"
            color = palette["danger"]
        elif self.read_only:
            icon, text = "lock", "只读 · 未保存" if w.dirty else "只读"
        elif w.dirty:
            icon, text = "dirty", "未保存"
            color = palette["warning"]
        elif path:
            icon, text = "check", "已保存"
            color = palette["success"]
        self.retry.setVisible(bool(failure))
        self.state.setToolTip(failure.error if failure else "")
        if (icon, text, color) != getattr(self, "shown_status", None):
            from ..app_shell import line_icon

            self.shown_status = icon, text, color
            self.state.setText(text)
            self.state.setStyleSheet(f"font-size: {TYPE['caption'][0]}px; color: {color};")
            self.state.setVisible(bool(text))
            self.indicator.setVisible(bool(icon))
            if icon:
                self.indicator.setPixmap(line_icon(icon, color).pixmap(15, 15))

    def set_context(self, text):
        self.context.setText(text or "源码与纸面联动")

    def eventFilter(self, obj, event):
        kind = event.type()
        if obj is self.title:
            if kind == QtCore.QEvent.Resize:
                self.sync_title()
            return False
        if obj is not self.owner:
            if (obj is self.active and kind == QtCore.QEvent.Resize and not self.adjusting
                    and self.panel.isChecked() and obj.isVisible() and not self.compact):
                self.width_timer.start()
            return False
        if kind in (QtCore.QEvent.WindowActivate, QtCore.QEvent.PaletteChange):
            self.bound_path = None
            self.sync_title()
        if kind in (QtCore.QEvent.Resize, QtCore.QEvent.Show):
            if self.initial_zoom and kind == QtCore.QEvent.Show:
                self.initial_zoom = False
                if hasattr(obj, "settings_host") and obj.width() < 1500 and obj.zoom.currentIndex() == 1:
                    obj.zoom.setCurrentIndex(0)
            compact = obj.width() < 1060
            self.context.setVisible(not compact)
            if compact != self.compact:
                self.compact = compact
                self.set_open(not compact and not self.manual_hide)
            self.sync_title()
        return False

    def remember_width(self):
        if self.compact or not self.panel.isChecked() or not self.active.isVisible():
            return
        width = self.active.width()
        if width >= WIDTH["inspectorMin"] and self.width != width:
            self.width = width
            self.settings.setValue("panel_width", width)

    def toggle_panel(self, opened):
        self.manual_hide = not opened
        self.settings.setValue("panel_hidden", self.manual_hide)
        self.set_open(opened)

    def sync_panel(self, visible):
        if not visible or self.adjusting or self.compact is None or not self.owner.isVisible():
            return
        # Explicitly revealing a problem or glyph should restore the whole group.
        target = self.sender()
        if self.active is not target:
            self.active = target
            self.settings.setValue("active_panel", target.objectName())
        if not self.panel.isChecked():
            self.toggle_panel(True)

    def set_open(self, opened):
        # Hiding the selected dock raises each remaining tab in turn. Only genuine
        # selections may replace the saved target.
        self.adjusting = True
        try:
            if not opened and self.active.isVisible() and not self.compact:
                self.width = self.active.width()
                self.settings.setValue("panel_width", self.width)
            self.panel.setChecked(opened)
            self.panel_action.setChecked(opened)
            title = "收起右侧面板" if opened else "展开右侧面板"
            self.panel.setAccessibleName(title)
            self.panel.setToolTip(title + " (Ctrl+Shift+I)")
            for dock in self.docks:
                dock.setVisible(opened)
            if opened:
                self.active.raise_()
                # Reopening from a glyph click must leave room for both panes.
                limit = self.owner.width() // 2
                if self.views.mode == "split":
                    limit = min(limit, self.owner.width() - 610)
                width = max(WIDTH["inspectorMin"], min(self.width, limit))
                self.owner.resizeDocks([self.active], [width], QtCore.Qt.Horizontal)
        finally:
            self.adjusting = False
