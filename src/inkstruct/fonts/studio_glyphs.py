"""Studio glyph views. Paths are normalized font trajectories, never system glyphs."""

from PySide6 import QtCore, QtGui, QtWidgets

from ..studio_tokens import TYPE


def _tile(painter, rect, palette, selected, hover):
    base = palette.alternateBase().color() if hover else palette.base().color()
    accent = palette.link().color()
    painter.fillRect(rect, palette.highlight() if selected else base)
    painter.setBrush(QtCore.Qt.NoBrush)
    if selected:
        painter.setPen(QtGui.QPen(accent, 2))
        painter.drawRect(rect.adjusted(1, 1, -1, -1))
    else:
        edge = palette.mid().color()
        edge.setAlpha(110)
        painter.setPen(edge)
        painter.drawRect(rect.adjusted(0, 0, -1, -1))
    return palette.highlightedText().color() if selected else palette.text().color()


class GlyphDelegate(QtWidgets.QStyledItemDelegate):
    def sizeHint(self, option, index):
        return self.parent().gridSize()

    def paint(self, painter, option, index):
        from .character_ui import INK_ROLE, paint_ink

        state = QtWidgets.QStyle.StateFlag
        selected = bool(option.state & (state.State_Selected | state.State_HasFocus))
        painter.save()
        rect = option.rect
        ink = _tile(painter, rect, option.palette, selected, option.state & state.State_MouseOver)
        tile = index.data(INK_ROLE)
        paint_ink(painter, QtCore.QRectF(rect.adjusted(6, 6, -6, -23)), tile.ink, ink, 1.6)
        font = option.font
        font.setPixelSize(TYPE["caption"][0])
        painter.setFont(font)
        painter.setPen(ink if selected else option.palette.placeholderText().color())
        painter.drawText(rect.adjusted(1, rect.height() - 24, -1, -3), QtCore.Qt.AlignCenter,
                         f"U+{ord(index.data()):04X}")
        painter.restore()


class GlyphGrid(QtWidgets.QListView):
    def resizeEvent(self, event):
        width = max(1, event.size().width())
        cell = min(108, width // max(1, round(width / 92)))
        size = QtCore.QSize(cell, 98)
        if self.gridSize() != size:
            self.setGridSize(size)
        super().resizeEvent(event)


class SampleDelegate(QtWidgets.QStyledItemDelegate):
    def paint(self, painter, option, index):
        from .character_ui import paint_ink

        state = QtWidgets.QStyle.StateFlag
        painter.save()
        rect = option.rect.adjusted(2, 2, -2, -2)
        ink = _tile(painter, rect, option.palette, option.state & state.State_Selected,
                    option.state & state.State_MouseOver)
        paint_ink(painter, QtCore.QRectF(rect.adjusted(4, 4, -4, -4)),
                  index.data(QtCore.Qt.UserRole), ink, 1.5)
        painter.restore()


def sample_strip():
    strip = QtWidgets.QListWidget()
    strip.setAccessibleName("比较同一字符的样本")
    strip.setFlow(QtWidgets.QListView.LeftToRight)
    strip.setHorizontalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
    strip.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
    strip.setFrameShape(QtWidgets.QFrame.NoFrame)
    strip.setGridSize(QtCore.QSize(72, 64))
    strip.setItemDelegate(SampleDelegate(strip))
    strip.setFixedHeight(64 + strip.horizontalScrollBar().sizeHint().height())
    strip.setMouseTracking(True)
    return strip


class StrokeStudy(QtWidgets.QWidget):
    """Show the stored stroke sequence at a fixed pace, independent of timing metadata."""

    def __init__(self):
        super().__init__()
        self.ink = ()
        self.setMinimumHeight(150)
        self.setMaximumHeight(248)
        self.setAccessibleName("所选样本的手写笔迹")
        self.play = QtWidgets.QPushButton("播放笔顺")
        self.play.setToolTip("按照样本笔顺逐笔显示，匀速演示")
        self.play.clicked.connect(self.toggle)
        self.timer = QtCore.QTimer(self, interval=380)
        self.timer.timeout.connect(self.advance)
        self.count = 0

    def set_ink(self, ink):
        self.ink = ink
        self.stop()
        self.play.setVisible(bool(ink))

    def hideEvent(self, event):
        self.stop()
        super().hideEvent(event)

    def stop(self):
        self.timer.stop()
        self.count = len(self.ink)
        self.play.setText("播放笔顺")
        self.update()

    def toggle(self):
        if self.timer.isActive():
            self.stop()
        elif self.ink:
            self.count = 0
            self.play.setText("结束演示")
            self.timer.start()
            self.update()

    def advance(self):
        self.count += 1
        if self.count > len(self.ink):
            self.stop()
        self.update()

    def paintEvent(self, event):
        from .character_ui import paint_ink

        palette = self.palette()
        painter = QtGui.QPainter(self)
        size = min(self.width(), self.height()) - 2
        rect = QtCore.QRectF((self.width() - size) / 2, (self.height() - size) / 2, size, size)
        painter.fillRect(rect, palette.alternateBase())
        line = palette.mid().color()
        line.setAlpha(128)
        painter.setPen(line)
        painter.drawRect(rect)
        painter.drawLine(rect.center().x(), rect.top(), rect.center().x(), rect.bottom())
        painter.drawLine(rect.left(), rect.center().y(), rect.right(), rect.center().y())
        painter.setPen(QtGui.QPen(line, 1, QtCore.Qt.DashLine))
        painter.drawLine(rect.topLeft(), rect.bottomRight())
        painter.drawLine(rect.topRight(), rect.bottomLeft())
        paint_ink(painter, rect, self.ink[:self.count], palette.text().color(), 2.6)
        painter.end()
