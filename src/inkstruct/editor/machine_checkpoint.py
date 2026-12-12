"""Review only strokes whose completion the controller could not confirm."""

from PySide6 import QtCore, QtWidgets

from ..settings_pages import label
from .plot_task_preview import PlotTaskPreview


class CheckpointDialog(QtWidgets.QDialog):
    def __init__(self, parent, page, done, through, orientation, preview_details):
        super().__init__(parent)
        self.setWindowTitle("核对断点")
        self.resize(630, 525)
        self.total = len(page.strokes)
        self.start = None
        self.preview_details = preview_details
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        angle = "旋转 180°" if orientation == 180 else "原方向 0°"
        self.heading = label(f"第 {page.index + 1} 页 · {angle} · 共 {self.total:,} 笔")
        self.heading.setProperty("inkRole", "title")
        layout.addWidget(self.heading)
        self.instruction = label("")
        layout.addWidget(self.instruction)
        self.preview = PlotTaskPreview(page, self, highlight="#087ada")
        self.preview.setMinimumHeight(135)
        self.preview.setAccessibleName("断点预览，蓝色标记当前笔")
        if orientation == 180:
            self.preview.rotate(180)
        layout.addWidget(self.preview, 1)
        self.review = QtWidgets.QWidget()
        controls = QtWidgets.QVBoxLayout(self.review)
        controls.setContentsMargins(0, 0, 0, 0)
        self.ordinal = QtWidgets.QSpinBox()
        self.ordinal.setAccessibleName("待核对笔序")
        self.ordinal.setRange(done + 1, through)
        self.ordinal.setPrefix("第 ")
        self.ordinal.setSuffix(" 笔")
        self.ordinal.valueChanged.connect(self.inspect)
        if through > done + 1:
            row = QtWidgets.QHBoxLayout()
            row.addWidget(label(f"第 {done + 1:,} 至 {through:,} 笔待核对。请选中第一笔未写完的笔画，"
                                "若全部完整，请选中最后一笔。"), 1)
            row.addWidget(self.ordinal)
            controls.addLayout(row)
        else:
            self.ordinal.setParent(self.review)
            self.ordinal.hide()
        choices = QtWidgets.QHBoxLayout()
        self.rewrite = self.button("未写完，预览当前笔", lambda: self.choose(self.ordinal.value() - 1))
        self.advance = self.button("", lambda: self.choose(self.ordinal.value()))
        choices.addWidget(self.rewrite)
        choices.addWidget(self.advance)
        controls.addLayout(choices)
        layout.addWidget(self.review)
        self.details = label("")
        layout.addWidget(self.details)
        self.use_area = QtWidgets.QCheckBox("我已核实上述区域，仅本次书写使用")
        layout.addWidget(self.use_area)
        actions = QtWidgets.QHBoxLayout()
        self.back = self.button("重新核对", self.reset_choice)
        actions.addWidget(self.back)
        actions.addStretch()
        self.cancel = self.button("取消", self.reject)
        actions.addWidget(self.cancel)
        self.confirm = self.button("确认并续写", self.accept)
        self.confirm.setProperty("inkRole", "primary")
        actions.addWidget(self.confirm)
        layout.addLayout(actions)
        self.reset_choice()
        parent.shutting_down.connect(self.reject)

    @staticmethod
    def button(text, action):
        button = QtWidgets.QPushButton(text)
        button.setAutoDefault(False)
        button.setMinimumHeight(34)
        button.clicked.connect(action)
        return button

    def showEvent(self, event):
        super().showEvent(event)
        self.zoom_to_stroke()

    def zoom_to_stroke(self):
        item = self.preview.strokes[self.preview.selected][0]
        box = item.path().boundingRect().adjusted(-10, -5, 10, 5)
        self.preview.fitInView(box, QtCore.Qt.AspectRatioMode.KeepAspectRatio)
        self.preview.pad_scene()
        self.preview.set_follow(True)

    def inspect(self, ordinal):
        self.preview.select(ordinal)
        self.instruction.setText(f"请核对纸面上的第 {ordinal:,} 笔。蓝色标出的这一笔写完整了吗？")
        self.advance.setText("已写完，核对本页" if ordinal == self.total else "已写完，预览下一笔")

    def reset_choice(self):
        self.start = None
        self.review.show()
        self.back.hide()
        self.details.hide()
        self.use_area.setChecked(False)
        self.use_area.hide()
        self.confirm.hide()
        self.inspect(self.ordinal.value())
        self.cancel.setFocus()

    def choose(self, start):
        self.start = start
        self.review.hide()
        self.back.show()
        self.details.show()
        if start == self.total:
            self.instruction.setText("已核对到最后一笔，请确认本页全部写完。")
            self.details.setText("仅更新本页书写记录，笔架停在当前位置。")
            self.confirm.setText("确认本页已写完")
        else:
            try:
                text, self.mapping, self.area = self.preview_details(start)
            except (ValueError, OSError) as error:
                self.start = None
                self.details.setText(str(error))
                self.instruction.setText("暂时无法续写，请取消后重新核对。")
                return
            self.instruction.setText(f"从蓝色标出的第 {start + 1:,} 笔写到第 {self.total:,} 笔，"
                                     f"共 {self.total - start:,} 笔。此前的笔画保持原样。")
            self.preview.select(start + 1)
            self.details.setText(text)
            self.use_area.setVisible(self.area is not None)
            self.confirm.setText("确认并续写")
        self.zoom_to_stroke()
        self.confirm.show()
        self.cancel.setFocus()
