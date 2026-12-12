"""Browse layout problems by cause, character and occurrence without editing the source."""
from bisect import bisect_right

from PySide6 import QtCore, QtGui, QtWidgets

from ..document.schema import Diagnostic, SourceSpan
from ..plotter.adapters import can_export_with_image_omission
from ..studio_tokens import HEIGHT, RADIUS, TYPE
from .problem_details import FontDifference, IssueGroup, group_issues, issue_count_text, issue_line


def _section(group):
    """A section shares a cause, but each character keeps its own source targets."""
    diagnostic = group.diagnostics[0] if group.diagnostics else None
    if isinstance(diagnostic, FontDifference):
        reason = diagnostic.message
        if diagnostic.code == "font-reference-strokes":
            reason = "参考替代笔画"
        return reason, diagnostic.character
    if diagnostic and diagnostic.code == "asset-missing" and group.key[2]:
        return "缺少字形", group.key[2]
    return group.category, ""


class _IssueDelegate(QtWidgets.QStyledItemDelegate):
    """Paint visible cells only, including in documents with thousands of missing glyphs."""

    def paint(self, painter, option, index):
        group = index.data(QtCore.Qt.UserRole)
        title = index.data()
        if not title:
            return
        selected = bool(option.state & QtWidgets.QStyle.State_Selected)
        hovered = bool(option.state & QtWidgets.QStyle.State_MouseOver)
        focused = bool(option.state & QtWidgets.QStyle.State_HasFocus)
        palette = option.palette
        rect = option.rect.adjusted(3, 3, -3, -3)
        painter.save()
        painter.fillRect(option.rect, palette.button())
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setClipRect(rect)
        if group:
            painter.setBrush(palette.highlight() if selected else palette.alternateBase())
            border = palette.link() if selected or focused else palette.mid() if hovered else painter.brush()
            painter.setPen(QtGui.QPen(border, 2 if focused else 1))
            radius = RADIUS["control"]
            painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), radius, radius)
            padding = 5 if rect.width() < 68 else 7
            rect.adjust(padding, 0, -padding, 0)
        font = QtGui.QFont(option.font)
        font.setPixelSize(TYPE["caption"][0])
        painter.setFont(font)
        count = index.data(QtCore.Qt.UserRole + 1)
        if count:
            if count.endswith("处") and group and len(count) >= 4 and rect.width() < 64:
                count = count[:-1]
            painter.setPen(palette.highlightedText().color() if selected else palette.placeholderText().color())
            painter.drawText(rect, QtCore.Qt.AlignVCenter | QtCore.Qt.AlignRight, count)
            rect.adjust(0, 0, -painter.fontMetrics().horizontalAdvance(count) - 4, 0)
        font.setPixelSize(TYPE["body"][0])
        font.setBold(group is None)
        painter.setFont(font)
        color = palette.highlightedText().color() if selected else palette.text().color()
        if not group:
            color = palette.color(QtGui.QPalette.Active, QtGui.QPalette.Text)
        painter.setPen(color)
        text = painter.fontMetrics().elidedText(title, QtCore.Qt.ElideRight, rect.width())
        painter.drawText(rect, QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft, text)
        painter.restore()


class _IssueGrid(QtWidgets.QTableWidget):
    def __init__(self):
        super().__init__(0, 4)
        self.setObjectName("layout_problem_groups")
        self.setStyleSheet("QTableView#layout_problem_groups {background: palette(button);}")
        self.setAccessibleName("按原因分组的排版问题")
        self.setItemDelegate(_IssueDelegate(self))
        self.setSelectionMode(self.SelectionMode.SingleSelection)
        self.setEditTriggers(self.EditTrigger.NoEditTriggers)
        self.setTabKeyNavigation(False)
        self.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.setShowGrid(False)
        self.setMouseTracking(True)
        self.horizontalHeader().hide()
        self.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.Stretch)
        self.verticalHeader().hide()
        self.setVerticalScrollMode(self.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Ignored)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_rows()

    def _fit_rows(self):
        height = self.height() // max(1, self.rowCount())
        self.verticalHeader().setDefaultSectionSize(max(HEIGHT["compact"] + 6, min(HEIGHT["row"] + 6, height)))

    def populate(self, groups, previous_key):
        sections = {}
        for group in groups:
            reason, character = _section(group)
            sections.setdefault((group.severity, reason, bool(character)), []).append((character, group))
        self.clearSpans()
        self.setRowCount(0)
        first = selected = None
        for (severity, reason, characters), entries in sections.items():
            places = sum(len(g.diagnostics) for _, g in entries)
            unit = "字" if characters else "项"
            count = f"{len(entries)} {unit}" + (f" · {places} 处" if places else "")
            prefix = {"error": "需处理 · ", "info": "提示 · "}.get(severity, "")
            self._cell(0, prefix + reason, count, span=True)
            for i, (character, group) in enumerate(entries):
                column = i % self.columnCount() if characters else 0
                count = f"{len(group.diagnostics)}处" if group.diagnostics else ""
                item = self._cell(column, character or group.title, count, group, span=not characters)
                if first is None:
                    first = item
                if group.key == previous_key:
                    selected = item
            tail = len(entries) % self.columnCount()
            if characters and tail:
                for column in range(tail, self.columnCount()):
                    self._cell(column, "", "")
        self._fit_rows()
        if first:
            self.setCurrentItem(selected or first)
            if selected:
                self.scrollToItem(selected)
            else:
                self.scrollToTop()

    def _cell(self, column, text, count, group=None, *, span=False):
        if column == 0:
            self.insertRow(self.rowCount())
        row = self.rowCount() - 1
        item = QtWidgets.QTableWidgetItem(text)
        item.setData(QtCore.Qt.UserRole, group)
        item.setData(QtCore.Qt.UserRole + 1, count)
        description = f"{group.title if group else text}  {count}"
        item.setData(QtCore.Qt.AccessibleTextRole, description)
        item.setToolTip(description)
        if not group:
            item.setFlags(QtCore.Qt.NoItemFlags)
        self.setItem(row, column, item)
        if span:
            self.setSpan(row, 0, 1, self.columnCount())
        return item


def _label(text="", role=""):
    label = QtWidgets.QLabel(text)
    label.setTextFormat(QtCore.Qt.PlainText)
    label.setWordWrap(True)
    if role:
        label.setProperty("inkRole", role)
    return label


def _button(text, role="compact"):
    button = QtWidgets.QPushButton(text)
    button.setProperty("inkRole", role)
    return button


class ProblemsPanel(QtWidgets.QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.source = ""
        self.snapshot = None
        self.groups = self.filtered = ()
        self.position = 0
        self.failed = False
        self.base_summary = "排版完成后显示检查结果"
        self.line_starts = [0]
        column = QtWidgets.QVBoxLayout(self)
        column.setContentsMargins(12, 10, 12, 12)
        column.setSpacing(8)
        header = QtWidgets.QHBoxLayout()
        self.summary = _label(self.base_summary, "sectionTitle")
        self.summary.setObjectName("layout_problem_summary")
        header.addWidget(self.summary, 1)
        self.copy = _button("复制报告", "link")
        menu = QtWidgets.QMenu(self.copy)
        self.copy_all = menu.addAction("复制全部报告")
        self.copy_filtered = menu.addAction("复制筛选结果")
        self.copy_technical = menu.addAction("复制全部及技术详情")
        self.copy_all.triggered.connect(lambda: self.copy_report())
        self.copy_filtered.triggered.connect(lambda: self.copy_report(filtered=True))
        self.copy_technical.triggered.connect(lambda: self.copy_report(technical=True))
        self.copy.setMenu(menu)
        header.addWidget(self.copy)
        column.addLayout(header)
        self.export_state = _label(role="hint")
        column.addWidget(self.export_state)
        self.feedback = _label(role="hint")
        self.feedback.setProperty("inkTone", "success")
        self.feedback.hide()
        self.feedback_timer = QtCore.QTimer(self, singleShot=True, interval=3000)
        self.feedback_timer.timeout.connect(self.feedback.hide)
        column.addWidget(self.feedback)

        filters = QtWidgets.QHBoxLayout()
        self.filter = QtWidgets.QComboBox()
        self.filter.setAccessibleName("按问题类型筛选")
        for title, value in (("全部问题", "all"), ("需处理", "error"), ("可核对", "warning"), ("其他提示", "info")):
            self.filter.addItem(title, value)
        filters.addWidget(self.filter)
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText("查找字、原因或代码")
        self.search.setAccessibleName("搜索排版问题")
        self.search.setClearButtonEnabled(True)
        filters.addWidget(self.search, 1)
        column.addLayout(filters)

        self.pages = QtWidgets.QStackedWidget()
        self.list = _IssueGrid()
        self.pages.addWidget(self.list)
        self.technical = QtWidgets.QPlainTextEdit()
        self.technical.setAccessibleName("技术详情")
        self.technical.setReadOnly(True)
        self.technical.setTabChangesFocus(True)
        self.pages.addWidget(self.technical)
        self.empty = QtWidgets.QWidget()
        blank = QtWidgets.QVBoxLayout(self.empty)
        blank.addStretch()
        self.no_match = _label("没有符合筛选条件的问题。")
        self.no_match.setAlignment(QtCore.Qt.AlignCenter)
        blank.addWidget(self.no_match)
        self.clear_filters = _button("清除筛选", "link")
        self.clear_filters.clicked.connect(self.reset_filters)
        blank.addWidget(self.clear_filters, alignment=QtCore.Qt.AlignCenter)
        blank.addStretch()
        self.pages.addWidget(self.empty)
        column.addWidget(self.pages, 1)
        self.retry = _button("重试预览", "primary")
        self.retry.clicked.connect(self.retry_preview)
        column.addWidget(self.retry)

        self.detail = QtWidgets.QFrame()
        self.detail.setProperty("inkRole", "card")
        self.detail.setObjectName("issue_detail")
        info = QtWidgets.QVBoxLayout(self.detail)
        info.setContentsMargins(10, 10, 10, 10)
        info.setSpacing(6)
        self.title = _label(role="sectionTitle")
        info.addWidget(self.title)
        self.advice = _label(role="hint")
        info.addWidget(self.advice)
        occurrences = QtWidgets.QHBoxLayout()
        self.previous = _button("上一处")
        self.next = _button("下一处")
        self.counter = _label()
        self.counter.setAlignment(QtCore.Qt.AlignCenter)
        occurrences.addWidget(self.previous)
        occurrences.addWidget(self.counter, 1)
        occurrences.addWidget(self.next)
        info.addLayout(occurrences)
        self.location = _label(role="hint")
        self.location.setAlignment(QtCore.Qt.AlignCenter)
        info.addWidget(self.location)
        actions = QtWidgets.QHBoxLayout()
        self.technical_toggle = _button("技术详情", "link")
        self.technical_toggle.setCheckable(True)
        actions.addWidget(self.technical_toggle)
        actions.addStretch()
        self.locate = _button("定位到源码")
        self.locate.setObjectName("locate_layout_problem")
        actions.addWidget(self.locate)
        info.addLayout(actions)
        self.font_settings = _button("选择或补充字体…")
        info.addWidget(self.font_settings)
        info.addWidget(owner.repair_template_button)
        column.addWidget(self.detail)

        self.technical_toggle.toggled.connect(self.show_page)
        self.filter.currentIndexChanged.connect(self.rebuild)
        self.search.textChanged.connect(self.rebuild)
        self.list.currentItemChanged.connect(self.select)
        self.previous.clicked.connect(lambda: self.step(-1))
        self.next.clicked.connect(lambda: self.step(1))
        self.locate.clicked.connect(owner.navigate_diagnostic)
        self.font_settings.clicked.connect(self.open_font_settings)
        self.rebuild()

    def refresh(self, snapshot, source, *, differences=(), notice=""):
        self.snapshot, self.source = snapshot, source
        self.failed = False
        self.line_starts = [0] + [i + 1 for i, char in enumerate(source) if char == "\n"]
        groups = list(group_issues((*snapshot.diagnostics, *differences), source))
        if notice:
            groups.append(IssueGroup(("migration",), "旧项目已迁移，请另存新文件", "项目兼容", notice, "info"))
        self.groups = tuple(groups)
        self.base_summary = issue_count_text(self.groups) if self.groups else "检查通过，未发现排版问题"
        if snapshot.plotter_exportable:
            text = "可在导出窗口按用途和页码检查。"
        elif can_export_with_image_omission(snapshot):
            text = "写字机 SVG 可在确认后跳过参考图片。"
        else:
            text = "有问题的页面会阻止正常导出。导出窗口可检查选定范围，并列出可用操作。"
        self.export_state.setText(text)
        self.export_state.setVisible(not snapshot.plotter_exportable or not self.groups)
        self.rebuild()

    def clear_document(self):
        self.snapshot = None
        self.source = ""
        self.line_starts = [0]
        self.groups = ()
        self.failed = False
        self.base_summary = "排版完成后显示检查结果"
        self.export_state.clear()
        self.export_state.hide()
        self.rebuild()

    def set_failure(self, error, source):
        self.snapshot = None
        self.source = source
        self.line_starts = [0] + [i + 1 for i, char in enumerate(source) if char == "\n"]
        self.failed = True
        self.groups = group_issues((Diagnostic("preview-failed", str(error), SourceSpan(0, 0)),), source)
        self.base_summary = "预览未能完成 · 1 处需处理"
        self.export_state.setText("文档内容已保留。本次未生成可用快照。")
        self.export_state.show()
        self.retry.setEnabled(True)
        self.retry.setText("重试预览")
        self.rebuild()

    def retry_preview(self):
        self.retry.setEnabled(False)
        self.retry.setText("正在重试…")
        self.owner.schedule_layout()

    def reset_filters(self):
        with QtCore.QSignalBlocker(self.filter):
            self.filter.setCurrentIndex(0)
        with QtCore.QSignalBlocker(self.search):
            self.search.clear()
        self.rebuild()
        self.search.setFocus()

    def rebuild(self, *_):
        previous = self.current_group()
        key = previous.key if previous else None
        kind = self.filter.currentData()
        query = self.search.text().strip().casefold()
        matches = []
        for group in self.groups:
            if kind != "all" and group.severity != kind:
                continue
            if query:
                fields = [group.title, group.category, group.suggestion]
                if group.diagnostics:
                    fields.append(group.diagnostics[0].message)
                    if len(query) > 1:
                        fields.append(group.diagnostics[0].code)
                if query not in " ".join(fields).casefold():
                    continue
            matches.append(group)
        self.filtered = tuple(matches)
        self.feedback.hide()
        self.copy.setEnabled(bool(self.groups))
        self.copy_all.setText(f"复制全部报告（{len(self.groups)} 项）")
        self.copy_filtered.setText(f"复制筛选结果（{len(matches)} 项）")
        self.copy_filtered.setEnabled(bool(matches))
        count = f"（{len(self.groups)}）" if self.groups else ""
        if hasattr(self.owner, "problems_button"):
            self.owner.problems_button.setText("查看问题" + count)
            self.owner.problems_button.setAccessibleName("查看排版问题" + count)
        self.filter.setVisible(not self.failed)
        self.search.setVisible(not self.failed)
        self.retry.setVisible(self.failed)
        self.clear_filters.setVisible(bool(self.groups and not matches and not self.failed))
        self.no_match.setVisible(bool(self.groups))
        with QtCore.QSignalBlocker(self.list):
            self.list.populate(() if self.failed else matches, key)
        current = self.current_group()
        if not current or current.key != key:
            self.position = 0
            self.technical_toggle.setChecked(False)
        elif self.position >= len(current.diagnostics):
            self.position = 0
        self.update_detail()

    def current_group(self):
        if self.failed:
            return self.groups[0]
        item = self.list.currentItem()
        return item.data(QtCore.Qt.UserRole) if item else None

    def select(self, *_):
        self.position = 0
        self.update_detail()

    def step(self, delta):
        group = self.current_group()
        if group and len(group.diagnostics) > 1 and self.next.isEnabled():
            self.position = (self.position + delta) % len(group.diagnostics)
            self.update_detail()
            if self.locate.isEnabled():
                # Space must keep operating the button, even after a source selection.
                self.owner.navigate_diagnostic(focus=False)

    def location_text(self, diagnostic):
        offset = min(len(self.source), max(0, diagnostic.span.start))
        line = bisect_right(self.line_starts, offset)
        text = f"第 {line} 行，第 {offset - self.line_starts[line - 1] + 1} 列"
        if diagnostic.span.end <= diagnostic.span.start:
            text = "模板或全局设置（无对应源码）"
        page = getattr(getattr(diagnostic, "target", None), "page_index", None)
        if page is not None:
            text += f" · 第 {page + 1} 页"
        elif getattr(diagnostic, "page_indices", ()):
            pages = "、".join(str(index + 1) for index in diagnostic.page_indices)
            text += f" · 第 {pages} 页"
        return text

    def show_page(self):
        viewing = self.technical_toggle.isChecked()
        self.technical_toggle.setText("返回列表" if viewing else "技术详情")
        if self.failed or viewing:
            self.pages.setCurrentWidget(self.technical)
        else:
            self.pages.setCurrentWidget(self.list if self.filtered else self.empty)

    def update_detail(self):
        group = self.current_group()
        diagnostic = group.diagnostics[self.position] if group and group.diagnostics else None
        if diagnostic and not self.failed:
            for i in range(self.owner.diagnostic_picker.count()):
                if self.owner.diagnostic_picker.itemData(i) is diagnostic:
                    self.owner.diagnostic_picker.setCurrentIndex(i)
                    break
        self.detail.setVisible(bool(group and not self.failed))
        self.title.setText(group.title if group else "")
        self.advice.setText(group.suggestion if group else "")
        self.counter.setVisible(bool(diagnostic))
        self.counter.setText(f"{self.position + 1} / {len(group.diagnostics)} 处" if diagnostic else "")
        self.location.setVisible(bool(diagnostic))
        self.location.setText(self.location_text(diagnostic) if diagnostic else "")
        details = diagnostic.code + "\n" + diagnostic.message if diagnostic else ""
        if self.failed:
            details = diagnostic.message
        elif diagnostic and group.related:
            details += "\n\n已归并的关联诊断：\n" + "\n".join(
                d.code + ": " + d.message for d in group.related
                if diagnostic.span.start >= d.span.start and diagnostic.span.end <= d.span.end)
        self.technical.setPlainText(details)
        self.technical.setAccessibleName("预览失败原因" if self.failed else "技术详情")
        self.font_settings.setVisible(bool(group and group.key[1:2] == ("asset-missing",)))
        self.owner.repair_template_button.setVisible(bool(diagnostic and getattr(diagnostic, "target", None)))
        self.technical_toggle.setVisible(diagnostic is not None)
        self.locate.setVisible(bool(diagnostic and diagnostic.span.end > diagnostic.span.start))
        self.show_page()
        self.readiness_changed()

    def readiness_changed(self):
        active = bool(self.owner.canvas.isEnabled() and not self.owner.source_syncing)
        group = self.current_group()
        diagnostic = group.diagnostics[self.position] if group and group.diagnostics else None
        stale = self.snapshot is not None and not active
        self.summary.setText(self.base_summary + ("（正在重排）" if stale else ""))
        self.locate.setEnabled(bool(active and diagnostic and diagnostic.span.end > diagnostic.span.start))
        multiple = bool(group and len(group.diagnostics) > 1)
        for button in (self.previous, self.next):
            button.setVisible(multiple)
            button.setEnabled(active and multiple)
        self.font_settings.setEnabled(active)
        self.list.setEnabled(not stale)

    def open_font_settings(self):
        from ..resources_ui import open_management
        open_management(self.owner, "fonts")

    def copy_report(self, *, filtered=False, technical=False):
        groups = self.filtered if filtered else self.groups
        if not groups:
            return
        scope = "筛选结果" if filtered else "全部报告"
        summary = issue_count_text(groups) if filtered else self.summary.text()
        lines = ["InkStruct 排版问题报告", summary, self.export_state.text()]
        if self.snapshot is not None and not self.owner.canvas.isEnabled():
            lines.append("此报告来自上次预览，当前内容正在重排。")
        for group in groups:
            lines.extend(("", issue_line(group) if group.diagnostics else group.title + "。" + group.suggestion))
            if technical:
                for diagnostic in (*group.diagnostics, *group.related):
                    lines.append(f"- {self.location_text(diagnostic)} [{diagnostic.code}] {diagnostic.message}")
            elif self.failed:
                lines.append(group.diagnostics[0].message)
            elif group.diagnostics:
                lines.append(f"首处位置 · {self.location_text(group.diagnostics[0])}")
        QtWidgets.QApplication.clipboard().setText("\n".join(lines))
        suffix = "，含技术详情" if technical else ""
        self.feedback.setText(f"已复制{scope}（{len(groups)} 项{suffix}）")
        self.feedback.show()
        self.feedback_timer.start()
