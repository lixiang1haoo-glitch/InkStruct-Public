"""Current-document inspector. Curve drafts never invalidate the main preview."""
from dataclasses import replace

from PySide6 import QtCore, QtWidgets

from ..curve_graph import CurveGraph
from ..studio_style import DisclosureButton
from ..document.han_variation import BaselineCurve, NATURAL
from ..natural_curve_dialog import InkSpecimen, PRESETS
from ..studio_tokens import HEIGHT, PADDING
from .studio_workspace import heading


class SettingsRow(QtWidgets.QPushButton):
    """One tab stop for the title, live value and document-level settings action."""

    def __init__(self, title):
        super().__init__()
        self.setAccessibleName(f"当前文档 · {title}设置")
        self.setProperty("inkRole", "choice")
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        layout = QtWidgets.QGridLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setVerticalSpacing(2)
        name = heading(QtWidgets.QLabel(title))
        self.summary = QtWidgets.QLabel()
        self.summary.setProperty("inkRole", "hint")
        action = QtWidgets.QLabel("设置…")
        for label in (name, self.summary, action):
            label.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        layout.addWidget(name, 0, 0)
        layout.addWidget(self.summary, 1, 0)
        layout.addWidget(action, 0, 1, 2, 1, QtCore.Qt.AlignRight)
        layout.setColumnStretch(0, 1)

    def sizeHint(self):
        return self.layout().sizeHint()

    def set_summary(self, text):
        self.summary.setText(text)
        self.setAccessibleDescription(text)


class DocumentPanel(QtWidgets.QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.identity = self.ink = self.ink_key = None
        self.dragging = False
        self.column = column = QtWidgets.QVBoxLayout(self)
        column.setSpacing(8)
        margin = PADDING["panel"]
        column.setContentsMargins(margin, margin, margin, margin)
        resources = owner.template_content_panel
        section = heading(QtWidgets.QLabel("字体与纸张"))
        section.setProperty("inkRole", "sectionTitle")
        column.addWidget(section)
        for name, picker in (("手写字体", resources.font_picker), ("纸张模板", resources.template_picker)):
            label = QtWidgets.QLabel(name)
            label.setBuddy(picker)
            picker.setMaximumWidth(16777215)
            picker.setMinimumHeight(HEIGHT["control"])
            row = QtWidgets.QHBoxLayout()
            row.addWidget(label, 1)
            if picker is resources.template_picker:
                owner.template_fit_button.setProperty("inkRole", "link")
                owner.template_fit_button.setAccessibleName("查看当前纸张模板适配报告")
                row.addWidget(owner.template_fit_button)
            column.addLayout(row)
            column.addWidget(picker)
        self.size_info = QtWidgets.QLabel()
        self.size_info.setProperty("inkRole", "hint")
        self.size_info.setWordWrap(True)
        column.addWidget(self.size_info)
        column.addSpacing(6)
        self.enabled = QtWidgets.QCheckBox("自然书写")
        self.enabled.clicked.connect(self.enable)
        column.addWidget(self.enabled)
        self.presets = QtWidgets.QComboBox()
        self.presets.setAccessibleName("当前文档书写曲线")
        self.presets.addItem("沿用旧版逐字变化", None)
        for key, title in PRESETS.items():
            self.presets.addItem(title, key)
        self.presets.activated.connect(self.select_preset)
        column.addWidget(self.presets)
        self.graph = CurveGraph()
        self.graph.edited.connect(self.change_points)
        self.graph.setToolTip("拖动控制点，松开后应用于当前文档。方向键微调，可用 Ctrl+Z 撤销。")
        column.addWidget(self.graph)
        self.parameters = QtWidgets.QWidget()
        grid = QtWidgets.QGridLayout(self.parameters)
        grid.setContentsMargins(0, 0, 0, 0)
        self.sliders = {}
        self.readouts = {}
        for row, (key, title, maximum) in enumerate((
            ("tilt", "整行高差", 100), ("amplitude", "局部起伏", 16),
        )):
            slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
            slider.setRange(0, maximum * 10)
            slider.setSingleStep(5)
            slider.setPageStep(20)
            slider.setAccessibleName(title + "（占字高百分比）")
            slider.setToolTip("按字高的百分比调整。横线纸和自由正文分别记住整行高差。")
            slider.sliderPressed.connect(self.begin_drag)
            slider.valueChanged.connect(lambda value, field=key: self.change_parameter(field, value))
            slider.sliderReleased.connect(self.finish_drag)
            self.sliders[key] = slider
            name = QtWidgets.QLabel(title)
            name.setBuddy(slider)
            readout = self.readouts[key] = QtWidgets.QLabel()
            readout.setMinimumWidth(readout.fontMetrics().horizontalAdvance("100.0%"))
            readout.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
            grid.addWidget(name, row, 0)
            grid.addWidget(slider, row, 1)
            grid.addWidget(readout, row, 2)
        column.addWidget(self.parameters)
        self.protect = QtWidgets.QCheckBox("自动避让邻行和边界")
        self.protect.clicked.connect(lambda on: self.commit(replace(self.curve, protect=on)))
        column.addWidget(self.protect)
        column.addSpacing(6)
        section = heading(QtWidgets.QLabel("当前文档"))
        section.setProperty("inkRole", "sectionTitle")
        column.addWidget(section)
        self.rows = {}
        for title, key in (("正文与段落", "body"), ("公式与符号", "math")):
            button = self.rows[key] = SettingsRow(title)
            button.clicked.connect(lambda checked=False, category=key: self.settings(category))
            column.addWidget(button)
        extra = self.extra = DisclosureButton("文档资源与字段")
        extra.setProperty("inkRole", "choice")
        extra.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        extra.toggled.connect(resources.setVisible)
        resources.hide()
        column.addWidget(extra)
        column.addWidget(resources)
        column.addStretch()
        # Sync with existing document-switch, undo and settings refreshes.
        resources.timer.timeout.connect(self.refresh)
        self.refresh()

    def settings(self, category):
        from ..settings_dialog import open_settings

        host = getattr(self.owner, "settings_host", None)
        open_settings(self.owner, getattr(host, "collector", None), host,
                      category=category, scope="document")
        self.refresh()

    def enable(self, on):
        self.refresh()
        variation = self.owner.flow.han_variation
        if on and variation.schema_version == NATURAL and not variation.baseline_curve:
            variation = replace(variation, baseline_curve=BaselineCurve())
        self.apply(replace(variation, enabled=on))

    def select_preset(self, index):
        key = self.presets.itemData(index)
        if key == "custom":
            return
        self.commit(BaselineCurve(preset=key, amplitude=.12 if key == "bold" else .05,
                                  protect=self.curve.protect) if key else None)

    def commit(self, curve):
        self.apply(replace(self.owner.flow.han_variation, schema_version=NATURAL, baseline_curve=curve))

    def apply(self, variation):
        w = self.owner
        if (not w.editor.composing and not w.source_error and self.identity == self.current_key()
                and variation != w.flow.han_variation):
            w.apply_document_edit((), target_flow=replace(w.flow, han_variation=variation))
        self.identity = None
        self.refresh()

    def current_key(self):
        w = self.owner
        return (w.source_session, w.run_path, w.flow.han_variation, w.flow.template, w.page,
                w.mode, w.style.em_mm, w.flow.paragraph_align, w.flow.grid_align, w.flow.math)

    def refresh(self):
        key = self.current_key()
        if key == self.identity or self.dragging:
            return
        self.identity = key
        session, path, variation, template, page, mode, em, align, grid_align, math = key
        paper = template or page
        self.size_info.setText(f"{paper.width_mm:g} × {paper.height_mm:g} mm")
        self.owner.template_fit_button.setVisible(bool(template) and mode == "markdown")
        frames = [f for layout in getattr(template, "effective_layouts", ())
                  if layout.layout_id in (*template.start_pages, *template.effective_loop)
                  for f in layout.frames if f.role == "body"]
        self.ruled = bool(frames) and all(f.paper_grid is not None for f in frames)
        cells = self.ruled and all(f.paper_grid.columns for f in frames)
        alignment = {"left": "左对齐", "right": "右对齐", "center": "居中", "justify": "两端对齐"}
        body = alignment[grid_align if cells else align] if mode == "markdown" else "纯文本"
        self.rows["body"].set_summary(f"{em:g} mm · {body}")
        self.rows["math"].set_summary(f"{math.em_mm:g} mm · 独立公式{alignment[math.display_align]}")
        self.enabled.setChecked(variation.enabled)
        self.curve = variation.baseline_curve or BaselineCurve()
        index = self.presets.findData("custom")
        if index >= 0:
            self.presets.removeItem(index)
        if self.curve.points:
            self.presets.addItem("自定义 · " + PRESETS[self.curve.preset], "custom")
        chosen = "custom" if self.curve.points else self.curve.preset
        self.presets.setCurrentIndex(self.presets.findData(chosen) if variation.baseline_curve else 0)
        self.presets.setVisible(variation.enabled and not cells)
        active = bool(variation.enabled and variation.baseline_curve and not cells)
        self.graph.setVisible(active)
        self.parameters.setVisible(active)
        for key, slider in self.sliders.items():
            value = getattr(self.curve, self.field_name(key))
            with QtCore.QSignalBlocker(slider):
                slider.setValue(round(1000 * value))
            self.readouts[key].setText(f"{value:.1%}")
        self.protect.setVisible(active)
        self.protect.setChecked(self.curve.protect)
        ink_key = (session, path, replace(variation, baseline_curve=None))
        if self.ink is not None and (not active or ink_key != self.ink_key):
            self.ink.hide()
            self.column.removeWidget(self.ink)
            self.ink.deleteLater()
            self.ink = None
        if not active:
            return
        if self.ink is None:
            self.ink_key = ink_key
            self.ink = InkSpecimen(self.owner.resolver, variation, path, False)
            self.ink.loaded.connect(self.redraw)
            self.column.insertWidget(self.column.indexOf(self.graph) + 1, self.ink)
        self.redraw()

    def redraw(self):
        if self.ink is None:
            return
        self.ink.refresh(self.curve, self.ruled)
        graph = self.graph
        graph.show_curve(self.curve, self.ink.positions, self.ink.seed, self.ruled, self.ink.width_fraction)
        if not self.curve.points:
            graph.show_curve(replace(self.curve, points=graph.initial_points()), self.ink.positions,
                             self.ink.seed, self.ruled, self.ink.width_fraction)
        for handle in graph.handles:
            handle.installEventFilter(self)

    def field_name(self, key):
        return "ruled_tilt" if self.ruled and key == "tilt" else key

    def begin_drag(self):
        self.dragging = True

    def finish_drag(self):
        self.dragging = False
        self.commit(self.curve)

    def change_parameter(self, key, value):
        fraction = value / 1000
        self.readouts[key].setText(f"{fraction:.1%}")
        self.change(**{self.field_name(key): fraction})

    def change_points(self, points):
        self.change(points=points)

    def change(self, **fields):
        self.curve = replace(self.curve, **fields)
        if self.dragging:
            self.redraw()
        else:
            self.commit(self.curve)

    def eventFilter(self, obj, event):
        kind = QtCore.QEvent.Type
        if event.type() == kind.MouseButtonPress and event.button() == QtCore.Qt.MouseButton.LeftButton:
            self.begin_drag()
        elif self.dragging and event.type() == kind.MouseButtonRelease:
            self.finish_drag()
        elif self.dragging and event.type() == kind.UngrabMouse:
            self.dragging = False
            self.identity = None
            self.refresh()
        return False
