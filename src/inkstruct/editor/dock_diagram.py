"""Top-down illustration of the sample parking position in commissioning."""

from PySide6 import QtCore, QtGui, QtWidgets


class DockPositionDiagram(QtWidgets.QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(284)
        self.setAccessibleName("示意图")
        self.setAccessibleDescription(
            "从上往下看，笔架沿较长的 Y 方向前后移动，导轨沿 X 方向左右移动。"
            "停靠点示例在测试纸左上侧，可按取纸方向调整。"
        )

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        palette = self.palette()
        dark = palette.window().color().lightness() < 128
        frame = palette.window().color().lighter(112) if dark else QtGui.QColor("#f2f6f9")
        border = "#46525d" if dark else "#bac8d3"
        foreground = palette.windowText().color()
        secondary = "#c0d2df" if dark else "#3f5668"
        example = "#82ddff" if dark else "#005b80"
        line_accent = "#75d6ff" if dark else "#00658d"
        direction = "#8198aa" if dark else "#466579"
        painter.setPen(QtGui.QColor(border))
        painter.setBrush(frame)
        painter.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 7, 7)
        scale = min(self.width() / 484, self.height() / 301)
        painter.translate((self.width() - 484 * scale) / 2, (self.height() - 301 * scale) / 2)
        painter.scale(scale, scale)

        def line(x1, y1, x2, y2, color, width=1., style=QtCore.Qt.PenStyle.SolidLine):
            painter.setPen(QtGui.QPen(QtGui.QColor(color), width, style, QtCore.Qt.PenCapStyle.RoundCap))
            painter.drawLine(QtCore.QLineF(x1, y1, x2, y2))

        def box(x, y, w, h, fill, outline, radius=3):
            painter.setPen(QtGui.QColor(outline))
            painter.setBrush(QtGui.QColor(fill))
            painter.drawRoundedRect(QtCore.QRectF(x, y, w, h), radius, radius)

        def caption(x, y, title, color, *, bold=False):
            font = QtGui.QFont(self.font())
            font.setPixelSize(13)
            font.setBold(bold)
            painter.setFont(font)
            painter.setPen(QtGui.QColor(color))
            painter.drawText(QtCore.QPointF(x, y), title)

        caption(20, 27, "示意图", foreground, bold=True)
        # The longer Y guide carries the pen holder. Its ends ride on the X tracks.
        box(173, 44, 144, 213, "#28333b", "#778490", 6)
        box(178, 49, 134, 9, "#22292e", "#54636e", 2)
        box(178, 243, 134, 9, "#22292e", "#54636e", 2)
        box(199, 64, 100, 159, "#d5e0e7", "#eef4f8", 2)
        box(219, 59, 54, 10, "#8798a6", "#b5c3cf", 2)
        box(249, 51, 14, 201, "#788b9a", "#9fb1bd")
        line(256, 54, 256, 247, "#b3c2cd")
        for y in (44, 239):
            box(244, y, 24, 17, "#c0cbd3", "#e0e7ec", 4)
        box(244, 133, 24, 24, "#2d4253", "#a7bac9")
        painter.setPen(QtGui.QPen(QtGui.QColor("#e5eff6"), 1.3))
        painter.setBrush(QtGui.QColor("#415d71"))
        painter.drawEllipse(QtCore.QPointF(256, 145), 3.4, 3.4)
        caption(270, 150, "笔架", "#243743", bold=True)
        caption(205, 190, "测试纸", "#354858")

        dashed = QtCore.Qt.PenStyle.DashLine
        # The illustrative path stays visible over both the paper and the dark bed.
        line(248, 143, 191, 143, "#166282", 2.7)
        line(248, 143, 191, 143, "#9be7ff", 1.4, dashed)
        line(191, 143, 191, 92, "#8edbfb", 1.7, dashed)
        line(191, 92, 187, 99, "#8edbfb", 1.7)
        line(191, 92, 195, 99, "#8edbfb", 1.7)
        painter.setPen(QtGui.QPen(QtGui.QColor("#8edbfb"), 1.8))
        painter.setBrush(QtGui.QColor("#28495e"))
        painter.drawEllipse(QtCore.QPointF(191, 81), 7.5, 7.5)
        line(187, 81, 195, 81, "#a8ebff", 1.2)
        line(191, 77, 191, 85, "#a8ebff", 1.2)
        caption(58, 78, "停靠点示例", example, bold=True)
        line(132, 81, 180, 81, line_accent)

        line(174, 265, 315, 265, direction, 1.15)
        line(315, 265, 309, 261, direction, 1.15)
        line(315, 265, 309, 269, direction, 1.15)
        caption(218, 285, "X 左右", secondary)
        line(405, 45, 405, 257, direction, 1.15)
        line(405, 257, 401, 251, direction, 1.15)
        line(405, 257, 409, 251, direction, 1.15)
        caption(418, 158, "Y 前后", secondary)
        caption(20, 285, "示例位置可按取纸方向调整。", secondary)
