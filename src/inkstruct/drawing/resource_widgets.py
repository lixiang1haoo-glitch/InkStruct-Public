"""Shared presentation for the application's local resource inventory."""
from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
from PySide6.QtSvg import QSvgRenderer

CATEGORIES = {
    "模型": ("本地图片提线", "#85bfe9", "M8 5h8l3 3v8l-3 3H8l-3-3V8z M9 9h6v6H9z M9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m14 0h3"),
    "采集任务": ("采集计划和份次进度", "#70a2ca", "M4 3h16v18H4z M7 7h10 M7 11h10 M7 15h7"),
    "样本": ("按书写者管理采集与导入的笔迹", "#85bdac", "M3 18q3-12 5-12 2 0-1 10-1 4 2 2l5-8q2-1 1 3l-1 4q0 2 3-1l4-4"),
    "生成结果": ("按批次查看生成字形与绘图线稿", "#c2aa86", "M3 8l9-5 9 5-9 5z M3 12l9 5 9-5 M3 16l9 5 9-5"),
    "字体": ("已入库的字体包与历史版本", "#b5a2cc", "M3 19L9 4l6 15 M5 14h8 M15 10h7 M18.5 10v10"),
    "模板": ("已入库的纸张模板与修订", "#a7b4c7", "M4 3h16v18H4z M7 7h10 M7 10h10 M7 14h6 M7 17h9"),
}


def label(text="", *, bold=False, size=0):
    value = W.QLabel(text)
    value.setTextFormat(C.Qt.PlainText)
    font = value.font()
    font.setBold(bold)
    if size:
        font.setPointSize(size)
    value.setFont(font)
    if bold or size:
        value.setStyleSheet(("font-weight:600;" if bold else "") + (f"font-size:{size}pt;" if size else ""))
    return value


def card():
    frame = W.QFrame()
    frame.setObjectName("resourceCard")
    return frame


def line(parent):
    layout = W.QHBoxLayout()
    parent.addLayout(layout)
    return layout


class CategoryRow(W.QPushButton):
    def __init__(self, name):
        super().__init__()
        desc, color, path = CATEGORIES[name]
        self.setAccessibleName(name)
        self.setObjectName("resourceRow")
        self.setCursor(C.Qt.PointingHandCursor)
        self.setSizePolicy(W.QSizePolicy.Expanding, W.QSizePolicy.Fixed)
        self.setMinimumHeight(55)
        row = W.QHBoxLayout(self)
        row.setContentsMargins(8, 6, 11, 6)
        row.setSpacing(12)
        icon = label()
        icon.setAlignment(C.Qt.AlignCenter)
        icon.setObjectName("resourceIcon")
        icon.setFixedSize(35, 35)
        svg = QSvgRenderer(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path fill="none" stroke="{color}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" d="{path}"/></svg>'.encode())
        pix = G.QPixmap(48, 48)
        pix.fill(C.Qt.transparent)
        painter = G.QPainter(pix)
        svg.render(painter)
        painter.end()
        pix.setDevicePixelRatio(2)
        icon.setPixmap(pix)
        row.addWidget(icon)
        titles = W.QVBoxLayout()
        titles.setSpacing(1)
        titles.addWidget(label(name, bold=True))
        self.description = label(desc)
        titles.addWidget(self.description)
        row.addLayout(titles, 1)
        self.amount = label("统计中")
        row.addWidget(self.amount)
        row.addWidget(label("›", size=16))
        for child in self.findChildren(W.QLabel):
            child.setAttribute(C.Qt.WA_TransparentForMouseEvents)


class UsageBar(W.QWidget):
    def __init__(self):
        super().__init__()
        self.values = {}
        self.setFixedHeight(9)
        self.setAccessibleName("各类资源占用比例")

    def paintEvent(self, event):
        painter = G.QPainter(self)
        region = G.QPainterPath()
        region.addRoundedRect(C.QRectF(self.rect()), 3, 3)
        painter.setClipPath(region)
        painter.fillRect(self.rect(), self.palette().mid())
        total = sum(v or 0 for v in self.values.values())
        used = left = 0
        for key, (_, color, _) in CATEGORIES.items():
            used += self.values.get(key) or 0
            right = round(self.width()*used/total) if total else 0
            painter.fillRect(left, 0, right-left, self.height(), G.QColor(color))
            left = right
        painter.end()
