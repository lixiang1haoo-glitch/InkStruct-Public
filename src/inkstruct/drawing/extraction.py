from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
from PySide6.QtSvg import QSvgRenderer

from .inference import probe_devices, estimate, generate, history, presets, recommend
from ..global_defaults import GlobalDefaultsStore


class Extraction(W.QDialog):
    def __init__(self, page, layer):
        super().__init__(page)
        self.page, self.layer = page, layer
        self.store, self.tasks = page.store, page.tasks
        self.result = None
        self.setWindowTitle("图片提线")
        self.resize(720, 540)
        layout = W.QVBoxLayout(self)
        pair = W.QHBoxLayout()
        layout.addLayout(pair, 1)
        self.before = W.QLabel()
        self.after = W.QLabel("提线后在这里对照原图")
        for label in (self.before, self.after):
            label.setAlignment(C.Qt.AlignCenter)
            pair.addWidget(label, 1)
        pix = G.QPixmap()
        pix.loadFromData(layer.data)
        self.source_size = pix.width(), pix.height()
        self.before.setPixmap(pix.scaled(320, 295, C.Qt.KeepAspectRatio, C.Qt.SmoothTransformation))
        form = W.QFormLayout()
        layout.addLayout(form)
        self.gpu, self.preset = W.QComboBox(), W.QComboBox()
        self.preset.addItems(["快速", "质量"])
        self.settings = GlobalDefaultsStore.make_settings()
        self.preset.setCurrentIndex(int(self.settings.value("drawing/preset", 0)) % 2)
        self.time = W.QLabel()
        self.instruction = W.QLineEdit()
        self.instruction.setPlaceholderText("例如：保留人物和手边的果枝，简化背景和高光")
        form.addRow("计算显卡", self.gpu)
        form.addRow("档位", self.preset)
        form.addRow("预计耗时", self.time)
        form.addRow("提线要求", self.instruction)
        self.status = W.QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        row = W.QHBoxLayout()
        layout.addLayout(row)
        self.start = W.QPushButton("开始提线")
        self.accept_result = W.QPushButton("添加为单线图层")
        self.cancel = W.QPushButton("关闭")
        for button in (self.start, self.accept_result, self.cancel):
            row.addWidget(button)
        self.start.clicked.connect(self.run)
        self.accept_result.clicked.connect(self.accept)
        self.cancel.clicked.connect(self.reject)
        self.tasks.changed.connect(self.refresh)
        self.tasks.done.connect(self.finished_task)
        self.gpu.currentIndexChanged.connect(self.update_estimate)
        self.preset.currentIndexChanged.connect(self.update_estimate)
        self.tasks.start("检测显卡", lambda p, s: probe_devices(self.store))
        self.refresh()

    def refresh(self):
        busy = bool(self.tasks.worker)
        self.gpu.setEnabled(not busy)
        self.preset.setEnabled(not busy)
        self.start.setEnabled(not busy and self.gpu.count() > 0)
        self.accept_result.setEnabled(not busy and self.result is not None)
        self.cancel.setText("取消提线" if self.tasks.kind == "提线" and busy else "关闭")
        self.status.setText(self.tasks.message)

    def finished_task(self, kind, value):
        if kind == "检测显卡":
            recommended = recommend(value, history(self.store.workspace))
            self.gpu.addItem("自动推荐 · " + recommended[1], recommended)
            for index, gpu in enumerate(value, 1):
                self.gpu.addItem(gpu[1], gpu)
                if self.settings.value("drawing/gpu", "") == gpu[1]:
                    self.gpu.setCurrentIndex(index)
            self.update_estimate()
        if kind == "提线":
            self.result = value
            image = G.QImage(320, 295, G.QImage.Format_ARGB32)
            image.fill(C.Qt.white)
            renderer = QSvgRenderer(str(value))
            painter = G.QPainter(image)
            size = renderer.defaultSize().scaled(320, 295, C.Qt.KeepAspectRatio)
            renderer.render(
                painter,
                C.QRectF(
                    (320 - size.width()) / 2, (295 - size.height()) / 2, size.width(), size.height()
                ),
            )
            painter.end()
            self.after.setPixmap(G.QPixmap.fromImage(image))
        self.refresh()

    def update_estimate(self, *_):
        gpu = self.gpu.currentData()
        if not gpu:
            return
        options = presets(gpu[1], gpu[2])
        records = history(self.store.workspace)
        for n, (size, baseline) in enumerate(options):
            duration, _ = estimate(gpu[1], size, *self.source_size, baseline, records)
            label = ("快速", "质量")[n] + f" · {size} px"
            if duration:
                label += f" · 约 {round(duration)} 秒"
            self.preset.setItemText(n, label)
        side, prior = options[self.preset.currentIndex()]
        seconds, basis = estimate(
            gpu[1], side, *self.source_size, prior, history(self.store.workspace)
        )
        text = (
            f"约 {max(1, round(seconds))} 秒 · {basis}" if seconds else basis + "，首次完成后显示"
        )
        self.time.setText(f"长边 {side} px   ·   {text}。首次加载可能更久。")

    def run(self):
        gpu = self.gpu.currentData()
        self.settings.setValue("drawing/gpu", gpu[1] if self.gpu.currentIndex() else "")
        self.settings.setValue("drawing/preset", self.preset.currentIndex())
        side = presets(gpu[1], gpu[2])[self.preset.currentIndex()][0]
        prompt = self.instruction.text()
        self.result = None
        self.after.setText("正在提线…")
        self.tasks.start(
            "提线", lambda p, s: generate(self.store, self.layer.data, gpu, side, prompt, p, s)
        )

    def reject(self):
        if self.tasks.worker and self.tasks.kind == "提线":
            self.tasks.stop()
        super().reject()
