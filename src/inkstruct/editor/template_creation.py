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


def fill_layout(page, width, height):
    if page.background:
        return recognize(page.background, width, height, printed_words)
    frame = TextFrame(
        "body", "正文", Region("body", width * 0.08, height * 0.08, width * 0.84, height * 0.84)
    )
    return (frame,), ()


class PaperWizard(W.QDialog):
    def __init__(self, parent=None, template=None):
        super().__init__(parent)
        self.setWindowTitle("自定义模板")
        self.resize(960, 660)
        self.sources = local_sources()
        self.imported_sources = {}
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
        root.addWidget(self.stack)
        source = W.QWidget()
        source_box = W.QVBoxLayout(source)
        source_box.addWidget(W.QLabel("选择底图"))
        source_box.addStretch()
        self.import_button = W.QPushButton("导入 PDF 或图片…")
        self.blank_button = W.QPushButton("从空白纸开始")
        self.import_button.clicked.connect(self.pick)
        self.blank_button.clicked.connect(lambda: self.add_pages([blank_page()], restart=True))
        source_box.addWidget(self.import_button)
        source_box.addWidget(self.blank_button)
        source_box.addStretch()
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
        self.preview = SheetPreview()
        center.addWidget(self.preview, 1)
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
        self.next.clicked.connect(self.prepare)
        footer.addWidget(self.next)
        self.stack.currentChanged.connect(self.refresh)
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
        self.refresh()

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
            self.task(
                lambda: load_pages(paths, self.stop, sources),
                lambda pages: self.add_pages(pages, restart=restart, sources=sources),
                "正在读取底图…",
            )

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

    def add_pages(self, pages, restart=False, sources=None):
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
        self.next.setEnabled(any(g.count() for g in self.groups) and not self.future)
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
        self.preview.set_page(page, paper, frame_size, source)

    def prepare(self):
        rows = self.rows()
        if not rows:
            return
        size = self.width_mm.value(), self.height_mm.value()
        pages = self.pages.copy()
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
                    frames, added = fill_layout(pages[key], *size)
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
