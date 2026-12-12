"""Guided commissioning of one connected plotter."""
from dataclasses import replace
import sys

from PySide6 import QtCore, QtGui, QtWidgets

from ..plotter.grbl import PenDrive, Z_TOLERANCE_MM, manual_z_feed
from .dock_diagram import DockPositionDiagram
from .position_nudge import PositionNudge, ZFeedSpinBox

from ..settings_pages import label, scroll_page
from ..studio_style import apply_studio_style
from .machine_panel import field, pair_widget


def guidance_animation_enabled():
    if sys.platform != "win32":
        return True
    from ctypes import byref, windll
    from ctypes.wintypes import BOOL

    enabled = BOOL(True)
    windll.user32.SystemParametersInfoW(0x1042, 0, byref(enabled), 0)  # SPI_GETCLIENTAREAANIMATION
    return bool(enabled.value)


class GuidancePulse(QtWidgets.QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.target = None
        self.brightness = 1.
        self.animate = guidance_animation_enabled()
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self.fade = QtCore.QVariantAnimation(self, duration=1700, loopCount=-1)
        self.fade.setStartValue(0.)
        self.fade.setKeyValueAt(.5, 1.)
        self.fade.setEndValue(0.)
        self.fade.setEasingCurve(QtCore.QEasingCurve.Type.InOutSine)
        self.fade.valueChanged.connect(self.repaint_border)
        self.hide()

    def point_at(self, button):
        if button is self.target:
            return
        self.fade.stop()
        self.hide()
        if self.target is not None:
            self.target.removeEventFilter(self)
        self.target = button
        if button is not None:
            self.setParent(button)
            button.installEventFilter(self)
            self.repaint_border(1.)
            self.show()
            self.raise_()
            if self.animate:
                self.fade.start()

    def eventFilter(self, watched, event):
        if watched is self.target and event.type() == QtCore.QEvent.Type.Resize:
            self.setGeometry(watched.rect())
        return super().eventFilter(watched, event)

    def repaint_border(self, brightness):
        self.brightness = brightness
        if self.target is not None:
            self.setGeometry(self.target.rect())
        self.update()

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.setPen(QtGui.QPen(self.palette().link().color(), 3.))
        painter.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(2, 2, -2, -2), 5, 5)
        accent = self.palette().accent().color()
        accent.setAlphaF(.25 + .75 * self.brightness)
        painter.setPen(QtGui.QPen(accent, 1.5))
        painter.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(2, 2, -2, -2), 5, 5)


class InitializationDialog(QtWidgets.QDialog):
    def __init__(self, panel, parent, *, section=None):
        super().__init__(parent)
        self.panel = panel
        self.section = section
        self.stage = "heights" if section == "heights" else "directions"
        self.axis = 0
        self.observed = False
        self.directions_done = False
        self.pending = None
        self.original_probe = panel.needs_control_probe
        self.original = panel.profile
        panel.setup_profile = panel.profile
        self.positive = panel.profile.pen_drive.positive
        self.direct_height = section == "heights"
        self.up = self.original.pen_drive.up if self.direct_height else None
        self.down = self.original.writing_height if self.direct_height else None
        self.hold_calibration = self.original.z_hold_required
        self.temporary_hold = False
        self.restore_action = None
        self.restore_phase = None
        self.released_calibration = False
        self.checking_released_heights = False
        self.finished.connect(self.release_draft)
        self.fault = ""
        self.setWindowTitle(f"初始化写字机 · {panel.profile.name}")
        screen = self.screen().availableGeometry()
        self.resize(min(930, screen.width() - 40), min(540, screen.height() - 80))
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(12)
        self.heading = label("")
        self.heading.setProperty("inkRole", "panelTitle")

        body = QtWidgets.QWidget()
        form = QtWidgets.QVBoxLayout(body)
        columns = QtWidgets.QHBoxLayout()
        columns.setSpacing(16)
        layout.addLayout(columns, 1)
        columns.addWidget(scroll_page(body), 6)
        controls = QtWidgets.QGroupBox("设备控制")
        right = QtWidgets.QVBoxLayout(controls)
        right.setSpacing(8)
        columns.addWidget(scroll_page(controls), 5)
        self.dock_state = label("")
        right.addWidget(self.dock_state)
        self.position = label("")
        self.position.setProperty("inkRole", "hint")
        right.addWidget(self.position)
        self.nudge = PositionNudge("移动笔架（X/Y）", unit="mm", minimum=.1, maximum=100, plotter=True)
        self.nudge.moved.connect(self.move)
        self.nudge.feed_changed.connect(self.change_feed)
        self.nudge.feed.setToolTip('随本次初始化保存到这台设备。')
        right.addWidget(self.nudge)
        self.z_step = QtWidgets.QComboBox()
        self.z_step.setAccessibleName("升降步长")
        for step in (.1, .5, 1.):
            self.z_step.addItem(f"{step:g} mm", step)
        self.z_step_row = pair_widget((label("升降步长"), self.z_step))
        right.addWidget(self.z_step_row)
        self.z_feed = ZFeedSpinBox()
        self.z_feed.setValue(panel.profile.writing_z_feed or self.z_feed.minimum())
        self.z_feed_row = pair_widget((label("Z 轴速度"), self.z_feed))
        right.addWidget(self.z_feed_row)
        self.z_feed.valueChanged.connect(self.change_z_feed)
        self.z_up = panel.button("抬一点", lambda: self.nudge_z(True))
        self.z_down = panel.button("降一点", lambda: self.nudge_z(False))
        self.z_jog_row = pair_widget((self.z_up, self.z_down))
        right.addWidget(self.z_jog_row)
        self.raise_pen = panel.button("抬笔", lambda: self.go_z(self.up))
        self.lower_pen = panel.button("落笔", lambda: self.go_z(self.down))
        self.pen_row = pair_widget((self.raise_pen, self.lower_pen))
        right.addWidget(self.pen_row)
        right.addStretch()
        self.direction_box = QtWidgets.QWidget()
        directions = QtWidgets.QVBoxLayout(self.direction_box)
        self.opposite = panel.button("方向相反，反转后再试", self.reverse)
        directions.addWidget(self.opposite)
        self.swap = QtWidgets.QCheckBox("左右键让笔尖上下移动时，交换 X/Y")
        self.swap.setChecked(panel.profile.axes.swap)
        self.swap.toggled.connect(self.reset_direction)
        directions.addWidget(self.swap)
        form.addWidget(self.direction_box)
        self.height_box = QtWidgets.QGroupBox("在测试纸上调笔")
        heights = QtWidgets.QVBoxLayout(self.height_box)
        self.spring_hint = label("")
        heights.addWidget(self.spring_hint)
        self.spring_hold = panel.button("Z 轴松电后会回弹…", self.enable_spring_hold)
        heights.addWidget(self.spring_hold)
        self.recheck_released = panel.button("在释放状态复核两处笔高", self.recheck_released_heights)
        heights.addWidget(self.recheck_released)
        self.remember_down = panel.button("记为落笔位置", lambda: self.capture_height(False))
        self.remember_up = panel.button("记为抬笔位置", lambda: self.capture_height(True))
        heights.addWidget(self.remember_down)
        heights.addWidget(self.remember_up)
        self.numeric = QtWidgets.QCheckBox("直接输入 Z 坐标")
        heights.addWidget(self.numeric)
        self.numeric_box = QtWidgets.QWidget()
        numeric = QtWidgets.QHBoxLayout(self.numeric_box)
        self.value_z = QtWidgets.QLineEdit()
        self.value_z.setAccessibleName("目标 Z 坐标（mm）")
        validator = QtGui.QDoubleValidator(self.value_z)
        validator.setDecimals(3)
        validator.setNotation(QtGui.QDoubleValidator.Notation.StandardNotation)
        validator.setLocale(QtCore.QLocale.c())
        self.value_z.setValidator(validator)
        numeric.addWidget(self.value_z)
        numeric.addWidget(label("mm"))
        numeric.addWidget(panel.button("移到此 Z", self.move_to_input))
        heights.addWidget(self.numeric_box)
        self.numeric_box.hide()
        self.numeric.toggled.connect(self.numeric_box.setVisible)
        self.line = panel.button("向右试写 3 mm", self.draw_line)
        heights.addWidget(self.line)
        form.addWidget(self.height_box)
        self.calibration = QtWidgets.QWidget()
        axes = QtWidgets.QFormLayout(self.calibration)
        config = panel.profile.axes
        self.config = config
        self.scales = []
        for name in ("实测 X 长度", "实测 Y 长度"):
            spin = field(50, low=.01, high=1000)
            spin.setSuffix(" mm")
            self.scales.append(spin)
            axes.addRow(name, spin)
        self.trial_button = panel.button("试画 X/Y", self.draw)
        axes.addRow(self.trial_button)
        form.addWidget(self.calibration)
        self.dock_diagram = DockPositionDiagram()
        form.addWidget(self.dock_diagram)
        form.addStretch()
        prompt = QtWidgets.QFrame()
        prompt.setObjectName("commissioningPrompt")
        prompt.setStyleSheet("#commissioningPrompt { background: palette(highlight); border-radius: 10px; }"
                             "#commissioningPrompt QLabel { color: palette(highlighted-text); background: transparent; }")
        prompt_layout = QtWidgets.QVBoxLayout(prompt)
        prompt_layout.setContentsMargins(16, 12, 16, 12)
        prompt_layout.setSpacing(6)
        self.instructions = label("")
        prompt_layout.addWidget(self.heading)
        prompt_layout.addWidget(self.instructions)
        form.insertWidget(0, prompt)
        self.stop = panel.button("停止", panel.stop)
        self.stop.setProperty("inkRole", "danger")
        self.cancel = panel.button("取消", self.reject)
        self.advance = panel.button("", self.next_step)
        self.advance.setProperty("inkRole", "primary")
        self.back = panel.button("上一步", self.previous)
        footer = pair_widget((self.stop, self.back, self.cancel, self.advance))
        footer.layout().insertStretch(1)
        layout.addWidget(footer)
        self.guidance = GuidancePulse(self)
        panel.worker.succeeded.connect(self.trial_finished)
        panel.machine_state.connect(self.refresh)
        panel.machine_error.connect(self.show_error)
        for button in self.findChildren(QtWidgets.QPushButton):
            button.setAutoDefault(False)
        apply_studio_style(self)
        self.refresh()

    def draft_axes(self):
        return replace(self.config, swap=self.swap.isChecked())

    def calibrated_axes(self):
        base = self.panel.dock_trial.trial_axes
        return replace(base, x_scale=base.x_scale * 50 / self.scales[0].value(),
                       y_scale=base.y_scale * 50 / self.scales[1].value())

    def release_draft(self, result):
        panel = self.panel
        if panel.setup_profile is None:
            return
        panel.worker.succeeded.disconnect(self.trial_finished)
        panel.machine_state.disconnect(self.refresh)
        panel.machine_error.disconnect(self.show_error)
        panel.setup_profile = None
        panel.worker.requests.put(("setup-drive", (panel.profile.pen_drive,), None))
        if not result and self.original_probe:
            panel.worker.needs_probe = True
            panel.worker.requests.put(("cancel-coordinate-probe", (), None))
        panel.refresh_buttons()

    def invalidate_directions(self):
        self.directions_done = False
        if self.panel.dock_trial:
            self.panel.cancel_dock_trial()

    def reset_direction(self):
        self.invalidate_directions()
        self.axis = 0
        self.observed = False
        self.refresh()

    def reverse(self):
        if self.axis == 2:
            self.positive = not self.positive
            self.down = self.up = None
        else:
            key = ("mirror_x", "mirror_y")[self.axis]
            self.config = replace(self.config, **{key: not getattr(self.config, key)})
        self.invalidate_directions()
        self.observed = False
        self.fault = ""
        self.refresh()

    def previous(self):
        if self.temporary_hold and self.stage == "heights":
            self.restore_temporary_hold("back")
            return
        if self.stage == "axes":
            self.stage = "dock"
        elif self.stage == "dock":
            self.stage = "heights"
        elif self.stage == "heights":
            self.stage = "directions"
            self.axis = 2
            self.observed = self.directions_done
        elif self.axis:
            self.axis -= 1
            self.observed = self.directions_done
        self.fault = ""
        self.refresh()

    def run(self, kind, *args, observe=False):
        self.fault = ""
        self.pending = kind if observe else None
        if not self.panel.submit(kind, *args):
            self.pending = None
            self.show_error(self.panel.report.text())
        self.refresh()

    def change_feed(self, feed):
        if self.stage in {"dock", "axes"} and self.panel.setup_profile is not None:
            self.panel.setup_profile = replace(self.panel.setup_profile, feed=feed)
            self.refresh()

    def change_z_feed(self, _value):
        profile = self.panel.setup_profile
        if profile is not None:
            self.panel.setup_profile = replace(profile, writing_z_feed=self.z_feed.speed())

    def move_z(self, value, *, relative=False, observe=False):
        # The direction in this wizard may differ from the saved profile.
        speed = self.panel.control_profile.writing_z_feed or manual_z_feed(self.positive)
        self.run("setup-z", value, relative, speed, observe=observe)

    def nudge_z(self, lift):
        sign = -1 if self.positive else 1
        step = self.z_step.currentData()
        self.move_z((step if lift else -step) * sign, relative=True,
                    observe=self.stage == "directions" and lift and self.axis == 2)

    def move_to_input(self):
        if self.value_z.hasAcceptableInput():
            target, ok = self.value_z.validator().locale().toDouble(self.value_z.text())
            if ok:
                self.go_z(target)
                return
        self.show_error("请输入有效的 Z 坐标，最多三位小数。")

    def go_z(self, target):
        if target is not None:
            self.move_z(target)

    def enable_spring_hold(self):
        panel = self.panel
        current = panel.stepper_idle_delay
        if not panel.can_configure_stepper or self.stage != "heights" or self.temporary_hold:
            return
        if current == 255:
            self.hold_calibration = True
            self.up = self.down = None
            self.refresh()
            return
        if panel.confirm(
            "校准 Z 轴时临时保持电机",
            "如果松电后弹簧会拉动笔尖，可以临时开启 $1=255。所有轴将持续通电，电机和驱动可能发热。"
            "请在设备旁完成校准，出现异常发热时停止。校准结束或取消时恢复原设置。继续前请确认笔尖已离纸。"
        ) and panel.set_stepper_idle_delay(255, temporary=True):
            self.temporary_hold = True
            self.fault = ""
            self.refresh()

    def recheck_released_heights(self):
        self.up = self.down = None
        self.checking_released_heights = True
        self.fault = ""
        self.refresh()

    def restore_temporary_hold(self, action):
        panel = self.panel
        if panel.pending_stepper_restore is None:
            self.finish_stepper_restore(action)
            return
        if not panel.can_configure_stepper:
            if action == "cancel":
                self.temporary_hold = False
                QtWidgets.QMessageBox.warning(
                    self, "电机设置待恢复", "未能确认电机已恢复，设备可能仍处于持续保持。请在设备管理核对并恢复校准前的设置。"
                )
                self.reject()
            else:
                self.show_error("当前无法核对电机设置；请取消后在设备管理恢复校准前的设置。")
            return
        if self.up is not None and abs(panel.device.position[2] - self.up) > Z_TOLERANCE_MM:
            self.move_z(self.up)
            if panel.busy == "setup-z":
                self.restore_action, self.restore_phase = action, "lift"
                return
        if self.up is None or abs(panel.device.position[2] - self.up) > Z_TOLERANCE_MM:
            if not panel.confirm("恢复校准前的电机设置", "请先确认笔尖已离纸，恢复后观察笔尖是否回弹。"):
                return
        self.submit_stepper_restore(action)

    def submit_stepper_restore(self, action):
        if self.panel.set_stepper_idle_delay(self.panel.pending_stepper_restore, restore=True):
            self.restore_action, self.restore_phase = action, "setting"
        else:
            self.show_error("未能恢复校准前的电机设置。请核对设备状态后重试。")

    def finish_stepper_restore(self, action):
        self.temporary_hold = False
        self.restore_action = self.restore_phase = None
        if action == "cancel":
            self.reject()
        elif action == "back":
            self.released_calibration = True
            self.previous()
        else:
            self.released_calibration = True
            self.refresh()

    def capture_height(self, lift):
        if self.checking_released_heights and not self.panel.confirm(
            "核对实际笔尖位置", "请等笔尖停稳并观察实际位置。确认释放电机后，笔尖仍处于这个高度？"
        ):
            return

        def record(status):
            if lift:
                self.up = status.position[2]
            else:
                self.down = status.position[2]
            if self.checking_released_heights and self.up is not None and self.down is not None:
                self.hold_calibration = self.checking_released_heights = False
            self.fault = ""
            self.refresh()
        self.panel.capture_position(record, commissioning=True, height=True)

    def apply_heights(self):
        if self.up is None or self.down is None:
            raise ValueError("请分别记录笔尖触纸和离纸时的位置。")
        profile = self.panel.control_profile
        drive = PenDrive(self.positive, profile.pen_drive.last_axis, self.up, self.down)
        evidence = profile.control_evidence
        active_pen = profile.active_pen if self.down == profile.writing_height else ""
        self.panel.setup_profile = replace(profile, pen_drive=drive, active_pen=active_pen,
                                           z_hold_required=self.hold_calibration,
                                           control_evidence=replace(evidence, drive=drive) if evidence else None)
        self.panel.worker.requests.put(("setup-drive", (drive,), None))
        if drive != profile.pen_drive and self.panel.dock_trial:
            self.panel.cancel_dock_trial()

    def draw_line(self):
        try:
            self.apply_heights()
            p = self.panel.control_profile
            self.run("setup-line", self.draft_axes(), self.panel.confirmed_area, p.feed,
                     p.writing_height, p.job_z_feed)
        except ValueError as error:
            self.show_error(str(error))

    def move(self, x, y):
        axes = self.draft_axes()
        if self.stage == "directions":
            dx, dy = (int(x > 0)-int(x < 0), int(y > 0)-int(y < 0))
            observe = (dx, dy) == ((1, 0), (0, 1), (0, 0))[self.axis]
            if self.panel.needs_control_probe:
                mapped = axes.map(dx, dy)
                direction = tuple(float(int(delta > 0) - int(delta < 0)) for delta in mapped)
                self.run("probe-units", self.panel.confirmed_area, True, direction, observe=observe)
            else:
                self.run("setup-xy", axes.map(dx, dy), self.panel.confirmed_area, observe=observe)
        else:
            if self.stage == "heights":
                self.run("setup-xy", axes.map(x, y), self.panel.confirmed_area)
            else:
                if self.stage == "dock" and self.panel.dock_trial:
                    self.panel.cancel_dock_trial()
                self.run("device-jog", axes.map(x, y), self.panel.confirmed_area, min(self.panel.control_profile.feed, self.panel.xy_feed_limit))

    def draw(self):
        self.fault = ""
        self.refresh()
        if self.panel.confirm("试画 X/Y", "确认已固定测试纸，笔尖右方和下方各 100 mm 内均可书写？"):
            self.panel.submit("axis-trial", self.draft_axes(), min(self.panel.control_profile.feed, self.panel.xy_feed_limit))

    def show_error(self, text):
        self.restore_action = self.restore_phase = None
        self.pending = None
        self.fault = text
        self.observed = False
        self.refresh()

    def trial_finished(self, kind, status):
        if kind == "idle-delay" and self.temporary_hold and not self.restore_phase:
            self.hold_calibration = True
            self.up = self.down = None
        if kind == "setup-z" and self.restore_phase == "lift":
            self.submit_stepper_restore(self.restore_action)
            return
        if kind == "idle-delay" and self.restore_phase == "setting":
            if self.panel.pending_stepper_restore is None:
                self.finish_stepper_restore(self.restore_action)
            else:
                self.show_error("恢复记录未能清除。请核对电机设置后重试。")
            return
        if kind == self.pending:
            self.observed = (kind != "probe-units" or self.axis == 0
                             or self.panel.worker.measured_control is not None)
            self.pending = None
        if kind == "probe-units" and self.panel.worker.measured_control is not None:
            try:
                self.panel.accept_control_probe()
            except (ValueError, OSError) as error:
                self.show_error(str(error))
        if kind == "axis-trial":
            for spin in self.scales:
                spin.setValue(50)
        self.refresh()

    def next_step(self):
        panel = self.panel
        self.fault = ""
        if panel.startup_pending:
            panel.submit("startup-rest")
            return
        if self.stage == "directions" and panel.device:
            if not self.observed:
                return
            self.observed = self.directions_done
            if self.axis < 2:
                self.axis += 1
            else:
                self.directions_done = True
                self.stage = "heights"
                if self.section == "directions" and self.positive == self.original.pen_drive.positive:
                    if self.draft_axes() == self.original.axes:
                        try:
                            if panel.control_profile.writing_z_feed != self.original.writing_z_feed:
                                panel._persist_profile(panel.control_profile)
                        except (OSError, ValueError) as error:
                            self.show_error(str(error))
                            return
                        self.accept()
                        return
                    self.stage = "dock"
                    self.up, self.down = self.original.pen_drive.up, self.original.writing_height
            self.refresh()
            return
        if self.stage == "heights" and panel.device:
            try:
                self.apply_heights()
                if self.temporary_hold:
                    self.restore_temporary_hold("advance")
                    return
                save_heights = self.section == "heights" or (self.section == "directions" and self.draft_axes() == self.original.axes)
                if self.hold_calibration and panel.stepper_idle_delay != 255 and not save_heights:
                    self.show_error("当前笔高只在持续保持时有效。请在释放状态复核两处笔高，再继续初始化。")
                    return
                if save_heights:
                    panel._persist_profile(panel.control_profile)
                    self.accept()
                    return
                self.stage = "dock"
            except (OSError, ValueError) as error:
                self.show_error(str(error))
            self.refresh()
            return
        if panel.needs_control_probe:
            panel.submit("probe-units", panel.confirmed_area)
        elif panel.device is None:
            panel.toggle_connection(confirmed_profile=panel.profile.id)
        elif self.stage == "dock" and panel.dock_trial:
            self.stage = "axes"
        else:
            self.read_position()
        self.refresh()

    def read_position(self):
        panel = self.panel
        callback = self.finish_initialization if self.stage == "axes" else self.confirm_dock
        if not panel.capture_position(callback, datum=True, commissioning=True):
            self.show_error("未能开始读取，请检查连接后重试。")

    def confirm_dock(self, status):
        self.panel.begin_dock_trial(status)
        self.stage = "axes"
        self.refresh()

    def finish_initialization(self, status):
        self.panel._require_datum_reading(status)
        self.panel.initialize_axes(self.calibrated_axes())
        self.accept()

    def refresh(self):
        panel = self.panel
        trial = panel.dock_trial
        if self.stage == "axes" and trial is None:
            self.stage = "dock"
        calibrating = self.stage == "axes"
        connected = panel.device is not None
        idle = panel.busy is None
        readable = connected and idle and panel.pen_raised
        probing = panel.needs_control_probe
        enabled = readable
        if probing:
            title = "识别坐标单位"
            instructions = "确认笔尖已离纸，X 正方向有 1 mm 余量后，点击试动。"
            action = "沿 X 试动 1 mm"
            enabled = connected
            if not idle:
                instructions = "正在读取试动前后的坐标。"
        elif calibrating:
            title = "停靠点已确认 · 校准 X/Y"
            instructions = ("固定测试纸，确保从笔尖向右和向下各有 100 mm 的可书写区域。试画的两轴各长 50 mm，"
                            "量出两条线的实际长度并填入下方，再保存。")
            action = "保存并完成"
            enabled = readable and trial.trial_axes is not None
        else:
            title = "设置写完后笔架停放的位置"
            instructions = ("正常写完后，设备会抬笔，把笔架移回这里，方便换纸。\n"
                            "用右侧方向键移到便于取纸的位置，与行程边缘留一点距离。")
            action = "确认当前位置，继续 X/Y 校准"
            if self.stage == "dock" and trial is not None:
                title = "停靠点已确认"
                instructions = "可直接继续校准。要更换停靠点，请用右侧方向键移动笔架，再确认当前位置。"
                action = "继续校准 X/Y"
            if not connected:
                instructions = "请重新连接设备，核对笔尖是否仍在停靠点。"
                action = "连接设备"
                enabled = idle
        if not connected and not panel.profile.serial:
            instructions += f" 请核对串口仍连接「{panel.profile.name}」。"
        if panel.busy in ("connect", "disconnect", "position-datum"):
            title = {"connect": "正在连接设备", "disconnect": "正在断开连接",
                     "position-datum": "正在读取笔架位置"}[panel.busy]
            instructions = "请保持笔尖不动，等待读取结束。" if panel.busy != "disconnect" else "请等断开完成后再关闭电源。"
            action = title
        elif self.fault:
            title = "设备识别未完成" if probing else ("校准未完成 · " if calibrating else "读取失败 · ") + title
            instructions = self.fault
        self.heading.setText(title)
        self.instructions.setText(instructions)
        self.advance.setText(action)
        self.advance.setEnabled(bool(enabled and idle))
        guiding = self.stage == "directions"
        heights = self.stage == "heights"
        choosing_dock = self.stage == "dock"
        dock = self.stage in {"dock", "axes"}
        self.dock_diagram.setVisible(choosing_dock)
        self.dock_state.setVisible(choosing_dock)
        testing_lift = guiding and self.axis == 2
        for row in (self.z_step_row, self.z_feed_row, self.z_jog_row):
            row.setVisible(testing_lift or heights or calibrating)
        self.z_down.setVisible(heights or calibrating)
        self.raise_pen.setVisible(heights or calibrating or (choosing_dock and connected and not panel.pen_raised))
        self.lower_pen.setVisible(heights or calibrating)
        self.pen_row.setVisible(not self.raise_pen.isHidden() or not self.lower_pen.isHidden())
        position_layout = self.position.parentWidget().layout()
        position_index = 2 if choosing_dock else 1
        if position_layout.indexOf(self.position) != position_index:
            position_layout.removeWidget(self.position)
            position_layout.insertWidget(position_index, self.position)
        if dock and self.up is None:
            self.up, self.down = panel.control_profile.pen_drive.up, panel.control_profile.writing_height
        self.direction_box.setVisible(guiding)
        self.height_box.setVisible(heights)
        self.direction_box.setEnabled(idle and connected)
        self.height_box.setEnabled(idle and connected)
        if connected and not self.value_z.hasFocus() and not self.numeric.isChecked():
            self.value_z.setText(f"{panel.device.position[2]:.3f}")
        self.calibration.setVisible(dock and calibrating)
        self.calibration.setEnabled(readable)
        available = connected and idle and not panel.startup_pending
        xy_feed = (60 if probing else 300) if guiding or heights else panel.control_profile.feed
        self.nudge.show_motion_settings(xy_feed, can_move=available, can_edit=available and dock,
                                        maximum=self.panel.reported_xy_feed)
        self.nudge.step.setEnabled(available and dock)
        for vector, button in self.nudge.buttons.items():
            vx, vy = vector
            if guiding:
                unlocked = ((vx != 0 and (self.axis > 0 or vx > 0))
                            or (vy != 0 and (self.axis > 1 or self.axis == 1 and vy > 0)))
            elif heights:
                unlocked = (connected and self.up is not None
                            and abs(panel.device.position[2] - self.up) <= Z_TOLERANCE_MM)
            else:
                unlocked = True
            button.setEnabled(available and unlocked)
        can_test_lift = available and (heights or testing_lift)
        self.z_step.setEnabled(can_test_lift)
        self.z_feed.setEnabled(available and (testing_lift or heights or calibrating))
        self.z_up.setEnabled(can_test_lift)
        self.z_down.setEnabled(bool(available and heights))
        self.raise_pen.setEnabled(bool(available and not guiding and self.up is not None))
        self.lower_pen.setEnabled(bool(available and not guiding and self.down is not None))
        if connected:
            x, y, z = panel.device.position
            unit = "单位待核对" if probing else "mm"
            text = f"设备坐标（{unit}）\nX {x:.3f}    Y {y:.3f}"
            if not choosing_dock:
                text += f"    Z {z:.3f}"
            origin = trial.origin if calibrating else panel.frame if panel.datum_located else None
            if origin is not None:
                dx, dy = self.draft_axes().unmap(x-origin[0], y-origin[1])
                text += f"\n距停靠点  X {dx:.2f}    Y {dy:.2f} mm"
            self.position.setText(text)
        else:
            self.position.setText("等待连接 · 坐标暂无读数")
        if choosing_dock:
            if not connected:
                state = "等待连接设备"
            elif not idle or panel.device.state != "Idle":
                state = "设备操作中，请等待停稳"
            elif readable:
                state = "笔尖已离纸 · 设备已停稳"
            else:
                state = "设备已停稳。可先抬笔，再确认位置。"
            self.dock_state.setText(state)
        if (guiding or heights) and connected:
            if guiding:
                names = ("向右", "向下", "抬一点")
                current = names[self.axis]
                self.heading.setText(f"1 / 4   核对方向 · {current}")
                hint = "试动前请确认笔尖已离纸，四周至少留出 1 mm 空间。"
                if testing_lift:
                    hint = "如果只听见声音或看不清动作，可在右栏调整「Z 轴速度」和「升降步长」。"
                self.instructions.setText(self.fault or hint + f"点右栏的「{current}」，看笔尖实际往哪边动。"
                                          + (" 可以再点一次看清楚。" if self.observed else ""))
                confirmed = ("确实向右", "确实向下", "确实抬起")[self.axis]
                if self.axis == 2 and self.directions_done:
                    self.instructions.setText(self.fault or "方向已核对。可以继续调整笔高。")
                    confirmed = "继续调整笔高"
                self.advance.setText(confirmed)
                self.advance.setEnabled(bool(idle and self.observed))
                self.opposite.setEnabled(self.observed)
            else:
                self.heading.setText("2 / 4   调整落笔和抬笔")
                self.instructions.setText(self.fault or (
                    "放好测试纸。用右栏的「降一点」「抬一点」调整并分别记录笔高。"
                    "如果笔尖停下后会回弹，请用「向右试写 3 mm」看纸上能否留下完整笔迹，再微调。"))
                delay = panel.stepper_idle_delay
                self.spring_hold.setVisible(delay is not None and not self.temporary_hold and not self.released_calibration)
                self.spring_hold.setEnabled(panel.can_configure_stepper and panel.pending_stepper_restore is None)
                self.recheck_released.setVisible(self.released_calibration and self.hold_calibration
                                                and not self.checking_released_heights)
                if self.temporary_hold:
                    spring_text = "临时保持已启用。设备可能发热，请留在设备旁。完成或取消时恢复原设置。"
                    if delay != 255:
                        spring_text = "正在核对临时电机设置。"
                elif self.released_calibration:
                    spring_text = ("已恢复原设置。请观察实际笔尖。若回弹，这组笔高仅在持续保持时可用。"
                                   if self.hold_calibration else "已复核释放状态下的两处笔高。")
                else:
                    spring_text = "观察写字机：松电后若弹簧会拉动笔尖，可在这里处理。"
                    if delay is None:
                        spring_text = "设备未报告电机保持设置。请先确认停稳后笔尖实际位置。"
                self.spring_hint.setText(spring_text)
                for btn, title, value in ((self.remember_down, "落笔", self.down), (self.remember_up, "抬笔", self.up)):
                    btn.setText(f"记为{title}位置" + (f"（已记 {value:g} mm）" if value is not None else ""))
                ready = self.up is not None and self.down is not None
                self.line.setEnabled(ready)
                self.advance.setEnabled(bool(idle and ready))
                self.advance.setText("保存笔高" if self.section == "heights" else "确认笔高，继续")
                if self.section is None:
                    self.advance.setText("确认笔高，设置笔架停放位置")
                if self.temporary_hold:
                    self.advance.setText("恢复电机设置")
                elif self.released_calibration and self.hold_calibration and not self.checking_released_heights:
                    self.advance.setText("保存仅持续保持时可用的笔高" if self.direct_height else "请先复核释放后的笔高")
                    if not self.direct_height:
                        self.advance.setEnabled(False)
        elif dock and not panel.busy and not self.fault:
            self.heading.setText(("4 / 4   " if calibrating else "3 / 4   ") + title)
        if panel.startup_pending:
            self.heading.setText("等待开机动作结束")
            self.instructions.setText(self.fault or "等待笔尖完成自检和移动。亲眼确认设备停稳后继续。")
            self.advance.setText("开机自检和移动已结束")
            self.advance.setEnabled(connected and idle)
            for box in (self.direction_box, self.height_box, self.calibration):
                box.setEnabled(False)
        self.cancel.setEnabled(idle)
        self.stop.setEnabled(panel.is_moving and panel.stop_button.isEnabled())
        self.back.setEnabled(available and not self.direct_height and (not guiding or self.axis > 0))
        target = self.advance
        if available:
            if guiding and not self.observed:
                target = (self.nudge.buttons[(1, 0)], self.nudge.buttons[(0, 1)], self.z_up)[self.axis]
            elif heights and not self.advance.isEnabled():
                target = self.z_down if self.down is None else self.z_up
            elif calibrating and trial.trial_axes is None and self.trial_button.isEnabled():
                target = self.trial_button
        self.guidance.point_at(target if self.isVisible() and idle and target.isEnabled() else None)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def hideEvent(self, event):
        self.guidance.point_at(None)
        super().hideEvent(event)

    def reject(self):
        if self.panel.busy is not None:
            return
        if self.temporary_hold:
            self.restore_temporary_hold("cancel")
            return
        if self.panel.dock_trial is not None:
            self.panel.cancel_dock_trial()
        super().reject()
