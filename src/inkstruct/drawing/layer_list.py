"""Drawing layer list with lightweight per-layer controls."""
from PySide6 import QtCore as C, QtGui as G, QtWidgets as W

from ..app_shell import line_icon
from ..document.line_svg import compile_svg

COLUMNS = {1: "visible", 2: "locked", 3: "writable"}
ICONS = {1: ("eye_off", "eye"), 2: ("unlock", "lock"), 3: ("pen_off", "capture")}
TIPS = {
    1: ("显示图层", "隐藏图层"),
    2: ("锁定编辑", "解除编辑锁定"),
    3: ("参与书写", "书写时忽略"),
}


def thumbnail(layer):
    pixmap = G.QPixmap(64, 64)
    pixmap.fill(G.QColor("#eef4f8"))
    painter = G.QPainter(pixmap)
    painter.setRenderHint(G.QPainter.Antialiasing)
    painter.setRenderHint(G.QPainter.SmoothPixmapTransform)
    if layer.vector:
        path = G.QPainterPath()
        for points in compile_svg(layer.data, layer.w, layer.h):
            path.moveTo(*points[0])
            for point in points[1:]:
                path.lineTo(*point)
        rect = path.boundingRect()
        ratio = 58 / max(rect.width(), rect.height(), 1)
        painter.translate(32, 32)
        painter.scale(ratio, ratio)
        painter.translate(-rect.center())
        pen = G.QPen(G.QColor("#284056"), 1.2)
        pen.setCosmetic(True)
        painter.setPen(pen)
        painter.drawPath(path)
    else:
        image = G.QImage.fromData(layer.data)
        size = image.size().scaled(58, 58, C.Qt.KeepAspectRatio)
        target = C.QRect(C.QPoint(), size)
        target.moveCenter(pixmap.rect().center())
        painter.drawImage(target, image)
    painter.end()
    return G.QIcon(pixmap)


class FlagDelegate(W.QStyledItemDelegate):
    """Draw icons over native row selection while retaining the check state model."""

    def __init__(self, parent):
        super().__init__(parent)
        self.icons = {}

    def paint(self, painter, option, index):
        state = index.data(C.Qt.CheckStateRole)
        if state is None:
            return super().paint(painter, option, index)
        opt = W.QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.features &= ~W.QStyleOptionViewItem.HasCheckIndicator
        opt.text = ""
        opt.widget.style().drawControl(W.QStyle.CE_ItemViewItem, opt, painter, opt.widget)
        color = opt.palette.color(G.QPalette.Text).name()
        checked = state == C.Qt.Checked or state == C.Qt.Checked.value
        key = ICONS[index.column()][checked], color
        if key not in self.icons:
            self.icons[key] = line_icon(*key)
        target = C.QRect(0, 0, 16, 16)
        target.moveCenter(opt.rect.center())
        mode = G.QIcon.Normal if index.data(C.Qt.UserRole) else G.QIcon.Disabled
        self.icons[key].paint(painter, target, C.Qt.AlignCenter, mode)

class LayerList(W.QTreeWidget):
    reordered = C.Signal(object, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setHeaderLabels(["名称", "可见", "锁定", "书写"])
        self.flag_press = C.QPersistentModelIndex()
        self.header().setStretchLastSection(False)
        self.header().setMinimumSectionSize(30)
        self.header().setSectionResizeMode(0, W.QHeaderView.Stretch)
        self.setIconSize(C.QSize(27, 27))
        self.setRootIsDecorated(False)
        self.setAlternatingRowColors(True)
        self.setUniformRowHeights(True)
        self.setSelectionMode(W.QAbstractItemView.ExtendedSelection)
        self.setHorizontalScrollBarPolicy(C.Qt.ScrollBarAlwaysOff)
        self.setDragDropMode(W.QAbstractItemView.InternalMove)
        self.setDropIndicatorShown(True)
        self.setDefaultDropAction(C.Qt.MoveAction)
        self.setMinimumWidth(180)
        for column in COLUMNS:
            self.header().setSectionResizeMode(column, W.QHeaderView.Fixed)
            self.header().resizeSection(column, max(33, self.fontMetrics().horizontalAdvance(self.headerItem().text(column)) + 12))
            self.setItemDelegateForColumn(column, FlagDelegate(self))

    def toggle(self, index):
        if index.data(C.Qt.UserRole):
            state = index.data(C.Qt.CheckStateRole)
            checked = state == C.Qt.Checked or state == C.Qt.Checked.value
            self.itemFromIndex(index).setCheckState(index.column(), C.Qt.Unchecked if checked else C.Qt.Checked)

    def mousePressEvent(self, event):
        index = self.indexAt(event.position().toPoint())
        if event.button() == C.Qt.LeftButton and index.column() in COLUMNS:
            self.flag_press = C.QPersistentModelIndex(index)
            self.selectionModel().setCurrentIndex(index, C.QItemSelectionModel.NoUpdate)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == C.Qt.LeftButton and self.flag_press.isValid():
            index = self.indexAt(event.position().toPoint())
            if self.flag_press == index:
                self.toggle(index)
            self.flag_press = C.QPersistentModelIndex()
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        index = self.currentIndex()
        if event.key() == C.Qt.Key_Space and index.column() in COLUMNS:
            self.toggle(index)
            event.accept()
        elif event.key() in (C.Qt.Key_Right, C.Qt.Key_Left) and index.isValid():
            column = index.column() + (1 if event.key() == C.Qt.Key_Right else -1)
            if 0 <= column <= len(COLUMNS):
                self.selectionModel().setCurrentIndex(index.siblingAtColumn(column), C.QItemSelectionModel.NoUpdate)
                event.accept()
        else:
            super().keyPressEvent(event)

    def startDrag(self, actions):
        for item in self.selectedItems():
            if not item.flags() & C.Qt.ItemIsDragEnabled:
                return
        super().startDrag(actions)

    def dropEvent(self, event):
        indicator = self.dropIndicatorPosition()
        if event.source() is not self or indicator == W.QAbstractItemView.OnItem:
            event.ignore()
            return
        target = self.itemAt(event.position().toPoint())
        row = self.indexOfTopLevelItem(target) if target else self.topLevelItemCount()
        if indicator == W.QAbstractItemView.BelowItem:
            row += 1
        ids = {item.data(0, C.Qt.UserRole) for item in self.selectedItems()}
        self.reordered.emit(ids, row)
        event.acceptProposedAction()
