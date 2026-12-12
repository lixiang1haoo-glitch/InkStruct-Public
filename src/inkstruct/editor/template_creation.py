"""Paper-first authoring for a new custom template and changes to an existing page sequence."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from threading import Event
from uuid import uuid4

from PySide6 import QtCore, QtGui, QtWidgets as W

from ..document.flow_template import FlowTemplate, PageLayout, TextFrame
from ..document.form_recognition import recognize
from ..document.paper_deskew import rotated_background, suggested_rotation
from ..document.template import Region, TemplateBackground
from ..document.template_authoring import (
    read_image_bytes,
    decode_reference_image,
    pack_reference_image,
)
from .template_sequence import PageList
from .template_sheet_preview import SheetPreview, local_sources, remember_sources, source_key
from ..document.template_geometry import resize_paper
from .paper_ocr import printed_words
from .template_pdf_process import import_pdf


def blank_page():
    return PageLayout(uuid4().hex, "空白页")


def load_pages(paths, stop, sources=None):
    pages = []
    for path in map(Path, paths):
        if stop.is_set():
            break
        if path.suffix.lower() != ".pdf":
            raw = read_image_bytes(path)
            page = PageLayout(
                uuid4().hex, path.name, background=pack_reference_image(decode_reference_image(raw))
            )
            pages.append(page)
            if sources is not None:
                sources[source_key(page)] = (str(path), sha256(raw).hexdigest())
            continue
        index = 0
        while not stop.is_set():
            row = import_pdf(dict(action="read_page", path=str(path), index=index))
            if not index:
                page_count, digest = row["page_count"], row["source_sha256"]
                if page_count + len(pages) > 64:
                    raise ValueError("每个模板最多可使用 64 种页面版式。")
            if row["source_sha256"] != digest:
                raise ValueError("PDF 已在读取期间更改，请重新选择文件。")
            index += 1
            pages.append(
                PageLayout(
                    uuid4().hex,
                    f"{path.name} · 第 {index} 页",
                    background=TemplateBackground(**row["background"]),
                    source_page=index,
                    source_sha256=digest,
                    source_size_mm=row["size_mm"],
                )
            )
            if sources is not None:
                sources[source_key(pages[-1])] = (str(path), digest)
            if index == page_count:
                break
    return pages


def fill_layout(page, width, height, *, field_limit=64):
    if page.background:
        return recognize(page.background, width, height, printed_words, field_limit=field_limit)
    frame = TextFrame(
        "body", "正文", Region("body", width * 0.08, height * 0.08, width * 0.84, height * 0.84)
    )
    return (frame,), ()


class PaperWizard(W.QDialog):
    def __init__(self, parent=None, template=None):
        super().__init__(parent)
        self.setWindowTitle("自定义模板")
        self.sheet_size = QtCore.QSize(960, 660)
        self.sources = local_sources()
        self.imported_sources = {}
        self.angles = {}
        self.corrected_pages = {}
        self.correction_choices = {}
        self.skew_preview_id = None
        self.original = template
        self.result_template = None
        self.pages = {p.layout_id: p for p in template.layouts} if template else {}
        self.original_ids = set(self.pages)
        self.assets = {}
        self.stop = Event()
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.future = None
        self.timer = QtCore.QTimer(self, interval=50)
        self.timer.timeout.connect(self.finished_task)
        self.stack = W.QStackedWidget()
        root = W.QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)
        root.addWidget(self.stack)
        source = W.QWidget()
        source_box = W.QGridLayout(source)
        source_box.setContentsMargins(4, 4, 4, 4)
        source_box.setAlignment(QtCore.Qt.AlignCenter)
        source_box.setHorizontalSpacing(16)
        source_box.setVerticalSpacing(16)
        title = W.QLabel("选择底图")
        title.setProperty("inkRole", "panelTitle")
        source_box.addWidget(title, 0, 0, 1, 2)
        self.import_button = W.QPushButton("导入 PDF 或图片…")
        self.import_button.setProperty("inkRole", "primary")
        self.blank_button = W.QPushButton("从空白纸开始")
        self.import_button.clicked.connect(self.pick)
        self.blank_button.clicked.connect(lambda: self.add_pages([blank_page()], restart=True))
        for row, (button, hint) in enumerate((
            (self.import_button, "识别现有纸张上的正文区域和填写栏。"),
            (self.blank_button, "设置纸张尺寸，手动画出正文框和字段框。"),
        ), 1):
            button.setAccessibleDescription(hint)
            source_box.addWidget(button, row, 0, QtCore.Qt.AlignLeft)
            source_box.addWidget(W.QLabel(hint), row, 1)
        self.stack.addWidget(source)
        sheet = W.QWidget()
        box = W.QVBoxLayout(sheet)
        form = W.QHBoxLayout()
        self.standard = W.QComboBox()
        self.standard.addItems(["A4", "A5", "A3", "采用所选 PDF 页尺寸", "自定义"])
        self.width_mm, self.height_mm = [W.QDoubleSpinBox() for _ in range(2)]
        for control, value in zip((self.width_mm, self.height_mm), (210, 297)):
            control.setRange(1, 2000)
            control.setDecimals(3)
            control.setSuffix(" mm")
            control.setValue(value)
        for label, widget in (
            ("目标纸张", self.standard),
            ("宽", self.width_mm),
            ("高", self.height_mm),
        ):
            form.addWidget(W.QLabel(label))
            form.addWidget(widget)
        box.addLayout(form)
        self.source_size = W.QLabel()
        box.addWidget(self.source_size)
        center = W.QHBoxLayout()
        box.addLayout(center, 1)
        left = W.QVBoxLayout()
        center.addLayout(left, 1)
        bank_header = W.QHBoxLayout()
        self.bank_label = W.QLabel("已导入的版式")
        bank_header.addWidget(self.bank_label, 1)
        for name, callback in (
            ("补入底图…", self.pick),
            ("补入空白页", lambda: self.add_pages([blank_page()])),
        ):
            button = W.QPushButton(name)
            button.clicked.connect(callback)
            bank_header.addWidget(button)
        left.addLayout(bank_header)
        self.bank = PageList(self, None, "已导入的版式")
        left.addWidget(self.bank, 2)
        lower = W.QHBoxLayout()
        left.addLayout(lower, 3)
        self.groups = []
        for group, title in enumerate(("起始页 · 使用一次", "循环页 · 顺序重复")):
            column = W.QVBoxLayout()
            lower.addLayout(column, 1)
            column.addWidget(W.QLabel(title))
            listing = PageList(self, group, title)
            self.groups.append(listing)
            column.addWidget(listing, 1)
        self.active = self.bank
        preview_column = W.QVBoxLayout()
        center.addLayout(preview_column, 1)
        self.preview = SheetPreview()
        preview_column.addWidget(self.preview, 1)
        self.skew_controls = W.QWidget()
        skew_layout = W.QVBoxLayout(self.skew_controls)
        skew_layout.setContentsMargins(0, 0, 0, 0)
        self.skew_text = W.QLabel(wordWrap=True)
        skew_layout.addWidget(self.skew_text)
        skew_buttons = W.QHBoxLayout()
        skew_layout.addLayout(skew_buttons)
        self.show_skew = W.QPushButton("预览拉正")
        self.show_skew.clicked.connect(self.toggle_correction)
        self.use_skew = W.QPushButton("使用拉正底图")
        self.use_skew.clicked.connect(self.use_correction)
        self.keep_skew = W.QPushButton("按原图继续")
        self.keep_skew.clicked.connect(self.keep_original)
        for button in (self.show_skew, self.use_skew, self.keep_skew):
            skew_buttons.addWidget(button)
        skew_buttons.addStretch()
        preview_column.addWidget(self.skew_controls)
        self.skew_controls.hide()
        self.sequence = W.QLabel()
        self.sequence.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
        box.addWidget(self.sequence)
        self.stack.addWidget(sheet)
        self.notice = W.QLabel(wordWrap=True)
        root.addWidget(self.notice)
        footer = W.QHBoxLayout()
        root.addLayout(footer)
        self.back = W.QPushButton("上一步")
        self.back.clicked.connect(lambda: self.stack.setCurrentIndex(0))
        footer.addWidget(self.back)
        footer.addStretch()
        cancel = W.QPushButton("取消")
        cancel.clicked.connect(self.reject)
        footer.addWidget(cancel)
        self.next = W.QPushButton("应用纸张与页序" if template else "识别并编辑")
        self.next.setProperty("inkRole", "primary")
        self.next.clicked.connect(self.prepare)
        footer.addWidget(self.next)
        self.stack.currentChanged.connect(self.change_step)
        self.standard.currentIndexChanged.connect(self.change_standard)
        for control in (self.width_mm, self.height_mm):
            control.valueChanged.connect(self.refresh)
        if template:
            self.standard.setCurrentIndex(4)
            self.width_mm.setValue(template.width_mm)
            self.height_mm.setValue(template.height_mm)
            for page in template.layouts:
                self.add_layout(page)
            for group, ids in enumerate((template.start_pages, template.loop_pages)):
                for key in ids:
                    self.groups[group].addItem(self.assets[key].clone())
            self.bank.setCurrentRow(0)
            self.stack.setCurrentIndex(1)
        else:
            self.change_step(0)

    def change_step(self, index):
        # The hidden page editor would otherwise set the size of the source chooser.
        center = self.geometry().center()
        sheet = self.stack.widget(1)
        policy = W.QSizePolicy.Preferred if index else W.QSizePolicy.Ignored
        sheet.setSizePolicy(policy, policy)
        self.stack.layout().invalidate()
        self.stack.updateGeometry()
        if not index and self.isVisible():
            self.sheet_size = self.size()
        self.refresh()
        self.layout().activate()
        size = self.sheet_size if index else self.sizeHint()
        if not self.isVisible() or self.isMaximized():
            self.resize(size)
            return
        screen = self.screen().availableGeometry()
        rect = QtCore.QRect(QtCore.QPoint(), size.expandedTo(self.minimumSize()).boundedTo(screen.size()))
        rect.moveCenter(center)
        rect.moveLeft(max(screen.left(), min(rect.left(), screen.right() - rect.width() + 1)))
        rect.moveTop(max(screen.top() + self.frameGeometry().height() - self.height(),
                         min(rect.top(), screen.bottom() - rect.height() + 1)))
        self.setGeometry(rect)

    def task(self, fn, done, text):
        if self.future:
            return
        self.stack.setEnabled(False)
        self.next.setEnabled(False)
        self.back.setEnabled(False)
        self.notice.setText(text)
        self.future = self.pool.submit(fn)
        self.on_result = done
        self.timer.start()

    def finished_task(self):
        if not self.future or not self.future.done():
            return
        self.timer.stop()
        future, self.future = self.future, None
        self.stack.setEnabled(True)
        self.back.setEnabled(True)
        try:
            self.notice.clear()
            self.on_result(future.result())
        except Exception as exc:
            self.notice.setText(str(exc))
        self.refresh()

    def done(self, result):
        self.timer.stop()
        self.preview.shutdown()
        self.stop.set()
        self.pool.shutdown(wait=False, cancel_futures=True)
        super().done(result)

    def pick(self):
        paths, _ = W.QFileDialog.getOpenFileNames(
            self, "选择底图", "", "PDF 或图片 (*.pdf *.png *.jpg *.jpeg)"
        )
        if paths:
            restart = self.stack.currentIndex() == 0
            sources = {}
            def load_and_check():
                pages = load_pages(paths, self.stop, sources)
                angles = {}
                for page in pages:
                    if self.stop.is_set():
                        break
                    if page.background and (angle := suggested_rotation(page.background)) is not None:
                        angles[page.layout_id] = angle
                return pages, angles

            def loaded(result):
                pages, angles = result
                self.add_pages(pages, restart=restart, sources=sources, angles=angles)

            self.task(load_and_check, loaded, "正在读取底图并检查是否倾斜…")

    def add_layout(self, page):
        item = W.QListWidgetItem()
        item.setData(QtCore.Qt.UserRole, page.layout_id)
        item.setText(f"{len(self.assets)+1}. {page.label}")
        item.setToolTip(page.label)
        if page.background:
            pix = QtGui.QPixmap()
            pix.loadFromData(page.background.png_bytes())
            item.setIcon(
                QtGui.QIcon(
                    pix.scaled(40, 54, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
                )
            )
        self.assets[page.layout_id] = item
        self.bank.addItem(item)

    def add_pages(self, pages, restart=False, sources=None, angles=None):
        if not pages:
            return
        if (0 if restart else len(self.pages)) + len(pages) > 64:
            self.notice.setText("每个模板最多可使用 64 种页面版式。")
            return
        if restart:
            self.assets.clear()
            for widget in (self.bank, *self.groups):
                widget.clear()
            self.pages.clear()
            self.imported_sources.clear()
            self.angles.clear()
            self.corrected_pages.clear()
            self.correction_choices.clear()
            self.skew_preview_id = None
        self.angles.update(angles or {})
        first = not self.pages
        self.imported_sources.update(sources or {})
        for page in pages:
            self.pages[page.layout_id] = page
            self.add_layout(page)
            if first:
                self.groups[int(len(pages) == 1)].addItem(self.assets[page.layout_id].clone())
        self.bank.setCurrentItem(self.assets[pages[0].layout_id])
        self.focus_list(self.bank)
        self.stack.setCurrentIndex(1)
        self.refresh()

    def focus_list(self, listing):
        self.active = listing
        page = self.selected()
        if page is None or page.layout_id != self.skew_preview_id:
            self.skew_preview_id = None
        for other in (self.bank, *self.groups):
            if other is not listing and other.selectedItems():
                other.clearSelection()
        self.change_standard()

    def transfer(self, source, row, target, insertion):
        if not 0 <= row < source.count() or source is target is self.bank:
            return
        index = max(0, min(insertion, target.count()))
        if source is self.bank:
            if sum(g.count() for g in self.groups) >= 128:
                self.notice.setText("起始页与循环页合计最多可安排 128 页。")
                return
            item = source.item(row).clone()
        else:
            if source is target and index in (row, row + 1):
                return
            item = source.takeItem(row)
            if source is target and index > row:
                index -= 1
        if target is self.bank:
            target.setCurrentItem(self.assets[item.data(QtCore.Qt.UserRole)])
        else:
            target.insertItem(index, item)
            target.setCurrentItem(item)
        target.setFocus(QtCore.Qt.OtherFocusReason)
        self.focus_list(target)
        self.notice.clear()
        self.refresh()

    def rows(self):
        return [
            (listing.item(i).data(QtCore.Qt.UserRole), group)
            for group, listing in enumerate(self.groups)
            for i in range(listing.count())
        ]

    def selected(self):
        item = self.active.currentItem()
        return self.pages.get(item.data(QtCore.Qt.UserRole)) if item else None

    def change_standard(self, *_):
        page = self.selected()
        i = self.standard.currentIndex()
        size = [(210, 297), (148, 210), (297, 420), page.source_size_mm if page else None, None][i]
        if i == 3 and not size:
            self.standard.setCurrentIndex(4)
        if size:
            for control, n in zip((self.width_mm, self.height_mm), size):
                control.setValue(n)
        self.refresh()

    def refresh(self, *_):
        organizing = self.stack.currentIndex() == 1
        self.next.setVisible(organizing)
        self.back.setVisible(organizing and not self.original)
        self.next.setEnabled(any(g.count() for g in self.groups) and not self.future
                             and self.skew_preview_id is None)
        for control in (self.width_mm, self.height_mm):
            control.setEnabled(self.standard.currentIndex() == 4)
        page = self.selected()
        size = page.source_size_mm if page else None
        self.standard.model().item(3).setEnabled(bool(size))
        self.source_size.setText(f"PDF 源页尺寸  {size[0]:.1f} × {size[1]:.1f} mm" if size else "")
        rows = self.rows()
        numbers = {key: str(i) for i, key in enumerate(self.assets, 1)}
        labels = [[numbers[key] for key, g in rows if g == group] for group in (0, 1)]
        seq = labels[0] + labels[1] + ([labels[1][0], "…"] if labels[1] else ["结束"])
        order = " → ".join(seq)
        self.sequence.setToolTip(order if rows else "")
        self.sequence.setText(
            self.sequence.fontMetrics().elidedText(
                order, QtCore.Qt.ElideMiddle, max(200, self.width() - 40)
            )
            if rows
            else "把至少一个版式拖入下方页序。"
        )
        paper = (self.width_mm.value(), self.height_mm.value())
        frame_size = (self.original.width_mm, self.original.height_mm) if self.original else paper
        source = None
        if page and page.background:
            key = source_key(page)
            source = self.imported_sources.get(key) or self.sources.get(key)
        self.update_correction_controls(page)
        if page and (page.layout_id == self.skew_preview_id or self.correction_choices.get(page.layout_id)):
            page = self.corrected_pages[page.layout_id]
            source = None  # Use the corrected pixels even when the original is available for zoom.
        self.preview.set_page(page, paper, frame_size, source)

    def update_correction_controls(self, page):
        key = page.layout_id if page else None
        angle = self.angles.get(key)
        self.skew_controls.setVisible(angle is not None)
        if angle is None:
            return
        applied = self.correction_choices.get(key)
        previewing = self.skew_preview_id == key
        if applied:
            hint = f"此页已拉正（{abs(angle):.1f}°）。"
        elif previewing:
            hint = f"原图倾斜约 {abs(angle):.1f}°，当前显示拉正预览。"
        elif applied is False:
            hint = "此页使用原图。"
        else:
            hint = f"检测到此页倾斜约 {abs(angle):.1f}°。"
        self.skew_text.setText(hint)
        self.show_skew.setVisible(not applied)
        self.show_skew.setText("查看原图" if previewing else "预览拉正")
        self.use_skew.setVisible(previewing)
        self.keep_skew.setVisible(applied is not False or previewing)
        self.keep_skew.setText("恢复原图" if applied else "按原图继续")

    def toggle_correction(self):
        page = self.selected()
        if page is None or page.layout_id not in self.angles:
            return
        key = page.layout_id
        if self.skew_preview_id == key:
            self.skew_preview_id = None
        elif key in self.corrected_pages:
            self.skew_preview_id = key
        else:
            def ready(background):
                self.corrected_pages[key] = replace(page, background=background)
                self.skew_preview_id = key

            self.task(
                lambda: rotated_background(page.background, self.angles[key]), ready,
                "正在准备拉正预览…",
            )
        self.refresh()

    def use_correction(self):
        page = self.selected()
        if page and page.layout_id in self.corrected_pages:
            self.correction_choices[page.layout_id] = True
            self.skew_preview_id = None
            self.refresh()

    def keep_original(self):
        page = self.selected()
        if page:
            self.correction_choices[page.layout_id] = False
            self.skew_preview_id = None
            self.refresh()

    def prepare(self):
        rows = self.rows()
        if not rows or self.skew_preview_id is not None:
            return
        size = self.width_mm.value(), self.height_mm.value()
        pages = {key: self.corrected_pages[key] if self.correction_choices.get(key) else page
                 for key, page in self.pages.items()}
        original = self.original

        def compute():
            start, loop = (tuple(k for k, g in rows if g == i) for i in (0, 1))
            template = resize_paper(original, *size) if original else None
            layouts = list(template.layouts) if template else []
            fields = list(template.fields) if template else []
            for key in pages:
                if self.stop.is_set():
                    return None
                if key not in self.original_ids:
                    frames, added = fill_layout(pages[key], *size, field_limit=64-len(fields))
                    layouts.append(replace(pages[key], frames=frames))
                    fields.extend(added)
            values = dict(
                layouts=tuple(layouts), fields=tuple(fields), start_pages=start, loop_pages=loop
            )
            if template:
                return replace(
                    template, **values, finish_cycle=template.finish_cycle and bool(loop)
                )
            return FlowTemplate(
                name="自定义模板", kind="custom", width_mm=size[0], height_mm=size[1], **values
            )

        def finish(template):
            if template is not None:
                remember_sources(self.imported_sources)
                self.result_template = template
                self.accept()

        self.task(compute, finish, "正在按目标纸张识别字段框和正文框…")


def create_custom_template(parent, template=None):
    wizard = PaperWizard(parent, template)
    try:
        return wizard.result_template if wizard.exec() == W.QDialog.Accepted else None
    finally:
        wizard.deleteLater()
