"""Semantic palette and component styling for the integrated desktop."""

import sys
from pathlib import Path
from string import Template

from PySide6 import QtCore, QtGui, QtWidgets

from .studio_controls import controls
from .studio_tokens import DARK, LIGHT


THEME_KEY = "appearance_theme_v1"
THEME_MODES = {
    "system": QtCore.Qt.ColorScheme.Unknown,
    "light": QtCore.Qt.ColorScheme.Light,
    "dark": QtCore.Qt.ColorScheme.Dark,
}


def theme_preference(settings):
    mode = settings.value(THEME_KEY, "system", str)
    return mode if mode in THEME_MODES else "system"


_INDICATORS = Template("""
QAbstractSpinBox[buttonSymbols="UpDownArrows"] { padding-right: 25px; }
QAbstractSpinBox[buttonSymbols="UpDownArrows"]::up-button,
QAbstractSpinBox[buttonSymbols="UpDownArrows"]::down-button {
    subcontrol-origin: border; width: 21px; margin: 1px; border-left: 1px solid $line_subtle;
}
QAbstractSpinBox[buttonSymbols="UpDownArrows"]::up-button { subcontrol-position: top right; }
QAbstractSpinBox[buttonSymbols="UpDownArrows"]::down-button { subcontrol-position: bottom right; }
QAbstractSpinBox[buttonSymbols="UpDownArrows"]::up-button:hover,
QAbstractSpinBox[buttonSymbols="UpDownArrows"]::down-button:hover { background: $brand_subtle; }
QAbstractSpinBox[buttonSymbols="UpDownArrows"]::up-button:pressed,
QAbstractSpinBox[buttonSymbols="UpDownArrows"]::down-button:pressed { background: $selection; }
QAbstractSpinBox[buttonSymbols="UpDownArrows"]::up-arrow { image: url("$asset_dir/step-up$suffix.svg"); width: 10px; height: 7px; }
QAbstractSpinBox[buttonSymbols="UpDownArrows"]::down-arrow { image: url("$asset_dir/step-down$suffix.svg"); width: 10px; height: 7px; }
QCheckBox::indicator, QAbstractItemView::indicator {
    width: 16px; height: 16px; border: 1px solid $outline; border-radius: 4px; background: $panel;
}
QCheckBox::indicator:checked, QAbstractItemView::indicator:checked {
    background: $primary; border-color: $primary; image: url("$asset_dir/studio-check$suffix.svg");
}
QCheckBox::indicator:indeterminate, QAbstractItemView::indicator:indeterminate {
    background: $primary; border-color: $primary; image: url("$asset_dir/studio-partial$suffix.svg");
}
QCheckBox::indicator:disabled, QAbstractItemView::indicator:disabled { border-color: $line; }
QCheckBox::indicator:disabled:checked, QCheckBox::indicator:disabled:indeterminate { background: $disabled; }
QCheckBox::indicator:focus { border-color: $focus; }
QComboBox::drop-down {
    subcontrol-origin: padding; subcontrol-position: center right;
    width: 26px; border: none; background: transparent;
}
QComboBox::down-arrow, QToolButton::down-arrow, QToolButton::menu-indicator,
QPushButton::menu-indicator, QToolButton::menu-arrow {
    image: url("$asset_dir/chevron-down$suffix.svg"); width: 16px; height: 16px;
}
QToolButton::menu-indicator, QPushButton::menu-indicator { subcontrol-position: center right; }
QToolButton::menu-button { width: 20px; border: none; }
""")

WORKSPACE_CONTROL_STYLES = """
QTableView, QTreeView[inkDataTable="true"] {
    background-color: palette(base);
    alternate-background-color: palette(alternate-base);
    selection-background-color: palette(highlight);
    selection-color: palette(highlighted-text);
    gridline-color: palette(midlight);
}
QTableView QHeaderView::section, QTreeView[inkDataTable="true"] QHeaderView::section {
    background: palette(button); color: palette(button-text);
    font-weight: 600; padding: 5px 8px;
    border: 0; border-bottom: 1px solid palette(mid);
}
QTableView::item, QTreeView[inkDataTable="true"]::item {
    padding: 3px 8px; border-bottom: 1px solid palette(midlight);
}
QTableView::item:selected, QTreeView[inkDataTable="true"]::item:selected {
    background: palette(highlight); color: palette(highlighted-text);
}
QFrame#captureInputHint {
    background: palette(alternate-base); color: palette(text);
    border: 1px solid palette(link); border-radius: 5px;
}
QFrame#captureInputHint QLabel { color: palette(text); }
QPushButton#captureInputHintAction {
    color: palette(link); font-weight: 600; padding: 2px 5px;
    background: transparent; border: 1px solid transparent; border-radius: 3px;
}
QPushButton#captureInputHintAction:hover, QPushButton#captureInputHintAction:focus {
    border-color: palette(link);
}
"""


def native_style_key(platform, windows_build):
    """Choose the platform adapter independently of Qt plugin availability."""
    if platform == "windows" and windows_build >= 22000:
        return "windows11"
    return None


def studio_palette(dark):
    values = DARK if dark else LIGHT
    palette = QtGui.QPalette(QtGui.QColor(values["panel"]), QtGui.QColor(values["window"]))
    role = QtGui.QPalette.ColorRole
    for name, key in {
        "Window": "window", "Base": "rail", "AlternateBase": "card",
        "Button": "panel", "ButtonText": "text", "Text": "text", "WindowText": "text",
        "Mid": "outline", "Midlight": "line", "Highlight": "selected", "Accent": "primary",
        "HighlightedText": "onSelected", "Link": "accent", "LinkVisited": "accent",
        "PlaceholderText": "muted", "ToolTipBase": "card", "ToolTipText": "text",
    }.items():
        palette.setColor(getattr(role, name), QtGui.QColor(values[key]))
    group = QtGui.QPalette.ColorGroup.Disabled
    for key in (role.WindowText, role.Text, role.ButtonText, role.PlaceholderText):
        palette.setColor(group, key, QtGui.QColor(values["disabled"]))
    for key in (role.Button, role.Base):
        palette.setColor(group, key, QtGui.QColor(values["disabledBg"]))
    return palette


def _refresh_native_stylesheet(application):
    if not application.property("studioThemeActive"):
        return
    scheme = application.styleHints().colorScheme()
    dark = scheme == QtCore.Qt.ColorScheme.Dark
    if application.property("inkstructDesktopStyle") == "fusion":
        override = application.property("studioOverride")
        if override in ("dark", "light"):
            dark = override == "dark"
    palette = studio_palette(dark)
    if palette != application.palette():
        application.setPalette(palette)
    sheet = ""
    if application.property("studioControls"):
        sheet = WORKSPACE_CONTROL_STYLES + controls(DARK if dark else LIGHT)
        sheet += _INDICATORS.substitute(
            DARK if dark else LIGHT,
            suffix="-dark" if dark else "",
            asset_dir=(Path(__file__).parent / "editor/resources").as_posix(),
            line_subtle=palette.midlight().color().name(),
            brand_subtle=palette.alternateBase().color().name(),
            selection=palette.highlight().color().name(),
        )
    if sheet != application.styleSheet():
        application.setStyleSheet(sheet)


def use_platform_theme(application, *, windows11_accents=False, mode=None):
    """Keep the native style adapter. Share Studio colors across adapters and theme changes."""
    from .ui_behavior import protect_parameter_wheels

    build = sys.getwindowsversion().build if sys.platform == "win32" else 0
    key = native_style_key(application.platformName(), build) or "fusion"
    if application.property("inkstructDesktopStyle") != key:
        style = QtWidgets.QStyleFactory.create(key)
        application.setStyleSheet("")
        if style is None:
            key = "fusion"
            style = QtWidgets.QStyleFactory.create(key)
        if style is not None:
            application.setStyle(style)
        application.setProperty("inkstructDesktopStyle", key)
    protect_parameter_wheels(application)
    application.setProperty("studioThemeActive", True)
    application.setProperty("studioControls", windows11_accents)
    if not application.property("inkstructRefreshOnSchemeChange"):
        application.styleHints().colorSchemeChanged.connect(
            lambda: _refresh_native_stylesheet(application), QtCore.Qt.ConnectionType.QueuedConnection
        )
        application.setProperty("inkstructRefreshOnSchemeChange", True)
    if mode is not None:
        application.setProperty("studioOverride", mode)
        application.styleHints().setColorScheme(THEME_MODES[mode])
    _refresh_native_stylesheet(application)
    return key


def use_light_theme(application):
    """Standalone tools use the same controls as the integrated Windows shell."""
    use_platform_theme(application, windows11_accents=True, mode="light")


def set_tone(widget, tone):
    """Update the shared status presentation when a workflow changes state."""
    if widget.property("inkTone") != tone:
        widget.setProperty("inkTone", tone)
        widget.style().unpolish(widget)
        widget.style().polish(widget)
