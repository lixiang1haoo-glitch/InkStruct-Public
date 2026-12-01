"""Guided commissioning of one connected plotter."""
from dataclasses import replace

from PySide6 import QtCore, QtGui, QtWidgets

from ..plotter.grbl import PenDrive, Z_TOLERANCE_MM
from .position_nudge import PositionNudge

from ..plotter.physical import WorkArea
from ..settings_pages import label, scroll_page
from .machine_panel import field, pair_widget


class InitializationDialog(QtWidgets.QDialog):
    def __init__(self, panel, parent, *, detect=False, section=None):
        super().__init__(parent)
        self.panel = panel
        self.section = "detect" if detect else section
        self.stage = "dock" if detect and not panel.needs_control_probe else ("heights" if section == "heights" else "directions")
        self.axis = 0
        self.observed = False
        self.pending = None
        self.original_probe = panel.needs_control_probe
        self.original = panel.profile
        panel.setup_profile = panel.profile
        self.positive = panel.profile.pen_drive.positive
        self.down = self.up = None
        self.direct_height = section == "heights"
        self.finished.connect(self.release_draft)
        self.read_after_connect = False
        self.disconnect_pending = False
        self.fault = ""
        self.setWindowTitle(f"初始化写字机 · {panel.profile.name}")
        self.resize(880, 580)
        layout = QtWidgets.QVBoxLayout(self)
        self.heading = label("")

        body = QtWidgets.QWidget()
        form = QtWidgets.QVBoxLayout(body)
        columns = QtWidgets.QHBoxLayout()
        layout.addLayout(columns, 1)
        columns.addWidget(scroll_page(body), 6)
        controls = QtWidgets.QGroupBox("设备控制")
        right = QtWidgets.QVBoxLayout(controls)
        columns.addWidget(scroll_page(controls), 5)
        self.choice = QtWidgets.QGroupBox("写字机重启后的坐标")
        choices = QtWidgets.QVBoxLayout(self.choice)
        self.modes = {}
        initial = "" if detect or not panel.profile.datum else panel.profile.datum.boot_mode
        for mode, title in (("zero", "重启后坐标归零"), ("retained", "重启后保留坐标"), ("", "不确定，帮我检测")):
            option = QtWidgets.QRadioButton(title)
            choices.addWidget(option)
            self.modes[mode] = option
            option.setChecked(mode == initial)
        self.moving_boot = QtWidgets.QPushButton("开机时笔尖会自行移动…")
        self.moving_boot.clicked.connect(panel.select_moving_boot)
        form.addWidget(self.moving_boot)
        form.addWidget(self.choice)
        self.position = label("")
        right.addWidget(self.position)
        self.nudge = PositionNudge("纸面方向", unit="mm", minimum=.1, maximum=100, plotter=True)
        self.nudge.moved.connect(self.move)
        self.nudge.feed.currentIndexChanged.connect(self.change_feed)
        self.nudge.feed.setToolTip('随本次初始化保存到这台设备。')
        right.addWidget(self.nudge)
        self.z_step = QtWidgets.QComboBox()
        self.z_step.setAccessibleName("升降步长")
        for step in (.1, .5, 1.):
            self.z_step.addItem(f"{step:g} mm", step)
        right.addWidget(pair_widget((label("升降步长"), self.z_step)))
        self.z_up = panel.button("抬一点", lambda: self.nudge_z(True))
        self.z_down = panel.button("降一点", lambda: self.nudge_z(False))
        right.addWidget(pair_widget((self.z_up, self.z_down)))
        self.raise_pen = panel.button("抬笔", lambda: self.go_z(self.up))
        self.lower_pen = panel.button("落笔", lambda: self.go_z(self.down))
        right.addWidget(pair_widget((self.raise_pen, self.lower_pen)))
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
        self.bounds = []
        if panel.profile.limit_area_enabled:
            area = panel.confirmed_area or panel.profile.area
            axes.addRow(label("请按本次连接的读数核对试画和停靠使用的安全工作范围（mm）。"))
            for value in ((area.left, area.top, area.right, area.bottom) if area else (0, 0, 0, 0)):
                self.bounds.append(field(value))
            axes.addRow("最小角 X / Y", pair_widget(self.bounds[:2]))
            axes.addRow("最大角 X / Y", pair_widget(self.bounds[2:]))
        self.trial_button = panel.button("试画 X/Y", self.draw)
        axes.addRow(self.trial_button)
        form.addWidget(self.calibration)
        form.addStretch()
        prompt = QtWidgets.QFrame()
        prompt.setObjectName("commissioningPrompt")
        prompt.setStyleSheet("#commissioningPrompt { background: #183650; border-radius: 6px; }"
                             "#commissioningPrompt QLabel { color: white; background: transparent; }")
        prompt_layout = QtWidgets.QVBoxLayout(prompt)
        prompt_layout.setContentsMargins(16, 12, 16, 12)
        prompt_layout.setSpacing(6)
        self.instructions = label("")
        font = self.heading.font()
        font.setBold(True)
        font.setPointSizeF(max(14, font.pointSizeF() + 2))
        self.heading.setFont(font)
        instruction_font = self.instructions.font()
        instruction_font.setPointSizeF(max(12, instruction_font.pointSizeF() + 1))
        self.instructions.setFont(instruction_font)
        prompt_layout.addWidget(self.heading)
        prompt_layout.addWidget(self.instructions)
        form.insertWidget(0, prompt)
        self.stop = panel.button("停止", panel.stop)
        self.stop.setProperty("inkRole", "danger")
        self.cancel = panel.button("取消", self.reject)
        self.advance = panel.button("", self.next_step)
        self.advance.setProperty("inkRole", "primary")
        self.back = panel.button("上一步", self.previous)
        layout.addWidget(pair_widget((self.stop, self.back, self.cancel, self.advance)))
        panel.worker.succeeded.connect(self.trial_finished)
        panel.machine_state.connect(self.refresh)
        panel.connection_changed.connect(self.connection_changed)
        panel.machine_error.connect(self.show_error)
        for option in self.modes.values():
            option.toggled.connect(self.refresh)
        for button in self.findChildren(QtWidgets.QPushButton):
            button.setAutoDefault(False)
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
        panel.connection_changed.disconnect(self.connection_changed)
        panel.machine_error.disconnect(self.show_error)
        panel.setup_profile = None
        panel.worker.requests.put(("setup-drive", (panel.profile.pen_drive,), None))
        if not result and self.original_probe:
            panel.worker.needs_probe = True
        panel.refresh_buttons()

    def reset_direction(self):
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
        self.observed = False
        self.fault = ""
        self.refresh()

    def previous(self):
        if self.stage == "dock":
            if self.panel.dock_trial:
                self.panel.cancel_dock_trial()
            self.stage = "heights"
        elif self.stage == "heights":
            self.stage = "directions"
            self.axis = 0
            self.observed = False
        self.fault = ""
        self.refresh()

    def run(self, kind, *args, observe=False):
        self.fault = ""
        self.pending = kind if observe else None
        if not self.panel.submit(kind, *args):
            self.pending = None
            self.show_error(self.panel.report.text())
        self.refresh()

    def change_feed(self):
        if self.stage == "dock" and self.panel.setup_profile is not None:
            feed = self.nudge.feed.currentData()
            self.panel.setup_profile = replace(self.panel.setup_profile, feed=feed)

    def nudge_z(self, lift):
        sign = -1 if self.positive else 1
        step = .1 if self.stage == "directions" else self.z_step.currentData()
        self.run("setup-z", (step if lift else -step) * sign, True, self.panel.control_profile.job_z_feed,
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
            self.run("setup-z", target, False, self.panel.control_profile.job_z_feed)

    def capture_height(self, lift):
        def record(status):
            if lift:
                self.up = status.position[2]
            else:
                self.down = status.position[2]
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
                                           control_evidence=replace(evidence, drive=drive) if evidence else None)
        self.panel.worker.requests.put(("setup-drive", (drive,), None))

    def draw_line(self):
        try:
            self.apply_heights()
            p = self.panel.control_profile
            self.run("setup-line", self.draft_axes(), self.panel.confirmed_area, p.feed,
                     p.writing_height, p.job_z_feed)
        except ValueError as error:
            self.show_error(str(error))

    def area(self):
        if self.bounds:
            return WorkArea(*(spin.value() for spin in self.bounds))
        return None

    def move(self, x, y):
        axes = self.draft_axes()
        if self.stage == "directions":
            dx, dy = (int(x > 0)-int(x < 0), int(y > 0)-int(y < 0))
            if self.panel.needs_control_probe:
                self.run("probe-units", self.panel.confirmed_area, True)
            else:
                self.run("setup-xy", axes.map(dx, dy), self.panel.confirmed_area,
                         observe=(dx, dy) == ((1, 0), (0, 1), (0, 0))[self.axis])
        else:
            if self.stage == "heights":
                self.run("setup-xy", axes.map(x, y), self.panel.confirmed_area)
            else:
                self.run("device-jog", axes.map(x, y), self.panel.confirmed_area, self.panel.control_profile.feed)

    def draw(self):
        self.fault = ""
        self.refresh()
        try:
            area = self.area()
            if self.panel.confirm("试画 X/Y", "确认已固定测试纸，且笔尖四周 100 mm 内均可绘制？"):
                self.panel.submit("axis-trial", self.draft_axes(), area, self.panel.control_profile.feed,
                                  self.panel.confirmed_area)
        except ValueError as error:
            self.show_error(str(error))

    def selected_mode(self):
        if self.panel.moving_boot_session:
            return "moving"
        return next((mode for mode, button in self.modes.items() if button.isChecked()), "")

    def show_error(self, text):
        self.read_after_connect = False
        self.pending = None
        self.fault = text
        self.observed = False
        self.refresh()

    def connection_changed(self, connected):
        if not connected:
            self.disconnect_pending = False
            self.refresh()
        elif self.read_after_connect and self.isVisible():
            self.read_after_connect = False
            if not self.panel.moving_boot_session:
                self.read_position()

    def trial_finished(self, kind, status):
        if kind == self.pending:
            self.observed = True
            self.pending = None
        if kind == "probe-units":
            try:
                self.panel.accept_control_probe()
            except (ValueError, OSError) as error:
                self.show_error(str(error))
            if not self.fault and self.draft_axes().map(1, 0) == (1., 0.):
                self.observed = True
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
            self.observed = False
            if self.axis < 2:
                self.axis += 1
            else:
                self.stage = "heights"
                if self.section == "directions" and self.positive == self.original.pen_drive.positive:
                    if self.draft_axes() == self.original.axes:
                        self.accept()
                        return
                    self.stage = "dock"
                    self.up, self.down = self.original.pen_drive.up, self.original.writing_height
            self.refresh()
            return
        if self.stage == "heights" and panel.device:
            try:
                self.apply_heights()
                if self.section == "heights" or (self.section == "directions" and self.draft_axes() == self.original.axes):
                    panel._persist_profile(panel.control_profile)
                    self.accept()
                    return
                self.stage = "dock"
            except (OSError, ValueError) as error:
                self.show_error(str(error))
            self.refresh()
            return
        trial = panel.dock_trial
        if panel.needs_control_probe:
            panel.submit("probe-units", panel.confirmed_area)
        elif self.disconnect_pending:
            panel.submit("disconnect")
        elif panel.device is None:
            self.read_after_connect = bool(trial and not trial.mode)
            panel.toggle_connection(confirmed_profile=panel.profile.id)
        else:
            self.read_position()
        self.refresh()

    def read_position(self):
        panel = self.panel
        trial = panel.dock_trial
        if trial and trial.mode:
            callback = self.finish_initialization
        else:
            def callback(status):
                if self.section == "detect" and self.selected_mode() == "moving" and panel.profile.datum:
                    point = panel._require_datum_reading(status)
                    datum = replace(panel.profile.datum, boot_mode="moving", restart_positions=())
                    panel._persist_profile(replace(panel.profile, datum=datum))
                    panel._set_frame(point)
                    self.accept()
                    return
                if trial:
                    panel.record_restart(status)
                else:
                    panel.begin_dock_trial(status, self.selected_mode())
                if not panel.dock_trial.mode:
                    self.disconnect_pending = True
                    panel.submit("disconnect")
        if not panel.capture_position(callback, datum=True, commissioning=True):
            self.show_error("未能开始读取，请检查连接后重试。")

    def finish_initialization(self, status):
        self.panel._require_datum_reading(status)
        self.panel.initialize_axes(self.calibrated_axes(), self.area())
        self.accept()

    def refresh(self):
        panel = self.panel
        trial = panel.dock_trial
        rebooting = trial is not None and not trial.mode
        calibrating = bool(trial and trial.mode)
        connected = panel.device is not None
        idle = panel.busy is None
        readable = connected and idle and panel.pen_raised
        probing = panel.needs_control_probe
        self.choice.setEnabled(idle)
        n = len(trial.readings) + 1 if rebooting else 0
        enabled = readable
        if probing:
            title = "识别坐标单位"
            instructions = "确认笔尖已离纸，X 正方向有 1 mm 余量后，点击试动。"
            action = "沿 X 试动 1 mm"
            enabled = connected
            if not idle:
                instructions = "正在读取试动前后的坐标。"
        elif calibrating:
            title = "检测完成 · 校准 X/Y" if trial.readings else "停靠点已确认 · 校准 X/Y"
            instructions = ("固定测试纸，点动至笔尖四周 100 mm 内均可绘制的位置。试画的两轴各长 50 mm，"
                            "量出两条线的实际长度并填入下方，再保存。")
            action = "保存并完成"
            enabled = readable and trial.trial_axes is not None
        elif rebooting:
            title = f"重启检测 · 第 {n} / 3 轮"
            if self.disconnect_pending:
                instructions = "停靠点读数已记录。请先断开连接，再按提示重启设备。"
                action = "断开连接"
                enabled = idle
            elif connected:
                instructions = "保持笔尖不动，重新读取本轮坐标。"
                action = "重新读取并继续校准" if n == 3 else "重新读取并断开"
            else:
                instructions = "保持笔尖不动。请关闭写字机电源，再重新通电。\n通电后点击下方连接按钮。"
                action = "连接、读取并继续校准" if n == 3 else "连接、读取并断开"
                enabled = idle
        else:
            title = "选择物理停靠点"
            instructions = "抬笔点动到方便取纸的位置，建议选机器左上方并留出限位余量。停稳后选择重启行为。"
            action = "确认停靠点，继续校准" if self.selected_mode() else "记录停靠点并断开连接"
            if not connected:
                instructions = "请重新连接设备，核对笔尖是否仍在停靠点。"
                action = "连接设备"
                enabled = idle
        if not connected and not panel.profile.serial:
            instructions += f" 请核对串口仍连接「{panel.profile.name}」。"
        if panel.busy in ("connect", "disconnect", "position-datum"):
            title = {"connect": "正在连接设备", "disconnect": "正在断开连接",
                     "position-datum": "正在读取稳定坐标"}[panel.busy]
            if rebooting and panel.busy == "disconnect":
                title += f" · 已记录 {len(trial.readings)} / 3 轮"
            elif rebooting:
                title += f" · 第 {n} / 3 轮"
            instructions = "请保持笔尖不动，等待读取结束。" if panel.busy != "disconnect" else "请等断开完成后再关闭电源。"
            action = title
        elif self.fault:
            title = "设备识别未完成" if probing else ("读取失败 · " if rebooting or trial is None else "校准未完成 · ") + title
            instructions = self.fault
            if not connected and rebooting and not self.disconnect_pending:
                instructions += " 确认设备已通电，再重试本轮。"
                if not panel.profile.serial:
                    instructions += f" 请核对串口仍连接「{panel.profile.name}」。"
        self.heading.setText(title)
        self.instructions.setText(instructions)
        self.advance.setText(action)
        self.advance.setEnabled(bool(enabled and idle))
        guiding = self.stage == "directions"
        heights = self.stage == "heights"
        dock = self.stage == "dock"
        if self.up is None and self.direct_height:
            self.up, self.down = self.original.pen_drive.up, self.original.writing_height
        if dock and self.up is None:
            # Direct restart detection uses the device's existing heights.
            self.up, self.down = panel.control_profile.pen_drive.up, panel.control_profile.writing_height
        self.direction_box.setVisible(guiding)
        self.height_box.setVisible(heights)
        self.direction_box.setEnabled(idle and connected)
        self.height_box.setEnabled(idle and connected)
        if connected and not self.value_z.hasFocus() and not self.numeric.isChecked():
            self.value_z.setText(f"{panel.device.position[2]:.3f}")
        self.moving_boot.setVisible(not panel.moving_boot_session and not calibrating and self.section in (None, "detect"))
        self.moving_boot.setEnabled(idle)
        self.choice.setVisible(dock and not panel.moving_boot_session and not trial and not probing)
        self.calibration.setVisible(dock and calibrating)
        self.calibration.setEnabled(readable)
        available = connected and idle and not rebooting and not panel.startup_pending
        xy_feed = (60 if probing else 300) if guiding or heights else panel.control_profile.feed
        self.nudge.show_motion_settings(xy_feed, can_move=available, can_edit=available and dock)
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
            active = guiding and vector == ((1, 0), (0, 1), (0, 0))[self.axis]
            button.setStyleSheet("border: 2px solid #258ac7" if active else "")
        self.z_step.setEnabled(bool(available and heights))
        self.z_up.setEnabled(bool(available and (heights or guiding and self.axis == 2)))
        self.z_up.setStyleSheet("border: 2px solid #258ac7" if guiding and self.axis == 2 else "")
        self.z_down.setEnabled(bool(available and heights))
        self.raise_pen.setEnabled(bool(available and not guiding and self.up is not None))
        self.lower_pen.setEnabled(bool(available and not guiding and self.down is not None))
        if connected:
            x, y, z = panel.device.position
            unit = "单位待核对" if probing else "mm"
            text = f"设备坐标（{unit}）\nX {x:.3f}    Y {y:.3f}    Z {z:.3f}"
            origin = trial.origin if calibrating else panel.frame if panel.datum_located else None
            if origin is not None:
                dx, dy = self.draft_axes().unmap(x-origin[0], y-origin[1])
                text += f"\n距停靠点  X {dx:.2f}    Y {dy:.2f} mm"
            self.position.setText(text)
        else:
            self.position.setText("等待连接 · 坐标暂无读数")
        if (guiding or heights) and connected:
            if guiding:
                names = ("向右", "向下", "抬一点")
                current = names[self.axis]
                self.heading.setText(f"1 / 4   核对方向 · {current}")
                hint = ("先让笔尖离纸，四周留出试动空间。" if self.axis == 0 else "")
                self.instructions.setText(self.fault or hint + f"点右栏的「{current}」，看笔尖实际往哪边动。"
                                          + (" 可以再点一次看清楚。" if self.observed else ""))
                self.advance.setText(("确实向右", "确实向下", "确实抬起")[self.axis])
                self.advance.setEnabled(bool(idle and self.observed))
                self.opposite.setEnabled(self.observed)
            else:
                self.heading.setText("2 / 4   调整落笔和抬笔")
                self.instructions.setText(self.fault or "放好测试纸。用右栏的「降一点」「抬一点」找到笔尖刚好能写和离纸不蹭纸的位置，分别记录。")
                for btn, title, value in ((self.remember_down, "落笔", self.down), (self.remember_up, "抬笔", self.up)):
                    btn.setText(f"记为{title}位置" + (f"（已记 {value:g} mm）" if value is not None else ""))
                ready = self.up is not None and self.down is not None
                self.line.setEnabled(ready)
                self.advance.setEnabled(bool(idle and ready))
                self.advance.setText("保存笔高" if self.section == "heights" else "确认笔高，继续")
                if self.section is None:
                    self.advance.setText("确认笔高，选择停靠点")
        elif dock and not panel.busy and not self.fault:
            self.heading.setText(("4 / 4   " if calibrating else "3 / 4   ") + title)
            if rebooting and connected and not panel.pen_raised:
                self.instructions.setText("重启后读到的 Z 与已记抬笔位置不同。请取消并重新核对笔高。")
        if dock and panel.moving_boot_session and not calibrating and not probing and connected:
            self.instructions.setText(self.fault or ("抬笔点动至原物理停靠点，停稳后确认。" if self.section == "detect"
                                                    else "抬笔点动至方便取纸的位置，停稳后确认。无需重启设备。"))
            if self.section == "detect":
                self.advance.setText("确认原物理停靠点")
        if panel.startup_pending:
            self.heading.setText("等待开机动作结束")
            self.instructions.setText(self.fault or "等待笔尖完成自检和移动。亲眼确认设备停稳后继续。")
            self.advance.setText("开机自检和移动已结束")
            self.advance.setEnabled(connected and idle)
            for box in (self.direction_box, self.height_box, self.calibration):
                box.setEnabled(False)
        self.cancel.setEnabled(idle)
        self.stop.setEnabled(panel.is_moving and panel.stop_button.isEnabled())
        self.back.setEnabled(bool(available and not guiding and not self.direct_height
                                  and self.section != "detect"))

    def reject(self):
        if self.panel.busy is not None:
            return
        if self.panel.dock_trial is not None:
            self.panel.cancel_dock_trial()
        super().reject()
