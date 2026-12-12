"""Shared commands for resource lists and detail pages."""
from PySide6 import QtCore, QtGui, QtWidgets

from .app_shell import PaletteIcon


class ResourceCommandBar(QtWidgets.QWidget):
    def __init__(self, name, parent=None):
        super().__init__(parent)
        self.setObjectName("resource_command_bar")
        self.setAccessibleName(name)
        self.setStyleSheet("""
            QWidget#resource_command_bar QToolButton[resourceIcon="true"] {
                min-width: 28px; min-height: 24px; padding: 3px 6px;
                border: 1px solid transparent; background: transparent;
            }
            QWidget#resource_command_bar QToolButton[resourceIcon="true"]:hover:enabled {
                background: palette(alternate-base);
            }
            QWidget#resource_command_bar QToolButton[resourceIcon="true"]:focus {
                border-color: palette(highlight);
            }
            QWidget#resource_command_bar QToolButton[resourceIcon="true"]:pressed {
                background: palette(midlight);
            }
        """)
        self.row = QtWidgets.QHBoxLayout(self)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.row.setSpacing(6)
        self.menu = QtWidgets.QMenu(self)
        self.icon_buttons = []

    def add_widget(self, widget, stretch=0):
        self.row.addWidget(widget, stretch)
        return widget

    def add_stretch(self):
        self.row.addStretch()

    def add_icon(self, label, icon, callback, *, view=None, shortcut=None):
        command = QtGui.QAction(label, self)
        command.triggered.connect(callback)
        if shortcut:
            command.setShortcut(QtGui.QKeySequence(shortcut))
            command.setShortcutContext(QtCore.Qt.ShortcutContext.WidgetWithChildrenShortcut)
            view.addAction(command)
        button = QtWidgets.QToolButton(self)
        button.setObjectName(f"resource_{icon}")
        button.setProperty("resourceIcon", True)
        button.setDefaultAction(command)
        button.setAccessibleName(label)
        button.setToolTip(f"{label} ({shortcut})" if shortcut else label)
        button.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonIconOnly)
        button.setIconSize(QtCore.QSize(20, 20))
        button.setMinimumSize(34, 30)
        button.setAutoRaise(True)
        button.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
        PaletteIcon(button, icon, action=command, dim_disabled=True)
        self.icon_buttons.append(button)
        self.add_widget(button)
        return command

    def menu_action(self, label, callback):
        return self.menu.addAction(label, callback)

    def add_more(self):
        button = QtWidgets.QToolButton(self)
        button.setObjectName("resource_more")
        button.setText("更多")
        button.setAccessibleName("更多资源操作")
        button.setPopupMode(QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup)
        button.setMenu(self.menu)
        button.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
        return self.add_widget(button)


def bind_resource_menu(view, *commands):
    """Make the list row use the same enabled commands as the toolbar."""
    view.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)

    def show(point):
        item = view.itemAt(point)
        if item is None:
            return
        view.setCurrentItem(item)
        menu = QtWidgets.QMenu(view)
        menu.addActions(commands)
        if any(command.isVisible() for command in commands):
            menu.exec(view.viewport().mapToGlobal(point))
        menu.deleteLater()

    view.customContextMenuRequested.connect(show)
