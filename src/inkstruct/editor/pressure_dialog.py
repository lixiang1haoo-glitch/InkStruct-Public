"""Host-rendered controls for a writing-pressure plugin."""

from PySide6 import QtWidgets

from ..plotter.pressure import PressureHeights
from ..settings_pages import label


class PressureDialog(QtWidgets.QDialog):
    def __init__(self, parent, title, profile, coverage, current):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(430)
        self.drive = profile.pen_drive
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(label(f"{profile.name} · {profile.active_pen or '当前笔'}"))
        layout.addWidget(label(
            f"本页 {coverage[0]} / {coverage[1]} 笔含压力数据。书写时按字体记录调整笔高，"
            "其余笔画沿用设备设置中的落笔高度。"))
        self.enabled = QtWidgets.QCheckBox("使用压力映射")
        self.enabled.setChecked(True)
        layout.addWidget(self.enabled)
        self.form = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(self.form)
        initial = current or PressureHeights(profile.writing_height, profile.writing_height)
        self.light = self.height_field(initial.light, "pressure_light")
        self.heavy = self.height_field(initial.heavy, "pressure_heavy")
        form.addRow("最轻落笔高度", self.light)
        form.addRow("最重落笔高度", self.heavy)
        form.addRow(label(f"设备抬笔高度为 {self.drive.up:g} mm。请填写已在测试纸上核对的落笔坐标。"))
        layout.addWidget(self.form)
        self.detail = label("")
        layout.addWidget(self.detail)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Save | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        self.apply = buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Save)
        self.apply.setText("应用")
        self.apply.setDefault(False)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.enabled.toggled.connect(self.refresh)
        self.light.valueChanged.connect(self.refresh)
        self.heavy.valueChanged.connect(self.refresh)
        self.refresh()
        self.light.setFocus()

    def height_field(self, value, name):
        editor = QtWidgets.QDoubleSpinBox()
        editor.setObjectName(name)
        editor.setRange(-2000, 2000)
        editor.setDecimals(3)
        editor.setSingleStep(.05)
        editor.setSuffix(" mm")
        editor.setValue(value)
        return editor

    def selection(self):
        return PressureHeights(self.light.value(), self.heavy.value()) if self.enabled.isChecked() else None

    def refresh(self):
        mapping = self.selection()
        self.form.setEnabled(mapping is not None)
        problem = ""
        if mapping is not None:
            try:
                mapping.validate(self.drive)
            except ValueError as error:
                problem = str(error)
        self.detail.setText(problem)
        self.detail.setVisible(bool(problem))
        self.apply.setEnabled(not problem)

    def accept(self):
        self.refresh()
        if self.apply.isEnabled():
            super().accept()
