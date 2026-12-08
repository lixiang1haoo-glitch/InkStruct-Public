"""Shared capture lifecycle for Han and extension tabs; raw records stay compatible."""
from __future__ import annotations

from pathlib import Path
from threading import Event

from PySide6 import QtCore, QtGui, QtWidgets

from .recommended_capture import CUMULATIVE_PREFIX, recording_stages, remaining_entries, stage_key, stage_size
from .ui_behavior import compact_field
from .capture_management import (
    CaptureCatalog,
    ManagedRepository,
    check_capture_paths,
    managed_task_lock,
    prepare_managed_task,
    preview_han_file,
    task_hash,
)


class WriterPicker(QtWidgets.QComboBox):
    textChanged = QtCore.Signal(str)

    def __init__(self, catalog, selected='', parent=None, *, allow_external=False, snapshot=None):
        super().__init__(parent)
        self.catalog = catalog
        self.allow_external = allow_external
        self._snapshot = None if snapshot is None else dict(snapshot)
        self.writers_snapshot = {}
        self.setObjectName('capture_writer_picker')
        self.setMinimumContentsLength(16)
        self.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        if allow_external:
            self.setEditable(True)
            self.setInsertPolicy(QtWidgets.QComboBox.InsertPolicy.NoInsert)
            self.setCompleter(None)
            self.lineEdit().setPlaceholderText('请选择书写者，或输入外部作者 ID')
        self.reload(selected)
        signal = self.currentTextChanged if allow_external else self.currentIndexChanged
        signal.connect(lambda _: self.textChanged.emit(self.text()))

    def text(self):
        if self.allow_external and (self.currentIndex() < 0 or self.currentText() != self.itemText(self.currentIndex())):
            return self.currentText()
        return self.currentData() or ''

    def showPopup(self):
        if self._snapshot is None:
            self.reload(self.text())
        super().showPopup()

    def setText(self, value):
        index = self.findData(value)
        if self.allow_external and (index < 0 or not value):
            with QtCore.QSignalBlocker(self):
                self.setCurrentIndex(-1)
                self.setEditText(value)
            self.textChanged.emit(value)
        else:
            self.setCurrentIndex(max(0, index))

    def reload(self, selected=''):
        with QtCore.QSignalBlocker(self):
            self.clear()
            catalog = self.catalog() if callable(self.catalog) else self.catalog
            try:
                writers = catalog.writers() if self._snapshot is None else self._snapshot
                self.writers_snapshot = dict(writers)
                self.setToolTip('')
                self.setEnabled(True)
            except (OSError, ValueError, ImportError) as error:
                self.addItem('采集管理记录需要修复', '')
                self.setToolTip(str(error) + '\n' + str(catalog.index))
                self.setEnabled(self.allow_external)
                if self.allow_external:
                    self.setText(selected)
                return
            self.addItem('请选择书写者…', '')
            for key, item in sorted(writers.items(), key=lambda pair: (pair[1]['name'], pair[0])):
                suffix = key if not key.startswith('w_') else key[-8:]
                self.addItem(f"{item['name']} · {suffix}", key)
            self.setText(selected)

    def writer_added(self, key, name):
        if self._snapshot is not None:
            self._snapshot[key] = {'name': name.strip()}
        self.reload(key)

    def set_snapshot(self, writers, selected):
        if self._snapshot != writers:
            self._snapshot = dict(writers)
            self.reload(selected)


def new_writer(catalog, picker, parent):
    name, ok = QtWidgets.QInputDialog.getText(parent, '新建书写者', '显示名称（可用中文，身份自动生成）：')
    if ok:
        try:
            key = catalog.create_writer(name)
            picker.writer_added(key, name)
            return key
        except (OSError, ValueError) as error:
            QtWidgets.QMessageBox.warning(parent, '未创建书写者', str(error))
    return None


class HanTaskDialog(QtWidgets.QDialog):
    def __init__(self, catalog, writer, path=None, parent=None):
        super().__init__(parent)
        self.catalog, self.path, self.entries = catalog, Path(path) if path else None, None
        self.setWindowTitle('确认汉字采集任务')
        self.setObjectName('han_task_dialog')
        self.resize(650, 500)
        layout = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        self.writer = WriterPicker(catalog, writer)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.writer, 1)
        add = QtWidgets.QPushButton('新建书写者…')
        add.clicked.connect(lambda: new_writer(catalog, self.writer, self))
        row.addWidget(add)
        form.addRow('书写者', row)
        self.name = QtWidgets.QLineEdit(self.path.stem if self.path else '汉字样本采集')
        form.addRow('任务名称', compact_field(self.name, maximum=340))
        self.repeats = QtWidgets.QSpinBox()
        self.repeats.setRange(1, 100)
        self.repeats.setValue(5)
        form.addRow('CSV 空份数 / 默认份数', compact_field(self.repeats))
        layout.addLayout(form)
        self.summary = QtWidgets.QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.preview = QtWidgets.QPlainTextEdit()
        self.preview.setReadOnly(True)
        layout.addWidget(self.preview, 1)
        self.error = QtWidgets.QLabel()
        self.error.setWordWrap(True)
        self.error.setProperty("inkTone", "danger")
        layout.addWidget(self.error)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.ok = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.ok.setProperty("inkRole", "primary")
        self.ok.setText('创建并开始采集')
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setText('取消')
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.repeats.valueChanged.connect(self.update_preview)
        self.update_preview()

    def update_preview(self):
        try:
            check_capture_paths(self.catalog.root, self.writer.text())
            if self.path:
                entries, duplicates = preview_han_file(self.path, self.repeats.value())
            else:
                entries = [(c, self.repeats.value(), i) for i, c in enumerate('永中人大小天地日月山水')]
                duplicates = []
            self.entries = entries
            self.summary.setText(f'{len(entries)} 个汉字 · 共 {sum(c for _, c, _ in entries)} 份；本任务按字表份数采集，不自动抵扣其他任务。\n'
                                 f'来源：{self.path or "内置汉字字表"}\n保存到：{self.catalog.root}\n'
                                 + (f'同字符同份数重复行已合并：{duplicates}' if duplicates else '重复份数冲突会阻止创建。'))
            self.preview.setPlainText('\n'.join(f'{char}　{count} 份' for char, count, _ in entries))
            self.error.clear()
            self.ok.setEnabled(True)
        except (OSError, ValueError) as error:
            self.entries = None
            self.error.setText(str(error))
            self.ok.setEnabled(False)

    def accept(self):
        self.update_preview()
        if not self.writer.text():
            self.error.setText('请选择或新建书写者')
        elif not self.name.text().strip():
            self.error.setText('请填写任务名称')
        elif self.entries:
            super().accept()


class RecommendedTaskDialog(QtWidgets.QDialog):
    def __init__(self, catalog, writer, stage, structures, parent):
        super().__init__(parent)
        self.catalog, self.stage, self.structures = catalog, stage, structures
        self.entries = ()
        self.job = None
        self.cancel_scan = Event()
        self.disposing = False
        self.setWindowTitle(stage.title)
        self.setObjectName('recommended_capture_task')
        self.resize(510, 440)
        layout = QtWidgets.QVBoxLayout(self)
        writer_row = QtWidgets.QHBoxLayout()
        label = QtWidgets.QLabel('书写者')
        self.writer = WriterPicker(catalog, writer)
        label.setBuddy(self.writer)
        writer_row.addWidget(label)
        writer_row.addWidget(self.writer, 1)
        add = QtWidgets.QPushButton('新建书写者…')
        add.clicked.connect(self.add_writer)
        writer_row.addWidget(add)
        layout.addLayout(writer_row)
        self.summary = QtWidgets.QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.preview = QtWidgets.QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setAccessibleName('待录汉字')
        layout.addWidget(self.preview, 1)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.start = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.start.setText('开始采集')
        self.start.setProperty('inkRole', 'primary')
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setText('关闭')
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.writer.textChanged.connect(self.scan)
        self.scan()

    def add_writer(self):
        if new_writer(self.catalog, self.writer, self):
            self.scan()

    def scan(self):
        from .fonts.ui import Job

        self.cancel_scan.set()
        self.entries = ()
        self.start.setEnabled(False)
        self.preview.clear()
        writer = self.writer.text()
        if not writer:
            self.summary.setText('请选择或新建书写者。')
            return
        try:
            check_capture_paths(self.catalog.root, writer)
        except ValueError as error:
            self.summary.setText(str(error))
            return
        self.summary.setText('正在检查此书写者的已有样本…')
        if self.job is not None:
            return
        self.cancel_scan = Event()
        catalog, stage, structures, cancelled = self.catalog, self.stage, self.structures, self.cancel_scan
        self.job = Job(lambda _: remaining_entries(catalog, writer, stage, structures, cancelled.is_set))
        self.job.signals.completed.connect(self.scanned, QtCore.Qt.ConnectionType.QueuedConnection)
        self.job.signals.failed.connect(self.scan_failed, QtCore.Qt.ConnectionType.QueuedConnection)
        QtCore.QThreadPool.globalInstance().start(self.job)

    def dispose(self):
        self.disposing = True
        self.cancel_scan.set()
        if self.job is None:
            self.deleteLater()

    def finish_scan(self):
        self.job = None
        if self.disposing:
            self.deleteLater()
        elif self.cancel_scan.is_set():
            self.scan()
        else:
            return True
        return False

    @QtCore.Slot(object)
    def scanned(self, entries):
        if not self.finish_scan():
            return
        self.entries = entries
        total = len(self.stage.entries)
        self.summary.setText(f'本档已具备 {total - len(entries)} / {total} 字 · 剩余 {len(entries)} 字' if entries
                             else f'本档 {total} 字均已有合格样本。')
        self.preview.setPlainText('\n'.join(f'{char}　1 份' for char, _, _ in entries))
        self.start.setEnabled(bool(entries))

    @QtCore.Slot(str)
    def scan_failed(self, error):
        if self.finish_scan():
            self.summary.setText(f'读取样本失败：{error}')

    def accept(self):
        if self.entries and self.start.isEnabled():
            super().accept()


class TaskListDialog(QtWidgets.QDialog):
    change_requested = QtCore.Signal(object, str)

    def __init__(self, catalog, parent=None):
        super().__init__(parent)
        self.catalog, self.result_action = catalog, None
        self.setWindowTitle('采集任务管理')
        self.setObjectName('capture_task_list')
        self.resize(920, 570)
        layout = QtWidgets.QVBoxLayout(self)
        from .resource_commands import ResourceCommandBar, bind_resource_menu

        self.search = QtWidgets.QLineEdit()
        self.search.setAccessibleName('搜索采集任务')
        self.search.setPlaceholderText('搜索任务、书写者或 ID')
        self.search.setClearButtonEnabled(True)
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setProperty("inkDataTable", True)
        self.tree.setAccessibleName('采集任务')
        self.tree.setHeaderLabels(['任务', '类别', '书写者', '状态', '已保存 / 总份数'])
        commands = ResourceCommandBar('采集任务操作')
        self.actions = {}
        self.open_button = QtWidgets.QPushButton('继续采集')
        self.open_button.setAutoDefault(False)
        self.open_button.setProperty('inkRole', 'primary')
        self.open_button.clicked.connect(lambda: self.choose('open'))
        commands.add_widget(self.open_button)
        self.actions['open'] = self.open_button
        self.actions['rename'] = commands.add_icon('重命名任务…', 'rename', lambda: self.choose('rename'),
                                                   view=self.tree, shortcut='F2')
        self.actions['delete'] = commands.add_icon('删除任务…', 'remove', lambda: self.choose('delete'),
                                                   view=self.tree, shortcut='Delete')
        for action, title in [('copy', '复制未录部分…'), ('cancel', '取消任务…'), ('restore', '恢复任务')]:
            self.actions[action] = commands.menu_action(title, lambda checked=False, a=action: self.choose(a))
        self.details_action = commands.menu_action('任务详情…', self.show_task_details)
        self.more_button = commands.add_more()
        commands.add_widget(self.search, 1)
        layout.addWidget(commands)
        layout.addWidget(self.tree, 1)
        self.info = QtWidgets.QLabel()
        self.info.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.info.setWordWrap(True)
        layout.addWidget(self.info)
        close = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
        close.button(QtWidgets.QDialogButtonBox.StandardButton.Close).setText('关闭')
        close.rejected.connect(self.reject)
        layout.addWidget(close)
        self.open_menu_action = QtGui.QAction(self.open_button.text(), self)
        self.open_menu_action.triggered.connect(lambda: self.choose('open'))
        bind_resource_menu(self.tree, self.open_menu_action,
                           *(self.actions[key] for key in ('rename', 'delete', 'copy', 'cancel', 'restore')),
                           self.details_action)
        self.search.textChanged.connect(self.filter_items)
        self.tree.itemSelectionChanged.connect(self.selection_changed)
        self.tree.itemDoubleClicked.connect(lambda *_: self.choose('open'))
        writers = catalog.writers()
        for entry in catalog.tasks():
            task = entry['task']
            status = {'active':'进行中', 'paused':'已暂停', 'cancelled':'已取消', 'archived':'已归档', 'damaged':'需要修复'}[entry['state']]
            if task and task.is_complete and entry['state'] not in ('cancelled', 'archived'):
                status = '已完成'
            item = QtWidgets.QTreeWidgetItem([task.name if task else entry['path'].parent.name,
                '汉字样本' if entry['kind'] == 'han' else '标点与扩展',
                writers.get(task.writer_id, {'name':task.writer_id})['name'] if task else '—', status,
                f'{task.completed_count} / {len(task.items)}' if task else '—'])
            item.setData(0, QtCore.Qt.UserRole, entry)
            self.tree.addTopLevelItem(item)
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        for column in range(1, self.tree.columnCount()):
            header.setSectionResizeMode(column, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.selection_changed()

    def filter_items(self, text):
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            entry = item.data(0, QtCore.Qt.UserRole)
            item.setHidden(text.casefold() not in (' '.join(item.text(c) for c in range(5)) + str(entry['path'])).casefold())
        self.selection_changed()

    def selected_entry(self):
        item = self.tree.currentItem()
        if item is not None and item.isSelected() and not item.isHidden():
            return item.data(0, QtCore.Qt.UserRole)
        return None

    def selection_changed(self):
        entry = self.selected_entry()
        task = entry['task'] if entry else None
        inactive = bool(task and entry['state'] in ('cancelled', 'archived'))
        title = '打开任务' if task and task.is_complete else '继续采集'
        self.open_button.setText(title)
        self.open_menu_action.setText(title)
        self.open_button.setEnabled(bool(task and not inactive))
        self.open_menu_action.setEnabled(self.open_button.isEnabled())
        for action in ('rename', 'delete'):
            self.actions[action].setEnabled(bool(task))
        self.actions['copy'].setEnabled(bool(task and not task.is_complete))
        self.actions['cancel'].setVisible(bool(task and not inactive and not task.is_complete))
        self.actions['restore'].setVisible(inactive)
        self.details_action.setEnabled(entry is not None)
        self.more_button.setEnabled(entry is not None)
        error = entry['error'] if entry else ''
        self.info.setText('需要修复，原文件未修改：' + error if error else '')
        self.info.setVisible(bool(error))

    def show_task_details(self):
        entry = self.selected_entry()
        if entry is None:
            return
        dialog = QtWidgets.QMessageBox(self)
        dialog.setWindowTitle('任务详情')
        dialog.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        dialog.setText(entry['task'].name if entry['task'] else entry['path'].parent.name)
        dialog.setInformativeText(str(entry['path']))
        dialog.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        dialog.exec()

    def choose(self, action):
        entry = self.selected_entry()
        control = self.actions[action]
        if entry is None or not control.isEnabled() or not control.isVisible():
            return
        if action in ('rename', 'delete'):
            self.change_requested.emit(entry, action)
        else:
            self.result_action = entry, action
            self.accept()

    def update_task_row(self, entry, task):
        for index in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(index)
            if item.data(0, QtCore.Qt.UserRole)['path'] != entry['path']:
                continue
            if task is None:
                self.tree.takeTopLevelItem(index)
            else:
                item.setText(0, task.name)
                item.setData(0, QtCore.Qt.UserRole, dict(entry, task=task))
            break
        self.filter_items(self.search.text())


class CaptureLifecycleMixin:
    """Both managed widgets share guards, pinned roots, task lists and rerecording."""
    def _task_dependencies(self):
        if not getattr(self, '_capture_catalog', None):
            return super()._task_dependencies()
        from handwriting_collector.storage import SampleStorage

        from .symbol_capture import SymbolStorage
        root = self._managed_root or self._capture_catalog.task_root(self._capture_kind)
        storage = SymbolStorage(root, self.variant_note.text) if self._capture_kind == 'symbol' else SampleStorage(root)
        return root, ManagedRepository(root, self), storage

    def _can_switch(self):
        if self.canvas.pen_down:
            QtWidgets.QMessageBox.information(self, '请先抬笔', '当前正在书写，请先抬笔再操作。')
            return False
        if not self.canvas.trajectory.point_count:
            return True
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle('当前笔迹尚未保存')
        box.setText('保存当前笔迹后继续，或放弃本次笔迹；已有样本不受影响。')
        save = box.addButton('保存并继续', QtWidgets.QMessageBox.AcceptRole)
        discard = box.addButton('放弃当前笔迹', QtWidgets.QMessageBox.DestructiveRole)
        back = box.addButton('返回采集', QtWidgets.QMessageBox.RejectRole)
        box.setDefaultButton(back)
        save.setEnabled(bool(self.task and self.save_button.isEnabled()))
        box.exec()
        if box.clickedButton() is save:
            self.save_current()
            return not self.canvas.trajectory.point_count
        return box.clickedButton() is discard

    def _capture_error(self, error):
        QtWidgets.QMessageBox.warning(self, '采集操作未完成', str(error) + '\n原任务和样本保留；可在任务列表查看数据路径。')

    def set_task(self, task):
        self._replacement = None
        if getattr(self, '_capture_catalog', None):
            root = self._capture_catalog.task_root(self._capture_kind)
            self._managed_root = root
            self._managed_stamp = task_hash(root / 'tasks' / task.task_id / 'state.json')
            self._capture_catalog.set_state(self._capture_kind, task.task_id, 'active')
        super().set_task(task)
        if getattr(self, '_capture_catalog', None):
            self.writer_picker.reload(task.writer_id)
            self.task_help.clear()
            self._sync_selected_writer(task.writer_id)

    def refresh(self):
        super().refresh()
        if getattr(self, '_capture_catalog', None):
            for button in (self.pause_button, self.cancel_task_button):
                button.setEnabled(self.task is not None)
            self.review_button.setEnabled(bool(self.task and self.task.completed_count and not self.canvas.pen_down))
            if self.task:
                skipped = sum(i.status == 'skipped' for i in self.task.items)
                self.progress_label.setText(f'已保存 {self.task.completed_count} / {len(self.task.items)} · 稍后录 {skipped}')
                key = stage_key(self.task.source)
                if key and not self.task.source.startswith(CUMULATIVE_PREFIX):
                    total = stage_size(self.task.source)
                    reused = total - len(self.task.items)
                    done = reused + self.task.completed_count
                    self.progress_bar.setRange(0, total)
                    self.progress_bar.setValue(done)
                    self.progress_label.setText(f'本档 {done} / {total} 字 · 已有 {reused} · 剩余 {total - done} · 稍后录 {skipped}')
            if hasattr(self, "capture_workspace"):
                self.capture_workspace.refresh()

    def _close_task(self):
        self._replacement = None
        self.task = None
        self._managed_root, self._managed_stamp = None, None
        if hasattr(self, '_task_root'):
            self._task_root = None
        self.canvas.clear()
        if hasattr(self, 'variant_note'):
            self.variant_note.clear()
        self.writer_edit.setText(self._capture_selected())
        self.writer_picker.reload(self._capture_selected())
        self.refresh()

    def pause_task(self):
        if self.task and self._can_switch():
            try:
                self._capture_catalog.set_state(self._capture_kind, self.task.task_id, 'paused')
                self._close_task()
            except (OSError, ValueError) as error:
                self._capture_error(error)

    def cancel_task(self):
        if not self.task:
            return
        if QtWidgets.QMessageBox.question(self, '取消任务（保留样本）',
            '停止此任务的剩余采集？已保存样本和进度全部保留，可在任务列表恢复。',
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.No) != QtWidgets.QMessageBox.Yes:
            return
        if self._can_switch():
            try:
                self._capture_catalog.set_state(self._capture_kind, self.task.task_id, 'cancelled')
                self._close_task()
            except (OSError, ValueError) as error:
                self._capture_error(error)

    def _can_reassign_task(self):
        import json

        from .symbol_tasks import source_configuration

        task = self.task
        if stage_key(task.source) or task.completed_count or source_configuration(task.source)['reuse']:
            return False
        return not (
            any(json.loads(p.read_text('utf-8')).get('task_id') == task.task_id
                for p in (self._managed_root / 'revisions').glob('*/revision.json'))
            or any(json.loads(p.read_text('utf-8')).get('task', {}).get('task_id') == task.task_id
                   for p in (self._managed_root / 'samples' / task.writer_id).glob('*/*.json'))
        )

    def choose_writer(self, key):
        if not key:
            if self.task:
                self.writer_picker.reload(self.task.writer_id)
            return
        old = self.task.writer_id if self.task else self.writer_edit.text()
        try:
            if self.task and key != old:
                if self._can_reassign_task():
                    if not self._can_switch():
                        self.writer_picker.reload(old)
                        return
                    # The guard may have saved the first specimen under the
                    # original author. Never reassign that now-populated task.
                    if self.task.completed_count:
                        self.writer_picker.reload(old)
                        self.task_help.setText('刚才的笔迹已保存给原书写者，任务归属未改变；请暂停后新建或复制未录部分。')
                        return
                    if QtWidgets.QMessageBox.question(self, '更换任务书写者', '此任务尚未保存样本，确认更换书写者？',
                        QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.No) != QtWidgets.QMessageBox.Yes:
                        self.writer_picker.reload(old)
                        return
                    updated = type(self.task).from_dict(self.task.to_dict())
                    updated.writer_id = key
                    with self.task_lock():
                        self._task_dependencies()[1].save(updated)
                    self.canvas.clear()
                    self.set_task(updated)
                else:
                    if QtWidgets.QMessageBox.question(self, '切换书写者',
                        '暂停当前任务并切换书写者？采集进度和样本仍归当前书写者。',
                        QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.No) != QtWidgets.QMessageBox.Yes:
                        self.writer_picker.reload(old)
                        return
                    self.pause_task()
                    if self.task:
                        self.writer_picker.reload(old)
                        return
            self.writer_edit.setText(key)
            self.writer_picker.reload(key)
            self._sync_selected_writer(key)
            self.refresh()
        except (OSError, ValueError) as error:
            self.writer_picker.reload(old)
            self._capture_error(error)

    def _capture_selected(self):
        return self._capture_window.capture_selected_writer

    def _sync_selected_writer(self, key):
        self._capture_window.capture_selected_writer = key
        for other in (self._capture_window.single_widget, self._capture_window.symbol_widget):
            if other is not self and not other.task and hasattr(other, 'writer_picker'):
                other.writer_edit.setText(key)
                other.writer_picker.reload(key)
                other.refresh()
        self._capture_window.writer_selected.emit(key)

    def task_lock(self):
        from contextlib import contextmanager
        @contextmanager
        def locked():
            if not self.task or self._managed_root is None:
                yield
                return
            from .capture_management import managed_task_lock_path
            path = self._managed_root / 'tasks' / self.task.task_id / 'state.json'
            lock = QtCore.QLockFile(str(managed_task_lock_path(path)))
            if not lock.tryLock(0):
                raise ValueError('另一窗口正在保存此任务，请稍后重试')
            try:
                expected = self._managed_stamp
                state = self._capture_catalog.read()['tasks'].get(self._capture_kind + ':' + self.task.task_id, 'active')
                if state != 'active':
                    raise ValueError('此任务已暂停、取消或归档，请在任务列表恢复或重新打开')
                if expected is not None and task_hash(path) != expected:
                    raise ValueError('任务已被其他窗口修改，请重新打开；当前笔迹保留')
                yield
            finally:
                lock.unlock()
        return locked()

    def save_current(self):
        if not getattr(self, '_capture_catalog', None):
            return super().save_current()
        if getattr(self, '_capture_saving', False):
            return
        self._capture_saving = True
        try:
            with self.task_lock():
                if self.task and not self.canvas.pen_down:
                    check_capture_paths(self._managed_root, self.task.writer_id)
                    if getattr(self, "_replacement", None):
                        self.save_replacement()
                    else:
                        super().save_current()
        except (OSError, ValueError) as error:
            self._capture_error(error)
        finally:
            self._capture_saving = False

    def skip_current(self):
        if getattr(self, "_replacement", None):
            slot = self._replacement[1][0]
            if self._can_switch() and self._replacement and slot == self._replacement[1][0]:
                self.next_replacement()
            return
        if not getattr(self, '_capture_catalog', None):
            return super().skip_current()
        if self._can_switch():
            try:
                with self.task_lock():
                    super().skip_current()
            except (OSError, ValueError) as error:
                self._capture_error(error)

    def import_task(self):
        if not getattr(self, '_capture_catalog', None):
            return super().import_task()
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, '选择汉字字表', '', '字表 (*.txt *.csv)')
        if path:
            self.configure_han_task(path)

    def create_example_task(self):
        if not getattr(self, '_capture_catalog', None):
            return super().create_example_task()
        self.configure_han_task()

    def configure_han_task(self, path=None):
        self.new_capture_task(path=path)

    def new_capture_task(self, _checked=False, *, path=None, stage_key="components450"):
        from .capture_task_dialog import CaptureTaskDialog

        try:
            dialog = CaptureTaskDialog(self, path=path, stage_key=stage_key)
            try:
                if dialog.exec() != QtWidgets.QDialog.Accepted or not self._can_switch():
                    return
                if self._capture_kind == "symbol":
                    self._start(dialog.name.text().strip(), dialog.entries, dialog.source, dialog.writer)
                elif dialog.sources.currentIndex() == 0:
                    self.start_recommended_task(dialog.stage, dialog.writer, dialog.entries,
                                                dialog.name.text().strip())
                else:
                    self._start_han_task(dialog.name.text().strip(), dialog.source,
                                         dialog.writer, dialog.entries)
            finally:
                dialog.dispose()
        except (OSError, ValueError) as error:
            self._capture_error(error)

    def _start_han_task(self, name, source, writer, entries):
        from handwriting_collector.tasks import CollectionTask, TaskRepository

        task = CollectionTask.create(name, source, writer, entries)
        TaskRepository(self._capture_catalog.root).save(task)
        if self.task:
            self._capture_catalog.set_state(self._capture_kind, self.task.task_id, 'paused')
        self._managed_root = None
        self.set_task(task)

    def configure_recommended_task(self, key):
        self.new_capture_task(stage_key=key)

    def start_recommended_task(self, stage, selected, entries, name):
        try:
            catalog = self._capture_catalog
            lock = QtCore.QLockFile(str(catalog.root / '.recommended-capture.lock'))
            if not lock.tryLock(0):
                raise ValueError('另一窗口正在打开推荐录制任务，请稍后重试')
            try:
                entries = remaining_entries(catalog, selected, stage, self.structures)
                if not entries:
                    raise ValueError("此累计目标均已有合格样本，无需创建任务。")
                matches = []
                for candidate in catalog.tasks():
                    task = candidate['task']
                    if not task or candidate['kind'] != 'han' or candidate['state'] not in ('active', 'paused'):
                        continue
                    if task.source != stage.source or task.writer_id != selected or task.name != name:
                        continue
                    pending = tuple((item.character, item.repeat_total, item.source_index)
                                    for item in task.items if item.status != 'completed')
                    if pending == entries:
                        matches.append(candidate)
                if matches:
                    entry = max(matches, key=lambda item: item['task'].created_at)
                    self.open_managed_task(entry, check_switch=False)
                else:
                    self._start_han_task(name, stage.source, selected, entries)
            finally:
                lock.unlock()
        except (OSError, ValueError) as error:
            self._capture_error(error)

    def resume_task(self, *, quiet=False):
        if getattr(self, '_capture_catalog', None):
            if not quiet:
                self.task_list()
        else:
            return super().resume_task(quiet=quiet)

    def open_managed_task(self, entry, *, check_switch=True):
        if check_switch and not self._can_switch():
            return
        self.finish_managed_task(entry, prepare_managed_task(entry, self._capture_catalog))

    def finish_managed_task(self, entry, prepared):
        from handwriting_collector.tasks import TaskRepository

        task, stamp, recovered = prepared
        path = entry['path']
        with managed_task_lock(path):
            catalog = self._capture_catalog
            state = catalog.read()['tasks'].get(f'{self._capture_kind}:{task.task_id}', 'paused')
            if (entry['root'] != catalog.task_root(self._capture_kind)
                    or state not in ('active', 'paused') or stamp != task_hash(path)):
                raise ValueError('任务已变化，请重新打开任务列表')
            if recovered:
                TaskRepository(entry['root']).save(task)
            if self.task and self.task.task_id != task.task_id:
                catalog.set_state(self._capture_kind, self.task.task_id, 'paused')
            self.set_task(task)

    def task_list(self):
        try:
            dialog = TaskListDialog(self._capture_catalog, self)
            dialog.change_requested.connect(lambda entry, action: self.change_list_task(dialog, entry, action))
            try:
                result = dialog.exec()
                decision = dialog.result_action
            finally:
                dialog.deleteLater()
            if result != QtWidgets.QDialog.Accepted:
                return
            entry, action = decision
            target = self._capture_window.single_widget if entry['kind'] == 'han' else self._capture_window.symbol_widget
            if action == 'open':
                target.capture_workspace.resume(entry)
            elif action == 'copy':
                self.edit_task(entry, action, target)
            elif action == 'restore':
                self._capture_catalog.set_state(entry['kind'], entry['task'].task_id, 'paused')
                target.capture_workspace.resume(entry)
            elif action == 'cancel':
                if target.task and target.task.task_id == entry['task'].task_id:
                    target.cancel_task()
                elif QtWidgets.QMessageBox.question(self, '取消任务', '停止剩余采集并保留样本，可恢复？',
                    QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.No) == QtWidgets.QMessageBox.Yes:
                    self._capture_catalog.set_state(entry['kind'], entry['task'].task_id, 'cancelled')
        except (OSError, ValueError) as error:
            self._capture_error(error)

        finally:
            for widget in (self._capture_window.single_widget, self._capture_window.symbol_widget):
                widget.capture_workspace.recent_key = None
                widget.refresh()

    def change_list_task(self, dialog, entry, action):
        target = self._capture_window.single_widget if entry['kind'] == 'han' else self._capture_window.symbol_widget
        title = '重命名任务' if action == 'rename' else '删除任务'
        try:
            if action == 'rename':
                if task := target.rename_managed_task(entry, dialog):
                    dialog.update_task_row(entry, task)
            elif target.delete_managed_task(entry, dialog):
                dialog.update_task_row(entry, None)
        except (OSError, ValueError, KeyError, TypeError) as error:
            QtWidgets.QMessageBox.warning(dialog, title, str(error))

    def rename_managed_task(self, entry, parent):
        from handwriting_collector.tasks import TaskRepository

        original = entry['task']
        name, ok = QtWidgets.QInputDialog.getText(parent, '重命名任务', '新名称：', text=original.name)
        name = name.strip()
        if not ok or not name or name == original.name:
            return None
        path = entry['path']
        repository = TaskRepository(entry['root'])
        with managed_task_lock(path):
            task = repository.load(path)
            if task.to_dict() != original.to_dict():
                raise ValueError('任务已变化，请重新打开任务列表')
            task.name = name
            repository.save(task)
            if self.task and self.task.task_id == task.task_id:
                # Keep the live task and any unfinished ink on its canvas.
                self.task.name = name
                self._managed_stamp = task_hash(path)
        self.capture_workspace.recent_key = None
        self.refresh()
        return task

    def delete_managed_task(self, entry, parent):
        from handwriting_collector.tasks import TaskRepository

        from .resource_delete import delete_choice, delete_resource

        task = entry['task']
        if self.task and self.task.task_id == task.task_id:
            raise ValueError('请先暂停正在打开的采集任务')
        choice = delete_choice(parent, task.name, '删除任务和进度。已保存的样本仍保留在样本库中。')
        if not choice:
            return False
        path = entry['path']
        with managed_task_lock(path):
            current = TaskRepository(entry['root']).load(path)
            if current.to_dict() != task.to_dict():
                raise ValueError('任务已变化，请刷新任务列表后重试')
            delete_resource(path.parent, entry['root'] / 'tasks', choice)
        self.capture_workspace.recent_key = None
        self.refresh()
        return True

    def edit_task(self, entry, action, target):
        import json

        from handwriting_collector.tasks import CollectionTask, TaskRepository

        from .resource_catalog import atomic_json
        from .symbol_tasks import CUSTOM_PREFIXES, source_configuration
        repository = TaskRepository(entry['root'])
        if action == 'rename':
            return target.rename_managed_task(entry, self)
        pending = [i for i in entry['task'].items if i.status != 'completed']
        if not pending:
            raise ValueError('该任务没有未录份次；已完成样本可通过重录入口处理')
        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle('复制未录部分为新任务')
        layout = QtWidgets.QVBoxLayout(dialog)
        layout.addWidget(QtWidgets.QLabel(f'复制 {len(pending)} 个未录份次；原任务、样本、进度不变。新书写者不继承原复用确认。'))
        picker = WriterPicker(self._capture_catalog, self._capture_selected())
        layout.addWidget(picker)
        create = QtWidgets.QPushButton('新建书写者…')
        create.clicked.connect(lambda: new_writer(self._capture_catalog, picker, dialog))
        layout.addWidget(create)
        name = QtWidgets.QLineEdit(entry['task'].name + ' · 未录部分')
        layout.addWidget(name)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() != QtWidgets.QDialog.Accepted:
            return
        if not picker.text() or not name.text().strip():
            raise ValueError('请选择书写者并填写新任务名称')
        if repository.load(entry['path']).to_dict() != entry['task'].to_dict():
            raise ValueError('原任务已变化，请重新复制未录部分')
        counts = {}
        for item in pending:
            key = item.character, item.source_index
            counts[key] = counts.get(key, 0) + 1
        source = entry['task'].source
        if stage_key(source):
            source = 'copy:' + entry['task'].task_id
        if source.startswith(CUSTOM_PREFIXES):
            config = source_configuration(source)
            config['reuse'] = []
            prefix = next(prefix for prefix in CUSTOM_PREFIXES if source.startswith(prefix))
            source = prefix + json.dumps(config, separators=(',', ':'))
        task = CollectionTask.create(name.text().strip(), source, picker.text(), [(c,n,index) for (c,index),n in counts.items()])
        path = repository.path_for(task.task_id)
        path.parent.mkdir(parents=True, exist_ok=False)
        atomic_json(path.parent / 'copy-origin.json', {'schema_version':'inkstruct_capture_task_copy_v1',
            'task_id':task.task_id, 'source_task_id':entry['task'].task_id, 'source_state_sha256':task_hash(entry['path']),
            'source_item_ids':[i.item_id for i in pending]})
        repository.save(task)
        QtWidgets.QMessageBox.information(self, '新任务已创建', '原任务不变；请在任务列表选择新任务后继续采集。')

    def start_replacement(self, ids):
        original = self._replacement[0] if getattr(self, "_replacement", None) else self.task
        if not original:
            raise ValueError("请先打开采集任务")
        positions = [i for i, item in enumerate(original.items)
                     if item.item_id in ids and item.status == "completed"]
        if not positions:
            raise ValueError("所选样本已变化，请刷新任务后重试")
        self._replacement = original, positions
        self.show_replacement()

    def show_replacement(self):
        original, positions = self._replacement
        clone = type(original).from_dict(original.to_dict())
        clone.cursor = positions[0]
        clone.items[clone.cursor].status = "pending"
        self.task = clone
        self.canvas.clear()
        if hasattr(self, "variant_note"):
            self.variant_note.clear()
        self.task_help.setText(f"正在重录「{clone.items[clone.cursor].character}」 · 剩余 {len(positions)} 份 · 保存后替换原样本")
        self.refresh()

    def next_replacement(self):
        original, positions = self._replacement
        positions.pop(0)
        if positions:
            self.show_replacement()
        else:
            self.task = original
            self._replacement = None
            self.canvas.clear()
            self.task_help.clear()
            self.refresh()

    def save_replacement(self):
        if not self.canvas.trajectory.point_count:
            return
        if self._capture_kind == "han":
            check = self._stroke_check()
            if not check or (not check.matches and (not self.connected_mode.isChecked() or check.expected is None)):
                raise ValueError(check.message if check else "无法核对笔画数量")
        if not self.boundary_guard.allow_save():
            return
        from .symbol_revisions import replace_completed

        original, positions = self._replacement
        root, _, storage = self._task_dependencies()
        replace_completed(root, original, original.items[positions[0]], storage, self.canvas)
        self.next_replacement()

    def review_saved(self):
        if not self.task or not self.task.completed_count:
            return
        from .symbol_review_dialog import SymbolReviewDialog
        original = self._replacement[0] if getattr(self, "_replacement", None) else self.task
        dialog = SymbolReviewDialog(original, self._task_dependencies()[0], self, replace_in_place=True)
        try:
            if dialog.exec() == QtWidgets.QDialog.Accepted and self._can_switch():
                self.start_replacement(dialog.selected_ids())
        except (OSError, ValueError) as error:
            self._capture_error(error)
        finally:
            dialog.deleteLater()


def install_capture_management(window, root):
    window.capture_selected_writer = ''
    catalog = CaptureCatalog(root)
    for kind, widget in [('han', window.single_widget), ('symbol', window.symbol_widget)]:
        widget._capture_kind, widget._capture_catalog, widget._capture_window = kind, catalog, window
        widget._managed_root, widget._managed_stamp = None, None
        widget.writer_edit.clear()
        widget.writer_edit.hide()
        for label in widget.findChildren(QtWidgets.QLabel):
            if label.text() == '书写者 ID':
                label.hide()
        widget.resume_button.hide()
        widget.example_button.setText('创建任务')
        panel = QtWidgets.QWidget()
        panel.setObjectName('capture_writer_panel')
        column = QtWidgets.QVBoxLayout(panel)
        column.setContentsMargins(12, 10, 12, 10)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel('书写者'))
        widget.writer_picker = WriterPicker(catalog)
        row.addWidget(widget.writer_picker, 1)
        profiles = QtWidgets.QPushButton('书写者资料')
        profile_menu = QtWidgets.QMenu(profiles)
        profile_menu.addAction('导入书写者资料…', lambda _checked=False, w=widget: transfer_writer_profile(w, importing=True))
        profile_menu.addAction('导出当前书写者资料…', lambda _checked=False, w=widget: transfer_writer_profile(w, importing=False))
        profile_menu.addSeparator()
        profile_menu.addAction('导入样本文件或 ZIP 到当前书写者…', lambda _checked=False, w=widget: import_writer_samples(w))
        profile_menu.addAction('导入样本目录到当前书写者…', lambda _checked=False, w=widget: import_writer_samples(w, directory=True))
        profiles.setMenu(profile_menu)
        row.addWidget(profiles)
        column.addLayout(row)
        widget.task_help = QtWidgets.QLabel()
        widget.task_help.setWordWrap(True)
        column.addWidget(widget.task_help)
        actions = QtWidgets.QHBoxLayout()
        task_list = QtWidgets.QPushButton('任务列表…')
        task_list.setObjectName('capture_task_list_button')
        samples = QtWidgets.QPushButton('样本库…')
        samples.setObjectName('capture_sample_library')
        samples.clicked.connect(lambda _checked=False, w=widget: open_sample_library(w))
        actions.addWidget(samples)
        widget.pause_button = QtWidgets.QPushButton('暂停并关闭')
        widget.pause_button.setObjectName('capture_pause_task')
        widget.cancel_task_button = QtWidgets.QPushButton('取消任务…')
        widget.cancel_task_button.setObjectName('capture_cancel_task')
        if kind == 'han':
            widget.review_button = QtWidgets.QPushButton('查看 / 重录已保存…')
            widget.review_button.clicked.connect(widget.review_saved)
            actions.addWidget(widget.review_button)
        for button in (task_list, widget.pause_button, widget.cancel_task_button):
            actions.addWidget(button)
        column.addLayout(actions)
        widget.layout().insertWidget(0, panel)
        widget.writer_picker.textChanged.connect(widget.choose_writer)
        def create(_checked=False, w=widget):
            key = new_writer(w._capture_catalog, w.writer_picker, w)
            if key:
                w.choose_writer(key)
        def rename_current(_checked=False, w=widget):
            key = w.task.writer_id if w.task else w.writer_edit.text()
            if not key:
                return
            name, ok = QtWidgets.QInputDialog.getText(w, '修改显示名称', '只改名称，不改样本归属：', text=w._capture_catalog.writers()[key]['name'])
            if ok:
                try:
                    w._capture_catalog.rename_writer(key, name)
                    for other in (window.single_widget, window.symbol_widget):
                        other.writer_picker.reload(other.task.writer_id if other.task else other.writer_edit.text())
                except (OSError, ValueError) as error:
                    w._capture_error(error)
        task_list.clicked.connect(widget.task_list)
        widget.pause_button.clicked.connect(widget.pause_task)
        widget.cancel_task_button.clicked.connect(widget.cancel_task)
        from .capture_workspace import CaptureWorkspace

        widget.capture_workspace = CaptureWorkspace(widget, panel, create, rename_current,
                                                    profiles, task_list, samples)
        widget.refresh()


def open_sample_library(widget):
    navigate = getattr(widget._capture_window, 'open_sample_library', None)
    if navigate is not None:
        navigate(widget.writer_picker.text())
        return
    from .sample_library_ui import SampleLibraryDialog

    dialog = SampleLibraryDialog(widget._capture_catalog, widget.writer_picker.text(), widget)
    dialog.exec()


def transfer_writer_profile(widget, *, importing):
    catalog = widget._capture_catalog
    key = widget.writer_picker.text()
    filters = 'InkStruct 书写者资料 (*.inkwriter)'
    try:
        if importing:
            path, _ = QtWidgets.QFileDialog.getOpenFileName(widget, '导入书写者资料', '', filters)
            if path:
                key = catalog.import_writer(path)
                widget.writer_picker.reload(key)
                widget.choose_writer(key)
        elif key:
            path, _ = QtWidgets.QFileDialog.getSaveFileName(widget, '导出书写者资料', key + '.inkwriter', filters)
            if path:
                catalog.export_writer(key, path)
        else:
            raise ValueError('请先选择要导出的书写者')
    except (OSError, ValueError) as error:
        widget._capture_error(error)


def import_writer_samples(widget, *, directory=False):
    from .fonts.ui import Job
    from .writer_samples import SampleImports, inspect_samples

    if getattr(widget, '_writer_import_job', None) is not None:
        return
    writer = widget.writer_picker.text()
    if not writer:
        widget._capture_error(ValueError('请先选择接收样本的书写者'))
        return
    if directory:
        path = QtWidgets.QFileDialog.getExistingDirectory(widget, '选择样本目录')
    else:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(widget, '选择样本文件或 ZIP', '', '样本 (*.json *.zip)')
    if not path:
        return
    catalog, kind = widget._capture_catalog, widget._capture_kind

    def start(function, completed):
        job = widget._writer_import_job = Job(function)
        job.signals.completed.connect(completed, QtCore.Qt.ConnectionType.QueuedConnection)
        job.signals.failed.connect(failed, QtCore.Qt.ConnectionType.QueuedConnection)
        QtCore.QThreadPool.globalInstance().start(job)

    def failed(error):
        widget._writer_import_job = None
        widget._capture_error(ValueError(error))

    def finished(count):
        widget._writer_import_job = None
        widget.task_help.setText(f'已向 {writer} 导入 {count} 份新样本。')

    def confirm(selection):
        if widget._capture_catalog is not catalog or widget.writer_picker.text() != writer:
            widget._writer_import_job = None
            return
        box = QtWidgets.QMessageBox(widget)
        box.setWindowTitle('确认样本归属')
        box.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        box.setText(f'原书写者 ID  {selection.writer}\n目标书写者 ID  {writer}\n'
                    f'{len(selection.records)} 份样本，{len(selection.characters)} 个字符\n\n'
                    '确认样本由目标书写者录制。导入副本会记录原书写者、原样本 ID 和哈希。')
        box.setDetailedText(f'{path}\n\n字符范围\n{selection.characters}')
        buttons = QtWidgets.QMessageBox.StandardButton
        box.setStandardButtons(buttons.Yes | buttons.Cancel)
        box.setDefaultButton(buttons.Cancel)
        if box.exec() == buttons.Yes and widget._capture_catalog is catalog and widget.writer_picker.text() == writer:
            start(lambda _: SampleImports(catalog).add(kind, writer, selection), finished)
        else:
            widget._writer_import_job = None

    start(lambda _: inspect_samples(path, kind), confirm)
