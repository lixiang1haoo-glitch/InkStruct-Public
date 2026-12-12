"""Exclusive plotter serial access, isolated from the GUI thread."""

from dataclasses import replace
from datetime import datetime, timezone
from math import dist, isfinite
from queue import Empty, Queue
import sys
from time import monotonic, sleep

from PySide6 import QtCore, QtSerialPort

from .communication import CommunicationLog
from .motion_timing import openink_transport_timing
from .timing_trial import JobTiming, save_return
from .grbl import CARTESIAN_REPORT, COREXY_MOTOR_REPORT, cartesian_feedback, check_corexy_offset
from .grbl import Z_TOLERANCE_MM, ControlEvidence, PenDrive, PenHeightUnconfirmed, DEFAULT_WRITE_FEED, STATIONARY_TOLERANCE_MM, ExternalHold, GrblLink, MachineError, MotionControl, PageInterrupted, PageStopped, Stopped


def serial_ports():
    return QtSerialPort.QSerialPortInfo.availablePorts()


def port_category(info):
    """Classify passive enumeration data; opening the selected port is a separate action."""
    ids = (getattr(info, "vendorIdentifier", lambda: 0)(),
           getattr(info, "productIdentifier", lambda: 0)())
    if ids == (0x28E9, 0x018A):
        return "已识别的写字机"
    description = info.description().strip().casefold()
    if not any(ids) and ("bluetooth" in description or "蓝牙" in description):
        return "蓝牙串口"
    if not any(ids) and description in {"通信端口", "通讯端口", "communications port"}:
        return "其他串口"
    return "待识别设备"


class N1Serial:
    trace_raw = True
    trace = None

    def __init__(self, name):
        info = next((port for port in serial_ports() if port.portName() == name), None)
        if info is None:
            raise OSError(f"找不到所选串口 {name}。请刷新串口列表。")
        self.usb_serial = info.serialNumber()
        description = getattr(info, "description", lambda: "")()
        vendor = getattr(info, "vendorIdentifier", lambda: 0)()
        product = getattr(info, "productIdentifier", lambda: 0)()
        self.supports_kenjoy_lines = (vendor, product) == (0x1A86, 0x7523)
        self.description = f"{description} · VID/PID {vendor:04X}/{product:04X}"
        self.port = QtSerialPort.QSerialPort(info)
        self.buffer = bytearray()
        port = self.port
        configured = (
            port.setBaudRate(115200), port.setDataBits(port.DataBits.Data8),
            port.setParity(port.Parity.NoParity), port.setStopBits(port.StopBits.OneStop),
            port.setFlowControl(port.FlowControl.NoFlowControl),
        )
        if not all(configured):
            raise OSError(f"无法配置串口 {name}。{port.errorString()}")
        if not port.open(QtCore.QIODevice.OpenModeFlag.ReadWrite):
            if port.error() == port.SerialPortError.PermissionError:
                raise OSError(f"串口 {name} 被占用或无访问权限。{port.errorString()}")
            raise OSError(f"无法打开串口 {name}。{port.errorString()}")

    def set_kenjoy_lines(self):
        if not self.port.setDataTerminalReady(True) or not self.port.setRequestToSend(True):
            raise OSError(f"无法设置设备的 DTR／RTS 控制线。{self.port.errorString()}")
        if self.trace:
            self.trace.record("串口控制线", "已启用 DTR 和 RTS")

    def write(self, data):
        if self.port.write(data) != len(data):
            raise OSError(f"无法向写字机发送指令。串口详情：{self.port.errorString()}")
        while self.port.bytesToWrite():
            if not self.port.waitForBytesWritten(200):
                raise OSError("串口发送超时或设备已断开。")

    def readline(self, timeout):
        deadline = monotonic() + timeout
        while b"\n" not in self.buffer:
            if not self.port.bytesAvailable():
                remaining = deadline - monotonic()
                if remaining <= 0:
                    return None
                if not self.port.waitForReadyRead(max(1, int(remaining * 1000))):
                    if self.port.error() not in (self.port.SerialPortError.NoError,
                                                self.port.SerialPortError.TimeoutError):
                        raise OSError(f"无法读取写字机回包。串口详情：{self.port.errorString()}")
                    return None
            raw = bytes(self.port.readAll())
            if self.trace:
                self.trace.record("RX", raw)
            self.buffer.extend(raw)
            if len(self.buffer) > 65536:
                raise OSError("设备响应超过串口缓冲上限。")
        line, _, rest = self.buffer.partition(b"\n")
        self.buffer = rest
        return line.decode("ascii", errors="replace").strip()

    def close(self):
        self.port.close()

    @property
    def unavailable(self):
        errors = QtSerialPort.QSerialPort.SerialPortError
        return not self.port.isOpen() or self.port.error() in (errors.ResourceError, errors.DeviceNotFoundError)


class N1Worker(QtCore.QThread):
    startup_changed = QtCore.Signal(object, str)
    idle_fault = QtCore.Signal(str)
    succeeded = QtCore.Signal(str, object)
    failed = QtCore.Signal(str, str, bool)
    pen_state = QtCore.Signal(object, object)
    phase = QtCore.Signal(str)
    handshake_notice = QtCore.Signal(str)
    progress = QtCore.Signal(int, int)
    _page_progress = QtCore.Signal(object, int, int)
    writing_motion_started = QtCore.Signal(float)
    eta_history_changed = QtCore.Signal()

    def __init__(self, parent=None, *, serial_factory=N1Serial):
        super().__init__(parent)
        self.serial_factory = serial_factory
        self._page_progress.connect(self._forward_progress)
        self.trace = CommunicationLog()
        self.drive = PenDrive()
        self.needs_probe = False
        self.measured_control = None
        self.pending_report_probe = None
        self.pen_observed = None
        self.requests = Queue()
        self.diagnostic_requests = Queue()
        self.z_feed = None
        self.jog_fault_path = None
        self.startup_guarded = False
        self.startup_anchor = None
        self.observe_first_idle = False
        self.stopped_at = self.closed_idle = None
        self.control = None
        self.page_failure = None
        self.closing = False
        self.retained_port = None
        self.queue_needs_clear = False
        self.max_xy_feed = None
        self.timing_limits = None
        self.timing_transport = None
        self.reported_idle_delay = None

    @QtCore.Slot(object, int, int)
    def _forward_progress(self, owner, done, total):
        # Resolve ownership on the GUI thread, even when two runs use the same page.
        if owner is self.control:
            self.progress.emit(done, total)

    def submit(self, kind, *arguments):
        if self.closing:
            return False
        self.page_failure = None
        self.control = MotionControl(drive=self.drive, z_feed=self.z_feed)
        self.requests.put((kind, arguments, self.control))
        return True

    def diagnostic_session(self, link, control):
        """Exchange raw data on the existing serial handle until the console closes."""
        readonly = {b"?", b"$$", b"$I", b"$G", b"$#", b"$N", b"$"}
        reread_settings = False
        while not control.stop_requested.is_set():
            try:
                data = self.diagnostic_requests.get_nowait()
            except Empty:
                data = b""
            if data is None:
                break
            if data:
                lines = [line.strip().upper() for line in data.splitlines() if line.strip()]
                if any(line not in readonly for line in lines):
                    control.manual_reference_lost = True
                    link.referenced_idle_xy = None
                # A settings write can change units, scaling, or pin mapping.
                # Refresh negotiation before the regular controls can use the link again.
                reread_settings |= b"\x18" in data or any(line.startswith(b"$") and b"=" in line for line in lines)
                link.send_bytes(data)
            line = link.serial.readline(.04)
            if line and not getattr(link.serial, "trace_raw", False):
                self.trace.record("RX", line)
        if control.stop_requested.is_set() or self.retained_port:
            return None
        if reread_settings:
            raise MachineError("调试期间已发送固件设置或复位命令，请重新读取设备设置。")
        if link.machine_coordinates and control.manual_reference_lost:
            raise MachineError("调试期间已发送自定义指令，请重新读取机器坐标。")
        link.responses.clear()
        if control.manual_reference_lost:
            link.native_offset = None
        state = link.startup_idle(link.status(control), control) if control.manual_reference_lost else link.require_idle(control)
        if state.offset is None and control.manual_reference_lost:
            deadline = monotonic() + 3.
            while state.offset is None and monotonic() < deadline:
                state = link.status(control)
            if state.offset is None:
                raise MachineError("调试结束后设备未确认工作坐标偏置。")
        if state.position is None:
            raise MachineError("调试结束后设备未报告有效坐标。")
        state = link.verify_rest(control, state)
        link.responses.clear()
        return state

    def probe_coordinates(self, link, control, area, physically_raised=False, direction=None):
        self.measured_control = None
        if direction is None:
            if self.pending_report_probe is not None:
                raise ValueError("请继续初始化向导中的另一轴试动。")
            result = link.probe_units(control, area, physically_raised)
        else:
            pending = self.pending_report_probe
            interpretations = (COREXY_MOTOR_REPORT,) if pending else (CARTESIAN_REPORT, COREXY_MOTOR_REPORT)
            raw, mode, scale = link.probe_report(control, area, physically_raised, direction,
                                                 interpretations, pending[1:] if pending else None)
            if mode == COREXY_MOTOR_REPORT:
                if raw.coordinate_space != "work" or link.drive.last_axis:
                    raise MachineError("无法确认该设备的工作坐标或笔高回报，请重新核对设备。")
                check_corexy_offset(raw.offset, required=True)
                axis = 0 if direction[0] else 1
                if pending is None or pending[0] == axis:
                    self.pending_report_probe = axis, scale, raw.reference
                    return replace(raw, position=cartesian_feedback(raw.position, mode),
                                   machine_position=cartesian_feedback(raw.machine_position, mode)).in_millimetres(scale)
            result = link.apply_report_probe(raw, mode, scale)
        self.pending_report_probe = None
        self.measured_control = ControlEvidence(link.firmware_report, link.declared_scale, link.mm_per_report_unit,
                                                self.drive, result.coordinate_space, link.xy_report)
        self.mm_per_report_unit = link.mm_per_report_unit
        return result

    def accept_control(self, evidence):
        self.requests.put(("accept-control", (evidence,), None))
        self.needs_probe = False

    def restore_idle_reference(self, xy):
        # Ordered ahead of any subsequent motion submitted by the GUI.
        self.requests.put(("restore-idle-reference", (xy,), None))

    def shutdown(self):
        if not self.closing:
            self.closing = True
            if self.control is not None:
                self.control.stop_requested.set()
            self.requests.put(None)

    def check_startup_anchor(self, link, control=None):
        expected = self.startup_anchor
        state = link.status(control)
        if state.state not in {"Idle", "Run", "Jog", "Home"} or not state.position:
            raise MachineError(f"设备状态无法确认：{state.state}。")
        if state.offset != expected.offset and expected.offset is not None:
            raise MachineError("设备工作坐标偏置已变化。")
        if state.state != "Idle" or dist(state.position, expected.position) > STATIONARY_TOLERANCE_MM:
            self.startup_anchor = link.referenced_idle_xy = None
            self.observe_first_idle = False
            self.startup_guarded = True
            detail = "设备在没有下发运动指令时报告了移动。"
            self.trace.record("开机位置复核", detail)
            self.startup_changed.emit(state, detail)
            raise ValueError(detail)

    def run(self):
        link = None
        return_trial = None
        try:
            while True:
                watching = link and not self.retained_port and self.startup_anchor is not None
                try:
                    request = self.requests.get(timeout=.4 if watching else None)
                except Empty:
                    try:
                        self.check_startup_anchor(link)
                    except ValueError:
                        pass  # The operator must confirm where the carriage actually stopped.
                    except (MachineError, OSError) as error:
                        self.startup_anchor = None
                        self.retained_port = port_name
                        self.trace.record("静止复核失败", str(error))
                        self.idle_fault.emit(str(error))
                    continue
                if request is None:
                    break
                kind, args, control = request
                if kind == "setup-drive":
                    if link:
                        self.drive = link.drive = args[0]
                    continue
                if kind == "accept-control":
                    if link and args[0] == self.measured_control:
                        self.drive = link.drive = args[0].drive
                    continue
                if kind == "cancel-coordinate-probe":
                    self.measured_control = self.pending_report_probe = None
                    if link and link.xy_report == COREXY_MOTOR_REPORT:
                        link.reset_coordinate_report()
                        self.startup_anchor = None
                    continue
                if kind == "restore-idle-reference":
                    if link is not None and not self.retained_port:
                        link.referenced_idle_xy = args[0]
                    continue
                control.drive = self.drive
                timing_trial = None
                return_clock = None
                return_outcome = "failed"
                if kind != "page-return":
                    return_trial = None
                self.stopped_at = None
                self.pen_observed = None
                slot = ""
                detail = ""
                if kind == "connect":
                    slot = "连接"
                    drive = args[2] if len(args) > 2 else PenDrive()
                    detail = (f"{args[0]} · 115200 8N1 无流控 · Z落笔{'正向' if drive.positive else '负向'}"
                              f" · 四轴回报取第{4 if drive.last_axis else 3}轴为Z")
                elif kind == "pen":
                    down = args[0]
                    slot = "落笔" if down else "抬笔"
                    height = args[2] if len(args) > 2 else self.drive.default
                    detail = f"{slot} · 目标 Z={height if down else self.drive.up:g} mm"
                self.trace.begin(kind, slot, detail)
                if link is not None:
                    link.preview_observer = control.observe_for_preview
                try:
                    if self.observe_first_idle and kind not in {"connect", "disconnect", "startup-rest", "debug-console"} and not kind.startswith("position"):
                        self.observe_first_idle = False
                        self.startup_anchor = None
                    if (link and self.startup_guarded and not self.retained_port
                            and kind not in {"connect", "disconnect", "startup-rest", "debug-console"}):
                        if self.startup_anchor is None:
                            raise ValueError("请先确认开机自检和移动已结束。")
                        self.check_startup_anchor(link, control)
                    if kind == "connect":
                        if link is not None and self.retained_port != args[0]:
                            raise ValueError("请先断开当前串口。")
                        recovering = link is not None
                        port_name = args[0]
                        if recovering and self.queue_needs_clear and getattr(link, "openink_queue_unresolved", False):
                            from .openink import clear_retained_queue
                            clear_retained_queue(link, control)
                            self.queue_needs_clear = False
                        serial = link.serial if recovering else self.serial_factory(port_name)
                        if isinstance(serial, N1Serial):
                            serial.trace = self.trace
                            self.trace.record("串口", serial.description)
                        self.drive = drive
                        control.drive = drive
                        expected_serial = args[1] if len(args) > 1 else ""
                        link = GrblLink(serial, drive=drive, trace=self.trace, phase=self.phase.emit,
                                        progress=self.progress.emit,
                                        pen_state=lambda state: self.pen_state.emit(control, state))
                        if len(args) > 1 and getattr(serial, "usb_serial", expected_serial) != expected_serial:
                            raise MachineError("USB 设备与档案不符，请断开串口后重新选择写字机。")
                        self.trace.record("连接", "复用已打开的串口" if recovering else "已打开所选串口")
                        managed = len(args) > 3
                        evidence = args[3] if managed else None
                        self.startup_anchor = None
                        self.startup_guarded = bool(len(args) > 4 and args[4])
                        fresh = link.connect(evidence, commissioning=managed, control=control,
                                             confirm_stable=True, notice=self.handshake_notice.emit,
                                             new_port=not recovering,
                                             allow_kenjoy_reset=bool(len(args) > 5 and args[5]))
                        if sys.platform == "win32" and not link.machine_coordinates:
                            from . import openink
                            link.motion_engine = openink
                        self.measured_control = self.pending_report_probe = None
                        self.needs_probe = not link.control_verified
                        self.mm_per_report_unit = link.mm_per_report_unit
                        self.max_xy_feed = link.max_xy_feed
                        if managed:
                            self.startup_guarded |= link.startup_motion_seen
                        self.stable_on_connect = link.stable_on_connect
                        self.trace.record("握手", f"固件={link.firmware_report or '未报告'} · "
                                          f"静止读数一致={self.stable_on_connect} · 坐标={fresh.coordinate_space} · 偏置={fresh.offset}")
                        result = fresh
                        self.observe_first_idle = managed and not self.startup_guarded
                        self.startup_anchor = fresh if self.observe_first_idle else None
                        self.reset_on_connect = recovering or link.saw_reset
                        self.retained_port = None
                    elif link is None:
                        raise MachineError("设备尚未连接。")
                    elif kind == "disconnect":
                        if not self.retained_port and not self.startup_guarded:
                            self.stopped_at = link.verify_rest(control, link.require_idle(control))
                        link.serial.close()
                        self.observe_first_idle = False
                        self.startup_anchor = None
                        self.startup_guarded = False
                        link = result = None
                        self.max_xy_feed = None
                        self.retained_port = None
                    elif kind == "debug-console":
                        result = self.diagnostic_session(link, control)
                        if control.manual_reference_lost:
                            self.startup_anchor = None
                            self.observe_first_idle = self.startup_guarded = False
                    elif self.retained_port:
                        raise ValueError("请先重新读取设备状态。")
                    elif kind == "startup-rest":
                        self.observe_first_idle = False
                        self.startup_guarded = True
                        self.startup_anchor = link.referenced_idle_xy = None
                        first = link.status(control)
                        sleep(.2)
                        second = link.status(control)
                        if (first.state != "Idle" or second.state != "Idle" or not first.position or not second.position
                                or dist(first.position, second.position) > STATIONARY_TOLERANCE_MM
                                or first.reference != second.reference):
                            raise ValueError("设备尚未停稳。请等待开机自检和移动全部结束，再确认。")
                        self.startup_anchor = result = second
                    elif kind == "probe-units":
                        result = self.probe_coordinates(link, control, *args)
                    elif kind == "idle-delay":
                        result = link.configure_idle_delay(*args, control)
                    elif (managed and self.needs_probe and kind not in {"pen", "position-read"}):
                        raise ValueError("请在初始化向导中识别坐标单位。")
                    elif kind == "position-datum":
                        result = link.confirm_datum_position(control, retry_unstable=bool(args and args[0]))
                    elif kind.startswith("position"):
                        result = link.require_idle(control)
                        if not result.has_position_reference and kind == "position-read":
                            raise ValueError("设备尚未确认坐标基准，请稍后再记录原点。")
                    elif kind in {"jog", "device-jog"}:
                        offset, area = args[:2]
                        option = args[2] if len(args) >= 3 else DEFAULT_WRITE_FEED
                        # Older callers used the third argument to require a confirmed rectangle.
                        feed = DEFAULT_WRITE_FEED if type(option) is bool else option
                        result = link.jog(offset, area, control, require_bounds=option is True, feed=feed)
                    elif kind in {"return", "page-return"}:
                        target, area = args[:2]
                        feed = args[2] if len(args) == 3 else DEFAULT_WRITE_FEED
                        if kind == "page-return" and return_trial is not None:
                            return_clock = monotonic()
                        result = link.move_to(target, area, control, feed=feed)
                    elif kind == "pen":
                        if link.machine_coordinates and (self.needs_probe or self.drive.down is None):
                            raise ValueError("请先在初始化向导中记录抬笔和落笔高度。")
                        down, area = args[:2]
                        height = args[2] if len(args) >= 3 else self.drive.default
                        speed = args[3] if len(args) > 3 else self.drive.writing_z_feed
                        if link.motion_engine is not None:
                            from .openink import manual_pen
                            result = manual_pen(link, control, height if down else self.drive.up, speed)
                        else:
                            result = link.set_pen(down, area, control, height=height, feed=speed)
                    elif kind == "setup-xy":
                        result = link.setup_xy(*args, control)
                    elif kind in {"setup-z", "pressure-z"}:
                        from .openink import manual_pen
                        start = link.require_idle(control, check_reference=False)
                        if kind == "setup-z":
                            value, relative, feed = args
                            target = round(start.position[2] + value, 3) if relative else value
                        else:
                            operation, delta, normal, feed, area = args
                            if operation == "lift":
                                target = self.drive.up
                            elif operation == "normal" and self.drive.accepts_down(normal):
                                target = normal
                            elif operation == "step" and 0 < abs(delta) <= .1:
                                target = round(start.position[2] + delta, 3)
                                target = (max if self.drive.positive else min)(target, self.drive.up)
                            else:
                                raise ValueError("试调笔高的操作或步长无效。")
                            if area is not None and target != self.drive.up:
                                area.require(start.position[:2], "试调笔高位置")
                        if not isfinite(target):
                            raise ValueError("请输入有效的 Z 坐标。")
                        result = (manual_pen(link, control, target, feed, initial=start)
                                  if link.motion_engine is not None else
                                  link.set_pen(True, None, control, height=target, feed=feed))
                    elif kind in {"setup-line", "pressure-line"}:
                        from .openink import manual_pen, write_page
                        from .physical import MachinePage, MachineStroke
                        axes, area, feed, height, z_feed = args
                        state = link.require_idle(control, for_motion=True)
                        if kind == "pressure-line" and (not self.drive.accepts_down(height)
                                or abs(state.position[2] - height) > Z_TOLERANCE_MM):
                            raise ValueError("当前笔高已变化。请重新点动笔高后再试写。")
                        start = state.position[:2]
                        registration = axes.register((0, 0), start)
                        delta = axes.map(3., 0.)
                        end = tuple(a + b for a, b in zip(start, delta, strict=True))
                        page = MachinePage(0, (MachineStroke("试线", (start, end), .2),), registration)
                        page.check(area, start)
                        if abs(state.position[2] - self.drive.up) > Z_TOLERANCE_MM:
                            if link.motion_engine is not None:
                                manual_pen(link, control, self.drive.up, z_feed)
                            else:
                                link.set_pen(False, area, control, feed=z_feed)
                        writer = write_page if link.motion_engine is not None else type(link).run_page
                        result = writer(link, page, area, control, feed=feed, height=height, z_feed=z_feed)
                    elif kind == "touch":
                        result = link.touch(*args, control)
                    elif kind == "axis-trial":
                        axes, area, feed, confirmed_area, height, z_feed = args
                        pen_move = None
                        if link.motion_engine is not None:
                            from .openink import manual_pen
                            pen_move = manual_pen
                        result = link.trial_axes(axes, area, feed, control, confirmed_area=confirmed_area,
                                                 pen_move=pen_move, height=height, z_feed=z_feed)
                    elif kind in {"dry", "write"}:
                        page, area, feed, *settings = args
                        link.progress = lambda done, total, owner=control: self._page_progress.emit(owner, done, total)
                        options = dict(settings[0]) if settings else {}
                        dock = options.pop("failure_dock", None)
                        submitted = options.pop("timing_submitted", None)
                        device_id = options.pop("timing_device_id", None)
                        pressure = options.get("pressure")
                        if kind == "write" and pressure is None and link.motion_engine is not None and self.jog_fault_path is not None:
                            timing_trial = JobTiming(self.jog_fault_path.parent / "plotter-timing",
                                                    page, options.get("start", 0), options.get("journal"),
                                                    monotonic() if submitted is None else submitted,
                                                    device_id=device_id, motion_started=self.writing_motion_started.emit)
                            options["timing"] = timing_trial
                            timing_link, original_phase = link, link.phase

                            def timed_phase(phase):
                                timing_trial.phase(phase)
                                original_phase(phase)

                            link.phase = timed_phase
                        self.trace.record("作业", f"页={page.index + 1} · 笔数={len(page.strokes)} · 速度={feed} · "
                                          f"书写Z速度={options.get('z_feed', link.drive.writing_z_feed)} · 工作范围={area} · 从已完成 {options.get('start', 0)} 笔开始")
                        try:
                            if link.motion_engine is not None and pressure is None:
                                from .openink import write_page
                                result = write_page(link, page, area, control, dry_run=kind == "dry", feed=feed, **options)
                            else:
                                result = link.run_page(page, area, control, dry_run=kind == "dry", feed=feed, **options)
                            if timing_trial is not None:
                                timing_trial.end("interrupted" if control.interrupted_cleanly else "completed")
                                return_trial = timing_trial.directory, timing_trial.id
                        except PageStopped as stop:
                            if timing_trial is not None:
                                timing_trial.end("stopped")
                            # The page cancellation stays latched. The return is a new,
                            # independently stoppable motion on the same serial session.
                            control = MotionControl(drive=self.drive, z_feed=control.z_feed, returning_after_stop=True)
                            self.control = control
                            if self.closing:
                                raise Stopped("设备正在关闭。")
                            link.preview_observer = control.observe_for_preview
                            self.page_failure = str(stop)
                            self.phase.emit("running")
                            recovery_start = monotonic()
                            try:
                                anchor = link.verify_rest(control, stop.anchor)
                                if not anchor.has_position_reference:
                                    raise MachineError("停止后设备未报告可核对的坐标。")
                                result, parked = link.park_interrupted_page(anchor, control, area, dock, feed)
                            finally:
                                if timing_trial is not None:
                                    timing_trial.fault_return = monotonic() - recovery_start
                            self.page_failure += (" 笔尖已抬起并回到停靠点。" if parked else
                                                  " 已原地抬笔，请核对停靠点和工作范围。")
                        except PageInterrupted as error:
                            if timing_trial is not None:
                                timing_trial.end("interrupted")
                            self.page_failure = str(error)
                            self.phase.emit("running")
                            recovery_start = monotonic()
                            try:
                                result, parked = link.park_interrupted_page(error.anchor, control, area, dock, feed)
                            finally:
                                if timing_trial is not None:
                                    timing_trial.fault_return = monotonic() - recovery_start
                            self.page_failure += (" 已确认抬笔回停靠点。" if parked else
                                                  " 已原地抬笔。请核对停靠点和工作范围。")
                    else:
                        raise ValueError(f"无法识别的设备操作：{kind}")
                    if link is not None and kind != "debug-console":
                        while not control.finish_unless_paused():
                            result = link.manual_at_rest(result, control)
                        link.motion_active = False
                        if self.startup_anchor is not None and not kind.startswith("position"):
                            self.startup_anchor = link.last_status if self.pending_report_probe else result
                        if link.referenced_idle_xy is not None and result.state == "Idle":
                            link.referenced_idle_xy = link.last_status.position[:2] if self.pending_report_probe else result.position[:2]
                    self.reported_idle_delay = link.reported_idle_delay if link is not None else None
                    self.timing_limits = link.timing_limits if link is not None else None
                    self.timing_transport = (openink_transport_timing(link.firmware_report)
                                             if link is not None and link.motion_engine is not None else None)
                    self.trace.record("结果", f"{result}" if result is not None else "已断开")
                    if return_clock is not None:
                        return_outcome = "completed"
                    self.succeeded.emit(kind, result)
                # A failed request must not unwind the serial owner's event loop.
                except Exception as error:
                    if timing_trial is not None and timing_trial.finished_at is None:
                        timing_trial.end("failed")
                    if link is not None:
                        link.preview_observer = None
                    control.observe_for_preview(None)
                    if isinstance(error, PenHeightUnconfirmed):
                        self.pen_observed = error.actual
                    self.trace.record("失败", f"{type(error).__name__}: {error}")
                    motion = bool(link and link.motion_active)
                    session_lost = motion or not isinstance(error, ValueError)
                    fault = None
                    fault_path = self.jog_fault_path
                    manual = kind in {"jog", "device-jog"}
                    if (link and (manual or motion) and session_lost
                            and fault_path and not isinstance(error, Stopped)):
                        fault = {"time_utc": datetime.now(timezone.utc).isoformat(), "operation": kind,
                                 "firmware_report": link.firmware_report, "error": str(error),
                                 "reports_before_stop": list(link.recent_reports)}
                        if manual:
                            fault.update(delta_mm=args[0], range_confirmed=args[1] is not None)
                        else:
                            fault_path = fault_path.with_name("plotter-last-motion-fault.json")
                    if link is not None and session_lost:
                        unavailable = getattr(link.serial, "unavailable", False)
                        if motion and not unavailable:
                            try:
                                link.abort()
                                if fault is not None:
                                    fault["reports_at_stop"] = list(link.recent_reports)
                            except Exception as stop_error:
                                self.trace.record("停止失败", str(stop_error))
                                if fault is not None:
                                    fault["stop_error"] = str(stop_error)
                        self.retained_port = port_name
                        self.queue_needs_clear = bool(getattr(link, "openink_queue_unresolved", False))
                    detail = (self.page_failure + " " if self.page_failure else "") + str(error)
                    if self.retained_port and getattr(link.serial, "unavailable", False):
                        detail += " 当前串口不可用，请检查 USB，手动断开串口后重新连接。"
                    elif self.retained_port:
                        detail += " 串口已保留。请检查笔尖与设备，然后重新读取状态。"
                    elif motion or isinstance(error, Stopped):
                        detail += " 请检查笔尖、当前位置和纸面对位，再重新连接。"
                    if fault is not None:
                        from ..resource_catalog import atomic_json
                        try:
                            atomic_json(fault_path, fault)
                            detail += f" 本次回包已保存至 {fault_path.name}。"
                        except Exception as log_error:
                            detail += f" 本次故障记录未保存：{log_error}"
                    self.trace.record("处理结果", detail)
                    self.reported_idle_delay = (link.reported_idle_delay if link is not None
                                                and not self.retained_port else None)
                    if link is None or self.retained_port:
                        self.timing_limits = None
                        self.timing_transport = None
                    self.failed.emit(kind, detail, session_lost)
                finally:
                    if timing_trial is not None:
                        timing_link.phase = original_phase
                        timing_trial.save(self.eta_history_changed.emit)
                    if return_clock is not None:
                        save_return(*return_trial, monotonic() - return_clock, return_outcome)
                        return_trial = None
                    if kind == "debug-console":
                        while not self.diagnostic_requests.empty():
                            self.diagnostic_requests.get_nowait()
                    self.trace.end()
        finally:
            if link is not None:
                try:
                    if not self.retained_port:
                        self.closed_idle = link.verify_rest(None, link.require_idle())
                except (ValueError, MachineError, OSError):
                    self.closed_idle = None
                finally:
                    link.serial.close()
                    self.trace.record("串口", "应用退出，串口已关闭")
