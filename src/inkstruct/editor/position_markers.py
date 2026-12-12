"""Screen-only plotter landmarks on the selected sheet, in paper millimetres."""
from dataclasses import dataclass
from math import hypot
from time import monotonic

from PySide6 import QtCore, QtGui

from ..global_defaults import GlobalDefaultsStore
from .machine_alignment import page_context
from .marker_preferences import NAMES, read_styles

# Draw larger landmarks first so coincident centres remain distinguishable.
RADII = {"dock": 10., "origin": 6.5, "tip": 3.}
Point = QtCore.QPointF
Rect = QtCore.QRectF


@dataclass(frozen=True)
class Marker:
    point: tuple
    hint: str


def current_tip(panel):
    if (not panel.datum_located or panel.needs_control_probe or panel.startup_pending
            or panel.dock_trial or panel.closing or getattr(panel.worker, 'retained_port', None)):
        return None
    state = panel.device
    if panel.busy:
        control = panel.worker.control
        if (panel.busy in {"connect", "disconnect", "startup-rest"} or control is None
                or control.stop_requested.is_set() or control.manual_reference_lost):
            return None
        report = control.preview_report
        if not report or monotonic() - report[0] > 1.:
            return None
        state = report[1]
        if state.offset != panel.device.offset:
            return None
    if state.position is None or state.state.split(":")[0] not in {"Idle", "Run", "Jog", "Hold"}:
        return None
    return panel.profile.datum.to_body(state.position[:2], panel.frame)


def paper_landmarks(panel, registration):
    """Translate the current physical reference and tip into the upright document."""
    if not panel.datum_located:
        return {}
    points = {"dock": Marker(registration.unplace(panel.frame), NAMES["dock"])}
    tip = current_tip(panel)
    if tip is not None:
        work = panel.profile.datum.to_work(tip, panel.frame)
        points["tip"] = Marker(registration.unplace(work), NAMES["tip"])
    return points


class PositionMarkers(QtCore.QObject):
    styles_changed = QtCore.Signal(object)

    def __init__(self, canvas, panel, menu, shared=None):
        super().__init__(canvas)
        self.canvas, self.panel, self.menu = canvas, panel, menu
        self.context = self.sheet_key = self.record = None
        self.index = None
        self.items = {}
        self.actions = {}
        settings = GlobalDefaultsStore.make_settings()
        self.styles = read_styles(settings)
        for key, title in (() if shared else NAMES.items()):
            action = menu.addAction(title)
            action.setCheckable(True)
            pref = f"preview_markers/{key}"
            action.setChecked(settings.value(pref, True, bool))
            action.toggled.connect(lambda value, p=pref: settings.setValue(p, value))
            action.toggled.connect(self.refresh)
            self.actions[key] = action
        if shared:
            self.styles = shared.styles
            self.actions = shared.actions
            for action in self.actions.values():
                action.toggled.connect(self.refresh)
            shared.styles_changed.connect(self.set_styles)
        # Sample the most recent received report; keep serial I/O and paint rates independent.
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.refresh)
        panel.machine_state.connect(self.refresh)
        panel.marker_context_changed.connect(self.invalidate)
        panel.shutting_down.connect(self.timer.stop)

    def set_styles(self, styles):
        self.styles = styles
        self.styles_changed.emit(styles)
        if self.index is not None and self.canvas.snapshot is not None:
            page = self.canvas.page_rect(self.index)
            for key, marker in self.items.items():
                _, rect, _ = self.geometry(page, key, marker)
                self.update_region(rect.adjusted(-2, -2, 2, 2).toAlignedRect())

    def update_region(self, rect):
        self.canvas.update(rect)

    def invalidate(self):
        self.context = None
        self.refresh()

    def read_sheet(self, snapshot, index):
        panel = self.panel
        template = panel.candidate_template
        context = id(snapshot), id(template), index, panel.store.path, panel.profile.id
        if context != self.context:
            self.context = context
            self.sheet_key = self.record = None
            try:
                key, (width, height), legacy, _ = page_context(template, snapshot, index)
                self.sheet_key = key
                record = panel.store.sheet(panel.profile, key)
                if record is None and legacy:
                    record = {"mark": legacy.a}
                if record:
                    x, y = record["mark"]
                    if 0 <= x <= width and 0 <= y <= height:
                        self.record = record
            except (ValueError, OSError, KeyError, TypeError, IndexError):
                pass
        return self.record

    def positions(self):
        panel = self.panel
        if panel.closing or not panel.profile or not panel.candidate:
            return None, {}
        snapshot, index = panel.candidate
        if snapshot is not self.canvas.snapshot:
            return None, {}
        if panel.busy and panel.raw_page:
            if snapshot is not panel.snapshot:
                return None, {}
            index = panel.raw_page.index
        record = self.read_sheet(snapshot, index)
        mark = tuple(record["mark"]) if record else None
        virtual = record["virtual"] if panel.profile.accepts_sheet(record) else None
        orientation = panel.orientation_for(snapshot, index, panel.candidate_template)
        if orientation is not None:
            current = (panel.snapshot is snapshot and panel.current_page_ready() and panel.paper_page.index == index)
            measured = (current and panel.registration is not None and
                        panel.inherited_placement is not None and panel.datum_located)
            if measured:
                registration = panel.registration
                items = {"origin": Marker(registration.anchor, NAMES["origin"]),
                         **paper_landmarks(panel, registration)}
            else:
                if current:
                    try:
                        selection = panel.turning_paper_mark()
                        mark = selection.a if selection else None
                    except (OSError, ValueError, KeyError, TypeError):
                        mark = None
                items = {"origin": Marker(mark, "纸面原点 · 待重新对位")} if mark is not None else {}
            return index, {key: items[key] for key in NAMES if key in items and self.actions[key].isChecked()}
        if (panel.temporary and panel.temporary[0] == self.sheet_key and panel.datum_located
                and panel.paper_page and panel.paper_page.index == index):
            fixture = panel.temporary[1]
            mark = fixture.alignment.a
            virtual = panel.profile.datum.to_body(fixture.position, panel.frame)
        if mark is None:
            return index, {}
        items = {"origin": Marker(mark, "纸面原点" if virtual is not None else "纸面原点 · 已选标记，待实测")}
        if virtual is not None:
            dock = mark[0] - virtual[0], mark[1] - virtual[1]
            items["dock"] = Marker(dock, NAMES["dock"])
            tip = current_tip(panel)
            if tip is not None:
                items["tip"] = Marker((dock[0] + tip[0], dock[1] + tip[1]), NAMES["tip"])
        return index, {key: items[key] for key in NAMES if key in items and self.actions[key].isChecked()}

    def refresh(self):
        should_poll = bool(self.panel.busy and self.panel.datum_located and
                           self.actions["tip"].isChecked() and not self.panel.closing)
        if should_poll != self.timer.isActive():
            if should_poll:
                self.timer.start()
            else:
                self.timer.stop()
        index, items = self.positions()
        if self.index == index and items == self.items:
            return
        for page_index, values in ((self.index, self.items), (index, items)):
            if self.canvas.snapshot is None or page_index is None:
                continue
            for key, marker in values.items():
                if index == self.index and items.get(key) == self.items.get(key):
                    continue
                _, rect, _ = self.geometry(self.canvas.page_rect(page_index), key, marker)
                self.update_region(rect.adjusted(-2, -2, 2, 2).toAlignedRect())
        self.index, self.items = index, items

    def geometry(self, page, key, marker):
        paper = self.canvas.snapshot.page_profile
        x, y = marker.point
        pos = page.topLeft() + Point(x * page.width() / paper.width_mm, y * page.height() / paper.height_mm)
        if page.contains(pos):
            return pos, Rect(pos.x()-13, pos.y()-13, 26, 26), None
        # Project from the paper centre to the edge; keep the arrow and caption on screen.
        delta = pos - page.center()
        unit = delta / hypot(delta.x(), delta.y())
        inner = page.adjusted(13, 13, -13, -13)
        factor = max(abs(delta.x()) / max(1., inner.width()/2), abs(delta.y()) / max(1., inner.height()/2))
        pos = page.center() + delta / factor
        bounds = Rect(pos.x()-13, pos.y()-13, 26, 26)
        if key == "dock":
            width = self.canvas.fontMetrics().horizontalAdvance("停靠点在纸外") + 10
            height = self.canvas.fontMetrics().height() + 4
            left = min(max(page.left(), pos.x() - width/2), page.right()-width)
            top = pos.y()+14 if pos.y() < page.center().y() else pos.y()-height-14
            caption = Rect(left, top, width, height)
            bounds = bounds.united(caption)
        else:
            caption = None
        return pos, bounds, (unit, caption)

    def paint(self, painter, index, page):
        if index != self.index:
            return
        painter.save()
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        for key, marker in self.items.items():
            pos, _, outside = self.geometry(page, key, marker)
            shape, rgb = self.styles[key]
            color = QtGui.QColor(rgb)
            halo = QtCore.Qt.GlobalColor.black if color.lightnessF() > .72 else QtCore.Qt.GlobalColor.white
            radius = RADII[key]
            painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
            for stroke, width in ((halo, 4), (color, 2)):
                painter.setPen(QtGui.QPen(stroke, width))
                if outside:
                    u, caption = outside
                    v = Point(-u.y(), u.x())
                    painter.drawPolyline(QtGui.QPolygonF([pos-u*4+v*4, pos+u*5, pos-u*4-v*4]))
                if shape == "cross":
                    painter.drawLine(pos-Point(radius, 0), pos+Point(radius, 0))
                    painter.drawLine(pos-Point(0, radius), pos+Point(0, radius))
                else:
                    painter.setBrush(color)
                    painter.drawEllipse(pos, radius, radius)
            if outside and caption:
                painter.fillRect(caption, QtCore.Qt.GlobalColor.white)
                painter.setPen(QtCore.Qt.GlobalColor.black)
                painter.drawText(caption, QtCore.Qt.AlignmentFlag.AlignCenter, "停靠点在纸外")
        painter.restore()

    def tooltip(self, point):
        if self.index is None or not self.canvas.snapshot:
            return ""
        page = self.canvas.page_rect(self.index)
        return "\n".join(marker.hint for key, marker in self.items.items()
                         if self.geometry(page, key, marker)[1].contains(point))
