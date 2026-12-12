"""The workspace's entry point for inspecting and managing plugins."""

from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from ..app_shell import PaletteIcon
from .online_plugins import OnlinePlugins, PERMISSION_TEXT, make_icon
from .plugin_catalog import PLUGIN_ERRORS, PluginCatalog


STATUS = {
    "enabled": "已启用",
    "disabled": "已停用",
    "unavailable": "无法启用",
    "enable_pending": "等待启用",
    "disable_pending": "等待停用",
}


class ActivationSwitch(QtWidgets.QCheckBox):
    """A switch with Qt's native checked state, focus and keyboard behavior."""

    def __init__(self):
        super().__init__()
        self.setFixedSize(52, 32)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)

    def hitButton(self, position):
        return self.rect().contains(position)

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        palette = self.palette()
        highlight = palette.color(QtGui.QPalette.ColorRole.Accent)
        muted = palette.color(QtGui.QPalette.ColorRole.Mid)
        is_on = self.isChecked()
        fill = highlight if is_on else muted
        knob = palette.button().color()
        if not self.isEnabled():
            fill = palette.color(QtGui.QPalette.ColorGroup.Disabled, QtGui.QPalette.ColorRole.Mid)
            knob = palette.color(QtGui.QPalette.ColorGroup.Disabled, QtGui.QPalette.ColorRole.ButtonText)
        elif self.underMouse():
            fill = fill.lighter(112) if fill.lightness() < 130 else fill.darker(108)
        track = QtCore.QRectF(self.rect()).adjusted(5, 5, -5, -5)
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(fill)
        painter.drawRoundedRect(track, track.height() / 2, track.height() / 2)
        inset = 4
        side = track.height() - inset * 2
        x = track.right() - inset - side if is_on else track.left() + inset
        painter.setBrush(knob)
        painter.drawEllipse(QtCore.QRectF(x, track.top() + inset, side, side))
        if self.hasFocus():
            painter.setPen(QtGui.QPen(highlight, 1.4))
            painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(2, 2, -2, -2), 14, 14)
        painter.end()


class PluginLibrary(QtWidgets.QWidget):
    plugins_changed = QtCore.Signal()
    hook_requested = QtCore.Signal(object, str)

    def __init__(self, workspace, panel=None):
        super().__init__()
        self.setObjectName("plugin_library")
        self.panel = panel
        self.standalone_catalog = PluginCatalog(workspace, supported=False) if panel is None else None
        self.mount_snapshot = None

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(12)
        root.addWidget(self.label("插件库", role="title"))
        self.tabs = QtWidgets.QTabWidget()
        self.tabs.setObjectName("plugin_library_tabs")
        root.addWidget(self.tabs, 1)
        local = QtWidgets.QWidget()
        self.tabs.addTab(local, "已安装")
        column = QtWidgets.QVBoxLayout(local)
        column.setContentsMargins(4, 8, 4, 4)
        heading = QtWidgets.QHBoxLayout()
        scope = self.label("当前工作区", role="sectionTitle")
        scope.setToolTip(str(workspace))
        heading.addWidget(scope)
        heading.addStretch(1)
        self.import_button = QtWidgets.QPushButton("导入插件…")
        self.import_button.setObjectName("plugin_import")
        self.import_button.setProperty("inkRole", "primary")
        PaletteIcon(self.import_button, "import")
        self.import_button.clicked.connect(self.import_plugin)
        heading.addWidget(self.import_button)
        column.addLayout(heading)

        split = QtWidgets.QSplitter()
        split.setChildrenCollapsible(False)
        rail = QtWidgets.QWidget()
        list_column = QtWidgets.QVBoxLayout(rail)
        list_column.setContentsMargins(0, 0, 0, 0)
        list_column.setSpacing(8)
        self.search = QtWidgets.QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText("搜索名称、开发者或标识")
        self.search.setAccessibleName("搜索插件")
        list_column.addWidget(self.search)
        self.filter_box = QtWidgets.QComboBox()
        self.filter_box.setAccessibleName("插件状态")
        self.filter_box.addItem("全部状态", None)
        for key in ("enabled", "disabled", "unavailable"):
            self.filter_box.addItem(STATUS[key], key)
        list_column.addWidget(self.filter_box)
        self.rows = QtWidgets.QListWidget()
        self.rows.setObjectName("plugin_list")
        self.rows.setAccessibleName("插件列表")
        self.rows.setMinimumWidth(145)
        self.rows.setWordWrap(True)
        self.rows.setIconSize(QtCore.QSize(26, 26))
        list_column.addWidget(self.rows, 1)
        split.addWidget(rail)

        scroll = QtWidgets.QScrollArea()
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        detail = QtWidgets.QWidget()
        body = QtWidgets.QVBoxLayout(detail)
        body.setContentsMargins(16, 4, 8, 8)
        body.setSpacing(12)
        summary = QtWidgets.QHBoxLayout()
        summary.setSpacing(10)
        self.detail_icon = QtWidgets.QLabel()
        self.detail_icon.setObjectName("plugin_detail_icon")
        self.detail_icon.setFixedSize(42, 42)
        summary.addWidget(self.detail_icon, 0, QtCore.Qt.AlignmentFlag.AlignTop)
        titles = QtWidgets.QVBoxLayout()
        titles.setSpacing(2)
        self.name = self.label(role="panelTitle")
        self.state = self.label(role="hint")
        titles.addWidget(self.name)
        titles.addWidget(self.state)
        summary.addLayout(titles, 1)
        activation = QtWidgets.QHBoxLayout()
        activation.setSpacing(2)
        self.activation_label = self.label("启用插件")
        activation.addWidget(self.activation_label)
        self.toggle = ActivationSwitch()
        self.toggle.setObjectName("plugin_activation")
        self.toggle.toggled.connect(self.toggle_selected)
        activation.addWidget(self.toggle)
        summary.addLayout(activation)
        body.addLayout(summary)
        self.description = self.label()
        body.addWidget(self.description)
        self.usage = self.label()
        body.addWidget(self.usage)
        self.remove_button = QtWidgets.QPushButton("移除…")
        self.remove_button.setProperty("inkRole", "danger")
        self.remove_button.setObjectName("plugin_remove")
        self.remove_button.clicked.connect(self.remove_selected)
        actions = QtWidgets.QHBoxLayout()
        self.options_button = QtWidgets.QPushButton("设置…")
        self.options_button.setObjectName("plugin_options")
        self.options_button.clicked.connect(self.configure_selected)
        self.run_button = QtWidgets.QPushButton("运行扩展")
        self.run_button.setObjectName("plugin_run")
        for button in (self.options_button, self.run_button, self.remove_button):
            actions.addWidget(button)
        actions.addStretch(1)
        body.addLayout(actions)
        self.metadata = self.label(role="hint")
        self.metadata.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        body.addWidget(self.metadata)
        self.permissions_title = self.label("权限", role="sectionTitle")
        self.permissions = self.label()
        body.addWidget(self.permissions_title)
        body.addWidget(self.permissions)
        body.addStretch(1)
        scroll.setWidget(detail)
        split.addWidget(scroll)
        split.setSizes([275, 800])
        split.setStretchFactor(1, 1)
        column.addWidget(split, 1)
        self.notice = self.label()
        self.notice.hide()
        column.addWidget(self.notice)

        self.rows.currentItemChanged.connect(self.show_selection)
        self.search.textChanged.connect(lambda: self.update_rows())
        self.filter_box.currentIndexChanged.connect(lambda: self.update_rows())
        if self.panel:
            self.panel.machine_state.connect(self.on_machine_state)
        self.online = OnlinePlugins(workspace, self.installed_plugin, self.install_online,
                                    supported=lambda permissions: self.catalog.supports_permissions(permissions))
        self.tabs.addTab(self.online, "在线插件")
        self.update_rows()

    @staticmethod
    def label(text="", *, role=None):
        label = QtWidgets.QLabel(text)
        label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        if role:
            label.setProperty("inkRole", role)
        return label

    @property
    def catalog(self):
        return self.panel.plugin_catalog if self.panel else self.standalone_catalog

    @property
    def writing(self):
        return self.panel is not None and self.panel.busy == "write"

    @property
    def mounted_ids(self):
        return frozenset(plugin.plugin_id for plugin in self.panel.mounted_plugins) if self.panel else frozenset()

    def on_machine_state(self):
        snapshot = (self.writing, self.mounted_ids)
        if snapshot != self.mount_snapshot:
            self.mount_snapshot = snapshot
            if self.isVisible():
                self.update_rows()

    def showEvent(self, event):
        super().showEvent(event)
        self.catalog.refresh()
        self.apply_changes()

    def status(self, item):
        if item.reason:
            return "unavailable"
        if self.writing and item.enabled != (item.contribution.plugin_id in self.mounted_ids):
            return "enable_pending" if item.enabled else "disable_pending"
        return "enabled" if item.enabled else "disabled"

    def selected(self):
        row = self.rows.currentItem()
        if row is not None:
            return self.catalog.entries.get(row.data(QtCore.Qt.ItemDataRole.UserRole))
        return None

    def icon_for(self, item):
        icon = item.contribution.icon if item.contribution else b""
        return make_icon(icon, self.palette())

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QtCore.QEvent.Type.PaletteChange and hasattr(self, "notice"):
            self.update_rows()

    def update_rows(self, key=None):
        old = self.selected()
        key = key or (old.key if old else None)
        query = self.search.text().strip().casefold()
        status_filter = self.filter_box.currentData()
        self.import_button.setEnabled(not self.catalog.error)
        self.import_button.setToolTip(self.catalog.error)
        with QtCore.QSignalBlocker(self.rows):
            self.rows.clear()
            for item in self.catalog.entries.values():
                status = self.status(item)
                direction = {"enable_pending": "enabled", "disable_pending": "disabled"}.get(status, status)
                if status_filter and direction != status_filter:
                    continue
                plugin = item.contribution
                keywords = f"{item.name} {plugin.author} {plugin.plugin_id}" if plugin else item.name
                if query and query not in keywords.casefold():
                    continue
                row = QtWidgets.QListWidgetItem(self.icon_for(item), f"{item.name}\n{item.source} · {STATUS[status]}")
                row.setData(QtCore.Qt.ItemDataRole.UserRole, item.key)
                self.rows.addItem(row)
                if item.key == key:
                    self.rows.setCurrentItem(row)
            if self.rows.currentRow() < 0 and self.rows.count():
                self.rows.setCurrentRow(0)
        self.show_selection()

    def show_selection(self, *_):
        item = self.selected()
        has_activation = bool(item and item.contribution)
        self.activation_label.setVisible(has_activation)
        self.toggle.setVisible(has_activation)
        self.detail_icon.setVisible(item is not None)
        self.remove_button.setVisible(bool(item and item.path))
        self.options_button.hide()
        self.run_button.hide()
        self.permissions_title.hide()
        self.permissions.hide()
        self.usage.clear()
        self.usage.hide()
        self.metadata.clear()
        self.state.clear()
        if item is None:
            self.name.setText("没有符合条件的插件")
            self.description.setText("请修改搜索词或状态筛选。")
            return
        self.name.setText(item.name)
        self.detail_icon.setPixmap(self.icon_for(item).pixmap(self.detail_icon.size(),
                                                             self.detail_icon.devicePixelRatioF()))
        status = self.status(item)
        pending = {"enable_pending": "本页作业结束后启用", "disable_pending": "本页作业结束后停用"}
        self.state.setText(f"{item.source} · {pending.get(status, STATUS[status])}")
        self.description.setText(item.reason)
        self.remove_button.setEnabled(not self.writing)
        self.remove_button.setToolTip("本页作业结束后可移除。" if self.writing else "")
        plugin = item.contribution
        if plugin is None:
            return
        self.options_button.setVisible(bool(plugin.options or plugin.settings_view))
        blocked = item.reason or ("请先启用插件。" if plugin.settings_view and not item.enabled else "")
        self.options_button.setEnabled(not blocked)
        self.options_button.setToolTip(blocked)
        self.run_button.setVisible(bool(plugin.hooks))
        self.run_button.setEnabled(item.enabled and not item.reason and not self.writing)
        if plugin.hooks:
            from .plugin_contract import HOOK_TITLES
            previous = self.run_button.menu()
            menu = QtWidgets.QMenu(self.run_button)
            for hook in plugin.hooks:
                action = menu.addAction(HOOK_TITLES[hook])
                action.triggered.connect(lambda checked=False, name=hook: self.hook_requested.emit(plugin, name))
            self.run_button.setMenu(menu)
            if previous:
                previous.deleteLater()
        with QtCore.QSignalBlocker(self.toggle):
            self.toggle.setChecked(item.enabled)
        self.toggle.setAccessibleName(f"启用插件 {item.name}")
        self.toggle.setAccessibleDescription(self.state.text())
        self.toggle.setEnabled(not item.reason)
        if plugin.description:
            self.description.setText(plugin.description + (f"\n{item.reason}" if item.reason else ""))
        compatible = f"{plugin.minimum} 起"
        if plugin.maximum:
            compatible += f"，低于 {plugin.maximum}"
        self.metadata.setText("\n".join([
            f"开发者  {plugin.author or '未提供'}",
            f"插件版本  {plugin.version or '未提供'}",
            f"适用版本  {compatible}",
            f"插件标识  {plugin.plugin_id}",
        ]))
        if plugin.commands and status != "unavailable":
            self.usage.setText("\n".join(self.command_hint(command, status) for command in plugin.commands))
            self.usage.show()
        self.permissions.setText("\n".join(text for permission, text in PERMISSION_TEXT.items()
                                           if permission in plugin.permissions))
        self.permissions_title.show()
        self.permissions.show()

    @staticmethod
    def command_hint(command, status):
        label = command["label"]
        placements = command["placements"]
        plotter = placements[0]["surface"].startswith("plotter.")
        if plotter:
            locations = [{"before": "「开始书写」左侧", "after": "「开始书写」右侧",
                          "within": "「更多」菜单"}[p["position"]] for p in placements]
            # The panel moves direct actions into More when the available width changes.
            locations.append("「更多」菜单")
            where = "写字机面板的" + "或".join(dict.fromkeys(locations))
        else:
            where = "绘图 → 文件"
        if status == "disabled":
            return f"启用后可在{where}使用「{label}」。"
        if status == "enable_pending":
            return f"本页作业结束后，可在{where}使用「{label}」。"
        if status == "disable_pending":
            return f"本页作业结束后将移除「{label}」入口。"
        return f"使用入口  {where} → {label}" + ("（页面就绪后）" if plotter else "")

    def feedback(self, text):
        self.notice.setText(text)
        self.notice.setVisible(bool(text))

    def apply_changes(self, key=None):
        if self.panel:
            self.panel.refresh_buttons()
        self.update_rows(key)
        self.plugins_changed.emit()

    def installed_plugin(self, plugin_id):
        return next((item for item in self.catalog.entries.values()
                     if item.contribution and item.contribution.plugin_id == plugin_id), None)

    def install_online(self, content):
        self.catalog.refresh()
        installed = self.import_content(content)
        if installed and self.isVisible():
            self.tabs.setCurrentIndex(0)
        return installed

    def present_import(self, key):
        self.search.clear()
        self.filter_box.setCurrentIndex(0)
        self.apply_changes(key)
        self.feedback("插件已加入库。查看详情后，可打开「启用插件」开关。")

    def import_plugin(self):
        filename, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "导入插件", "", "InkStruct 插件 (*.inkplugin)")
        if not filename:
            return
        try:
            self.catalog.refresh()
            self.import_content(self.catalog.package_bytes(Path(filename)))
        except PLUGIN_ERRORS as error:
            self.feedback(str(error))

    def import_content(self, content):
        from .plugin_catalog import read_archive
        plugin = read_archive(content)
        previous = self.installed_plugin(plugin.plugin_id)
        if previous is None:
            self.present_import(self.catalog.install_content(content))
            return True
        if not self.confirm_update(previous, plugin):
            return False
        self.catalog.switch_package(previous.key, content)
        self.apply_changes(previous.key)
        self.feedback(f"已更新「{plugin.name}」至 {plugin.version}。")
        return True

    def confirm_update(self, previous, replacement):
        if self.writing:
            raise ValueError("本页作业结束后可以更换插件版本。")
        additions = replacement.permissions - previous.contribution.permissions
        message = f"{previous.name}\n{previous.contribution.version} → {replacement.version}"
        if additions:
            message += "\n\n这次更换后插件将停用。新增权限\n" + "\n".join(
                PERMISSION_TEXT[key] for key in sorted(additions))
        return QtWidgets.QMessageBox.question(
            self, "更新插件", message,
            QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.Cancel,
            QtWidgets.QMessageBox.StandardButton.Cancel) == QtWidgets.QMessageBox.StandardButton.Yes

    def configure_selected(self):
        item = self.selected()
        if not item or not item.contribution or item.reason:
            return
        plugin = item.contribution
        if plugin.settings_view:
            if self.panel and item.enabled and self.panel.open_pressure_dialog(self, plugin):
                self.feedback(f"已保存「{item.name}」的设置。")
            return
        if not plugin.options:
            return
        from .plugin_settings_dialog import PluginSettingsDialog
        try:
            current = self.catalog.options_for(plugin)
        except PLUGIN_ERRORS as error:
            self.feedback(str(error))
            return
        dialog = PluginSettingsDialog(self, item.name, plugin.options, current,
                                      lambda values: self.catalog.save_options(plugin, values))
        if dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            self.feedback(f"已保存「{item.name}」的设置。")
        dialog.deleteLater()

    def toggle_selected(self, enabled):
        item = self.selected()
        if item is None or item.reason or item.enabled == enabled:
            return
        try:
            self.catalog.set_enabled(item.key, enabled)
        except PLUGIN_ERRORS as error:
            self.show_selection()
            self.feedback(str(error))
            return
        self.apply_changes(item.key)
        new = self.catalog.entries[item.key]
        mode = self.status(new)
        delayed = mode in {"enable_pending", "disable_pending"}
        self.feedback(f"「{item.name}」{STATUS[mode]}。" if not delayed
                      else f"已保存「{item.name}」的启停设置。")

    def remove_selected(self):
        item = self.selected()
        if item is None or item.path is None or self.writing:
            return
        answer = QtWidgets.QMessageBox.question(
            self, "移除插件", f"将从当前工作区移除「{item.name}」。是否继续？",
            QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.Cancel,
            QtWidgets.QMessageBox.StandardButton.Cancel)
        if answer != QtWidgets.QMessageBox.StandardButton.Yes or self.writing:
            return
        try:
            self.catalog.remove(item.key)
        except PLUGIN_ERRORS as error:
            self.feedback(str(error))
            return
        self.apply_changes()
        self.feedback(f"已移除「{item.name}」。")
