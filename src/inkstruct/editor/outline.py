"""A keyboard-navigable outline of the accepted preview's source blocks."""

from bisect import bisect_right
from html import escape

from PySide6 import QtCore, QtGui, QtWidgets

from ..studio_tokens import HEIGHT


_TITLES = {
    "heading": "标题", "named_field": "字段", "table": "表格", "image": "图片",
    "paragraph": "正文", "fence": "代码", "html_block": "HTML", "math_block": "公式",
}


def outline_entries(document, fields):
    """Keep structure visible even in long documents. Fall back to prose without headings."""
    source = document.source
    blocks = [node for root in document.nodes for node in root.walk() if node.kind in _TITLES]
    has_titles = any(node.kind == "heading" for node in blocks)
    field_end = tables = 0
    for node in blocks:
        kind, span = node.kind, node.span
        prefix = _TITLES[kind]
        text = source[span.start:min(span.end, span.start + 500)].strip()
        if kind == "paragraph":
            if has_titles or span.start < field_end or not text:
                continue
            if any(child.kind == "image" and child.span.start == span.start for child in node.walk()):
                continue
        elif kind == "heading":
            text = text.partition("\n")[0].strip("# ")
        elif kind == "named_field":
            field_end = span.end
            key = dict(node.attributes)["field_id"]
            text = fields.get(key, key)
        elif kind == "image":
            text = node.raw_content or dict(node.attributes).get("src", "")
        elif kind == "table":
            # Pipe and HTML tables share the semantic table tree.
            tables += 1
            prefix = f"表格 {tables}"
            row = next((child for child in node.walk() if child.kind == "tr"), None)
            text = " · ".join(child.raw_content.strip() for child in row.walk()
                              if child.kind == "text" and child.raw_content.strip()) if row else ""
        elif kind == "fence":
            text = node.raw_content or text
        snippet = " ".join(text[:500].split())
        title = prefix + (" · " + snippet if snippet else "")
        yield kind, title, span


class OutlineList(QtWidgets.QListWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setAccessibleName("大纲")
        self.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.setUniformItemSizes(True)
        self.setTextElideMode(QtCore.Qt.ElideRight)
        self.setStyleSheet("QListWidget::item { padding: 0 12px; }")
        self.starts = []
        self.document = None
        self.itemClicked.connect(self.locate)
        self.itemActivated.connect(self.locate)
        owner.editor.cursorPositionChanged.connect(self.follow_source)
        owner.editor.selectionChanged.connect(self.follow_source)

    def refresh(self):
        # No second parse and no list construction on every edit in a hidden tab.
        self.document = None
        if self.isVisible():
            self.populate()

    def populate(self):
        w = self.owner
        document = None if w.legacy_review else w.markdown_document
        if self.document is document and document is not None:
            self.follow_source()
            return
        self.document = document
        self.clear()
        self.starts.clear()
        if document is None:
            return
        fields = {f.field_id: f.label for f in getattr(w.flow.template, "fields", ())}
        previous = units = 0
        for kind, title, span in outline_entries(document, fields):
            # QTextCursor uses UTF-16 and a single LF for CRLF. Convert block
            # starts in a single pass so following the caret is just a bisect.
            section = document.source[previous:span.start].replace("\r\n", "\n")
            units += len(section.encode("utf-16-le")) // 2
            previous = span.start
            self.starts.append(units)
            item = QtWidgets.QListWidgetItem(title[:160])
            item.setToolTip(f"<p>{escape(title[:500])}</p>")
            item.setData(QtCore.Qt.UserRole, span)
            item.setSizeHint(QtCore.QSize(0, HEIGHT["row"]))
            if kind == "heading":
                font = self.font()
                font.setWeight(QtGui.QFont.Weight.DemiBold)
                item.setFont(font)
            self.addItem(item)
        self.follow_source()

    def showEvent(self, event):
        super().showEvent(event)
        self.populate()

    def current_source(self):
        w = self.owner
        return (self.document is not None and self.document is w.markdown_document
                and self.document.source == w.buffer.raw and w.canvas.isEnabled()
                and not w.source_syncing and not w.editor.composing and not w.editor.ime_active)

    def follow_source(self):
        if not self.isVisible() or not self.starts or not self.current_source():
            return
        position = self.owner.editor.textCursor().selectionStart()
        row = max(0, bisect_right(self.starts, position) - 1)
        if self.currentRow() != row:
            self.setCurrentRow(row)

    def locate(self, item):
        if item is not None and self.current_source():
            self.owner.navigate_span(item.data(QtCore.Qt.UserRole), focus=False)

    def keyPressEvent(self, event):
        previous = self.currentRow()
        super().keyPressEvent(event)
        if self.currentRow() != previous:
            self.locate(self.currentItem())
