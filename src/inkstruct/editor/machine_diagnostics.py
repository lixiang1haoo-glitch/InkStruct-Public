"""Live serial trace and exclusive raw access to the selected plotter."""
from PySide6 import QtCore, QtGui, QtWidgets

from ..settings_pages import label


class DiagnosticDialog(QtWidgets.QDialog):
    def __init__(self, manager):
        super().__init__(manager)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("写字机通信与高级调试")
        self.resize(800, 560)
        self.panel = manager.panel
        self.active = False
        self.sequence = -1
        layout = QtWidgets.QVBoxLayout(self)
        self.status = label("")
        layout.addWidget(self.status)
        self.trace = QtWidgets.QPlainTextEdit(readOnly=True)
        self.trace.setAccessibleName("实时串口收发记录")
        self.trace.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.SystemFont.FixedFont))
        self.trace.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.NoWrap)
        layout.addWidget(self.trace, 1)
        self.follow = QtWidgets.QCheckBox("跟随最新收发")
        self.follow.setChecked(True)
        self.follow.toggled.connect(self.follow_trace)

        self.controls = QtWidgets.QGroupBox("手动发送")
        controls = QtWidgets.QVBoxLayout(self.controls)
        self.entry = QtWidgets.QPlainTextEdit()
        self.entry.setAccessibleName("串口命令")
        self.entry.setPlaceholderText("输入 G-code 或固件命令，每行一条")
        self.entry.setFixedHeight(self.entry.fontMetrics().lineSpacing() * 4 + 12)
        controls.addWidget(self.entry)
        row = QtWidgets.QHBoxLayout()
        controls.addLayout(row)
        self.hex_mode = QtWidgets.QCheckBox("十六进制原始字节")
        self.hex_mode.toggled.connect(lambda raw: self.entry.setPlaceholderText(
            "输入十六进制字节，例如 3F" if raw else "输入 G-code 或固件命令，每行一条"))
        row.addWidget(self.hex_mode)
        row.addStretch()
        send = self.panel.button("发送（Ctrl+Enter）", self.send_entry)
        send.setShortcut(QtGui.QKeySequence("Ctrl+Return"))
        row.addWidget(send)
        common = QtWidgets.QHBoxLayout()
        controls.addLayout(common)
        for title, data in (("状态 ?", b"?"), ("固件参数 $$", b"$$\n"), ("暂停 !", b"!"),
                            ("继续 ~", b"~"), ("软复位", b"\x18")):
            common.addWidget(self.panel.button(title, lambda data=data: self.send(data)))
        layout.addWidget(self.controls)

        actions = QtWidgets.QHBoxLayout()
        layout.addLayout(actions)
        self.take_control = self.panel.button("接管串口…", self.toggle_control)
        actions.addWidget(self.take_control)
        actions.addWidget(self.panel.button("导出日志…", manager.choose_log))
        actions.addWidget(self.follow)
        actions.addStretch()
        actions.addWidget(self.panel.button("关闭", self.reject))
        self.panel.machine_state.connect(self.refresh)
        self.timer = QtCore.QTimer(self, interval=250)
        self.timer.timeout.connect(self.update_trace)
        self.timer.start()
        self.refresh()
        self.update_trace()

    def update_trace(self):
        log = self.panel.communication
        if self.sequence == log.sequence:
            return
        self.sequence = log.sequence
        scroll = self.trace.verticalScrollBar()
        previous = scroll.value()
        self.trace.setPlainText(log.render())
        if self.follow.isChecked():
            self.follow_trace(True)
        else:
            scroll.setValue(previous)

    def follow_trace(self, follow):
        if follow:
            self.trace.moveCursor(QtGui.QTextCursor.MoveOperation.End)

    def refresh(self):
        panel = self.panel
        self.active &= panel.busy == "debug-console"
        available = bool(panel.device or getattr(panel.worker, "retained_port", None))
        self.take_control.setEnabled(self.active or (available and panel.busy is None))
        self.take_control.setText("交还串口" if self.active else "接管串口…")
        self.controls.setEnabled(self.active)
        if self.active:
            self.status.setText("已接管串口。可发送任意命令或原始字节，设备将直接执行。")
        elif panel.busy == "debug-console":
            self.status.setText("正在交还串口并核对设备状态。")
        else:
            self.status.setText(panel.report.text() or "串口收发记录会在此更新。连接设备后可接管串口。")

    def toggle_control(self):
        if self.active:
            self.release_port()
        elif self.panel.confirm("接管写字机串口", "手动指令可能移动笔架、改写固件设置或改变坐标。"
                                "连接时 InkStruct 会重新确认 $1=255。确认接管？"):
            self.active = self.panel.submit("debug-console")
            if self.active:
                self.entry.setFocus()
        self.refresh()

    def send_entry(self):
        value = self.entry.toPlainText()
        try:
            data = bytes.fromhex(value) if self.hex_mode.isChecked() else (
                (value.rstrip("\n") + "\n").encode("ascii") if value.strip() else b"")
        except ValueError:
            self.status.setText("请输入成对的十六进制字节。" if self.hex_mode.isChecked()
                                else "文本命令只支持 ASCII，其他字节可用十六进制发送。")
            return
        self.send(data)

    def send(self, data):
        if self.active and self.panel.busy == "debug-console" and data:
            self.panel.worker.diagnostic_requests.put(data)
            self.refresh()

    def release_port(self):
        if self.active:
            self.active = False
            self.panel.worker.diagnostic_requests.put(None)

    def reject(self):
        self.release_port()
        super().reject()
