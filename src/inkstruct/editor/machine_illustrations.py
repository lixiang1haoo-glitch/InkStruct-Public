"""Read-only, orientation-aware pictures for the studio plotter panel."""

import base64

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W

from ..plotter.page_orientation import preview_registration
from ..plotter.profiles import PageAlignment
from ..renderers.pages import page_draw
from .dock_diagram import DockPositionDiagram
from .machine_alignment import page_context
from .machine_page_work import PageWork


_SELECTED = object()


def _selected_index(panel):
    page = panel.paper_page or panel.raw_page
    return page.index if page else None


def _trial_bounds(page):
    """Tip centreline, in paper mm. Exclude preview decorations and machine travel."""
    left, top, right, bottom = page.width_mm, page.height_mm, 0., 0.
    for stroke in page.strokes:
        for x, y in stroke.points:
            if x < left:
                left = x
            if x > right:
                right = x
            if y < top:
                top = y
            if y > bottom:
                bottom = y
    return (left, top), (right, bottom)


def _render_sheet(snapshot, index):
    """Rasterize once at twice the largest display size, independent of theme and angle."""
    page = page_draw(snapshot, index, False)
    scale = 296 / max(page.width_mm, page.height_mm)
    image = G.QImage(max(1, round(page.width_mm * scale)), max(1, round(page.height_mm * scale)),
                     G.QImage.Format.Format_RGB32)
    image.fill(C.Qt.GlobalColor.white)
    with G.QPainter(image) as painter:
        painter.setRenderHint(G.QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(G.QPainter.RenderHint.SmoothPixmapTransform)
        painter.scale(image.width() / page.width_mm, image.height() / page.height_mm)
        if page.background:
            painter.drawImage(C.QRectF(0, 0, page.width_mm, page.height_mm),
                              G.QImage.fromData(base64.b64decode(page.background)))
        for (x, y, right, bottom), data in page.images:
            if data:
                painter.drawImage(C.QRectF(x, y, right - x, bottom - y),
                                  G.QImage.fromData(base64.b64decode(data)))
        for stroke in page.strokes:
            if not stroke.points:
                continue
            pen = G.QPen(G.QColor(stroke.color), max(stroke.width_mm, .85 / scale))
            pen.setCapStyle(C.Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(C.Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            if len(stroke.points) == 1:
                painter.drawPoint(C.QPointF(*stroke.points[0]))
                continue
            path = G.QPainterPath(C.QPointF(*stroke.points[0]))
            for point in stroke.points[1:]:
                path.lineTo(*point)
            painter.drawPath(path)
    return image


class _Sheet:
    """Keep immutable page content off the GUI thread while a job is running."""

    def __init__(self, widget):
        self.widget = widget
        self.work = None
        self.key = None
        self.image = G.QImage()
        self.angle = 0

    def set_page(self, panel, index):
        snapshot = panel.snapshot
        if panel.closing or not snapshot or index is None or not 0 <= index < len(snapshot.pages):
            if self.key is None:
                return
            if self.work:
                self.work.cancel()
            self.key = None
            self.set_image(G.QImage())
            return
        if self.work is None:
            self.work = PageWork(self.widget, panel.page_executor)
            panel.shutting_down.connect(self.work.cancel)
        paper = snapshot.page_profile
        self.width, self.height = paper.width_mm, paper.height_mm
        self.angle = panel.orientation_for(snapshot, index, panel.template) or 0
        self.pose = preview_registration(self.width, self.height, self.angle)
        key = snapshot.snapshot_id, index
        if key != self.key:
            self.key = key
            self.set_image(G.QImage())
            self.work.request(key, _render_sheet, (snapshot, index), self.set_image,
                              lambda error: self.set_image(G.QImage()))

    def set_image(self, image):
        self.image = image
        self.widget.update()

    def paint(self, painter, bounds):
        if not self.key:
            return None
        scale = min(bounds.width() / self.width, bounds.height() / self.height)
        rect = C.QRectF(0, 0, self.width * scale, self.height * scale)
        rect.moveCenter(bounds.center())
        painter.save()
        painter.setRenderHint(G.QPainter.RenderHint.SmoothPixmapTransform)
        painter.translate(rect.topLeft())
        painter.scale(scale, scale)
        painter.translate(*self.pose.origin)
        painter.scale(self.pose.cosine, self.pose.cosine)
        paper = C.QRectF(0, 0, self.width, self.height)
        painter.fillRect(paper, C.Qt.GlobalColor.white)
        if not self.image.isNull():
            painter.drawImage(paper, self.image)
        painter.restore()
        painter.setBrush(C.Qt.BrushStyle.NoBrush)
        painter.setPen(G.QColor("#a6b2c0"))
        painter.drawRect(rect.adjusted(.5, .5, -.5, -.5))
        return rect


class PageThumbnail(W.QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(49, 67)
        self.sheet = _Sheet(self)
        self.setAccessibleName("书写页缩略图")

    def set_page(self, panel, index=_SELECTED):
        """An explicitly unavailable selection clears any stale preview."""
        previous = self.sheet.angle
        self.sheet.set_page(panel, _selected_index(panel) if index is _SELECTED else index)
        if self.sheet.angle != previous:
            self.update()

    def paintEvent(self, event):
        with G.QPainter(self) as painter:
            self.sheet.paint(painter, C.QRectF(self.rect()))


def _origin(panel, index):
    """Only read an existing paper mark. Rendering never creates or validates a fixture."""
    try:
        if panel.paper_page and panel.paper_page.index == index:
            mark = panel.turning_paper_mark()
        else:
            key, size, mark, _ = page_context(panel.template, panel.snapshot, index)
            record = panel.store.sheet(panel.profile, key) if panel.profile else None
            if record:
                mark = PageAlignment(record["mark"])
            if mark:
                mark.validate_size(*size)
        return mark.a if mark else None
    except (ValueError, KeyError, TypeError, OSError):
        return None


def _draw_mark(painter, sheet, rect, point, radius=5):
    x, y = sheet.pose.place(point)
    spot = rect.topLeft() + C.QPointF(x * rect.width() / sheet.width, y * rect.height() / sheet.height)
    painter.setPen(G.QPen(G.QColor("#086bc7"), 1.6))
    painter.setBrush(G.QColor("#cce8ff"))
    painter.drawEllipse(spot, radius, radius)
    for vector in (C.QPointF(radius + 3, 0), C.QPointF(0, radius + 3)):
        painter.drawLine(spot - vector, spot + vector)
    return spot


class TaskIllustration(DockPositionDiagram):
    """Reuse the commissioning view for machinery. Rotate only the paper previews."""

    _descriptions = {
        "connect": "设备俯视示意图，导轨沿 X 左右移动，笔架沿 Y 前后移动",
        "recover": "停靠点示例，请以初始化时记录的位置为准",
        "trial": "笔架位置为示意，试走范围待核对",
        "return": "返回停靠点示意图，图中位置为示例",
        "align": "当前纸张方向与纸面原点",
        "change": "前后两页的纸张摆放方向",
        "complete": "已完成的书写页",
    }

    def __init__(self, parent=None):
        super().__init__(parent, compact=True)
        self.kind = None
        self.current = _Sheet(self)
        self.previous = _Sheet(self)
        self.mark = None
        self.previous_mark = None
        self._trial_work = self._trial_page = self._bounds = None

    def _set_trial(self, panel):
        page = panel.paper_page if panel.snapshot and not panel.closing else None
        angle = panel.orientation_for(panel.snapshot, page.index, panel.template) or 0 if page else 0
        if page is self._trial_page:
            if angle != self.trial_angle:
                self.trial_angle = angle
                self._trial_ready(self._bounds)
            return
        self._trial_page = page
        self.trial_angle = angle
        self.trial_paper = C.QSizeF(page.width_mm, page.height_mm) if page else None
        self._trial_ready(None)
        if self._trial_work:
            self._trial_work.cancel()
            self._trial_work.cache.clear()
        if not page or not page.strokes:
            return
        if self._trial_work is None:
            self._trial_work = PageWork(self, panel.page_executor)
            panel.shutting_down.connect(self._trial_work.cancel)
        self._trial_work.request(id(page), _trial_bounds, (page,), self._trial_ready,
                                 lambda error: self._trial_ready(None))

    def _trial_ready(self, bounds):
        self._bounds = bounds
        self.trial_area = None
        description = self._descriptions["trial"]
        if bounds:
            pose = preview_registration(self.trial_paper.width(), self.trial_paper.height(), self.trial_angle)
            self.trial_area = C.QRectF(*(C.QPointF(*pose.place(p)) for p in bounds)).normalized()
            description = (f"笔架位置为示意，本页试走范围宽 {self.trial_area.width():.2f} mm，"
                           f"高 {self.trial_area.height():.2f} mm，纸张方向 {self.trial_angle}°")
        if self.kind == "trial":
            self.setAccessibleDescription(description)
            self.update()

    def set_task(self, kind, panel, previous_index=None, next_index=None):
        if self.kind == kind and kind in {"connect", "recover", "return"}:
            return
        if self.kind == "trial" and kind != "trial":
            if self._trial_work:
                self._trial_work.cancel()
            self._trial_page = self._bounds = self.trial_area = self.trial_paper = None
        self.kind = kind
        if kind == "trial":
            self._set_trial(panel)
            if not self.trial_paper:
                self._trial_ready(None)
            return
        self.setAccessibleDescription(self._descriptions[kind])
        if kind in {"align", "change", "complete"}:
            selected = _selected_index(panel)
            self.current.set_page(panel, next_index if kind == "change" else selected)
            if kind == "change":
                self.previous.set_page(panel, previous_index if previous_index is not None else selected)
                self.previous_mark = _origin(panel, self.previous.key[1]) if self.previous.key else None
            self.mark = None
            if self.current.key and kind != "complete":
                self.mark = _origin(panel, self.current.key[1])
        self.update()

    def paint_diagram(self, painter):
        if not self.kind:
            return
        if self.kind not in {"align", "change", "complete"}:
            super().paint_diagram(painter)
            return
        self.paint_frame(painter)
        dark = self.palette().window().color().lightness() < 128
        blue = self.palette().link().color() if dark else G.QColor("#005aa6")
        font = G.QFont(self.font())
        font.setPixelSize(13)
        painter.setFont(font)
        area = C.QRectF(self.rect()).adjusted(12, 16, -12, -16)
        if not self.current.key:
            painter.setPen(self.palette().windowText().color())
            painter.drawText(area, C.Qt.AlignmentFlag.AlignCenter, "等待页面预览")
            return
        if self.kind == "change" and self.previous.key:
            width = (area.width() - 64) / 2
            before = self.previous.paint(painter, C.QRectF(area.left(), area.top(), width, area.height()))
            if self.previous_mark:
                _draw_mark(painter, self.previous, before, self.previous_mark)
            center = area.center()
            painter.setPen(G.QPen(blue, 1.6))
            painter.drawLine(center + C.QPointF(-20, -9), center + C.QPointF(20, -9))
            for offset in (-5, 5):
                painter.drawLine(center + C.QPointF(20, -9), center + C.QPointF(14, -9 + offset))
            painter.drawText(C.QRectF(center.x() - 32, center.y(), 64, 25),
                             C.Qt.AlignmentFlag.AlignCenter, f"{self.current.angle}°")
            area.setLeft(area.right() - width)
        elif self.kind == "complete":
            center = area.center() + C.QPointF(48, 0)
            color = G.QColor("#5ed4ae" if dark else "#126c45")
            painter.setPen(G.QPen(color, 2.5))
            painter.drawEllipse(center, 22, 22)
            painter.drawPolyline([center + C.QPointF(-11, 0), center + C.QPointF(-3, 8),
                                  center + C.QPointF(11, -8)])
            area.setRight(area.center().x())
        else:
            area.adjust(68, 0, -68, 0)
        rect = self.current.paint(painter, area)
        if self.kind == "complete":
            return
        if not self.mark and self.kind == "change":
            return
        # An unmeasured first page needs a visible example, explicitly distinguished
        # from the real user-selected mark. No machine position is inferred here.
        point = self.mark or (self.current.width * .1, self.current.height * .1)
        spot = _draw_mark(painter, self.current, rect, point, 8 if self.kind == "align" else 5)
        if self.kind == "align":
            left = spot.x() <= rect.center().x()
            side = 11 if left else self.width() - 73
            top = max(6., min(self.height() - 26., spot.y() - 10))
            painter.setPen(G.QPen(blue, 1.2))
            painter.drawLine(C.QPointF(side + 57 if left else side - 5, top + 10),
                             spot + C.QPointF(-12 if left else 12, 0))
            painter.drawText(C.QRectF(side, top, 62, 20), C.Qt.AlignmentFlag.AlignCenter,
                             "纸面原点" if self.mark else "原点示例")
