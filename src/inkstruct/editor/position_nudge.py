"""Compact directional controls for moving a pen or adjusting a glyph."""

from PySide6 import QtCore, QtGui, QtWidgets


STEP_PRESETS = (.1, .5, 1, 2, 5, 10, 20, 50, 100)
FEED_PRESETS = (200, 500, 1000, 2000, 2500, 3500, 5000, 7500, 10000)


class ZFeedSpinBox(QtWidgets.QSpinBox):
    def __init__(self):
        super().__init__()
        from ..plotter.grbl import MAX_Z_FEED

        self.setRange(59, MAX_Z_FEED)
        self.setSpecialValueText("自动")
        self.setSuffix(" mm/min")
        self.setAccessibleName("Z 轴速度")
        self.setToolTip("设置这台写字机的升降笔进给速度。")

    def speed(self):
        return None if self.value() == self.minimum() else self.value()


class DirectionButton(QtWidgets.QToolButton):
    def __init__(self, title, angle):
        super().__init__()
        self.angle = angle
        self.setAccessibleName(title)
        self.setToolTip(title)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
        self.setFixedSize(36, 36)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.translate(QtCore.QRectF(self.rect()).center())
        painter.rotate(self.angle)
        group = QtGui.QPalette.ColorGroup.Active if self.isEnabled() else QtGui.QPalette.ColorGroup.Disabled
        pen = QtGui.QPen(self.palette().color(group, QtGui.QPalette.ColorRole.ButtonText), 2)
        pen.setCapStyle(QtCore.Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(QtCore.Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawPolyline(QtGui.QPolygonF([
            QtCore.QPointF(-6, 2), QtCore.QPointF(0, -4), QtCore.QPointF(6, 2),
        ]))


class DockFeedPicker(QtWidgets.QComboBox):
    """The dock keeps the speed annotation in its caption and in the popup."""

    def initStyleOption(self, option):
        super().initStyleOption(option)
        if self.currentData() is not None:
            option.currentText = f"{self.currentData()} mm/min"


class PositionNudge(QtWidgets.QWidget):
    moved = QtCore.Signal(float, float)
    feed_changed = QtCore.Signal(int)

    def __init__(self, title, *, unit, minimum, maximum, step=1., decimals=3, plotter=False, z_feed=None,
                 dock=False):
        super().__init__()
        self.setObjectName("position_nudge")
        self.setAccessibleName(title)
        # Keep the three rows at their natural height inside tall scroll areas.
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred, QtWidgets.QSizePolicy.Policy.Fixed)
        group = QtWidgets.QVBoxLayout(self)
        group.setContentsMargins(0, 0, 0, 0)
        group.setSpacing(4)
        group.setSizeConstraint(QtWidgets.QLayout.SizeConstraint.SetMinimumSize)
        if not dock:
            group.addWidget(QtWidgets.QLabel(title))
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(12)
        group.addLayout(row)

        pad = QtWidgets.QGridLayout()
        pad.setSpacing(4)
        self.buttons = {}
        for name, vector, angle, y, x in (
            ("上", (0, -1), 0, 0, 1), ("左", (-1, 0), -90, 1, 0),
            ("右", (1, 0), 90, 1, 2), ("下", (0, 1), 180, 2, 1),
        ):
            button = DirectionButton(f"{title} · 向{name}一步", angle)
            button.clicked.connect(lambda _checked=False, v=vector: self.move_one_step(v))
            pad.addWidget(button, y, x)
            self.buttons[vector] = button
        center = QtWidgets.QLabel("＋")
        center.setProperty("inkRole", "hint")
        center.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        pad.addWidget(center, 1, 1)
        row.addLayout(pad)

        settings = QtWidgets.QVBoxLayout()
        settings.setSpacing(4)
        settings.addStretch()
        self.speed_title = None
        if plotter:
            self.step = QtWidgets.QComboBox()
            for value in STEP_PRESETS:
                self.step.addItem(f"{value:g} mm", value)
            self.step.setCurrentIndex(STEP_PRESETS.index(step))
            self.feed = DockFeedPicker() if dock else QtWidgets.QComboBox()
            self.feed.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToContents)
            self.feed_key = None
            self.feed.currentIndexChanged.connect(self.choose_feed)
            self.feed.setToolTip("保存到当前设备，点动、空走和书写共用此速度。")
            if dock:
                # A device's maximum-speed label must not widen the manual-control viewport.
                self.add_setting(settings, "点动步长", self.step)
                self.speed_title = self.setting_label("XY 运动速度", self.feed)
                group.addWidget(self.speed_title)
                group.addWidget(self.feed)
                for control in (self.step, self.feed):
                    control.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
            elif z_feed is None:
                self.add_setting(settings, "点动步长", self.step)
                self.add_setting(settings, "运动速度", self.feed)
            else:
                fields = QtWidgets.QGridLayout()
                fields.setHorizontalSpacing(12)
                fields.setVerticalSpacing(4)
                controls = (("点动步长", self.step), ("XY 运动速度", self.feed), ("Z 轴速度", z_feed))
                for index, (caption, control) in enumerate(controls):
                    control.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Preferred)
                    fields.addWidget(self.setting_label(caption, control), index, 0)
                    fields.addWidget(control, index, 1)
                settings.addLayout(fields)
        else:
            self.step = QtWidgets.QDoubleSpinBox()
            self.step.setDecimals(decimals)
            self.step.setRange(minimum, maximum)
            self.step.setSingleStep(step)
            self.step.setValue(step)
            self.step.setSuffix(f" {unit}")
            self.add_setting(settings, "步长", self.step)
            self.step.setAccessibleName(title + "步长")
        settings.addStretch()
        row.addLayout(settings, 1 if dock else 0)
        if z_feed is None and not dock:
            row.addStretch()

    @staticmethod
    def setting_label(title, control):
        caption = QtWidgets.QLabel(title)
        caption.setBuddy(control)
        control.setAccessibleName(title)
        return caption

    def add_setting(self, layout, title, control):
        layout.addWidget(self.setting_label(title, control))
        layout.addWidget(control)

    def move_one_step(self, direction):
        distance = self.step.currentData() if isinstance(self.step, QtWidgets.QComboBox) else self.step.value()
        self.moved.emit(direction[0] * distance, direction[1] * distance)

    def show_motion_settings(self, feed, *, can_move, can_edit, maximum=None):
        self.setEnabled(can_move or can_edit)
        for button in self.buttons.values():
            button.setEnabled(can_move)
        self.step.setEnabled(can_move)
        self.feed.setEnabled(can_edit)
        self.display_feed(feed, maximum)

    def display_feed(self, feed, maximum):
        from ..plotter.grbl import DEFAULT_WRITE_FEED

        cap = maximum or DEFAULT_WRITE_FEED
        feed = min(feed, cap)
        with QtCore.QSignalBlocker(self.feed):
            if self.feed_key != (feed, maximum):
                self.feed_key = feed, maximum
                self.feed.clear()
                presets = {value for value in FEED_PRESETS if value <= cap and value != maximum}
                for value in sorted(presets | ({feed} if feed != maximum else set())):
                    suffix = "" if value in FEED_PRESETS else "（当前值）"
                    self.feed.addItem(f"{value} mm/min{suffix}", value)
                self.feed.addItem("自定义速度…", None)
                if maximum is not None:
                    self.feed.addItem(f"{maximum} mm/min（设备最高）", maximum)
            self.feed.setCurrentIndex(self.feed.findData(feed))
            if self.speed_title is not None:
                annotation = " · 设备最高" if feed == maximum else " · 当前值" if feed not in FEED_PRESETS else ""
                self.speed_title.setText("XY 运动速度" + annotation)

    def choose_feed(self, index):
        if index < 0 or self.feed_key is None:
            return
        value = self.feed.itemData(index)
        if value is None:
            from ..plotter.grbl import DEFAULT_WRITE_FEED
            current, maximum = self.feed_key
            value, accepted = QtWidgets.QInputDialog.getInt(
                self, "自定义 XY 速度", "速度（mm/min）", current, 60, maximum or DEFAULT_WRITE_FEED
            )
            self.display_feed(current, maximum)
            if not accepted:
                return
        self.feed_changed.emit(value)
