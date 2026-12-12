"""Compact studio navigation. All commands delegate to the owning page."""
from PySide6 import QtCore as C, QtGui as G, QtWidgets as W

from string import Template

from .app_shell import line_icon
from .studio_tokens import colors


_RAIL = Template("""
QFrame#app_navigation { background: $rail; border: 0; }
QFrame#app_navigation QToolButton {
    color: $muted; background: transparent; border: 2px solid transparent;
    border-radius: 9px; font-size: 13px; padding: 1px; min-height: 0;
}
QFrame#app_navigation QToolButton:hover { background: $card; color: $title; }
QFrame#app_navigation QToolButton:checked { background: $selected; color: $onSelected; font-weight: 600; }
QFrame#app_navigation QToolButton:focus { border-color: $focus; }
QFrame#app_navigation QToolButton::menu-indicator { image: none; width: 0; }
QFrame#app_navigation QFrame#rail_divider { background: $line; border: 0; }
""")


class StudioNavigation(C.QObject):
    def __init__(self, window, column):
        super().__init__(window)
        self.window = window
        rail = window.shell_sidebar
        self.icons = []
        window.tabs.setStyleSheet("""
            QTabWidget#inkstruct_modules::pane { border: none; }
            QMainWindow#layout_workspace QTabBar::tab {
                background: transparent; color: palette(window-text);
                padding: 7px 9px; border: 0; border-bottom: 2px solid transparent;
            }
            QMainWindow#layout_workspace QTabBar::tab:selected {
                color: palette(link); border-bottom-color: palette(highlight); font-weight: 600;
            }
            QMainWindow#layout_workspace QTabBar::tab:hover { background: palette(alternate-base); }
            QMainWindow#layout_workspace > QTabBar::tab {
                font-size: 14px; padding: 0 11px; height: 43px;
            }
            QMainWindow#layout_workspace > QTabBar::tab:selected {
                color: palette(link); border-bottom: 2px solid palette(link);
            }
            QMainWindow#layout_workspace QTabWidget::pane { border: none; }
            QMainWindow#layout_workspace QMenuBar::item { padding: 5px 10px; }
            QMainWindow#layout_workspace QMenuBar::item:selected {
                color: palette(highlighted-text); background: palette(highlight);
            }
            QMainWindow#layout_workspace QSplitter::handle { background: palette(midlight); width: 1px; }
            QMainWindow#layout_workspace QSplitter::handle:hover { background: palette(highlight); }
            QLabel#studio_document_title { font-size: 17px; font-weight: 600; }
        """)
        column.setContentsMargins(8, 12, 8, 10)
        column.setSpacing(4)
        # Let the rail shrink before switching to the compact library menu.
        rail.setSizePolicy(W.QSizePolicy.Fixed, W.QSizePolicy.Ignored)
        self.order = []

        def insert(button, key):
            button.setToolButtonStyle(C.Qt.ToolButtonTextUnderIcon)
            button.setIconSize(C.QSize(20, 20))
            button.setFocusPolicy(C.Qt.StrongFocus)
            self.icons.append((button, key))
            button.setFixedSize(56, 54)
            button.installEventFilter(self)
            self.order.append(button)
            column.addWidget(button)

        nav = window.navigation_buttons
        for index in (0, 1, 3, 6):
            insert(nav[index], nav[index].objectName().removeprefix("navigate_"))
        column.addStretch()
        divider = W.QFrame()
        divider.setObjectName("rail_divider")
        divider.setFixedSize(34, 1)
        column.addSpacing(4)
        column.addWidget(divider, 0, C.Qt.AlignHCenter)
        column.addSpacing(4)
        panel = getattr(window.editor, "machine_panel", None)
        if panel is not None:
            self.job = W.QToolButton()
            self.job.setObjectName("return_to_machine_job")
            self.job.setAutoRaise(True)
            self.job.setFocusPolicy(C.Qt.StrongFocus)
            window.statusBar().addPermanentWidget(self.job)
            self.job.clicked.connect(self.return_to_job)
            # The sidebar can be hidden by a tab switch. Mirror only active
            # motion, never a future "start" action on the reused main button.
            self.job_pause = W.QPushButton()
            self.job_stop = W.QPushButton("停止")
            self.job_pause.setProperty("inkRole", "compact")
            self.job_stop.setProperty("inkRole", "danger")
            for control in (self.job_pause, self.job_stop):
                window.statusBar().addPermanentWidget(control)
                control.installEventFilter(self)
            self.job_pause.clicked.connect(self.pause_motion)
            self.job_stop.clicked.connect(self.stop_motion)
            self.job_timer = C.QTimer(self, interval=150)
            self.job_timer.timeout.connect(self.sync_job)
            panel.machine_state.connect(self.sync_job)
            panel.progress.valueChanged.connect(self.sync_job)
            self.sync_job()

        self.more = W.QToolButton()
        self.more.setObjectName("studio_more")
        self.more.setText("更多")
        self.more.setAccessibleName("更多工作区")
        self.more.setPopupMode(W.QToolButton.InstantPopup)
        menu = W.QMenu(self.more)
        self.more.setMenu(menu)
        self.extra = {}
        for index in (5, 2, 4, 7):
            item = nav[index]
            insert(item, item.objectName().removeprefix("navigate_"))
            action = menu.addAction(item.toolTip(), item.click)
            action.setCheckable(True)
            self.extra[index] = action
        insert(self.more, "modules")
        self.more.setCheckable(True)
        column.addSpacing(6)
        insert(window.settings_button, "settings")
        self.refresh_colors()
        self.palette_timer = C.QTimer(self, singleShot=True)
        self.palette_timer.timeout.connect(self.refresh_colors)
        window.installEventFilter(self)
        rail.installEventFilter(self)
        window.tabs.currentChanged.connect(self.update_rail)
        self.update_rail()

    def refresh_colors(self):
        values = colors(W.QApplication.palette())
        sheet = _RAIL.substitute(values)
        if self.window.shell_sidebar.styleSheet() == sheet:
            return
        self.window.shell_sidebar.setStyleSheet(sheet)
        for button, key in self.icons:
            icon = line_icon(key, values["muted"])
            active = line_icon(key, values["onSelected"])
            for size in (20, 40, 60):
                icon.addPixmap(active.pixmap(size), G.QIcon.Normal, G.QIcon.On)
            button.setIcon(icon)

    def eventFilter(self, watched, event):
        if watched is self.window and event.type() in (C.QEvent.ApplicationPaletteChange, C.QEvent.PaletteChange):
            self.palette_timer.start(0)
        if watched is self.window.shell_sidebar and event.type() == C.QEvent.Resize:
            self.update_rail()
        if watched is getattr(self, "job_pause", None) and (
                event.type() == C.QEvent.MouseButtonDblClick
                or (event.type() == C.QEvent.KeyPress and event.isAutoRepeat())):
            return True
        # QButtonGroup normally skips unselected entries when tabbing.
        if (event.type() == C.QEvent.KeyPress and event.key() in (C.Qt.Key_Tab, C.Qt.Key_Backtab)
                and event.modifiers() in (C.Qt.NoModifier, C.Qt.ShiftModifier)):
            visible = [b for b in self.order if b.isVisible() and b.isEnabled()]
            if watched in visible:
                back = event.key() == C.Qt.Key_Backtab or event.modifiers() == C.Qt.ShiftModifier
                index = visible.index(watched) + (-1 if back else 1)
                if 0 <= index < len(visible):
                    visible[index].setFocus(C.Qt.BacktabFocusReason if back else C.Qt.TabFocusReason)
                    return True
        return False

    def update_rail(self):
        w = self.window
        height = w.shell_sidebar.height()
        compact = height < 488
        current = w.tabs.currentIndex()
        focused = W.QApplication.focusWidget()
        self.more.setVisible(compact)
        for index, action in self.extra.items():
            w.navigation_buttons[index].setVisible(not compact)
            action.setChecked(index == current)
        if compact and focused in (w.navigation_buttons[i] for i in self.extra):
            self.more.setFocus()
        elif not compact and focused is self.more:
            w.navigation_buttons[current].setFocus()
        self.more.setChecked(current in self.extra)
        self.more.setText(w.navigation_buttons[current].text() if current in self.extra else "更多")
        self.more.setToolTip("更多工作区 · 样本库、字体库、模板库、插件库")
        # Reserve the margins, divider and gaps before sizing the two groups.
        count = 6 if compact else 9
        available = height - 92
        button_height = max(44, min(54, available // count))
        for button in self.order:
            button.setFixedHeight(button_height)

    def pause_motion(self):
        from .editor.machine_motion_view import motion_view

        panel = self.window.editor.machine_panel
        state = motion_view(panel)
        if (state and state.primary_enabled and self.job_pause.text() == state.primary_text
                and panel.write_button.isEnabled()):
            panel.toggle_pause()
        self.sync_job()

    def stop_motion(self):
        from .editor.machine_motion_view import motion_view

        panel = self.window.editor.machine_panel
        state = motion_view(panel)
        if state and state.stop_enabled:
            panel.stop_button.click()
        self.sync_job()

    def sync_job(self):
        from .editor.machine_motion_view import motion_view

        panel = self.window.editor.machine_panel
        label = {"write": "书写中", "dry": "试走中", "page-return": "回停中"}.get(panel.busy)
        if label and panel.motion_phase == "paused":
            label = "已暂停"
        elif not panel.busy and panel.device and panel.page_history.summary(panel).next_index is not None:
            label = "待换纸"
        active = panel.busy in {"write", "dry", "page-return"}
        if active != self.job_timer.isActive():
            if active:
                self.job_timer.start()
            else:
                self.job_timer.stop()
        state = motion_view(panel) if active else None
        mirror = bool(state and (not panel.stop_button.isVisible() or panel.stop_button.visibleRegion().isEmpty()))
        self.job_pause.setVisible(mirror)
        self.job_stop.setVisible(mirror)
        if mirror:
            self.job_pause.setText(state.primary_text)
            self.job_pause.setEnabled(state.primary_enabled)
            self.job_stop.setEnabled(state.stop_enabled)
        self.job.setVisible(bool(label))
        if label:
            page = panel.paper_page
            text = f"{label} · 第 {page.index + 1} 页" if page else label
            if state and state.percent is not None:
                text += f" · {state.percent}%"
            self.job.setText(text + " · 返回作业")
            self.job.setToolTip(panel.progress.text() if panel.busy else "核对下一页摆放方向")

    def return_to_job(self):
        w = self.window
        owner = w.drawing if w.drawing.owns_panel else w.editor
        w.tabs.setCurrentWidget(owner)
        if w.tabs.currentWidget() is not owner:
            return
        if owner is w.drawing:
            owner.show_preparation()
        else:
            owner.machine_dock.show()
            owner.machine_dock.raise_()
