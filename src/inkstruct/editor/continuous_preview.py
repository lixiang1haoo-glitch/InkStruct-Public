"""Virtual continuous pages with bounded, asynchronous screen rasterization.

Only the viewport and a small neighbour region request images. Screen pixels
are derived display data; document geometry and vector exports stay unchanged.
"""
import math
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, replace

from PySide6 import QtCore, QtGui, QtWidgets

from ..cache import BoundedCache
from ..document.cancellation import LayoutCancelled
from ..document.limits import validate_snapshot
from ..global_defaults import GlobalDefaultsStore
from .preview_changes import changed_bounds
from .preview_process import PreviewProcess
from .preview_wire import write_page
from .label_drag_preview import DragOverlay, LabelPage, PrepareLabelPage

FULL = (-1, -1)
TILE = 512  # Device pixels, independent of Windows display scaling.
MAX_PAGE_IMAGE = 40 * 1024**2
COLORS = {"good": "#24845c", "bad": "#c34444", "review": "#bb841b"}


@dataclass(frozen=True)
class PeriodRequest:
    page_key: tuple
    index: int
    occurrence_id: str
    revision: int
    deadline: float


class PreviewScrollArea(QtWidgets.QScrollArea):
    zoom_requested = QtCore.Signal(int, QtCore.QPointF)

    def __init__(self):
        super().__init__()
        self.wheel_remainder = 0

    def wheelEvent(self, event):
        if not event.modifiers() & QtCore.Qt.KeyboardModifier.ControlModifier:
            self.wheel_remainder = 0
            super().wheelEvent(event)
            return
        delta = event.angleDelta().y() or event.pixelDelta().y() * 3
        self.wheel_remainder += delta
        steps, remainder = divmod(abs(self.wheel_remainder), 120)
        sign = 1 if self.wheel_remainder >= 0 else -1
        self.wheel_remainder = sign * remainder
        if steps:
            self.zoom_requested.emit(sign * steps, event.position())
        event.accept()


class RasterSignals(QtCore.QObject):
    finished = QtCore.Signal(object)


class RasterWorker(QtCore.QRunnable):
    def __init__(self, snapshot, generation, index, page_id, render_key, tiles, token, path, cached_bytes):
        super().__init__()
        self.snapshot, self.generation, self.index = snapshot, generation, index
        self.render_key = render_key
        self.spec = render_key[0]
        self.tiles = tuple(tiles)
        self.token, self.path = token, path
        self.page_id, self.cached_bytes = page_id, cached_bytes
        self.cancelled = threading.Event()
        self.signals = RasterSignals()

    def result(self):
        return {'generation': self.generation, 'index': self.index, 'spec': self.spec,
                'render_key': self.render_key, 'page_id': self.page_id, 'images': [],
                'pack_seconds': 0.0, 'payload_bytes': self.cached_bytes, 'packed_bytes': 0,
                'svg_seconds': 0.0, 'raster_seconds': 0.0, 'decode_seconds': 0.0,
                'ipc_seconds': 0.0, 'receive_seconds': 0.0, 'page_reused': False,
                'token': self.token, 'tiles': self.tiles, 'cancel_event': self.cancelled}

    def run(self):
        result = self.result()
        try:
            if self.cancelled.is_set():
                return
            start = time.perf_counter()
            size = write_page(self.path, self.snapshot, self.index, self.cancelled)
            result['payload_bytes'] = result['packed_bytes'] = size
            result['pack_seconds'] = time.perf_counter() - start
        except LayoutCancelled:
            pass
        except Exception as error:  # noqa: BLE001 - transport render failures to GUI
            result['error'] = str(error)
        finally:
            if not result['packed_bytes']:
                self.path.unlink(missing_ok=True)
            result['cancelled'] = self.cancelled.is_set()
            self.signals.finished.emit(result)


class ContinuousPageCanvas(QtWidgets.QWidget):
    selected = QtCore.Signal(object)
    field_activated = QtCore.Signal(str)
    task_activated = QtCore.Signal(object)
    label_placed = QtCore.Signal(str, float, float)
    label_placement_cancelled = QtCore.Signal()
    label_selected = QtCore.Signal(str, str)
    label_moved = QtCore.Signal(str, str, float, float)
    first_page_painted = QtCore.Signal(object)
    period_preview_updated = QtCore.Signal(int)
    margin = 12
    gap = 24

    def __init__(self):
        super().__init__()
        self.setObjectName('page_canvas')
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.snapshot = None
        self.page_index = 0
        self.source_links = None
        self.position_markers = None
        self.scale = 3.0
        self.render_acceleration = GlobalDefaultsStore.preview_acceleration_enabled()
        self.reviews, self.selected_id, self.show_marks = {}, None, True
        self.field_regions = None
        self._label_placement = None
        self._label_highlight = None
        self._label_drag = None
        self._label_offset = QtCore.QPointF()
        self._overlay = None
        self.period_patch = None
        self._period_restore = None
        self._period_request = self._period_worker = None
        self._ink_pages = OrderedDict()
        self._label_worker = None
        self.label_position = None
        self._drag_anchor = None
        # Keys contain an epoch, not a page/snapshot: cached pixels never retain
        # old documents or their potentially large trajectory catalogs.
        self.preview_cache = BoundedCache(max_entries=256, max_weight=96 * 1024**2)
        self._generation = 0
        self._first_painted_generation = -1
        self._startup_background = None
        self._page_tokens = []
        self._tiled_pages = set()
        self._next_page_token = 0
        self._job = None
        self._process = PreviewProcess(self)
        self._process.completed.connect(self._completed)
        self._closed = False
        self._rects = OrderedDict()
        self._errors = {}
        self._direction = 1
        self._previous_top = 0
        self._timer = QtCore.QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._launch)
        self.render_jobs = self.cancelled_jobs = self.painted_pages = 0
        self.svg_seconds = self.raster_seconds = 0.0
        self.decode_seconds = self.pack_seconds = self.ipc_seconds = self.receive_seconds = 0.0
        self.packed_bytes = self.reused_pages = 0
        self.setFixedSize(300, 400)

    def page_size(self):
        p = self.snapshot.page_profile
        return round(p.width_mm * self.scale), round(p.height_mm * self.scale)

    def page_rect(self, index):
        width, height = self.page_size()
        return QtCore.QRectF(self.margin, self.margin + index * (height + self.gap), width, height)

    def page_at(self, y):
        if not self.snapshot:
            return 0
        height = self.page_size()[1]
        return max(0, min(len(self.snapshot.pages) - 1,
                          int((y - self.margin) // (height + self.gap))))

    def pages_in_rect(self, rect):
        if not self.snapshot or rect.isEmpty():
            return ()
        return range(self.page_at(rect.top()), self.page_at(rect.bottom()) + 1)

    def viewport_rect(self):
        viewport = self.parentWidget()
        if viewport is None:
            return QtCore.QRectF(self.rect())
        return QtCore.QRectF(QtCore.QRect(self.mapFrom(viewport, QtCore.QPoint()), viewport.size()))

    def clear_document(self):
        self.period_patch = None
        self._period_request = None
        self._period_restore = None
        self._overlay = None
        self._ink_pages.clear()
        self._cancel_render()
        self._generation += 1
        self._page_tokens = []
        self._tiled_pages = set()
        self._rects.clear()
        self._errors.clear()
        self._startup_background = None
        self.snapshot = self.selected_id = None
        if self.position_markers:
            self.position_markers.invalidate()
        self.highlight_image_label(None, None)
        self.cancel_label_interaction()
        self.page_index = 0
        self.setFixedSize(1, 1)
        self.update()

    def load_page(self, snapshot, index, *, startup_image=None):
        if snapshot is not self.snapshot:
            period = self.period_patch
            self.period_patch = None
            self._period_request = None
            self._period_restore = None
            if self._overlay and (snapshot.document_id != self.snapshot.document_id
                                  or self._overlay.index >= len(snapshot.pages)
                                  or snapshot.revision != self._overlay.accepted_revision):
                self._overlay = None
            validate_snapshot(snapshot)
            first = snapshot.pages[0] if snapshot.pages else None
            if startup_image is not None:
                self._startup_background = (first, startup_image)
            elif (self._startup_background and
                  (first is not self._startup_background[0] or not snapshot.exportable)):
                self._startup_background = None
            old = self.snapshot
            comparable = (old is not None and old.document_id == snapshot.document_id
                          and (old.page_profile.width_mm, old.page_profile.height_mm)
                          == (snapshot.page_profile.width_mm, snapshot.page_profile.height_mm)
                          and old.exportable == snapshot.exportable)
            reusable = {id(p): token for p, token in zip(old.pages, self._page_tokens)} if comparable else {}
            tokens, patches = [], []
            for i, page in enumerate(snapshot.pages):
                token = reusable.get(id(page))
                if token is None:
                    if comparable and i < len(old.pages):
                        dirty = changed_bounds(old.pages[i], page)
                        if dirty == ():
                            token = self._page_tokens[i]
                        elif dirty is not None:
                            local = (period if period and period.index == i
                                     and period.revision == snapshot.revision
                                     and period.matches(old.pages[i], page) else None)
                            patches.append((i, self._page_tokens[i], dirty, local))
                    if token is None:
                        self._next_page_token += 1
                        token = self._next_page_token
                tokens.append(token)
            self._page_tokens = tokens
            self._tiled_pages.intersection_update(tokens)
            self._generation += 1
            self._cancel_render()
            self._rects.clear()
            self._errors.clear()
            # Pixel reuse ignores occurrence IDs. Drag preparation must use current hit data.
            self._ink_pages.clear()
        else:
            patches = ()
        self.margin = 24 if any(p.source_layout for p in snapshot.pages) else 12
        self.snapshot, self.page_index = snapshot, index
        self.cancel_label_interaction()
        for i, previous, dirty, patch in patches:
            self._reuse_tiles(i, previous, dirty, patch)
        self._resize_document()
        if self.position_markers:
            self.position_markers.refresh()

    def resize_page(self):
        self.clear_period_preview()
        self._period_restore = None
        if self._overlay and self._overlay.render_key != self._render_key():
            self._overlay = None
        self.cancel_label_interaction()
        self._cancel_render()
        self._rects.clear()
        self._resize_document()

    def _resize_document(self):
        if self.snapshot:
            width, height = self.page_size()
            self.setFixedSize(width + 2 * self.margin,
                              2 * self.margin + len(self.snapshot.pages) * (height + self.gap) - self.gap)
        self.update()
        self._queue()

    def rect_for(self, fragment, page=None):
        if page is None:
            page = self.page_rect(fragment.page_index)
        return self.bounds_rect(fragment.selection_bounds, page)

    def bounds_rect(self, bounds, page):
        p = self.snapshot.page_profile
        x0, y0, x1, y1 = bounds
        return QtCore.QRectF(page.left() + x0 * page.width() / p.width_mm,
                             page.top() + y0 * page.height() / p.height_mm,
                             (x1 - x0) * page.width() / p.width_mm,
                             (y1 - y0) * page.height() / p.height_mm)

    def _geometry(self, index):
        if index not in self._rects:
            if len(self._rects) >= 4:
                self._rects.popitem(last=False)
            page = self.page_rect(index)
            self._rects[index] = tuple((f, self.rect_for(f, page)) for f in self.snapshot.pages[index].fragments)
        self._rects.move_to_end(index)
        return self._rects[index]

    def place_image_label(self, image_id):
        self._label_placement = image_id
        self.setCursor(QtCore.Qt.CursorShape.CrossCursor if image_id else QtCore.Qt.CursorShape.PointingHandCursor)
        if image_id:
            self.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)

    def _update_overlays(self, group_for):
        region = QtGui.QRegion()
        if self.snapshot:
            for index in self.pages_in_rect(self.viewport_rect()):
                bounds = {}
                for fragment, rect in self._geometry(index):
                    group = group_for(fragment)
                    if group is not None:
                        bounds[group] = bounds.get(group, QtCore.QRectF()).united(rect)
                for rect in bounds.values():
                    region |= QtGui.QRegion(rect.adjusted(-5, -5, 5, 5).toAlignedRect())
        if not region.isEmpty():
            self.update(region)

    def set_selected_id(self, occurrence_id):
        previous = self.selected_id
        self.selected_id = occurrence_id
        if previous != occurrence_id:
            changed = {previous, occurrence_id} - {None}
            self._update_overlays(lambda f: f.fragment_id if f.occurrence_id in changed else None)

    def highlight_image_label(self, image_id, label_id):
        previous = self._label_highlight
        self._label_highlight = (image_id, label_id) if image_id and label_id else None
        if previous != self._label_highlight:
            changed = {previous, self._label_highlight} - {None}
            self._update_overlays(lambda f: (f.image_label, f.repeated, f.line_index)
                                  if f.image_label in changed else None)

    def cancel_label_interaction(self):
        if self._label_placement:
            self.place_image_label(None)
            self.label_placement_cancelled.emit()
        if self._label_drag:
            if self._overlay and not self._overlay.accepted:
                self._overlay = None
            self._label_drag = None
            self._label_offset = QtCore.QPointF()
            self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            self.update()

    def _image_rect(self, geometry, image_id, position):
        return min((rect for fragment, rect in geometry if fragment.node_id == image_id
                    and fragment.status in {"image-vector", "image-reference"}),
                   key=lambda rect: (not rect.contains(position), (rect.center() - position).manhattanLength()),
                   default=QtCore.QRectF())

    def _highlight_rect(self, geometry):
        bounds = {}
        for fragment, rect in geometry:
            if fragment.image_label == self._label_highlight:
                key = fragment.repeated, fragment.line_index
                bounds[key] = bounds.get(key, QtCore.QRectF()).united(rect)
        return bounds

    def _spec(self):
        return (*self.page_size(), self.devicePixelRatioF())

    def _render_key(self):
        return (self._spec(), self.scale, self.render_acceleration)

    def set_render_acceleration(self, enabled):
        if enabled != self.render_acceleration:
            self.render_acceleration = enabled
            self._raster_settings_changed()

    def _raster_settings_changed(self):
        self.clear_period_preview()
        self._period_restore = None
        self._overlay = None
        self._ink_pages.clear()
        self._cancel_render()
        self._errors.clear()
        self.update()
        self._queue()

    def _cancel_render(self):
        if self._job:
            self._job.cancelled.set()
            self._process.cancel(self._job.token)

    def event(self, event):
        if event.type() == QtCore.QEvent.Type.ToolTip:
            hint = self.position_markers.tooltip(event.pos()) if self.position_markers else ""
            if not hint and self.field_at(event.pos()):
                hint = "双击填写此字段"
            if hint:
                QtWidgets.QToolTip.showText(event.globalPos(), hint, self)
                return True
        if event.type() == QtCore.QEvent.Type.DevicePixelRatioChange and hasattr(self, '_timer'):
            self._raster_settings_changed()
        return super().event(event)

    def _tiles(self, index, rect, *, force=False):
        width, height, dpr = self._spec()
        page = self.page_rect(index)
        visible = page.intersected(rect)
        if visible.isEmpty():
            return ()
        if (not force and self._page_tokens[index] not in self._tiled_pages
                and math.ceil(width * dpr) * math.ceil(height * dpr) * 4 <= MAX_PAGE_IMAGE):
            return (FULL,)
        left = max(0, int((visible.left() - page.left()) * dpr // TILE))
        top = max(0, int((visible.top() - page.top()) * dpr // TILE))
        right = min(math.ceil(width * dpr / TILE) - 1,
                    math.ceil((visible.right() - page.left()) * dpr / TILE) - 1)
        bottom = min(math.ceil(height * dpr / TILE) - 1,
                     math.ceil((visible.bottom() - page.top()) * dpr / TILE) - 1)
        return tuple((col, row) for row in range(top, bottom + 1) for col in range(left, right + 1))

    def _reuse_tiles(self, index, previous, dirty, patch=None):
        page = self.page_rect(index)
        profile = self.snapshot.page_profile
        sx, sy = page.width() / profile.width_mm, page.height() / profile.height_mm
        left, top, right, bottom = dirty
        # Include antialiasing and the SVG coordinate serialization precision.
        region = QtCore.QRectF(page.left() + left * sx, page.top() + top * sy,
                              (right - left) * sx, (bottom - top) * sy)
        fringe = max(2 / self.devicePixelRatioF(), max(sx, sy) * 1e-5)
        dirty_tiles = set(self._tiles(index, region.adjusted(-fringe, -fringe, fringe, fringe), force=True))
        render_key = self._render_key()
        full = self.preview_cache.get((previous, render_key, FULL))
        if patch and full is not None:
            dpr = self.devicePixelRatioF()
            if not patch.adding:
                original = full.copy(round(patch.box.x() * dpr), round(patch.box.y() * dpr),
                                     patch.image.width(), patch.image.height())
                self._period_restore = replace(patch, image=original, adding=True)
            image = self._composite_period(full, patch, QtCore.QPointF())
            self.preview_cache.put((self._key(index, FULL),), image, image.sizeInBytes() + 128)
            return
        visible = page if full is not None else self.viewport_rect()
        tiles = self._tiles(index, visible, force=True)
        reused = False
        for col, row in tiles:
            tile = (col, row)
            if tile in dirty_tiles and patch is None:
                continue
            if full is not None:
                image = full.copy(col * TILE, row * TILE,
                                  min(TILE, full.width() - col * TILE),
                                  min(TILE, full.height() - row * TILE))
                image.setDevicePixelRatio(self.devicePixelRatioF())
            else:
                image = self.preview_cache.get((previous, render_key, tile))
            if image is not None and not image.isNull():
                if tile in dirty_tiles:
                    image = self._composite_period(image, patch,
                                                   self._tile_rect(index, tile).topLeft() - page.topLeft())
                self.preview_cache.put((self._key(index, tile),), image, image.sizeInBytes() + 128)
                reused = True
        if reused:
            self._tiled_pages.add(self._page_tokens[index])

    @staticmethod
    def _composite_period(image, patch, origin):
        result = image.copy()
        painter = QtGui.QPainter(result)
        painter.drawImage(patch.box.topLeft() - origin, patch.image)
        painter.end()
        return result

    def _ink_key(self, index):
        return self._generation, index, self._render_key()

    def period_preview_revision(self):
        if self.period_patch is not None:
            return self.period_patch.revision
        return self._period_request.revision if self._period_request is not None else None

    def period_preview_wait_ms(self, revision):
        request = self._period_request
        if request is None or request.revision != revision:
            return 0
        return max(0, math.ceil((request.deadline - time.monotonic()) * 1000))

    def preview_period_removal(self, index, occurrence_id, revision):
        self.clear_period_preview()
        key = self._ink_key(index)
        prepared = self._ink_pages.get(key)
        if prepared is not None and prepared.static is not None:
            try:
                self._show_period_patch(prepared.period_patch(revision, occurrence_id))
            except (ValueError, MemoryError, OverflowError):
                pass
            return
        # The edit may arrive just after scrolling, or on a secondary page.
        # Render its small crop independently of the normal page raster queue.
        self._period_request = PeriodRequest(key, index, occurrence_id, revision,
                                             time.monotonic() + .4)
        self._start_period_patch()

    def _start_period_patch(self):
        if self._closed or self._period_worker or self._period_request is None:
            return
        request = self._period_request
        worker = PrepareLabelPage(self.snapshot, request.index, request, self._spec(),
                                  self.render_acceleration, period=(request.revision, request.occurrence_id))
        self._period_worker = worker
        worker.signals.result.connect(self._period_patch_ready)
        QtCore.QThreadPool.globalInstance().start(worker, 1)

    @QtCore.Slot(object, object)
    def _period_patch_ready(self, request, patch):
        self._period_worker = None
        if not self._closed and self._period_request == request:
            self._period_request = None
            if self._ink_key(request.index) == request.page_key:
                self._show_period_patch(patch)
        self._start_period_patch()

    def _show_period_patch(self, patch):
        if patch is not None:
            dirty = patch.box.translated(self.page_rect(patch.index).topLeft())
            if dirty.intersects(self.viewport_rect()):
                self.period_patch = patch
                self.update(dirty.toAlignedRect())
                self.period_preview_updated.emit(patch.revision)

    def preview_period_restore(self, occurrence_id, revision):
        patch = self._period_restore
        if patch and patch.occurrence_id == occurrence_id:
            self._show_period_patch(replace(patch, revision=revision))

    def clear_period_preview(self):
        self._period_request = None
        patch = self.period_patch
        if patch is not None:
            self.period_patch = None
            self.update(patch.box.translated(self.page_rect(patch.index).topLeft()).toAlignedRect())

    def _tile_rect(self, index, tile):
        page = self.page_rect(index)
        if tile == FULL:
            return page
        step = TILE / self.devicePixelRatioF()
        return page.intersected(QtCore.QRectF(page.left() + tile[0] * step, page.top() + tile[1] * step,
                                              step, step))

    def _key(self, index, tile):
        return (self._page_tokens[index], self._render_key(), tile)

    def _tile_bytes(self, tile):
        width, height, dpr = self._spec()
        w, h = math.ceil(width * dpr), math.ceil(height * dpr)
        if tile != FULL:
            w, h = min(TILE, w - tile[0] * TILE), min(TILE, h - tile[1] * TILE)
        return w * h * 4 + 128

    def viewport_ready(self):
        if not self.snapshot:
            return True
        visible = self.viewport_rect()
        return all(self.preview_cache.get(self._key(index, tile)) is not None
                   for index in self.pages_in_rect(visible)
                   if index != 0 or self._startup_background is None
                   for tile in self._tiles(index, visible))

    def viewport_changed(self, *_):
        visible = self.viewport_rect()
        if visible.top() != self._previous_top:
            self._direction = 1 if visible.top() > self._previous_top else -1
            self._previous_top = visible.top()
        indices = tuple(self.pages_in_rect(visible))
        if self._job and self._job.index not in indices:
            adjacent = bool(indices) and min(indices) - 1 <= self._job.index <= max(indices) + 1
            if not adjacent or not self.viewport_ready():
                self._cancel_render()
        self._queue()

    def _queue(self):
        if not self._closed and self.snapshot and not self._timer.isActive():
            self._timer.start(0)

    def _launch(self):
        if self._closed or self._job or not self.snapshot or not self.isVisible():
            return
        render_key = self._render_key()
        visible = self.viewport_rect()
        indices = sorted(self.pages_in_rect(visible), key=lambda i: abs(i - self.page_at(visible.center().y())))
        requests = [(i, visible) for i in indices]
        if indices and self.viewport_ready():
            self._prepare_labels(indices)
        # At most one neighbouring page, in the direction of scrolling. Avoid
        # endlessly swapping two prefetched neighbours under a bounded budget.
        if indices:
            neighbour = (max(indices) + 1) if self._direction > 0 else (min(indices) - 1)
            if 0 <= neighbour < len(self.snapshot.pages):
                page = self.page_rect(neighbour)
                edge = QtCore.QRectF(page.left(), page.top() if self._direction > 0 else page.bottom() - 160,
                                     page.width(), min(160, page.height()))
                protected = tuple(t for i in indices for t in self._tiles(i, visible))
                candidate = self._tiles(neighbour, edge)
                # Prefetch may evict old pages, but never the visible working
                # set. Otherwise two large visible pages and a third neighbour
                # can cause an endless render/evict loop at high zoom.
                if (sum(self._tile_bytes(t) for t in (*protected, *candidate)) <= self.preview_cache.max_weight
                        and len(protected) + len(candidate) <= self.preview_cache.max_entries):
                    requests.append((neighbour, edge))
        for index, rect in requests:
            if index == 0 and self._startup_background is not None:
                continue
            if (index, render_key) in self._errors:
                continue
            tiles = tuple(t for t in self._tiles(index, rect)
                          if self.preview_cache.get(self._key(index, t)) is None)
            if not tiles:
                continue
            tiles = tiles[:32]
            page_id = self._page_tokens[index]
            token, path, cached_bytes = self._process.prepare_path(page_id)
            self._job = RasterWorker(self.snapshot, self._generation, index, page_id, render_key,
                                     tiles, token, path, cached_bytes)
            self.render_jobs += 1
            if cached_bytes:
                self._prepared(self._job.result())
            else:
                self._job.signals.finished.connect(self._prepared)
                QtCore.QThreadPool.globalInstance().start(self._job)
            break

    def _remember_ink_page(self, key, page):
        self._ink_pages[key] = page
        self._ink_pages.move_to_end(key)
        while len(self._ink_pages) > 2:
            self._ink_pages.popitem(last=False)

    def _prepare_labels(self, indices):
        if self._label_worker:
            return
        count = 2 if self._tile_bytes(FULL) <= MAX_PAGE_IMAGE // 2 else 1
        keys = tuple(self._ink_key(i) for i in indices[:count])
        # Protect the visible working set when both pages can be prepared.
        for key in keys:
            if key in self._ink_pages:
                self._ink_pages.move_to_end(key)
        while len(self._ink_pages) > count:
            self._ink_pages.popitem(last=False)
        for key in keys:
            if key in self._ink_pages:
                continue
            index = key[1]
            if not any(f.image_label or (self.snapshot.exportable and f.text == "。")
                       for f in self.snapshot.pages[index].fragments):
                self._remember_ink_page(key, None)
                continue
            job = PrepareLabelPage(self.snapshot, index, key, self._spec(), self.render_acceleration)
            self._label_worker = job
            job.signals.result.connect(self._labels_ready)
            QtCore.QThreadPool.globalInstance().start(job)
            break

    @QtCore.Slot(object, object)
    def _labels_ready(self, key, page):
        self._label_worker = None
        if not self._closed and self.snapshot and key == self._ink_key(key[1]):
            self._remember_ink_page(key, page)
        self._queue()

    def _begin_label_preview(self, index, label):
        key = self._ink_key(index)
        try:
            page = self._ink_pages.get(key)
            if page is None:
                page = LabelPage(self.snapshot, index, self._spec(), self.render_acceleration)
                self._remember_ink_page(key, page)
            layers = page.layers(label)
        except (ValueError, MemoryError, OverflowError):
            return
        if layers:
            tiles = {tile:self.preview_cache.get(self._key(index, tile))
                     for tile in self._tiles(index, self.viewport_rect())}
            if index == 0 and self._startup_background:
                tiles[FULL] = self._startup_background[1]
            self._overlay = DragOverlay(index, self._generation, self._render_key(), *layers,
                                        tiles, QtCore.QPointF())

    def accept_label_move(self, revision):
        if self._overlay:
            self._overlay.accepted = True
            self._overlay.accepted_revision = revision

    @QtCore.Slot(object)
    def _prepared(self, result):
        if not self._closed and self._job and result['token'] == self._job.token and result['packed_bytes']:
            self._process.remember_page(result['page_id'], result['packed_bytes'])
        if (self._closed or result['cancel_event'].is_set() or 'error' in result
                or self._job is None or result['token'] != self._job.token
                or result['generation'] != self._generation or result['render_key'] != self._render_key()):
            self._completed(result)
            return
        self._process.render(result, result['tiles'])

    @QtCore.Slot(object)
    def _completed(self, result):
        if self._job is None or result['token'] != self._job.token:
            return
        result['cancelled'] = result['cancel_event'].is_set()
        self._job = None
        if self._closed:
            return
        if result['cancelled']:
            self.cancelled_jobs += 1
        if (not result['cancelled'] and result['generation'] == self._generation
                and result['render_key'] == self._render_key()):
            index = result['index']
            if 'error' in result:
                self._errors[index, result['render_key']] = result['error']
            else:
                for tile, image in result['images']:
                    self.preview_cache.put((self._key(index, tile),), image, image.sizeInBytes() + 128)
            self.svg_seconds += result['svg_seconds']
            self.raster_seconds += result['raster_seconds']
            self.pack_seconds += result['pack_seconds']
            self.decode_seconds += result['decode_seconds']
            self.ipc_seconds += result['ipc_seconds']
            self.receive_seconds += result['receive_seconds']
            self.packed_bytes += result['packed_bytes']
            self.reused_pages += result['page_reused']
            if 'error' in result:
                self.update(self.page_rect(index).toAlignedRect())
            else:
                for tile, _ in result['images']:
                    self.update(self._tile_rect(index, tile).toAlignedRect())
        self._queue()

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        dirty = QtCore.QRectF(event.rect())
        from ..studio_tokens import colors

        theme = colors(self.palette())
        painter.fillRect(event.rect(), QtGui.QColor(theme["canvas"]))
        if not self.snapshot:
            return
        dpr = self.devicePixelRatioF()
        first_painted = False
        for index in self.pages_in_rect(dirty):
            page = self.page_rect(index)
            if not page.adjusted(-3, -3, 4, 4).intersects(dirty):
                continue
            self.painted_pages += 1
            painter.fillRect(page.translated(3, 3), QtGui.QColor(0, 16, 38, 48))
            painter.fillRect(page, QtCore.Qt.GlobalColor.white)
            if origin := self.snapshot.pages[index].source_layout:
                painter.setPen(QtGui.QColor(theme['text']))
                painter.drawText(QtCore.QRectF(page.left(),page.top()-20,page.width(),18),
                                 QtCore.Qt.AlignmentFlag.AlignLeft,f'第 {index+1} 页 · 来源版式：{origin}')
            painted = False
            overlay = self._overlay
            if overlay and overlay.index != index:
                overlay = None
            if overlay and overlay.generation != self._generation:
                ready = all(self.preview_cache.get(self._key(index, tile)) is not None
                            for tile in self._tiles(index, self.viewport_rect()))
                if ((index, self._render_key()) in self._errors or ready
                        or (index == 0 and self._startup_background)):
                    self._overlay = overlay = None
            if index == 0 and self._startup_background is not None:
                painter.save()
                painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
                painter.drawImage(page, self._startup_background[1])
                painter.restore()
                painted = True
            else:
                for tile in self._tiles(index, dirty):
                    image = self.preview_cache.get(self._key(index, tile))
                    if image is None and overlay and overlay.generation != self._generation:
                        image = overlay.tiles.get(tile)
                    if image is not None:
                        x, y = (0, 0) if tile == FULL else (tile[0] * TILE / dpr, tile[1] * TILE / dpr)
                        painter.drawImage(QtCore.QPointF(page.left() + x, page.top() + y), image)
                        painted = True
            if not painted:
                painter.setPen(QtGui.QColor('#64748b'))
                message = self._errors.get((index, self._render_key()), f'正在绘制第 {index + 1} 页…')
                painter.drawText(page, QtCore.Qt.AlignmentFlag.AlignCenter, message)
            elif index == 0 and self._first_painted_generation != self._generation:
                first_painted = not page.intersected(dirty).intersected(self.viewport_rect()).isEmpty()
            if painted and overlay:
                origin = page.topLeft() + overlay.box.topLeft()
                painter.save()
                painter.setClipRect(page)
                painter.drawImage(origin, overlay.clean)
                painter.drawImage(origin + overlay.offset, overlay.ink)
                painter.restore()
            period = self.period_patch
            if painted and period and period.index == index:
                painter.drawImage(page.topLeft() + period.box.topLeft(), period.image)
            if self.source_links and self.isEnabled():
                self.source_links.paint(painter, index)
            reviews = self.reviews if self.show_marks else {}
            geometry = tuple((fragment, self.rect_for(fragment, page))
                             for fragment in self.snapshot.pages[index].fragments
                             if (fragment.status in ('missing', 'failed', 'unsupported')
                                 or fragment.occurrence_id == self.selected_id
                                 or fragment.asset_id in reviews
                                 or (self._label_highlight and fragment.image_label == self._label_highlight)))
            if self._label_highlight:
                for highlight in self._highlight_rect(geometry).values():
                    highlight.translate(overlay.offset if overlay and overlay.generation == self._generation
                                        else self._label_offset)
                    painter.setPen(QtGui.QPen(QtGui.QColor("#1558bd"), 2))
                    painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
                    painter.drawRect(highlight.adjusted(-3, -3, 3, 3))
            for fragment, rect in geometry:
                if not rect.adjusted(-3, -3, 3, 3).intersects(dirty):
                    continue
                record = reviews.get(fragment.asset_id)
                if record:
                    color = QtGui.QColor(COLORS[record.rating]); color.setAlpha(30)
                    painter.fillRect(rect, color)
                    painter.setPen(QtGui.QPen(QtGui.QColor(COLORS[record.rating]), 2))
                    painter.drawLine(rect.bottomLeft(), rect.bottomRight())
                if fragment.status in ('missing', 'failed', 'unsupported'):
                    painter.setPen(QtGui.QColor('#b43d3d'))
                    font = painter.font(); font.setPixelSize(max(9, round(rect.height() * .55)))
                    painter.setFont(font)
                    painter.drawText(rect, QtCore.Qt.AlignmentFlag.AlignCenter, fragment.text)
                if fragment.occurrence_id == self.selected_id:
                    painter.setPen(QtGui.QPen(QtGui.QColor('#3c6bd9'), 2))
                    painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
                    painter.drawRect(rect.adjusted(-2, -2, 2, 2))
            if painted and self.isEnabled() and self.field_regions:
                active_field = getattr(self, "active_field_id", None)
                for field_id, rect, empty in self.field_regions(index, page):
                    if active_field:
                        painter.save()
                        selected = field_id == active_field
                        painter.setPen(QtGui.QPen(QtGui.QColor("#2563eb" if selected else "#94a3b8"), 2 if selected else 1))
                        painter.setBrush(QtGui.QColor(37, 99, 235, 36 if selected else 10))
                        painter.drawRect(rect)
                        painter.restore()
                    if empty and rect.height() >= 12 and rect.width() >= 44:
                        painter.save()
                        painter.setPen(QtGui.QColor("#425c73"))
                        hint = "双击填写" if rect.width() >= painter.fontMetrics().horizontalAdvance("双击填写")+4 else "未填写"
                        painter.drawText(rect, QtCore.Qt.AlignmentFlag.AlignCenter, hint)
                        painter.restore()
            if self.position_markers:
                self.position_markers.paint(painter, index, page)
        painter.end()
        if first_painted:
            self._first_painted_generation = self._generation
            self.first_page_painted.emit(self.snapshot)
        self._queue()

    def mousePressEvent(self, event):
        if not self.snapshot or not self.isEnabled():
            return
        position = event.position()
        index = self.page_at(position.y())
        geometry = self._geometry(index)
        if event.button() == QtCore.Qt.MouseButton.LeftButton and self._label_placement:
            image_id = self._label_placement
            rect = self._image_rect(geometry, image_id, position)
            self.cancel_label_interaction()
            if rect.contains(position):
                self.label_placed.emit(image_id, 100 * (position.x() - rect.left()) / rect.width(),
                                       100 * (position.y() - rect.top()) / rect.height())
            return
        if not self.page_rect(index).contains(position):
            return
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            for fragment, rect in reversed(geometry):
                if fragment.image_label and rect.adjusted(-3, -3, 3, 3).contains(position):
                    image_id, label_id = fragment.image_label
                    image_rect = self._image_rect(geometry, image_id, position)
                    if not image_rect.isEmpty():
                        self._overlay = None
                        self.label_selected.emit(image_id, label_id)
                        self._label_drag = (image_id, label_id, image_rect, position)
                        self._drag_anchor = self.label_position(label_id) if self.label_position else None
                        self._begin_label_preview(index, fragment.image_label)
                        self.setCursor(QtCore.Qt.CursorShape.ClosedHandCursor)
                        return
        for fragment, rect in geometry:
            if fragment.status not in ('space', 'line-break') and rect.contains(position):
                self.selected.emit(fragment)
                if event.button() == QtCore.Qt.MouseButton.LeftButton and fragment.status in {
                    'task-checked', 'task-unchecked'
                }:
                    self.task_activated.emit(fragment)
                return
        if self.source_links and event.button() == QtCore.Qt.MouseButton.LeftButton:
            self.source_links.select_whitespace(index, position)

    def field_at(self, point):
        if self.snapshot and self.isEnabled() and self.field_regions and not self._label_placement:
            index = self.page_at(point.y())
            for field_id, rect, _ in self.field_regions(index, self.page_rect(index)):
                if rect.contains(point):
                    return field_id
        return None

    def mouseDoubleClickEvent(self, event):
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            field_id = self.field_at(event.position())
            if field_id:
                self.field_activated.emit(field_id)
                return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event):
        if self._label_drag:
            old = self._label_offset
            self._label_offset = self._drag_delta(event.position())
            if self._overlay:
                overlay = self._overlay
                overlay.offset = self._label_offset
                area = overlay.box.translated(self.page_rect(overlay.index).topLeft())
                for rect in self._highlight_rect(self._geometry(overlay.index)).values():
                    area = area.united(rect)
                self.update(area.translated(old).united(area.translated(overlay.offset))
                            .adjusted(-5,-5,5,5).toAlignedRect())
            else:
                self.update()
        else:
            super().mouseMoveEvent(event)

    def _drag_delta(self, position):
        _, _, rect, start = self._label_drag
        delta = position - start
        if self._drag_anchor:
            x,y = self._drag_anchor
            return QtCore.QPointF(max(-x,min(100-x,delta.x()*100/rect.width()))*rect.width()/100,
                                  max(-y,min(100-y,delta.y()*100/rect.height()))*rect.height()/100)
        return delta

    def mouseReleaseEvent(self, event):
        if not self._label_drag or event.button() != QtCore.Qt.MouseButton.LeftButton:
            return super().mouseReleaseEvent(event)
        image_id, label_id, rect, start = self._label_drag
        delta = self._drag_delta(event.position())
        if self._overlay:
            self._overlay.offset = delta
        if self.isEnabled() and (event.position()-start).manhattanLength() >= QtWidgets.QApplication.startDragDistance():
            self.label_moved.emit(image_id, label_id, 100 * delta.x() / rect.width(), 100 * delta.y() / rect.height())
        self.cancel_label_interaction()

    def keyPressEvent(self, event):
        if event.key() == QtCore.Qt.Key.Key_Escape and (self._label_placement or self._label_drag):
            self.cancel_label_interaction()
            event.accept()
        else:
            super().keyPressEvent(event)

    def statistics(self):
        return {'raster_cache': self.preview_cache.statistics(), 'render_jobs': self.render_jobs,
                'cancelled_jobs': self.cancelled_jobs, 'painted_pages': self.painted_pages,
                'svg_seconds': self.svg_seconds, 'raster_seconds': self.raster_seconds,
                'decode_seconds': self.decode_seconds, 'pack_seconds': self.pack_seconds,
                'ipc_seconds': self.ipc_seconds, 'receive_seconds': self.receive_seconds,
                'packed_bytes': self.packed_bytes, 'reused_pages': self.reused_pages}

    def stop_rendering(self):
        self._closed = True
        self._timer.stop()
        self._cancel_render()
        self._process.close()
