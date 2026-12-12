"""Semantic source links over immutable layout geometry, independent of raster tiles."""

from bisect import bisect_left
from collections import defaultdict

from PySide6 import QtCore, QtGui, QtWidgets

TITLES = {"math_block": "公式", "math_inline": "公式", "table": "表格", "image": "图片"}


class SourceIndex:
    """Build once on first interaction with an accepted preview.

    Keep the exact glyph under the caret as well as its enclosing object. The
    latter also covers invisible delimiters, LaTeX commands and table padding.
    """
    def __init__(self, snapshot, document, buffer):
        self.snapshot = snapshot
        self.units = [0]
        raw = buffer.raw
        for i, char in enumerate(raw):
            self.units.append(self.units[-1] + (2 if ord(char) > 0xffff else 1)
                              - (char == "\r" and raw[i:i + 2] == "\r\n"))
        self.nodes = {}
        self.objects = {}
        self.glyphs = {}
        self.first = {}
        self.areas = defaultdict(dict)
        if document:
            for root in document.nodes:
                for node in root.walk():
                    if node.kind in TITLES:
                        self.nodes[node.node_id] = node
                        # Pre-order traversal: a formula inside a table wins.
                        for offset in range(node.span.start, node.span.end):
                            self.objects[offset] = node.node_id
        for page in snapshot.pages:
            for f in page.fragments:
                if f.status in {"space", "line-break"}:
                    continue
                for offset in range(f.span.start, f.span.end):
                    self.glyphs.setdefault(offset, f)
                for key in (f.node_id, f.container_id):
                    if key in self.nodes:
                        self.first.setdefault(key, f)
                        self.include(page.index, key, f.selection_bounds)
            # Cell interiors and empty cells have no glyph fragments. Borders
            # are emitted per physical page by layout.table_pages.paint_table.
            for op in page.paint_ops:
                key, delimiter, _ = op.occurrence_id.partition(":border:")
                if delimiter and key in self.nodes:
                    for x, y in op.points:
                        self.include(page.index, key, (x, y, x, y))

    def include(self, page, key, bounds):
        areas = self.areas[page]
        x, y, right, bottom = areas.get(key, bounds)
        a, b, c, d = bounds
        areas[key] = min(x, a), min(y, b), max(right, c), max(bottom, d)

    def at(self, position):
        offset = bisect_left(self.units, position)
        key = self.objects.get(offset)
        return self.nodes.get(key), self.glyphs.get(offset, self.first.get(key))


class SourceLinks(QtCore.QObject):
    context_changed = QtCore.Signal(str)

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.canvas = window.canvas
        self.index = None
        self.active = None

    def clear(self):
        if self.active:
            self.window.editor.setExtraSelections([])
        self.active = self.index = None
        self.context_changed.emit("")

    def ready(self):
        w = self.window
        if (w.editor.composing or w.editor.ime_active or w.source_syncing or w.source_error
                or not self.canvas.isEnabled() or not w.snapshot or w.snapshot is not self.canvas.snapshot
                or w.buffer.raw != w.source_session.source
                or (w.markdown_document and w.markdown_document.source != w.buffer.raw)):
            return False
        if not self.index or self.index.snapshot is not w.snapshot:
            self.index = SourceIndex(w.snapshot, w.markdown_document, w.buffer)
        return True

    def rect(self, page, key):
        bounds = self.index.areas.get(page, {}).get(key)
        if bounds:
            return self.canvas.bounds_rect(bounds, self.canvas.page_rect(page)).adjusted(-3, -3, 3, 3)
        return QtCore.QRectF()

    def paint(self, painter, page):
        if not self.active or self.index.snapshot is not self.canvas.snapshot:
            return
        rect = self.rect(page, self.active)
        if not rect.isEmpty():
            painter.save()
            painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
            painter.setPen(QtGui.QPen(QtGui.QColor("#276bd2"), 1.5))
            painter.setBrush(QtGui.QColor(39, 107, 210, 18))
            painter.drawRoundedRect(rect, 4, 4)
            painter.restore()

    def show(self, node, page, fragment=None):
        key = node.node_id if node else None
        editor = self.window.editor
        if self.active != key:
            for p in self.canvas.pages_in_rect(self.canvas.viewport_rect()):
                for item in (self.active, key):
                    rect = self.rect(p, item)
                    if not rect.isEmpty():
                        self.canvas.update(rect.adjusted(-2, -2, 2, 2).toAlignedRect())
            self.active = key
            highlights = []
            if node:
                selection = QtWidgets.QTextEdit.ExtraSelection()
                selection.cursor = editor.textCursor()
                selection.cursor.setPosition(self.index.units[node.span.start])
                selection.cursor.setPosition(self.index.units[node.span.end], QtGui.QTextCursor.KeepAnchor)
                selection.format.setBackground(QtGui.QColor(64, 145, 246, 48))
                highlights.append(selection)
            editor.setExtraSelections(highlights)
        if not node and not fragment:
            self.context_changed.emit("")
            return
        span = (node or fragment).span
        first = editor.document().findBlock(self.index.units[span.start]).blockNumber() + 1
        last = editor.document().findBlock(self.index.units[span.end] - 1).blockNumber() + 1
        lines = str(first) if first == last else f"{first}–{last}"
        title = TITLES[node.kind] if node else "正文"
        self.context_changed.emit(f"{title} · 第 {lines} 行 · 第 {page + 1} 页")

    def source_selected(self):
        w = self.window
        if w._syncing or not self.ready():
            return
        node, fragment = self.index.at(w.editor.textCursor().selectionStart())
        if fragment:
            w.select_fragment(fragment, sync_source=False)
            # Punctuation in a table may point at a nested formula as the
            # nearest glyph. Retain the source owner's outer highlight.
            if node and node.node_id != self.active:
                self.show(node, fragment.page_index)
        else:
            self.canvas.set_selected_id(None)
            page = next((i for i, areas in self.index.areas.items()
                         if node and node.node_id in areas), None)
            self.show(node if page is not None else None, page)
            if page is not None:
                center = self.rect(page, self.active).center()
                w.scroll.ensureVisible(round(center.x()), round(center.y()), 40, 40)

    def fragment_selected(self, fragment):
        if self.ready():
            node = self.index.nodes.get(fragment.node_id) or self.index.nodes.get(fragment.container_id)
            self.show(node, fragment.page_index, fragment)
            return node.kind if node else None

    def select_whitespace(self, page, position):
        """Fallback after label, checkbox and exact glyph hit testing."""
        if not self.ready():
            return
        hits = [self.index.nodes[key] for key in self.index.areas.get(page, {})
                if self.rect(page, key).contains(position)]
        if not hits:
            return
        node = min(hits, key=lambda n: n.span.end - n.span.start)
        w = self.window
        w._syncing = True
        try:
            cursor = w.editor.textCursor()
            cursor.setPosition(self.index.units[node.span.start])
            w.editor.setTextCursor(cursor)
            w.editor.ensureCursorVisible()
        finally:
            w._syncing = False
        self.canvas.set_selected_id(None)
        self.show(node, page)
        if node.kind in {"table", "image"}:
            w.properties_tabs.setCurrentIndex(0)
            w.element_properties_dock.show()
            w.element_properties_dock.raise_()


def install_source_links(window):
    window.source_links = window.canvas.source_links = SourceLinks(window)
    # A scroll area's default ClickFocus commits an active IME preedit before
    # the canvas even receives the click. Keep keyboard traversal available.
    window.scroll.setFocusPolicy(QtCore.Qt.FocusPolicy.TabFocus)
