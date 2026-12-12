"""Editable local baseline curve with keyboard-accessible Qt handles."""
from bisect import bisect_left
from dataclasses import replace
from math import ceil

from PySide6 import QtCore, QtGui, QtWidgets

from .layout.baseline_curve import control_offset, requested_profile


def _sample(xs, ys, x):
    index = bisect_left(xs, x)
    if index == 0:
        return ys[0]
    if index == len(xs):
        return ys[-1]
    start, end = xs[index - 1:index + 1]
    return ys[index - 1] + (ys[index] - ys[index - 1]) * (x - start) / (end - start)


class CurveHandle(QtWidgets.QAbstractButton):
    def __init__(self, graph, index):
        super().__init__(graph)
        self.graph = graph
        self.index = index
        self.setFixedSize(24, 24)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
        self.setCursor(QtCore.Qt.CursorShape.SizeAllCursor)
        self.setAccessibleName(f"第 {index + 1} 个控制点")
        self.setToolTip("拖动调整，或用方向键微调")

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self.setFocus()
            event.accept()

    def mouseMoveEvent(self, event):
        if event.buttons() & QtCore.Qt.MouseButton.LeftButton:
            pos = self.graph.mapFromGlobal(event.globalPosition())
            area = self.graph.plot_area()
            self.graph.move_point(self.index, (pos.x() - area.left()) / area.width(),
                                  (pos.y() - area.center().y()) / area.height())

    def keyPressEvent(self, event):
        key = QtCore.Qt.Key
        changes = {key.Key_Left: (-.01, 0), key.Key_Right: (.01, 0),
                   key.Key_Up: (0, -.01), key.Key_Down: (0, .01)}
        if step := changes.get(event.key()):
            x = self.graph.points[self.index][0]
            self.graph.move_point(self.index, x + step[0], self.graph.height_at(x) + step[1])
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        color = self.palette().link().color()
        painter.setPen(QtGui.QPen(color, 2))
        painter.setBrush(color if self.hasFocus() else self.palette().base())
        painter.drawEllipse(QtCore.QPointF(12, 12), 5, 5)
        if self.hasFocus():
            painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QtCore.QPointF(12, 12), 9, 9)


class CurveGraph(QtWidgets.QWidget):
    edited = QtCore.Signal(object)

    def __init__(self):
        super().__init__()
        self.setAccessibleName("第一行的整行倾向与局部起伏")
        self.setMinimumHeight(122)
        self.positions = (0., 1.)
        self.base = (0., 0.)
        self.drift = (0., 0.)
        self.points = ()
        self.handles = []

    def plot_area(self):
        return QtCore.QRectF(54, 9, max(30, self.width() - 68), max(40, self.height() - 32))

    def show_curve(self, curve, positions, seed, ruled, width_fraction):
        self.positions = positions
        self.drift, self.base = requested_profile(positions, replace(curve, points=()), seed,
                                                  ruled=ruled, width_fraction=width_fraction)
        self.points = curve.points
        if len(self.handles) != len(self.points):
            for handle in self.handles:
                handle.hide()
                handle.deleteLater()
            self.handles = [CurveHandle(self, i) for i in range(len(self.points))]
            for handle in self.handles:
                handle.show()
        self.position_handles()
        self.update()

    def height_at(self, x):
        return _sample(self.positions, self.base, x) + control_offset(self.points, x)

    def at(self, x, y):
        area = self.plot_area()
        return QtCore.QPointF(area.left() + x * area.width(), area.center().y() + y * area.height())

    def position_handles(self):
        for handle, (x, _) in zip(self.handles, self.points):
            height = self.height_at(x)
            point = self.at(x, height).toPoint()
            handle.move(point.x() - 12, point.y() - 12)
            handle.setAccessibleDescription(f"行内 {x:.0%}，{'上移' if height < 0 else '下移'} {abs(height):.0%} 字高")

    def initial_points(self):
        # Start on the visible preset without moving a single glyph.
        positions, values = self.positions, self.base
        knots = [0.]
        for i in range(1, len(values) - 1):
            if ((values[i] - values[i - 1]) * (values[i + 1] - values[i]) < 0
                    and knots[-1] + .07 < positions[i] < .955):
                knots.append(positions[i])
        knots.append(1.)
        result = []
        for a, b in zip(knots, knots[1:]):
            count = ceil((b - a) / .28)
            result.extend((a + (b - a) * j / count, 0.) for j in range(count))
        return (*result, (1., 0.))

    def move_point(self, index, x, height):
        points = list(self.points)
        if index == 0 or index == len(points) - 1:
            x = points[index][0]
        else:
            x = max(points[index - 1][0] + .035, min(points[index + 1][0] - .035, x))
        points[index] = (x, max(-.45, min(.45, height)) - _sample(self.positions, self.base, x))
        self.edited.emit(tuple(points))

    def resizeEvent(self, event):
        self.position_handles()

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        area = self.plot_area()
        for delta, title in ((-.4, "上 40%"), (0, "0"), (.4, "下 40%")):
            left, right = self.at(0, delta), self.at(1, delta)
            painter.setPen(self.palette().mid().color())
            painter.drawLine(left, right)
            painter.setPen(self.palette().text().color())
            painter.drawText(QtCore.QPointF(2, left.y() + 4), title)
        painter.drawText(QtCore.QPointF(area.left(), self.height() - 3), "行首")
        painter.drawText(QtCore.QPointF(area.right() - painter.fontMetrics().horizontalAdvance("行尾"),
                                        self.height() - 3), "行尾")
        xs = sorted({*(i / 150 for i in range(151)), *self.positions, *(x for x, _ in self.points)})
        painter.setPen(QtGui.QPen(self.palette().text().color(), 1.6, QtCore.Qt.PenStyle.DashLine))
        painter.drawLine(self.at(0, self.drift[0]), self.at(1, self.drift[-1]))
        painter.setPen(QtGui.QPen(self.palette().link(), 2))
        painter.drawPolyline(QtGui.QPolygonF([self.at(x, self.height_at(x)) for x in xs]))
