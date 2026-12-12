"""Presentation-only Markdown hints for the studio source pane."""
import re

from PySide6 import QtCore, QtGui


class SourceColors(QtGui.QSyntaxHighlighter):
    # Keep this pass local. The Markdown parser remains authoritative for layout.
    inline = re.compile(r"(?P<image>!\[[^\]]*\]\([^)]*\))|(?P<math>(?<!\\)\$[^$\n]+\$)|(?P<code>`[^`]+`)")
    heading = re.compile(r"^ {0,3}#{1,6}\s")
    colors = {
        "heading": ("#2156ce", "#8db5ff"),
        "math": ("#8134ad", "#d7a5ff"),
        "image": ("#067364", "#6edcc6"),
        "code": ("#8c481a", "#ffb87c"),
    }

    def __init__(self, owner):
        super().__init__(owner.editor)
        self.owner = owner
        self.scheme = None
        self.setDocument(owner.editor.document())
        self.refresh()
        owner.mode_picker.currentIndexChanged.connect(self.refresh)
        owner.editor.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QtCore.QEvent.PaletteChange:
            self.refresh()
        return False

    def refresh(self):
        editor = self.owner.editor
        state = editor.palette().base().color().lightness() < 128, self.owner.mode
        if state != self.scheme:
            self.scheme = state
            # Recolouring does not represent an edit or a new layout revision.
            with QtCore.QSignalBlocker(editor):
                self.rehighlight()

    def highlightBlock(self, text):
        if self.owner.mode != "markdown" or not self.scheme:
            return
        self.setCurrentBlockState(0)
        line = text.strip()
        previous = self.previousBlockState()
        if previous == 1 or line.startswith("$$"):
            if (previous == 1 and not line.endswith("$$")) or (
                    previous != 1 and (line == "$$" or not line.endswith("$$"))):
                self.setCurrentBlockState(1)
            self.tint(0, self.currentBlock().length() - 1, "math")
        elif previous in (2, 3) or line.startswith(("```", "~~~")):
            marker = 2 if line.startswith("```") else 3 if line.startswith("~~~") else 0
            self.setCurrentBlockState(0 if previous == marker else previous if previous in (2, 3) else marker)
            self.tint(0, self.currentBlock().length() - 1, "code")
        elif self.heading.match(text):
            self.tint(0, self.currentBlock().length() - 1, "heading")
        elif len(text) <= 4096:
            for match in self.inline.finditer(text):
                start = len(text[:match.start()].encode("utf-16-le")) // 2
                self.tint(start, len(match.group().encode("utf-16-le")) // 2, match.lastgroup)

    def tint(self, start, length, name):
        fmt = QtGui.QTextCharFormat()
        fmt.setForeground(QtGui.QColor(self.colors[name][self.scheme[0]]))
        if name == "heading":
            fmt.setFontWeight(QtGui.QFont.Weight.DemiBold)
        self.setFormat(start, length, fmt)
