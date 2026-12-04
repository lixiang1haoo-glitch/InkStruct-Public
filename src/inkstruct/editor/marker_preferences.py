"""Application-local appearance of plotter landmarks in the page preview."""
from PySide6 import QtCore, QtGui, QtWidgets

NAMES = {"dock": "停靠点", "origin": "纸面原点", "tip": "当前笔尖"}
DEFAULT_STYLES = {
    "dock": ("cross", "#2456ad"),
    "origin": ("cross", "#198348"),
    "tip": ("dot", "#cf253c"),
}
SHAPES = {"cross": "十字", "dot": "圆点"}


def read_styles(settings):
    styles = {}
    for key, (default_shape, default_color) in DEFAULT_STYLES.items():
        prefix = f"preview_marker_styles/{key}/"
        shape = str(settings.value(prefix + "shape", default_shape))
        color = QtGui.QColor(str(settings.value(prefix + "color", default_color)))
        styles[key] = (shape if shape in SHAPES else default_shape,
                       color.name() if color.isValid() else default_color)
    return styles


class MarkerSettingsPage(QtWidgets.QWidget):
    edited = QtCore.Signal()

    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self.saved = read_styles(settings)
        self.shapes = {}
        self.buttons = {}
        grid = QtWidgets.QGridLayout(self)
        grid.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop | QtCore.Qt.AlignmentFlag.AlignLeft)
        grid.addWidget(QtWidgets.QLabel("样式"), 0, 1)
        grid.addWidget(QtWidgets.QLabel("颜色"), 0, 2)
        for row, (key, title) in enumerate(NAMES.items(), 1):
            shape, color = self.saved[key]
            grid.addWidget(QtWidgets.QLabel(title), row, 0)
            combo = QtWidgets.QComboBox()
            combo.setAccessibleName(title + "样式")
            for value, name in SHAPES.items():
                combo.addItem(name, value)
            combo.setCurrentIndex(combo.findData(shape))
            combo.currentIndexChanged.connect(self.edited)
            grid.addWidget(combo, row, 1)
            self.shapes[key] = combo
            button = QtWidgets.QPushButton()
            button.setAccessibleName(title + "颜色")
            button.clicked.connect(lambda checked=False, marker=key: self.choose_color(marker))
            grid.addWidget(button, row, 2)
            self.buttons[key] = button
            self.set_color(key, color)

    def set_color(self, key, color):
        swatch = QtGui.QPixmap(16, 16)
        swatch.fill(QtGui.QColor(color))
        self.buttons[key].setIcon(QtGui.QIcon(swatch))
        self.buttons[key].setText(color.upper())

    def choose_color(self, key):
        color = QtWidgets.QColorDialog.getColor(QtGui.QColor(self.buttons[key].text()), self, NAMES[key] + "颜色")
        if color.isValid():
            self.set_color(key, color.name())
            self.edited.emit()

    def values(self):
        return {key: (self.shapes[key].currentData(), self.buttons[key].text().lower()) for key in NAMES}

    @property
    def changed(self):
        return self.values() != self.saved

    def reset_defaults(self):
        for key, (shape, color) in DEFAULT_STYLES.items():
            self.shapes[key].setCurrentIndex(self.shapes[key].findData(shape))
            self.set_color(key, color)
        self.edited.emit()

    def save(self):
        styles = self.values()
        for key, (shape, color) in styles.items():
            prefix = f"preview_marker_styles/{key}/"
            self.settings.setValue(prefix + "shape", shape)
            self.settings.setValue(prefix + "color", color)
        self.settings.sync()
        if self.settings.status() != QtCore.QSettings.Status.NoError:
            raise OSError("未能保存位置标记设置。")
        self.saved = styles
