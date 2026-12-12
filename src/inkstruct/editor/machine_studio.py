"""The studio dock presents the shared MachinePanel, including its live plugin row."""

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W

from ..app_shell import PaletteIcon, line_icon
from ..settings_pages import section
from .machine_illustrations import TaskIllustration
from .machine_motion_view import motion_view
from .machine_task import Task, minutes, stationary_task
from .machine_widgets import (Measurements, MotionMetrics, PageHeader, change_tone,
                              dock_colors, dock_style, row, separator, text)
from .position_nudge import ZFeedSpinBox


class StudioPanel(C.QObject):
    def __init__(self, panel, root, controls, actions):
        super().__init__(panel)
        self.panel = panel
        self.summary_key = None
        self.last_task = None
        self.last_style = None
        # These widgets remain targets of the controller and device dialogs. They have
        # separate, compact presentations here, and must never appear as top-level windows.
        backend = W.QWidget(panel)
        backend.hide()
        for control in (panel.progress, panel.primary_hint, panel.estimate_label, panel.route_stats,
                        panel.initialize_button, panel.resume_hint, panel.link_button):
            control.setParent(backend)
        self.surface = W.QWidget()
        self.surface.setObjectName("machineSurface")
        self.surface.setAttribute(C.Qt.WA_StyledBackground)
        root.setSpacing(0)
        root.addWidget(self.surface)
        stack = W.QVBoxLayout(self.surface)
        stack.setContentsMargins(0, 0, 0, 0)
        stack.setSpacing(0)
        top = W.QVBoxLayout()
        top.setContentsMargins(18, 0, 18, 0)
        top.setSpacing(0)
        stack.addLayout(top)
        self.printer = W.QLabel()
        self.connection = W.QLabel()
        self.connection.setObjectName("note")
        panel.device_picker.setObjectName("devicePicker")
        panel.device_picker.setMinimumContentsLength(1)
        panel.device_picker.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
        panel.manage_devices.setText("")
        panel.manage_devices.setFlat(True)
        panel.manage_devices.setToolTip("设备管理 · 连接、切换和校准写字机")
        panel.manage_devices.setAccessibleName("设备管理")
        panel.manage_devices.setFixedSize(34, 36)
        PaletteIcon(panel.manage_devices, "settings")
        panel.connection = row(self.printer, panel.device_picker, self.connection, panel.manage_devices, spacing=6)
        panel.connection.layout().setStretch(1, 1)
        panel.connection.setFixedHeight(57)
        top.addWidget(panel.connection)
        top.addWidget(separator())
        panel.task_summary = PageHeader(panel)
        self.orientation_menu = W.QMenu(panel.task_summary)
        panel.task_summary.direction.setMenu(self.orientation_menu)
        top.addWidget(panel.task_summary)
        top.addWidget(separator())
        panel.scroll.setObjectName("taskScroll")
        panel.scroll.widget().setObjectName("taskBody")
        panel.scroll.widget().setAttribute(C.Qt.WA_StyledBackground)
        panel.scroll.setMinimumHeight(45)
        stack.addWidget(panel.scroll, 1)
        controls.setContentsMargins(18, 19, 18, 12)
        controls.setSpacing(12)
        panel.page_list.hide()
        panel.page_list.setMinimumHeight(90)
        panel.page_list.setMaximumHeight(200)
        controls.addWidget(panel.page_list)
        self.title = text("", "title")
        self.symbol = W.QLabel()
        self.symbol.setFixedWidth(21)
        self.heading = row(self.symbol, self.title)
        controls.addWidget(self.heading)
        self.description = text("", "note")
        controls.addWidget(self.description)
        self.report_box = W.QWidget()
        report = W.QVBoxLayout(self.report_box)
        report.setContentsMargins(0, 0, 0, 0)
        report.addWidget(panel.report)
        controls.addWidget(self.report_box)
        self.picture = TaskIllustration()
        controls.addWidget(self.picture)
        self.metrics = MotionMetrics()
        controls.addWidget(self.metrics)
        self.rows = Measurements()
        controls.addWidget(self.rows)
        self.estimates = Measurements()
        controls.addWidget(self.estimates)
        self.refresh_ports = panel.button("刷新串口", panel.refresh_ports)
        controls.addWidget(self.refresh_ports)
        controls.addWidget(panel.release_port_button)
        self.order_rule = separator()
        controls.addWidget(self.order_rule)
        controls.addWidget(panel.original_order)
        self.tools = row(panel.preview_button, panel.dry_button)
        controls.addWidget(self.tools)
        panel.preview.setAccessibleName("本页落笔区域与对位标记")
        controls.addWidget(panel.preview)
        self.show_summary = panel.button("查看作业汇总", self.open_summary)
        self.inspect_page = panel.button("返回本页", self.close_summary)
        self.rewrite = panel.button("换纸后重写本页…", self.prepare_rewrite)
        for button in (self.show_summary, self.inspect_page, self.rewrite, panel.discard_job_button):
            controls.addWidget(button)
        self.manual_rule = separator()
        controls.addWidget(self.manual_rule)
        panel.manual_toggle = section(controls, "手动控制　·　抬笔点动", panel.nudge)
        panel.manual_toggle.setObjectName("disclosure")
        panel.manual_toggle.setSizePolicy(W.QSizePolicy.Expanding, W.QSizePolicy.Fixed)
        self.z_speed = ZFeedSpinBox()
        self.z_speed.valueChanged.connect(lambda _: panel.change_feed(self.z_speed.speed(), z=True))
        z_label = W.QLabel("Z 轴速度")
        z_label.setBuddy(self.z_speed)
        self.z_speed.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Fixed)
        self.z_row = row(z_label, self.z_speed)
        self.z_row.layout().setStretch(1, 1)
        controls.addWidget(self.z_row)
        controls.addWidget(panel.position_label)
        controls.addWidget(panel.pen_row)
        controls.addWidget(panel.connection_hint)
        self.alignments = W.QWidget()
        alignment = W.QVBoxLayout(self.alignments)
        alignment.setContentsMargins(0, 0, 0, 0)
        alignment.addWidget(panel.alignment_status)
        alignment.addWidget(row(panel.align_button, panel.temp_button))
        panel.align_toggle = section(controls, "对位状态与设置", self.alignments)
        panel.align_toggle.setObjectName("disclosure")
        panel.align_toggle.setSizePolicy(W.QSizePolicy.Expanding, W.QSizePolicy.Fixed)
        controls.addStretch()
        stack.addWidget(separator())
        # This second fixed action is available while recovering or writing.
        self.mark = panel.button("使用纸面原点恢复…", lambda: panel.recovery_options(sheet=True))
        self.mark.setFixedHeight(41)
        self.secondary_row = row(self.mark, panel.finish_stroke)
        self.secondary_row.layout().setContentsMargins(18, 10, 18, 0)
        stack.addWidget(self.secondary_row)
        panel.next_action.setProperty("inkRole", "primary")
        self.page_action = panel.button("", self.perform_page_action)
        self.page_action.setProperty("inkRole", "primary")
        buttons = actions.layout()
        buttons.insertWidget(0, panel.stop_button)
        buttons.insertWidget(1, panel.next_action)
        buttons.insertWidget(2, self.page_action)
        buttons.setContentsMargins(18, 13, 18, 14)
        buttons.setSpacing(10)
        panel.stop_button.setFixedWidth(101)
        for button in (panel.next_action, self.page_action, panel.write_button, panel.stop_button):
            button.setFixedHeight(41)
        for button in (panel.next_action, self.page_action, panel.write_button):
            buttons.setStretchFactor(button, 1)
        actions.setFixedHeight(68)
        # Hiding one action and showing the next can generate two layout requests.
        # Never stretch the dock to fit both sets of labels during that transition.
        actions.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Fixed)
        stack.addWidget(actions)
        panel.manual_toggle.toggled.connect(self.refresh_manual)
        self.style_timer = C.QTimer(self)
        self.style_timer.setSingleShot(True)
        self.style_timer.timeout.connect(self.apply_style)
        panel.installEventFilter(self)
        self.apply_style()

    def eventFilter(self, watched, event):
        if event.type() == C.QEvent.Resize:
            self.metrics.fit_height(event.size().height())
        # Qt delivers ApplicationPaletteChange to the top level and propagates
        # PaletteChange to a dock already embedded in the main window.
        if event.type() in (C.QEvent.ApplicationPaletteChange, C.QEvent.PaletteChange):
            # Wait until Qt finishes restoring the children's inherited palette.
            self.style_timer.start(0)
        return False

    def apply_style(self):
        colors = dock_colors(W.QApplication.palette())
        if colors == self.last_style:
            return
        self.last_style = colors
        self.surface.setStyleSheet(dock_style(colors))
        self.printer.setPixmap(line_icon("printer", colors["ink"]).pixmap(20, 20))
        self.icons = {}
        self.last_symbol = None
        if self.last_task:
            self.panel.refresh_buttons()

    def task_heading(self, task, icon):
        self.title.setText(task.title)
        self.description.setText(task.detail)
        self.description.setVisible(bool(task.detail))
        key = icon, task.tone
        if key != self.last_symbol:
            if key not in self.icons:
                self.icons[key] = line_icon(icon, self.last_style[task.tone])
            self.symbol.setPixmap(self.icons[key].pixmap(21, 21))
            self.last_symbol = key

    def refresh_manual(self):
        p = self.panel
        connected = p.device is not None
        moving = p.is_moving
        allowed = connected and not moving
        expanded = allowed and p.manual_toggle.isChecked()
        p.manual_toggle.setVisible(allowed)
        self.manual_rule.setVisible(allowed)
        p.nudge.setVisible(expanded)
        self.z_row.setVisible(expanded)
        p.connection_hint.setVisible(expanded)
        p.position_label.setVisible(expanded)
        p.return_button.setVisible(expanded)
        p.pen_row.setVisible(expanded or p.can_pause_for_pen)
        # Keep the original moving-pen controls reachable while XY jogging is locked.
        p.align_toggle.setVisible(allowed and p.datum_located and p.registration is not None)
        self.alignments.setVisible(not p.align_toggle.isHidden() and p.align_toggle.isChecked())
        with C.QSignalBlocker(self.z_speed):
            self.z_speed.setValue((p.profile.writing_z_feed if p.profile else None) or self.z_speed.minimum())
        self.z_speed.setEnabled(not p.busy and not p.closing)

    def refresh_estimate(self):
        p = self.panel
        if (not p.device or not p.job or p.busy or p.progress_error or p.area_problem or
                self.summary_key or p.done == len(p.job.strokes)):
            self.estimates.hide()
            return
        self.estimates.show_rows((("预计耗时", minutes(p.remaining_seconds)),
                                  ("书写速度", f"{p.job_feed()[0]:,} mm/min")))

    def open_summary(self):
        p = self.panel
        if not p.busy and p.current_page_ready() and p.page_history.summary(p).current:
            self.summary_key = p.snapshot, p.paper_page, p.connection_id
            p.refresh_buttons()

    def close_summary(self):
        self.summary_key = None
        self.panel.refresh_buttons()

    def prepare_rewrite(self):
        p = self.panel
        if p.busy or p.closing or not p.current_page_ready() or not p.page_history.summary(p).current:
            return
        if p.help_target in (p.align_button, p.dry_button, p.pen_button):
            p.take_next_action()
        elif p.help_target is None and p.done == len(p.paper_page.strokes):
            p.write_button.click()

    def perform_page_action(self):
        p = self.panel
        if (p.busy or p.closing or not p.device or not p.datum_located or not p.current_page_ready()
                or self.page_action.isHidden()):
            return
        history = p.page_history.summary(p)
        if not history.current or self.page_key != (id(p.snapshot), id(p.paper_page), p.connection_id, history.next_index):
            p.refresh_buttons()
            return
        if self.summary_key:
            p.page_history.finish(p)
            self.close_summary()
        elif history.next_index is not None:
            p.page_list.setCurrentRow(history.next_index)
        else:
            self.open_summary()

    def refresh_motion(self, state=None):
        state = state or motion_view(self.panel)
        if not state:
            return
        p = self.panel
        # The page header remains visible even when scrolling to the pen controls.
        if state.stage in ("write", "dry"):
            self.metrics.update_values(state)
            progress = f" · {state.percent}%" if state.percent is not None else ""
            p.task_summary.status.setText(state.title + progress)
        p.write_button.setText(state.primary_text)
        p.write_button.setEnabled(state.primary_enabled)
        p.stop_button.setEnabled(state.stop_enabled)
        tone = "amber" if state.paused or state.pending else "blue"
        icon = "stop" if not state.stop_enabled else "pause" if state.paused or state.pending else "play"
        self.task_heading(Task(state.title, state.description, tone=tone), icon)

    def refresh(self, blocker, ready, retained):
        p = self.panel
        p.task_summary.refresh()
        connected = p.device is not None
        status, tone = ("已连接", "green") if connected else ("未连接", "")
        if p.busy == "connect":
            status, tone = "连接中", "blue"
        elif retained:
            status, tone = "待核对", "amber"
        self.connection.setText("●  " + status)
        change_tone(self.connection, tone)
        p.device_picker.setToolTip(p.profile.name if p.profile else "请添加或选择写字机")
        self.refresh_manual()
        state = motion_view(p)
        history = p.page_history.summary(p)
        if self.summary_key:
            doc, page, session = self.summary_key
            if p.busy or not ready or doc is not p.snapshot or page is not p.paper_page or session != p.connection_id:
                self.summary_key = None
        summary = self.summary_key is not None
        self.page_key = id(p.snapshot), id(p.paper_page), p.connection_id, history.next_index
        progress = bool(state and state.stage in ("write", "dry"))
        self.heading.setVisible(not progress)
        self.metrics.setVisible(progress)
        self.refresh_ports.setVisible(not p.busy and not connected and not retained and bool(p.profile) and not p.available_port())
        if state:
            picture = {"dry": "trial", "return": "return"}.get(state.stage, "")
            self.refresh_motion(state)
            rows = ()
            if state.stage == "return":
                rows = (("回到停靠点", "已暂停" if state.paused else "等待到位", "blue"),)
            task = Task(state.title, state.description, picture, rows=rows)
        else:
            task = stationary_task(p, blocker, ready, retained, history, summary)
            icon = {"connect": "link", "recover": "printer", "align": "group", "change": "templates",
                    "trial": "group"}.get(task.picture, "check" if task.tone == "green" else "eye")
            self.task_heading(task, "failed" if task.tone == "red" else icon)
        task_key = (task.title, id(p.raw_page))
        if self.last_task != task_key:
            self.last_task = task_key
            p.scroll.verticalScrollBar().setValue(0)
        self.rows.show_rows(task.rows)
        self.picture.setVisible(bool(task.picture))
        if task.picture:
            self.picture.set_task(task.picture, p, p.page_list.currentRow(), history.next_index)
        recovering = task.picture == "recover" and not p.dock_trial
        self.mark.setVisible(recovering)
        self.secondary_row.setVisible(recovering or not p.finish_stroke.isHidden())
        if recovering:
            try:
                has_mark = bool(p.recovery_marks(p.store.sheets(p.profile)))
                reason = "" if has_mark else "当前设备没有可用的实测纸面原点。"
            except (ValueError, OSError, TypeError, KeyError, AttributeError):
                reason = "无法读取当前设备的纸面原点。"
            self.mark.setEnabled(not reason)
            self.mark.setToolTip(reason)
            if reason and p.pen_raised:
                self.description.setText(reason + "请确认笔尖已在原停靠点。如需移动，请在设备管理中抬笔点动。")
        confirmed = task.page_action
        self.page_action.setVisible(confirmed)
        self.page_action.setText(task.action if confirmed else "")
        self.show_summary.setVisible(confirmed and task.picture == "change")
        self.inspect_page.setVisible(confirmed and summary)
        self.rewrite.setVisible(confirmed and not summary and (not blocker or p.help_target is not None))
        if confirmed and not summary and p.help_target is p.align_button:
            p.align_toggle.show()
            self.alignments.setVisible(p.align_toggle.isChecked())
        self.rewrite.setEnabled(p.write_button.isEnabled() or bool(p.help_target and p.help_target.isEnabled()))
        self.rewrite.setText("重写前" + p.help_target.text() if p.help_target else "换纸后重写本页…")
        p.next_action.setVisible(bool(not confirmed and p.help_target and (recovering or p.help_target.isEnabled())))
        p.next_action.setEnabled(bool(p.help_target and p.help_target.isEnabled()))
        if not p.next_action.isHidden():
            p.next_action.setText(task.action or p.help_target.text() or "设备管理…")
        p.write_button.setVisible(not confirmed and p.next_action.isHidden())
        writable = bool(ready and p.paper_page.strokes and not p.busy and not p.closing)
        p.plugin_commands.set_available(writable and not summary)
        show_menu = writable and not summary and any(a.isVisible() for a in self.orientation_menu.actions())
        p.task_summary.direction.setVisible(show_menu)
        p.task_summary.angle.setVisible(not show_menu)
        prepare = writable and not summary and not confirmed
        p.original_order.setVisible(prepare and connected and p.datum_located)
        self.order_rule.setVisible(prepare and connected and p.job is not None)
        p.dry_button.setVisible(prepare and p.dry_button.isEnabled() and p.help_target is not p.dry_button)
        self.tools.setVisible(prepare and p.preparation is None)
        p.preview_button.setVisible(prepare and p.preparation is None)
        if p.preparation is None:
            p.preview.setVisible(p.preview_enabled and prepare)
        self.refresh_estimate()
        self.refresh_report(task.detail, confirmed)

    def refresh_report(self, detail="", confirmed=False):
        p = self.panel
        change_tone(p.report, "red" if getattr(p, "report_error", False) else "")
        self.report_box.setVisible(bool(not p.busy and p.report.text() and p.report.text() != detail and
                                        (getattr(p, "report_error", False) or
                                         (p.page_report and not confirmed and p.done < 1 and not p.orientation_trial_job))))
