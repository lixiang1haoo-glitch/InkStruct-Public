"""Shared, read-only page inspection around the live machine controls."""

from collections import OrderedDict

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W

from ..settings_pages import label


class PageThumbnails(W.QStyledItemDelegate):
    """Render only the visible pages' ink, with a bounded dialog-local cache."""

    def __init__(self, panel, parent):
        super().__init__(parent)
        self.panel = panel
        self.cache = OrderedDict()

    def sizeHint(self, option, index):
        return C.QSize(158, 184)

    def thumbnail(self, row):
        snapshot = self.panel.snapshot
        angle = self.panel.orientation_for(snapshot, row, self.panel.template) or 0
        key = snapshot.snapshot_id, row, angle
        if key in self.cache:
            self.cache.move_to_end(key)
            return self.cache[key]
        profile = snapshot.page_profile
        width, height = profile.width_mm, profile.height_mm
        scale = min(232 / width, 274 / height)
        image = G.QPixmap(max(1, round(width * scale)), max(1, round(height * scale)))
        image.fill(C.Qt.GlobalColor.white)
        with G.QPainter(image) as p:
            p.setRenderHint(G.QPainter.RenderHint.Antialiasing)
            if angle == 180:
                p.translate(image.width(), image.height())
                p.rotate(180)
            p.scale(scale, scale)
            for op in snapshot.pages[row].paint_ops:
                if not op.points:
                    continue
                p.setPen(G.QPen(G.QColor("#17243a"), max(.9 / scale, op.width_mm)))
                path = G.QPainterPath()
                path.moveTo(*op.points[0])
                for point in op.points[1:]:
                    path.lineTo(*point)
                p.drawPath(path)
        self.cache[key] = image
        if len(self.cache) > 16:
            self.cache.popitem(last=False)
        return image

    def paint(self, painter, option, index):
        rect = option.rect.adjusted(3, 3, -3, -3)
        selected = bool(option.state & W.QStyle.StateFlag.State_Selected)
        palette = option.palette
        painter.save()
        painter.fillRect(rect, palette.highlight() if selected else palette.alternateBase())
        image = self.thumbnail(index.row())
        target = C.QRect(0, 0, image.width() // 2, image.height() // 2)
        target.moveCenter(rect.center() - C.QPoint(0, 11))
        painter.setRenderHint(G.QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap(target, image)
        painter.setPen(palette.highlightedText().color() if selected else palette.text().color())
        caption = index.data()
        if self.panel.plan_error and index.row() == self.panel.page_list.currentRow():
            caption = f"第 {index.row()+1} 页 · 预检失败"
        text = option.fontMetrics.elidedText(caption, C.Qt.TextElideMode.ElideRight, rect.width() - 8)
        painter.drawText(rect.adjusted(0, rect.height() - 29, 0, 0), C.Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()


class PreparationDialog(W.QDialog):
    """Temporarily host the actual sidebar so commands cannot drift from the job."""

    def __init__(self, panel):
        super().__init__(panel.window() if panel.parentWidget() else None)
        self.panel = panel
        self.setObjectName("writing_preparation")
        self.setWindowTitle("书写准备")
        self.setWindowFlag(C.Qt.WindowType.WindowMaximizeButtonHint)
        available = panel.screen().availableGeometry()
        self.resize(min(1360, available.width() - 56), min(864, available.height() - 72))
        self.content = W.QHBoxLayout(self)
        self.content.setSpacing(12)
        left = W.QVBoxLayout()
        self.content.addLayout(left)
        self.count = label("")
        self.count.setProperty("inkRole", "sectionTitle")
        left.addWidget(self.count)
        self.pages = W.QListView()
        self.pages.setFixedWidth(184)
        self.pages.setAccessibleName("选择书写页面")
        self.pages.setModel(panel.page_list.model())
        self.pages.setSelectionModel(panel.page_list.selectionModel())
        self.pages.setItemDelegate(PageThumbnails(panel, self.pages))
        self.pages.setUniformItemSizes(True)
        self.pages.setEditTriggers(W.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.pages.setVerticalScrollMode(W.QAbstractItemView.ScrollMode.ScrollPerPixel)
        left.addWidget(self.pages, 1)
        left.addWidget(label("每次仅书写所选页"))
        center = W.QVBoxLayout()
        self.content.addLayout(center, 1)
        bar = W.QHBoxLayout()
        center.addLayout(bar)
        title = label("落笔预览")
        title.setProperty("inkRole", "sectionTitle")
        bar.addWidget(title, 1)
        self.zoom = 1.
        for text, factor, name in (("−", .8, "缩小"), ("适合窗口", 0, "适合窗口"), ("＋", 1.25, "放大")):
            button = panel.button(text, lambda f=factor: self.scale_preview(f))
            button.setAccessibleName(name)
            bar.addWidget(button)
        self.area = W.QScrollArea()
        self.area.setFrameShape(W.QFrame.Shape.NoFrame)
        self.area.setWidgetResizable(True)
        center.addWidget(self.area, 1)
        self.caption = label("")
        foot = W.QHBoxLayout()
        center.addLayout(foot)
        foot.addWidget(self.caption, 1)
        markers = W.QCheckBox("位置标记")
        markers.setChecked(True)
        markers.toggled.connect(self.toggle_markers)
        foot.addWidget(markers)
        self.side = W.QVBoxLayout()
        self.content.addLayout(self.side)
        back = panel.button("返回绘图" if hasattr(panel, "layout_document") else "返回排版", self.reject)
        self.side.addWidget(back)
        self.refresh()

    def refresh(self):
        panel = self.panel
        self.count.setText(f"书写页面   ·   {panel.page_list.count()} 页")
        self.pages.setEnabled(panel.page_list.isEnabled())
        self.pages.viewport().update()
        page = panel.paper_page
        valid = page is not None and (panel.current_page_ready() or panel.busy in {"write", "dry", "page-return"})
        self.area.setVisible(valid)
        if valid and panel.plan_error:
            self.caption.setText(f"第 {page.index + 1} 页预检失败，未生成落笔路径。请核对本页报告。")
        elif valid and not page.strokes:
            self.caption.setText(f"第 {page.index + 1} 页没有可书写笔迹。")
        elif valid:
            self.caption.setText(f"第 {page.index + 1} 页   ·   {len(page.strokes)} 笔   ·   "
                                 f"摆放 {panel.page_orientation or 0}°   ·   蓝色为落笔路径")
        else:
            self.caption.setText("等待当前页预检")

    def toggle_markers(self, checked):
        self.panel.preview.show_markers = checked
        self.panel.preview.update()

    def scale_preview(self, factor):
        self.zoom = max(1., min(6., self.zoom * factor))
        size = self.area.maximumViewportSize()
        self.panel.preview.setMinimumSize(size * self.zoom if self.zoom > 1 else C.QSize(0, 180))
        for scroll in (self.area.horizontalScrollBar(), self.area.verticalScrollBar()):
            scroll.setValue(scroll.maximum() // 2)

    def present(self):
        panel = self.panel
        host = panel.parentWidget()
        scroll = host.parentWidget() if host else None
        if isinstance(scroll, W.QScrollArea) and scroll.widget() is panel:
            host = scroll
        if not isinstance(host, (W.QScrollArea, W.QDockWidget)):
            # A standalone panel in a diagnostic window has no dock to restore.
            return
        controls = panel.scroll.widget().layout()
        index = controls.indexOf(panel.preview)
        was_enabled = panel.preview_enabled
        minimum, maximum = panel.minimumWidth(), panel.maximumWidth()
        if isinstance(host, W.QScrollArea):
            host.takeWidget()
        else:
            host.setWidget(None)
        try:
            self.side.addWidget(panel, 1)
            panel.setFixedWidth(min(392, max(330, self.width() // 3)))
            panel.task_summary.expand.hide()
            panel.task_summary.refresh()
            panel.preview_button.hide()
            self.area.setWidget(panel.preview)
            panel.preview_enabled = True
            panel.update_preview()
            panel.show()
            panel.preview.show()
            self.pages.scrollTo(self.pages.currentIndex())
            self.exec()
        finally:
            self.area.takeWidget()
            panel.preview.show_markers = True
            panel.preview.setMinimumSize(0, 180)
            controls.insertWidget(index, panel.preview)
            panel.preview_enabled = was_enabled
            panel.preview.setVisible(was_enabled)
            panel.preview_button.show()
            panel.task_summary.expand.show()
            panel.setMinimumWidth(minimum)
            panel.setMaximumWidth(maximum)
            host.setWidget(panel)
            panel.show()
