"""Paper coordinates are scene coordinates, including pen width and selection."""

from math import ceil, hypot, log2, sqrt

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W

from ..cache import BoundedCache
from ..editor.position_markers import PositionMarkers
from ..editor.marker_preferences import DEFAULT_STYLES
from ..document.line_svg import compile_svg
from .document import bounds, transform


PREVIEW_BYTES = 48 * 1024**2
MIN_RASTER_POINTS = 1000


class StrokeItem(W.QGraphicsPathItem):
    """Reuse screen pixels while the live vector item moves in the scene."""

    def __init__(self, path, pen, rasters):
        super().__init__(path)
        self.setPen(pen)
        self.rasters = rasters
        self.pixel_budget = PREVIEW_BYTES // 4
        self.token = object()

    def paint(self, painter, option, widget=None):
        if self.path().elementCount() < MIN_RASTER_POINTS or widget is None:
            return super().paint(painter, option, widget)
        rect = self.boundingRect()
        tx = painter.worldTransform()
        density = hypot(tx.m11(), tx.m12()) * widget.devicePixelRatioF()
        if rect.isEmpty() or density <= 0:
            return
        # Keep nearby zoom levels on the same raster and divide memory across visible layers.
        density = min(2 ** (ceil(log2(density) * 2) / 2),
                      sqrt(self.pixel_budget / (2 * rect.width() * rect.height())),
                      4090 / max(rect.width(), rect.height()))
        width, height = ceil(rect.width() * density) + 2, ceil(rect.height() * density) + 2
        key = self.token, self.pen().widthF(), width, height
        cached = self.rasters.get(key)
        if cached is None:
            image = G.QImage(width, height, G.QImage.Format_ARGB32_Premultiplied)
            if image.isNull():
                return super().paint(painter, option, widget)
            image.fill(C.Qt.transparent)
            raster = G.QPainter(image)
            raster.setRenderHint(G.QPainter.Antialiasing)
            raster.translate(1, 1)
            raster.scale(density, density)
            raster.translate(-rect.x(), -rect.y())
            raster.setPen(self.pen())
            raster.drawPath(self.path())
            raster.end()
            target = C.QRectF(rect.x() - 1 / density, rect.y() - 1 / density,
                            width / density, height / density)
            cached = target, image
            self.rasters.put((key,), cached, image.sizeInBytes())
        painter.drawImage(*cached)


class Canvas(W.QGraphicsView):
    picked = C.Signal(object)
    moved = C.Signal(object)
    dragged = C.Signal(object)
    zoom_changed = C.Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(W.QGraphicsScene(self))
        self.setRenderHint(G.QPainter.Antialiasing)
        self.setRenderHint(G.QPainter.SmoothPixmapTransform)
        self.update_backdrop()
        self.rasters = BoundedCache(max_entries=96, max_weight=PREVIEW_BYTES)
        self._scene_items = {}
        self.items_by_id = {}
        self.geometry_keys = {}
        self.paper_item = self.scene().addRect(C.QRectF(), G.QPen(C.Qt.NoPen), G.QBrush(C.Qt.white))
        self.paper_item.setZValue(-1)
        selection_pen = G.QPen(G.QColor("#168de8"))
        selection_pen.setCosmetic(True)
        self.box = self.scene().addRect(C.QRectF(), selection_pen)
        self.grip = self.scene().addRect(C.QRectF(), selection_pen, G.QBrush(C.Qt.white))
        for item in (self.box, self.grip):
            item.setAcceptedMouseButtons(C.Qt.NoButton)
            item.hide()
        self.drag_timer = C.QTimer(self)
        self.drag_timer.setSingleShot(True)
        self.drag_timer.timeout.connect(self.paint_drag)
        self.drag_position = None
        self.angle = 0
        self.snapshot = self.position_markers = None
        self.preview = False
        self.scale_mm = 1.0
        self.fitted = True
        self.hand = self.space = False
        self.pan_start = None
        self.setSceneRect(-1e6, -1e6, 2e6, 2e6)
        self.setHorizontalScrollBarPolicy(C.Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(C.Qt.ScrollBarAlwaysOff)
        self.setTransformationAnchor(W.QGraphicsView.NoAnchor)
        self.setResizeAnchor(W.QGraphicsView.AnchorViewCenter)
        self.setToolTip("滚轮缩放，中键或空格＋拖动平移")
        self.doc = None
        self.selection = set()
        self.drag = None
        self.setMinimumSize(180, 180)
        self.setAccessibleName("绘图画布")

    def update_backdrop(self):
        dark = self.palette().color(G.QPalette.Window).lightness() < 120
        self.backdrop = G.QPixmap(16, 16)
        self.backdrop.fill(G.QColor("#283342" if dark else "#e9eef5"))
        painter = G.QPainter(self.backdrop)
        painter.setPen(G.QColor("#485668" if dark else "#c5d0df"))
        painter.drawPoint(8, 8)
        painter.end()

    def drawBackground(self, painter, rect):
        # Screen-space texture, independent of paper scale or print coordinates.
        painter.save()
        painter.resetTransform()
        painter.drawTiledPixmap(self.viewport().rect(), self.backdrop)
        painter.restore()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == C.QEvent.PaletteChange:
            self.update_backdrop()

    def fit(self):
        if self.doc:
            self.fitted = True
            paper = C.QRectF(-7, -7, self.doc.width + 14, self.doc.height + 14)
            area = G.QTransform().rotate(self.angle).mapRect(paper)
            size = self.viewport().size()
            self.scale_mm = max(.01, min((size.width()-4)/area.width(), (size.height()-4)/area.height()))
            self.apply_camera()
            self.centerOn(paper.center())

    def apply_camera(self):
        self.setTransform(G.QTransform().rotate(self.angle).scale(self.scale_mm, self.scale_mm))
        self.zoom_changed.emit(round(100 * self.scale_mm * 25.4 / self.logicalDpiX()))
        self.viewport().update()

    def zoom_by(self, factor, anchor=None):
        if self.drag or self.pan_start is not None:
            return
        viewport_center = self.viewport().rect().center()
        anchor = viewport_center if anchor is None else anchor
        pinned = self.mapToScene(anchor)
        self.scale_mm = min(50., max(.01, self.scale_mm * factor))
        self.fitted = False
        self.apply_camera()
        self.centerOn(self.mapToScene(viewport_center) + pinned - self.mapToScene(anchor))

    def turn(self, degrees):
        centre = self.mapToScene(self.viewport().rect().center())
        self.angle = (self.angle + degrees) % 360
        if self.fitted:
            self.fit()
        else:
            self.apply_camera()
            self.centerOn(centre)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.fitted:
            self.fit()

    def wheelEvent(self, event):
        delta = event.angleDelta().y() or event.pixelDelta().y() * 3
        if delta:
            self.zoom_by(1.25 ** max(-5, min(5, delta / 120)), event.position().toPoint())
        event.accept()

    def set_hand(self, enabled):
        self.hand = enabled
        self.update_cursor()
        self.setFocus()

    def update_cursor(self):
        cursor = C.Qt.ClosedHandCursor if self.pan_start is not None else (
            C.Qt.OpenHandCursor if self.hand or self.space else C.Qt.ArrowCursor)
        self.viewport().setCursor(cursor)

    def keyPressEvent(self, event):
        if event.key() == C.Qt.Key_Escape and self.drag:
            self.cancel_drag()
            event.accept()
        elif event.key() == C.Qt.Key_Space:
            self.space = True
            self.update_cursor()
            event.accept()
        else:
            super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() == C.Qt.Key_Space:
            if not event.isAutoRepeat():
                self.space = False
                self.update_cursor()
            event.accept()
        else:
            super().keyReleaseEvent(event)

    def focusOutEvent(self, event):
        self.cancel_drag()
        self.pan_start = None
        self.space = False
        self.update_cursor()
        super().focusOutEvent(event)

    def show_doc(self, doc, selection):
        old = self.doc
        paper_changed = old is None or (old.width, old.height) != (doc.width, doc.height)
        self.doc, self.selection = doc, set(selection)
        if paper_changed:
            self.paper_item.setRect(0, 0, doc.width, doc.height)
        if old is not doc or self.preview != getattr(self, "_painted_preview", None):
            self._painted_preview = self.preview
            self.sync_items(doc)
        self.show_selection(bounds([i for i in doc.layers if i.id in self.selection]))
        if paper_changed:
            self.fit()

    def sync_items(self, doc):
        scene = self.scene()
        visible = doc.output_layers() if self.preview else [i for i in doc.layers if i.visible]
        live = {i.id for i in doc.layers}
        for layer_id in self._scene_items.keys() - live:
            scene.removeItem(self._scene_items.pop(layer_id))
            del self.geometry_keys[layer_id]
        # Hide through visibility changes so toggling a layer or the preview can reuse its ink.
        shown = {i.id for i in visible}
        for layer_id in self._scene_items.keys() - shown:
            self._scene_items[layer_id].hide()
        available = PREVIEW_BYTES // max(4, sum(i.vector for i in visible))
        for level, layer in enumerate(reversed(visible)):
            key = (layer.data, layer.w, layer.h) if layer.vector else (layer.data,)
            obj = self._scene_items.get(layer.id)
            if obj is None or self.geometry_keys[layer.id] != key:
                if obj is not None:
                    scene.removeItem(obj)
                if layer.vector:
                    path = G.QPainterPath()
                    for points in compile_svg(layer.data, layer.w, layer.h):
                        path.moveTo(*points[0])
                        for xy in points[1:]:
                            path.lineTo(*xy)
                    obj = StrokeItem(path, self.ink_pen(doc.pen), self.rasters)
                else:
                    obj = W.QGraphicsPixmapItem(G.QPixmap.fromImage(G.QImage.fromData(layer.data)))
                    obj.setTransformationMode(C.Qt.SmoothTransformation)
                    obj.setOpacity(0.70)
                self._scene_items[layer.id] = obj
                self.geometry_keys[layer.id] = key
                scene.addItem(obj)
            if layer.vector:
                obj.pixel_budget = available // 4
                if obj.pen().widthF() != doc.pen:
                    obj.setPen(self.ink_pen(doc.pen))
            self.place_item(obj, layer, layer)
            obj.setZValue(level)
            obj.show()
        self.items_by_id = {i.id: self._scene_items[i.id] for i in visible}
        self.box.setZValue(len(visible))
        self.grip.setZValue(len(visible) + 1)

    @staticmethod
    def ink_pen(width):
        return G.QPen(C.Qt.black, width, C.Qt.SolidLine, C.Qt.RoundCap, C.Qt.RoundJoin)

    @staticmethod
    def place_item(obj, original, layer):
        w, h = (original.w, original.h) if original.vector else (obj.pixmap().width(), obj.pixmap().height())
        if w and h:
            obj.setTransform(G.QTransform.fromScale(layer.w / w, layer.h / h) * layer.placement())

    def show_selection(self, geometry):
        selected = [i for i in self.doc.layers if i.id in self.selection]
        if self.preview or not any(i.visible for i in selected):
            self.box.hide()
            self.grip.hide()
            return
        x, y, w, h = geometry
        self.box.setRect(x, y, w, h)
        self.box.show()
        self.grip.setRect(x + w - 1.4, y + h - 1.4, 2.8, 2.8)
        self.grip.setVisible(not any(i.locked for i in selected))

    def mousePressEvent(self, event):
        if event.button() == C.Qt.MiddleButton or (event.button() == C.Qt.LeftButton and (self.space or self.hand)):
            if not self.drag:
                self.pan_start = event.position().toPoint()
                self.fitted = False
                self.update_cursor()
            event.accept()
            return
        if self.preview or event.button() != C.Qt.LeftButton:
            return super().mousePressEvent(event)
        p = self.mapToScene(event.position().toPoint())
        scaling = bool(
            self.grip.isVisible() and self.grip.sceneBoundingRect().adjusted(-1, -1, 1, 1).contains(p)
        )
        if not scaling:
            candidates = [
                i for i in self.doc.layers if i.visible and C.QRectF(0, 0, i.w, i.h).contains(i.placement().inverted()[0].map(p))
            ]
            hit = candidates[0] if candidates else None
            selected = self.selection.copy() if event.modifiers() & C.Qt.ControlModifier else set()
            if hit:
                ids = {
                    i.id
                    for i in self.doc.layers
                    if i.id == hit.id or (hit.group and i.group == hit.group)
                }
                if event.modifiers() & C.Qt.ControlModifier:
                    selected ^= ids
                elif hit.id in self.selection:
                    selected = self.selection.copy()
                else:
                    selected = ids
            if selected != self.selection:
                self.picked.emit(selected)
        targets = tuple(i for i in self.doc.layers if i.id in self.selection)
        if targets and not any(i.locked for i in targets):
            self.drag = p, scaling, targets, bounds(targets)
            event.accept()

    def drag_layers(self, pos):
        start, scaling, targets, (x, y, w, h) = self.drag
        delta = self.mapToScene(pos) - start
        if scaling:
            ratio = max(0.01, 1 + (delta.x() * w + delta.y() * h) / (w * w + h * h))
            return transform(targets, self.selection, x, y, ratio)
        return transform(targets, self.selection, x + delta.x(), y + delta.y(), 1)

    def mouseMoveEvent(self, event):
        if self.pan_start is not None:
            pos = event.position().toPoint()
            delta = pos - self.pan_start
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - delta.x())
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - delta.y())
            self.pan_start = pos
            event.accept()
            return
        if not self.drag:
            return super().mouseMoveEvent(event)
        self.drag_position = event.position().toPoint()
        if not self.drag_timer.isActive():
            self.drag_timer.start(0)
        event.accept()

    def paint_drag(self):
        if self.drag is None:
            return
        changed = self.drag_layers(self.drag_position)
        for old, new in zip(self.drag[2], changed):
            obj = self.items_by_id.get(new.id)
            if obj is not None and obj.isVisible():
                self.place_item(obj, old, new)
        geometry = bounds(changed)
        self.show_selection(geometry)
        self.dragged.emit(changed)

    def cancel_drag(self):
        if self.drag is None:
            return
        self.drag_timer.stop()
        self.drag = None
        self.sync_items(self.doc)
        selected = [i for i in self.doc.layers if i.id in self.selection]
        self.show_selection(bounds(selected))
        self.dragged.emit(selected)

    def mouseReleaseEvent(self, event):
        if self.pan_start is not None:
            self.pan_start = None
            self.update_cursor()
            event.accept()
            return
        if not self.drag or event.button() != C.Qt.LeftButton:
            return super().mouseReleaseEvent(event)
        self.drag_timer.stop()
        changed = self.drag_layers(event.position().toPoint())
        if any(max(i.w, i.h) > 2000 or min(i.w, i.h) < 0.01 for i in changed):
            self.cancel_drag()
            return
        self.drag = None
        updates = {i.id: i for i in changed}
        self.moved.emit(tuple(updates.get(i.id, i) for i in self.doc.layers))
        event.accept()

    def page_rect(self, index):
        return self.viewportTransform().mapRect(C.QRectF(0, 0, self.doc.width, self.doc.height))

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.doc:
            return
        painter = G.QPainter(self.viewport())
        painter.setRenderHint(G.QPainter.Antialiasing)
        markers = self.position_markers
        if markers:
            markers.paint(painter, 0, self.page_rect(0))
        color = G.QColor((markers.styles if markers else DEFAULT_STYLES)["origin"][1])
        # Screen-sized compass, pointing along the paper axes after view rotation.
        centre = C.QPointF(self.viewport().width()-51, 51)
        background = G.QColor("black") if color.lightnessF() > .55 else G.QColor("white")
        painter.setBrush(background)
        painter.setPen(G.QColor("#a5afb5"))
        painter.drawEllipse(centre, 39, 39)
        rotation = G.QTransform().rotate(self.angle)
        for axis, label in ((C.QPointF(1, 0), "+X"), (C.QPointF(0, 1), "+Y")):
            u = rotation.map(axis)
            v = C.QPointF(-u.y(), u.x())
            tip = centre + 18*u
            for ink, width in ((G.QColor("black") if color.lightnessF()>.72 else G.QColor("white"), 4), (color, 2)):
                painter.setPen(G.QPen(ink, width))
                painter.drawLine(centre, tip)
                painter.drawPolyline(G.QPolygonF([tip-5*u+3*v, tip, tip-5*u-3*v]))
            label_pos = centre + 28*u
            label_rect = C.QRectF(label_pos.x()-10, label_pos.y()-8, 20, 16)
            painter.setPen(color)
            painter.drawText(label_rect, C.Qt.AlignCenter, label)
        painter.end()

    def scrollContentsBy(self, dx, dy):
        super().scrollContentsBy(dx, dy)
        # The direction guide remains in the visible corner when zoomed and panned.
        self.viewport().update()

    def viewportEvent(self, event):
        if event.type() == C.QEvent.ToolTip and self.position_markers:
            tip = self.position_markers.tooltip(event.pos())
            if tip:
                W.QToolTip.showText(event.globalPos(), tip, self.viewport())
                return True
        return super().viewportEvent(event)


class DrawingMarkers(PositionMarkers):
    def update_region(self, rect):
        self.canvas.viewport().update(rect)

    def set_styles(self, styles):
        super().set_styles(styles)
        self.canvas.viewport().update()

    def geometry(self, page, key, marker):
        tx = self.canvas.viewportTransform()
        scale = hypot(tx.m11(), tx.m12())
        doc = self.canvas.doc
        flat = C.QRectF(0, 0, doc.width*scale, doc.height*scale)
        pos, _, outside = super().geometry(flat, key, marker)
        pos = tx.map(pos/scale)
        rect = C.QRectF(pos.x()-13, pos.y()-13, 26, 26)
        if outside:
            unit, caption = outside
            unit = G.QTransform().rotate(self.canvas.angle).map(unit)
            if caption:
                caption.moveCenter(C.QPointF(
                    min(max(page.left()+caption.width()/2, pos.x()), page.right()-caption.width()/2),
                    pos.y() + (1 if pos.y()<page.center().y() else -1)*(15+caption.height()/2)))
                rect = rect.united(caption)
            outside = unit, caption
        return pos, rect, outside
