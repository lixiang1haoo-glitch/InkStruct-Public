"""Real handwriting specimens and an editable draft of the document's baseline curve."""
from dataclasses import replace
from itertools import chain, cycle, islice
from pathlib import Path
from statistics import median

from PySide6 import QtCore, QtGui, QtWidgets

from .studio_style import DisclosureButton
from .assets.glyph_provider import is_han
from .assets.resolver import AssetResolver
from .curve_graph import CurveGraph
from .document.editing import SourceSession
from .document.flow_template import FlowTemplate, PageLayout, PaperGrid, TextFrame
from .document.han_variation import BaselineCurve
from .document.markdown import parse_markdown
from .document.schema import PageProfile, StyleProfile
from .document.styles import FlowStyle
from .document.template import Region
from .layout.baseline_curve import apply_baseline_curve, line_seed, requested_profile
from .layout.blocks import layout_markdown
from .fonts.preview_candidates import PreviewFontError
from .settings_pages import label


PRESETS = {"natural": "自然起伏", "wave": "规律波浪", "bold": "明显波浪"}
SAMPLE_ROWS = ("先将仪器放在水平桌面上", "每次测量后记录实验数据")


def curve_title(curve):
    if curve is None:
        return "旧版逐字变化"
    return ("自定义 · " if curve.points else "") + PRESETS[curve.preset]


def specimen_text(has_character, available):
    if all(has_character(c) for c in "".join(SAMPLE_ROWS)):
        return "\n".join(SAMPLE_ROWS)
    chars = list(islice((c for c in available if is_han(c)), 20))
    if not chars:
        return ""
    text = "".join(islice(cycle(chars), 20))
    return text[:10] + "\n" + text[10:]


def specimen_from_font(path, expected_identity, seed):
    from .fonts.core import cached_font
    from .fonts.identity import release_identity

    font = cached_font(path)
    identity = release_identity(font.identity)
    if expected_identity and identity != expected_identity:
        raise ValueError("字体文件版本已变化，请在排版中重新核对字体。")
    source = specimen_text(font.pools.get, font.pools)
    return AssetResolver(embedded=font.glyphs(set(source) - {"\n"}), seed=seed, font_identity=identity), source


class InkSpecimen(QtWidgets.QWidget):
    """Cache neutral layout per paper; change only the baseline while editing."""
    loaded = QtCore.Signal()

    def __init__(self, resolver, variation, font_path, defaults):
        super().__init__()
        self.setMinimumHeight(115)
        self.setAccessibleName("当前排版字体的实时试写")
        self.variation = variation
        self.neutral = {}
        self.snapshot = None
        self.error = ""
        self.positions = tuple(i / 9 for i in range(10))
        self.width_fraction = 1.
        self.limited = False
        self.seed = variation.seed
        self.rails = ()
        self.job = None
        # A blank document may not have loaded any Han glyphs yet. Load just the
        # sample characters from its font, without blocking interaction with the curve.
        if font_path and Path(font_path).suffix.lower() == ".inkfont":
            from .fonts.ui import Job

            expected = None if defaults or resolver is None else resolver.font_identity
            seed = resolver.seed if resolver else 0
            self.job = Job(lambda _: specimen_from_font(font_path, expected, seed))
            self.job.signals.completed.connect(self.set_source)
            self.job.signals.failed.connect(self.failed)
            self.error = "正在读取试写笔迹…"
            QtCore.QThreadPool.globalInstance().start(self.job)
        else:
            source = ""
            if resolver:
                available = chain(resolver.pools, resolver.indexed.pools if resolver.indexed else ())
                source = specimen_text(resolver.candidate_index, available)
            self.set_source((resolver.copy_choices() if resolver else None, source))

    @QtCore.Slot(object)
    def set_source(self, result):
        self.resolver, source = result
        session = SourceSession(document_id="natural-curve-preview")
        session.apply(0, 0, source, inserted_ids=(str(i) for i in range(len(source))))
        self.document = parse_markdown(session, dialect="plain-text")
        self.error = "" if source else "选择含汉字笔迹的字体后，这里会显示试写。"
        self.loaded.emit()

    @QtCore.Slot(str)
    def failed(self, message):
        self.error = f"试写字体暂不可用。{message}"
        self.update()

    def refresh(self, curve, ruled):
        if not self.error:
            try:
                self.render_specimen(curve, ruled)
            except (ValueError, OSError, KeyError, PreviewFontError) as exc:
                self.snapshot = None
                self.error = f"试写预览暂不可用。{exc}"
        self.update()

    def render_specimen(self, curve, ruled):
        area = Region("body", 3, 3, 67, 27)
        grid = PaperGrid(7, 24, 3) if ruled else None
        self.rails = tuple(area.y_mm + y for y in grid.baselines()) if grid else ()
        if ruled not in self.neutral:
            frame = TextFrame("body", "试写正文", area, paper_grid=grid)
            layout = PageLayout("sample", "试写纸", (frame,))
            paper = FlowTemplate(kind="custom", width_mm=73, height_mm=33,
                                 layouts=(layout,), loop_pages=("sample",))
            variation = replace(self.variation, enabled=True, baseline_strength=0, baseline_curve=None)
            flow = FlowStyle(template=paper, content_mode="plain-text", han_variation=variation)
            original = layout_markdown(self.document, self.resolver, page=PageProfile(73, 33, 3),
                                       style=StyleProfile(6, 8.5, .29), flow=flow)
            strokes = [(op.occurrence_id, op.width_mm, QtGui.QPolygonF([
                QtCore.QPointF(x, y) for x, y in op.points])) for op in original.pages[0].paint_ops]
            self.neutral[ruled] = original, flow, strokes
        original, flow, self.strokes = self.neutral[ruled]
        active_flow = replace(flow, han_variation=replace(self.variation, enabled=True, baseline_curve=curve))
        self.snapshot = apply_baseline_curve(original, self.document, active_flow)
        actual = {f.occurrence_id: f.baseline_mm for f in self.snapshot.pages[0].fragments}
        self.shifts = {f.occurrence_id: actual[f.occurrence_id] - f.baseline_mm
                       for f in original.pages[0].fragments}
        glyphs = [f for f in original.pages[0].fragments if f.asset_id and not f.text.isspace()]
        if glyphs:
            first = glyphs[0]
            row = [f for f in glyphs if f.line_index == first.line_index and f.ink_bounds]
            xs = [f.x_mm + f.advance_mm / 2 for f in row]
            if len(xs) > 1 and xs[-1] > xs[0]:
                self.positions = tuple((x - xs[0]) / (xs[-1] - xs[0]) for x in xs)
                self.width_fraction = min(1., (xs[-1] - xs[0]) / area.width_mm)
                self.seed = line_seed(self.variation.seed, first.occurrence_id)
                drift, local = requested_profile(self.positions, curve, self.seed, ruled=ruled,
                                                 width_fraction=self.width_fraction)
                height = median(f.ink_bounds[3] - f.ink_bounds[1] for f in row)
                self.limited = curve.protect and any(
                    abs(self.shifts[f.occurrence_id] - height * (a + b)) > .005
                    for f, a, b in zip(row, drift, local))

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.fillRect(self.rect(), QtGui.QColor("white"))
        painter.setPen(QtGui.QColor("#20242a"))
        if self.error or self.snapshot is None:
            painter.drawText(self.rect().adjusted(10, 2, -10, -2),
                             QtCore.Qt.AlignmentFlag.AlignCenter | QtCore.Qt.TextFlag.TextWordWrap,
                             self.error or "正在排版试写…")
            return
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        page = self.snapshot.pages[0]
        # Frame both rows closely, including unprotected excursions.
        bounds = [f.ink_bounds for f in page.fragments if f.ink_bounds]
        x1 = 2
        x2 = max((b[2] for b in bounds), default=70) + 2
        y1 = min((b[1] for b in bounds), default=3) - 2
        y2 = max((b[3] for b in bounds), default=24) + 2
        # Fixed paper scale keeps vertical movement visible when comparing settings.
        x2 = max(68, x2)
        y1, y2 = min(1, y1), max(23, y2)
        scale = min((self.width() - 12) / (x2 - x1), (self.height() - 8) / (y2 - y1))
        painter.translate((self.width() - scale * (x2 - x1)) / 2, (self.height() - scale * (y2 - y1)) / 2)
        painter.scale(scale, scale)
        painter.translate(-x1, -y1)
        painter.setPen(QtGui.QPen(QtGui.QColor("#ccd4dd"), .12))
        for y in self.rails:
            painter.drawLine(QtCore.QLineF(x1, y, x2, y))
        previous_y, current_width = 0., None
        for glyph, width, polygon in self.strokes:
            y = self.shifts.get(glyph, 0.)
            if y != previous_y:
                painter.translate(0, y - previous_y)
                previous_y = y
            if width != current_width:
                painter.setPen(QtGui.QPen(QtGui.QColor("#20242a"), width,
                                         QtCore.Qt.PenStyle.SolidLine, QtCore.Qt.PenCapStyle.RoundCap,
                                         QtCore.Qt.PenJoinStyle.RoundJoin))
                current_width = width
            if len(polygon) == 1:
                painter.drawPoint(polygon[0])
            else:
                painter.drawPolyline(polygon)


class CurveDialog(QtWidgets.QDialog):
    def __init__(self, parent, resolver, variation, ruled=False, *, font_path=None, defaults=False):
        super().__init__(parent)
        self.setWindowTitle("自然书写曲线")
        self.setSizeGripEnabled(True)
        self.curve = variation.baseline_curve or BaselineCurve()
        self.drafts = {}
        self.resize(620, 515)
        root = QtWidgets.QVBoxLayout(self)
        top = QtWidgets.QHBoxLayout()
        self.preset = QtWidgets.QComboBox()
        self.preset.setAccessibleName("曲线预设")
        self.preset.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToContents)
        for key, title in PRESETS.items():
            self.preset.addItem(title, key)
        initial = self.curve.preset
        if self.curve.points:
            initial = self.add_custom(self.curve)
        else:
            self.drafts[initial] = self.curve
        self.preset.setCurrentIndex(self.preset.findData(initial))
        top.addWidget(QtWidgets.QLabel("曲线预设"))
        top.addWidget(self.preset)
        self.edit = QtWidgets.QPushButton("自定义曲线…")
        top.addWidget(self.edit)
        top.addStretch()
        self.paper = QtWidgets.QComboBox()
        self.paper.setAccessibleName("预览纸型")
        self.paper.addItem("空白纸", False)
        self.paper.addItem("横线纸", True)
        self.paper.setCurrentIndex(int(ruled))
        top.addWidget(QtWidgets.QLabel("预览纸型"))
        top.addWidget(self.paper)
        root.addLayout(top)
        root.addWidget(QtWidgets.QLabel("试写样稿"))
        self.ink = InkSpecimen(resolver, variation, font_path, defaults)
        root.addWidget(self.ink, 2)
        root.addWidget(label("第一行 · 虚线是整行倾向，实线是局部起伏"))
        self.graph = CurveGraph()
        root.addWidget(self.graph, 1)
        self.instructions = label("拖动圆点调整高低和位置。也可以用 Tab 选点、方向键微调。")
        root.addWidget(self.instructions)
        self.parameters = DisclosureButton("微调参数")
        self.parameters.setProperty("inkRole", "compact")
        root.addWidget(self.parameters, 0, QtCore.Qt.AlignmentFlag.AlignLeft)
        self.details = QtWidgets.QWidget()
        form = QtWidgets.QGridLayout(self.details)
        form.setContentsMargins(0, 0, 0, 0)
        self.amp = self.spin("局部起伏幅度", 0, 16, .5, " % 字高")
        self.span = self.spin("局部起伏跨度", 2, 9, .5, " 字")
        self.tilt = self.spin("整行首尾高差", 0, 100, 1, " % 字高")
        self.direction = QtWidgets.QComboBox()
        self.direction.setAccessibleName("整行倾向")
        for key, title in (("auto", "自然变化"), ("up", "向右上扬"), ("down", "向右下沉")):
            self.direction.addItem(title, key)
        for index, field in enumerate((self.amp, self.span, self.tilt, self.direction)):
            row, col = divmod(index, 2)
            caption = QtWidgets.QLabel(field.accessibleName())
            caption.setBuddy(field)
            form.addWidget(caption, row, col * 2)
            form.addWidget(field, row, col * 2 + 1)
        self.details.hide()
        root.addWidget(self.details)
        self.protect = QtWidgets.QCheckBox("自动避让邻行和边界")
        self.protect.setToolTip("开启时，空间不足的行会减小起伏。关闭后按设定曲线移动笔迹。")
        root.addWidget(self.protect)
        self.limit_note = label("试写第一行的上下空间有限，已自动调整实际起伏。")
        root.addWidget(self.limit_note)
        actions = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok |
                                             QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        actions.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).setText("使用此曲线")
        actions.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).setProperty("inkRole", "primary")
        actions.button(QtWidgets.QDialogButtonBox.StandardButton.Cancel).setText("取消")
        actions.accepted.connect(self.accept)
        actions.rejected.connect(self.reject)
        root.addWidget(actions)
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.redraw)
        self.ink.loaded.connect(self.redraw)
        self.edit.clicked.connect(self.edit_custom)
        self.graph.edited.connect(self.change_points)
        self.parameters.toggled.connect(self.details.setVisible)
        self.preset.currentIndexChanged.connect(self.pick_preset)
        self.paper.currentIndexChanged.connect(self.load_controls)
        self.protect.toggled.connect(lambda on: self.change(protect=on))
        self.direction.currentIndexChanged.connect(lambda: self.change(direction=self.direction.currentData()))
        self.amp.valueChanged.connect(lambda value: self.change(amplitude=value / 100))
        self.span.valueChanged.connect(lambda value: self.change(span=value))
        self.tilt.valueChanged.connect(self.change_tilt)
        self.load_controls()
        self.redraw()

    @staticmethod
    def spin(title, low, high, step, unit):
        field = QtWidgets.QDoubleSpinBox()
        field.setAccessibleName(title)
        field.setRange(low, high)
        field.setDecimals(1)
        field.setSingleStep(step)
        field.setSuffix(unit)
        return field

    def add_custom(self, curve):
        key = "custom-" + curve.preset
        self.drafts[key] = curve
        if self.preset.findData(key) < 0:
            self.preset.addItem(curve_title(curve), key)
        return key

    def pick_preset(self):
        key = self.preset.currentData()
        if key in self.drafts:
            self.curve = replace(self.drafts[key], protect=self.curve.protect)
        else:
            self.curve = BaselineCurve(preset=key, amplitude=.12 if key == "bold" else .05,
                                       protect=self.curve.protect)
        self.load_controls()

    def edit_custom(self):
        self.redraw()
        key = "custom-" + self.curve.preset
        if key not in self.drafts:
            self.add_custom(replace(self.curve, points=self.graph.initial_points()))
        self.preset.setCurrentIndex(self.preset.findData(key))

    def load_controls(self):
        curve = self.curve
        with (QtCore.QSignalBlocker(self.amp), QtCore.QSignalBlocker(self.span),
              QtCore.QSignalBlocker(self.tilt), QtCore.QSignalBlocker(self.direction),
              QtCore.QSignalBlocker(self.protect)):
            self.amp.setValue(curve.amplitude * 100)
            self.span.setValue(curve.span)
            self.tilt.setValue((curve.ruled_tilt if self.paper.currentData() else curve.tilt) * 100)
            self.direction.setCurrentIndex(self.direction.findData(curve.direction))
            self.protect.setChecked(curve.protect)
        self.edit.setVisible(not curve.points)
        self.instructions.setVisible(bool(curve.points))
        self.timer.start(0)

    def change_tilt(self, value):
        field = "ruled_tilt" if self.paper.currentData() else "tilt"
        self.change(**{field: value / 100})

    def change_points(self, points):
        self.change(points=points)

    def change(self, **fields):
        self.curve = replace(self.curve, **fields)
        self.drafts[self.preset.currentData()] = self.curve
        self.timer.start(0)

    def redraw(self):
        self.timer.stop()
        ruled = self.paper.currentData()
        self.ink.refresh(self.curve, ruled)
        self.limit_note.setVisible(self.ink.limited and not self.ink.error)
        self.graph.show_curve(self.curve, self.ink.positions, self.ink.seed, ruled, self.ink.width_fraction)
