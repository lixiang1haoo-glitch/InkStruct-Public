"""Device management and commissioning for the shared plotter connection."""

from dataclasses import replace
from datetime import datetime

from PySide6 import QtCore, QtWidgets

from ..plotter.grbl import PenDrive, Z_TOLERANCE_MM
from ..plotter.profiles import DeviceProfile
from ..settings_pages import label, scroll_page
from ..studio_style import apply_studio_style
from .machine_diagnostics import DiagnosticDialog
from .position_nudge import ZFeedSpinBox


def _set_role(widget, role, *, key="studioRole"):
    if widget.property(key) != role:
        widget.setProperty(key, role)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


def _section(layout, title):
    card = QtWidgets.QFrame()
    card.setAccessibleName(title)
    card.setProperty("studioRole", "card")
    layout.addWidget(card)
    column = QtWidgets.QVBoxLayout(card)
    column.setContentsMargins(16, 12, 16, 12)
    column.setSpacing(8)
    heading = label(title)
    heading.setProperty("inkRole", "sectionTitle")
    column.addWidget(heading)
    return column


class LogExport(QtCore.QObject):
    finished = QtCore.Signal(str)

    def save(self, path, text):
        output = QtCore.QSaveFile(path)
        raw = text.encode("utf-8-sig")
        if (output.open(QtCore.QIODevice.OpenModeFlag.WriteOnly)
                and output.write(raw) == len(raw) and output.commit()):
            self.finished.emit(f"通信日志已保存到 {path}")
        else:
            self.finished.emit(f"通信日志未保存：{output.errorString()}")


class AddDeviceDialog(QtWidgets.QDialog):
    def __init__(self, panel, parent):
        super().__init__(parent)
        self.panel = panel
        self.setWindowTitle("添加写字机")
        form = QtWidgets.QFormLayout(self)
        self.ports = QtWidgets.QTreeWidget()
        self.ports.setHeaderHidden(True)
        self.ports.setAccessibleName("按识别结果选择串口")
        form.addRow(self.ports)
        refresh = QtWidgets.QPushButton("刷新")
        refresh.clicked.connect(self.refresh_ports)
        form.addRow(refresh)
        self.name = QtWidgets.QLineEdit()
        self.name.setMaxLength(40)
        form.addRow("设备名称", self.name)
        self.hint = label("")
        self.hint.setProperty("inkRole", "hint")
        form.addRow(self.hint)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok |
                                                QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).setProperty("inkRole", "primary")
        form.addRow(self.buttons)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.ports.currentItemChanged.connect(self.selection_changed)
        self.name.textChanged.connect(self.update_button)
        self.refresh_ports()

    def refresh_ports(self):
        from ..plotter.qt_connection import port_category
        role = QtCore.Qt.ItemDataRole.UserRole
        selected = self.ports.currentItem()
        previous = selected.data(0, role) if selected else None
        self.panel.refresh_ports()
        with QtCore.QSignalBlocker(self.ports):
            self.ports.clear()
            groups = {}
            for key in ("已识别的写字机", "待识别设备", "蓝牙串口", "其他串口"):
                group = QtWidgets.QTreeWidgetItem(self.ports, [key])
                group.setFlags(QtCore.Qt.ItemFlag.ItemIsEnabled)
                groups[key] = group
            restored = None
            for port in self.panel.port_records:
                category = port_category(port)
                description = port.description().strip()
                text = " · ".join(filter(None, (port.portName(), description)))
                if category == "已识别的写字机":
                    text = "炽写 N1 · " + text
                item = QtWidgets.QTreeWidgetItem(groups[category], [text])
                key = (port.portName(), port.serialNumber(), category)
                item.setData(0, role, key)
                if category == "其他串口":
                    item.setFlags(QtCore.Qt.ItemFlag.NoItemFlags)
                elif key == previous:
                    restored = item
            self.ports.expandAll()
            known = groups["已识别的写字机"]
            if restored is None and previous is None and known.childCount() == 1:
                restored = known.child(0)
            self.ports.setCurrentItem(restored)
        self.selection_changed()

    def selection_changed(self, *_):
        item = self.ports.currentItem()
        self.selection = item.data(0, QtCore.Qt.ItemDataRole.UserRole) if item else None
        name = ""
        if self.selection and self.selection[2] != "其他串口":
            known = self.selection[2] == "已识别的写字机"
            name = "炽写 N1" if known else "写字机 " + self.selection[0]
            if self.selection[2] == "蓝牙串口":
                self.hint.setText("请选择 Windows 中该写字机对应的出站蓝牙 COM 口。连接时将核对协议。")
            else:
                self.hint.setText("连接时核对设备。" if known else "请确认此串口连接的是写字机，连接时将核对协议。")
        else:
            self.hint.setText("请选择写字机或待识别设备。" if self.panel.port_records else "未发现串口。连接设备后点击「刷新」。")
        self.name.setPlaceholderText(name)
        self.update_button()

    def update_button(self):
        button = self.buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok)
        button.setEnabled(bool(self.selection and self.selection[2] != "其他串口"))
        button.setText("添加待识别设备" if self.selection and self.selection[2] in {"待识别设备", "蓝牙串口"} else "添加")

    def profile(self):
        port, serial, category = self.selection
        profile = DeviceProfile.create(self.name.text().strip() or self.name.placeholderText(), port, serial)
        return replace(profile, pen_drive=PenDrive(positive=category in {"待识别设备", "蓝牙串口"}))


class DeviceDialog(QtWidgets.QDialog):
    def __init__(self, panel, parent=None):
        super().__init__(parent or panel)
        from .machine_panel import PLOTTER_MOVEMENT_HINT, pair_widget

        self.panel = panel
        self.step_device = None
        self.saved_step = 1
        self.diagnostics = None
        self.setWindowTitle("写字机设备管理")
        screen = self.screen().availableGeometry()
        self.resize(min(824, screen.width() - 40), min(738, screen.height() - 80))
        col = QtWidgets.QVBoxLayout(self)
        layout = QtWidgets.QHBoxLayout()
        col.addLayout(layout, 1)
        col.setContentsMargins(16, 16, 16, 12)
        col.setSpacing(12)
        layout.setSpacing(16)
        sidebar = QtWidgets.QFrame()
        sidebar.setProperty("studioRole", "card")
        sidebar.setFixedWidth(184)
        layout.addWidget(sidebar)
        rail = QtWidgets.QVBoxLayout(sidebar)
        rail.setContentsMargins(12, 14, 12, 14)
        rail.setSpacing(8)
        heading = label("我的写字机")
        heading.setProperty("inkRole", "panelTitle")
        rail.addWidget(heading)
        self.devices = QtWidgets.QListWidget()
        self.devices.setAccessibleName("已添加的写字机")
        self.devices.setSpacing(2)
        self.devices.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.devices.setTextElideMode(QtCore.Qt.TextElideMode.ElideRight)
        rail.addWidget(self.devices, 1)
        self.link = panel.button("连接", self.toggle_connection)
        rail.addWidget(self.link)
        self.add_button = panel.button("添加写字机…", self.add)
        rail.addWidget(self.add_button)
        self.rename_button = panel.button("重命名…", self.rename_device)
        self.remove_button = panel.button("移除…", self.remove_device)
        self.rename_button.setProperty("inkRole", "compact")
        self.remove_button.setProperty("inkRole", "compact")
        rail.addWidget(pair_widget((self.rename_button, self.remove_button)))
        rail.addSpacing(8)
        diagnostics = label("诊断")
        diagnostics.setProperty("inkRole", "sectionTitle")
        rail.addWidget(diagnostics)
        debug = panel.button("通信与高级调试…", self.open_diagnostics)
        self.export_log = panel.button("导出通信日志…", self.choose_log)
        for button in (debug, self.export_log):
            button.setProperty("inkRole", "link")
            rail.addWidget(button, alignment=QtCore.Qt.AlignLeft)

        body = QtWidgets.QWidget()
        form = QtWidgets.QVBoxLayout(body)
        self.scroll = scroll_page(body)
        layout.addWidget(self.scroll, 1)
        form.setContentsMargins(0, 0, 6, 0)
        welcome = _section(form, "添加第一台写字机")
        self.empty_guide = welcome.parentWidget()
        welcome.addWidget(label("接好写字机并通电，点左侧「添加写字机」，选择对应的串口。"))
        welcome.addWidget(label("添加后点「连接」，再按向导完成初始化。"))
        self.editor = QtWidgets.QWidget()
        options = QtWidgets.QVBoxLayout(self.editor)
        options.setContentsMargins(0, 0, 0, 0)
        options.setSpacing(12)
        form.addWidget(self.editor)

        calibrate = _section(options, "设备校准")
        self.check_directions = panel.button("核对设备方向…", lambda: panel.open_initialization(self, section="directions"))
        self.adjust_height = panel.button("调整抬笔和落笔…", lambda: panel.open_initialization(self, section="heights"))
        self.datum_register = panel.button("开始初始化…", lambda: panel.open_initialization(self))
        calibrate.addWidget(pair_widget((self.check_directions, self.adjust_height, self.datum_register)))

        locate = _section(options, "停靠点与位置")
        self.datum_status = label("")
        locate.addWidget(self.datum_status)
        self.position = label("")
        locate.addWidget(self.position)
        self.raise_button = panel.button("抬笔", panel.raise_pen)
        locate.addWidget(self.raise_button)
        self.boot_rest = panel.button("开机自检和移动已结束", lambda: panel.submit("startup-rest"))
        locate.addWidget(self.boot_rest)
        self.physical_dock = panel.button("确认当前位置就是原停靠点", panel.confirm_physical_dock)
        self.sheet_restore = panel.button("使用纸面原点恢复…", lambda: panel.recovery_options(sheet=True))
        self.recovery_row = pair_widget((self.physical_dock, self.sheet_restore))
        locate.addWidget(self.recovery_row)
        self.datum_park = panel.button("回停靠点", panel.park_at_datum)
        self.position.setProperty("inkRole", "hint")
        self.physical_dock.setProperty("inkRole", "primary")
        self.datum_park.setProperty("inkRole", "primary")
        locate.addWidget(self.datum_park)
        self.movement_hint = label(PLOTTER_MOVEMENT_HINT)
        self.movement_hint.setProperty("inkRole", "hint")
        locate.addWidget(self.movement_hint)
        self.z_feed = ZFeedSpinBox()
        self.z_feed.setKeyboardTracking(False)
        self.z_feed.valueChanged.connect(lambda _: panel.change_feed(self.z_feed.speed(), z=True))
        self.nudge = panel.motion_controls(self.move, z_feed=self.z_feed)
        self.nudge.step.currentIndexChanged.connect(self.save_jog_step)
        locate.addWidget(self.nudge)

        position_settings = _section(options, "位置设置")
        self.position_settings = position_settings.parentWidget()
        reset_hint = label("清除定位会同时取消临时对位，笔架不会移动。")
        reset_hint.setProperty("inkRole", "hint")
        position_settings.addWidget(reset_hint)
        self.set_new_dock = panel.button("设为新停靠点…", panel.reset_dock_here)
        self.datum_reset = panel.button("清除定位并重新核对", panel.invalidate_datum)
        self.datum_reset.setAccessibleDescription(reset_hint.text())
        position_settings.addWidget(pair_widget((self.set_new_dock, self.datum_reset)))

        hold_layout = _section(options, "电机空闲保持")
        self.stepper_hold = QtWidgets.QCheckBox("持续保持所有轴")
        self.stepper_hold.clicked.connect(self.change_stepper_hold)
        hold_layout.addWidget(self.stepper_hold)
        self.stepper_status = label("")
        hold_layout.addWidget(self.stepper_status)
        stepper_hint = label("持续保持会使所有轴通电，电机和驱动可能发热。"
                             "释放后，弹簧可能带动笔尖回弹，请核对实际位置。")
        stepper_hint.setProperty("inkRole", "hint")
        hold_layout.addWidget(stepper_hint)
        self.restore_stepper = panel.button("恢复校准前的电机设置…", self.restore_stepper_hold)
        hold_layout.addWidget(self.restore_stepper)

        form.addStretch()
        self.error = label("")
        close = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
        close_button = close.button(QtWidgets.QDialogButtonBox.StandardButton.Close)
        close_button.setAutoDefault(False)
        close_button.setDefault(False)
        close.rejected.connect(self.reject)
        self.stop = panel.button("停止", panel.stop)
        self.stop.setProperty("inkRole", "danger")
        close.addButton(self.stop, QtWidgets.QDialogButtonBox.ButtonRole.ActionRole)
        close_button.setText("关闭")
        footer = QtWidgets.QHBoxLayout()
        footer.addWidget(self.error, 1)
        footer.addWidget(close)
        col.addLayout(footer)
        apply_studio_style(self)
        self.devices.currentItemChanged.connect(self.select)
        panel.machine_state.connect(self.refresh)
        panel.profiles_changed.connect(self.reload_devices)
        panel.shutting_down.connect(self.close)
        self.reload()

    def reload(self):
        self.reload_devices()
        self.load()

    def reload_devices(self):
        with QtCore.QSignalBlocker(self.devices):
            self.devices.clear()
            for device in self.panel.profiles:
                item = QtWidgets.QListWidgetItem(f"{device.name}\n{device.port}", self.devices)
                item.setToolTip(item.text())
                item.setData(QtCore.Qt.ItemDataRole.UserRole, device.id)
                if device == self.panel.profile:
                    self.devices.setCurrentItem(item)

    def load(self):
        self.range_context = None
        self.refresh()

    def select(self, item, _previous):
        if item and self.panel.select_profile(item.data(QtCore.Qt.ItemDataRole.UserRole)):
            self.load()
        else:
            self.reload()

    def add(self):
        dialog = self.findChild(AddDeviceDialog)
        if dialog is None:
            dialog = AddDeviceDialog(self.panel, self)
            dialog.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
            dialog.accepted.connect(lambda: self.register(dialog.profile()))
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def register(self, profile):
        try:
            self.panel.register_device(profile)
        except (OSError, ValueError) as error:
            self.error.setText(str(error))
            return
        self.refresh()
        self.error.setText(f"已添加「{profile.name}」。")

    def rename_device(self):
        old = self.panel.profile
        if old is None:
            return
        name, ok = QtWidgets.QInputDialog.getText(self, "重命名写字机", "设备名称", text=old.name)
        if ok and name.strip() != old.name:
            try:
                self.panel.rename_device(old.id, name.strip())
                self.reload()
            except (OSError, ValueError) as error:
                self.error.setText(str(error))

    def remove_device(self):
        old = self.panel.profile
        if old is None or not self.panel.confirm("移除写字机", f"移除「{old.name}」({old.port}) 的本机档案？该设备的校正和纸面原点也会移除。"):
            return
        try:
            self.panel.remove_device(old.id)
            self.reload()
        except (OSError, ValueError) as error:
            self.error.setText(str(error))

    def position_status(self, datum, located, physical):
        panel = self.panel
        if panel.device is None:
            return "已保存停靠点，连接后核对位置。" if datum else "设备尚未初始化。"
        if panel.needs_control_probe or panel.pen_height_uncertain:
            pen = "笔高未确认"
        elif panel.pen_raised:
            pen = "已抬笔"
        elif abs(panel.device.position[2] - panel.control_profile.writing_height) <= Z_TOLERANCE_MM:
            pen = "已落笔"
        else:
            pen = "笔高未确认"
        if panel.startup_pending:
            action = "等开机自检和移动结束，亲眼确认设备停稳后再继续。"
        elif panel.needs_control_probe:
            action = "请在初始化向导中识别坐标单位。"
        elif physical and panel.busy:
            action = "正在操作，请等设备停稳后核对位置。"
        elif physical and panel.pen_raised:
            action = "核对笔尖是否在原停靠点，必要时点动到位后确认。也可使用实测纸面原点恢复。"
        elif physical:
            action = "暂时无法确认停靠点。请先点击「抬笔」，核对笔尖已离纸。"
        elif located:
            action = "停靠点已定位。"
        else:
            action = "正在校准。" if datum else "设备尚未初始化。"
        return f"{pen} · {action}"

    def refresh(self, *_):
        connected = self.panel.device is not None
        retained = bool(getattr(self.panel.worker, "retained_port", None))
        idle = self.panel.busy is None
        profile = self.panel.profile
        feed = (profile.writing_z_feed if profile else None) or self.z_feed.minimum()
        if self.z_feed.value() != feed:
            with QtCore.QSignalBlocker(self.z_feed):
                self.z_feed.setValue(feed)
        trial = self.panel.dock_trial
        datum = profile.datum if profile and profile.datum and profile.datum.boot_mode else None
        located = self.panel.datum_located
        waiting = datum is not None and not located and not trial
        area = self.panel.confirmed_area
        ready = connected and idle and bool(profile)
        readable = ready and self.panel.pen_raised
        self.raise_button.setVisible(connected and not self.panel.pen_raised)
        pending = connected and self.panel.startup_pending
        physical = connected and waiting and not pending
        self.movement_hint.setVisible(profile is not None)
        self.boot_rest.setVisible(pending)
        self.boot_rest.setEnabled(idle)
        self.physical_dock.setText("开机动作已结束，笔尖已在原停靠点" if pending else "确认当前位置就是原停靠点")
        self.recovery_row.setVisible(physical or bool(pending and datum))
        self.physical_dock.setEnabled(readable and not self.panel.needs_control_probe)
        self.sheet_restore.setVisible(physical)
        self.sheet_restore.setEnabled(ready and not self.panel.needs_control_probe)
        self.datum_status.setText(self.position_status(datum, located, physical))
        self.datum_register.setText("重新初始化…" if datum else "开始初始化…")
        self.datum_register.setEnabled(ready and not trial and self.panel.pending_stepper_restore is None)
        self.position_settings.setVisible(located)
        self.set_new_dock.setEnabled(self.panel.can_reset_dock)
        for button in (self.check_directions, self.adjust_height):
            button.setVisible(datum is not None)
            button.setEnabled(ready and not trial and not self.panel.needs_control_probe
                              and self.panel.pending_stepper_restore is None)
        self.datum_park.setVisible(located)
        self.datum_park.setEnabled(readable and located and (area is None or
                                   (area.contains(self.panel.frame) and area.contains(self.panel.device.position[:2]))))
        self.devices.setEnabled(idle and not connected and not retained and not trial)
        self.add_button.setEnabled(not self.panel.closing)
        self.rename_button.setEnabled(bool(profile and idle and not trial))
        self.remove_button.setEnabled(bool(profile and self.devices.isEnabled()))
        self.editor.setEnabled(idle and bool(profile) and not retained)
        self.link.setEnabled(idle and bool(profile))
        self.link.setText(self.panel.link_button.text())
        self.empty_guide.setVisible(not profile)
        self.editor.setVisible(bool(profile))
        _set_role(self.datum_status, "warning" if pending or physical else "success" if located else "subtitle")
        _set_role(self.datum_register, "link" if datum else "primary" if ready and not pending else "", key="inkRole")
        for button, primary in ((self.add_button, not profile),
                                (self.link, profile and not connected and not retained)):
            _set_role(button, "primary" if primary else "", key="inkRole")
        self.position.setText(self.coordinate_text())
        self.error.setText(self.panel.report.text())
        delay = self.panel.stepper_idle_delay
        original = self.panel.pending_stepper_restore
        with QtCore.QSignalBlocker(self.stepper_hold):
            self.stepper_hold.setChecked(delay == 255)
        self.stepper_hold.setEnabled(self.panel.can_configure_stepper and original is None)
        self.restore_stepper.setVisible(original is not None)
        self.restore_stepper.setEnabled(self.panel.can_configure_stepper)
        text = ("连接后读取设备设置。" if not connected else "设备保持状态未知。" if delay is None else
                "设备当前持续保持（$1=255）。" if delay == 255 else f"设备停稳 {delay} ms 后释放（$1={delay}）。")
        if original is not None:
            text += f" 校准前的 $1={original} 仍待恢复。"
        self.stepper_status.setText(text)
        self.stop.setVisible(self.panel.is_moving)
        self.stop.setEnabled(self.panel.stop_button.isEnabled())
        self.raise_button.setEnabled(not pending)
        self.panel.refresh_motion_controls(self.nudge, ready and not pending)
        self.z_feed.setEnabled(idle and bool(profile) and not retained and not trial)
        device = profile.id if profile else None
        if device != self.step_device:
            self.step_device = device
            try:
                self.show_jog_step(self.panel.store.device_jog_step(device) if device else 1)
            except (OSError, ValueError) as error:
                self.show_jog_step(1)
                self.error.setText(f"点动步长未能读取。{error}")

    def change_stepper_hold(self, enabled):
        panel = self.panel
        current = panel.stepper_idle_delay
        self.refresh()
        if not panel.can_configure_stepper or panel.pending_stepper_restore is not None:
            return
        if enabled:
            target = 255
            question = "所有轴将持续通电，电机和驱动可能发热。请确认设备适用，并确认笔尖已离纸。"
        else:
            target = panel.stepper_record.get("release")
            if target is None:
                target, ok = QtWidgets.QInputDialog.getInt(
                    self, "停稳后释放电机", "按设备建议填写释放延时（ms）", 25, 0, 254
                )
                if not ok:
                    return
            question = f"恢复停稳 {target} ms 后释放电机？请确认笔尖已离纸，并在恢复后观察实际位置。"
        if current != target and panel.confirm("更改电机空闲保持", question):
            panel.set_stepper_idle_delay(target)

    def restore_stepper_hold(self):
        original = self.panel.pending_stepper_restore
        if original is not None and self.panel.can_configure_stepper and self.panel.confirm(
            "恢复校准前的电机设置",
            f"请确认笔尖已离纸。恢复 $1={original} 后，请观察笔尖是否回弹。"
        ):
            self.panel.set_stepper_idle_delay(original, restore=True)

    def coordinate_text(self):
        panel = self.panel
        status = panel.device
        if getattr(panel.worker, "retained_port", None):
            return "串口已保留 · 待核对设备状态"
        if status is None or status.position is None:
            return "设备尚未连接" if status is None else "等待设备坐标"
        x, y, z = status.native_position or status.position
        if panel.needs_control_probe:
            unit = "单位待核对"
        else:
            unit = "英寸" if status.native_position is not None else "mm"
        lines = [f"设备上报坐标（{unit}）  X {x:.3f}    Y {y:.3f}    Z {z:.3f}"]
        if panel.datum_located and not panel.needs_control_probe:
            vx, vy = panel.profile.datum.to_body(status.position[:2], panel.frame)
            lines.append(f"虚拟坐标（停靠点为零，mm）  X {vx:.3f}    Y {vy:.3f}")
        return "\n".join(lines)

    def choose_log(self):
        chooser = QtWidgets.QFileDialog(self, "导出写字机通信日志")
        chooser.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
        chooser.setAcceptMode(QtWidgets.QFileDialog.AcceptMode.AcceptSave)
        chooser.setNameFilter("通信日志 (*.txt)")
        chooser.setDefaultSuffix("txt")
        chooser.selectFile(datetime.now().strftime("InkStruct-写字机-%Y%m%d-%H%M%S.txt"))
        chooser.fileSelected.connect(self.save_log)
        self.error.setText("日志包含串口收发和运动坐标，可在分享前查看。")
        chooser.show()

    def open_diagnostics(self):
        if self.diagnostics is None:
            self.diagnostics = DiagnosticDialog(self)
            self.diagnostics.finished.connect(self.diagnostics_closed)
        self.diagnostics.show()
        self.diagnostics.raise_()
        self.diagnostics.activateWindow()

    def diagnostics_closed(self):
        self.diagnostics = None

    def save_log(self, path):
        panel = self.panel
        log = panel.communication
        log.record("导出时界面", f"操作={panel.busy} · 笔控按钮={panel.pen_button.text()} · "
                   f"可用={panel.pen_button.isEnabled()} · {panel.position_label.text()} · {panel.report.text()}")
        text = log.render()
        writer = LogExport()
        writer.finished.connect(self.error.setText)
        QtCore.QThreadPool.globalInstance().start(lambda: writer.save(path, text))

    def toggle_connection(self):
        self.panel.toggle_connection()

    def show_jog_step(self, step):
        combo = self.nudge.step
        index = combo.findData(step)
        with QtCore.QSignalBlocker(combo):
            combo.setCurrentIndex(index if index >= 0 else combo.findData(1))
        self.saved_step = combo.currentData()

    def save_jog_step(self):
        step = self.nudge.step.currentData()
        if self.step_device is None or step is None or step == self.saved_step:
            return
        try:
            self.panel.store.save_device_jog_step(self.step_device, step)
        except (OSError, ValueError) as error:
            self.show_jog_step(self.saved_step)
            self.error.setText(f"点动步长未能保存。{error}")
            return
        self.saved_step = step
        self.error.setText(self.panel.report.text())

    def move(self, x, y):
        profile = self.panel.profile
        self.panel.submit("device-jog", profile.axes.map(x, y), self.panel.confirmed_area, self.panel.motion_feed)

    def reject(self):
        if self.diagnostics is not None and self.diagnostics.active:
            self.diagnostics.reject()
        super().reject()
