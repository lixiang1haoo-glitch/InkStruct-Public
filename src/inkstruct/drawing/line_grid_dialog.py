"""Preview grid measurements before asking the user where to save the drawing."""

from dataclasses import asdict

from PySide6 import QtCore, QtWidgets

from .line_grid import LineGrid


class LineGridDialog(QtWidgets.QDialog):
    def __init__(self, parent, view):
        super().__init__(parent)
        self.setWindowTitle(view["title"])
        self.resize(485, 0)
        self.grid = None
        layout = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        layout.addLayout(form)
        defaults = asdict(LineGrid.parse(view["parameters"]))
        self.inputs = {}
        for key, label, minimum, maximum in (
            ("width_mm", "纸宽", 30, 600),
            ("height_mm", "纸高", 30, 900),
            ("margin_mm", "最小留白", 1, 150),
            ("line_length_mm", "单条线长", 1, 598),
            ("lines_per_group", "每组线数", 2, 50),
            ("line_spacing_mm", "组内线间距", 0.5, 30),
            ("group_gap_mm", "组间净间距", 0.5, 100),
        ):
            if key == "lines_per_group":
                control = QtWidgets.QSpinBox()
                control.setSuffix(" 条")
            else:
                control = QtWidgets.QDoubleSpinBox()
                control.setDecimals(2)
                control.setSuffix(" mm")
            control.setObjectName("line_grid_" + key)
            control.setRange(minimum, maximum)
            control.setValue(defaults[key])
            control.valueChanged.connect(self.refresh)
            form.addRow(label, control)
            self.inputs[key] = control
        self.summary = QtWidgets.QLabel()
        self.summary.setObjectName("line_grid_summary")
        self.summary.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        guide = QtWidgets.QLabel(
            "组间净间距从上一组最后一条线量到下一组第一条线。"
            "\n书写时勾选「按原笔序书写」，可从纸面上方向下逐组对照。")
        guide.setWordWrap(True)
        layout.addWidget(guide)
        buttons = QtWidgets.QDialogButtonBox()
        self.make = buttons.addButton("生成并打开…", QtWidgets.QDialogButtonBox.ButtonRole.AcceptRole)
        self.make.setObjectName("line_grid_generate")
        self.make.setProperty("inkRole", "primary")
        buttons.addButton(QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.refresh()

    def refresh(self, *_):
        try:
            self.grid = LineGrid.parse({key: control.value() for key, control in self.inputs.items()})
        except ValueError as error:
            self.grid = None
            self.summary.setText(str(error))
        else:
            grid = self.grid
            self.summary.setText(f"共 {grid.groups} 组 · {grid.total_lines} 条 · 每页落笔 {grid.distance_mm / 1000:g} m")
        self.make.setEnabled(self.grid is not None)
