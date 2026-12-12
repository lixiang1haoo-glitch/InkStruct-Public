"""Local paper marks and single-sheet registration."""
from dataclasses import asdict, dataclass
from pathlib import Path
from uuid import UUID

from PySide6 import QtCore, QtGui, QtSvg, QtWidgets

from ..document.flow_template import FlowTemplate
from ..document.schema import digest
from ..document.template import PageTemplate
from ..drawing.paper import DrawingPaper
from ..plotter.page_orientation import ParityOrientation, has_double_loop, preview_registration
from ..plotter.profiles import PageAlignment
from ..sample_preview import InkViewport, SampleView
from ..settings_pages import label
from ..resource_catalog import TemplateStore


def template_family(template, snapshot):
    if isinstance(template, DrawingPaper):
        return template.family
    if getattr(template, 'revision', None):
        return template.revision.template_id
    local = getattr(template, 'family_id', '')
    return str(UUID(hex=local)) if local else getattr(snapshot, "document_id", None)


def page_context(template, snapshot=None, index=0, *, layout=None):
    if isinstance(template, DrawingPaper):
        return template.sheet_key, (template.width, template.height), None, template.name
    if isinstance(template, FlowTemplate):
        source = layout or template.layout(index)
        size = template.width_mm, template.height_mm
        family = template_family(template, snapshot)
        frames = [(frame.frame_id, frame.role, frame.order, frame.field_id, frame.region.bounds,
                   asdict(frame.paper_grid) if frame.paper_grid else None) for frame in source.frames]
        key = digest([family, source.layout_id, size, template.offset_x_mm, template.offset_y_mm,
                      source.source_size_mm, source.source_sha256, source.source_page,
                      source.background.sha256 if source.background else None, frames,
                      [(rule.points, rule.width_mm) for rule in source.rules]])
        title = f"PDF 第 {source.source_page} 页" if source.source_page else source.label
        legacy = template.paper_origin(source)
        return key, size, PageAlignment(legacy.a) if legacy else None, title
    if isinstance(template, PageTemplate):
        face = template.first if index == 0 else template.continuation
        size = template.width_mm, template.height_mm
        role = '首页' if index == 0 else '续页'
        return digest([template_family(template, snapshot), role, size, asdict(face),
                       template.offset_x_mm, template.offset_y_mm]), size, None, role
    paper = snapshot.page_profile
    size = paper.width_mm, paper.height_mm
    page = snapshot.pages[index]
    return digest([snapshot.document_id, page.source_layout, asdict(paper),
                   page.background.sha256 if page.background else None]), size, None, page.source_layout or "普通页面"


@dataclass(frozen=True)
class FixturePlacement:
    alignment: PageAlignment
    position: tuple
    source: str


def layout_picture(template, face):
    """The measured paper background (or its template geometry) in paper coordinates."""
    if face.background:
        return QtGui.QImage.fromData(face.background.png_bytes())
    from ..document.template_authoring import geometry_preview
    identifier = face.layout_id if isinstance(template, FlowTemplate) else (
        "first" if face is template.first else "continuation")
    renderer = QtSvg.QSvgRenderer(geometry_preview(template, identifier).encode())
    width, height = template.width_mm, template.height_mm
    scale = 960 / max(width, height)
    image = QtGui.QImage(max(1, round(width * scale)), max(1, round(height * scale)),
                         QtGui.QImage.Format.Format_RGB32)
    image.fill(QtCore.Qt.GlobalColor.white)
    with QtGui.QPainter(image) as painter:
        renderer.render(painter)
    return image


def measured_paper_picture(workspace, key, family, template, snapshot, index):
    """Match a paper by the measured geometry key, including for older local records."""
    if len(key) != 64 or any(c not in "0123456789abcdef" for c in key):
        raise ValueError("版式记录标识无效。")
    if index is not None and snapshot.pages[index].background:
        return QtGui.QImage.fromData(snapshot.pages[index].background.png_bytes())

    def matching_face(candidate):
        if isinstance(candidate, FlowTemplate):
            return next((face for face in candidate.effective_layouts
                         if page_context(candidate, snapshot, layout=face)[0] == key), None)
        if isinstance(candidate, PageTemplate):
            return next((face for i, face in enumerate((candidate.first, candidate.continuation))
                         if page_context(candidate, snapshot, i)[0] == key), None)

    if isinstance(template, (FlowTemplate, PageTemplate)):
        face = matching_face(template)
        if face is not None:
            return layout_picture(template, face)
    if family.startswith("drawing-paper:"):
        return QtGui.QImage()
    cache = Path(workspace) / "plotter-paper-previews" / (key + ".png")
    if cache.is_file():
        image = QtGui.QImage(str(cache))
        if not image.isNull():
            return image
    store = TemplateStore(Path(workspace) / "templates")
    for item in store.entries():
        if item.get("revision", {}).get("template_id", family) != family:
            continue
        try:
            candidate = store.read(item)
            if template_family(candidate, snapshot) == family:
                face = matching_face(candidate)
                if face is not None:
                    return layout_picture(candidate, face)
        except (ValueError, OSError):
            continue
    return QtGui.QImage()


def cache_measured_paper(workspace, key, template, index):
    if not isinstance(template, (FlowTemplate, PageTemplate)):
        return
    directory = Path(workspace) / "plotter-paper-previews"
    path = directory / (key + ".png")
    if path.exists():
        return
    face = (template.layout(index) if isinstance(template, FlowTemplate)
            else template.first if index == 0 else template.continuation)
    image = layout_picture(template, face).scaled(960, 960, QtCore.Qt.KeepAspectRatio,
                                                  QtCore.Qt.SmoothTransformation)
    directory.mkdir(exist_ok=True)
    file = QtCore.QSaveFile(str(path))
    if file.open(QtCore.QIODevice.WriteOnly) and image.save(file, "PNG"):
        file.commit()


class AlignmentCanvas(InkViewport):
    picked = QtCore.Signal(float, float)

    def __init__(self, size, backdrop, *, page=None, paths=()):
        view = SampleView()
        super().__init__(view)
        view.bounds = QtCore.QRectF(0, 0, *size)
        view.reset()
        self.backdrop = backdrop
        self.orientation = 0
        self.plan = QtGui.QPainterPath()
        for stroke in page.strokes if page else paths:
            if stroke.points:
                x, y = stroke.points[0]
                self.plan.moveTo(x, y)
                for x, y in stroke.points[1:]:
                    self.plan.lineTo(x, y)
                if len(stroke.points) == 1:
                    self.plan.lineTo(x + .02, y)
        self.points = []
        self.editable = False
        self.checking = False
        self.setMinimumSize(240, 310)
        self.setAccessibleName("纸面预览 · 选择对位点")
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)

    def has_ink(self):
        # The paper itself can be aligned even without a background image.
        return True

    def paper_pose(self):
        return preview_registration(self.view.bounds.width(), self.view.bounds.height(), self.orientation)

    def orient(self, point):
        return QtCore.QPointF(*self.paper_pose().place((point.x(), point.y())))

    def ink_clicked(self, position):
        inverse, invertible = self.drawing_transform().inverted()
        spot = inverse.map(position)
        if (self.editable or self.checking) and invertible and self.view.bounds.contains(spot):
            self.picked.emit(*self.paper_pose().unplace((spot.x(), spot.y())))

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), self.palette().window())
        transform = self.drawing_transform()
        rect = transform.mapRect(self.view.bounds)
        painter.fillRect(rect, QtGui.QColor("white"))
        painter.save()
        painter.setClipRect(rect)
        if not self.backdrop.isNull() or not self.plan.isEmpty():
            pose = self.paper_pose()
            paper_to_view = QtGui.QTransform(pose.cosine, 0, 0, pose.cosine, *pose.origin) * transform
            painter.save()
            painter.setWorldTransform(paper_to_view)
            if not self.backdrop.isNull():
                painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
                painter.drawImage(self.view.bounds, self.backdrop)
            painter.setPen(QtGui.QPen(QtGui.QColor("#334155"), .27))
            painter.drawPath(self.plan)
            if not self.plan.isEmpty():
                painter.setPen(QtGui.QPen(QtGui.QColor("#477aa6"), .24, QtCore.Qt.PenStyle.DashLine))
                painter.drawRect(self.plan.boundingRect().adjusted(-.8, -.8, .8, .8))
            painter.restore()
        painter.restore()
        labels = {}
        for title, (x, y) in self.points:
            spot = transform.map(self.orient(QtCore.QPointF(x, y)))
            if not self.rect().adjusted(-7, -7, 7, 7).contains(spot.toPoint()):
                continue
            if title == "停靠点":
                painter.setPen(QtGui.QPen(QtGui.QColor("#2456ad"), 2))
                painter.drawRect(QtCore.QRectF(spot.x() - 6, spot.y() - 6, 12, 12))
            elif title == "当前笔尖":
                painter.setPen(QtGui.QPen(QtGui.QColor("#cf253c"), 2))
                painter.drawEllipse(spot, 3, 3)
            else:
                painter.setPen(QtGui.QPen(QtGui.QColor("#198348"), 2))
                painter.drawLine(spot - QtCore.QPointF(7, 0), spot + QtCore.QPointF(7, 0))
                painter.drawLine(spot - QtCore.QPointF(0, 7), spot + QtCore.QPointF(0, 7))
            labels.setdefault((spot.x(), spot.y()), []).append(title)
        painter.setPen(QtGui.QColor("#005c92"))
        metrics = painter.fontMetrics()
        for (px, py), titles in labels.items():
            spot = QtCore.QPointF(px, py)
            title = metrics.elidedText(" · ".join(titles), QtCore.Qt.TextElideMode.ElideRight,
                                       max(1, self.width() - 16))
            width = metrics.horizontalAdvance(title)
            x = spot.x() + 8 if spot.x() + 8 + width <= self.width() - 4 else spot.x() - width - 8
            x = max(4, x)
            y = spot.y() + 15 if spot.y() + 15 <= self.height() - 4 else spot.y() - 8
            y = max(metrics.ascent() + 4, y)
            painter.drawText(QtCore.QPointF(x, y), title)


class PageOrientationDialog(QtWidgets.QDialog):
    def __init__(self, panel, page, backdrop, title, orientation, mark, *, template=None, page_count=1,
                 rule=None, single_page=False, override=None):
        super().__init__(panel)
        self.setWindowTitle(title)
        self.resize(590, 570)
        self.setObjectName("page_orientation_dialog")
        self.page = page
        self.template = template
        self.override = override
        self.parity_allowed = not single_page and (page_count > 1 or has_double_loop(template))
        self.loop_available = has_double_loop(template) and bool(template.start_pages)
        layout = QtWidgets.QVBoxLayout(self)
        self.heading = label("")
        layout.addWidget(self.heading)
        self.canvas = AlignmentCanvas((page.width_mm, page.height_mm), backdrop, page=page)
        self.canvas.setAccessibleName("转向预览 · 底纸、纸面原点和计划笔迹")
        layout.addWidget(self.canvas, 1)
        self.scopes = QtWidgets.QComboBox()
        self.scopes.setObjectName("orientation_scope")
        self.scopes.setAccessibleName("纸面摆放规则")
        self.scopes.addItem("只设置当前页", "this_page")
        if self.parity_allowed:
            self.scopes.addItem("奇数页 0°，偶数页旋转 180°", "even")
            self.scopes.addItem("奇数页旋转 180°，偶数页 0°", "odd")
            if rule:
                self.scopes.addItem("关闭奇偶页规则", "off")
                self.scopes.setCurrentIndex(self.scopes.findData(rule.rotate))
            layout.addWidget(self.scopes)
        else:
            self.scopes.hide()
        self.directions = QtWidgets.QComboBox()
        self.directions.setObjectName("orientation_angle")
        self.directions.setAccessibleName("纸面摆放方向")
        self.directions.addItem("旋转 180°", 180)
        self.directions.addItem("正常摆放 0°", 0)
        self.directions.setCurrentIndex(self.directions.findData(orientation))
        layout.addWidget(self.directions)
        self.loop_check = QtWidgets.QCheckBox("仅应用于循环页，跳过起始页")
        self.loop_check.setObjectName("orientation_loop_only")
        self.loop_check.setChecked(bool(self.loop_available and rule and rule.loop_only))
        layout.addWidget(self.loop_check)
        self.guide = label("")
        layout.addWidget(self.guide)
        if mark is None:
            layout.addWidget(label("本页尚未选定纸面原点。摆好纸后，在「重新对位」中选点。"))
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        apply = buttons.addButton("应用摆放方向", QtWidgets.QDialogButtonBox.ButtonRole.AcceptRole)
        apply.setObjectName("apply_page_orientation")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.canvas.points = [("纸面原点", mark.a)] if mark else []
        self.scopes.currentIndexChanged.connect(self.refresh)
        self.directions.currentIndexChanged.connect(self.refresh)
        self.loop_check.toggled.connect(self.refresh)
        self.refresh()

    @property
    def scope(self):
        return self.scopes.currentData()

    @property
    def rule(self):
        return ParityOrientation(self.scope, self.loop_check.isChecked()) if self.scope in {"even", "odd"} else None

    @property
    def orientation(self):
        return self.directions.currentData()

    def refresh(self, *_):
        rule = self.rule
        within_rule = rule.angle(self.page.index, self.template) if rule else None
        angle = (self.orientation if self.scope == "this_page" else
                 within_rule if within_rule is not None else self.override or 0)
        self.canvas.orientation = angle
        heading = f"第 {self.page.index + 1} 页"
        if rule and within_rule is None:
            heading += " · 起始页"
        self.heading.setText(heading)
        self.directions.setVisible(self.scope == "this_page")
        self.loop_check.setVisible(bool(rule and self.loop_available))
        if rule:
            self.guide.setText("按文档页码判断奇偶，起始页也计入页码。应用会替换范围内的逐页方向设置。")
        elif self.scope == "off":
            self.guide.setText("原先跟随规则的页面改为 0°。有单页设置的页面保留其摆放方向。")
        else:
            self.guide.setText("保持书写面朝上，把本子转到预览的方向。应用后需重新对位并抬笔试走。")
        self.canvas.update()


class AlignmentDialog(QtWidgets.QDialog):
    def __init__(self, panel, key, size, mark, title, *, recovery=False, temporary=False, archived=False,
                 orientation=None, backdrop=None, paths=(), parent=None, preview_note=""):
        super().__init__(parent or panel)
        self.panel = panel
        self.key = key
        self.sheet = None if archived else (panel.snapshot, panel.paper_page.index)
        self.mark = mark
        self.recovery = recovery
        self.temporary = temporary
        self.orientation = orientation
        self.setWindowTitle(("恢复停靠点" if recovery else "临时对位" if temporary else "纸面原点") + " · " + title)
        self.resize(680, 600)
        col = QtWidgets.QVBoxLayout(self)
        page = None if archived else panel.snapshot.pages[panel.paper_page.index]
        if backdrop is None:
            backdrop = QtGui.QImage.fromData(page.background.png_bytes()) if page and page.background else QtGui.QImage()
        self.canvas = AlignmentCanvas(size, backdrop, page=panel.paper_page if orientation is not None else None,
                                     paths=paths or (page.paint_ops if page else ()))
        self.canvas.orientation = orientation or 0
        self.canvas.editable = orientation is not None or not (temporary or recovery)
        self.canvas.picked.connect(self.pick)
        col.addWidget(self.canvas, 1)
        if archived:
            col.addWidget(label(f'请放入此版式的纸张（{size[0]:g} × {size[1]:g} mm）。{preview_note}'))
        if orientation is not None:
            col.addWidget(label("对照底纸摆放页面，把抬起的笔尖移到纸面原点。可在预览中重新选点。"
                                if mark else
                                "请在预览中选择纸面原点，再把抬起的笔尖移到纸上对应的位置。"))
        else:
            col.addWidget(label("请按原挡边摆纸，把抬起的笔尖移到纸面原点。" if self.mark else
                                "请在预览中选择纸面原点，再把抬起的笔尖移到纸上对应的位置。"))
        self.pad = panel.motion_controls(panel.jog)
        col.addWidget(self.pad)
        self.pen = panel.button("抬笔", panel.toggle_pen)
        col.addWidget(self.pen)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        self.record = buttons.addButton("恢复停靠点" if recovery else "应用到本张纸" if temporary else
                                        "保存本机原点", QtWidgets.QDialogButtonBox.ButtonRole.AcceptRole)
        self.record.clicked.connect(self.capture)
        buttons.rejected.connect(self.reject)
        col.addWidget(buttons)
        self.session = panel.connection_id
        self.panel.machine_state.connect(self.refresh)
        self.refresh()

    def pick(self, x, y):
        self.mark = PageAlignment((round(x, 3), round(y, 3)))
        self.refresh()

    def refresh(self):
        p = self.panel
        ready = bool(p.device and self.session == p.connection_id and not p.busy)
        self.canvas.points = [("纸面原点", self.mark.a)] if self.mark else []
        if (self.orientation is not None and self.mark and p.registration and p.paper_page and
                p.registration.anchor == self.mark.a and p.page_orientation == self.orientation and
                self.sheet is not None and self.sheet[0] is p.snapshot and self.sheet[1] == p.paper_page.index):
            from .position_markers import paper_landmarks
            self.canvas.points.extend((marker.hint, marker.point) for marker in paper_landmarks(p, p.registration).values())
        self.canvas.update()
        p.refresh_motion_controls(self.pad, ready)
        p.refresh_pen_button(self.pen)
        if self.session != p.connection_id:
            self.pen.setEnabled(False)
        self.record.setEnabled(bool(ready and p.pen_raised and self.mark and (p.datum_located or self.recovery)))

    def capture(self):
        def measured(status):
            if not self.isVisible() or self.session != self.panel.connection_id:
                return
            if self.sheet is None:
                self.panel.restore_from_sheet(self.key, self.mark, status)
            elif (self.panel.snapshot is self.sheet[0] and self.panel.current_page_ready()
                  and self.panel.paper_page.index == self.sheet[1]):
                self.panel.measure_sheet(self.key, self.mark, status, recovery=self.recovery,
                                         temporary=self.temporary, orientation=self.orientation)
            else:
                return
            self.accept()
        self.panel.capture_position(measured, datum=True)

    def reject(self):
        if not self.panel.busy:
            super().reject()
