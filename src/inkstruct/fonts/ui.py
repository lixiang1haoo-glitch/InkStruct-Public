"""Font library and publication UI; generator inputs stay outside the package."""

from __future__ import annotations

from pathlib import Path

from PySide6 import QtCore, QtWidgets

from ..settings_pages import section
from ..symbol_catalog import SYMBOL_GROUPS
from ..theme import set_tone
from ..writer_links import WriterLinkRequired, WriterLinks
from . import capacity, exchange_codec
from .core import FontPackage, to_user
from .library import LocalFontConsent, entry, fingerprint, import_font, publish_font
from .management_ui import DEFAULT_FONT_LABEL, DEFAULT_FONT_ROLE, FontList, FontManagement
from .publication import (COVERAGE, GROUPS, PublicationInputsChanged, batch_label, display_coverage, generated_batches, publication_stamp,
                          require_publication_stamp, review_selection, rule_rows)
from .publication_rules import PublicationRules


class Signals(QtCore.QObject):
    completed = QtCore.Signal(object)
    failed = QtCore.Signal(str)
    progress = QtCore.Signal(object)


class Job(QtCore.QRunnable):
    def __init__(self, function):
        super().__init__()
        self.function = function
        self.signals = Signals()

    def run(self):
        try:
            self.signals.completed.emit(self.function(self.signals.progress.emit))
        except Exception as error:  # noqa: BLE001 - transport worker failures to UI
            self.signals.failed.emit(str(error))


class FontLibrary(FontManagement, QtWidgets.QWidget):
    use_requested = QtCore.Signal(str)

    def __init__(self, root):
        super().__init__()
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.job = None
        self.review_job = None
        self.review = None
        self.review_revision = 0
        self.attempted_review = None
        self.group_choices = {}
        self.rule_settings = PublicationRules()
        self.watch_job = None
        self.review_stamp = None
        self.review_result = None
        self.review_groups = None
        self.capture_root_provider = None
        self.last_result = None
        self.font_entries = {}
        layout = QtWidgets.QVBoxLayout(self)
        heading = QtWidgets.QHBoxLayout()
        title = QtWidgets.QLabel("我的字体")
        title.setProperty("inkRole", "title")
        heading.addWidget(title)
        heading.addStretch()
        self.import_button = QtWidgets.QToolButton()
        self.import_button.setText("导入字体…")
        self.import_button.setPopupMode(QtWidgets.QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        menu = QtWidgets.QMenu(self.import_button)
        menu.addAction("导入旧字体并携带压力与时间…", lambda: self.import_font(include_dynamics=True))
        self.import_button.setMenu(menu)
        self.import_button.setObjectName("font_import")
        self.import_button.clicked.connect(self.import_font)
        self.create_button = QtWidgets.QPushButton("制作字体…")
        self.create_button.setObjectName("font_create")
        self.create_button.clicked.connect(self.open_publication)
        heading.addWidget(self.import_button)
        heading.addWidget(self.create_button)
        layout.addLayout(heading)
        self.migration_tip = QtWidgets.QWidget()
        tip_row = QtWidgets.QHBoxLayout(self.migration_tip)
        self.migration_label = QtWidgets.QLabel()
        self.migration_label.setWordWrap(True)
        self.migration_label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        tip_row.addWidget(self.migration_label, 1)
        convert = QtWidgets.QPushButton("转换并保留原包…")
        convert.clicked.connect(lambda: self.convert_installed(self.suggested_font))
        tip_row.addWidget(convert)
        dismiss = QtWidgets.QPushButton("跳过提示")
        dismiss.clicked.connect(self.dismiss_migration_tip)
        tip_row.addWidget(dismiss)
        self.migration_settings = QtCore.QSettings("InkStruct", "FontLibrary")
        self.suggested_font = None
        self.migration_tip.hide()
        layout.addWidget(self.migration_tip)
        self.list = FontList()
        self.list.setObjectName("installed_fonts")
        self.list.setSpacing(6)
        layout.addWidget(self.list, 1)
        self.detail = QtWidgets.QLabel("还没有字体。可导入字体包，或从已完成的生成结果制作字体。")
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail)
        self.use_button = QtWidgets.QPushButton("用于当前文档…")
        self.use_button.setObjectName("font_use_document")
        self.use_button.setMinimumWidth(self.use_button.fontMetrics().horizontalAdvance(self.use_button.text()) + 36)
        self.use_button.setToolTip("先检查对当前文档的影响，再确认应用。")
        self.use_button.clicked.connect(self.use)
        self.selection_buttons = [self.use_button]
        self.buttons = [self.import_button, self.create_button, self.use_button]
        self.publication = QtWidgets.QDialog(self)
        self.publication.setWindowTitle("制作字体包")
        self.publication.setModal(True)
        self.setup_publication()
        self.progress = QtWidgets.QLabel("")
        layout.addWidget(self.progress)
        self.progress.setWordWrap(True)
        self.writer.textChanged.connect(self.author_chosen)
        for field in (self.name, self.run):
            field.textChanged.connect(self.invalidate_publication)
        self.symbols.textChanged.connect(self.reset_publication_rules)
        self.publication.finished.connect(self.reset_publication_rules)
        self.review_timer = QtCore.QTimer(self, interval=150, singleShot=True)
        self.review_timer.timeout.connect(self.recalculate_publication)
        self.watch_timer = QtCore.QTimer(self, interval=1800)
        self.watch_timer.timeout.connect(self.watch_publication)
        self.watch_timer.start()
        self.list.currentItemChanged.connect(self.describe)
        self.setup_management()
        self.refresh()

    def setup_publication(self):
        self.publication.resize(800, 650)
        layout = QtWidgets.QVBoxLayout(self.publication)
        layout.setContentsMargins(24, 16, 24, 16)
        layout.setSpacing(10)
        title = QtWidgets.QLabel("制作字体包")
        title.setProperty("inkRole", "title")
        layout.addWidget(title)
        self.publication_fields = QtWidgets.QWidget()
        fields = QtWidgets.QGridLayout(self.publication_fields)
        fields.setContentsMargins(0, 0, 0, 0)
        self.author = QtWidgets.QComboBox()
        self.author.setEditable(True)
        self.author.setInsertPolicy(QtWidgets.QComboBox.InsertPolicy.NoInsert)
        self.writer = self.author.lineEdit()
        self.writer.setPlaceholderText("选择或输入书写者 ID")
        self.publication_author = ""
        self.name = QtWidgets.QLineEdit("我的手写体")
        for column, (label, field) in enumerate((("书写者", self.author), ("字体名称", self.name))):
            caption = QtWidgets.QLabel(label)
            caption.setBuddy(field)
            fields.addWidget(caption, 0, column)
            fields.addWidget(field, 1, column)
        fields.setColumnStretch(1, 2)
        fields.setColumnStretch(0, 1)
        layout.addWidget(self.publication_fields)

        def heading(text):
            label = QtWidgets.QLabel(text)
            label.setProperty("inkRole", "sectionTitle")
            layout.addWidget(label)

        heading("字体素材")
        self.materials = QtWidgets.QWidget()
        sources = QtWidgets.QGridLayout(self.materials)
        sources.setContentsMargins(0, 0, 0, 0)
        sources.setColumnStretch(1, 1)
        self.run = QtWidgets.QLineEdit(self.publication)
        self.symbols = QtWidgets.QLineEdit(self.publication)
        self.run.hide()
        self.symbols.hide()
        self.batch_summary = QtWidgets.QLabel()
        self.samples_summary = QtWidgets.QLabel()
        self.change_batch = QtWidgets.QPushButton("更换批次")
        self.batch_menu = QtWidgets.QMenu(self.change_batch)
        self.change_batch.setMenu(self.batch_menu)
        self.batch_menu.aboutToShow.connect(self.refresh_publication_batches)
        self.add_samples = QtWidgets.QPushButton("添加样本")
        self.add_samples.clicked.connect(lambda: self.choose(self.symbols, "symbol"))
        for i, (text, summary, button) in enumerate((
                ("汉字", self.batch_summary, self.change_batch),
                ("标点与扩展", self.samples_summary, self.add_samples))):
            summary.setTextFormat(QtCore.Qt.PlainText)
            summary.setWordWrap(True)
            sources.addWidget(QtWidgets.QLabel(text), i, 0)
            sources.addWidget(summary, i, 1)
            sources.addWidget(button, i, 2)
        layout.addWidget(self.materials)

        heading("加入字体的内容")
        self.inventory = QtWidgets.QStackedWidget()
        layout.addWidget(self.inventory, 1)
        check = QtWidgets.QWidget()
        checking = QtWidgets.QVBoxLayout(check)
        self.coverage_summary = QtWidgets.QLabel()
        self.coverage_summary.setTextFormat(QtCore.Qt.PlainText)
        self.coverage_summary.setWordWrap(True)
        checking.addWidget(self.coverage_summary)
        self.check_progress = QtWidgets.QProgressBar()
        self.check_progress.setRange(0, 1)
        self.check_progress.setTextVisible(False)
        checking.addWidget(self.check_progress)
        checking.addStretch()
        self.inventory.addWidget(check)
        self.group_rows = {}
        self.more_expanded = False
        self.contents = QtWidgets.QTreeWidget()
        self.contents.setAccessibleName("加入字体的内容")
        self.contents.setColumnCount(2)
        self.contents.setHeaderHidden(True)
        self.contents.setColumnWidth(0, 210)
        self.contents.setWordWrap(True)
        self.contents.setTextElideMode(QtCore.Qt.ElideNone)
        self.contents.setMinimumHeight(130)
        self.contents.setStyleSheet("QTreeView::item { padding: 4px 0; }")
        self.contents.itemChanged.connect(self.publication_groups_changed)
        self.contents.itemExpanded.connect(self.remember_expansion)
        self.contents.itemCollapsed.connect(self.remember_expansion)
        self.inventory.addWidget(self.contents)

        self.generation_choices = {}
        self.generation_filter = QtWidgets.QWidget()
        category_row = QtWidgets.QHBoxLayout(self.generation_filter)
        category_row.setContentsMargins(0, 0, 0, 0)
        category_row.addWidget(QtWidgets.QLabel("入包字形"))
        for code, label in (("R", "整字回放"), ("P", "纯部件"), ("A","原录含单笔"), ("M", "混合"), ("S", "仅参考字形")):
            choice = QtWidgets.QCheckBox(label)
            choice.setChecked(code in {"R", "P", "A"})
            self.generation_choices[code] = choice
            category_row.addWidget(choice)
            choice.toggled.connect(self.invalidate_publication)
        category_row.addStretch()
        layout.addWidget(self.generation_filter)
        self.options = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(self.options)
        self.options_toggle = section(layout, "更多制作选项", self.options)
        self.kind = QtWidgets.QComboBox()
        self.kind.addItem("用户版 · 用于排版与分享", "user")
        self.kind.addItem("开发者版 · 附来源详情", "developer")
        form.addRow("包类型", self.kind)
        self.local_capacity = QtWidgets.QCheckBox("使用本机大容量模式")
        self.local_capacity.setToolTip("保留全部候选，可单独导出符合通用 v1 规格的副本。")
        form.addRow(self.local_capacity)
        self.rules_button = QtWidgets.QPushButton("复用与合成规则…")
        self.rules_button.clicked.connect(self.show_publication_rules)
        form.addRow(self.rules_button)
        self.writer_links = WriterLinks(self.root.parent)
        self.writer_link = None
        self.confirm_writer_button = QtWidgets.QPushButton("核对并关联书写者…")
        self.confirm_writer_button.clicked.connect(self.confirm_writer_link)
        self.confirm_writer_button.hide()
        layout.addWidget(self.confirm_writer_button)
        footer = QtWidgets.QHBoxLayout()
        self.publication_progress = QtWidgets.QLabel()
        self.publication_progress.setWordWrap(True)
        self.publication_progress.setTextFormat(QtCore.Qt.PlainText)
        footer.addWidget(self.publication_progress, 1)
        close = QtWidgets.QPushButton("取消")
        close.clicked.connect(self.publication.reject)
        self.build_button = QtWidgets.QPushButton("制作并加入字体库")
        self.build_button.setProperty("inkRole", "primary")
        self.build_button.clicked.connect(self.build)
        for button in (close, self.build_button):
            button.setAutoDefault(False)
            footer.addWidget(button)
        layout.addLayout(footer)
        self.buttons.append(self.build_button)

    def remember_expansion(self, item):
        if item is self.more_categories:
            self.more_expanded = item.isExpanded()

    def show_check(self, message):
        self.inventory.setCurrentIndex(0)
        self.coverage_summary.setText(message)
        self.check_progress.setValue(0)
        self.check_progress.setVisible(False)

    def open_publication(self):
        if self.job:
            return
        from ..capture_management import CaptureCatalog
        current = self.writer.text()
        with QtCore.QSignalBlocker(self.author), QtCore.QSignalBlocker(self.writer):
            self.author.clear()
            if self.capture_root_provider:
                try:
                    writers = CaptureCatalog(self.capture_root_provider()).writers()
                    self.author.addItems(sorted(writers))
                except (ValueError, OSError) as error:
                    self.set_progress(str(error))
            self.author.setEditText(current)
        self.author_chosen()
        self.more_expanded = False
        self.options_toggle.setChecked(False)
        self.local_capacity.setChecked(False)
        self.publication.show()
        self.publication.raise_()
        self.invalidate_publication()
        (self.name if current else self.writer).setFocus()

    def prepare_publication(self, run, writer):
        if self.job:
            return False
        self.writer.setText(writer)
        self.author_chosen()
        self.run.setText(str(run))
        self.name.setText(writer + " 手写体")
        self.open_publication()
        return True

    def author_chosen(self, *_):
        from ..capture_management import valid_writer

        writer = self.writer.text().strip()
        if writer == self.publication_author:
            return
        self.publication_author = writer
        self.rule_settings = PublicationRules()
        self.group_choices.clear()
        self.run.clear()
        self.symbols.clear()
        if valid_writer(writer):
            if self.capture_root_provider:
                root = Path(self.capture_root_provider()) / "symbol_collection"
                if (root / "samples" / writer).is_dir():
                    self.symbols.setText(str(root))
        self.invalidate_publication()

    def refresh_publication_batches(self):
        from ..capture_management import valid_writer

        writer = self.writer.text().strip()
        menu = self.batch_menu
        menu.clear()
        if valid_writer(writer):
            for label, path in generated_batches(self.root.parent / "generation" / "outputs", writer):
                action = menu.addAction(label)
                action.setToolTip(str(path))
                action.triggered.connect(lambda checked=False, p=path: self.run.setText(str(p)))
        menu.addAction("选择外部批次…", lambda: self.choose(self.run, "dir"))
        if self.run.text():
            menu.addAction("不加入汉字批次", self.run.clear)

    def selected_rules(self):
        from dataclasses import replace
        return replace(self.rule_settings, generation_categories=frozenset(
            key for key, box in self.generation_choices.items() if box.isChecked()))

    def publication_inputs(self):
        return tuple(field.text().strip() for field in (self.writer, self.run, self.symbols, self.name))

    def publication_ready(self):
        from ..capture_management import valid_writer

        writer, run, symbols, _ = self.publication_inputs()
        return (valid_writer(writer) and bool(run or symbols)
                and (not run or Path(run).is_dir()) and (not symbols or Path(symbols).exists()))

    def reset_publication_rules(self, *_):
        self.rule_settings = PublicationRules()
        self.invalidate_publication()

    def invalidate_publication(self, *_):
        self.review_revision += 1
        self.writer_link = None
        self.confirm_writer_button.hide()
        self.review = self.review_stamp = self.review_result = self.review_groups = None
        with QtCore.QSignalBlocker(self.contents):
            self.contents.clear()
        self.group_rows.clear()
        writer, run, symbols, _ = self.publication_inputs()
        self.batch_summary.setText(Path(run).name if run else "未选择汉字批次")
        self.batch_summary.setToolTip(run)
        source_name = Path(symbols).name if symbols else "未添加采集样本"
        if symbols and self.capture_root_provider and Path(symbols) == Path(self.capture_root_provider()) / "symbol_collection":
            source_name = f"{writer} 的采集样本"
        self.samples_summary.setText(source_name)
        self.samples_summary.setToolTip(symbols)
        self.review_timer.stop()
        if self.publication.isVisible():
            ready = self.publication_ready()
            self.publication_progress.clear()
            set_tone(self.publication_progress, "")
            if ready:
                self.show_check("正在检查汉字批次与采集样本…")
            elif run and not Path(run).is_dir():
                self.show_check("找不到汉字批次目录，请点击「更换批次」。")
            elif symbols and not Path(symbols).exists():
                self.show_check("找不到采集样本，请点击「添加样本」重新选择。")
            else:
                self.show_check("请选择有效的书写者，并通过「更换批次」或「添加样本」选择素材。")
            self.review_timer.start()
        self.update_actions()

    def recalculate_publication(self):
        if (not self.publication.isVisible() or not self.publication_ready() or self.job
                or self.review_job or self.attempted_review == self.review_revision):
            return
        inputs = self.publication_inputs()
        writer, run, symbols, name = inputs
        revision = self.attempted_review = self.review_revision
        reviewed_stamp = self.review_stamp
        groups = self.selected_publication_groups() if self.review is not None else None
        rules = self.selected_rules()

        def work(emit):
            def progress(label, done, total):
                if revision != self.review_revision:
                    raise PublicationInputsChanged()
                emit((label, done, total))

            stamp = reviewed_stamp
            try:
                if stamp is None:
                    stamp = publication_stamp(writer, run, symbols, progress=progress)
                else:
                    require_publication_stamp(writer, run, symbols, stamp, progress=progress)
                result = review_selection(writer, run, symbols, name, groups, rules=rules,
                                          writer_links=self.writer_links, progress=progress)
                require_publication_stamp(writer, run, symbols, stamp, progress=progress)
                return revision, inputs, stamp, groups, result, None
            except Exception as error:  # Carry the request identity with failures too.
                return revision, inputs, stamp, groups, None, error

        job = self.review_job = Job(work)
        def display_progress(value):
            if revision != self.review_revision or self.review_job is not job:
                return
            label, done, total = value
            self.coverage_summary.setText(f"{label} · {done:,} / {total:,}" if total else label)
            self.check_progress.setVisible(total > 0)
            if total:
                self.check_progress.setRange(0, total)
                self.check_progress.setValue(done)

        job.signals.progress.connect(display_progress)
        job.signals.completed.connect(self.publication_reviewed)
        self.show_check("正在检查汉字批次与采集样本…")
        self.publication_progress.clear()
        set_tone(self.publication_progress, "")
        self.update_actions()
        QtCore.QThreadPool.globalInstance().start(job)

    def publication_reviewed(self, response):
        self.review_job = None
        revision, inputs, stamp, groups, result, error = response
        if revision != self.review_revision or inputs != self.publication_inputs():
            self.update_actions()
            self.review_timer.start()
            return
        if isinstance(error, PublicationInputsChanged):
            self.invalidate_publication()
            return
        self.review_stamp = stamp
        if result is None:
            self.show_check("检查失败：" + str(error))
            self.publication_progress.setText("请核对书写者，或重新选择批次、样本。")
            if isinstance(error, WriterLinkRequired):
                self.writer_link = error.link
                self.confirm_writer_button.show()
            set_tone(self.publication_progress, "danger")
            self.update_actions()
            return
        self.review = inputs
        if groups is None:
            self.unselected_issues = {}
            for item in result["issues"]:
                self.unselected_issues.setdefault(item["group"], []).append(item)
            self.create_publication_rows(result)
            groups = self.selected_publication_groups()
            all_groups = {key[0] for key in result["coverage"]}
            if groups != all_groups:
                self.review_revision += 1
                self.recalculate_publication()
                return
        self.review_groups, self.review_result = groups, result
        partial = self.show_publication_coverage(result)
        self.inventory.setCurrentWidget(self.contents)
        if not self.name.text().strip():
            self.publication_progress.setText("请填写字体名称。")
        elif not result["coverage"]:
            self.publication_progress.setText("请勾选有可用字形的类别，或添加样本。")
        else:
            self.publication_progress.setText("可使用现有字符制作" if partial else "所选类别已就绪")
        set_tone(self.publication_progress, "")
        self.update_actions()

    def confirm_writer_link(self):
        link = self.writer_link
        if link is None:
            return
        _, run, symbols, _ = self.publication_inputs()
        source = link.symbols
        box = QtWidgets.QMessageBox(self.publication)
        box.setWindowTitle('确认两份来源为同一书写者')
        box.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        box.setText(f'汉字批次  {Path(run).name}\n书写者 ID  {link.target_writer}\n\n'
                    f'扩展样本  {Path(symbols).name}\n原书写者 ID  {source.writer}\n'
                    f'{source.count} 份样本，{len(source.characters)} 个字符\n\n'
                    '请确认上述两份来源均由同一人书写。本机记录只适用于这个批次和这组样本。')
        box.setDetailedText(f'{run}\n{symbols}\n\n字符范围\n{source.characters}\n\n样本 SHA-256\n{source.sha256}')
        buttons = QtWidgets.QMessageBox.StandardButton
        box.setStandardButtons(buttons.Yes | buttons.Cancel)
        box.setDefaultButton(buttons.Cancel)
        if box.exec() == buttons.Yes and link == self.writer_link:
            try:
                self.writer_links.confirm(link)
            except (OSError, ValueError) as error:
                self.failed(str(error))
            else:
                self.invalidate_publication()

    def create_publication_rows(self, result):
        available = {group for group, _, _ in result["coverage"]}
        self.available_members = {}
        for group, _, char in result["coverage"]:
            self.available_members.setdefault(group, set()).add(char)
        invalid = {item["group"] for item in result["issues"] if item.get("invalid")}
        with QtCore.QSignalBlocker(self.contents):
            self.contents.clear()
            self.group_rows.clear()
            primary = {"han": "汉字", "latin_upright": GROUPS["latin_upright"], "digits": GROUPS["digits"]}
            self.more_categories = QtWidgets.QTreeWidgetItem(["更多字符类别"])
            for key, label in (primary | GROUPS).items():
                row = QtWidgets.QTreeWidgetItem(self.contents if key in primary else self.more_categories, [label])
                self.group_rows[key] = row
                row.setData(0, QtCore.Qt.ItemDataRole.UserRole, key)
                if key in available or key in invalid or (key in SYMBOL_GROUPS and self.symbols.text().strip()):
                    checked = self.group_choices.get(key, key in available and key not in invalid)
                    row.setCheckState(0, QtCore.Qt.Checked if checked else QtCore.Qt.Unchecked)
                else:
                    row.setFlags(row.flags() & ~QtCore.Qt.ItemFlag.ItemIsUserCheckable)
                if key == "han":
                    row.setToolTip(0, self.run.text())
                else:
                    row.setToolTip(0, self.symbols.text())
            self.contents.addTopLevelItem(self.more_categories)
            self.more_categories.setExpanded(self.more_expanded)
        batch = result["batch"]
        if batch:
            self.batch_summary.setText(f"{batch['date']:%Y-%m-%d %H:%M} 生成 · {len(batch['characters']):,} 字")
            self.batch_summary.setToolTip(batch_label(batch) + "\n" + self.run.text())

    def show_publication_coverage(self, result):
        from collections import Counter, defaultdict

        coverage, issues = display_coverage(result["coverage"]), result["issues"]
        by_group = defaultdict(dict)
        for (group, kind, char), count in coverage.items():
            by_group[group].setdefault(char, Counter())[kind] += count
        origins = ("recorded", "shared", "constructed")

        def details(row, label, characters):
            chars = list(characters)
            for i in range(0, len(chars), 24):
                text = label + " · " + " ".join(chars[i:i + 24])
                child = QtWidgets.QTreeWidgetItem(row, [text])
                child.setFirstColumnSpanned(True)
                child.setToolTip(0, text)

        with QtCore.QSignalBlocker(self.contents):
            partial = False
            for key, row in self.group_rows.items():
                row.takeChildren()
                checked = key in self.review_groups
                available = by_group[key]
                if key == "han":
                    row.setText(0, "汉字")
                    row.setText(1, "未选择批次")
                    batch = result["batch"]
                    if batch:
                        row.setText(1, f"{len(batch['characters']):,} 字已生成")
                        details(row, "核验", ["制包时核验汉字来源与包完整性"])
                        details(row, "已完成范围", batch["characters"])
                        details(row, "失败", [item["character"] for item in batch["failed"]])
                        details(row, "未完成", batch["pending"])
                    continue
                group_issues = [item for item in issues if item["group"] == key] if checked else self.unselected_issues.get(key, [])
                by_char = defaultdict(list)
                for item in group_issues:
                    by_char[item["target"]].append(item)
                catalog = SYMBOL_GROUPS[key][1] if key in SYMBOL_GROUPS else ""
                known = self.available_members.get(key, set()) | set(available) | set(by_char)
                members = tuple(dict.fromkeys((*catalog, *sorted(known))))
                usable = set(available) if checked else self.available_members.get(key, set())
                missing = [char for char in members if char not in usable]
                summary = f"{len(usable)} / {len(members)} 个可用" if members else "暂无样本"
                if checked and missing:
                    summary += "\n缺少 " + "、".join(missing)
                    partial = True
                row.setText(1, summary)
                for char in members:
                    counts = available.get(char, Counter())
                    problems = by_char[char]
                    failed = sum(bool(item.get("invalid")) for item in problems)
                    selectable = row.flags() & QtCore.Qt.ItemFlag.ItemIsUserCheckable
                    status = ("未勾选" if not checked and selectable else f"可入包 · {sum(counts.values())} 份"
                              if counts else "未通过校验" if failed else "缺失")
                    counts_text = " · ".join(f"{COVERAGE[k]} {counts[k]} 份" for k in origins if counts[k])
                    text = " · ".join(filter(None, (f"{char} · U+{ord(char):04X}", status, counts_text)))
                    if failed:
                        text += f" · 未通过校验 {failed} 份"
                    child = QtWidgets.QTreeWidgetItem(row, [text])
                    child.setFirstColumnSpanned(True)
                    if problems:
                        child.setToolTip(0, "\n".join(item["reason"] +
                            (f" · {item['source']}" if item.get("source") else "") for item in problems))
        return partial

    def show_publication_rules(self):
        if not self.review_result:
            return
        from .publication_rules_ui import PublicationRulesDialog

        revision = self.review_revision
        result = self.review_result
        evidence = result["rule_evidence"]
        rows = rule_rows(result["coverage"], self.review_groups, evidence, result["issues"],
                         bool(self.symbols.text().strip()), self.rule_settings)
        dialog = PublicationRulesDialog(rows, evidence, self.rule_settings, self.publication)
        accepted = dialog.exec() == QtWidgets.QDialog.Accepted
        settings = dialog.settings()
        dialog.deleteLater()
        if not accepted:
            return
        if revision != self.review_revision:
            self.publication_progress.setText("来源已变化。请重新打开规则窗口核对供体。")
            return
        if settings != self.rule_settings:
            self.rule_settings = settings
            self.invalidate_publication()

    def publication_groups_changed(self, item, column):
        if column != 0 or item.data(0, QtCore.Qt.UserRole) not in self.group_rows:
            return
        key = item.data(0, QtCore.Qt.ItemDataRole.UserRole)
        self.group_choices[key] = item.checkState(0) == QtCore.Qt.Checked
        self.review_revision += 1
        self.review_result = None
        self.show_check("正在检查所选类别…")
        self.publication_progress.clear()
        self.update_actions()
        self.review_timer.start()

    def watch_publication(self):
        if not self.publication.isVisible() or self.job or self.review_job or self.watch_job:
            return
        if self.review_stamp is None:
            self.recalculate_publication()
            return
        stamp, inputs = self.review_stamp, self.publication_inputs()

        def work(_):
            try:
                require_publication_stamp(*inputs[:3], stamp)
                return stamp, True
            except (ValueError, OSError):
                return stamp, False

        self.watch_job = Job(work)
        self.watch_job.signals.completed.connect(self.publication_watched)
        QtCore.QThreadPool.globalInstance().start(self.watch_job)

    def publication_watched(self, result):
        self.watch_job = None
        stamp, valid = result
        if not valid and self.review_stamp is stamp:
            self.invalidate_publication()
            self.publication_progress.setText("来源已变化，正在重新核对清单…")

    def selected_publication_groups(self):
        return {key for key, row in self.group_rows.items() if row.checkState(0) == QtCore.Qt.Checked}

    def update_actions(self):
        for button in self.buttons:
            button.setEnabled(self.job is None)
        selected = self.list.currentItem() is not None
        for button in self.selection_buttons:
            button.setEnabled(self.job is None and selected)
        if selected and hasattr(self, 'catalog'):
            data = self.catalog.get(self.selected().name, {})
            if data.get('archived') or data.get('error') or not self.metadata_for(self.selected()):
                for button in self.selection_buttons:
                    button.setEnabled(False)
        if hasattr(self, 'more_button'):
            self.more_button.setEnabled(self.job is None)
            self.refresh_button.setEnabled(self.job is None)
            self.retry_button.setEnabled(self.job is None)
            self.folder_action.setEnabled(self.job is None and selected)
            self.rename_action.setEnabled(self.job is None and selected)
            self.archive_action.setEnabled(self.job is None and selected)
            self.convert_action.setEnabled(selected and self.use_button.isEnabled()
                                           and self.can_convert(self.selected()))
            self.migration_tip.setEnabled(self.job is None)
        # Keep one main action; the same browser also serves the font picker.
        for button, primary in ((self.import_button, not self.use_button.isEnabled()),
                                (self.use_button, self.use_button.isEnabled())):
            role = 'primary' if primary else ''
            if button.property('inkRole') != role:
                button.setProperty('inkRole', role)
                button.style().unpolish(button)
                button.style().polish(button)
        idle = self.job is None and self.review_job is None
        self.build_button.setEnabled(idle and self.review_result is not None and bool(self.name.text().strip())
                                     and bool(self.review_result["coverage"]))
        self.rules_button.setEnabled(idle and self.review_result is not None)
        batch = (self.review_result or {}).get("batch") or {}
        if self.review_result is not None or not self.run.text():
            self.generation_filter.setVisible(batch.get("categories") is not None)
        self.generation_filter.setEnabled(self.job is None)
        for fields in (self.publication_fields, self.materials, self.options):
            fields.setEnabled(self.job is None)
        self.contents.setEnabled(self.review is not None and self.job is None)

    def set_progress(self, message):
        self.progress.setText(message)
        self.publication_progress.setText(message)

    def selected(self):
        item = self.list.currentItem()
        if not item:
            raise ValueError("请先选择字体")
        return Path(item.data(QtCore.Qt.ItemDataRole.UserRole))

    def choose(self, field, kind):
        if kind == "dir":
            path = QtWidgets.QFileDialog.getExistingDirectory(self.publication, "选择生成结果目录")
        else:
            box = QtWidgets.QMessageBox(self.publication)
            box.setWindowTitle("符号样本")
            box.setText("选择 ZIP 包或采集目录")
            z = box.addButton("ZIP 包", QtWidgets.QMessageBox.ButtonRole.AcceptRole)
            d = box.addButton("采集目录", QtWidgets.QMessageBox.ButtonRole.ActionRole)
            remove = (box.addButton("移除此来源", QtWidgets.QMessageBox.ButtonRole.ActionRole)
                      if field.text() else None)
            box.addButton(QtWidgets.QMessageBox.StandardButton.Cancel)
            box.exec()
            if box.clickedButton() == z:
                path, _ = QtWidgets.QFileDialog.getOpenFileName(self.publication, "符号样本", "", "ZIP (*.zip)")
            elif box.clickedButton() == d:
                path = QtWidgets.QFileDialog.getExistingDirectory(self.publication, "符号采集目录")
            elif remove is not None and box.clickedButton() == remove:
                field.clear()
                return
            else:
                return
        if path:
            field.setText(path)

    def submit(self, fn):
        if self.job:
            return
        self.job = Job(fn)
        self.update_actions()
        self.set_progress("正在处理字体…")
        self.job.signals.progress.connect(self.set_progress)
        self.job.signals.completed.connect(self.completed)
        self.job.signals.failed.connect(self.failed)
        QtCore.QThreadPool.globalInstance().start(self.job)

    def completed(self, result):
        self.last_result = result
        self.job = None
        if isinstance(result, dict) and "local_consent" in result:
            path, count, content_hash = result["local_consent"]
            self.update_actions()
            if self.confirm_local(count, importing=True):
                self.import_path(path, approved_hash=content_hash)
            else:
                self.set_progress("已取消导入。")
            return
        if isinstance(result, dict) and "subset_choices" in result:
            self.update_actions()
            self.choose_exchange_subset(result)
            return
        if isinstance(result, dict) and "gfont_export" in result:
            self.update_actions()
            self.choose_gfont_destination(result["gfont_export"])
            return
        target = result.get("path") if isinstance(result, dict) else None
        if isinstance(result, dict) and result.get('default_ready'):
            try:
                from dataclasses import replace

                from ..global_defaults import GlobalDefaultsStore
                if fingerprint(target) != result['stamp']:
                    raise ValueError('字体在验证后发生变化，默认设置未改变')
                store = GlobalDefaultsStore()
                defaults, warning = store.load()
                if warning:
                    raise ValueError(warning)
                store.save(replace(defaults, run=str(Path(target).resolve()), symbols=''))
            except (ValueError, OSError) as error:
                self.failed(str(error))
                return
        if isinstance(result, dict) and "import_entries" in result:
            self.font_entries.update(result["import_entries"])
        if target and 'entry' in result:
            self.font_entries[str(Path(target))] = result['entry']
        if target and ('verification' in result or result.get('published') or result.get('verified')):
            try:
                for verified in result.get("import_entries", (target,)):
                    name = Path(verified).name
                    stamp = list(fingerprint(verified))
                    self.management.update(name, verified_stamp=stamp)
                    self.catalog.setdefault(name, {})['verified_stamp'] = stamp
            except (OSError, ValueError) as error:
                self.catalog_error = str(error)
        self.refresh(target)
        self.set_progress(result["message"] if isinstance(result, dict) else str(result))
        self.update_actions()
        if isinstance(result, dict) and result.get("published"):
            self.publication.accept()

    def failed(self, message):
        self.job = None
        if "请重新核对待制包清单" in message:
            self.invalidate_publication()
        self.update_actions()
        self.set_progress("未完成：" + message)
        QtWidgets.QMessageBox.warning(self, "字体操作未完成", message)

    def refresh(self, selected_path=None):
        try:
            self.catalog = self.management.read()
            self.catalog_error = ''
        except (ValueError, OSError) as error:
            self.catalog_error = str(error)
        if selected_path is None and self.list.currentItem():
            selected_path = str(self.selected())
        present = set()
        from ..global_defaults import GlobalDefaultsStore
        defaults, _ = GlobalDefaultsStore().load()
        with QtCore.QSignalBlocker(self.list):
            self.list.clear()
            paths = set(self.root.glob('*.inkfont')) | {self.root/name for name in self.catalog
                       if Path(name).name == name and name.endswith('.inkfont')}
            for p in sorted(paths):
                try:
                    full_title, _ = self.describe_font(p)
                    present.add(str(p))
                    data = self.catalog.get(p.name, {})
                    summary = self.metadata_for(p)
                    title = data.get('alias') or (summary['manifest']['name'] if summary else p.stem)
                    if summary and (capacity.local_package(summary['manifest']) or
                                    summary.get('candidate_count', 0) > exchange_codec.MAX_CANDIDATES):
                        title += ' · 本机大容量'
                    if data.get('error'):
                        title += ' · 不可读取'
                    if data.get('archived'):
                        title += ' · 已移出'
                    item = QtWidgets.QListWidgetItem(title)
                    tooltip = full_title + ('\n内容版本 ' + summary['manifest']['font_version'] if summary else '') + '\n' + str(p)
                    if defaults.run and p.resolve() == Path(defaults.run).resolve():
                        item.setData(DEFAULT_FONT_ROLE, True)
                        item.setData(QtCore.Qt.ItemDataRole.AccessibleDescriptionRole, DEFAULT_FONT_LABEL)
                        tooltip = DEFAULT_FONT_LABEL + '\n' + tooltip
                    item.setToolTip(tooltip)
                    item.setData(QtCore.Qt.ItemDataRole.UserRole, str(p))
                    self.list.addItem(item)
                except (ValueError, OSError, KeyError) as error:
                    item = QtWidgets.QListWidgetItem(p.stem + ' · 不可读取')
                    item.setToolTip(str(p) + '\n' + str(error))
                    item.setData(QtCore.Qt.ItemDataRole.UserRole, str(p))
                    self.list.addItem(item)
            if self.list.count():
                row = next((i for i in range(self.list.count()) if
                    self.list.item(i).data(QtCore.Qt.ItemDataRole.UserRole) == str(selected_path)), 0)
                self.list.setCurrentRow(row)
        self.font_entries = {p: value for p, value in self.font_entries.items() if p in present}
        self.describe()
        self.update_actions()
        with QtCore.QSignalBlocker(self.writer_filter):
            selected_writer = self.writer_filter.currentData()
            self.writer_filter.clear()
            self.writer_filter.addItem('全部书写者', '')
            writers = sorted({s['summary']['manifest']['writer_alias'] for s in self.catalog.values() if s.get('summary')})
            for writer in writers:
                self.writer_filter.addItem(writer, writer)
            self.writer_filter.setCurrentIndex(max(0, self.writer_filter.findData(selected_writer)))
        self.filter_fonts()
        self.update_migration_tip()
        self.load_metadata()

    def can_convert(self, path):
        summary = self.metadata_for(path)
        return bool(summary and summary['manifest']['package_kind'] in ('developer', 'user')
                    and not capacity.local_package(summary['manifest'])
                    and summary.get('candidate_count', 0) <= exchange_codec.MAX_CANDIDATES)

    def update_migration_tip(self):
        self.suggested_font = None
        if not self.migration_settings.value('v1MigrationTipSeen', False, type=bool):
            # Prefer large packages for which first load is expensive.
            for name, record in self.catalog.items():
                path = self.root / name
                stamp = (record.get('summary') or {}).get('stamp') or ()
                if (not record.get('archived') and not record.get('error') and len(stamp) >= 3
                        and stamp[2] >= 64 * 1024**2 and self.can_convert(path)):
                    self.suggested_font = path
                    self.migration_label.setText(f"「{record['summary']['manifest']['name']}」可转换为 v1，加快首次加载。")
                    break
        self.migration_tip.setVisible(self.suggested_font is not None)

    def dismiss_migration_tip(self):
        self.migration_settings.setValue('v1MigrationTipSeen', True)
        self.migration_tip.hide()

    def convert_installed(self, path):
        if self.job or not path or not self.can_convert(path):
            return
        dialog = QtWidgets.QMessageBox(self)
        dialog.setWindowTitle("转换并保留原包")
        dialog.setText(f"为「{self.metadata_for(path)['manifest']['name']}」生成 v1 副本？")
        dialog.setInformativeText(f"原包保存在 {path}。已有文档继续使用原字体。")
        dynamics = QtWidgets.QCheckBox("在 v1 副本中保留压力与时间")
        dialog.setCheckBox(dynamics)
        accept = dialog.addButton("转换", QtWidgets.QMessageBox.ButtonRole.AcceptRole)
        dialog.addButton(QtWidgets.QMessageBox.StandardButton.Cancel)
        dialog.exec()
        if dialog.clickedButton() is accept:
            include = dynamics.isChecked()
            if path == self.suggested_font:
                self.dismiss_migration_tip()
            self.submit(lambda report: import_font(path, self.root, report, include_dynamics=include,
                                                  convert_installed=True))

    def describe_font(self, path):
        key, stamp = str(path), fingerprint(path)
        cached = self.font_entries.get(key)
        if cached is None or cached[0] != stamp:
            summary = self.metadata_for(path)
            if summary:
                cached = (stamp, summary['title'], summary['detail'])
                self.font_entries[key] = cached
            else:
                error = self.catalog.get(Path(path).name, {}).get('error')
                return Path(path).stem + (' · 不可读取' if error else ' · 正在读取摘要…'), error or '摘要尚未载入'
        return cached[1:]

    def describe(self, *args):
        try:
            path = self.selected()
            if getattr(self, '_inspection_path', None) != str(path):
                self.clear_font_details()
                self._inspection_path = str(path)
            error = self.catalog.get(path.name, {}).get('error')
            if error:
                raise ValueError(error)
            self.detail.setText(self.describe_font(self.selected())[1])
            self.detail_stack.setCurrentWidget(self.details_tabs)
            self.update_management(self.selected())
        except (ValueError, OSError, KeyError) as error:
            self.clear_font_details()
            if self.list.currentItem():
                self.font_title.setText(self.catalog.get(path.name, {}).get('alias') or path.stem)
                self.font_header.show()
                self.show_font_message('字体暂不可读取', str(error))
                self.retry_button.show()
            else:
                self.show_unselected_font()
        self.update_actions()

    def import_font(self, *, include_dynamics=False):
        if include_dynamics:
            path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "导入字体", "", "InkStruct 字体 (*.inkfont)")
            if path:
                self.import_path(path, include_dynamics=True)
            return
        paths, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self, "导入字体", "", "字体文件 (*.inkfont *.gfont);;GFont 笔迹字体 (*.gfont);;InkStruct 字体 (*.inkfont)"
        )
        if not paths:
            return
        if all(Path(path).suffix.lower() == ".gfont" for path in paths):
            from .gfont import import_gfonts

            merge = False
            if len(paths) > 1:
                box = QtWidgets.QMessageBox(self)
                box.setWindowTitle("导入 GFont 字体")
                box.setText(f"已选 {len(paths)} 套字体。分别加入字体库，或将同一字符的不同写法合并到一套字体中。")
                separate = box.addButton("分别导入", QtWidgets.QMessageBox.ButtonRole.AcceptRole)
                merged = box.addButton("合并为一套", QtWidgets.QMessageBox.ButtonRole.ActionRole)
                box.addButton("取消", QtWidgets.QMessageBox.ButtonRole.RejectRole)
                box.setDefaultButton(separate)
                box.exec()
                if box.clickedButton() not in (separate, merged):
                    return
                merge = box.clickedButton() is merged
            self.submit(lambda progress: import_gfonts(paths, self.root, progress, merge=merge))
        elif len(paths) == 1:
            self.import_path(paths[0])
        else:
            QtWidgets.QMessageBox.information(self, "导入字体", "请选择一个 .inkfont 文件，或一起选择多个 .gfont 文件。")

    def import_path(self, path, *, include_dynamics=False, approved_hash=None):
        def work(progress):
            try:
                return import_font(path, self.root, progress, include_dynamics=include_dynamics,
                                   approved_hash=approved_hash)
            except LocalFontConsent as request:
                return {"local_consent": (path, request.count, request.content_hash)}
        self.submit(work)

    def confirm_local(self, count, *, importing=False):
        parent = self if importing else self.publication
        box = QtWidgets.QMessageBox(parent)
        box.setWindowTitle("使用本机大容量字体？")
        box.setIcon(QtWidgets.QMessageBox.Icon.Warning)
        limit = exchange_codec.MAX_CANDIDATES
        size = f"本字体有 {count:,} 份候选。"
        if count > limit:
            size += f"通用 v1 最多支持 {limit:,} 份。"
        box.setText(size)
        box.setInformativeText("将保留全部候选及包内来源详情。制作和校验可能耗时较长，并占用更多内存和磁盘。"
                               "其他软件可能无法打开此包；可另选候选导出通用 v1 副本。")
        cancel = box.addButton("取消导入" if importing else "返回调整", QtWidgets.QMessageBox.ButtonRole.RejectRole)
        proceed = box.addButton("继续导入" if importing else "保留全部，继续制作", QtWidgets.QMessageBox.ButtonRole.AcceptRole)
        box.setDefaultButton(cancel)
        box.exec()
        return box.clickedButton() is proceed

    def build(self):
        inputs = self.publication_inputs()
        if not self.build_button.isEnabled() or self.review != inputs or self.review_groups != self.selected_publication_groups():
            return
        writer, run, symbols, name = inputs
        kind, stamp = self.kind.currentData(), self.review_stamp
        groups, expected = self.review_groups, self.review_result["coverage"]
        rules = self.selected_rules()
        count = sum(expected.values())
        local = self.local_capacity.isChecked() or count > exchange_codec.MAX_CANDIDATES
        if local and not self.confirm_local(count):
            return

        def work(progress):
            result = publish_font(self.root, writer=writer, run=run, symbols=symbols, name=name,
                                  package_kind=kind, groups=groups, stamp=stamp, expected=expected,
                                  progress=progress, rules=rules, writer_links=self.writer_links, local_capacity=local)
            stats = result["verification"]
            actual, difference = display_coverage(result["coverage"]), result["difference"]
            lines = [f"字体已验证并入库 · {stats['characters']} 字，{stats['candidates']} 份候选"]
            for origin, label in COVERAGE.items():
                counts = [(key[2], count) for key, count in actual.items() if key[1] == origin]
                if counts:
                    lines.append(f"{label} {len({char for char, _ in counts})} 字 / {sum(n for _, n in counts)} 份")
            if difference:
                changes = "、".join(f"{char} {delta:+} 份" for (_, _, char), delta in sorted(difference.items())[:24])
                lines.append("与待制包清单的差异 · " + changes + ("…" if len(difference) > 24 else ""))
            else:
                lines.append("实际覆盖与待制包清单一致。")
            lines.append(" · ".join(f"{label} {seconds:.2f} 秒" for label, seconds in result["timings"].items()))
            if result["log"]:
                lines.append("入包明细与阶段记录：" + result["log"])
            result["message"] = "\n".join(lines)
            return result

        self.submit(work)

    def use(self):
        try:
            self.use_requested.emit(str(self.selected()))
        except ValueError as e:
            self.failed(str(e))

    def verify(self):
        try:
            path = self.selected()
        except ValueError:
            return
        def work(progress):
            stats = FontPackage(path, verify_all=False).verify(progress=progress)
            return {'path': str(path), 'verified': True, 'message': '完整验证通过：' + str(stats)}
        self.submit(work)

    def export_user(self):
        try:
            source = self.selected()
        except ValueError:
            return
        summary = self.metadata_for(source)
        gfont = 'GFont 笔迹字体（.gfont）'
        if summary and summary["manifest"]["package_kind"] == "exchange":
            options = ['统一字库 v1', gfont]
        else:
            options = ['用户版', '完整副本（保留原包类型）', '通用 v1 副本（选择候选）', gfont]
        kind, ok = QtWidgets.QInputDialog.getItem(self, '导出字体包', '选择导出格式',
                                                 options, 0, False)
        if not ok:
            return
        if kind == gfont:
            from .gfont_export import plan_export
            self.submit(lambda _: {"gfont_export": plan_export(source)})
            return
        if kind == '通用 v1 副本（选择候选）':
            from .subset_ui import subset_choices
            self.submit(lambda _: subset_choices(source))
            return
        name = (summary['manifest']['name'] + '-' + summary['manifest']['font_version']) if summary else source.stem
        for char in '<>:"/\\|?*':
            name = name.replace(char, '_')
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, '导出字体包（不覆盖已有文件）', name+'.inkfont', 'InkStruct 字体 (*.inkfont)')
        if path:
            def export(progress):
                if kind == '用户版':
                    to_user(source, path)
                else:
                    import shutil
                    if kind == '统一字库 v1':
                        to_user(source, path)
                        return '已导出统一字库 v1，保留原有扩展与授权'
                    FontPackage(source, verify_all=False).verify(progress=progress)
                    with source.open('rb') as original, Path(path).open('xb') as destination:
                        shutil.copyfileobj(original, destination)
                return '已导出，核心字形与选择身份保持不变'
            self.submit(
                export
            )

    def choose_gfont_destination(self, plan):
        from .gfont_export import export_gfonts

        if not plan.eligible:
            self.failed("此字体没有能写入 GFont 的字符。")
            return
        if plan.skipped:
            confirm = QtWidgets.QMessageBox(self)
            confirm.setWindowTitle("确认跳过 GFont 不支持的字符")
            confirm.setText(f"有 {len(plan.skipped)} 个字符无法写入 GFont。是否跳过并继续导出？")
            confirm.setDetailedText("\n".join(f"{char}  U+{ord(char):04X}" for char in plan.skipped))
            confirm.setStandardButtons(QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.Cancel)
            confirm.button(QtWidgets.QMessageBox.StandardButton.Yes).setText("跳过并继续")
            confirm.setDefaultButton(QtWidgets.QMessageBox.StandardButton.Cancel)
            if confirm.exec() != QtWidgets.QMessageBox.StandardButton.Yes:
                self.set_progress("已取消导出。")
                return
        name = "".join("_" if c in '<>:"/\\|?*' or ord(c) < 32 else c for c in plan.name)
        stem = (name[:70].strip(" .") or "InkStruct") + "-GFont"
        if plan.count == 1:
            path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "导出 GFont", stem + ".gfont", "GFont 笔迹字体 (*.gfont)")
            target = Path(path) if path else None
            if target and target.suffix.lower() != ".gfont":
                target = target.with_name(target.name + ".gfont")
        else:
            path = QtWidgets.QFileDialog.getExistingDirectory(self, f"选择 {plan.count} 套 GFont 字体的输出目录")
            target = Path(path) / stem if path else None
        if not target:
            self.set_progress("已取消导出。")
            return

        def export(progress):
            count, characters = export_gfonts(plan, target, progress)
            skipped = f" · 已跳过 {len(plan.skipped)} 字" if plan.skipped else ""
            return f"已导出 GFont · {count} 套 · 每套 {characters} 字{skipped}\n{target}"
        self.submit(export)

    def choose_exchange_subset(self, result):
        from .subset_ui import SubsetDialog
        source = result["source"]
        dialog = SubsetDialog(result["subset_choices"], self)
        if not dialog.exec():
            self.set_progress("已取消导出。")
            return
        target, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "导出通用 v1 副本", "".join("_" if c in '<>:"/\\|?*' else c for c in result["name"]) + "-通用.inkfont", "字体 (*.inkfont)")
        if not target:
            self.set_progress("已取消导出。")
            return
        chosen = frozenset(dialog.selected)
        def export(progress):
            if fingerprint(source) != result["stamp"]:
                raise ValueError("源字体已变化，请重新选择候选")
            progress("正在转换所选候选并校验通用 v1 容量…")
            stats = exchange_codec.convert(source, Path(target), candidate_ids=chosen,
                                          extensions=("math", "provenance"), legacy_context=True)
            return f"已导出通用 v1 副本 · {stats['characters']} 字 / {stats['candidates']} 份候选"
        self.submit(export)
