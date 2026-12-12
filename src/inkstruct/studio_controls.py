"""Reusable widget rules for the Studio shell, embedded tools and child dialogs."""

from string import Template

from .studio_tokens import FOCUS, HEIGHT, PADDING, RADIUS, TYPE, type_rule

_CONTROLS = Template("""
QWidget { font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif; font-size: ${body_size}px; }
QLabel { background: transparent; }
QToolButton[popupMode="InstantPopup"][inkRole="link"] { padding-right: 14px; }
QToolButton[inkRole="link"]::menu-indicator { subcontrol-position: center right; }
QLabel[inkRole="title"] { $page color: $title; }
QLabel[inkRole="panelTitle"], QLabel#template_selected_summary { $panelTitle color: $title; }
QLabel[inkRole="sectionTitle"], QGroupBox::title { $section color: $title; }
QLabel[inkRole="hint"], QLabel[inkRole="caption"] { $caption color: $muted; }
QLabel[inkRole="status"] { $caption padding: 2px 0; }
QLabel[inkTone="warning"] { color: $warning; }
QLabel[inkTone="danger"] { color: $danger; }
QLabel[inkTone="success"] { color: $success; }
QGroupBox { border: 1px solid $line; border-radius: ${section_radius}px; margin-top: 10px; padding-top: 10px; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; }
QWidget[inkRole="card"] { background: $card; border: 1px solid $line; border-radius: ${section_radius}px; }
QCheckBox[inkRole="characterGroup"] { $section color: $title; }
QFrame[inkRole="characterGrid"] { background: $card; border-radius: ${radius}px; }
QToolButton[inkRole="character"] {
    min-width: 34px; min-height: 34px; padding: 0; font-size: 18px;
    background: $panel; color: $text; border: 1px solid $line; border-radius: ${radius}px;
}
QToolButton[inkRole="character"]:checked:enabled { background: $primary; color: $onPrimary; border-color: $primary; }
QToolButton[inkRole="character"]:hover:enabled { border-color: $accent; }
QPushButton, QToolButton[inkRole="primary"], QToolButton[inkRole="compact"] {
    $button min-height: ${normal_h}px; padding: 0 ${pad}px; border: 1px solid $outline;
    border-radius: ${radius}px; background: $panel; color: $text;
}
QPushButton[inkRole="compact"], QToolButton[inkRole="compact"] { min-height: ${compact_h}px; padding: 0 8px; }
QPushButton:flat, QPushButton[inkRole="link"], QToolButton[inkRole="link"] {
    color: $accent; background: transparent; border: 1px solid transparent; min-height: ${compact_h}px; padding: 0 4px;
}
QPushButton:enabled:hover, QToolButton[inkRole="compact"]:enabled:hover,
QPushButton[inkRole="link"]:enabled:hover { background: $card; border-color: $accent; }
QPushButton[inkRole="choice"], QToolButton[inkRole="choice"] {
    min-height: ${row_h}px; border: 1px solid transparent; border-radius: ${radius}px;
    padding: 0 6px; color: $text; background: $card;
}
QPushButton:enabled:checked, QToolButton:enabled:checked, QToolButton[inkRole="compact"]:checked, QPushButton:enabled:pressed,
QToolButton[inkRole="choice"]:checked, QPushButton[inkRole="choice"]:checked {
    color: $onSelected; background: $selected; border-color: $accent;
}
QPushButton[inkRole="primary"]:enabled, QToolButton[inkRole="primary"]:enabled, QPushButton#primaryButton:enabled {
    $cta background: $primary; color: $onPrimary; border-color: $primary; min-height: ${primary_h}px;
}
QPushButton[inkRole="primary"]:enabled:hover, QToolButton[inkRole="primary"]:enabled:hover,
QPushButton#primaryButton:enabled:hover { background: $hover; }
QPushButton[inkRole="primary"]:enabled:pressed, QToolButton[inkRole="primary"]:enabled:pressed,
QPushButton#primaryButton:enabled:pressed { background: $pressed; }
QPushButton[inkRole="danger"]:enabled { color: $danger; background: $dangerBg; border-color: $danger; }
QPushButton[inkRole="danger"]:enabled:hover { color: $dangerBg; background: $danger; }
QPushButton:disabled, QToolButton[inkRole="compact"]:disabled, QToolButton[inkRole="primary"]:disabled {
    background: $disabledBg; color: $disabled; border-color: $line;
}
QPushButton[inkRole="primary"]:disabled, QToolButton[inkRole="primary"]:disabled { $cta min-height: ${primary_h}px; }
QLineEdit, QComboBox, QAbstractSpinBox {
    color: $text; background: $rail; selection-color: $onSelected; selection-background-color: $selected;
    border: 1px solid $outline; border-radius: ${radius}px; min-height: ${normal_h}px; padding: 0 6px;
}
QComboBox QLineEdit, QAbstractSpinBox QLineEdit {
    background: transparent; border: none; padding: 0; min-height: 0;
}
QLineEdit:disabled, QComboBox:disabled, QAbstractSpinBox:disabled { color: $disabled; background: $disabledBg; }
QPushButton:focus, QPushButton[inkRole]:focus:enabled, QToolButton[inkRole]:focus:enabled {
    outline: ${ring}px solid $focus; outline-offset: ${gap}px;
    border-color: $focus;
}
QLineEdit:focus, QComboBox:focus, QAbstractSpinBox:focus, QPlainTextEdit[inkRole="sourceEditor"]:focus {
    border-color: $focus;
}
QLineEdit[inkInvalid="true"], QAbstractSpinBox[inkInvalid="true"] { border-color: $danger; }
*[settingsSearchHit="true"] { border-color: $warning; }
QTabBar::tab { background: transparent; color: $muted; border: 0; border-bottom: 2px solid transparent; padding: 7px 10px; }
QTabBar::tab:hover { background: $card; }
QTabBar::tab:selected { color: $accent; border-bottom-color: $accent; font-weight: 600; }
QTabWidget::pane { border: 0; }
QPlainTextEdit[inkRole="sourceEditor"] { $editor background: $rail; border: 1px solid $line; border-radius: ${radius}px; }
QAbstractItemView, QMenu { selection-color: $onSelected; selection-background-color: $selected; }
QListView::item:selected, QTreeView::item:selected, QTableView::item:selected, QMenu::item:selected {
    color: $onSelected; background: $selected;
}
QWidget#inkstruct_shell, QMainWindow#layout_workspace, QDockWidget { background: $panel; }
QWidget#capture_writer_panel { background: $card; border: 1px solid $line; border-radius: ${section_radius}px; }
QWidget[inkRole="previewSurface"] { background: $canvas; color: $title; }
QToolTip { background: $card; color: $text; border: 1px solid $outline; padding: 4px; }
""")


def controls(colors):
    sizes = {key: type_rule(key) for key in TYPE}
    return _CONTROLS.substitute(
        colors, **sizes, ring=FOCUS["width"], gap=FOCUS["gap"], body_size=TYPE["body"][0], radius=RADIUS["control"],
        section_radius=RADIUS["section"], pad=PADDING["buttonInline"],
        normal_h=HEIGHT["control"] - 2, compact_h=HEIGHT["compact"] - 2,
        primary_h=HEIGHT["primary"] - 2, row_h=HEIGHT["row"] - 2,
    )
