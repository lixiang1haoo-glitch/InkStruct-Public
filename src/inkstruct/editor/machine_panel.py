"""Control a USB-connected N1 from the layout sidebar."""

import base64
from concurrent.futures import ThreadPoolExecutor
from time import monotonic
from dataclasses import asdict, replace
from math import dist, pi
from uuid import uuid4

from PySide6 import QtCore, QtGui, QtWidgets

from ..app_shell import PaletteIcon
from ..document.schema import digest
from ..document.flow_template import FlowTemplate, same_layout_revision
from ..plotter.adapters import adapt_page, can_export_with_image_omission
from ..plotter.export import ROUTING_VERSION
from ..plotter.communication import CommunicationLog
from ..plotter.eta_history import EtaHistory
from ..plotter.motion_timing import ActiveWritingTime
from ..plotter.page_orientation import ParityOrientation, has_double_loop, preview_registration
from ..plotter.grbl import CARTESIAN_REPORT, DEFAULT_WRITE_FEED, PIN_INTERIOR_MM, XY_TOLERANCE_MM, Z_TOLERANCE_MM, manual_z_feed
from ..plotter.physical import PaperRegistration, machine_point, position_page
from ..plotter.profiles import DeviceDatum, PageAlignment, PlotterProfiles
from ..plotter.qt_connection import N1Worker, serial_ports
from ..plotter.schema import PlotPage
from ..renderers.pages import page_draw
from ..resource_catalog import workspace_for
from ..settings_pages import label, scroll_page
from ..theme import set_tone
from ..plotter.docking import DockTrial, dock_from_mark, idle_xy
from .machine_alignment import (AlignmentDialog, FixturePlacement, PageOrientationDialog, cache_measured_paper,
                                measured_paper_picture, page_context, template_family)
from .machine_page_history import PageHistory
from .machine_checkpoint import CheckpointDialog
from .machine_page_work import PageWork, measure_page, prepare_page
from .machine_motion_view import motion_view
from .plugin_catalog import PluginCatalog
from .plugin_ui import PanelPlugins
from .position_nudge import PositionNudge
from .pressure_dialog import PressureDialog


def field(value=0, *, low=-2000, high=2000):
    control = QtWidgets.QDoubleSpinBox()
    control.setRange(low, high)
    control.setDecimals(3)
    control.setSingleStep(.5)
    control.setSuffix(" mm")
    control.setValue(value)
    return control


def pair_widget(controls):
    widget = QtWidgets.QWidget()
    row = QtWidgets.QHBoxLayout(widget)
    row.setContentsMargins(0, 0, 0, 0)
    for control in controls:
        row.addWidget(control)
    return widget


class MachinePreview(QtWidgets.QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumSize(300, 300)
        self.area = None
        self.coords = None
        self.display_coords = None
        self.dock = None
        self.job = None
        self.point = None
        self.mark_points = ()
        self.show_markers = True
        self.paths = {}
        self.review_path = {}
        self.paper = None

    def set_paper(self, snapshot, index):
        draw = page_draw(snapshot, index, not snapshot.exportable)
        self.paper = QtCore.QRectF(0, 0, draw.width_mm, draw.height_mm)
        self.backdrop = self.raster(draw.background)
        self.images = [(QtCore.QRectF(x, y, right - x, bottom - y), self.raster(data))
                       for (x, y, right, bottom), data in draw.images]
        self.guides = []
        for op in snapshot.pages[index].preview_ops:
            if not op.points:
                continue
            path = QtGui.QPainterPath()
            path.moveTo(*op.points[0])
            for point in op.points[1:]:
                path.lineTo(*point)
            self.guides.append((QtGui.QColor(op.color), op.width_mm, path))
        self.update()

    @staticmethod
    def raster(data):
        return QtGui.QImage.fromData(base64.b64decode(data)) if data else QtGui.QImage()

    def set_paths(self, job, coords, area, mark_points, review_index=None, *, display=None, dock=None):
        if job is not self.job:
            self.paths.clear()
            if job:
                for stroke in job.strokes:
                    self.add_path(self.paths, stroke)
        self.review_path.clear()
        if job and review_index is not None and 0 <= review_index < len(job.strokes):
            self.add_path(self.review_path, job.strokes[review_index])
        self.job, self.coords, self.area, self.mark_points = job, coords, area, mark_points
        self.display_coords, self.dock = display, dock
        self.update()

    @staticmethod
    def add_path(paths, stroke):
        path = paths.setdefault(stroke.width_mm, QtGui.QPainterPath())
        if len(stroke.points) == 1:
            radius = stroke.width_mm / 4
            path.addEllipse(QtCore.QPointF(*stroke.points[0]), radius, radius)
            return
        path.moveTo(*stroke.points[0])
        for point in stroke.points[1:]:
            path.lineTo(*point)

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.fillRect(self.rect(), self.palette().window())
        if self.paper is None:
            return
        coords = self.coords or self.display_coords or PaperRegistration((0, 0))
        a, b = coords.vector(1, 0)
        c, d = coords.vector(0, 1)
        tx, ty = coords.place((0, 0))
        paper_transform = QtGui.QTransform(a, b, c, d, tx, ty)
        scene = paper_transform.mapRect(self.paper)
        boundary = None
        if self.area:
            boundary = QtCore.QRectF(self.area.left, self.area.top,
                                     self.area.right - self.area.left, self.area.bottom - self.area.top)
            scene = scene.united(boundary)
        target = QtCore.QRectF(self.rect()).adjusted(16, 16, -16, -16)
        if target.isEmpty():
            return
        scale = min(target.width() / scene.width(), target.height() / scene.height())
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.translate(target.center())
        painter.scale(scale, scale)
        painter.translate(-scene.center())

        painter.save()
        painter.setWorldTransform(paper_transform, True)
        painter.fillRect(self.paper, QtGui.QColor("#ffffff"))
        if not self.backdrop.isNull():
            painter.drawImage(self.paper, self.backdrop)
        for rect, image in self.images:
            if not image.isNull():
                painter.drawImage(rect, image)
        for color, width, path in self.guides:
            painter.setPen(QtGui.QPen(color, width))
            painter.drawPath(path)
        painter.restore()

        for width, path in self.paths.items():
            pen = QtGui.QPen(QtGui.QColor("#075a9c"), max(width, 1 / scale))
            pen.setCapStyle(QtCore.Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(QtCore.Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.drawPath(path)
        for width, path in self.review_path.items():
            painter.setPen(QtGui.QPen(QtGui.QColor("#d86200"), max(width, 3 / scale)))
            painter.drawPath(path)
        if boundary:
            painter.setPen(QtGui.QPen(QtGui.QColor("#34946a"), 1 / scale, QtCore.Qt.PenStyle.DashLine))
            painter.drawRect(boundary)
        if not self.show_markers:
            return
        painter.setPen(QtGui.QPen(QtGui.QColor("#9a5c12"), 1 / scale))
        for x, y in self.mark_points:
            painter.drawLine(QtCore.QPointF(x - 1.8, y), QtCore.QPointF(x + 1.8, y))
            painter.drawLine(QtCore.QPointF(x, y - 1.8), QtCore.QPointF(x, y + 1.8))
        if self.dock is not None:
            dock = QtCore.QPointF(*self.dock)
            if scene.contains(dock):
                painter.setPen(QtGui.QPen(QtGui.QColor("#126c45"), 1 / scale))
                painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
                painter.drawRect(QtCore.QRectF(dock.x()-1.7, dock.y()-1.7, 3.4, 3.4))
        if self.coords is not None and self.point is not None:
            painter.setPen(QtGui.QPen(QtGui.QColor("#b91d47"), 1 / scale))
            painter.drawEllipse(QtCore.QPointF(*self.point), 1.3, 1.3)


PLOTTER_MOVEMENT_HINT = "写字机通电时，请用软件点动。开机期间请勿触碰笔架。"


def prepare_position(page, registration, area):
    """Check the full-page footprint once, in the placement worker, keeping preview and recovery."""
    job = position_page(page, registration)
    if area is not None:
        try:
            job.check_strokes(area)
        except ValueError as error:
            return job, str(error)
    return job, ""


class MachinePanel(QtWidgets.QWidget):
    page_selected = QtCore.Signal(int)
    status_changed = QtCore.Signal(str)
    machine_state = QtCore.Signal()
    marker_context_changed = QtCore.Signal()
    profiles_changed = QtCore.Signal()
    shutting_down = QtCore.Signal()
    connection_changed = QtCore.Signal(bool)
    machine_error = QtCore.Signal(str)

    def __init__(self, parent, *, worker_factory=N1Worker, ports=serial_ports):
        super().__init__(parent)
        self.setObjectName("machine_control_panel")
        self.preparation = None
        self.ports = ports
        self.port_records = ()
        self.snapshot = None
        self.candidate = None
        self.candidate_template = None
        self.paper_page = self.unplaced_preview = None
        self.journal = self.raw_page = None
        self.done, self.uncertain = 0, False
        self.reviewing_start = False
        self.progress_error = ""
        self.outdated_progress = False
        self.plan_error = self.placement_error = ""
        self.device = self.busy = None
        self.pen_height_uncertain = False
        self.stepper_record = {}
        self.stepper_request = None
        self.connection_id = None
        self.frame = None  # WPos of the physical datum in this connection only.
        self.fixture_placement = self.inherited_placement = None
        self.page_report = False
        self.registration = self.confirmed_area = None
        self.area_problem = ""
        self.job = None
        self.page_return = None
        self.completed_pages = set()
        self.page_history = PageHistory()
        self.dock_trial = None
        self.dock_reset_feedback = ""
        self.setup_profile = None
        self.session_lock = None
        self.temporary = None
        self.turning_mark_hint = None
        self.page_orientations = {}
        self.orientation_rules = {}
        self.orientation_trial_job = None
        self.closing = False
        self.profiles = []
        self.profile = None
        self.position_callback = None
        self.template = None
        self.preview_enabled = False
        self.page_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="plotter-page")
        self.placement_work = PageWork(self, self.page_executor)
        self.session_work = PageWork(self, self.page_executor)
        self.estimate_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="plotter-estimate")
        self.estimate_work = PageWork(self, self.estimate_executor)
        self.page_timing = None
        self.remaining_seconds = None
        self.elapsed_timer = QtCore.QTimer(self)
        self.elapsed_timer.setInterval(1000)
        self.elapsed_timer.timeout.connect(self.display_remaining)
        self.run_start = 0
        self.run_position = None
        self.run_clock = None
        self.run_eta_elapsed = None
        self.eta_revision = self.run_eta_revision = 0
        self.prepared = None
        self.preview_source = None

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        body = QtWidgets.QWidget()
        controls = QtWidgets.QVBoxLayout(body)
        self.scroll = scroll_page(body)
        root.addWidget(self.scroll)

        from .machine_widgets import DevicePicker
        self.device_picker = DevicePicker()
        self.device_picker.setAccessibleName("当前写字机")
        self.device_picker.currentIndexChanged.connect(
            lambda: self.select_profile(self.device_picker.currentData())
        )
        self.link_button = self.button("连接", self.toggle_connection)
        self.release_port_button = self.button("断开串口", lambda: self.submit("disconnect"))
        self.manage_devices = self.button("设备管理…", self.open_devices)
        self.device_picker.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.device_picker.setMinimumContentsLength(5)
        self.position_label = label("未连接")
        self.connection_hint = label(PLOTTER_MOVEMENT_HINT)
        self.initialize_button = self.button("初始化或恢复停靠点…", self.recovery_options)

        self.page_list = QtWidgets.QListWidget()
        self.page_list.setAccessibleName("书写页面")
        self.page_list.setMaximumHeight(112)
        self.progress = QtWidgets.QProgressBar()
        self.progress.hide()
        self.report = label("")
        self.report.hide()
        self.alignment_status = label("当前页待对位")
        self.align_button = self.button("设置纸面原点…", self.open_alignment)
        self.temp_button = self.button("临时对位…", self.toggle_temporary)
        self.orientation_reset = self.button("恢复本页 0°…", lambda: self.open_orientation_dialog(target=0))
        self.orientation_reset.setObjectName("reset_page_orientation")
        self.orientation_reset.hide()
        self.preview_button = self.button("预览落笔区域", self.toggle_preview)
        self.preview_button.setCheckable(True)
        self.dry_button = self.button("抬笔试走", lambda: self.run_job("dry"))
        self.preview = MachinePreview()
        self.preview.setMinimumSize(0, 180)
        self.preview.hide()
        self.estimate_label = label("")
        self.estimate_label.setToolTip("累计本页书写作业用时，含作业中的暂停。中断后等待续写和回停靠点的时间不计入。")
        self.route_stats = label("")
        self.route_stats.setToolTip("按已确认完成的笔画累计纸面落笔距离。")
        self.route_stats.hide()
        self.original_order = QtWidgets.QCheckBox("按原笔序书写")
        self.prefer_original_order = False
        self.original_order.toggled.connect(self.change_routing)

        self.nudge = self.motion_controls(self.jog, dock=True)
        self.nudge.resize(self.nudge.sizeHint())
        self.return_button = self.button("回停靠点", self.park_at_datum)
        self.pen_button = self.button("落笔", self.toggle_pen)
        self.pen_button.installEventFilter(self)
        self.moving_down = self.button("暂停并落笔", lambda: self.request_moving_pen(True))
        self.pen_row = pair_widget((self.return_button, self.pen_button, self.moving_down))
        self.motion_phase = ""
        self.interrupted_return = False
        self.resume_hint = label("")
        self.discard_job_button = self.button("取消续写记录…", self.discard_incomplete_job)
        self.discard_job_button.hide()

        self.primary_hint = label("")
        self.primary_hint.setAccessibleName("当前操作说明")
        self.help_target = None
        self.next_action = self.button("", self.take_next_action)
        self.next_action.hide()
        self.finish_stroke = self.button("写完本笔并保留进度", self.interrupt_after_stroke)
        self.write_button = self.button("开始书写", self.handle_primary)
        self.write_button.installEventFilter(self)
        self.next_action.installEventFilter(self)
        self.write_button.setProperty("inkRole", "primary")
        self.write_icon = PaletteIcon(self.write_button, None)
        self.stop_button = self.button("停止", self.stop)
        self.stop_button.setProperty("inkRole", "danger")
        PaletteIcon(self.stop_button, "stop")
        actions = pair_widget((self.write_button, self.stop_button))
        self.plugin_commands = PanelPlugins(self, actions.layout(), self.write_button)
        self.mounted_plugins = ()
        self.plugin_feed = None
        self.active_write_feed = None
        from .machine_studio import StudioPanel
        self.studio_panel = StudioPanel(self, root, controls, actions)
        self.confirm_dock_on_rest = False
        self.startup_pending = False
        self.worker = worker_factory(self)
        if hasattr(self.worker, "startup_changed"):
            self.worker.startup_changed.connect(self.startup_changed)
            self.worker.idle_fault.connect(self.idle_fault)
        self.communication = getattr(self.worker, "trace", None) or CommunicationLog()
        self.worker.succeeded.connect(self.succeeded)
        self.worker.failed.connect(self.failed)
        self.worker.phase.connect(self.on_phase)
        self.worker.handshake_notice.connect(self.on_handshake_notice)
        if hasattr(self.worker, "pen_state"):
            self.worker.pen_state.connect(self.on_pen_state)
        self.worker.progress.connect(self.on_progress)
        self.worker.writing_motion_started.connect(self.on_writing_motion_started)
        self.worker.eta_history_changed.connect(self.on_eta_history_changed)

        self.page_list.currentRowChanged.connect(self.select_page)
        self.scanned = False
        self.set_workspace(workspace_for(self))

    def button(self, text, callback):
        button = QtWidgets.QPushButton(text)
        button.setAutoDefault(False)
        button.clicked.connect(lambda _checked=False: callback())
        return button

    @property
    def offset(self):
        return self.device.offset[:2] if self.device and self.device.offset is not None else None

    def set_workspace(self, workspace):
        if self.device is not None or self.busy is not None:
            raise ValueError("请先断开写字机，再切换工作区。")
        self.frame = self.dock_trial = self.temporary = None
        self.turning_mark_hint = None
        self.page_orientations.clear()
        self.orientation_rules.clear()
        self.orientation_trial_job = None
        self.store = PlotterProfiles(workspace)
        self.plugin_catalog = PluginCatalog(workspace)
        self.worker.jog_fault_path = self.store.path.with_name("plotter-last-jog-fault.json")
        try:
            self.profiles = self.store.devices()
            selected = self.store.read()["selected"]
        except (OSError, ValueError, TypeError, KeyError) as error:
            self.profiles, selected = [], ""
            self.message(f"无法读取写字机设备设置。{error}", error=True)
        self.profile = next((p for p in self.profiles if p.id == selected), None)
        self.reload_profiles()
        self.apply_profile()

    def reload_profiles(self):
        self.stepper_record = self.store.stepper_record(self.profile) if self.profile and self.store else {}
        with QtCore.QSignalBlocker(self.device_picker):
            self.device_picker.clear()
            if not self.profiles:
                self.device_picker.addItem("未选择", None)
            for item in self.profiles:
                self.device_picker.addItem(item.name, item.id)
            if self.profile:
                self.device_picker.setCurrentIndex(self.device_picker.findData(self.profile.id))
        self.profiles_changed.emit()

    def register_device(self, profile):
        if self.profile is None:
            self.save_profile(profile)
            return
        self.store.save(profile, select=False)
        self.profiles.append(profile)
        self.reload_profiles()

    def save_profile(self, profile):
        if self.busy is not None:
            raise ValueError("请先完成当前设备操作。")
        if self.device is not None and (not self.profile or self.profile.id != profile.id):
            raise ValueError("请先断开当前设备。")
        old = self.profile
        if (old and old.id == profile.id and old.datum and
                (old.axes != profile.axes or old.serial != profile.serial or
                 (not old.serial and old.port != profile.port))):
            profile = replace(profile, datum=None, area=None, offset=None)
        if old and old.id == profile.id and (old.serial, old.port) != (profile.serial, profile.port):
            profile = replace(profile, control_evidence=None)
        if old and old.id == profile.id and old.pen_drive != profile.pen_drive:
            if self.device or getattr(self.worker, "retained_port", None):
                raise ValueError("请先断开串口再修改笔控设置。")
            self.store.exchange_checkpoint(old)
        same_axes = bool(old and (old.id, old.axes, old.serial, old.port) ==
                                 (profile.id, profile.axes, profile.serial, profile.port))
        same_datum = bool(same_axes and profile.datum and old.datum and old.datum.id == profile.datum.id)
        same_coordinates = same_datum or (same_axes and not profile.datum and not old.datum)
        if self.device is not None and (old.serial, old.port) != (profile.serial, profile.port):
            raise ValueError("请断开设备后更改 USB 标识。")
        self._persist_profile(profile)
        if old and old.id != profile.id:
            self.message("")
        if not same_datum:
            self.frame = None
            if old and old.datum and self.connection_id:
                self.connection_id = uuid4().hex
        self.apply_profile(keep_alignment=same_coordinates)

    def _persist_profile(self, profile):
        self.store.save(profile)
        self.profile = profile
        self.profiles = [p for p in self.profiles if p.id != profile.id] + [profile]
        self.reload_profiles()

    def rename_device(self, identifier, name):
        if self.busy or self.dock_trial or not self.profile or self.profile.id != identifier:
            raise ValueError("请先完成当前操作，再重命名所选设备。")
        self.store.rename_device(identifier, name)
        self.profile = replace(self.profile, name=name.strip())
        self.profiles = [self.profile if p.id == identifier else p for p in self.profiles]
        self.reload_profiles()

    def remove_device(self, identifier):
        if (self.device or self.busy or self.dock_trial or getattr(self.worker, "retained_port", None)
                or not self.profile or self.profile.id != identifier):
            raise ValueError("请结束当前操作并断开所选设备，再移除档案。")
        self.store.remove_device(identifier)
        self.set_workspace(self.store.path.parent)

    def select_profile(self, identifier):
        if (self.device is not None or self.busy is not None or self.dock_trial
                or getattr(self.worker, "retained_port", None)):
            return False
        item = next((p for p in self.profiles if p.id == identifier), None)
        if item is None:
            return False
        try:
            self.save_profile(item)
        except (OSError, ValueError, KeyError, TypeError) as error:
            self.reload_profiles()
            self.message(str(error), error=True)
            return False
        return True

    def apply_profile(self, *, keep_alignment=False):
        self.confirmed_area = None
        # Old work-coordinate rectangles alone cannot be verified after a restart.
        if self.datum_located and self.profile.limit_area_enabled and self.profile.datum.area is not None:
            self.confirmed_area = self.profile.datum.to_work_area(self.profile.datum.area, self.frame)
        self.import_legacy_marks()
        self.show_position()
        if not keep_alignment:
            self.registration = self.inherited_placement = self.job = None
        if self.raw_page is not None:
            self.completed_pages = self.page_history.bind(self, self.snapshot)
            self.update_page_states()
            self.request_session()
        else:
            self.invalidate_registration()

    @property
    def has_dock(self):
        if not (self.profile and self.profile.datum and self.profile.datum.boot_mode):
            return False
        evidence = self.profile.control_evidence
        space = evidence.coordinate_space if evidence else "work"
        return self.device is None or self.device.coordinate_space == space

    @property
    def datum_located(self):
        return bool(self.frame is not None and self.connection_id and self.device and self.has_dock)

    def _require_datum_reading(self, status):
        if (status is not self.device or self.connection_id is None or self.profile is None
                or status.state != "Idle" or not self.pen_raised):
            raise ValueError("请确认已连接对应的设备，抬笔停稳并重新读取基准点。")
        return status.position[:2]

    def idle_fault(self, reason):
        if self.device is not None and not self.closing:
            if self.busy is None:
                self.failed(None, reason + " 串口已保留，请重新读取状态。", True)
            else:
                self.invalidate_datum()  # The queued request will deliver its own result.

    def startup_changed(self, status, reason):
        if self.closing or self.device is None:
            return
        self.device = status
        self.startup_pending = True
        self.dock_trial = None
        self.position_callback = None
        self.invalidate_datum()
        self.message(f"设备自行移动或静止状态已失效。{reason} 请等开机动作结束，再核对物理位置。", error=True)
        self.refresh_buttons()

    def confirm_physical_dock(self):
        if not self.device or not self.has_dock or self.datum_located or self.needs_control_probe:
            return
        if self.startup_pending:
            self.confirm_dock_on_rest = self.submit("startup-rest")
        else:
            self.capture_position(self.restore_physical_dock, datum=True)

    def restore_physical_dock(self, status):
        point = self._require_datum_reading(status)
        self._set_frame(point)

    def begin_dock_trial(self, status):
        point = self._require_datum_reading(status)
        area = self.confirmed_area
        if area is not None:
            area.require(point, "停靠点")
        self.invalidate_datum()
        self.dock_trial = DockTrial(self.connection_id, point, area=area)
        self.refresh_buttons()

    def cancel_dock_trial(self):
        self.dock_trial = None
        self.invalidate_datum()

    def initialize_axes(self, axes):
        trial = self.dock_trial
        if not (trial and trial.connection == self.connection_id
                and trial.trial_axes is not None and self.device and self.pen_raised):
            raise ValueError("请先确认停靠点并完成 X/Y 试画，再保存方向和比例。")
        area = trial.area
        profile = replace(self.control_profile, axes=axes, datum=None,
                          area=area, offset=self.offset, limit_area_enabled=area is not None)
        observed_startup = getattr(self.worker, "startup_guarded", False)
        datum = replace(DeviceDatum.create(profile, "停靠点"), boot_mode="moving" if observed_startup else "manual")
        if area is not None:
            area.require(trial.origin, "停靠点")
            datum = replace(datum, area=datum.to_body_area(area, trial.origin))
        self._persist_profile(replace(profile, datum=datum))
        self.dock_trial = None
        self._set_frame(trial.origin)

    def reset_dock_here(self):
        if not self.can_reset_dock:
            return
        if self.confirm("设为新停靠点", "将笔尖现在所在位置设为新停靠点，并换算这台设备各版式已保存的纸面原点？"):
            self.capture_position(self.commit_new_dock, datum=True)

    @property
    def can_reset_dock(self):
        return (self.datum_located and self.busy is None and not self.closing and not self.dock_trial
                and not self.startup_pending and not self.needs_control_probe and self.pen_raised
                and self.device.has_position_reference and not getattr(self.worker, "retained_port", None))

    def commit_new_dock(self, status):
        if not self.can_reset_dock:
            raise ValueError("请先确认当前停靠点，再抬笔点动到新位置。")
        point = self._require_datum_reading(status)
        if self.confirmed_area is not None:
            self.confirmed_area.require(point, "新停靠点")
        # Save the coordinate generation and all compatible paper marks together.
        profile, count = self.store.move_dock(self.profile, self.frame, point)
        self.profile = profile
        self.profiles = [profile if p.id == profile.id else p for p in self.profiles]
        self._set_frame(point)
        self.reload_profiles()
        self.dock_reset_feedback = f"已设定新停靠点，已更新 {count} 个纸面原点。"

    def invalidate_datum(self):
        self.temporary = None
        self._set_frame(None)

    def _set_frame(self, origin):
        # A new mapping invalidates callbacks and temporary placements from the old frame.
        self.connection_id = uuid4().hex if self.device else None
        self.frame = origin
        self.temporary = None
        self.registration = self.job = self.inherited_placement = None
        self.worker.restore_idle_reference(self.device.position[:2] if origin is not None else None)
        self.apply_profile()

    def park_at_datum(self):
        if not self.datum_located:
            return False
        if self.confirmed_area and not all(
            self.confirmed_area.contains(p) for p in (self.device.position[:2], self.frame)
        ):
            self.message("停车路径超出已确认的工作范围。", error=True)
            return False
        return self.submit("return", self.frame, self.confirmed_area, self.motion_feed)

    def recovery_marks(self, records):
        family = template_family(self.template, self.snapshot) if self.snapshot else None
        options = []
        seen = set()
        if self.snapshot:
            for index in range(len(self.snapshot.pages)):
                key, _, _, title = page_context(self.template, self.snapshot, index)
                if key not in seen and self.profile.accepts_sheet(records.get(key)):
                    options.append((f"第 {index + 1} 页 · {title}", key, index))
                seen.add(key)
        current_geometry = set(seen)
        if isinstance(self.template, FlowTemplate):
            current_geometry.update(page_context(self.template, self.snapshot, layout=source)[0]
                                    for source in self.template.effective_layouts)
        elif self.snapshot and self.template is not None:
            current_geometry.update(page_context(self.template, self.snapshot, i)[0] for i in (0, 1))
        for key, record in records.items():
            layout = record.get("layout")
            if (key not in seen and self.profile.accepts_sheet(record) and layout
                    and (layout["family"] != family or key in current_geometry)):
                options.append((layout["title"], key, None))
        return options

    def recovery_options(self, *, sheet=False):
        if (not self.device or self.busy or self.closing or self.datum_located or self.dock_trial
                or self.startup_pending):
            return
        if not sheet:
            if self.needs_control_probe or not self.has_dock:
                self.open_initialization()
            elif self.pen_raised:
                self.confirm_physical_dock()
            return
        if self.needs_control_probe or not self.has_dock:
            return
        session, snapshot, template = self.connection_id, self.snapshot, self.template
        try:
            records = self.store.sheets(self.profile)
            options = self.recovery_marks(records)
        except (ValueError, OSError, TypeError, KeyError, AttributeError) as error:
            self.message(f"无法读取本机纸面原点：{error}", error=True)
            return
        if not options:
            self.message("此设备尚无可用的实测纸面原点。请将笔尖移到原停靠点后确认位置。", error=True)
            return
        labels = [f"{i + 1}. {item[0]}" for i, item in enumerate(options)]
        owner = QtWidgets.QApplication.activeModalWidget() or self
        choice, ok = QtWidgets.QInputDialog.getItem(owner, "使用纸面原点恢复", "选择与当前纸张一致的实测版式",
                                                    [*labels, "重新初始化…"], 0, False)
        if (not ok or self.connection_id != session or self.busy or not self.device or self.closing
                or self.snapshot is not snapshot or self.template is not template):
            return
        if choice not in labels:
            self.open_initialization()
            return
        title, key, index = options[labels.index(choice)]
        record = records[key]
        info = record.get("layout", {})
        size = page_context(self.template, self.snapshot, index)[1] if index is not None else info["size"]
        page = self.snapshot.pages[index] if index is not None else None
        paths = (*page.preview_ops, *page.paint_ops) if page else ()
        family = info.get("family") or (template_family(self.template, self.snapshot) if self.snapshot else "")
        try:
            backdrop = measured_paper_picture(self.store.path.parent, key, family, self.template, self.snapshot, index)
        except (OSError, ValueError):
            backdrop = QtGui.QImage()
        try:
            mark = PageAlignment(record["mark"])
            mark.validate_size(*size)
        except (KeyError, TypeError, ValueError) as error:
            self.message(f"所选版式的纸面原点无效：{error}", error=True)
            return
        note = (f"当前仅显示纸面轮廓和实测原点（X {mark.a[0]:g}、Y {mark.a[1]:g} mm）。"
                if backdrop.isNull() and not paths else "")
        dialog = AlignmentDialog(self, key, size, mark, title, recovery=True,
                                 archived=True, backdrop=backdrop, paths=paths, parent=owner, preview_note=note)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    @property
    def needs_control_probe(self):
        return self.device is not None and getattr(self.worker, "needs_probe", False)

    @property
    def control_profile(self):
        return self.setup_profile or self.profile

    def accept_control_probe(self):
        evidence = self.worker.measured_control
        if not self.needs_control_probe or self.busy or evidence is None:
            raise ValueError("请先完成本次连接的检测。")
        profile = self.control_profile
        previous = profile.control_evidence
        old_scale = previous.measured_scale if previous else evidence.declared_scale
        old_space = previous.coordinate_space if previous else "work"
        old_report = previous.xy_report if previous else CARTESIAN_REPORT
        if (old_scale != evidence.measured_scale or old_space != evidence.coordinate_space
                or old_report != evidence.xy_report or previous and previous.firmware != evidence.firmware):
            profile = replace(profile, datum=None, offset=None, area=None)
        profile = replace(profile, control_evidence=evidence)
        if self.setup_profile is None:
            self._persist_profile(profile)
        else:
            self.setup_profile = profile
        self.worker.accept_control(evidence)
        self.worker.trace.record("坐标识别", f"已核对相对试动 · 回报={evidence.xy_report}")
        self.invalidate_datum()
        self.refresh_buttons()

    def open_initialization(self, parent=None, *, section=None):
        from .machine_initialization import InitializationDialog

        if self.busy is not None or self.device is None or self.dock_trial is not None:
            return
        if self.pending_stepper_restore is not None:
            self.message("请先在设备管理恢复上次校准的电机设置。", error=True)
            return
        dialog = InitializationDialog(self, parent or self, section=section)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    def open_devices(self, parent=None):
        from .machine_devices import DeviceDialog

        if self.closing:
            return
        dialog = self.findChild(DeviceDialog)
        if dialog is None:
            self.refresh_ports()
            dialog = DeviceDialog(self)
            dialog.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    @property
    def stepper_idle_delay(self):
        if self.device is not None:
            return getattr(self.worker, "reported_idle_delay", None)
        return None

    @property
    def pending_stepper_restore(self):
        return self.stepper_record.get("pending")

    @property
    def can_configure_stepper(self):
        return (self.device is not None and self.device.state == "Idle" and self.busy is None
                and not self.closing and not self.startup_pending
                and not getattr(self.worker, "retained_port", None)
                and self.stepper_idle_delay is not None)

    @property
    def stepper_motion_blocker(self):
        if self.pending_stepper_restore is not None:
            return "请先在设备管理恢复临时电机保持设置。"
        if self.profile and self.profile.z_hold_required and self.stepper_idle_delay != 255:
            return "此笔高只在持续保持时有效。请核对设备设置或重新校准笔高。"
        return ""

    def save_stepper_record(self, record):
        self.store.save_stepper_record(self.profile, record)
        self.stepper_record = record

    def set_stepper_idle_delay(self, value, *, temporary=False, restore=False):
        if not self.can_configure_stepper:
            return False
        current = self.stepper_idle_delay
        pending = self.pending_stepper_restore
        if restore and value != pending or not restore and pending is not None:
            return False
        if temporary and (value != 255 or current == 255 or self.setup_profile is None):
            return False
        try:
            # Persist the real previous value before a temporary controller write.
            if current < 255 and value == 255:
                record = {**self.stepper_record, "release": current}
                if temporary:
                    record["pending"] = current
                self.save_stepper_record(record)
        except (OSError, ValueError) as error:
            self.message(f"无法保存电机设置恢复记录：{error}", error=True)
            return False
        self.stepper_request = value, restore
        if self.submit("idle-delay", value, current):
            return True
        self.stepper_request = None
        return False

    def capture_position(self, callback, *, datum=False, commissioning=False, height=False):
        if self.device is None:
            return False
        context = self.connection_id, self.profile, self.frame, self.offset
        kind = "position-height" if height else "position-datum" if datum else "position-read"
        if self.submit(kind, commissioning):
            self.position_callback = callback, context
            return True
        return False

    def open_preparation(self):
        if self.preparation is not None or self.closing:
            return
        from .machine_panel_preparation import PreparationDialog
        dialog = self.preparation = PreparationDialog(self)
        try:
            dialog.present()
        finally:
            self.preparation = None
            dialog.deleteLater()
            self.refresh_buttons()

    def toggle_preview(self):
        self.preview_enabled = self.preview_button.isChecked()
        self.preview.setVisible(self.preview_enabled)
        if self.preview_enabled:
            self.update_preview()
            self.scroll.ensureWidgetVisible(self.preview)

    def positioned(self, result):
        self.job, self.area_problem = result
        self.update_page_states()
        self.update_preview()
        self.refresh_buttons()

    def position_failed(self, error):
        self.placement_error = str(error)
        self.registration = self.inherited_placement = self.job = None
        self.update_preview()
        self.message(str(error), error=True, page_specific=True)
        self.refresh_buttons()

    def import_legacy_marks(self):
        if not isinstance(self.template, FlowTemplate) or not self.profile:
            return
        marks = {}
        for layout in self.template.effective_layouts:
            if self.template.paper_origin(layout) is not None:
                key, size, mark, _ = page_context(self.template, self.snapshot, layout=layout)
                mark.validate_size(*size)
                marks[key] = mark.a
        if marks:
            try:
                self.store.import_marks(self.profile, marks)
            except (OSError, ValueError) as error:
                self.message(f"旧版纸面原点尚未导入：{error}", error=True)

    def sheet_context(self):
        return page_context(self.template, self.snapshot, self.paper_page.index)

    @property
    def orientation_page(self):
        if self.snapshot is None or self.paper_page is None:
            return None
        return self.snapshot.document_id, self.paper_page.index

    @property
    def page_orientation(self):
        return self.orientation_for(self.snapshot, self.paper_page.index, self.template) if self.orientation_page else None

    def orientation_for(self, snapshot, index, template):
        key = snapshot.document_id, index
        if key in self.page_orientations:
            return self.page_orientations[key]
        rule = self.orientation_rules.get(snapshot.document_id)
        return rule.angle(index, template) if rule else None

    def orientation_trial_needed(self):
        return self.page_orientation is not None and self.job is not self.orientation_trial_job

    def open_orientation_dialog(self, title="本页摆放方向", *, target=180):
        if (not self.current_page_ready() or not self.paper_page.strokes or
                self.busy or self.closing or self.dock_trial):
            return
        snapshot, page = self.snapshot, self.paper_page
        background = snapshot.pages[page.index].background
        image = QtGui.QImage.fromData(background.png_bytes(), "PNG") if background else QtGui.QImage()
        try:
            mark = self.turning_paper_mark()
        except (OSError, ValueError, TypeError, KeyError) as error:
            self.message(f"无法读取本机纸面原点：{error}", error=True)
            return
        document = snapshot.document_id
        rule = self.orientation_rules.get(document)
        dialog = PageOrientationDialog(self, page, image, title, target, mark,
                                       template=self.template, page_count=len(snapshot.pages),
                                       rule=rule, single_page=target == 0,
                                       override=self.page_orientations.get(self.orientation_page))
        try:
            if (dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted and
                    self.snapshot is snapshot and self.paper_page is page and self.current_page_ready() and
                    not self.busy and not self.closing):
                if dialog.scope == "this_page":
                    self.select_page_orientation(dialog.orientation)
                else:
                    self.set_orientation_rule(dialog.rule)
        finally:
            dialog.deleteLater()

    def select_page_orientation(self, orientation):
        if type(orientation) is not int or orientation not in (0, 180):
            raise ValueError("纸面方向须为 0° 或 180°。")
        if (not self.current_page_ready() or not self.paper_page.strokes or
                self.busy or self.closing or self.dock_trial):
            return False
        if self.page_orientation == orientation or (self.page_orientation is None and orientation == 0):
            return True
        self.page_orientations[self.orientation_page] = orientation
        self.orientation_changed(f"第 {self.paper_page.index + 1} 页采用 {orientation}° 摆放。")
        return True

    def set_orientation_rule(self, rule):
        if rule is not None and not isinstance(rule, ParityOrientation):
            raise ValueError("奇偶页摆放规则无效。")
        if (not self.current_page_ready() or self.busy or self.closing or self.dock_trial
                or (rule and rule.loop_only and not has_double_loop(self.template))):
            return False
        snapshot, template = self.snapshot, self.template
        document = snapshot.document_id
        old = self.orientation_rules.get(document)
        if old == rule and (rule is None or not any(key[0] == document and rule.angle(key[1], template) is not None
                                                  for key in self.page_orientations)):
            return True
        position = self.page_orientation
        for page in snapshot.pages:
            key = document, page.index
            if rule and rule.angle(page.index, template) is not None:
                self.page_orientations.pop(key, None)
            elif old and old.angle(page.index, template) is not None:
                # Switching a laid-out page back to normal also requires measurement.
                self.page_orientations.setdefault(key, 0)
        if rule is None:
            self.orientation_rules.pop(document, None)
        else:
            self.orientation_rules[document] = rule
        name = {"even": "偶数页旋转 180°", "odd": "奇数页旋转 180°"}
        text = name[rule.rotate] if rule else "已关闭奇偶页规则"
        if self.page_orientation != position:
            self.orientation_changed(text + "。")
        else:
            self.update_page_states()
            self.message(text + "。", page_specific=True)
        return True

    def orientation_changed(self, text):
        if self.temporary and self.profile and self.temporary[0] == self.sheet_context()[0]:
            key, fixture = self.temporary
            self.turning_mark_hint = key, self.profile.id, PageAlignment(fixture.alignment.a)
        self.temporary = None
        self.unplaced_preview = None
        self.progress.hide()
        self.reload_sheet()
        self.update_page_states()
        self.message(text + " 请按书写页的标识摆放，并重新对位和抬笔试走。", page_specific=True)

    def sheet_record(self, key, legacy):
        record = self.store.sheet(self.profile, key)
        if record is None and legacy:
            # Legacy A is a validated paper coordinate. Legacy device coordinates
            # used an arbitrary paper corner or a per-connection WPos.
            self.store.import_marks(self.profile, {key: legacy.a})
            record = self.store.sheet(self.profile, key)
        return record

    def turning_paper_mark(self):
        """Read a paper coordinate independently of any confirmed device position."""
        key, size, legacy, _ = self.sheet_context()
        profile_id = self.profile.id if self.profile else None
        if self.temporary and self.temporary[0] == key and self.datum_located:
            mark = self.temporary[1].alignment
        elif self.turning_mark_hint and self.turning_mark_hint[:2] == (key, profile_id):
            mark = self.turning_mark_hint[2]
        else:
            record = self.store.sheet(self.profile, key) if self.profile else None
            mark = PageAlignment(record["mark"]) if record else legacy
        if mark:
            mark.validate_size(*size)
        return mark

    def toggle_temporary(self):
        if self.temporary:
            self.temporary = None
            self.reload_sheet()
        else:
            self.open_alignment(temporary=True)

    def open_alignment(self, *, temporary=False):
        if not self.current_page_ready() or not self.device or self.busy or self.dock_trial:
            return
        key, _, legacy, title = self.sheet_context()
        recovery = not self.datum_located
        orientation = self.page_orientation
        if orientation is not None and recovery:
            self.message("纸面方向已更改。请先恢复设备停靠点，再重新对位。")
            return
        try:
            if orientation is not None:
                mark = self.turning_paper_mark()
                temporary = True
            else:
                record = self.sheet_record(key, legacy)
                mark = PageAlignment(record["mark"]) if record else None
        except (OSError, ValueError, TypeError, KeyError) as error:
            self.message(f"无法读取本机纸面原点：{error}", error=True)
            return
        if recovery and not self.profile.accepts_sheet(record):
            self.message("此版式尚无可恢复的纸面原点。请选择已实测的版式，或在设备管理中初始化。")
            return
        dialog = AlignmentDialog(self, key, (self.paper_page.width_mm, self.paper_page.height_mm),
                                 mark, title, recovery=recovery, temporary=temporary, orientation=orientation)
        try:
            if not dialog.exec() and temporary and orientation is None:
                self.temporary = None
                self.reload_sheet()
        finally:
            dialog.deleteLater()

    def restore_from_sheet(self, key, mark, status):
        point = self._require_datum_reading(status)
        record = self.store.sheet(self.profile, key)
        if (self.datum_located or not self.profile.accepts_sheet(record) or tuple(record["mark"]) != mark.a):
            raise ValueError("此版式没有可用于恢复的实测记录。")
        self._set_frame(dock_from_mark(self.profile.axes, record["virtual"], point))

    def measure_sheet(self, key, mark, status, *, recovery=False, temporary=False, orientation=None):
        point = self._require_datum_reading(status)
        if not self.current_page_ready() or self.sheet_context()[0] != key:
            raise ValueError("页面已变化，请重新选择纸面原点。")
        if orientation != self.page_orientation:
            raise ValueError("纸面摆放方向已变化，请重新对位。")
        mark.validate_size(self.paper_page.width_mm, self.paper_page.height_mm)
        if recovery:
            self.restore_from_sheet(key, mark, status)
        elif self.datum_located:
            if orientation is not None:
                adjusted = PageAlignment(mark.a, angle=pi if orientation == 180 else 0)
                self.temporary = (key, FixturePlacement(adjusted, point, f"本张纸 {orientation}° 对位"))
                self.turning_mark_hint = key, self.profile.id, PageAlignment(mark.a)
            elif temporary:
                self.temporary = (key, FixturePlacement(mark, point, "本张纸临时对位"))
            else:
                virtual = self.profile.datum.to_body(point, self.frame)
                _, size, _, title = self.sheet_context()
                layout = {"family": template_family(self.template, self.snapshot), "size": list(size),
                          "title": (title if getattr(self.template, 'name', None) == title
                                    else f"{getattr(self.template, 'name', '普通页面')} · {title}")}
                self.store.save_sheet(self.profile, key, mark.a, virtual, self.paper_page.index + 1, layout=layout)
                try:
                    cache_measured_paper(self.store.path.parent, key, self.template, self.paper_page.index)
                except (OSError, ValueError):
                    pass  # Optional preview. The saved measurement remains authoritative.
                self.temporary = None
        else:
            raise ValueError("请先恢复停靠点。")
        self.reload_sheet()

    def reload_sheet(self):
        self.marker_context_changed.emit()
        self.invalidate_registration()
        if self.fixture_placement:
            self.apply_fixture()

    def refresh_ports(self):
        self.scanned = True
        self.port_records = tuple(self.ports())
        if not self.port_records and self.device is None:
            self.message("未发现串口。请连接写字机后在设备管理中刷新。")
        self.refresh_buttons()

    def message(self, text, error=False, *, page_specific=False):
        if error and hasattr(self, "communication"):
            self.communication.record("界面提示", text)
        if error:
            self.machine_error.emit(text)
        self.report_error = error
        self.page_report = page_specific
        self.report.setText(text)
        self.report.setVisible(bool(text))
        set_tone(self.report, "danger" if error else "status")
        if hasattr(self, "studio_panel"):
            self.studio_panel.refresh_report()
        show_in_workspace = self.is_moving or error
        self.status_changed.emit(f"写字机 · {text}" if text and show_in_workspace else "")
        self.machine_state.emit()

    @property
    def is_moving(self):
        return self.busy in {"setup-xy", "setup-z", "pressure-z", "setup-line", "pressure-line", "probe-units",
                             "dry", "write", "axis-trial", "jog", "device-jog", "return", "page-return", "pen"}

    @property
    def pen_raised(self):
        return (not self.pen_height_uncertain and self.device is not None
                and abs(self.device.position[2] - self.control_profile.pen_drive.up) <= Z_TOLERANCE_MM)

    def showEvent(self, event):
        super().showEvent(event)
        if not self.scanned:
            self.refresh_ports()
        self.refresh_document()

    def set_document(self, snapshot, index, ready, template=None):
        if hasattr(self,"layout_document"):
            self.layout_document = (snapshot,index,ready,template)
            return
        self.candidate_template = template
        self.candidate = (snapshot, index) if ready and snapshot and snapshot.pages else None
        if self.isVisible():
            self.refresh_document()
        else:
            self.marker_context_changed.emit()

    def follow_page(self, index):
        if hasattr(self,"layout_document"):
            return
        if self.candidate is None or self.busy is not None:
            return
        snapshot, _ = self.candidate
        if not 0 <= index < len(snapshot.pages):
            return
        changed = self.candidate[1] != index
        self.candidate = snapshot, index
        if changed:
            self.marker_context_changed.emit()
        if (snapshot is self.snapshot
                and self.page_list.currentRow() != index):
            with QtCore.QSignalBlocker(self.page_list):
                self.page_list.setCurrentRow(index)
            self.change_page()

    def refresh_document(self):
        if self.busy is not None or self.candidate is None:
            self.refresh_buttons()
            return
        snapshot, index = self.candidate
        if snapshot is self.snapshot and self.template is self.candidate_template:
            self.refresh_buttons()
            return
        if snapshot is self.snapshot and same_layout_revision(self.template, self.candidate_template):
            self.template = self.candidate_template
            self.import_legacy_marks()
            self.update_page_states()
            self.placement_work.cancel()
            self.registration = self.inherited_placement = self.job = None
            self.refresh_fixture()
            if self.fixture_placement:
                self.apply_fixture()
            else:
                self.update_preview()
                self.refresh_buttons()
            return
        for work in (self.session_work, self.estimate_work):
            work.cancel()
            work.cache.clear()
        self.preview_source = None
        self.completed_pages = self.page_history.bind(self, snapshot)
        self.snapshot = snapshot
        self.template = self.candidate_template
        self.import_legacy_marks()
        self.selected_pages = {}
        self.diagnostic_pages = {}
        if any(d.severity == "error" for d in snapshot.diagnostics):
            for pg in snapshot.pages:
                for item in (*pg.fragments, *pg.images):
                    self.diagnostic_pages.setdefault(item.span, set()).add(pg.index)
        with QtCore.QSignalBlocker(self.page_list):
            self.page_list.clear()
            self.page_list.addItems([f"第 {page + 1} 页" for page in range(len(snapshot.pages))])
            self.page_list.setCurrentRow(index)
        self.update_page_states()
        self.change_page()
        if self.plan_error:
            self.message(self.plan_error, error=True, page_specific=True)

    def select_page(self, index):
        if self.busy or self.closing:
            # Disabled lists can still receive programmatic selection changes.
            if self.raw_page is not None and index != self.raw_page.index:
                with QtCore.QSignalBlocker(self.page_list):
                    self.page_list.setCurrentRow(self.raw_page.index)
            return
        if self.raw_page is not None and index == self.raw_page.index:
            return
        if index >= 0:
            self.change_page()
            if not hasattr(self, "layout_document"):
                self.page_selected.emit(index)

    def update_page_states(self):
        following = self.page_history.summary(self).next_index
        for index in range(self.page_list.count()):
            active = index == self.page_list.currentRow()
            angle = self.orientation_for(self.snapshot, index, self.template)
            if active and self.busy == "write":
                status = "已暂停" if self.motion_phase == "paused" else "书写中"
            elif active and self.busy == "page-return":
                status = "回停中"
            elif index in self.completed_pages:
                status = "已完成"
            elif not self.snapshot.pages[index].paint_ops:
                status = "无可书写笔迹"
            elif index == following:
                status = "待换纸"
            elif angle is not None and not (active and self.registration):
                status = "需重新对位"
            else:
                status = "待写"
            item = self.page_list.item(index)
            turned = angle == 180
            face = item.font()
            if face.bold() != turned:
                face.setBold(turned)
                item.setFont(face)
            heading = f"第 {index + 1} 页"
            if turned:
                heading += " · 旋转 180°"
            item.setText(f"{heading} · {status}")
            item.setToolTip("本页须在机器上旋转 180° 摆放。" if turned else "")

    def change_page(self, *_):
        self.placement_error = ""
        index = self.page_list.currentRow()
        self.temporary = None
        self.turning_mark_hint = None
        self.orientation_trial_job = None
        paper = self.snapshot.page_profile
        # Direct writing preflights only the selected page. Preserve its original
        # index for the resumable journal. Export still uses the complete snapshot.
        self.plan_error = ""
        page = self.snapshot.pages[index]
        diagnostics = tuple(d for d in self.snapshot.diagnostics
                            if d.span not in self.diagnostic_pages or index in self.diagnostic_pages[d.span])
        scoped = replace(self.snapshot, pages=(page,), diagnostics=diagnostics)
        try:
            from ..document.limits import validate_snapshot
            validate_snapshot(scoped)
            if not scoped.plotter_exportable and not can_export_with_image_omission(scoped):
                problem = next((d.message for d in diagnostics if d.severity == "error"), "")
                raise ValueError(problem or "请先处理影响本页书写的排版问题。")
            if index not in self.selected_pages:
                self.selected_pages[index] = adapt_page(page, paper)
            self.raw_page = self.selected_pages[index]
        except ValueError as error:
            self.plan_error = f"本页预检失败：{error}"
            self.raw_page = PlotPage(index, paper.width_mm, paper.height_mm, ())
        self.registration = self.inherited_placement = self.job = self.unplaced_preview = None
        self.update_page_states()
        self.progress.hide()
        self.progress.reset()
        if self.page_report:
            self.message("")
        self.request_session()

    def request_session(self):
        self.placement_work.cancel()
        self.placement_work.cache.clear()
        page = self.raw_page
        device_id = self.profile.id if self.profile else None
        key = self.store.path.parent, page.index, device_id
        self.estimate_work.cancel()
        self.page_timing = None
        self.remaining_seconds = None
        if key not in self.session_work.cache:
            self.prepared = self.paper_page = self.journal = None
            self.progress_error = ""
            self.outdated_progress = False
            self.done, self.uncertain = 0, False
            self.fixture_placement = None
            self.preview.paper = self.preview_source = None
            self.preview.update()
            self.update_resume_hint()
            self.alignment_status.setText("正在准备当前页…")
            self.estimate_label.setText("正在计算本页预计用时…")
            self.route_stats.hide()
            self.route_stats.clear()
            self.original_order.setEnabled(False)
            self.refresh_buttons()
        background = self.snapshot.pages[page.index].background
        args = (key[0], self.snapshot.document_id, page, background.sha256 if background else "", device_id)
        # Trivial pages can restore their checkpoint immediately; dense geometry runs in the worker.
        small = len(page.strokes) <= 16 and sum(len(s.points) for s in page.strokes) <= 128
        self.session_work.request(key, prepare_page, args, self.session_ready, self.session_failed, immediate=small)

    def session_failed(self, error):
        self.job = self.paper_page = self.registration = None
        self.progress_error = f"无法准备本页笔迹：{error}"
        self.estimate_label.setText(self.progress_error)
        self.message(self.progress_error, error=True)
        self.refresh_buttons()

    def session_ready(self, prepared):
        self.prepared = prepared
        self.prepare_session()
        self.refresh_fixture()
        if (self.fixture_placement is not None
                and (self.registration is None or self.inherited_placement is not None)):
            self.apply_fixture()
            return
        if self.inherited_placement is not None:
            self.registration = self.inherited_placement = self.job = None
        self.update_preview()
        self.refresh_buttons()

    def prepare_session(self):
        page = self.raw_page
        self.progress_error = ""
        self.outdated_progress = False
        self.saved_placement = None
        self.done, self.uncertain = 0, False
        self.journal, routed = self.prepared
        with QtCore.QSignalBlocker(self.original_order):
            self.original_order.setChecked(self.prefer_original_order)
        if self.journal:
            try:
                data = self.journal.read_record()
                if data:
                    self.done, self.uncertain = data["completed"], data["check_stroke"]
                    if self.done == len(page.strokes) and self.done > 0:
                        self.completed_pages.add(page.index)
                        self.update_page_states()
                    current_route = data.get("route_version") == ROUTING_VERSION
                    if current_route or self.done == len(page.strokes):
                        self.journal = self.journal.restore_time(data)
                    if current_route:
                        self.saved_placement = data.get("placement")
                        if (self.saved_placement and self.saved_placement.get("orientation") == 180
                                and self.orientation_for(self.snapshot, page.index, self.template) is None
                                and (self.uncertain or 0 < self.done < len(page.strokes))):
                            self.page_orientations.setdefault((self.snapshot.document_id, page.index), 180)
                            self.update_page_states()
                        optimized = data["optimized"]
                        if type(optimized) is not bool:
                            raise ValueError("笔序记录损坏")
                        with QtCore.QSignalBlocker(self.original_order):
                            self.original_order.setChecked(not optimized)
                    elif self.uncertain or 0 < self.done < len(page.strokes):
                        self.outdated_progress = True
                        self.done, self.uncertain = 0, False
            except (KeyError, TypeError, ValueError, OSError) as error:
                self.progress_error = f"无法读取续写记录：{error}"
            self.journal = replace(self.journal, optimized=not self.original_order.isChecked())
        selected = page if self.original_order.isChecked() else routed
        if selected is not self.paper_page:
            self.unplaced_preview = None
        self.paper_page = selected
        self.original_order.setEnabled(not (self.journal and self.journal.path.exists()))

    def placement_details(self):
        if not self.registration or not self.profile:
            return None
        marks = self.registration
        result = {"anchor": list(marks.anchor), "origin": list(marks.origin),
                  "axes": asdict(self.profile.axes), "setup": "纸面原点",
                  "pen": self.profile.active_pen, "connection": self.connection_id}
        if self.page_orientation is not None:
            result.update(orientation=self.page_orientation, setup=f"{self.page_orientation}° 摆放")
        return result

    def change_routing(self):
        self.prefer_original_order = self.original_order.isChecked()
        if self.prepared is None or self.busy:
            return
        self.placement_work.cancel()
        self.placement_work.cache.clear()
        self.prepare_session()
        self.unplaced_preview = None
        if self.paper_page.strokes and self.registration:
            self.job, self.area_problem = prepare_position(self.paper_page, self.registration, self.confirmed_area)
        self.update_preview()
        self.refresh_buttons()

    def update_estimate(self):
        if not self.paper_page or not self.paper_page.strokes or not self.profile:
            self.estimate_work.cancel()
            self.page_timing = None
            self.remaining_seconds = None
            self.estimate_label.clear()
            self.route_stats.hide()
            self.route_stats.clear()
            return
        writing = self.busy == "write"
        start = self.run_start if writing else self.done
        position = self.run_position if writing else (self.device.position if self.device else None)
        limits = getattr(self.worker, "timing_limits", None)
        transport = getattr(self.worker, "timing_transport", None)
        motion = history = None
        complete = start == len(self.paper_page.strokes)
        if not complete and self.job and limits is not None and position is not None:
            xy, z = (self.active_write_feed if writing and self.active_write_feed else self.job_feed())
            motion = (position, self.profile.pen_drive.up, self.profile.writing_height,
                      xy, z, limits)
        if motion and transport is not None and self.store is not None:
            history = EtaHistory(self.store.path.with_name("plotter-eta-history"), self.profile.id)
        history_revision = self.run_eta_revision if writing else self.eta_revision
        key = (self.raw_page.index, self.paper_page is self.raw_page,
               self.job.registration if self.job else None, start, motion, transport if motion else None,
               history, history_revision if history is not None else None)
        if key not in self.estimate_work.cache and complete and self.page_timing is not None:
            self.display_remaining()
        elif key not in self.estimate_work.cache:
            self.page_timing = None
            self.remaining_seconds = None
            self.estimate_label.setText("正在计算本页预计用时…")
            self.route_stats.hide()
            self.route_stats.clear()
        args = self.paper_page, self.job, start, motion, transport, history
        self.estimate_work.request(key, measure_page, args, self.show_estimate,
                                   lambda error: self.estimate_label.setText(f"无法估算本页用时：{error}"))

    def show_estimate(self, measured):
        self.page_timing = measured
        self.display_remaining()
        if not self.busy:
            self.studio_panel.refresh_estimate()

    def display_remaining(self):
        if self.busy == "dry":
            self.refresh_motion_metrics()
            return
        timing = self.page_timing
        if timing is None:
            self.refresh_motion_metrics()
            return
        total = len(timing.remaining_ink) - 1
        done = total if self.raw_page.index in self.completed_pages else self.done
        ink_left = timing.remaining_ink[done]
        pace = self.run_eta_elapsed if self.busy == "write" else None
        self.remaining_seconds = 0. if done == total else timing.remaining(done, pace)
        elapsed = round(self.journal.elapsed()) if self.journal else 0
        partial = self.journal and self.journal.partial_time
        elapsed_text = f"{elapsed // 60} 分 {elapsed % 60} 秒"
        if partial:
            elapsed_text = "历史未记录" if not elapsed else "至少 " + elapsed_text
        if self.remaining_seconds is not None:
            seconds = round(self.remaining_seconds)
            eta = f"{seconds // 60} 分 {seconds % 60} 秒"
        elif not self.device:
            eta = "待连接设备"
        elif getattr(self.worker, "timing_limits", None) is None:
            eta = "设备未提供完整的速度和加速度参数"
        else:
            eta = "待确认纸面对位"
        self.estimate_label.setText(f"已耗费时间 {elapsed_text} · 预计剩余时间 {eta}")
        prefix = self.journal.skipped_prefix if self.journal else 0
        self.route_stats.setText(f"已书写距离 {timing.remaining_ink[prefix] - ink_left:.1f} mm · 剩余书写距离 {ink_left:.1f} mm")
        self.route_stats.show()
        self.refresh_motion_metrics()

    def refresh_motion_metrics(self):
        if self.busy in {"write", "dry"} and hasattr(self, "studio_panel"):
            self.studio_panel.refresh_motion()

    @property
    def incomplete_job(self):
        journal = self.journal
        return bool(journal and journal.path.exists()
                    and (self.progress_error or self.outdated_progress or self.uncertain
                         or self.done < journal.total))

    def discard_incomplete_job(self):
        if self.busy or self.closing or not self.incomplete_job:
            return
        journal = self.journal
        if not self.confirm("取消本页续写记录", "清除本页的续写进度？换上空白纸后，可以从第一笔开始书写。"):
            return
        if self.busy or self.journal is not journal:
            return
        lock = None
        if self.session_lock is None and self.profile and self.store:
            lock = QtCore.QLockFile(str(self.store.path.parent / ("plotter-session-" + digest(self.profile.id) + ".lock")))
            lock.setStaleLockTime(0)
            if not lock.tryLock(0):
                self.message("这个设备档案正由另一个窗口使用，无法清除进度。", error=True)
                return
        try:
            journal.path.unlink(missing_ok=True)
        except OSError as error:
            self.message(f"无法清除续写记录：{error}", error=True)
            return
        finally:
            if lock:
                lock.unlock()
        with QtCore.QSignalBlocker(self.original_order):
            self.original_order.setChecked(self.prefer_original_order)
        self.change_routing()
        self.update_estimate()
        self.message("已取消本页续写记录。换上空白纸后可从头开始。", page_specific=True)

    def update_resume_hint(self):
        text = self.progress_error
        if self.outdated_progress:
            text = "旧版笔序的作业无法续写。换上空白纸后，可从第一笔重写本页。"
        if not text and (self.done or self.uncertain):
            text = self.confirmed_stroke_text(self.done) + "。"
            if self.uncertain:
                text += f"请从第 {self.done + 1} 笔起核对纸面，可点「预览落笔区域」查看位置。"
            text += "续写前请确认本页对位。"
        self.resume_hint.setText(text)
        self.resume_hint.setVisible(bool(text))

    def invalidate_registration(self):
        self.placement_work.cancel()
        self.orientation_trial_job = None
        self.registration = self.inherited_placement = self.job = None
        self.refresh_fixture()
        self.update_preview()
        self.refresh_buttons()

    def current_page_ready(self):
        if self.paper_page is None:
            return False
        return (self.candidate is not None and self.candidate[0] is self.snapshot
                                     and self.template is self.candidate_template)

    def refresh_fixture(self):
        self.fixture_placement = None
        if not self.datum_located or not self.current_page_ready():
            return
        try:
            key, size, legacy, _ = self.sheet_context()
            if self.temporary and self.temporary[0] == key:
                self.fixture_placement = self.temporary[1]
                return
            if self.page_orientation is not None:
                return
            record = self.sheet_record(key, legacy)
            if self.profile.accepts_sheet(record):
                mark = PageAlignment(record["mark"])
                mark.validate_size(*size)
                point = self.profile.datum.to_work(record["virtual"], self.frame)
                self.fixture_placement = FixturePlacement(mark, point, f"第 {record['source']} 页实测")
        except (OSError, ValueError, KeyError, TypeError) as error:
            self.message(f"无法读取本机纸面原点。{error}", error=True)

    def apply_fixture(self):
        self.placement_error = ""
        self.area_problem = ""
        fixture = self.fixture_placement
        if not self.datum_located or not fixture or not self.current_page_ready():
            return
        self.placement_work.cancel()
        alignment = fixture.alignment
        registration = self.profile.axes.register(alignment.a, fixture.position,
                                                  angle=alignment.angle, scale=alignment.scale)
        self.registration, self.inherited_placement, self.job = registration, fixture, None
        page = self.paper_page
        if page.strokes:
            key = (id(page), registration, self.confirmed_area)
            small = len(page.strokes) <= 16 and sum(len(s.points) for s in page.strokes) <= 128
            self.placement_work.request(key, prepare_position, (page, registration, self.confirmed_area),
                                        self.positioned, self.position_failed, immediate=small)
        self.update_preview()
        self.refresh_buttons()

    def fixture_still_matches(self, previous):
        self.refresh_fixture()
        if previous is not None and previous == self.fixture_placement:
            return True
        self.invalidate_registration()
        self.message("摆放或设备坐标已变化，请重新核对本页对位。", page_specific=True)
        return False

    def update_preview(self):
        coords = self.registration
        display = None
        marks = (coords.origin,) if coords else ()
        if self.preview_enabled and self.paper_page:
            index = self.paper_page.index
            if self.preview_source != (id(self.snapshot), index):
                self.preview.set_paper(self.snapshot, index)
                self.preview_source = id(self.snapshot), index
            display = preview_registration(self.paper_page.width_mm, self.paper_page.height_mm, self.page_orientation)
            if not coords and self.page_orientation is not None and self.current_page_ready():
                try:
                    mark = self.turning_paper_mark()
                    if mark:
                        marks = (display.place(mark.a),)
                except (OSError, ValueError, TypeError, KeyError):
                    pass
            if self.paper_page.strokes and not coords and (
                    self.unplaced_preview is None or self.unplaced_preview.registration != display):
                try:
                    self.unplaced_preview = position_page(self.paper_page, display)
                except ValueError:
                    self.unplaced_preview = None
        self.update_resume_hint()
        self.update_estimate()
        if self.preview_enabled:
            self.preview.set_paths(self.job if coords else self.unplaced_preview, coords, self.confirmed_area if coords else None,
                                   marks, self.done if self.uncertain else None,
                                   display=display, dock=self.frame if coords and self.page_orientation is not None else None)
        page = f"第 {self.raw_page.index + 1} 页" if self.raw_page else "当前页"
        if self.page_orientation == 180:
            page += " · 旋转 180°"
        if coords:
            source = self.inherited_placement
            self.alignment_status.setText(f"{page}已对位 · {source.source if source else '本张纸'}")
        elif self.page_orientation is not None:
            self.alignment_status.setText(f"{page} · 摆放 {self.page_orientation}° · 待重新对位")
        elif self.raw_page and isinstance(self.template, FlowTemplate):
            self.alignment_status.setText(f"{page}待对位。请将笔尖对准本版式的纸面原点。")
        else:
            self.alignment_status.setText(f"{page}待对位")

    def take_next_action(self):
        if self.help_target is not None:
            self.help_target.click()

    def write_blocker(self, retained, document_ready, ready):
        if self.closing:
            return "正在关闭写字机控制。", None
        if self.busy:
            return "请等待当前设备操作完成。", None
        if not self.device:
            if retained:
                return "串口已保留。请重新读取设备状态。", None
            if not self.profile:
                return "请在设备管理中添加或选择写字机。", None
            if self.available_port() is None:
                return "未找到所选设备的串口。请连接设备并在设备管理中刷新。", None
            return "请连接所选写字机。", None
        if self.startup_pending:
            return "请等待开机自检结束，再核对笔架位置。", self.manage_devices
        if self.stepper_motion_blocker:
            return self.stepper_motion_blocker, self.manage_devices
        if not self.datum_located:
            return "请初始化或恢复停靠点。", None
        if not document_ready or self.page_list.currentRow() < 0:
            return "请打开文档并选定要书写的一页。", None
        if self.progress_error:
            return self.progress_error, None
        if not ready:
            return "正在准备所选页的笔迹…", None
        if not self.job:
            if self.plan_error:
                return self.plan_error, None
            if not self.raw_page.strokes:
                return "所选页没有可书写笔迹。", None
            if self.placement_error:
                return self.placement_error, None
            if self.registration:
                return "正在计算本页落笔位置…", None
            return "待对位，请设置本版式的纸面原点。", self.align_button
        if not self.pen_raised:
            return "开始书写前请先抬笔。", self.pen_button
        if self.orientation_trial_needed():
            return "请先对当前摆放方向完成抬笔试走。", self.dry_button
        return "", None

    def refresh_buttons(self, *_):
        busy, connected = self.busy is not None or self.closing, self.device is not None
        retained = bool(getattr(self.worker, "retained_port", None))
        moving = self.is_moving
        available = connected and not busy
        positioning = available
        safe = positioning and self.datum_located
        ready = self.current_page_ready()
        document_ready = self.candidate is not None and self.candidate[0] is self.snapshot
        self.discard_job_button.setVisible(not busy and self.incomplete_job)
        self.page_list.setEnabled(document_ready and not busy)
        self.device_picker.setEnabled(not connected and not retained and not busy)
        self.manage_devices.setEnabled(not self.closing)
        self.release_port_button.setVisible(retained)
        self.release_port_button.setEnabled(not busy)
        self.link_button.setText("清除旧队列并读取状态" if retained and getattr(self.worker, "queue_needs_clear", False) else "重新读取状态" if retained else "断开" if connected else "连接")
        self.link_button.setEnabled(not busy and
                                    (retained or connected or self.available_port() is not None))
        needs_datum = connected and not self.datum_located
        self.initialize_button.setVisible(needs_datum)
        self.connection_hint.setVisible(self.profile is not None)
        self.initialize_button.setText("确认当前位置就是原停靠点" if self.has_dock else "开始初始化…")
        if self.needs_control_probe:
            self.initialize_button.setText("开始设备识别…")
        self.initialize_button.setEnabled(bool(positioning and needs_datum and not self.dock_trial and not self.startup_pending
                                               and (self.needs_control_probe or not self.has_dock or self.pen_raised)))
        self.align_button.setEnabled(bool(ready and available and not self.dock_trial and not self.startup_pending))
        self.align_button.setText("使用纸面原点恢复…" if needs_datum else
                                  "重新对位…" if self.page_orientation is not None else "设置纸面原点…")
        self.temp_button.setVisible(self.page_orientation is None)
        self.orientation_reset.setVisible(self.page_orientation == 180)
        self.orientation_reset.setEnabled(ready and not busy and not self.dock_trial)
        if needs_datum and self.page_orientation is not None:
            self.align_button.setEnabled(False)
        self.temp_button.setText("取消临时对位" if self.temporary else "临时对位…")
        self.temp_button.setEnabled(bool(safe and self.fixture_placement))
        self.preview_button.setEnabled(ready and not busy)
        self.refresh_motion_controls(self.nudge, positioning and self.datum_located)
        self.refresh_pen_button(self.pen_button)
        self.moving_down.setText("原地落笔" if self.can_pause_for_pen and
                                 self.motion_phase == "paused" else "暂停并落笔")
        self.moving_down.setVisible(self.can_pause_for_pen)
        self.moving_down.setEnabled(self.pen_button.isEnabled())
        self.return_button.setEnabled(safe and self.pen_raised)
        self.dry_button.setEnabled(safe and ready and self.job is not None and not self.area_problem
                                   and not self.startup_pending and not self.stepper_motion_blocker)
        self.help_target = None
        motion = motion_view(self)
        if motion:
            text = "继续" if motion.paused else "暂停"
            self.write_button.setText(motion.primary_text if motion.pending else text)
            self.write_icon.set_name(None if motion.pending else "play" if motion.paused else "pause")
            self.write_button.setEnabled(motion.primary_enabled)
            hint = motion.title + "。" + motion.description
            blocker = ""
        else:
            self.write_icon.set_name(None)
            self.write_button.setText("核对纸面并续写…" if self.done or self.uncertain else "开始书写")
            if self.outdated_progress or (self.raw_page and self.done and self.done == len(self.raw_page.strokes)):
                self.write_button.setText("换纸后重写本页…")
            blocker, self.help_target = self.write_blocker(retained, document_ready, ready)
            # A trial always covers the full page. Resuming a subset is checked
            # separately by run_job against its actual starting stroke.
            if self.job and self.area_problem and (self.help_target is self.dry_button or
                    (not blocker and not self.uncertain and self.done in (0, len(self.job.strokes)))):
                blocker, self.help_target = self.area_problem, None
            self.write_button.setEnabled(not blocker)
            if blocker:
                hint = ("续写记录或笔迹准备失败，请查看本页报告。" if self.progress_error and blocker == self.progress_error else blocker)
            elif self.outdated_progress:
                hint = "旧版作业无法续写，请换纸后重写本页。"
            elif self.done and self.done == len(self.raw_page.strokes):
                hint = "本页已写完，请换纸后再开始。"
            elif self.uncertain:
                hint = f"{self.confirmed_stroke_text(self.done)}，请从第 {self.done + 1} 笔起核对纸面。"
            elif self.done:
                hint = self.confirmed_stroke_text(self.done) + "，请核对纸面后续写。"
            elif self.job is not None and self.orientation_trial_job is self.job:
                hint = "抬笔试走已完成，可以开始书写。"
            else:
                hint = "已就绪，可以开始书写。"
        page_index = self.page_list.currentRow()
        if page_index >= 0 and (not moving or self.busy in {"write", "dry", "page-return"}):
            hint = f"第 {page_index + 1} 页 · {hint}"
        if not busy and self.help_target is None:
            if not connected:
                self.help_target = self.link_button if self.link_button.isEnabled() else self.manage_devices
            elif needs_datum and not self.stepper_motion_blocker:
                self.help_target = self.initialize_button
        self.next_action.setVisible(self.help_target is not None and self.help_target.isEnabled())
        if self.help_target is not None:
            self.next_action.setText(self.help_target.text())
        self.primary_hint.setText(hint)
        self.primary_hint.setToolTip(blocker or hint)
        self.write_button.setToolTip(hint)
        set_tone(self.primary_hint, "warning" if blocker else "status")
        writing = motion is not None and motion.stage == "write"
        self.finish_stroke.setVisible(writing)
        self.finish_stroke.setEnabled(writing and motion.primary_enabled)
        self.stop_button.setVisible(moving)
        self.stop_button.setEnabled(bool(motion and motion.stop_enabled))
        if self.busy != "write":
            plugins = self.plugin_catalog.active()
            if plugins != self.mounted_plugins:
                self.plugin_commands.reload(plugins)
                self.mounted_plugins = plugins
        self.plugin_commands.refresh(bool(ready and self.paper_page.strokes), busy)
        self.studio_panel.refresh(blocker, ready, retained)
        if self.preparation is not None:
            self.preparation.refresh()
        self.machine_state.emit()

    def submit(self, kind, *args):
        if kind in {"connect", "disconnect", "pen"}:
            detail = kind
            if kind == "pen":
                detail += " 落笔" if args[0] else " 抬笔"
            elif kind == "connect":
                detail += f" {args[0]}"
            self.communication.record("用户操作", detail)
        if self.busy is not None or self.closing:
            self.communication.record("操作被拦截", f"{kind} · 当前操作 {self.busy} · 窗口关闭中 {self.closing}")
            return False
        retained = getattr(self.worker, "retained_port", None)
        if retained and kind not in {"connect", "disconnect", "debug-console"}:
            self.communication.record("操作被拦截", f"{kind} · 请先重新读取 {retained} 状态")
            return False
        motion = kind not in {"startup-rest", "connect", "disconnect", "position-datum", "position-read", "position-height", "debug-console", "idle-delay"}
        if self.startup_pending and kind not in {"connect", "disconnect", "startup-rest", "debug-console"}:
            self.message("请在设备管理或初始化向导确认开机动作已结束。", error=True)
            return False
        if kind in {"write", "dry", "return", "page-return", "axis-trial"} and self.stepper_motion_blocker:
            self.message(self.stepper_motion_blocker, error=True)
            return False
        trial = self.dock_trial
        commissioning = trial and trial.connection == self.connection_id
        if kind == "axis-trial" and not commissioning:
            self.message("请在初始化向导的轴线校正步骤试画 X/Y。", error=True)
            return False
        probe_action = kind == "probe-units"
        if self.needs_control_probe and motion and not (probe_action or kind == "pen"):
            self.message("请先在设备管理的初始化向导中识别坐标单位。", error=True)
            return False
        setup_action = kind in {"setup-xy", "setup-z", "setup-line"}
        if setup_action and self.setup_profile is None:
            return False
        pressure_action = kind in {"pressure-z", "pressure-line"}
        if pressure_action:
            reason = self.pressure_trial_blocker(planar=kind == "pressure-line")
            if reason:
                self.message(reason, error=True)
                return False
        recovery_action = probe_action or setup_action or pressure_action or kind in {"jog", "device-jog", "pen"}
        if motion and not self.datum_located and not recovery_action and not (commissioning and kind == "axis-trial"):
            self.message("请先恢复停靠点。", error=True)
            return False
        if kind in {"write", "dry"} and (args[0] is not self.job or not self.current_page_ready()
                                        or args[0].index != self.page_list.currentRow()):
            return False
        if kind in {"return", "page-return"}:
            try:
                if args[0] != self.frame:
                    raise ValueError("停靠点已变化，请重新核对。")
                idle_xy(self.device, self.profile.pen_drive.up)
            except ValueError as error:
                self.message(str(error), error=True)
                return False
        area = trial.area if commissioning else self.confirmed_area
        if kind in {"device-jog", "jog"}:
            if self.profile is None or self.device is None:
                return False
            offset, _, feed = args
            if area is not None:
                x, y = self.device.position[:2]
                target = machine_point((x + offset[0], y + offset[1]))
                if not (area.contains((x, y)) and area.contains(target)):
                    self.message("点动路径超出已确认的工作范围。", error=True)
                    return False
            args = offset, area, feed
        elif kind == "axis-trial":
            axes, feed = args
            self.trial_axes_sent = axes
            args = axes, area, feed, area, self.control_profile.writing_height, self.control_profile.job_z_feed
        # Clear any proof left by older versions and lock the profile while connected.
        if kind == "connect" and not retained:
            # Keep the consume/open/close/save sequence exclusive across app
            # instances, including the interval after the serial handle closes.
            try:
                self.store.path.parent.mkdir(parents=True, exist_ok=True)
            except OSError as error:
                self.message(f"无法打开设备档案：{error}", error=True)
                return False
            lock_path = self.store.path.parent / ("plotter-session-" + digest(self.profile.id) + ".lock")
            self.session_lock = QtCore.QLockFile(str(lock_path))
            self.session_lock.setStaleLockTime(0)
            if not self.session_lock.tryLock(0):
                self.session_lock = None
                self.message("此设备档案正在由另一个窗口使用。", error=True)
                return False
            try:
                self.store.exchange_checkpoint(self.profile)
            except (ValueError, OSError) as error:
                self.release_session_lock()
                self.message(f"无法撤销上次停机记录：{error}", error=True)
                return False
        self.motion_phase = ""
        self.busy = kind
        if kind == "connect":
            args = (*args, self.control_profile.pen_drive, self.control_profile.control_evidence,
                    bool(self.profile.datum and self.profile.datum.boot_mode == "moving"),
                    self.profile.datum is None and self.profile.control_evidence is None)
        if hasattr(self.worker, "z_feed"):
            self.worker.z_feed = self.control_profile.writing_z_feed if self.control_profile else None
        if not self.worker.submit(kind, *args):
            if kind == "connect" and not retained:
                self.release_session_lock()
            self.busy = None
            return False
        if not self.worker.isRunning():
            self.worker.start()
        self.refresh_buttons()
        return True

    def release_session_lock(self):
        if self.session_lock is not None:
            self.session_lock.unlock()
            self.session_lock = None

    def available_port(self):
        if self.profile is None:
            return None
        matches = [p.portName() for p in self.port_records
                   if getattr(p, "serialNumber", lambda: "")() == self.profile.serial
                   and (self.profile.serial or p.portName() == self.profile.port)]
        if self.profile.port in matches:
            return self.profile.port
        return matches[0] if len(matches) == 1 else None

    def toggle_connection(self, *, confirmed_profile=None):
        if port := getattr(self.worker, "retained_port", None):
            self.submit("connect", port, self.profile.serial)
        elif self.device is None:
            self.refresh_ports()
            if port := self.available_port():
                if not self.profile.serial and confirmed_profile != self.profile.id and not self.confirm("核对设备",
                        f"此串口没有设备序列号。请确认连接的是「{self.profile.name}」原先登记的写字机。"):
                    return
                if self.submit("connect", port, self.profile.serial):
                    self.message(f"正在读取 {port} 的设备状态…")
            else:
                self.message("未找到与所选设备档案匹配的串口。", error=True)
        else:
            self.submit("disconnect")

    def motion_controls(self, move, *, z_feed=None, dock=False):
        pad = PositionNudge("抬笔点动", unit="mm", minimum=.1, maximum=100, plotter=True, z_feed=z_feed, dock=dock)
        pad.moved.connect(move)
        pad.feed_changed.connect(self.change_feed)
        return pad

    def refresh_motion_controls(self, pad, can_move):
        feed = self.motion_feed
        can_edit = bool(self.profile and self.busy is None and not self.closing)
        pad.show_motion_settings(feed, can_move=can_move and not self.needs_control_probe, can_edit=can_edit,
                                 maximum=self.reported_xy_feed)

    @property
    def reported_xy_feed(self):
        return getattr(self.worker, "max_xy_feed", None) if self.device is not None else None

    @property
    def xy_feed_limit(self):
        return self.reported_xy_feed or DEFAULT_WRITE_FEED

    @property
    def motion_feed(self):
        stored = self.profile.feed if self.profile else DEFAULT_WRITE_FEED
        return min(stored, self.xy_feed_limit)

    def change_feed(self, value, *, z=False):
        if not self.profile or self.busy or self.closing:
            return
        field = "writing_z_feed" if z else "feed"
        if getattr(self.profile, field) == value:
            return
        try:
            self._persist_profile(replace(self.profile, **{field: value}))
            self.update_estimate()
        except (OSError, ValueError) as error:
            axis = "Z 轴" if z else "XY 运动"
            self.message(f"{axis}速度未能保存。{error}", error=True)
        self.refresh_buttons()

    def jog(self, x, y):
        if self.profile and self.device is not None:
            self.submit("jog", self.profile.axes.map(x, y), self.confirmed_area, self.motion_feed)

    @property
    def can_pause_for_pen(self):
        if self.busy == "write" and self.worker.control and self.worker.control.finish_stroke.is_set():
            # A new pause would leave a finishing job waiting for a disabled Resume.
            return False
        return self.is_moving and self.busy not in {
            "pen", "probe-units", "setup-z", "pressure-z", "setup-xy", "setup-line", "pressure-line"}

    def eventFilter(self, watched, event):
        if watched in (getattr(self, "write_button", None), getattr(self, "next_action", None)):
            event_type = QtCore.QEvent.Type
            if event.type() == event_type.MouseButtonDblClick:
                return True
            if event.type() == event_type.KeyPress and event.isAutoRepeat():
                return True
        if (watched is getattr(self, "pen_button", None) and not watched.isEnabled()
                and event.type() == QtCore.QEvent.Type.MouseButtonPress):
            self.communication.pen_click("落笔" in watched.text(), f"{watched.text()} · {watched.toolTip()}", blocked=True)
        return super().eventFilter(watched, event)

    def refresh_pen_button(self, button):
        moving = self.can_pause_for_pen
        down = self.device is not None and not self.pen_raised
        if moving:
            button.setText("原地抬笔" if self.motion_phase == "paused" else "暂停并抬笔")
        else:
            button.setText("抬笔" if down else "落笔")
        reason = ""
        if self.closing:
            reason = "设备窗口正在关闭"
        elif not self.device:
            reason = "请先重新读取设备状态" if getattr(self.worker, "retained_port", None) else "请先连接写字机"
        elif self.startup_pending:
            reason = "请先确认开机动作已结束"
        elif self.device.state != "Idle":
            reason = f"当前设备状态为 {self.device.state}"
        elif self.device.coordinate_space == "machine" and (
                self.needs_control_probe or self.control_profile.pen_drive.down is None):
            reason = "请先在初始化向导中记录抬笔和落笔高度"
        elif self.busy and (not moving or self.worker.control.stop_requested.is_set()):
            reason = f"正在处理设备操作 {self.busy}"
        button.setToolTip(reason)
        button.setEnabled(not reason)

    def request_moving_pen(self, down):
        if self.can_pause_for_pen and not self.closing:
            target = self.profile.writing_height if down else self.profile.pen_drive.up
            self.communication.record("用户操作", f"请求停稳后原地升降笔，目标 Z={target:g}")
            if self.worker.control.request_idle_pause(target):
                self.message("正在等待已发送的行程停稳，随后原地升降笔。")
                self.refresh_buttons()

    def on_pen_state(self, control, status):
        if self.closing or not self.device or not self.is_moving or self.worker.control is not control:
            return
        self.device = status
        self.show_position()
        if control.pause_at_idle.is_set() and not control.stop_requested.is_set():
            self.message("已暂停，笔尖已抬起。" if self.pen_raised else "已暂停，笔尖已落下。")
        self.refresh_buttons()

    def toggle_pen(self):
        self.communication.pen_click("落笔" in self.pen_button.text(), self.pen_button.text())
        if self.can_pause_for_pen:
            self.request_moving_pen(False)
        elif self.device and not self.busy and not self.closing and self.device.state == "Idle":
            self.submit("pen", self.pen_raised, self.confirmed_area, self.profile.writing_height, self.profile.job_z_feed)

    def raise_pen(self):
        if self.can_pause_for_pen:
            self.request_moving_pen(False)
        elif self.device is not None and not self.pen_raised:
            self.submit("pen", False, self.confirmed_area, self.profile.writing_height, self.profile.job_z_feed)

    def handle_primary(self):
        if self.is_moving:
            self.toggle_pause()
        else:
            self.start_writing()

    def open_plot_plugin(self, view, plugin=None):
        self.plugin_commands.open_dialog(view, plugin)

    def pressure_for(self, job, start=0):
        if not self.profile or job is None or not any(
                any(p is not None for p in s.pressures) for s in job.strokes[start:]):
            return None
        try:
            for plugin in self.mounted_plugins:
                if plugin.settings_view:
                    mapping = self.store.pressure_mapping(self.profile, plugin.plugin_id)
                    if mapping is not None:
                        return mapping
        except (TypeError, ValueError, OSError) as error:
            self.communication.record("压力映射", f"无法读取标定，使用常规落笔高度。{error}")
        return None

    def pressure_trial_blocker(self, *, planar=False):
        if self.closing or self.busy is not None or self.setup_profile is not None or self.dock_trial is not None:
            return "请等当前设备操作结束。"
        if self.device is None or self.profile is None:
            return "请先在写字机面板连接并选择要标定的设备和笔具。"
        if getattr(self.worker, "retained_port", None) or self.startup_pending or self.device.state != "Idle":
            return "请先在设备管理确认写字机已停稳并可用。"
        if self.needs_control_probe or self.profile.pen_drive.down is None:
            return "请先在设备管理完成升降笔初始化。"
        if planar and self.profile.limit_area_enabled and self.confirmed_area is None:
            return "平面移动和试写前，请在写字机面板恢复停靠点以确认工作范围。"
        return self.stepper_motion_blocker

    def open_pressure_dialog(self, parent, plugin):
        profile = self.profile
        try:
            current = self.store.pressure_mapping(profile, plugin.plugin_id) if profile else None
        except (TypeError, ValueError, OSError) as error:
            parent.feedback(f"无法读取书写压力设置。{error}")
            return False

        def save(mapping):
            if self.profile != profile or plugin not in self.plugin_catalog.active():
                raise ValueError("当前设备或插件已变化，请重新打开设置。")
            self.store.save_pressure_mapping(profile, plugin.plugin_id, mapping)

        dialog = PressureDialog(parent, self, plugin.settings_view["title"], profile, current, save)
        try:
            return dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted
        finally:
            dialog.deleteLater()

    def move_pressure_z(self, operation, value=0.):
        if reason := self.pressure_trial_blocker():
            self.message(reason, error=True)
            return False
        profile = self.profile
        speed = profile.writing_z_feed or manual_z_feed(profile.pen_drive.positive)
        return self.submit("pressure-z", operation, value, profile.writing_height, speed, self.confirmed_area)

    def jog_pressure(self, x, y, feed):
        if reason := self.pressure_trial_blocker(planar=True):
            self.message(reason, error=True)
            return False
        return self.submit("device-jog", self.profile.axes.map(x, y), self.confirmed_area,
                           min(feed, self.xy_feed_limit))

    def write_pressure_trial(self, height, feed):
        if reason := self.pressure_trial_blocker(planar=True):
            self.message(reason, error=True)
            return False
        profile = self.profile
        return self.submit("pressure-line", profile.axes, self.confirmed_area,
                           min(feed, self.xy_feed_limit), height, profile.job_z_feed)

    def confirmed_stroke_text(self, done):
        skipped = self.journal.skipped_prefix if self.journal else 0
        if skipped:
            return f"已跳过前 {skipped} 笔，已确认书写 {max(0, done - skipped)} 笔"
        return f"已确认完成 {done} 笔"

    def start_writing(self, *, manual_start=None, proposal_blocker=None):
        if (self.busy or self.closing or self.reviewing_start or self.job is None or not self.pen_raised
                or self.progress_error or not self.current_page_ready()):
            return
        if self.orientation_trial_needed():
            self.message("请先对当前摆放方向完成抬笔试走。", page_specific=True)
            return
        if manual_start is not None and (self.outdated_progress or not 0 <= manual_start < len(self.job.strokes)):
            return
        if manual_start is None and not (self.done or self.uncertain or self.outdated_progress):
            # An ordinary first write uses only the device's verified work area.
            # Without one the controller applies its usual pen-up travel checks.
            self.run_job("write")
            return
        self.reviewing_start = True
        try:
            self.review_writing(manual_start, proposal_blocker)
        except (ValueError, OSError) as error:
            self.message(f"无法核对续写记录。{error}", error=True)
        finally:
            self.reviewing_start = False

    def review_writing(self, manual_start, proposal_blocker):
        job, journal = self.job, self.journal
        page, snapshot = self.paper_page, self.snapshot
        connection, profile, frame = self.connection_id, self.profile, self.frame
        position, area, angle = self.device.position, self.confirmed_area, self.page_orientation
        record = journal.read_record() if journal else None
        if (self.done or self.uncertain) and (not record or
                (record["completed"], record["check_stroke"]) != (self.done, self.uncertain)):
            raise ValueError("进度已变化，请重新选择本页。")

        def check_context():
            if (self.busy or self.closing or not self.current_page_ready()
                    or self.job is not job or self.paper_page is not page or self.snapshot is not snapshot
                    or self.page_list.currentRow() != job.index or self.journal is not journal
                    or self.connection_id != connection or self.profile != profile or self.frame != frame
                    or not self.pen_raised or self.device.position != position or self.confirmed_area != area
                    or self.page_orientation != angle or self.orientation_trial_needed()
                    or self.progress_error or (journal and record != journal.read_record())):
                raise ValueError("页面、设备或作业状态已变化，请重新核对。")
            if proposal_blocker and (problem := proposal_blocker()):
                raise ValueError(problem)

        placement_note = ""
        if (self.done or self.uncertain) and self.saved_placement:
            old = self.saved_placement
            setup_note = f"（{old['setup']}）" if old['setup'] not in ('默认摆放', '纸面原点') else ""
            placement_note = f"上次对位{setup_note}的纸面原点为 {old['anchor']} mm。"
            if {key: value for key, value in old.items() if key != "pressure_heights"} != self.placement_details():
                placement_note += "本次连接或对位已变化，请确认笔尖仍对准原稿的同一纸面原点。"
        if self.uncertain and manual_start is None:
            through = record.get("review_through", self.done + 1)

            def preview_details(start):
                check_context()
                return self.writing_details(job, start, placement_note + "请确认纸张、方向和对位正确。")

            dialog = CheckpointDialog(self, page, self.done, through, angle, preview_details)
            try:
                if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted or dialog.start is None:
                    return
                check_context()
                start = dialog.start
                if start == len(job.strokes):
                    try:
                        replace(journal, placement=self.saved_placement).save(start, False)
                    except OSError as error:
                        self.message(f"无法保存末笔核对结果，请重试。{error}", error=True)
                        return
                    self.prepare_session()
                    self.update_preview()
                    self.refresh_buttons()
                    self.message("本页笔迹已核对完成。请核对笔架的实际位置。", page_specific=True)
                    return
                mapping = dialog.mapping
                local_area = dialog.area if dialog.use_area.isChecked() else None
            finally:
                dialog.deleteLater()
            if mapping == self.pressure_for(job, start):
                self.run_job("write", start=start, local_area=local_area)
            else:
                self.message("压力映射已变化，请重新核对。", error=True)
            return

        start = self.done if manual_start is None else manual_start
        title = "原稿已对位，继续书写" if start else "开始书写"
        text = f"{placement_note}第 {job.index + 1} 页 · 已有 {start} 笔可跳过。请确认当前纸张、页面和对位正确。"
        if manual_start is not None:
            title = "开始断墨续写"
            text = (f"{placement_note}第 {job.index + 1} 页从第 {start + 1} 笔开始（含本笔），"
                    f"本次跳过前 {start} 笔。请确认当前纸张、页面和对位正确。")
        elif self.outdated_progress or (self.done == len(job.strokes) and not self.uncertain):
            title = "在新纸上重写本页"
            record_label = "有旧版中断记录" if self.outdated_progress else "已有完整书写记录"
            text = f"第 {job.index + 1} 页{record_label}。确认已经换上空白纸，要从第一笔重新书写？"
            start = 0
        text, mapping, local_area = self.writing_details(job, start, text)
        checkbox = None
        if local_area is not None:
            checkbox = QtWidgets.QCheckBox("我已核实上述区域，仅本次书写使用")
            if not self.confirm(title, text, checkbox):
                return
        elif (manual_start is None or placement_note or mapping is not None
              or (self.saved_placement and self.saved_placement.get("pressure_heights"))):
            if not self.confirm(title, text):
                return
        check_context()
        if mapping != self.pressure_for(job, start):
            self.message("压力映射已变化，请重新核对。", error=True)
            return
        verified = local_area if checkbox is not None and checkbox.isChecked() else None
        self.run_job("write", start=start, local_area=verified, manual=manual_start is not None)

    def writing_details(self, job, start, text):
        mapping = self.pressure_for(job, start)
        if mapping is not None:
            text += f"\n压力映射 · 轻笔 {mapping.light:g} mm，重笔 {mapping.heavy:g} mm。"
        previous_mapping = self.saved_placement.get("pressure_heights") if self.saved_placement else None
        if start and previous_mapping and (mapping is None or previous_mapping != [mapping.light, mapping.heavy]):
            text += "\n本次压力映射与上次不同，请核对笔高后再续写。"
        return_target = self.frame
        text += " 写完后将抬笔回停靠点。"
        position = self.device.position[:2]
        local_area = None
        if self.confirmed_area is None:
            local_area = job.clearance_box(position, PIN_INTERIOR_MM, return_target=return_target, start_index=start)
            text += (f"\n\n本页运动范围（含笔间移动及边缘余量），相对当前笔尖："
                     f"\n设备 X 方向 {local_area.left - position[0]:+.1f} 至 {local_area.right - position[0]:+.1f} mm"
                     f"\n设备 Y 方向 {local_area.top - position[1]:+.1f} 至 {local_area.bottom - position[1]:+.1f} mm。"
                     "\n核实整块区域均可到达并避开夹具后，可勾选下项，启用本次作业范围内的连续空走。")
        else:
            job.check(self.confirmed_area, position, start_index=start)
        return text, mapping, local_area

    def set_plugin_feed(self, xy, z):
        self.plugin_feed = (self.job, self.profile, self.connection_id, xy, z)
        self.message(f"下一次正式书写采用 XY {xy}、Z {z} mm/min。")
        self.update_estimate()

    def job_feed(self):
        if self.plugin_feed is not None:
            job, profile, connection, xy, z = self.plugin_feed
            if (job is self.job and profile == self.profile and connection == self.connection_id
                    and 60 <= xy <= self.xy_feed_limit and 60 <= z <= self.profile.job_z_feed):
                return xy, z
        return self.motion_feed, self.profile.job_z_feed

    def run_job(self, kind, *, start=0, local_area=None, manual=False):
        if self.busy or self.closing:
            return False
        job = self.job
        area = self.confirmed_area
        if kind == "write" and area is None:
            area = local_area
        if (job is None or self.device is None or
                not self.current_page_ready()):
            return False
        if kind == "write" and self.orientation_trial_needed():
            return False
        target = self.frame if kind == "write" else None
        if not self.fixture_still_matches(self.inherited_placement):
            return False
        if area is not None:
            try:
                if target is not None:
                    area.require(target, "停靠点")
                job.check(area, self.device.position[:2], dry_run=kind == "dry", start_index=start)
            except ValueError as error:
                self.message(str(error), error=True)
                return False
        feed, z = self.job_feed() if kind == "write" else (self.motion_feed, self.profile.job_z_feed)
        options = dict(failure_dock=self.frame, z_feed=z)
        if kind == "write":
            if self.progress_error or (self.outdated_progress and start != 0):
                return False
            if self.journal is None and self.raw_page:
                self.prepare_session()
            mapping = self.pressure_for(job, start)
            if mapping is not None:
                options["pressure"] = mapping
            if self.journal:
                rewriting = start == 0 and (self.outdated_progress or
                                            (self.done == len(job.strokes) and not self.uncertain))
                placement = self.placement_details()
                if mapping is not None and placement is not None:
                    placement["pressure_heights"] = [mapping.light, mapping.heavy]
                timed_journal = replace(self.journal, placement=placement, clock_start=monotonic(),
                                        elapsed_before=0. if rewriting or manual else self.journal.elapsed_before,
                                        partial_time=bool(start) if manual else False if rewriting else self.journal.partial_time,
                                        skipped_prefix=start if manual else 0 if rewriting else self.journal.skipped_prefix)
                if rewriting or manual:
                    # This checkpoint is needed even if the user stops during the first pen-up move.
                    try:
                        timed_journal.save(start, False)
                    except OSError as error:
                        self.message(f"未能保存起始笔画：{error}", error=True)
                        return False
            else:
                timed_journal = None
            options.update(height=self.profile.writing_height, start=start, journal=timed_journal)
            options["timing_submitted"] = monotonic()
            options["timing_device_id"] = self.profile.id
        if self.submit(kind, job, area, feed, options):
            if kind == "dry":
                self.orientation_trial_job = None
                self.elapsed_timer.start()
            self.preview_button.setChecked(False)
            self.toggle_preview()
            self.resume_hint.hide()
            if kind == "write":
                self.plugin_feed = None
                self.active_write_feed = feed, z
                self.page_return = (target, area, self.motion_feed) if target is not None else None
                self.journal = timed_journal
                self.outdated_progress = False
                self.elapsed_timer.start()
                self.page_history.begin(self)
                self.completed_pages.discard(job.index)
                self.update_page_states()
                self.run_start = self.done = start
                self.run_position = self.device.position
                self.run_clock = None
                self.run_eta_revision = self.eta_revision
                self.run_eta_elapsed = None
                self.update_estimate()
                self.original_order.setEnabled(False)
            self.progress.setRange(0, len(job.strokes))
            self.progress.setFormat("笔序 %v / %m · %p%" if kind == "write" and self.journal and self.journal.skipped_prefix
                                    else "%v / %m 笔 · %p%")
            self.progress.setValue(start)
            self.progress.show()
            self.refresh_motion_metrics()
            return True
        return False

    def confirm(self, title, text, checkbox=None):
        box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Icon.Question, title, text,
                                    QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
                                    self)
        box.setDefaultButton(QtWidgets.QMessageBox.StandardButton.No)
        if checkbox is not None:
            box.setCheckBox(checkbox)
        answer = box.exec()
        if checkbox is not None:
            checkbox.setParent(None)
        box.deleteLater()
        return answer == QtWidgets.QMessageBox.StandardButton.Yes

    def on_handshake_notice(self, text):
        if not self.closing and self.busy == "connect":
            self.message(text)

    def on_phase(self, phase):
        if not self.closing and self.is_moving:
            self.motion_phase = phase
            if self.busy == "write":
                self.update_page_states()
                if self.run_clock is not None:
                    self.run_clock.phase(phase, monotonic())
            motion = motion_view(self)
            if motion and (motion.pending or motion.stage == "return" or getattr(self.worker, "page_failure", None)):
                self.message(motion.title + "…")
            else:
                self.message({"running": "设备正在执行…", "pausing": "正在等待设备暂停…",
                              "paused": "设备已暂停。"}[phase])
            if self.worker.control is not None:
                self.refresh_buttons()

    def on_writing_motion_started(self, started):
        if not self.closing and self.busy == "write":
            self.run_clock = ActiveWritingTime(started)

    def on_progress(self, done, total):
        if self.closing or self.busy not in {"write", "dry"}:
            return
        if not self.job or total != len(self.job.strokes) or not 0 <= done <= total:
            return
        if done < (self.done if self.busy == "write" else self.progress.value()):
            return
        self.progress.setValue(done)
        if self.busy == "write":
            self.done, self.uncertain = done, False
            if self.run_clock is not None:
                self.run_eta_elapsed = self.run_clock.elapsed(monotonic())
            self.display_remaining()
        else:
            self.refresh_motion_metrics()
        if done == total:
            self.message("指令已发送，正在等待设备抬笔和 Idle…")

    def on_eta_history_changed(self):
        self.eta_revision += 1
        if not self.closing and not self.busy:
            self.update_estimate()

    def toggle_pause(self):
        motion = motion_view(self)
        if not motion or not motion.primary_enabled:
            return
        control = self.worker.control
        if motion.paused:
            control.resume_idle()
        else:
            control.request_idle_pause(self.profile.pen_drive.up)
        self.refresh_buttons()

    def interrupt_after_stroke(self):
        motion = motion_view(self)
        if motion and motion.stage == "write" and motion.primary_enabled:
            self.worker.control.finish_stroke.set()
            self.worker.control.resume_idle()
            self.worker.control.pause_requested.clear()
            self.message("正在写完当前笔，抬笔后将保留本页进度。")
            self.refresh_buttons()

    def stop(self):
        self.communication.record("用户操作", "停止")
        if self.busy is not None:
            control = self.worker.control
            control.park_on_stop = (self.busy in {"write", "dry"} and not control.returning_after_stop
                                    and not getattr(self.worker, "page_failure", None))
            control.stop_requested.set()
            self.refresh_buttons()
            self.message("正在停止设备…")

    def show_position(self):
        if self.device is None:
            self.position_label.setText("串口已保留 · 待核对设备状态" if getattr(self.worker, "retained_port", None)
                                        else "设备尚未连接")
            self.preview.point = None
        elif self.needs_control_probe:
            self.position_label.setText("设备已连接 · 待识别坐标单位" + (" · 笔高未确认" if self.pen_height_uncertain else ""))
            self.preview.point = None
        else:
            x, y, z = self.device.position
            prefix = "待恢复停靠点"
            if self.datum_located:
                bx, by = self.profile.datum.to_body((x, y), self.frame)
                prefix = f"距停靠点 X {bx:.3f} · Y {by:.3f} mm"
            pen = "已抬笔" if self.pen_raised else "已落笔"
            self.position_label.setText(prefix + (" · 笔高未确认" if self.pen_height_uncertain else f" · {pen}"))
            self.preview.point = (x, y) if self.datum_located else None
        self.preview.update()

    def stop_write_clock(self):
        self.elapsed_timer.stop()
        self.run_clock = self.run_eta_elapsed = None
        self.active_write_feed = None
        if self.journal is not None and self.journal.clock_start is not None:
            self.journal = replace(self.journal, elapsed_before=self.journal.elapsed(), clock_start=None)

    def succeeded(self, kind, status):
        if self.closing or self.busy != kind:
            return
        if kind in {"write", "dry"} and getattr(self.worker, "page_failure", None):
            self.device = status
            self.failed(kind, self.worker.page_failure, False, user_stop=self.worker.control.returning_after_stop)
            return
        if kind == "write":
            self.stop_write_clock()
        self.busy = None
        self.device = status
        if kind == "dry":
            self.orientation_trial_job = self.job
            self.elapsed_timer.stop()
        if kind in {"connect", "disconnect", "pen", "setup-z", "pressure-z", "pressure-line"}:
            self.pen_height_uncertain = False
        message = {"disconnect": "已断开。", "dry": "抬笔试走完成，可以开始书写。",
                   "write": "书写完成。设备已抬笔并处于 Idle。",
                   "jog": "点动完成。",
                   "device-jog": "点动完成。",
                   "probe-units": "已核对 1 mm 试动读数。",
                   "return": "笔尖已抬起并到达目标位置。",
                   "page-return": "本页已写完，笔尖已抬起并回停靠点，可以取纸。",
                   "pen": "设备回报已到达抬笔高度。" if self.pen_raised else "设备回报已到达落笔高度。",
                   "axis-trial": "X/Y 试画完成。设备已抬笔。",
                   "pressure-line": "试写完成。设备已抬笔。",
                   "debug-console": "已退出高级调试。"}.get(kind, "已记录位置。")
        if kind == "debug-console" and self.worker.control.manual_reference_lost:
            self.dock_trial = None
            self.invalidate_datum()
            message += " 自定义指令可能更改位置或坐标，请恢复停靠点。"
        if kind == "startup-rest":
            self.startup_pending = False
            message = "开机动作已结束。请核对笔尖的实际位置。"
            if self.confirm_dock_on_rest:
                self.confirm_dock_on_rest = False
                try:
                    self.restore_physical_dock(status)
                    message = "已按实际笔尖位置恢复停靠点。"
                except (OSError, ValueError) as error:
                    message = str(error)
        if kind in {"connect", "disconnect"}:
            connected = kind == "connect"
            self.startup_pending = connected and getattr(self.worker, "startup_guarded", False)
            if not connected:
                self.release_session_lock()
            self.connection_id = uuid4().hex if connected else None
            self.dock_trial = self.frame = self.temporary = self.position_callback = None
            self.apply_profile()
            if connected:
                if self.startup_pending:
                    message = "请等待开机自检和移动全部结束，然后恢复停靠点。"
                elif self.has_dock:
                    message = "已连接。请确认笔尖在原停靠点，或使用已实测的纸面原点恢复。"
                else:
                    message = "已连接。请完成写字机初始化。"
                if self.pending_stepper_restore is not None:
                    message += " 上次校准的电机设置待恢复，请打开设备管理核对。"
        elif kind == "idle-delay":
            request, self.stepper_request = self.stepper_request, None
            value, restore = request if request else (self.stepper_idle_delay, False)
            message = f"已核对设备电机设置（$1={value}）。"
            if restore or value is not None and value < 255:
                try:
                    self.save_stepper_record({"release": value})
                except (OSError, ValueError) as error:
                    message += f" 恢复记录未能更新：{error}"
        elif kind in {"position-read", "position-datum", "position-height"}:
            pending, self.position_callback = self.position_callback, None
            if pending is not None:
                callback, context = pending
                if context == (self.connection_id, self.profile, self.frame, self.offset):
                    try:
                        callback(status)
                    except (OSError, ValueError) as error:
                        self.message(str(error), error=True)
                        self.refresh_buttons()
                        return
                else:
                    self.message("设备坐标已变化，请重新读取。", error=True)
                    self.refresh_buttons()
                    return
            if kind == "position-datum" and self.datum_located:
                message = self.dock_reset_feedback or "停靠点已定位。"
                self.dock_reset_feedback = ""
        elif kind == "write":
            control = self.worker.control
            if control.interrupted_cleanly:
                message = "本笔已写完并抬笔，已保留本页进度。"
            else:
                self.completed_pages.add(self.raw_page.index)
                self.done, self.uncertain = len(self.raw_page.strokes), False
                if self.journal and self.journal.skipped_prefix:
                    message = self.confirmed_stroke_text(self.done) + "。设备已抬笔。"
                self.update_page_states()
            self.interrupted_return = control.interrupted_cleanly
            move, self.page_return = self.page_return, None
            self.temporary = None
            # Queue the return before refreshing page markers and rebuilding its placement.
            returning = move is not None and self.submit("page-return", *move)
            if returning:
                self.update_page_states()
            self.reload_sheet()
            if returning:
                self.show_position()
                self.message("正在抬笔回停靠点…")
                return
            if move is not None:
                message += " 回停靠点的操作未能开始。"
        if kind in {"pen", "setup-z", "pressure-z", "setup-line", "pressure-line"} and getattr(
                self.worker.control, "manual_reference_lost", False):
            self.dock_trial = None
            self.invalidate_datum()
            message += " XY 参考位置已变化，自动移动前请恢复位置。"
        if kind == "axis-trial" and self.dock_trial:
            self.dock_trial.trial_axes = self.trial_axes_sent
        if kind in {"return", "page-return"}:
            if kind == "page-return" and self.interrupted_return:
                message = "已保留续写进度，笔尖已回停靠点。"
            try:
                if dist(idle_xy(status, self.profile.pen_drive.up), self.frame) > XY_TOLERANCE_MM:
                    raise ValueError("尚未确认到达停靠点。")
            except (TypeError, ValueError):
                self.invalidate_datum()
                message = "未确认停靠。请恢复停靠点。"
            else:
                if kind == "page-return" and not self.interrupted_return:
                    self.page_history.returned(self)
        self.show_position()
        self.update_estimate()
        self.update_page_states()
        self.refresh_document()
        self.message(message, page_specific=kind in {"write", "dry", "page-return"})
        self.refresh_buttons()
        if kind in {"connect", "disconnect"}:
            self.connection_changed.emit(kind == "connect")

    def failed(self, kind, detail, disconnected, *, user_stop=False):
        if self.closing or self.busy != kind:
            return
        if kind == "write":
            self.stop_write_clock()
        if kind == "dry":
            self.elapsed_timer.stop()
        if kind == "idle-delay":
            self.stepper_request = None
            if self.pending_stepper_restore is not None:
                detail += " 临时电机保持仍待核对，请在设备管理恢复原设置。"
        self.busy = None
        self.confirm_dock_on_rest = False
        self.position_callback = None
        self.temporary = None
        self.progress.hide()
        self.page_return = None
        if kind == "page-return":
            detail = f"回停靠点未完成。{detail}"
        if kind == "write" and self.job:
            if self.journal:
                try:
                    self.done, self.uncertain = self.journal.read()
                except (ValueError, OSError) as error:
                    self.progress_error = str(error)
            done = self.done
            if self.journal and self.journal.skipped_prefix:
                detail += f" 第 {self.job.index + 1} 页{self.confirmed_stroke_text(done)}。"
            else:
                detail += f" 第 {self.job.index + 1} 页已确认完成 {done}/{len(self.job.strokes)} 笔。"
            if self.uncertain and done < len(self.job.strokes):
                detail += f"请从第 {done + 1} 笔起核对纸面笔迹。"
        if kind in {"pen", "setup-z", "pressure-z", "setup-line", "pressure-line"} and not disconnected:
            observed = getattr(self.worker, "pen_observed", None)
            if observed is not None:
                self.device = observed
                self.pen_height_uncertain = True
            if getattr(self.worker.control, "manual_reference_lost", False):
                self.dock_trial = None
                self.invalidate_datum()
        if disconnected:
            if not getattr(self.worker, "retained_port", None):
                self.release_session_lock()
            self.dock_trial = None
            self.startup_pending = False
            self.device = None
            self.connection_id = None
            self.frame = None
            self.apply_profile()
        self.reload_sheet()
        self.show_position()
        self.update_preview()
        self.update_page_states()
        self.refresh_document()
        self.message(detail, error=not user_stop, page_specific=user_stop)
        self.refresh_buttons()

    def close_blocker(self):
        if self.is_moving:
            return "请先完成或停止当前写字机作业。"
        if self.busy is not None:
            return "请等待写字机完成设备操作。"
        return ""

    def shutdown(self):
        self.closing = True
        self.elapsed_timer.stop()
        self.shutting_down.emit()
        for work in (self.estimate_work, self.session_work, self.placement_work):
            work.cancel()
        self.page_executor.shutdown(wait=False, cancel_futures=True)
        self.estimate_executor.shutdown(wait=False, cancel_futures=True)
        self.worker.shutdown()
        if self.worker.isRunning():
            self.worker.wait()
        self.release_session_lock()
