"""Host-owned calibration and test strokes for a plugin's pressure settings view."""

from PySide6 import QtWidgets

from ..plotter.grbl import Z_TOLERANCE_MM
from ..plotter.pressure import PressureHeights
from ..settings_pages import label
from .position_nudge import PositionNudge


MOTIONS = {"device-jog", "pressure-z", "pressure-line"}


class PressureDialog(QtWidgets.QDialog):
    def __init__(self, parent, panel, title, profile, current, save):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(640, 480)
        self.panel, self.profile, self.save_mapping = panel, profile, save
        self.connection = panel.connection_id
        self.heights = {"light": current.light if current else None, "heavy": current.heavy if current else None}
        self.pending = False
        self.tried = False
        self.trial_height = None
        self.written_height = None
        self.xy_feed = panel.motion_feed
        self.lift_failed = False
        self.close_after_motion = None
        self.fault = ""

        layout = QtWidgets.QVBoxLayout(self)
        layout.setSpacing(12)
        device = label(f"{profile.name} · {profile.active_pen or '当前笔'}" if profile else "尚未选择写字机")
        device.setProperty("inkRole", "sectionTitle")
        layout.addWidget(device)
        layout.addWidget(label(
            "固定测试纸，先用方向键把笔尖移到空白处。试调笔高后，可向右试写 3 mm，"
            "观察笔迹再记录轻笔或重笔。换到另一处空白位置再试写。"))
        self.position = label("")
        layout.addWidget(self.position)

        columns = QtWidgets.QHBoxLayout()
        layout.addLayout(columns)
        motion = QtWidgets.QGroupBox("笔高与试写")
        form = QtWidgets.QFormLayout(motion)
        self.normal = self.button("移到常规落笔高度", "pressure_normal", lambda: self.move("normal"))
        self.lift = self.button("抬到离纸高度", "pressure_lift", lambda: self.move("lift"))
        form.addRow(self.normal, self.lift)
        fine = QtWidgets.QHBoxLayout()
        self.step = QtWidgets.QComboBox()
        self.step.setAccessibleName("升降步长")
        for value in (.01, .05, .1):
            self.step.addItem(f"{value:g} mm", value)
        self.step.setCurrentIndex(1)
        self.lower = self.button("降一点", "pressure_lower", lambda: self.nudge(lift=False))
        self.raise_ = self.button("抬一点", "pressure_raise", lambda: self.nudge(lift=True))
        for control in (self.step, self.lower, self.raise_):
            fine.addWidget(control)
        form.addRow("升降步长", fine)
        self.test_line = self.button("用当前笔高向右试写 3 mm", "pressure_test_line", self.write_trial)
        form.addRow(self.test_line)
        columns.addWidget(motion, 1)

        planar = QtWidgets.QGroupBox("平面点动")
        planar_layout = QtWidgets.QVBoxLayout(planar)
        self.xy = PositionNudge("抬笔移动笔架", unit="mm", minimum=.1, maximum=100, plotter=True)
        self.xy.moved.connect(self.move_xy)
        self.xy.feed_changed.connect(self.set_xy_feed)
        self.xy.feed.setAccessibleName("试调 XY 速度")
        self.xy.feed.setToolTip("仅用于这个窗口中的平面点动和试写。")
        planar_layout.addWidget(self.xy)
        planar_layout.addStretch()
        columns.addWidget(planar, 1)

        records = QtWidgets.QGroupBox("已记录笔高")
        form = QtWidgets.QFormLayout(records)
        self.records = {}
        for key, text in (("light", "轻笔"), ("heavy", "重笔")):
            row = QtWidgets.QHBoxLayout()
            value = label("")
            record = self.button(f"记录{text}", f"pressure_{key}", lambda checked=False, name=key: self.record(name))
            row.addWidget(value, 1)
            row.addWidget(record)
            form.addRow(text, row)
            self.records[key] = value, record
        layout.addWidget(records)
        self.detail = label("")
        layout.addWidget(self.detail)
        footer = QtWidgets.QHBoxLayout()
        layout.addLayout(footer)
        self.stop = self.button("停止设备", "pressure_stop", panel.stop)
        self.stop.setProperty("inkRole", "danger")
        footer.addWidget(self.stop)
        footer.addStretch()
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Save | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        self.apply = buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Save)
        self.apply.setText("保存标定")
        self.apply.setProperty("inkRole", "primary")
        self.apply.setAutoDefault(False)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        footer.addWidget(buttons)
        panel.machine_state.connect(self.refresh)
        panel.machine_error.connect(self.on_machine_error)
        panel.worker.succeeded.connect(self.on_motion_complete)
        panel.worker.failed.connect(self.on_worker_failure)
        self.refresh()
        buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Cancel).setFocus()

    def button(self, caption, name, callback):
        button = QtWidgets.QPushButton(caption)
        button.setObjectName(name)
        button.setAutoDefault(False)
        button.clicked.connect(callback)
        return button

    def same_device(self):
        return (self.panel.profile == self.profile and self.panel.connection_id == self.connection
                and self.panel.device is not None)

    def blocker(self, *, planar=False):
        if self.panel.profile != self.profile or self.panel.connection_id != self.connection:
            return "设备或笔具已变化，请重新打开设置。"
        return self.panel.pressure_trial_blocker(planar=planar)

    def selection(self):
        light, heavy = self.heights["light"], self.heights["heavy"]
        if light is None or heavy is None:
            raise ValueError("请分别试调并记录轻笔和重笔。")
        mapping = PressureHeights(light, heavy)
        mapping.validate(self.profile.pen_drive)
        return mapping

    def refresh(self):
        blocked = self.blocker()
        ready = not (self.pending or blocked)
        status = self.panel.device if self.same_device() else None
        if status and status.position:
            x, y, z = status.position
            self.position.setText(f"设备坐标  X {x:.3f}   Y {y:.3f}   Z {z:.3f} mm")
        else:
            self.position.setText("尚未读取设备坐标")
        planar_blocked = self.blocker(planar=True) if ready else blocked
        planar_ready = ready and not planar_blocked
        self.xy.show_motion_settings(self.xy_feed, can_move=planar_ready, can_edit=planar_ready,
                                     maximum=self.panel.reported_xy_feed)
        self.xy.setToolTip(planar_blocked)
        for control in (self.normal, self.lift, self.step, self.lower, self.raise_):
            control.setEnabled(ready)
        can_test = ready and self.trial_height is not None and self.profile.pen_drive.accepts_down(self.trial_height)
        self.test_line.setEnabled(can_test and planar_ready)
        self.test_line.setToolTip(planar_blocked or ("先将笔尖调到准备试写的笔高。" if not can_test else ""))
        self.stop.setEnabled(self.pending and self.panel.busy in MOTIONS
                             and not self.panel.worker.control.stop_requested.is_set())
        can_record = can_test or (ready and self.written_height is not None and self.panel.pen_raised)
        for key, (value, button) in self.records.items():
            height = self.heights[key]
            value.setText("未记录" if height is None else f"{height:.3f} mm")
            button.setEnabled(can_record)
        issue = ""
        try:
            self.selection()
        except ValueError as error:
            issue = str(error)
        self.apply.setEnabled(ready and not issue)
        sampling = (f"试写完成，已抬笔。可将试写时的 {self.written_height:.3f} mm 记为轻笔或重笔。"
                    if self.written_height is not None else "")
        self.detail.setText(self.fault or ("等待写字机停稳…" if self.pending else
                                          blocked or planar_blocked or sampling or issue
                                          or "书写时根据字体里的压力记录调整笔高。"))

    def set_xy_feed(self, feed):
        self.xy_feed = feed
        self.refresh()

    def move_xy(self, x, y):
        if not self.pending and not self.blocker(planar=True):
            self.run_motion(lambda: self.panel.jog_pressure(x, y, self.xy_feed))

    def write_trial(self):
        if not self.test_line.isEnabled() or self.pending or self.blocker(planar=True):
            return
        height = self.trial_height
        self.run_motion(lambda: self.panel.write_pressure_trial(height, self.xy_feed), writing_height=height)

    def nudge(self, *, lift):
        if self.profile is not None:
            lower = self.step.currentData() * (1 if self.profile.pen_drive.positive else -1)
            self.move("step", -lower if lift else lower)

    def move(self, operation, value=0., *, close_after=None):
        if self.pending or self.blocker():
            return
        self.run_motion(lambda: self.panel.move_pressure_z(operation, value), close_after=close_after)

    def run_motion(self, submit, *, close_after=None, writing_height=None):
        self.trial_height = None
        self.written_height = writing_height
        self.pending, self.fault = True, ""
        self.close_after_motion = close_after
        self.lift_failed = False
        if submit():
            self.tried = True
        else:
            self.pending = False
            self.close_after_motion = None
            self.written_height = None
            self.fault = self.fault or "未能开始设备操作。请核对设备状态后重试。"
        self.refresh()

    def on_motion_complete(self, kind, status):
        if kind not in MOTIONS or not self.pending:
            return
        self.pending = False
        close_after, self.close_after_motion = self.close_after_motion, None
        if not self.same_device() or not status.position:
            self.written_height = None
            self.lift_failed = close_after is not None
            self.fault = "未能核对设备位置，请确认设备状态。"
        else:
            if kind == "pressure-z":
                self.trial_height = status.position[2]
            if kind == "pressure-line" and not self.panel.pen_raised:
                self.written_height = None
                self.fault = "试写结束后未确认笔尖已离纸，请核对设备。"
            if close_after is not None:
                if self.panel.pen_raised:
                    self.finish(close_after)
                else:
                    self.lift_failed = True
                    self.fault = "未确认笔尖已离纸，请核对设备后重试抬笔。"
        self.refresh()

    def on_worker_failure(self, kind, message, _disconnected):
        if kind in MOTIONS or kind == "position-height":
            self.on_machine_error(message)

    def on_machine_error(self, message):
        if self.pending:
            if self.close_after_motion is not None:
                self.lift_failed = True
            self.pending = False
            self.close_after_motion = None
            self.trial_height = None
            self.written_height = None
            self.fault = message
            self.refresh()

    def record(self, key):
        if self.pending or self.blocker():
            return
        if self.written_height is not None and self.panel.pen_raised:
            self.heights[key] = self.written_height
            self.refresh()
            return
        if self.trial_height is None:
            return
        self.pending, self.fault = True, ""

        def capture(status):
            self.pending = False
            if (not self.same_device() or not status.position
                    or abs(status.position[2] - self.trial_height) > Z_TOLERANCE_MM
                    or not self.profile.pen_drive.accepts_down(status.position[2])):
                self.trial_height = None
                self.fault = "笔高已变化，请重新试调并记录。"
            else:
                self.heights[key] = status.position[2]
            self.refresh()

        if not self.panel.capture_position(capture, height=True):
            self.pending = False
            self.fault = "未能读取当前笔高，请重试。"
        self.refresh()

    def accept(self):
        self.refresh()
        if self.apply.isEnabled():
            self.request_close(save=True)

    def reject(self):
        self.request_close(save=False)

    def request_close(self, *, save):
        if self.pending:
            return
        if not self.tried or (self.same_device() and self.panel.pen_raised):
            self.finish(save)
        elif not self.blocker() and (save or not self.lift_failed):
            self.move("lift", close_after=save)
        elif not save and QtWidgets.QMessageBox.question(
                self, "核对笔尖", "未确认笔尖已离纸。请检查写字机。仍要取消标定并关闭吗？",
                QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.Cancel,
                QtWidgets.QMessageBox.StandardButton.Cancel) == QtWidgets.QMessageBox.StandardButton.Yes:
            self.finish(False)

    def finish(self, save):
        if not save:
            super().reject()
            return
        try:
            self.save_mapping(self.selection())
        except (OSError, ValueError) as error:
            self.fault = f"未能保存标定。{error}"
            self.refresh()
            return
        super().accept()
