"""Library presentation shared by the main manager and compact font picker."""

from collections import OrderedDict
from itertools import pairwise
from pathlib import Path
import re
from zipfile import BadZipFile

from PySide6 import QtCore, QtSvgWidgets, QtWidgets

from ..app_shell import line_icon
from ..resource_catalog import FontMetadata
from ..settings_pages import section
from ..ui_behavior import open_containing_folder
from .character_inventory import CHANNELS
from .character_ui import CharacterBrowser
from .library import fingerprint
from .management import inspect_font, summarize

_PREVIEW_CACHE_ENTRIES = 12
_PREVIEW_CACHE_SVG_LIMIT = 1024 * 1024
_PREVIEW_COLOR = re.compile(rb'\b(fill|stroke)="(white|#24354b|#111827|#c44848|#dc2626)"')
DEFAULT_FONT_ROLE = QtCore.Qt.ItemDataRole.UserRole + 1
DEFAULT_FONT_LABEL = '新文档默认字体'


class _FontRowDelegate(QtWidgets.QStyledItemDelegate):
    def __init__(self, parent):
        super().__init__(parent)
        self.icon_color = None
        self.default_icon = None

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        # The list has its own focus outline. Native focus fills would tint the name.
        option.state &= ~QtWidgets.QStyle.State_HasFocus
        # Reserve the same space on every row so names stay aligned.
        option.features |= QtWidgets.QStyleOptionViewItem.ViewItemFeature.HasDecoration
        option.decorationSize = QtCore.QSize(17, 17)
        if index.data(DEFAULT_FONT_ROLE):
            selected = option.state & QtWidgets.QStyle.State_Selected
            color = (option.palette.highlightedText() if selected else option.palette.text()).color().name()
            if color != self.icon_color:
                self.default_icon = line_icon('default_document', color)
                self.icon_color = color
            option.icon = self.default_icon


class FontList(QtWidgets.QListWidget):
    def __init__(self):
        super().__init__()
        self.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.setItemDelegate(_FontRowDelegate(self))
        # The Windows 11 selection stroke can bleed past the row's dirty rect.
        self.itemSelectionChanged.connect(self.viewport().update)

    def selectionCommand(self, index, event=None):
        # The selected font drives the detail pane even with Ctrl or Shift held.
        flag = QtCore.QItemSelectionModel.SelectionFlag
        return flag.ClearAndSelect if index.isValid() else flag.NoUpdate


class FontPreview(QtSvgWidgets.QSvgWidget):
    """Recolor the generated display SVG when the window palette changes."""

    def set_preview(self, svg):
        self.preview_svg = svg
        self.update_preview_palette()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QtCore.QEvent.Type.PaletteChange and hasattr(self, "preview_svg"):
            self.update_preview_palette()

    def update_preview_palette(self):
        svg = self.preview_svg
        palette = self.palette()
        if palette.base().color().lightness() < 128:
            paper = palette.base().color().name().encode("ascii")
            ink = palette.text().color().name().encode("ascii")
            colors = {b"white": paper, b"#24354b": ink, b"#111827": ink,
                      b"#c44848": b"#ffabab", b"#dc2626": b"#ffabab"}
            svg = _PREVIEW_COLOR.sub(lambda match: match[1] + b'="' + colors[match[2]] + b'"', svg)
        self.load(svg)
        self.renderer().setAspectRatioMode(QtCore.Qt.KeepAspectRatio)


class FontManagement:
    def setup_management(self):
        self.setObjectName('font_library_browser')
        self.setStyleSheet('''
            QListWidget#installed_fonts { background: transparent; border: 2px solid transparent; }
            QListWidget#installed_fonts:focus { border-color: palette(link); }
            QListWidget#installed_fonts::item { padding: 8px 4px; border-radius: 6px; }
            QListWidget#installed_fonts::item:selected {
                color: palette(highlighted-text); background: palette(highlight);
            }
            QFrame#font_preview_surface { background: palette(alternate-base); border: 1px solid palette(mid); }
            QSvgWidget#font_preview_paper {
                background: palette(base); border: 1px solid palette(mid);
            }
            QLabel#font_preview_message {
                background: palette(base); border: 1px solid palette(mid);
                color: palette(text); font-weight: 600;
            }
        ''')
        self.management = FontMetadata(self.root)
        self.catalog_error = ''
        try:
            self.catalog = self.management.read()
        except (OSError, ValueError) as error:
            self.catalog, self.catalog_error = {}, str(error)
        self.metadata_job = self.inspection_job = None
        self.failed_metadata_reads = {}
        self.preview_cache = OrderedDict()
        self.inspection_epoch = 0
        layout = self.layout()
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(12)
        layout.removeWidget(self.list)
        layout.removeWidget(self.detail)
        split = QtWidgets.QSplitter()
        split.setObjectName('font_library_splitter')
        split.setChildrenCollapsible(False)
        left = QtWidgets.QWidget()
        left.setObjectName('font_browser_sidebar')
        left.setProperty('inkRole', 'card')
        side = QtWidgets.QVBoxLayout(left)
        side.setContentsMargins(12, 12, 12, 12)
        side.setSpacing(8)
        self.search = QtWidgets.QLineEdit()
        self.search.setObjectName('font_library_search')
        self.search.setAccessibleName('搜索字体')
        self.search.setPlaceholderText('搜索字体、书写者或内容版本')
        side.addWidget(self.search)
        filter_panel = QtWidgets.QWidget()
        filters = QtWidgets.QVBoxLayout(filter_panel)
        filters.setContentsMargins(4, 0, 0, 0)
        self.writer_filter = QtWidgets.QComboBox()
        self.writer_filter.setAccessibleName('按书写者筛选字体')
        self.writer_filter.addItem('全部书写者', '')
        filters.addWidget(self.writer_filter)
        self.show_history = QtWidgets.QCheckBox('历史版本')
        self.show_archived = QtWidgets.QCheckBox('已移出')
        filters.addWidget(self.show_history)
        self.show_archived.hide()
        self.filter_toggle = section(side, "筛选", filter_panel)
        self.library_count = QtWidgets.QLabel()
        self.library_count.setProperty('inkRole', 'hint')
        self.library_count.setObjectName('font_library_count')
        side.addWidget(self.library_count)
        self.list.setAccessibleName('字体列表')
        self.list.setWordWrap(False)
        self.list.setTextElideMode(QtCore.Qt.ElideMiddle)
        side.addWidget(self.list, 1)
        self.search.setClearButtonEnabled(True)
        self.list.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.list.setMinimumHeight(90)
        sidebar = QtWidgets.QScrollArea()
        sidebar.setFrameShape(QtWidgets.QFrame.NoFrame)
        sidebar.setWidgetResizable(True)
        sidebar.setWidget(left)
        sidebar.setMinimumWidth(196)
        split.addWidget(sidebar)
        right = QtWidgets.QWidget()
        right_col = QtWidgets.QVBoxLayout(right)
        right_col.setContentsMargins(8, 0, 0, 0)
        right_col.setSpacing(12)
        self.font_header = QtWidgets.QWidget()
        header_col = QtWidgets.QVBoxLayout(self.font_header)
        header_col.setContentsMargins(0, 0, 0, 0)
        header_col.setSpacing(4)
        self.font_title = QtWidgets.QLabel()
        self.font_title.setProperty('inkRole', 'panelTitle')
        self.font_title.setObjectName('font_selected_title')
        self.font_title.setTextFormat(QtCore.Qt.PlainText)
        self.font_title.setWordWrap(True)
        self.font_meta = QtWidgets.QLabel()
        self.font_meta.setProperty('inkRole', 'hint')
        self.font_meta.setObjectName('font_selected_meta')
        self.font_meta.setTextFormat(QtCore.Qt.PlainText)
        self.font_meta.setWordWrap(True)
        header_col.addWidget(self.font_title)
        header_col.addWidget(self.font_meta)
        self.coverage_row = QtWidgets.QVBoxLayout()
        self.coverage_row.setSpacing(4)
        self.coverage_status = QtWidgets.QLabel()
        self.coverage_status.setProperty('inkRole', 'hint')
        self.coverage_row.addWidget(self.coverage_status)
        self.coverage_buttons = {}
        for channel, _, label in CHANNELS:
            button = QtWidgets.QToolButton()
            button.setProperty('inkRole', 'link')
            button.setAccessibleName(f"查看含{label}数据的字符")
            button.clicked.connect(lambda _, key=channel: self.show_character_coverage(key))
            self.coverage_row.addWidget(button)
            self.coverage_buttons[channel] = button
            button.hide()
        self.coverage_row.addStretch()
        header_col.addLayout(self.coverage_row)
        side.addWidget(self.font_header)
        self.detail_stack = QtWidgets.QStackedWidget()
        self.detail_stack.setObjectName('font_library_details')
        empty = QtWidgets.QWidget()
        empty_col = QtWidgets.QVBoxLayout(empty)
        empty_col.setContentsMargins(24, 24, 24, 24)
        empty_col.addStretch()
        self.empty_title = QtWidgets.QLabel()
        self.empty_title.setProperty('inkRole', 'panelTitle')
        self.empty_title.setWordWrap(True)
        self.empty_text = QtWidgets.QLabel()
        self.empty_text.setWordWrap(True)
        self.empty_text.setTextFormat(QtCore.Qt.PlainText)
        self.empty_text.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        empty_col.addWidget(self.empty_title)
        empty_col.addWidget(self.empty_text)
        self.retry_button = QtWidgets.QPushButton("重新读取")
        self.retry_button.clicked.connect(self.retry_font_reads)
        empty_col.addWidget(self.retry_button, 0, QtCore.Qt.AlignLeft)
        self.retry_button.hide()
        empty_col.addStretch(2)
        self.detail_stack.addWidget(empty)
        self.empty_page = empty
        self.details_tabs = QtWidgets.QTabWidget()
        self.details_tabs.setObjectName('font_detail_tabs')
        preview_page = QtWidgets.QWidget()
        preview_col = QtWidgets.QVBoxLayout(preview_page)
        preview_col.setContentsMargins(0, 12, 0, 0)
        preview_col.setSpacing(6)
        preview_row = QtWidgets.QHBoxLayout()
        preview_row.setSpacing(4)
        self.preview_mode = QtWidgets.QComboBox()
        self.preview_mode.setAccessibleName('字体预览内容')
        self.preview_mode.addItem('汉字与英文', 'mixed')
        self.preview_mode.addItem('公式示例', 'formula')
        self.preview_mode.addItem('自定义试写', 'custom')
        preview_row.addWidget(self.preview_mode)
        self.edit_preview_button = QtWidgets.QPushButton('编辑试写…')
        self.edit_preview_button.clicked.connect(self.edit_current_preview)
        preview_row.addWidget(self.edit_preview_button)
        preview_col.addLayout(preview_row)
        self.preview_text = QtWidgets.QPlainTextEdit('123 Abc，。 ∶ ∘')
        self.custom_preview_text = self.preview_text.toPlainText()
        self.preview_text.setAccessibleName('字体试写文字')
        self.preview_text.setMaximumHeight(78)
        self.preview_text.setPlaceholderText('输入试写文字；缺字显示红框，不以系统字体替代')
        preview_col.addWidget(self.preview_text)
        surface = QtWidgets.QFrame()
        surface.setObjectName('font_preview_surface')
        paper_col = QtWidgets.QVBoxLayout(surface)
        paper_col.setContentsMargins(0, 0, 0, 0)
        self.ink_preview = FontPreview()
        self.ink_preview.setObjectName('font_preview_paper')
        self.ink_preview.setMinimumSize(120, 80)
        self.preview_display = QtWidgets.QStackedWidget()
        self.preview_display.addWidget(self.ink_preview)
        self.preview_message = QtWidgets.QLabel()
        self.preview_message.setObjectName('font_preview_message')
        self.preview_message.setAlignment(QtCore.Qt.AlignCenter)
        self.preview_display.addWidget(self.preview_message)
        paper_col.addWidget(self.preview_display, 1)
        preview_col.addWidget(surface, 1)
        self.preview_state = QtWidgets.QLabel('选择字体查看真实笔迹。')
        self.preview_state.setWordWrap(True)
        preview_col.addWidget(self.preview_state)
        # Keep the complete original summary for the explicit details view.
        self.detail.setParent(self)
        self.detail.hide()
        self.resource_state = QtWidgets.QLabel()
        self.resource_state.setWordWrap(True)
        note = QtWidgets.QLabel("独立试写，当前文档的选字保留。")
        note.setProperty('inkRole', 'hint')
        note.setWordWrap(True)
        preview_col.addWidget(note)
        hints = QtWidgets.QWidget()
        hints_layout = QtWidgets.QVBoxLayout(hints)
        hints_layout.setContentsMargins(4, 0, 0, 0)
        hints_layout.addWidget(self.resource_state)
        self.preview_details_text = QtWidgets.QPlainTextEdit()
        self.preview_details_text.setReadOnly(True)
        self.preview_details_text.setAccessibleName("字体与预览提示")
        self.preview_details_text.setMaximumHeight(120)
        hints_layout.addWidget(self.preview_details_text)
        self.preview_details_button = section(preview_col, "查看提示…", hints)
        self.preview_details_button.toggled.connect(self.update_preview_details)
        # Keep trial writing alongside the grid. The first tab enlarges the same SVG.
        self.ink_preview.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Ignored)
        self.preview_display.setMaximumHeight(110)
        self.small_preview = preview_page
        side.addWidget(preview_page)
        self.large_preview = FontPreview()
        self.large_preview.setMinimumSize(260, 170)
        self.details_tabs.addTab(self.large_preview, '放大试写')
        self.characters = CharacterBrowser()
        self.characters.coverage_changed.connect(self.update_character_coverage)
        self.details_tabs.addTab(self.characters, '字形浏览')
        self.details_tabs.setCurrentWidget(self.characters)
        self.detail_stack.currentChanged.connect(
            lambda _: self.small_preview.setVisible(self.detail_stack.currentWidget() is self.details_tabs))
        self.small_preview.hide()
        self.version_info = QtWidgets.QPlainTextEdit()
        self.version_info.setAccessibleName('字体来源与版本')
        self.version_info.setReadOnly(True)
        version_page = QtWidgets.QWidget()
        version_col = QtWidgets.QVBoxLayout(version_page)
        version_col.addWidget(self.version_info, 2)
        version_col.addWidget(QtWidgets.QLabel('同一字体的其他版本 · 仅浏览，不自动升级本文'))
        self.version_list = QtWidgets.QListWidget()
        self.version_list.setAccessibleName('同一字体的其他版本')
        self.version_list.itemClicked.connect(self.choose_version)
        self.version_list.itemActivated.connect(self.choose_version)
        version_col.addWidget(self.version_list, 1)
        self.details_tabs.addTab(version_page, '来源与版本')
        self.file_info = QtWidgets.QPlainTextEdit()
        self.font_file_text = ''
        self.file_info.setAccessibleName('字体文件详情')
        self.file_info.setReadOnly(True)
        file_page = QtWidgets.QWidget()
        file_layout = QtWidgets.QVBoxLayout(file_page)
        file_layout.addWidget(self.file_info, 1)
        self.file_verify = QtWidgets.QPushButton("完整验证")
        self.file_verify.clicked.connect(self.verify)
        file_layout.addWidget(self.file_verify, 0, QtCore.Qt.AlignLeft)
        self.selection_buttons.append(self.file_verify)
        self.details_tabs.addTab(file_page, '文件信息')
        self.detail_stack.addWidget(self.details_tabs)
        right_col.addWidget(self.detail_stack, 1)
        self.detail_scroll = QtWidgets.QScrollArea()
        self.detail_scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.detail_scroll.setWidgetResizable(True)
        self.detail_scroll.setWidget(right)
        split.addWidget(self.detail_scroll)
        split.setSizes([255, 745])
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        layout.insertWidget(layout.indexOf(self.migration_tip) + 1, split, 1)
        self.preview_timer = QtCore.QTimer(self)
        self.preview_timer.setSingleShot(True)
        self.preview_timer.setInterval(220)
        self.preview_timer.timeout.connect(self.inspect)
        for control, signal in ((self.search, self.search.textChanged),
                                (self.writer_filter, self.writer_filter.currentIndexChanged),
                                (self.show_history, self.show_history.toggled),
                                (self.show_archived, self.show_archived.toggled)):
            signal.connect(self.filter_fonts)
        self.preview_text.textChanged.connect(self.edit_preview_text)
        self.preview_mode.currentIndexChanged.connect(self.change_preview_mode)
        self.update_preview_controls()
        self.list.itemActivated.connect(lambda *_: self.show_details())
        from ..resource_commands import ResourceCommandBar, bind_resource_menu

        commands = ResourceCommandBar('字体库操作')
        self.rename_action = commands.add_icon('重命名字体…', 'rename', self.rename_font,
                                               view=self.list, shortcut='F2')
        self.archive_action = commands.add_icon('删除字体…', 'remove', self.delete_font,
                                                view=self.list, shortcut='Delete')
        self.default_button = commands.menu_action('设为新文档默认', self.default_font)
        self.default_button.setToolTip('只改变以后新建文档的默认字体。')
        self.export_button = commands.menu_action('导出字体包…', self.export_user)
        self.verify_button = commands.menu_action('完整验证', self.verify)
        self.convert_action = commands.menu_action('转换并保留原包…', lambda: self.convert_installed(self.selected()))
        self.folder_action = commands.menu_action('打开字体包所在文件夹', self.open_font_folder)
        self.refresh_button = commands.menu_action('刷新资源列表', self.retry_font_reads)
        self.more_button = commands.add_more()
        heading = layout.itemAt(0).layout()
        heading.insertWidget(2, commands)
        heading.addWidget(self.use_button)
        bind_resource_menu(self.list, self.rename_action, self.archive_action, self.default_button,
                           self.export_button, self.verify_button, self.convert_action, self.folder_action)
        self.selection_buttons.extend((self.default_button, self.export_button, self.verify_button))

        order = [self.import_button, self.create_button, self.search, self.filter_toggle,
                 self.writer_filter, self.show_history, self.show_archived, self.list,
                 *self.coverage_buttons.values(), self.use_button, *commands.icon_buttons, self.more_button,
                 self.details_tabs, self.preview_mode, self.edit_preview_button, self.preview_text,
                 self.preview_details_button, self.characters.search, self.characters.category,
                 *self.characters.extension_group.buttons(), self.characters.grid, self.characters.sample_select]
        for first, second in pairwise(order):
            QtWidgets.QWidget.setTabOrder(first, second)

    def clear_font_details(self):
        """Invalidate the old selection before a pending preview can publish."""
        self.inspection_epoch += 1
        self.preview_timer.stop()
        self._inspection_path = None
        self.font_file_text = ''
        self.preview_display.setCurrentWidget(self.ink_preview)
        self.preview_message.clear()
        blank = b'<svg xmlns="http://www.w3.org/2000/svg"/>'
        self.ink_preview.set_preview(blank)
        self.large_preview.set_preview(blank)
        self.characters.set_font(None)
        for label in (self.detail, self.resource_state, self.preview_state, self.font_title, self.font_meta):
            label.clear()
            label.setToolTip('')
        self.font_header.hide()
        self.retry_button.hide()
        self.preview_details_text.clear()
        self.version_info.clear()
        self.version_list.clear()
        self.file_info.clear()

    def show_font_message(self, title, message):
        self.empty_title.setText(title)
        self.empty_text.setText(message)
        self.empty_text.setToolTip("")
        self.detail_stack.setCurrentWidget(self.empty_page)

    def show_unselected_font(self):
        if self.catalog_error:
            self.show_font_message('字体库管理记录需要检查', self.catalog_error + '\n原记录保留，未自动覆盖。')
        elif not self.list.count():
            self.show_font_message('还没有字体', '点击右上角“导入字体…”选择已有字体包，或从已完成的生成结果“制作字体…”。')
        elif not any(not self.list.item(i).isHidden() for i in range(self.list.count())):
            self.show_font_message('没有匹配的字体', '请调整搜索词、书写者或历史版本／已移出筛选；原字体没有被移除。')
        else:
            self.show_font_message('请选择字体', '从左侧选择字体查看真实笔迹、字符样本及来源。浏览不会改变当前文档。')

    def metadata_for(self, path):
        data = self.catalog.get(Path(path).name, {})
        summary = data.get('summary')
        try:
            return summary if summary and summary.get('stamp') == list(fingerprint(path)) else None
        except OSError:
            return None

    def retry_font_reads(self):
        self.failed_metadata_reads.clear()
        self.characters.set_font(None)
        self.refresh()

    def update_character_coverage(self, result):
        if result is None:
            message = "正在统计压力和时间数据…"
        elif result is False:
            message = "压力和时间数据读取失败"
        else:
            message = ""
        self.coverage_status.setVisible(bool(message))
        self.coverage_status.setText(message)
        for channel, _, label in CHANNELS:
            button = self.coverage_buttons[channel]
            button.setVisible(bool(result))
            if result:
                count = result.character_coverage[channel]
                button.setText(f"{label} {count:,} / {len(result.characters):,} 字")
                button.setEnabled(True)
                button.setToolTip(f"含{label}数据的启用样本：{result.sample_coverage[channel]:,} / "
                                  f"{result.samples:,}。每字至少一份启用样本含该数据即计入。")
        self.update_font_file_info(result)

    def update_font_file_info(self, coverage):
        text = self.font_file_text
        if text and coverage and coverage.font:
            lines = [f"{label}：{coverage.extension_location(channel)} · "
                     f"{coverage.character_coverage[channel]:,} / {len(coverage.characters):,} 字 · "
                     f"{coverage.sample_coverage[channel]:,} / {coverage.samples:,} 份样本"
                     for channel, _, label in CHANNELS]
            text += '\n\n压力与时间数据（启用样本）\n' + '\n'.join(lines)
        self.file_info.setPlainText(text)

    def show_character_coverage(self, channel):
        self.details_tabs.setCurrentWidget(self.characters)
        self.characters.select_coverage(channel)

    def load_metadata(self):
        if self.metadata_job:
            return
        from .ui import Job
        paths = []
        for path in self.root.glob('*.inkfont'):
            try:
                if self.metadata_for(path) is None and self.failed_metadata_reads.get(path) != fingerprint(path):
                    paths.append(path)
            except OSError:
                continue
        if not paths:
            self.filter_fonts()
            return
        def calculate(progress):
            results = []
            for path in paths:
                try:
                    results.append((str(path), summarize(path), None))
                except (OSError, ValueError, KeyError, BadZipFile) as error:
                    results.append((str(path), None, str(error)))
            return results
        self.metadata_job = Job(calculate)
        self.metadata_job.signals.completed.connect(self.metadata_loaded)
        self.metadata_job.signals.failed.connect(self.metadata_failed)
        QtCore.QThreadPool.globalInstance().start(self.metadata_job)

    def metadata_loaded(self, results):
        self.metadata_job = None
        for path, summary, error in results:
            if not Path(path).is_file():
                continue
            item = self.catalog.setdefault(Path(path).name, {})
            changes = {}
            if summary and summary['stamp'] == list(fingerprint(path)):
                item['summary'] = summary
                item.pop('error', None)
                changes = {'summary': summary, 'error': '', 'error_stamp': None}
                self.font_entries[path] = (tuple(summary['stamp']), summary['title'], summary['detail'])
            elif error:
                item['error'] = error
                stamp = fingerprint(path)
                self.failed_metadata_reads[Path(path)] = stamp
                item['error_stamp'] = list(stamp)
                changes = {'error': error, 'error_stamp': item['error_stamp']}
            try:
                if changes:
                    self.management.update(Path(path).name, **changes)
            except (OSError, ValueError) as exc:
                self.catalog_error = str(exc)
        self.refresh()

    def metadata_failed(self, error):
        self.metadata_job = None
        self.progress.setText('目录摘要读取未完成：' + error)

    def filter_fonts(self, *_):
        if not hasattr(self, 'catalog'):
            return
        needle, writer = self.search.text().casefold(), self.writer_filter.currentData()
        newest = {}
        for i in range(self.list.count()):
            item = self.list.item(i)
            path = Path(item.data(QtCore.Qt.UserRole))
            data = self.catalog.get(path.name, {})
            summary = self.metadata_for(path)
            if summary:
                key = summary['manifest']['font_id']
                stamp = path.stat().st_mtime_ns
                if key not in newest or stamp > newest[key][0]:
                    newest[key] = (stamp, path.name)
        for i in range(self.list.count()):
            item = self.list.item(i)
            path = Path(item.data(QtCore.Qt.UserRole))
            data = self.catalog.get(path.name, {})
            summary = self.metadata_for(path)
            historical = bool(summary and newest.get(summary['manifest']['font_id'], (0, path.name))[1] != path.name)
            hay = item.text() + ' ' + str(path) + (' '+str(summary['manifest']) if summary else '')
            is_default = item.data(DEFAULT_FONT_ROLE)
            if is_default:
                hay += ' ' + DEFAULT_FONT_LABEL
            owner = summary['manifest']['writer_alias'] if summary else ''
            item.setHidden(needle not in hay.casefold() or (writer and writer != owner)
                           or (historical and not self.show_history.isChecked() and not is_default)
                           )
        selected = self.list.currentItem()
        if selected and selected.isHidden():
            self.list.setCurrentRow(next((i for i in range(self.list.count()) if not self.list.item(i).isHidden()), -1))
        visible = sum(not self.list.item(i).isHidden() for i in range(self.list.count()))
        self.library_count.setText(f'显示 {visible} / {self.list.count()} 项')
        if not self.list.currentItem():
            self.describe()

    def queue_inspection(self, *_):
        self.inspection_epoch += 1
        if self.list.currentItem() and self.detail_stack.currentWidget() is self.details_tabs:
            self.inspect(debounce=True)

    def show_preview_message(self, message, detail=''):
        self.preview_message.setText(message)
        self.large_preview.set_preview(b'<svg xmlns="http://www.w3.org/2000/svg"/>')
        self.preview_display.setCurrentWidget(self.preview_message)
        self.preview_state.setText(detail)
        self.preview_state.setToolTip('')
        self.update_preview_details()

    def edit_preview_text(self):
        self.custom_preview_text = self.preview_text.toPlainText()
        with QtCore.QSignalBlocker(self.preview_mode):
            self.preview_mode.setCurrentIndex(2)
        self.update_preview_controls()
        self.queue_inspection()

    def change_preview_mode(self):
        if self.preview_mode.currentData() == 'custom':
            with QtCore.QSignalBlocker(self.preview_text):
                self.preview_text.setPlainText(self.custom_preview_text)
        self.update_preview_controls()
        self.queue_inspection()

    def update_preview_controls(self):
        custom = self.preview_mode.currentData() == 'custom'
        self.preview_text.setVisible(custom)
        self.edit_preview_button.setVisible(not custom)

    def edit_current_preview(self):
        self.custom_preview_text = self.preview_text.toPlainText()
        self.preview_mode.setCurrentIndex(2)
        self.preview_text.setFocus()
        self.preview_text.selectAll()

    def update_preview_details(self):
        if self.preview_details_button.isChecked():
            self.preview_details_text.setPlainText('\n\n'.join(p for p in (
                self.detail.text(), self.preview_state.text(), self.preview_state.toolTip(), self.catalog_error) if p))

    def inspect(self, *, debounce=False):
        try:
            path = self.selected()
            data = self.catalog.get(path.name, {})
            if data.get('error'):
                raise ValueError(data['error'])
            epoch = self.inspection_epoch
            preset = self.preview_mode.currentData()
            text = self.preview_text.toPlainText()[:120] if preset == 'custom' else ''
            key = (str(path), fingerprint(path), text, preset)
            if key in self.preview_cache:
                self.preview_timer.stop()
                self.preview_cache.move_to_end(key)
                self.show_inspection(self.preview_cache[key])
                return
            self.show_preview_message('正在加载预览…')
            if debounce or self.inspection_job:
                self.preview_timer.start()
                return
            from .ui import Job
            self.inspection_job = Job(lambda progress: (key, epoch, inspect_font(path, text, preset=preset)))
            self.inspection_job.signals.completed.connect(self.inspected)
            self.inspection_job.signals.failed.connect(
                lambda error, p=str(path), e=epoch: self.inspection_failed(error, p, e))
            QtCore.QThreadPool.globalInstance().start(self.inspection_job)
        except (OSError, ValueError) as error:
            self.preview_timer.stop()
            self.show_preview_message('预览暂不可用', str(error))

    def inspected(self, value):
        self.inspection_job = None
        key, epoch, result = value
        if epoch != self.inspection_epoch or not self.list.currentItem():
            return
        path, stamp, _, _ = key
        if str(self.selected()) != path:
            return
        try:
            unchanged = stamp == result['stamp'] == fingerprint(path)
        except OSError:
            unchanged = False
        if not unchanged:
            self.show_preview_message('预览暂不可用', '字体文件已变化，请刷新后重新检查。')
            return
        if len(result['svg']) <= _PREVIEW_CACHE_SVG_LIMIT:
            self.preview_cache[key] = result
            if len(self.preview_cache) > _PREVIEW_CACHE_ENTRIES:
                self.preview_cache.popitem(last=False)
        self.show_inspection(result)

    def show_inspection(self, result):
        if 'preview_text' in result and self.preview_mode.currentData() != 'custom':
            with QtCore.QSignalBlocker(self.preview_text):
                self.preview_text.setPlainText(result['preview_text'])
        self.ink_preview.set_preview(result['svg'])
        self.large_preview.set_preview(result['svg'])
        self.preview_display.setCurrentWidget(self.ink_preview)
        label = '公式示例 · 非成品导出' if self.preview_mode.currentData() == 'formula' else '真实笔迹 · 已更新'
        self.preview_state.setText(label + (' · 缺字：' + result['missing'] if result['missing'] else '') +
                                  ('\n' + '\n'.join(result.get('diagnostics', ())) if result.get('diagnostics') else ''))
        self.preview_state.setToolTip('\n'.join(p for p in (result.get('preview_note', ''), result.get('diagnostic_details', '')) if p))
        self.update_preview_details()

    def inspection_failed(self, error, path, epoch):
        self.inspection_job = None
        if epoch != self.inspection_epoch or not self.list.currentItem() or str(self.selected()) != path:
            return
        self.show_preview_message('预览加载失败', '字形预览未完成：' + error)

    def update_management(self, path):
        data = self.catalog.get(path.name, {})
        summary = self.metadata_for(path)
        if not summary:
            self.font_title.setText(data.get('alias') or path.stem)
            self.font_meta.setText("正在读取字体信息…")
            self.font_header.show()
            self.resource_state.setText('目录摘要正在读取；尚未声明完整验证通过。' + data.get('error', '') + self.catalog_error)
        else:
            manifest = summary['manifest']
            from .capacity import local_package
            kind = {"user": "用户版", "developer": "开发者版", "exchange": "统一字库 v1"}[manifest["package_kind"]]
            from .exchange_codec import MAX_CANDIDATES
            if local_package(manifest) or summary.get("candidate_count", 0) > MAX_CANDIDATES:
                kind += " · 本机大容量"
            self.font_title.setText(data.get('alias') or manifest['name'])
            self.font_meta.setText('书写者：' + manifest['writer_alias'] + '  ·  内容版本：' + manifest['font_version'] +
                                   '  ·  ' + kind)
            self.font_header.show()
            self.detail.setText((data.get('alias') or manifest['name']) + '\n书写者：' + manifest['writer_alias'] +
                                ' · 内容版本：' + manifest['font_version'] + ' · ' +
                                kind + '\n' + summary['detail'])
            summary_line = (summary['detail'].splitlines() or ['字体摘要无详细统计'])[0]
            self.resource_state.setText(summary_line + '  ·  ' + ('完整验证通过（当前文件）' if data.get('verified_stamp') == list(fingerprint(path)) else '索引可读取 · 完整验证未运行'))
            self.version_info.setPlainText('字体：' + manifest['name'] + '\n书写者：' + manifest['writer_alias'] +
                '\n字体内容版本：' + manifest['font_version'] + '\n字符覆盖：' + str(summary['groups']) +
                '\n来源候选：' + str(summary['origins']) + '\n父包关系：' + str(manifest['derived_from_package']) +
                '\n同一 font_id 按入库文件时间展示最近项；不按名称猜测版本，不自动升级文档。')
            self.font_file_text = ('路径：' + str(path) + '\n包类型：' + manifest['package_kind'] +
                '\n字体格式：' + ('统一 v1' if manifest['package_kind'] == 'exchange' else 'InkStruct 1.0') + '\nfont_id：' + manifest['font_id'] +
                '\n读取与验证：' + self.resource_state.text() + '\n发布标识：' + manifest['release_id'] + '\n字体包标识：' + manifest['package_id'])
            self.update_font_file_info(self.characters.inventory)
            self.version_list.clear()
            for name, entry in self.catalog.items():
                other = entry.get('summary', {}).get('manifest', {})
                if other.get('font_id') == manifest['font_id'] and (self.root / name).is_file():
                    item = QtWidgets.QListWidgetItem((entry.get('alias') or other['name'])+' · 内容版本 '+other['font_version'])
                    item.setData(QtCore.Qt.UserRole, str(self.root/name))
                    self.version_list.addItem(item)
        self.characters.set_font(path, start=self.isVisible())
        self.queue_inspection()

    def show_details(self):
        self.details_tabs.setCurrentIndex(2)

    def open_font_folder(self):
        try:
            open_containing_folder(self.selected())
        except (OSError, ValueError) as error:
            self.set_progress(str(error))

    def choose_version(self, item):
        path = item.data(QtCore.Qt.UserRole)
        self.show_history.setChecked(True)
        for i in range(self.list.count()):
            if self.list.item(i).data(QtCore.Qt.UserRole) == path:
                self.list.setCurrentRow(i)
                break

    def change_metadata(self, *, path=None, **changes):
        if path is None:
            path = self.selected()
        self.management.update(path.name, **changes)
        self.refresh()

    def request_font_rename(self, path, name, parent):
        if self.job or self.review_job:
            raise ValueError('请等待字体操作完成')
        text, ok = QtWidgets.QInputDialog.getText(parent, '重命名字体', '库内显示名称', text=name)
        text = text.strip()
        if not ok or not text or text == name:
            return None
        self.change_metadata(path=path, alias=text)
        return text

    def rename_font(self):
        try:
            path = self.selected()
            self.request_font_rename(path, self.font_title.text() or path.stem, self)
        except (OSError, ValueError) as error:
            self.failed(str(error))

    def delete_font(self):
        from ..resource_delete import delete_choice, delete_resource
        try:
            if self.job or self.review_job:
                raise ValueError("请等待字体操作完成")
            path = self.selected()
            if not path:
                return
            name = self.catalog.get(path.name, {}).get("alias") or self.font_title.text() or path.name
            choice = delete_choice(self, name, "删除库内字体包。已保存文档保留已内嵌的字形；以后新增字符可能需要重新选字体。")
            if choice:
                self.clear_font_details()
                delete_resource(path, self.root, choice)
                self.refresh()
        except (OSError, ValueError) as error:
            self.failed(str(error))

    def default_font(self):
        try:
            from .core import verified_font
            path = self.selected()
            def work(progress):
                progress('正在完整验证默认字体…当前文档保持不变。')
                verified_font(path, progress)
                return {'path': str(path), 'default_ready': True, 'verified': True,
                        'stamp': fingerprint(path), 'message': '已设为新文档默认；当前文档和冻结字形保持原样。'}
            self.submit(work)
        except (OSError, ValueError) as error:
            self.failed(str(error))
