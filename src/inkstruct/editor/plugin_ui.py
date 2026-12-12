"""Declarative plugin contributions rendered by the desktop host."""

from PySide6 import QtCore, QtGui, QtWidgets

from .plot_task_preview import PlotTaskPreview
from .plugin_catalog import PLUGIN_ERRORS


class PanelPlugins(QtCore.QObject):
    """Mount registered commands around a host-owned primary control."""

    def __init__(self, panel, row, primary):
        super().__init__(panel)
        self.panel, self.row, self.primary = panel, row, primary
        self.extra = QtWidgets.QToolButton(panel)
        self.extra.setText("更多")
        self.extra.setAccessibleName("更多书写操作")
        self.extra.setPopupMode(QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup)
        self.menu = QtWidgets.QMenu(self.extra)
        self.extra.setMenu(self.menu)
        self.menu.aboutToShow.connect(self.refresh_compute_menu)
        self.extra.hide()
        row.addWidget(self.extra)
        self.controls = []
        self.direct = []
        self.compute_menu = None
        self.generation = 0
        self.available = False
        self.dialog_open = False
        self.extra.setFixedHeight(41)
        row.parentWidget().installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() in (QtCore.QEvent.Type.Resize, QtCore.QEvent.Type.LayoutRequest):
            self.arrange()
        return False

    def set_available(self, available):
        self.available = available
        self.arrange()

    def arrange(self):
        """Keep the real start anchor; move secondary commands to More when space is tight."""
        row = self.row
        room = row.parentWidget().contentsRect().marginsRemoved(row.contentsMargins()).width()
        spacing = max(0, row.spacing())
        # Studio gives the host action and each direct plugin equal stretch.
        # Summing size hints would let a long plugin label clip in its share.
        stretched = []
        for i in range(row.count()):
            control = row.itemAt(i).widget()
            if control and not control.isHidden() and control is not self.extra and not any(
                    control is button for button, _, _ in self.direct):
                if row.stretch(i):
                    stretched.append(control.sizeHint().width())
                else:
                    room -= control.sizeHint().width() + spacing
        # The menu itself occupies space as soon as any command spills into it.
        fit = len(self.direct) if self.available else 0
        if not self.panel.next_action.isHidden():
            fit = 0
        while fit:
            need_menu = fit < len(self.direct) or len(self.menu.actions()) > len(self.direct) or any(
                declared for _, _, declared in self.direct)
            widths = stretched + [button.sizeHint().width() for button, _, _ in self.direct[:fit]]
            needed = len(widths) * (max(widths) + spacing)
            needed += self.extra.sizeHint().width() if need_menu else -spacing
            if needed <= room:
                break
            fit -= 1
        for index, (button, action, declared) in enumerate(self.direct):
            button.setVisible(index < fit)
            action.setVisible(declared or (self.available and index >= fit))
        self.extra.setVisible(self.available and not self.menu.isEmpty())

    def refresh_compute_menu(self):
        if self.compute_menu is not None:
            self.compute_menu.clear()
            self.panel.plugin_compute_actions(self.compute_menu)

    def reload(self, contributions):
        self.generation += 1
        for control, _ in self.controls:
            if isinstance(control, QtWidgets.QWidget):
                control.setObjectName("")
                control.hide()
                control.setEnabled(False)
                self.row.removeWidget(control)
                control.deleteLater()
        self.controls.clear()
        self.direct.clear()
        self.panel.studio_panel.orientation_menu.clear()
        self.menu.clear()
        for plugin in contributions:
            for command in plugin.commands:
                self.mount(command, plugin.views[command["open_view"]], plugin)
        self.compute_menu = None
        if getattr(self.panel, "plugin_compute_actions", None) and any(
                hook.startswith("plotter.") for plugin in contributions for hook in plugin.hooks or {}):
            self.compute_menu = self.menu.addMenu("写字机插件")
        self.arrange()

    def mount(self, command, view, plugin):
        if view["context"] != "plotter.page_task":
            return
        generation = self.generation
        orientation = view["kind"] == "plotter.page_orientation"

        def callback():
            if (generation != self.generation or self.dialog_open or not self.available
                    or plugin not in self.panel.plugin_catalog.active()):
                return
            if orientation:
                self.panel.open_orientation_dialog(view["title"])
            else:
                self.panel.open_plot_plugin(view, plugin)

        label = command["label"] + "…"
        required = command["enabled_when"]
        if orientation:
            heading = self.panel.studio_panel.orientation_menu.addAction(label, callback)
            self.controls.append((heading, required))
        placements = command["placements"]
        direct = next((p for p in placements if p["surface"] == "plotter.controls"
                       and p["anchor"] == "plotter.start" and p["position"] in {"after", "before"}), None)
        in_menu = any(p["surface"] == "plotter.menu" for p in placements)
        action = self.menu.addAction(label, callback)
        self.controls.append((action, required))
        if direct and len(self.direct) < 2:
            button = self.panel.button(label, callback)
            button.setObjectName("plugin-" + command["id"])
            button.setFixedHeight(41)
            button.setMinimumWidth(0)
            button.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Fixed)
            index = self.row.indexOf(self.primary)
            if direct["position"] == "after":
                index = self.row.indexOf(self.extra)
                stop = self.row.indexOf(self.panel.stop_button)
                if stop > self.row.indexOf(self.primary):
                    index = min(index, stop)
            self.row.insertWidget(index, button, 1)
            self.direct.append((button, action, in_menu))
            self.controls.append((button, required))

    def refresh(self, page_ready, busy):
        conditions = {"plotter.page_ready": page_ready and not busy}
        for control, required in self.controls:
            control.setEnabled(not busy and all(conditions.get(key, False) for key in required))
        self.extra.setEnabled(not busy)

    def open_dialog(self, view, plugin=None):
        panel = self.panel
        if (self.dialog_open or panel.busy or panel.closing or
                not panel.current_page_ready() or not panel.paper_page.strokes):
            return
        page, job, snapshot = panel.paper_page, panel.job, panel.snapshot
        profile, connection = panel.profile, panel.connection_id
        direction, registration = panel.page_orientation, panel.registration
        generation = self.generation

        def blocker():
            if generation != self.generation or (plugin and plugin not in panel.plugin_catalog.active()):
                return "插件已停用或更换，请关闭弹窗后重新选择。"
            if (panel.paper_page is not page or panel.job is not job or panel.snapshot is not snapshot
                    or panel.connection_id != connection or panel.profile != profile
                    or panel.page_orientation != direction or panel.registration != registration
                    or panel.page_list.currentRow() != page.index or not panel.current_page_ready()):
                return "书写任务已有变化，请关闭弹窗后重新选择起笔。"
            if panel.outdated_progress:
                return "此页已有旧版笔序记录。请先在写字机面板核对并清除该记录。"
            retained = bool(getattr(panel.worker, "retained_port", None))
            return panel.write_blocker(retained, panel.candidate is not None, True)[0]

        try:
            if plugin and plugin.options:
                options = panel.plugin_catalog.options_for(plugin)
                state = {key: {"initial": options.get(key, value["initial"])}
                         if type(options.get(key)) is type(value["initial"]) else value
                         for key, value in view["state"].items()}
                view = {**view, "state": state}
            order = "原笔顺" if panel.original_order.isChecked() else "路径优化"
            if direction is not None:
                order = f"旋转 {direction}° · {order}"
            dialog = PlotPluginDialog(panel, view, page, blocker, order, orientation=direction)
            panel.shutting_down.connect(dialog.reject)
        except PLUGIN_ERRORS as error:
            panel.message(f"无法打开插件界面 · {error}", error=True)
            return
        self.dialog_open = True
        try:
            if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted or dialog.selection is None:
                return
            if problem := blocker():
                panel.message(problem, error=True)
                return
            index = dialog.selection - 1
            if (job is None or len(job.strokes) != len(page.strokes) or not 0 <= index < len(job.strokes)
                    or job.strokes[index].name != page.strokes[index].stroke_id):
                panel.message("预览笔序与作业不一致，请重新打开插件。", error=True)
                return
            panel.start_writing(manual_start=index, proposal_blocker=blocker)
        finally:
            self.dialog_open = False
            dialog.deleteLater()


def sight_icon(color):
    pixmap = QtGui.QPixmap(20, 20)
    pixmap.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(pixmap)
    painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    painter.setPen(QtGui.QPen(color, 1.4))
    painter.drawEllipse(QtCore.QRectF(4.5, 4.5, 11, 11))
    for x, y, xx, yy in ((10, 1, 10, 7), (10, 13, 10, 19), (1, 10, 7, 10), (13, 10, 19, 10)):
        painter.drawLine(x, y, xx, yy)
    painter.end()
    return QtGui.QIcon(pixmap)


class PlotPluginDialog(QtWidgets.QDialog):
    def __init__(self, panel, view, page, blocker, order, *, orientation=None):
        super().__init__(panel)
        self.setWindowTitle(view["title"])
        available = self.screen().availableGeometry().size()
        self.resize(min(770, available.width() - 32), min(690, available.height() - 64))
        self.page, self.blocker = page, blocker
        self.orientation = orientation
        self.state = {key: value["initial"] for key, value in view["state"].items()}
        self.state = {key: max(1, min(len(page.strokes), value)) if type(value) is int else value
                      for key, value in self.state.items()}
        self.updates = []
        self.selection = None
        self.can_start = False
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(QtWidgets.QLabel(f"第 {page.index + 1} 页 · {order}"))
        layout.addWidget(self.build(view["root"]))
        legend = QtWidgets.QLabel("黑色：跳过　　红色：从这一笔开始　　灰色：后续笔画" if self.can_start
                                 else "黑色：之前的笔画　　红色：当前笔画　　灰色：后续笔画")
        legend.setWordWrap(True)
        layout.addWidget(legend)
        self.detail = QtWidgets.QLabel()
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail)
        timer = QtCore.QTimer(self, interval=200)
        timer.timeout.connect(self.refresh)
        timer.start()
        self.refresh()
        slider = self.findChild(QtWidgets.QSlider)
        if slider:
            slider.setFocus()

    def assign(self, name, value):
        self.state[name] = value
        self.refresh()

    def refresh(self):
        reason = self.blocker() if self.can_start else ""
        self.detail.setText(reason)
        self.detail.setVisible(bool(reason))
        for sync in self.updates:
            sync(reason)

    def build(self, node):
        kind = node["type"]
        if kind in {"column", "row", "group"}:
            widget = QtWidgets.QGroupBox(node.get("label", "")) if kind == "group" else QtWidgets.QWidget()
            layout = (QtWidgets.QHBoxLayout if kind == "row" else QtWidgets.QVBoxLayout)(widget)
            layout.setContentsMargins(0, 0, 0, 0)
            for child in node["children"]:
                control = self.build(child)
                layout.addWidget(control, int(child["type"] in {"plot_preview", "slider"}))
        elif kind == "plot_preview":
            widget = PlotTaskPreview(self.page)
            if self.orientation == 180:
                widget.rotate(180)
            def update_preview(_):
                ordinal, follow = self.state[node["cursor"]], self.state[node["follow"]]
                if widget.selected != ordinal - 1:
                    widget.select(ordinal)
                if widget.following != follow:
                    widget.set_follow(follow)
            self.updates.append(update_preview)
        elif kind in {"slider", "step_button"}:
            name = node["binding"]
            low, high = node["min"], len(self.page.strokes)
            if kind == "slider":
                widget = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
                widget.setAccessibleName(node["label"])
                widget.setRange(low, high)
                widget.setSingleStep(1)
                widget.setPageStep(max(1, high // 20))
                widget.valueChanged.connect(lambda value: self.assign(name, value))
                def update_slider(_):
                    with QtCore.QSignalBlocker(widget):
                        widget.setValue(self.state[name])
                    widget.setAccessibleDescription(f"第 {self.state[name]} / {high} 笔")
                self.updates.append(update_slider)
            else:
                delta = node["delta"]
                widget = QtWidgets.QToolButton()
                compact = widget.fontMetrics().horizontalAdvance(node["label"]) > 80
                widget.setText(("−" if delta < 0 else "+") if compact else node["label"])
                widget.setAccessibleName(node["label"])
                widget.setToolTip(node["label"])
                widget.clicked.connect(lambda: self.assign(name, max(low, min(high, self.state[name] + delta))))
                self.updates.append(lambda _: widget.setEnabled(low <= self.state[name] + delta <= high))
        elif kind == "toggle_icon":
            name = node["binding"]
            widget = QtWidgets.QToolButton()
            widget.setAccessibleName(node["label"])
            widget.setToolTip(node["label"])
            if node["icon"] == "crosshair":
                widget.setIcon(sight_icon(widget.palette().color(QtGui.QPalette.ColorRole.ButtonText)))
                if widget.fontMetrics().horizontalAdvance(node["label"]) <= 100:
                    widget.setText(node["label"])
                    widget.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            else:
                widget.setText(node["label"])
            widget.setCheckable(True)
            widget.setChecked(self.state[name])
            widget.toggled.connect(lambda value: self.assign(name, value))
        elif kind == "label":
            widget = QtWidgets.QLabel()
            def update_label(_):
                text = node["format"].replace("{context.total_strokes}", str(len(self.page.strokes)))
                for key, value in self.state.items():
                    text = text.replace("{" + key + "}", str(value))
                widget.setText(text)
            widget.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            self.updates.append(update_label)
        else:
            widget = QtWidgets.QPushButton(node["label"])
            widget.setAutoDefault(False)
            if node["style"] == "primary":
                widget.setProperty("inkRole", "primary")
            if node["action"] == "view.close":
                widget.clicked.connect(self.reject)
            else:
                self.can_start = True
                def submit():
                    if not self.blocker():
                        ordinal = self.state[node["selection_ref"]]
                        if 1 <= ordinal <= len(self.page.strokes):
                            self.selection = ordinal
                            self.accept()
                widget.clicked.connect(submit)
                self.updates.append(lambda reason: widget.setEnabled(not reason))
        widget.setObjectName(node["id"])
        return widget
