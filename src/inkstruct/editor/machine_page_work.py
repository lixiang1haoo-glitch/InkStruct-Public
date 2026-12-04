"""Bounded, latest-request-only calculations for the plotter sidebar."""

from collections import OrderedDict
from dataclasses import dataclass
from math import dist

from PySide6 import QtCore

from ..plotter.export import route_page
from ..plotter.physical import PaperRegistration, position_page
from ..plotter.write_session import ProgressFile


class PageWork:
    """Only the GUI timer reads results. Workers receive immutable page data."""

    def __init__(self, parent, executor):
        self.executor = executor
        self.cache = OrderedDict()
        self.timer = QtCore.QTimer(parent)
        self.timer.setInterval(20)
        self.timer.timeout.connect(self.poll)
        self.pending = self.future = None
        self.key = None

    def cancel(self):
        self.timer.stop()
        if self.future is not None:
            self.future.cancel()
        self.pending = self.future = None
        self.key = None

    def request(self, key, function, args, ready, failed, *, immediate=False):
        if key == self.key and (self.pending is not None or self.future is not None):
            return
        self.cancel()
        if key in self.cache:
            self.cache.move_to_end(key)
            ready(self.cache[key])
            return
        self.key, self.ready, self.failed = key, ready, failed
        if immediate:
            try:
                value = function(*args)
            except Exception as error:
                failed(error)
            else:
                self.store(value)
        else:
            self.pending = function, args
            self.timer.start()

    def store(self, value):
        self.cache[self.key] = value
        if len(self.cache) > 8:
            self.cache.popitem(last=False)
        self.ready(value)

    def poll(self):
        if self.pending is not None:
            function, args = self.pending
            self.pending = None
            self.future = self.executor.submit(function, *args)
        if self.future is None or not self.future.done():
            return
        self.timer.stop()
        future, self.future = self.future, None
        try:
            result = future.result()
        except Exception as error:
            self.failed(error)
        else:
            self.store(result)


def prepare_page(folder, document_id, page, background_id, device_id):
    journal = (ProgressFile.for_page(folder, document_id, page, background_id, device_id)
               if device_id and page.strokes else None)
    routed = route_page(page, optimize=True).page if page.strokes else page
    return journal, routed


@dataclass(frozen=True)
class PageTiming:
    # Command distance for ETA, excluding the approach to the first remaining stroke.
    remaining: tuple[float, ...]
    # Length of pen-down ink in paper millimetres, in the chosen stroke order.
    remaining_ink: tuple[float, ...]


def measure_page(routed, job):
    page = job or position_page(routed, PaperRegistration((0, 0)))
    remaining = [0.] * (len(page.strokes) + 1)
    paper_ink = [0.] * len(remaining)
    for i in reversed(range(len(page.strokes))):
        points = page.strokes[i].points
        gap = dist(points[-1], page.strokes[i + 1].points[0]) if i + 1 < len(page.strokes) else 0.
        ink = sum(dist(a, b) for a, b in zip(points, points[1:]))
        remaining[i] = ink + gap + remaining[i + 1]
        path = routed.strokes[i].points
        paper_ink[i] = paper_ink[i + 1] + sum(dist(a, b) for a, b in zip(path, path[1:]))
    return PageTiming(tuple(remaining), tuple(paper_ink))
