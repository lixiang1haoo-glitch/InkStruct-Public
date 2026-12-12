"""Local dialog surfaces for Studio. Keep native editors and platform palettes intact."""

from pathlib import Path
from string import Template

from PySide6 import QtCore, QtGui, QtWidgets

from .studio_tokens import DARK, colors


_RULES = Template("""
QDialog[studioSurface="true"] { background: $window; color: $text; }
QScrollArea#settingsPage { border: none; background: $window; }
QWidget[studioRole="settingsBody"] { background: $group; border-radius: 10px; }
QWidget[studioRole="card"], QGroupBox {
    background: $group; border: 1px solid $line; border-radius: 10px;
}
QGroupBox { margin-top: 5px; padding: 27px 4px 4px; }
QGroupBox::title {
    subcontrol-origin: margin; subcontrol-position: top left; left: 14px; top: 14px;
    color: $title; font-size: 15px; font-weight: 600;
}
QLabel[studioRole="title"], QLabel[inkRole="title"] {
    font-size: 22px; font-weight: 600; color: $title;
}
QLabel[studioRole="section"], QLabel[inkRole="sectionTitle"] {
    font-size: 15px; font-weight: 600; color: $title;
}
QLabel[studioRole="subtitle"] { font-weight: 600; color: $text; }
QLabel[studioRole="note"], QLabel[inkRole="hint"] { font-size: 13px; color: $muted; }
QLabel[studioRole="success"] { color: $success; }
QLabel[studioRole="warning"] { color: $warning; }
QLabel[studioRole="error"] { color: $danger; }
QListWidget { background: $group; border: 1px solid $line; border-radius: 8px; padding: 4px; }
QListWidget::item { padding: 7px 5px; color: $text; border-radius: 5px; }
QListWidget::item:hover { background: $card; }
QListWidget::item:selected { background: $selected; color: $onSelected; font-weight: 600; }
QTabBar#settingsScopes::tab {
    color: $muted; padding: 8px 14px; background: transparent; border: none;
    border-bottom: 2px solid $line;
}
QTabBar#settingsScopes::tab:hover { background: $card; }
QTabBar#settingsScopes::tab:selected { background: $selected; color: $onSelected; border-color: $onSelected; font-weight: 600; }
""")


class DisclosureButton(QtWidgets.QToolButton):
    """Use the button's own checked state to select the matching Studio chevron."""

    def __init__(self, title, *, expanded=False):
        super().__init__()
        self.setText(title)
        self.setCheckable(True)
        self.setChecked(expanded)
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        self.setIconSize(QtCore.QSize(16, 16))
        self._set_chevrons()

    def _set_chevrons(self):
        assets = Path(__file__).parent / "editor/resources"
        suffix = "-dark" if colors(self.palette()) is DARK else ""
        icon = QtGui.QIcon()
        for direction, state in (("right", QtGui.QIcon.Off), ("down", QtGui.QIcon.On)):
            icon.addFile(str(assets / f"chevron-{direction}{suffix}.svg"), QtCore.QSize(), QtGui.QIcon.Normal, state)
        self.setIcon(icon)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QtCore.QEvent.PaletteChange:
            self._set_chevrons()


class _DialogTheme(QtCore.QObject):
    def refresh(self):
        dialog = self.parent()
        palette = QtWidgets.QApplication.palette()
        values = colors(palette)
        style = _RULES.substitute(values, group=values["card" if values is DARK else "panel"])
        if dialog.styleSheet() != style:
            dialog.setStyleSheet(style)

    def eventFilter(self, watched, event):
        if event.type() == QtCore.QEvent.Type.ApplicationPaletteChange:
            self.refresh()
        return False


def apply_studio_style(dialog):
    dialog.setProperty("studioSurface", True)
    dialog._studio_theme = _DialogTheme(dialog)
    dialog.installEventFilter(dialog._studio_theme)
    dialog._studio_theme.refresh()
