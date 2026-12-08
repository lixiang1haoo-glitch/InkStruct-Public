"""Read projects on a worker and apply their results on the GUI thread."""

from PySide6 import QtCore, QtWidgets


class FileReadSignals(QtCore.QObject):
    finished = QtCore.Signal(object, object)


class FileRead(QtCore.QRunnable):
    def __init__(self, path, read):
        super().__init__()
        self.path, self.read = path, read
        self.signals = FileReadSignals()

    def run(self):
        try:
            result = self.read(self.path)
        except Exception as error:
            self.signals.finished.emit(None, str(error) or type(error).__name__)
        else:
            self.signals.finished.emit(result, None)


class ProjectOpen(QtCore.QObject):
    def __init__(self, owner):
        super().__init__(owner)
        self.worker = self.dialog = self.apply = self.fail = None

    def start(self, path, read, apply, fail):
        if self.worker is not None:
            return False
        dialog = QtWidgets.QProgressDialog(f"正在打开 {path.name}…", "取消", 0, 0, self.parent())
        dialog.setWindowTitle("正在打开文件")
        dialog.setWindowModality(QtCore.Qt.WindowModality.WindowModal)
        dialog.setMinimumDuration(0)
        dialog.canceled.connect(self.cancel)
        self.dialog, self.apply, self.fail = dialog, apply, fail
        self.worker = FileRead(path, read)
        self.worker.signals.finished.connect(self.finished)
        dialog.show()
        QtCore.QThreadPool.globalInstance().start(self.worker)
        return True

    def cancel(self):
        self.apply = self.fail = None
        if self.dialog is not None:
            self.dialog.hide()

    @QtCore.Slot(object, object)
    def finished(self, result, error):
        self.worker = None
        dialog, self.dialog = self.dialog, None
        apply, fail = self.apply, self.fail
        self.apply = self.fail = None
        dialog.hide()
        dialog.deleteLater()
        if apply is None:
            return
        if error is not None:
            fail(error)
        else:
            apply(result)
