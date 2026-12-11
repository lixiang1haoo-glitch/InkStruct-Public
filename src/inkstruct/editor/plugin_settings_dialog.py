"""Render the installed plugin's own settings using normal Qt form controls."""

from PySide6 import QtCore, QtWidgets


class PluginSettingsDialog(QtWidgets.QDialog):
    def __init__(self, parent, name, options, current, save):
        super().__init__(parent)
        self.setWindowTitle(f"{name}设置")
        self.resize(520, 440)
        layout = QtWidgets.QVBoxLayout(self)
        scroll = QtWidgets.QScrollArea()
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        page = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(page)
        self.fields = {}
        for option in options:
            value = current[option.key]
            if option.choices:
                field = QtWidgets.QComboBox()
                for item in option.choices:
                    field.addItem(str(item), item)
                read = field.currentData
                write = lambda item, control=field: control.setCurrentIndex(control.findData(item))
            elif option.kind == "boolean":
                field = QtWidgets.QCheckBox()
                read, write = field.isChecked, field.setChecked
            elif option.kind == "string":
                field = QtWidgets.QLineEdit()
                field.setMaxLength(option.max_length)
                read, write = field.text, field.setText
            else:
                field = QtWidgets.QSpinBox() if option.kind == "integer" else QtWidgets.QDoubleSpinBox()
                if option.kind == "number":
                    field.setDecimals(8)
                lower = -1_000_000_000 if option.minimum is None else option.minimum
                upper = 1_000_000_000 if option.maximum is None else option.maximum
                field.setRange(lower, upper)
                read, write = field.value, field.setValue
            field.setAccessibleName(option.title)
            field.setToolTip(option.description)
            field.setObjectName("plugin_setting_" + option.key)
            write(value)
            form.addRow(option.title, field)
            self.fields[option.key] = (read, write, option.default)
        scroll.setWidget(page)
        layout.addWidget(scroll, 1)
        self.error = QtWidgets.QLabel()
        self.error.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.error.setWordWrap(True)
        layout.addWidget(self.error)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Save
                                              | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        defaults = buttons.addButton("恢复默认", QtWidgets.QDialogButtonBox.ButtonRole.ResetRole)
        defaults.clicked.connect(self.restore)
        buttons.accepted.connect(lambda: self.store(save))
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def restore(self):
        for _, write, value in self.fields.values():
            write(value)
        self.error.clear()

    def store(self, save):
        try:
            save({key: read() for key, (read, _, _) in self.fields.items()})
        except (ValueError, OSError) as error:
            self.error.setText(str(error))
        else:
            self.accept()
