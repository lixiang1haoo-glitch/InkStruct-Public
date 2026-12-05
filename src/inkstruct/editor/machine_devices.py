"""Device management and commissioning for the shared plotter connection."""

from dataclasses import replace
from datetime import datetime

from PySide6 import QtCore, QtWidgets

from ..plotter.grbl import PenDrive
from ..plotter.profiles import DeviceProfile
from ..settings_pages import label, scroll_page
from .machine_diagnostics import DiagnosticDialog
from .position_nudge import ZFeedSpinBox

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
        form.addRow(self.hint)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok |
                                                QtWidgets.QDialogButtonBox.StandardButton.Cancel)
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
        self.resize(700, 510)
        col = QtWidgets.QVBoxLayout(self)
        layout = QtWidgets.QHBoxLayout()
        col.addLayout(layout, 1)
        rail = QtWidgets.QVBoxLayout()
        layout.addLayout(rail)
        rail.addWidget(label("写字机设备"))
        self.devices = QtWidgets.QListWidget()
        self.devices.setMinimumWidth(170)
        self.devices.setMaximumWidth(230)
        rail.addWidget(self.devices, 1)
        self.add_button = panel.button("添加写字机…", self.add)
        rail.addWidget(self.add_button)
        self.rename_button = panel.button("重命名…", self.rename_device)
        self.remove_button = panel.button("移除…", self.remove_device)
        rail.addWidget(pair_widget((self.rename_button, self.remove_button)))
        self.link = panel.button("连接", self.toggle_connection)
        rail.addWidget(self.link)
        rail.addWidget(panel.button("通信与高级调试…", self.open_diagnostics))
        self.export_log = panel.button("导出通信日志…", self.choose_log)
        rail.addWidget(self.export_log)

        body = QtWidgets.QWidget()
        form = QtWidgets.QVBoxLayout(body)
        layout.addWidget(scroll_page(body), 1)
        self.editor = QtWidgets.QWidget()
        options = QtWidgets.QVBoxLayout(self.editor)
        options.setContentsMargins(0, 0, 0, 0)
        form.addWidget(self.editor)

        locating = QtWidgets.QGroupBox("停靠点")
        locate = QtWidgets.QVBoxLayout(locating)
        self.datum_status = label("")
        locate.addWidget(self.datum_status)
        self.position = label("")
        locate.addWidget(self.position)
        self.movement_hint = label(PLOTTER_MOVEMENT_HINT)
        locate.addWidget(self.movement_hint)
        motion = QtWidgets.QWidget()
        motion_layout = QtWidgets.QVBoxLayout(motion)
        motion_layout.setContentsMargins(0, 0, 0, 0)
        locate.addWidget(motion, alignment=QtCore.Qt.AlignmentFlag.AlignLeft)
        self.z_feed = ZFeedSpinBox()
        self.z_feed.setKeyboardTracking(False)
        self.z_feed.valueChanged.connect(lambda _: panel.change_feed(self.z_feed.speed(), z=True))
        self.nudge = panel.motion_controls(self.move, z_feed=self.z_feed)
        self.nudge.step.currentIndexChanged.connect(self.save_jog_step)
        motion_layout.addWidget(self.nudge)
        self.raise_button = panel.button("抬笔", panel.raise_pen)
        motion_layout.addWidget(self.raise_button)
        self.datum_register = panel.button("开始初始化…", lambda: panel.open_initialization(self))
        self.set_new_dock = panel.button("设为新停靠点…", panel.reset_dock_here)
        motion_layout.addWidget(pair_widget((self.datum_register, self.set_new_dock)))
        self.check_directions = panel.button("核对设备方向…", lambda: panel.open_initialization(self, section="directions"))
        self.adjust_height = panel.button("调整抬笔和落笔…", lambda: panel.open_initialization(self, section="heights"))
        locate.addWidget(pair_widget((self.check_directions, self.adjust_height)))
        self.boot_rest = panel.button("开机自检和移动已结束", lambda: panel.submit("startup-rest"))
        locate.addWidget(self.boot_rest)
        self.physical_dock = panel.button("笔尖已在原物理停靠点，确认位置", panel.confirm_physical_dock)
        self.sheet_restore = panel.button("用已实测的纸面标记恢复…", lambda: panel.recovery_options(sheet=True))
        locate.addWidget(pair_widget((self.physical_dock, self.sheet_restore)))
        self.datum_park = panel.button("回停靠点", panel.park_at_datum)
        self.datum_reset = panel.button("重新恢复位置", panel.invalidate_datum)
        locate.addWidget(pair_widget((self.datum_park, self.datum_reset)))
        options.addWidget(locating)

        hold = QtWidgets.QGroupBox("电机空闲保持")
        hold_layout = QtWidgets.QVBoxLayout(hold)
        self.stepper_hold = QtWidgets.QCheckBox("持续保持所有轴")
        self.stepper_hold.clicked.connect(self.change_stepper_hold)
        hold_layout.addWidget(self.stepper_hold)
        self.stepper_status = label("")
        hold_layout.addWidget(self.stepper_status)
        hold_layout.addWidget(label("持续保持会使所有轴通电，电机和驱动可能发热。"
                                    "释放后，弹簧可能带动笔尖回弹，请核对实际位置。"))
        self.restore_stepper = panel.button("恢复校准前的电机设置…", self.restore_stepper_hold)
        hold_layout.addWidget(self.restore_stepper)
        options.addWidget(hold)

        form.addStretch()
        self.error = label("")
        col.addWidget(self.error)
        close = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
        close_button = close.button(QtWidgets.QDialogButtonBox.StandardButton.Close)
        close_button.setAutoDefault(False)
        close_button.setDefault(False)
        close.rejected.connect(self.reject)
        self.stop = panel.button("停止", panel.stop)
        self.stop.setProperty("inkRole", "danger")
        close.addButton(self.stop, QtWidgets.QDialogButtonBox.ButtonRole.ActionRole)
        col.addWidget(close)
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
        self.raise_button.setVisible(ready and not self.panel.pen_raised)
        status_text = "停靠点已定位。" if located else "请恢复停靠点。" if datum else "设备尚未初始化。"
        if self.panel.needs_control_probe:
            status_text = "请在初始化向导中识别坐标单位。"
        if connected and self.panel.pen_height_uncertain:
            status_text += " · 笔高未确认"
        elif connected and not self.panel.needs_control_probe:
            status_text += " · 已抬笔" if self.panel.pen_raised else " · 已落笔"
        pending = connected and self.panel.startup_pending
        physical = connected and waiting and not pending
        self.movement_hint.setVisible(profile is not None)
        if pending:
            status_text = "等设备完成开机自检和所有移动，亲眼确认停稳后再继续。"
        elif physical:
            status_text = "请抬笔，点动到原停靠点后确认。也可用已实测的纸面标记恢复。"
        self.boot_rest.setVisible(pending)
        self.boot_rest.setEnabled(idle)
        self.physical_dock.setText("开机动作已结束，笔尖已在原物理停靠点" if pending else "笔尖已在原物理停靠点，确认位置")
        self.physical_dock.setVisible(physical or bool(pending and datum))
        self.physical_dock.setEnabled(readable and not self.panel.needs_control_probe)
        self.sheet_restore.setVisible(physical)
        self.sheet_restore.setEnabled(ready and not self.panel.needs_control_probe)
        self.datum_status.setText(status_text)
        self.datum_register.setText("重新初始化…" if datum else "开始初始化…")
        self.datum_register.setEnabled(ready and not trial and self.panel.pending_stepper_restore is None)
        self.set_new_dock.setVisible(located)
        self.set_new_dock.setEnabled(self.panel.can_reset_dock)
        for button in (self.check_directions, self.adjust_height):
            button.setVisible(datum is not None)
            button.setEnabled(ready and not trial and not self.panel.needs_control_probe
                              and self.panel.pending_stepper_restore is None)
        self.datum_park.setVisible(located)
        self.datum_park.setEnabled(readable and located and (area is None or
                                   (area.contains(self.panel.frame) and area.contains(self.panel.device.position[:2]))))
        self.datum_reset.setVisible(located)
        self.devices.setEnabled(idle and not connected and not retained and not trial)
        self.add_button.setEnabled(not self.panel.closing)
        self.rename_button.setEnabled(bool(profile and idle and not trial))
        self.remove_button.setEnabled(bool(profile and self.devices.isEnabled()))
        self.editor.setEnabled(idle and bool(profile) and not retained)
        self.link.setEnabled(idle and bool(profile))
        self.link.setText(self.panel.link_button.text())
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
