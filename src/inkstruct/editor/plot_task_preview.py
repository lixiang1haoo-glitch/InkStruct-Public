"""Paper-space preview of a page in its actual execution order."""

from PySide6 import QtCore, QtGui, QtWidgets


class PlotTaskPreview(QtWidgets.QGraphicsView):
    def __init__(self, page, parent=None, *, highlight="#ce242e"):
        super().__init__(parent)
        self.highlight = highlight
        self.setAccessibleName("本页笔画预览")
        self.setToolTip("拖动平移，滚轮缩放。")
        self.setMinimumHeight(235)
        self.setDragMode(QtWidgets.QGraphicsView.DragMode.ScrollHandDrag)
        self.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        self.setTransformationAnchor(QtWidgets.QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setBackgroundBrush(self.palette().brush(QtGui.QPalette.ColorRole.Mid))
        scene = QtWidgets.QGraphicsScene(self)
        self.setScene(scene)
        self.paper = QtCore.QRectF(0, 0, page.width_mm, page.height_mm)
        scene.addRect(self.paper, QtGui.QPen(QtCore.Qt.PenStyle.NoPen), QtGui.QBrush(QtCore.Qt.GlobalColor.white))
        self.strokes = []
        for stroke in page.strokes:
            path = QtGui.QPainterPath()
            first, *line = stroke.points
            if line:
                path.moveTo(*first)
                for point in line:
                    path.lineTo(*point)
            else:
                path.addEllipse(QtCore.QPointF(*first), stroke.width_mm / 2, stroke.width_mm / 2)
            item = scene.addPath(path)
            self.strokes.append((item, stroke.width_mm, not line))
        self.selected = -1
        self.following = False
        self.initialized = False
        self.select(1)

    def showEvent(self, event):
        super().showEvent(event)
        if not self.initialized:
            self.initialized = True
            self.fitInView(self.paper.adjusted(-3, -3, 3, 3), QtCore.Qt.AspectRatioMode.KeepAspectRatio)
            self.pad_scene()
            self.centerOn(self.paper.center())

    def pad_scene(self):
        size = self.mapToScene(self.viewport().rect()).boundingRect().size()
        self.setSceneRect(self.paper.adjusted(-size.width(), -size.height(), size.width(), size.height()))
        self.update_selection_width()

    def update_selection_width(self):
        item, width, dot = self.strokes[self.selected]
        if not dot:
            pen = item.pen()
            pen.setCosmetic(True)
            pen.setWidthF(max(2., width * abs(self.transform().m11())))
            item.setPen(pen)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.initialized:
            self.pad_scene()
            if self.following:
                self.center_selected()

    def wheelEvent(self, event):
        delta = event.angleDelta().y() or event.pixelDelta().y()
        old = abs(self.transform().m11())
        zoom = min(120., max(.12, old * 1.2 ** (delta / 120.)))
        self.scale(zoom / old, zoom / old)
        self.pad_scene()
        event.accept()

    def select(self, ordinal):
        index = ordinal - 1
        old = self.selected
        self.selected = index
        affected = (range(len(self.strokes)) if old < 0 else
                    range(min(old, index), max(old, index) + 1))
        for position in affected:
            item, width, dot = self.strokes[position]
            color = QtGui.QColor(self.highlight if position == index else "#161616" if position < index else "#a3a3a3")
            pen = QtGui.QPen(QtCore.Qt.PenStyle.NoPen) if dot else QtGui.QPen(color, width)
            pen.setCapStyle(QtCore.Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(QtCore.Qt.PenJoinStyle.RoundJoin)
            item.setPen(pen)
            if dot:
                item.setBrush(QtGui.QBrush(color))
            item.setZValue(3 if position == index else 1)
        self.update_selection_width()
        if self.following:
            self.center_selected()

    def center_selected(self):
        self.centerOn(self.strokes[self.selected][0].path().boundingRect().center())

    def set_follow(self, checked):
        self.following = checked
        if checked:
            self.center_selected()
