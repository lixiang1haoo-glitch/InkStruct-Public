"""Top-down illustration of the sample parking position in commissioning."""

from PySide6 import QtCore, QtGui, QtWidgets


class DockPositionDiagram(QtWidgets.QWidget):
    def __init__(self, parent=None, *, compact=False):
        super().__init__(parent)
        self.compact = compact
        self.kind = "recover"
        self.trial_paper = self.trial_area = None
        self.trial_angle = 0
        if compact:
            self.setFixedHeight(168)
        else:
            self.setMinimumHeight(284)
        self.setAccessibleName("示意图")
        self.setAccessibleDescription(
            "从上往下看，笔架沿较长的 Y 方向前后移动，导轨沿 X 方向左右移动。"
            "停靠点示例在测试纸左上侧，可按取纸方向调整。"
        )

    def paintEvent(self, event):
        with QtGui.QPainter(self) as painter:
            self.paint_diagram(painter)

    def paint_frame(self, painter):
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        palette = self.palette()
        dark = palette.window().color().lightness() < 128
        frame = palette.base().color() if dark else QtGui.QColor("#f2f6f9")
        border = palette.mid().color() if dark else "#bac8d3"
        painter.setPen(QtGui.QColor(border))
        painter.setBrush(frame)
        painter.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 7, 7)
        if self.compact:
            painter.setPen(palette.midlight().color() if dark else QtGui.QColor("#d4dfe7"))
            for y in range(10, self.height() - 5, 12):
                painter.drawPoints([QtCore.QPoint(x, y) for x in range(10, self.width() - 5, 12)])

    def paint_diagram(self, painter):
        self.paint_frame(painter)
        dark = self.palette().window().color().lightness() < 128
        foreground = self.palette().windowText().color()
        secondary = "#b8d1ec" if dark else "#3f5668"
        example = self.palette().link().color().name() if dark else "#005b80"
        line_accent = example if dark else "#00658d"
        direction = "#85abd1" if dark else "#466579"
        scale = (min(self.width() / 448, self.height() / 263) if self.compact
                 else min(self.width() / 484, self.height() / 301))
        if scale <= 0:
            return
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
            font.setPixelSize(min(22, round(12 / scale)) if self.compact else 13)
            font.setBold(bold)
            painter.setFont(font)
            painter.setPen(QtGui.QColor(color))
            painter.drawText(QtCore.QPointF(x, y), title)

        if not self.compact:
            caption(20, 27, "示意图", foreground, bold=True)
        # The longer Y guide carries the pen holder. Its ends ride on the X tracks.
        box(173, 44, 144, 213, "#204064" if dark else "#28333b", "#85abd1" if dark else "#778490", 6)
        for y in (49, 243):
            box(178, y, 134, 9, "#101c31" if dark else "#22292e", "#386188" if dark else "#54636e", 2)
        if self.kind == "trial":
            if self.trial_paper:
                fit = min(100 / self.trial_paper.width(), 159 / self.trial_paper.height())
                paper = QtCore.QRectF(QtCore.QPointF(), self.trial_paper * fit)
                paper.moveCenter(QtCore.QPointF(239, 146))
                box(*paper.getRect(), "#d5e0e7", "#eef4f8", 2)
                clip = min(paper.width() * .6, 54)
                box(paper.center().x() - clip / 2, paper.top() - 8, clip, 9, "#8798a6", "#b5c3cf", 2)
            if self.trial_area is not None:
                a = self.trial_area
                area = QtCore.QRectF(paper.topLeft() + a.topLeft() * fit, a.size() * fit)
                outline = QtGui.QPen(QtGui.QColor("#0065af"), 2.2)
                outline.setCapStyle(QtCore.Qt.PenCapStyle.RoundCap)
                painter.setPen(outline)
                painter.setBrush(QtGui.QColor("#85c7ff"))
                if area.isNull():
                    painter.drawPoint(area.center())
                elif area.isEmpty():
                    painter.drawLine(area.topLeft(), area.bottomRight())
                else:
                    painter.drawRect(area)
                line(148, 145, area.left(), area.center().y(), "#187cbe", 1.7)
                caption(33, 133, "本页试走范围", example, bold=True)
                caption(33, 165, f"宽 {a.width():.1f} mm", secondary)
                caption(33, 192, f"高 {a.height():.1f} mm", secondary)
                caption(329, 192, f"方向 {self.trial_angle}°", secondary)
            else:
                caption(33, 151, "范围待核对", secondary)
        else:
            box(199, 64, 100, 159, "#d5e0e7", "#eef4f8", 2)
            box(219, 59, 54, 10, "#8798a6", "#b5c3cf", 2)
        painter.save()
        if self.kind == "trial":
            painter.translate(45, 0)
        box(249, 51, 14, 201, "#788b9a", "#9fb1bd")
        line(256, 54, 256, 247, "#b3c2cd")
        for y in (44, 239):
            box(244, y, 24, 17, "#c0cbd3", "#e0e7ec", 4)
        if self.kind == "trial":
            painter.translate(0, -48)
        box(244, 133, 24, 24, "#2d4253", "#a7bac9")
        painter.setPen(QtGui.QPen(QtGui.QColor("#e5eff6"), 1.3))
        painter.setBrush(QtGui.QColor("#415d71"))
        painter.drawEllipse(QtCore.QPointF(256, 145), 3.4, 3.4)
        if self.kind == "trial":
            line(268, 145, 297, 145, direction, 1.6)
            caption(304, 151, "笔架示意", foreground)
        elif self.compact:
            line(268, 145, 350, 145, direction, 1.6)
            caption(359, 151, "笔架", foreground, bold=True)
        else:
            caption(270, 150, "笔架", "#243743", bold=True)
            caption(205, 190, "测试纸", "#354858")
        painter.restore()
        if self.kind == "trial":
            return
        if self.kind == "connect":
            line(164, 47, 164, 255, direction, 1.6)
            line(164, 255, 158, 247, direction, 1.6)
            line(164, 255, 170, 247, direction, 1.6)
            caption(74, 158, "Y 前后", secondary)
            line(176, 268, 315, 268, direction, 1.6)
            line(315, 268, 308, 263, direction, 1.6)
            line(315, 268, 308, 273, direction, 1.6)
            caption(80, 273, "X 左右", secondary)
            return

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
        caption(31 if self.compact else 58, 78, "停靠点示例", example, bold=True)
        line(148 if self.compact else 132, 81, 180, 81, line_accent)
        if self.compact:
            return

        line(174, 265, 315, 265, direction, 1.15)
        line(315, 265, 309, 261, direction, 1.15)
        line(315, 265, 309, 269, direction, 1.15)
        caption(218, 285, "X 左右", secondary)
        line(405, 45, 405, 257, direction, 1.15)
        line(405, 257, 401, 251, direction, 1.15)
        line(405, 257, 409, 251, direction, 1.15)
        caption(418, 158, "Y 前后", secondary)
        caption(20, 285, "示例位置可按取纸方向调整。", secondary)
