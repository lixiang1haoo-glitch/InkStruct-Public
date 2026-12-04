"""One cancellable model operation for the entire application."""

from threading import Event
from time import monotonic
from PySide6 import QtCore as C


class Task(C.QThread):
    status = C.Signal(str)

    def __init__(self, operation, parent):
        super().__init__(parent)
        self.operation = operation
        self.cancelled = Event()
        self.error = ""
        self.result = None
        self.sent = 0

    def progress(self, message):
        now = monotonic()
        if now - self.sent > 0.18:
            self.sent = now
            self.status.emit(message)

    def run(self):
        try:
            self.result = self.operation(self.progress, self.cancelled.is_set)
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__


class Tasks(C.QObject):
    changed = C.Signal()
    done = C.Signal(str, object)

    def __init__(self, parent):
        super().__init__(parent)
        self.worker = None
        self.kind = self.message = ""

    def start(self, kind, operation):
        if self.worker:
            raise ValueError("请先完成或取消当前模型操作")
        self.kind = self.message = kind
        self.worker = Task(operation, self)
        self.worker.status.connect(self.update_status)
        self.worker.finished.connect(self.finish)
        self.worker.start()
        self.changed.emit()

    def update_status(self, message):
        self.message = message
        self.changed.emit()

    def finish(self):
        task = self.worker
        self.worker = None
        self.message = task.error or (
            "已暂停或取消" if task.cancelled.is_set() else self.kind + "完成"
        )
        result = task.result
        kind = self.kind
        task.deleteLater()
        self.changed.emit()
        if not task.error and not task.cancelled.is_set():
            self.done.emit(kind, result)

    def stop(self):
        if self.worker:
            self.worker.cancelled.set()
            self.update_status("正在结束当前操作…")
