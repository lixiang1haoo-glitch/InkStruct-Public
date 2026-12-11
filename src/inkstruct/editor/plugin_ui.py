"""Declarative plugin contributions rendered by the desktop host."""

from PySide6 import QtCore, QtGui, QtWidgets

from .plot_task_preview import PlotTaskPreview


class PanelPlugins:
    """Mount registered commands around a host-owned primary control."""

    def __init__(self, panel, row, primary):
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
        self.compute_menu = None

    def refresh_compute_menu(self):
        if self.compute_menu is not None:
            self.compute_menu.clear()
            self.panel.plugin_compute_actions(self.compute_menu)

    def reload(self, contributions):
        for control, _ in self.controls:
            if isinstance(control, QtWidgets.QWidget):
                control.setObjectName("")
                control.hide()
                self.row.removeWidget(control)
                control.deleteLater()
        self.controls.clear()
        self.menu.clear()
        for plugin in contributions:
            for command in plugin.commands:
                self.mount(command, plugin.views[command["open_view"]], plugin)
        self.compute_menu = None
        if getattr(self.panel, "plugin_compute_actions", None) and any(
                hook.startswith("plotter.") for plugin in contributions for hook in plugin.hooks or {}):
            self.compute_menu = self.menu.addMenu("写字机插件")
        self.extra.setVisible(not self.menu.isEmpty())

    def mount(self, command, view, plugin):
        if view["kind"] == "plotter.page_orientation":
            callback = lambda: self.panel.open_orientation_dialog(view["title"])
        elif view["kind"] == "plotter.pressure_mapping":
            callback = lambda: self.panel.open_pressure_dialog(plugin, view["title"])
        else:
            callback = lambda: self.panel.open_plot_plugin(view, plugin) if plugin.options else self.panel.open_plot_plugin(view)
        placements = command["placements"]
        direct = next((p for p in placements if p["surface"] == "plotter.controls"
                       and p["anchor"] == "plotter.start" and p["position"] in {"after", "before"}), None)
        count = sum(isinstance(w, QtWidgets.QPushButton) for w, _ in self.controls)
        if direct and count < 2:
            button = self.panel.button(command["label"] + "…", callback)
            button.setObjectName("plugin-" + command["id"])
            index = self.row.indexOf(self.primary)
            if direct["position"] == "after":
                index = self.row.indexOf(self.extra)
                stop = self.row.indexOf(self.panel.stop_button)
                index = min(index, stop) if stop >= 0 else index
            self.row.insertWidget(index, button)
            self.controls.append((button, command["enabled_when"]))
        in_menu = any(p["surface"] == "plotter.menu" for p in placements)
        if in_menu or (direct and count >= 2 and direct["overflow"] == "more"):
            action = self.menu.addAction(command["label"] + "…", callback)
            self.controls.append((action, command["enabled_when"]))

    def refresh(self, page_ready, busy):
        conditions = {"plotter.page_ready": page_ready and not busy}
        for control, required in self.controls:
            control.setEnabled(not busy and all(conditions.get(key, False) for key in required))
        self.extra.setEnabled(not busy)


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
    def __init__(self, panel, view, page, blocker, order):
        super().__init__(panel)
        self.setWindowTitle(view["title"])
        self.resize(770, 690)
        self.page, self.blocker = page, blocker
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
                widget.setText("−" if delta < 0 else "+")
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
