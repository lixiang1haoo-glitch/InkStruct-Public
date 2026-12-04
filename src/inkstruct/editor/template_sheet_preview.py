"""Full-size paper preview; originals are optional and remain local to this computer."""

import base64
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets as W
from PIL import Image

from ..document.template_authoring import read_image_bytes, decode_reference_image
from .template_pdf_process import import_pdf


def source_key(page):
    return page.layout_id + ":" + page.background.sha256


def source_settings():
    return QtCore.QSettings(
        QtCore.QSettings.defaultFormat(), QtCore.QSettings.UserScope, "InkStruct", "TemplatePreview"
    )


def local_sources():
    try:
        data = json.loads(source_settings().value("originals", "{}"))
        return data if isinstance(data, dict) else {}
    except (ValueError, TypeError):
        return {}


def remember_sources(sources):
    if sources:
        data = local_sources()
        data.update(sources)
        source_settings().setValue(
            "originals", json.dumps(dict(list(data.items())[-512:]), ensure_ascii=False)
        )


def render_original(source, page_number, size):
    path, digest = source
    if page_number is not None:
        result = import_pdf(
            dict(action="preview_page", path=path, index=page_number - 1, sha256=digest, size=size)
        )
        image = QtGui.QImage.fromData(base64.b64decode(result["preview"]))
    else:
        raw = read_image_bytes(Path(path))
        if sha256(raw).hexdigest() != digest:
            raise ValueError("图片已更改")
        img = decode_reference_image(raw)
        img.thumbnail(size, Image.Resampling.LANCZOS)
        image = QtGui.QImage(
            img.tobytes(), img.width, img.height, QtGui.QImage.Format_RGBA8888
        ).copy()
    return image


class SheetPreview(W.QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumSize(140, 180)
        self.setSizePolicy(W.QSizePolicy.Expanding, W.QSizePolicy.Expanding)
        self.setAccessibleName("所选版式的纸张预览")
        self.page = None
        self.paper = (210, 297)
        self.frame_size = self.paper
        self.source = None
        self.image = QtGui.QImage()
        self.detail = QtGui.QImage()
        self.tried = None
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.job = None
        self.delay = QtCore.QTimer(self, interval=140, singleShot=True)
        self.delay.timeout.connect(self.request)
        self.poll = QtCore.QTimer(self, interval=50)
        self.poll.timeout.connect(self.collect)
        self.closed = False

    def set_page(self, page, paper, frame_size, source):
        changed = page is not self.page or source != self.source
        resized = paper != self.paper or frame_size != self.frame_size
        if not changed and not resized:
            return
        self.page, self.paper, self.frame_size, self.source = page, paper, frame_size, source
        if changed:
            self.detail = QtGui.QImage()
            self.tried = None
            self.image = (
                QtGui.QImage.fromData(page.background.png_bytes())
                if page and page.background
                else QtGui.QImage()
            )
        self.update()
        self.delay.start()

    def paper_rect(self):
        w, h = self.paper
        scale = min(max(1, self.width() - 16) / w, max(1, self.height() - 16) / h)
        return QtCore.QRectF(
            (self.width() - w * scale) / 2, (self.height() - h * scale) / 2, w * scale, h * scale
        )

    def target(self):
        if not self.page or not self.source or self.image.isNull():
            return None
        r = self.paper_rect()
        dpr = self.devicePixelRatioF()
        width, height = max(1, round(r.width() * dpr)), max(1, round(r.height() * dpr))
        scale = min(1, 8192 / max(width, height), (16_000_000 / (width * height)) ** 0.5)
        size = max(1, int(width * scale)), max(1, int(height * scale))
        if self.image.width() >= size[0] and self.image.height() >= size[1]:
            return None
        return self.page.layout_id, size

    def request(self):
        target = self.target()
        if self.closed or self.job or not target or target == self.tried:
            return
        self.tried = target
        self.job = self.pool.submit(render_original, self.source, self.page.source_page, target[1])
        self.job_key = target
        self.poll.start()

    def collect(self):
        if not self.job.done():
            return
        self.poll.stop()
        job, self.job = self.job, None
        try:
            image = job.result()
        except (OSError, ValueError, TypeError):
            image = QtGui.QImage()
        if self.target() == self.job_key and not image.isNull():
            self.detail = image
            self.update()
        self.request()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.delay.start()

    def event(self, event):
        result = super().event(event)
        if event.type() == QtCore.QEvent.DevicePixelRatioChange and hasattr(self, "delay"):
            self.update()
            self.delay.start()
        return result

    def paintEvent(self, event):
        if not self.page:
            return
        painter = QtGui.QPainter(self)
        rect = self.paper_rect()
        painter.fillRect(rect, QtCore.Qt.white)
        painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
        image = self.detail if not self.detail.isNull() else self.image
        if not image.isNull():
            painter.drawImage(rect, image)
        painter.translate(rect.topLeft())
        painter.scale(rect.width() / self.frame_size[0], rect.height() / self.frame_size[1])
        for frame in self.page.frames:
            pen = QtGui.QPen(QtGui.QColor("#0873ce" if frame.role == "body" else "#ac5200"))
            pen.setCosmetic(True)
            painter.setPen(pen)
            r = frame.region
            painter.drawRect(QtCore.QRectF(r.x_mm, r.y_mm, r.width_mm, r.height_mm))
        painter.end()

    def shutdown(self):
        self.closed = True
        self.delay.stop()
        self.poll.stop()
        self.pool.shutdown(wait=False, cancel_futures=True)
