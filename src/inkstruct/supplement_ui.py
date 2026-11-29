"""Prepare a font-specific recording list on a worker before creating a capture task."""

from threading import Event

from PySide6 import QtCore, QtWidgets


class SupplementPlan(QtWidgets.QWidget):
    changed = QtCore.Signal()

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.entries = ()
        self.source = ""
        self.writer = ""
        self.job = None
        self.cancel = Event()
        self.path = QtWidgets.QLineEdit()
        self.path.setReadOnly(True)
        self.path.setPlaceholderText("选择要改善的 .inkfont 文件")
        pick = QtWidgets.QPushButton("选择字体包…")
        pick.clicked.connect(self.pick)
        self.count = QtWidgets.QSpinBox()
        self.count.setRange(1, 6866)
        self.count.setValue(50)
        self.count.setSuffix(" 字")
        self.compute = QtWidgets.QPushButton("生成补录字表")
        self.compute.clicked.connect(self.start)
        self.note = QtWidgets.QLabel()
        self.note.setWordWrap(True)
        form = QtWidgets.QFormLayout(self)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.path, 1)
        row.addWidget(pick)
        form.addRow("已有字体", row)
        form.addRow("补录数量", self.count)
        form.addRow(self.compute)
        form.addRow(self.note)
        self.count.valueChanged.connect(self.invalidate)
        self.path.textChanged.connect(self.invalidate)
        self.invalidate()

    def pick(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "选择要补录的字体", "", "字体包 (*.inkfont)")
        if path:
            self.path.setText(path)

    def invalidate(self, *_):
        self.cancel.set()
        self.entries = ()
        self.source = ""
        self.compute.setEnabled(bool(self.owner.writer and self.path.text() and self.job is None))
        self.note.setText("按常用字频和可补齐的部件推荐，跳过该作者已录的汉字。")
        self.changed.emit()

    def start(self):
        from .fonts.core import FontPackage
        from .fonts.ui import Job
        from .recommended_capture import RecordingStage, remaining_entries
        from .v634.recommend import catalog, recommend

        self.invalidate()
        writer = self.owner.writer
        path, count = self.path.text(), self.count.value()
        self.cancel = Event()
        stop = self.cancel.is_set
        capture, repo = self.owner.catalog, self.owner.owner.structures

        def work(_):
            font = FontPackage(path, verify_all=False)
            author = font.manifest.get("writer_alias")
            if author and author != "未注明" and author != writer:
                raise ValueError(f"此包的书写者是 {author}，请在任务上方选择同一位书写者。")
            all_entries = tuple((c, 1, i) for i, c in enumerate(catalog()))
            missing = remaining_entries(
                capture, writer, RecordingStage("supplement", all_entries), repo, stop
            )
            recorded = catalog().keys() - {c for c, _, _ in missing}
            return recommend(font, count, recorded, stop), font.manifest["release_id"]

        self.compute.setEnabled(False)
        self.note.setText("正在核对字体包、已有样本和部件缺口…")
        self.job = Job(work)
        self.job.signals.completed.connect(self.finished, QtCore.Qt.ConnectionType.QueuedConnection)
        self.job.signals.failed.connect(self.failed, QtCore.Qt.ConnectionType.QueuedConnection)
        QtCore.QThreadPool.globalInstance().start(self.job)

    @QtCore.Slot(object)
    def finished(self, result):
        self.job = None
        if self.cancel.is_set():
            self.invalidate()
            return
        chars, release = result
        self.entries = tuple((c, 1, i) for i, c in enumerate(chars))
        self.source = "font-supplement:6.3.4:" + release
        self.note.setText(
            f"推荐补录 {len(chars)} 字。完成后，用同一作者的样本重新生成字体包。"
            if chars
            else "当前范围没有可补录的缺口。"
        )
        self.compute.setEnabled(True)
        self.changed.emit()

    @QtCore.Slot(str)
    def failed(self, error):
        self.job = None
        self.invalidate() if self.cancel.is_set() else self.note.setText(error)
        self.compute.setEnabled(bool(self.owner.writer and self.path.text()))
