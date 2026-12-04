"""Drag sources are reusable layouts; each row in a sequence is one occurrence."""

from PySide6 import QtCore, QtGui, QtWidgets as W

Qt = QtCore.Qt
MIME = "application/x-inkstruct-layout-occurrence"


class PageList(W.QListWidget):
    def __init__(self, organizer, group, title):
        super().__init__()
        self.organizer = organizer
        self.group = group
        self.marker = None
        self.setAccessibleName(title)
        self.setDragDropMode(W.QAbstractItemView.DragDrop)
        self.setDropIndicatorShown(False)
        self.setIconSize(QtCore.QSize(34, 42))
        self.setTextElideMode(Qt.ElideMiddle)
        self.setMinimumWidth(100)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self.open_menu)
        self.itemSelectionChanged.connect(self.activate)

    def activate(self):
        if self.selectedItems():
            self.organizer.focus_list(self)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        if self.currentItem():
            self.setCurrentItem(self.currentItem(), QtCore.QItemSelectionModel.ClearAndSelect)
            self.organizer.focus_list(self)

    def startDrag(self, actions):
        if not self.currentItem():
            return
        mime = QtCore.QMimeData()
        mime.setData(MIME, str(self.currentRow()).encode())
        drag = QtGui.QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(self.currentItem().icon().pixmap(self.iconSize()))
        action = Qt.CopyAction if self.group is None else Qt.MoveAction
        drag.exec(action, action)

    def source_list(self, event):
        src = event.source()
        if (
            not isinstance(src, PageList)
            or src.organizer is not self.organizer
            or not event.mimeData().hasFormat(MIME)
            or (self.group is None and src is self)
        ):
            return None
        return src

    def dragEnterEvent(self, event):
        self.dragMoveEvent(event)

    def insertion(self, pos):
        item = self.itemAt(pos)
        if not item:
            return self.count()
        return self.row(item) + int(pos.y() > self.visualItemRect(item).center().y())

    def dragMoveEvent(self, event):
        source = self.source_list(event)
        if source is None:
            event.ignore()
            return
        pos = event.position().toPoint()
        # QListWidget's standard handlers would move the underlying item twice.
        bar = self.verticalScrollBar()
        if pos.y() < 15:
            bar.setValue(bar.value() - 1)
        elif pos.y() > self.viewport().height() - 15:
            bar.setValue(bar.value() + 1)
        self.marker = self.insertion(pos)
        if self.group is None:
            self.organizer.bank_label.setText("松开以从页序移除")
        event.setDropAction(Qt.CopyAction if source.group is None else Qt.MoveAction)
        event.accept()
        self.viewport().update()

    def clear_marker(self):
        self.marker = None
        self.organizer.bank_label.setText("已导入的版式")
        self.viewport().update()

    def dragLeaveEvent(self, event):
        self.clear_marker()
        event.accept()

    def dropEvent(self, event):
        source = self.source_list(event)
        self.clear_marker()
        if source is None:
            event.ignore()
            return
        row = int(bytes(event.mimeData().data(MIME)))
        self.organizer.transfer(source, row, self, self.insertion(event.position().toPoint()))
        event.setDropAction(Qt.CopyAction if source.group is None else Qt.MoveAction)
        event.accept()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.marker is not None and self.group is not None:
            y = 1
            if self.marker < self.count():
                y = self.visualItemRect(self.item(self.marker)).top()
            elif self.count():
                y = self.visualItemRect(self.item(self.count() - 1)).bottom()
            p = QtGui.QPainter(self.viewport())
            p.setPen(QtGui.QPen(self.palette().highlight().color(), 2))
            p.drawLine(1, max(1, y), self.viewport().width() - 2, max(1, y))
            p.end()

    def open_menu(self, pos):
        item = self.itemAt(pos)
        if not item:
            return
        self.setCurrentItem(item)
        row = self.row(item)
        menu = W.QMenu(self)
        bank = self.organizer.bank
        start, loop = self.organizer.groups

        def action(label, target, index):
            menu.addAction(label, lambda: self.organizer.transfer(self, row, target, index))

        if self.group is None:
            action("添加到起始页", start, start.count())
            action("添加到循环页", loop, loop.count())
        else:
            if row:
                action("上移", self, row - 1)
            if row + 1 < self.count():
                action("下移", self, row + 2)
            other = self.organizer.groups[1 - self.group]
            action("移至循环页" if self.group == 0 else "移至起始页", other, other.count())
            action("从页序移除", bank, 0)
        menu.exec(self.viewport().mapToGlobal(pos))

    def contextMenuEvent(self, event):
        if event.reason() == QtGui.QContextMenuEvent.Keyboard and self.currentItem():
            self.open_menu(self.visualItemRect(self.currentItem()).center())
        else:
            super().contextMenuEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Menu or (
            event.key() == Qt.Key_F10 and event.modifiers() == Qt.ShiftModifier
        ):
            if self.currentItem():
                self.open_menu(self.visualItemRect(self.currentItem()).center())
            return
        if self.group is not None and self.currentRow() >= 0:
            row = self.currentRow()
            if event.key() == Qt.Key_Delete:
                self.organizer.transfer(self, row, self.organizer.bank, 0)
                return
            if event.modifiers() == Qt.AltModifier and event.key() in (Qt.Key_Up, Qt.Key_Down):
                self.organizer.transfer(
                    self, row, self, row - 1 if event.key() == Qt.Key_Up else row + 2
                )
                return
        super().keyPressEvent(event)
