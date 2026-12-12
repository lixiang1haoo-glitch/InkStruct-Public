"""Blocking Grbl transactions for plotters with Z-axis pen control."""

import errno
import math
import re
from collections import deque
from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from threading import Event, Lock
from time import monotonic, sleep

from .physical import COORDINATE_DECIMALS, MachinePage, WorkArea, axis_trial, machine_point
from .schema import Point

PEN_UP = 0.0
PEN_DOWN = -1.6
Z_TOLERANCE_MM = .05
DEFAULT_WRITE_FEED = 5000
MAX_WRITE_FEED = 2**31 - 1
MAX_Z_FEED = 2**31 - 1
XY_TOLERANCE_MM = .075
CARTESIAN_REPORT = "cartesian"
COREXY_MOTOR_REPORT = "corexy-motor-half"
STATIONARY_TOLERANCE_MM = .01
PIN_INTERIOR_MM = 2.0
MAX_PACKET_LINES = 6
MAX_PENDING_MM = 15.0
STATUS_INTERVAL = .04
ENDPOINT_POLL = .008
WCO_WAIT_SECONDS = 3.
CONNECT_TIMEOUT = 50.
KENJOY_FIRMWARE = "[VER:1.1f.20240527:]"
# The reported COM6 startup messages were roughly two seconds apart.
KENJOY_STABLE_SECONDS = 2.25
KENJOY_QUERY_TIMEOUT = 1.2


class MachineError(RuntimeError):
    pass


class _HandshakeReset(MachineError):
    def __init__(self, repeated):
        self.repeated = repeated
        super().__init__("设备已复位，请重新核对工作坐标。")


class StatusTimeout(MachineError):
    pass


class CommandTimeout(MachineError):
    pass


class CommandRejected(MachineError):
    pass


class PageInterrupted(MachineError):
    """A page operation failed at a known XY, with no queued XY movement."""
    def __init__(self, message, anchor):
        super().__init__(message)
        self.anchor = anchor


class PageStopped(PageInterrupted):
    """The user stopped a page and its controller queue is empty at a known position."""


def save_stroke_progress(journal, number, before_pen, state, control):
    retry_progress(lambda: journal.save(number - int(before_pen), before_pen), number, state, control)


def retry_progress(save, number, state, control):
    backoff = (0, .04, .10, .20)
    for attempt, delay in enumerate(backoff, start=1):
        if control.stop_requested.wait(delay):
            raise Stopped("已停止作业。")
        try:
            save()
            return
        except OSError as error:
            code = getattr(error, "winerror", None)
            transient = code in (5, 32, 33) if code else error.errno in (errno.EACCES, errno.EBUSY, errno.EAGAIN)
            if not transient or attempt == len(backoff):
                raise PageInterrupted(f"书写进度保存失败，请核对第 {number} 笔。{error}", state) from error


@dataclass(frozen=True)
class PenDrive:
    """The selected device's physical Z convention. Never infer direction from a position."""
    positive: bool = False
    last_axis: bool = False
    up: float = PEN_UP
    down: float | None = None

    def __post_init__(self):
        if type(self.positive) is not bool or type(self.last_axis) is not bool:
            raise ValueError("笔控设置无效")

        if not math.isfinite(self.up) or not self.accepts_down(self.default):
            raise ValueError("请核对升降笔坐标和方向，两点至少相隔 0.1 mm。")

    @property
    def writing_z_feed(self):
        return 3000 if self.positive else 5000

    @property
    def default(self):
        return (4.0 if self.positive else PEN_DOWN) if self.down is None else self.down

    def accepts_down(self, height):
        gap = (height - self.up) if self.positive else (self.up - height)
        return math.isfinite(height) and gap >= .1 - 1e-9


@dataclass(frozen=True)
class ControlEvidence:
    firmware: str
    declared_scale: float | None
    measured_scale: float
    drive: PenDrive
    coordinate_space: str = "work"
    xy_report: str = CARTESIAN_REPORT

    def __post_init__(self):
        if isinstance(self.drive, dict):
            object.__setattr__(self, "drive", PenDrive(**self.drive))
        if (not isinstance(self.firmware, str) or not isinstance(self.drive, PenDrive)
                or self.declared_scale not in (None, 1., 25.4) or self.measured_scale not in (1., 25.4)
                or self.coordinate_space not in ("work", "machine")
                or self.xy_report not in (CARTESIAN_REPORT, COREXY_MOTOR_REPORT)
                or self.xy_report == COREXY_MOTOR_REPORT and (self.coordinate_space != "work" or self.drive.last_axis)):
            raise ValueError("无效的写字机识别记录。")


class PenHeightUnconfirmed(ValueError):
    """The controller is idle, but its reported Z did not follow the manual command."""

    def __init__(self, actual, target):
        self.actual = actual
        super().__init__(f"设备已应答并停稳，但上报 Z={actual.position[2]:g} mm，目标为 {target:g} mm。"
                         "请核对笔控方式，可在设备管理导出通信日志。")


class ExternalHold(MachineError):
    pass


class Stopped(MachineError):
    pass


def manual_z_feed(positive: bool) -> int:
    return 300 if positive else 5000


def validate_z_feed(value):
    if type(value) is not int or not 60 <= value <= MAX_Z_FEED:
        raise ValueError("Z 轴速度须为不小于 60 mm/min 的整数。")


def validate_feed(value):
    if type(value) is not int or not 60 <= value <= MAX_WRITE_FEED:
        raise ValueError(f"运动速度应在 60–{MAX_WRITE_FEED} mm/min 内。")


@dataclass(frozen=True)
class Status:
    state: str
    position: tuple[float, float, float] | None
    offset: tuple[float, float, float] | None
    limits: str
    # Preserve the controller's coordinates when its report is converted to mm.
    native_position: tuple[float, float, float] | None = field(default=None, compare=False, repr=False)

    machine_position: tuple[float, float, float] | None = field(default=None, compare=False, repr=False)
    coordinate_space: str = "work"

    @property
    def has_position_reference(self):
        return self.position is not None and (self.coordinate_space == "machine" or self.offset is not None)

    @property
    def reference(self):
        return self.coordinate_space, self.offset

    def in_millimetres(self, scale):
        if scale is None or scale == 1.0:
            return self
        def convert(vector):
            if vector is None:
                return None
            result = tuple(value * scale for value in vector)
            if not all(math.isfinite(value) for value in result):
                raise MachineError("设备坐标换算为毫米后不是有限数值。")
            return result
        return replace(self, position=convert(self.position), offset=convert(self.offset),
                       native_position=self.position, machine_position=convert(self.machine_position))


def position_vector(value: str, last_axis=False):
    entries = value.split(",")
    if len(entries) == 2:
        raise MachineError("此设备只报告 X/Y。写字机笔控需要支持 Z 轴升降并报告笔高。")
    if len(entries) not in (3, 4):
        raise MachineError("设备返回了无法识别的坐标。")
    try:
        values = tuple(map(float, entries))
    except ValueError as error:
        raise MachineError("设备返回了无效的坐标。") from error
    if not all(math.isfinite(value) for value in values):
        raise MachineError("设备坐标不是有限数值。")
    return values[0], values[1], values[-1] if last_axis else values[2]


def cartesian_feedback(vector, xy_report):
    if vector is None or xy_report == CARTESIAN_REPORT:
        return vector
    # This profile is for firmware reporting half-sum and half-difference.
    a, b, z = vector
    result = (a + b, a - b, z)
    if not all(math.isfinite(v) for v in result):
        raise MachineError("换算后的设备坐标不是有限数值。")
    return result


def check_corexy_offset(offset, *, required=False):
    if offset is None:
        if required:
            raise MachineError("尚未收到可核对的工作偏置，无法确认设备位置。")
    elif offset[:2] != (0., 0.):
        raise MachineError("无法确认此设备的非零 X/Y 工作偏置，已停止。")


def decode_status(line: str, previous_offset=None, *, last_axis=False, machine_coordinates=False,
                  xy_report=CARTESIAN_REPORT):
    if not line.startswith("<") or not line.endswith(">"):
        raise MachineError("设备状态响应不完整。")
    state, *fields = line[1:-1].split("|")
    data = dict(item.split(":", 1) for item in fields if ":" in item)
    machine = (position_vector(data["MPos"], last_axis)
               if "MPos" in data and (machine_coordinates or "WPos" not in data) else None)
    machine = cartesian_feedback(machine, xy_report)
    if machine_coordinates:
        return Status(state, machine, None, data.get("Pn", ""),
                      machine_position=machine, coordinate_space="machine")
    offset = position_vector(data["WCO"], last_axis) if "WCO" in data else previous_offset
    if xy_report == COREXY_MOTOR_REPORT:
        # Zero XY offset is independent of the firmware's offset basis.
        check_corexy_offset(offset)
    position = None
    if "WPos" in data:
        position = cartesian_feedback(position_vector(data["WPos"], last_axis), xy_report)
    elif machine is not None and offset is not None:
        position = tuple(a - b for a, b in zip(machine, offset, strict=True))
        if not all(math.isfinite(value) for value in position):
            raise MachineError("设备工作坐标不是有限数值。")
    return Status(state, position, offset, data.get("Pn", ""), machine_position=machine)


@dataclass
class MotionControl:
    interrupted_cleanly: bool = False
    park_on_stop: bool = False
    returning_after_stop: bool = False
    pause_requested: Event = field(default_factory=Event)
    stop_requested: Event = field(default_factory=Event)
    finish_stroke: Event = field(default_factory=Event)
    pause_at_idle: Event = field(default_factory=Event)
    manual_lock: Lock = field(default_factory=Lock)
    requested_height: float | None = None
    accepting_manual: bool = True
    drive: PenDrive = PenDrive()
    z_feed: int | None = None
    manual_reference_lost: bool = False
    preview_report: tuple | None = None
    recovery_docking: bool = False

    def observe_for_preview(self, status):
        self.preview_report = (monotonic(), status) if status is not None else None

    def request_idle_pause(self, height=None):
        with self.manual_lock:
            if not self.accepting_manual or self.stop_requested.is_set():
                return False
            if height is not None:
                if not math.isfinite(height) or self.requested_height is not None:
                    return False
                self.requested_height = height
            self.pause_at_idle.set()
            return True

    def take_height(self):
        with self.manual_lock:
            height, self.requested_height = self.requested_height, None
            return height

    def resume_idle(self):
        with self.manual_lock:
            if self.requested_height is None:
                self.pause_at_idle.clear()

    def finish_unless_paused(self):
        with self.manual_lock:
            if self.pause_at_idle.is_set():
                return False
            self.accepting_manual = False
            return True


@dataclass
class XYWindow:
    area: WorkArea | None
    z: float
    points: list[Point]
    distance: float = 0.0
    progress: float = 0.0
    seen_run: bool = False
    lowering_from: float | None = None
    ramp_from: float | None = None

    def arm(self, targets):
        for point in targets:
            self.distance += math.dist(self.points[-1], point)
            self.points.append(point)

    def observe(self, status: Status):
        if status.position is None:
            raise MachineError("运动期间未收到有效坐标。")
        x, y, z = status.position
        point = (x, y)
        if self.area is not None and not self.area.contains(point, inset=-XY_TOLERANCE_MM):
            raise MachineError("运动坐标偏离已确认的工作范围或笔高。")
        if self.ramp_from is not None:
            a, b = self.points
            dx, dy = b[0] - a[0], b[1] - a[1]
            dz = self.z - self.ramp_from
            observed = (x - a[0], y - a[1], z - self.ramp_from)
            delta = dx, dy, dz
            length2 = sum(v * v for v in delta)
            fraction = min(1., max(0., sum(v * d for v, d in zip(observed, delta)) / length2)) if length2 else 0.
            residual = tuple(v - fraction * d for v, d in zip(observed, delta))
            if math.hypot(*residual[:2]) > XY_TOLERANCE_MM or abs(residual[2]) > Z_TOLERANCE_MM:
                raise MachineError("设备笔位偏离压力映射轨迹。")
            self.progress = max(self.progress, fraction * self.distance)
            self.seen_run |= status.state == "Run"
            return
        if abs(z - self.z) > Z_TOLERANCE_MM:
            if self.lowering_from is not None:
                low, high = sorted((self.lowering_from, self.z))
                if (low - Z_TOLERANCE_MM <= z <= high + Z_TOLERANCE_MM
                        and math.dist(point, self.points[0]) <= XY_TOLERANCE_MM):
                    return
            raise MachineError("运动坐标偏离已确认的工作范围或笔高。")
        self.lowering_from = None
        self.seen_run |= status.state == "Run" and math.dist(point, self.points[0]) > XY_TOLERANCE_MM

        # Use the earliest valid projection, so a nearby later segment cannot
        # release send credit before the earlier segment has been traversed.
        length = 0.0
        candidates = []
        for a, b in zip(self.points, self.points[1:]):
            dx, dy = b[0] - a[0], b[1] - a[1]
            segment = math.hypot(dx, dy)
            if not segment:
                continue
            fraction = min(1.0, max(0.0, ((x - a[0]) * dx + (y - a[1]) * dy) / segment**2))
            along = length + fraction * segment
            if along >= self.progress - XY_TOLERANCE_MM:
                deviation = math.dist(point, (a[0] + fraction * dx, a[1] + fraction * dy))
                if deviation <= XY_TOLERANCE_MM:
                    candidates.append(along)
            length += segment
        if candidates:
            self.progress = max(self.progress, min(candidates))
        elif math.dist(point, self.points[-1]) > XY_TOLERANCE_MM:
            raise MachineError("运动坐标偏离已发送的轨迹。")


class GrblLink:
    def __init__(self, serial, *, drive=PenDrive(), trace=None, phase=lambda _phase: None, progress=lambda _done, _total: None, pen_state=lambda _state: None):
        self.paused_seconds = 0.0
        self.serial = serial
        self.drive = drive
        self.trace = trace
        self.phase = phase
        self.progress = progress
        self.pen_state = pen_state
        self.responses = deque()
        self.recent_reports = deque(maxlen=16)
        self.last_status = None
        self.status_count = 0
        self.status_at = 0.0
        self.preview_observer = None
        self.saw_reset = False
        self.welcome_count = 0
        self.kenjoy_lines_set = False
        self.kenjoy_reset_sent = False
        self.startup_motion_seen = False
        self.observing_startup = False
        self._connection_deadline = None
        self._connection_stage = ""
        self.stable_on_connect = False
        self.mm_per_report_unit = None
        self.native_offset = None
        self.native_status = None
        self.xy_report = CARTESIAN_REPORT
        self.probing_jog = False
        self.motion_active = False
        self.max_xy_feed = None
        self.timing_limits = None
        self.reported_idle_delay = None
        self.motion_engine = None
        self.machine_coordinates = False
        self.xy_window = None
        self.referenced_idle_xy = None
        self.firmware_report = ""
        self.packet_bytes = 120

    def send(self, text: str):
        self.send_bytes(text.encode("ascii"))

    def send_bytes(self, data: bytes):
        self._remaining_connection_time()
        if self.trace:
            self.trace.record("TX", data)
        self.serial.write(data)
        if self.trace:
            self.trace.record("TX完成", f"{len(data)} 字节")

    def motion_time(self):
        return monotonic() - self.paused_seconds

    def _remaining_connection_time(self):
        if self._connection_deadline is None:
            return math.inf
        remaining = self._connection_deadline - monotonic()
        if remaining <= 0:
            raise MachineError(f"连接超时：{self._connection_stage}。")
        return remaining

    def decode_feedback(self, line):
        return decode_status(line, self.native_offset, last_axis=self.drive.last_axis,
                             machine_coordinates=self.machine_coordinates, xy_report=self.xy_report)

    def reset_coordinate_report(self):
        if self.xy_report == COREXY_MOTOR_REPORT:
            self.xy_report = CARTESIAN_REPORT
            self.native_status = self.last_status = None
            self.mm_per_report_unit = self.declared_scale or 1.
            self.referenced_idle_xy = None
            self.control_verified = False

    def pump(self, timeout=.05, *, local_hold=False, draining_handshake=False):
        line = self.serial.readline(min(timeout, self._remaining_connection_time()))
        if not line:
            return
        if self.trace and not getattr(self.serial, "trace_raw", False):
            self.trace.record("RX", line)
        line = line.strip()
        if line.startswith("<") or line.lower().startswith(("alarm:", "error:")):
            self.recent_reports.append(line[:512])
        if line.startswith("<"):
            previous = self.native_offset
            status = self.decode_feedback(line)
            if self.machine_coordinates and status.position is None:
                raise MachineError("设备未返回本次连接所用的机器坐标（MPos）。")
            if self.observing_startup:
                prior = self.native_status
                moved = False
                if prior:
                    before, current = prior.position, status.position
                    if before is None or current is None:
                        before, current = prior.machine_position, status.machine_position
                    if before is not None and current is not None:
                        delta_mm = math.dist(before, current) * (self.mm_per_report_unit or 1.)
                        moved = delta_mm > STATIONARY_TOLERANCE_MM
                if moved or status.state in {"Run", "Jog", "Home"}:
                    self.startup_motion_seen = True
            self.native_status = status
            self.native_offset = status.offset
            self.last_status = status.in_millimetres(self.mm_per_report_unit)
            self.status_count += 1
            self.status_at = monotonic()
            if self.mm_per_report_unit is not None and previous is not None and self.native_offset != previous:
                raise MachineError("设备工作坐标偏置已变化。")
            if self.motion_active:
                state = self.last_status.state
                if state.startswith("Hold") and not local_hold:
                    raise ExternalHold("设备在作业中被外部暂停。")
                if state.split(":")[0] not in {"Idle", "Run", "Hold"} and not (self.probing_jog and state == "Jog"):
                    raise MachineError(f"作业中设备进入 {state} 状态。")
                if self.xy_window is not None:
                    self.xy_window.observe(self.last_status)
            if self.preview_observer:
                self.preview_observer(self.last_status)
        elif line.lower().startswith("error:"):
            raise CommandRejected(f"设备返回 {line}。")
        elif line.lower().startswith("alarm:"):
            raise MachineError(f"设备返回 {line}。")
        elif line.startswith("Grbl"):
            repeated = self.saw_reset
            self.saw_reset = True
            self.welcome_count += 1
            if self._connection_deadline is not None:
                if self.trace:
                    self.trace.record("握手启动提示", f"阶段={self._connection_stage} · "
                                      f"已有状态={self.last_status is not None} · "
                                      f"已有工作坐标={bool(self.last_status and self.last_status.position is not None)} · "
                                      f"已有偏置={self.native_offset is not None} · 重复={repeated} · {line}")
                if draining_handshake:
                    self.discard_handshake_epoch()
                elif self.last_status is not None or repeated:
                    raise _HandshakeReset(repeated)
            elif self.last_status is not None:
                raise MachineError("设备已复位，请重新核对工作坐标。")
        elif len(self.responses) < 1024:
            self.responses.append(line)
        else:
            raise MachineError("设备返回了过多的未确认响应。")
        return True

    def page_stop_requested(self, control):
        return self.machine_coordinates and control.park_on_stop and control.stop_requested.is_set()

    def check_page_boundary(self, state, control):
        if self.page_stop_requested(control):
            raise PageStopped("作业已停止。", state)

    def checkpoint(self, control: MotionControl | None):
        if control is None:
            return False
        if control.stop_requested.is_set():
            # Drain commands already sent. The writer stops admitting packets
            # and rechecks the stationary endpoint before lifting and parking.
            if self.page_stop_requested(control):
                return False
            raise Stopped("已停止作业。")
        if self._connection_deadline is not None or not control.pause_requested.is_set():
            return False
        began = monotonic()
        self.send("!")
        self.phase("pausing")
        # Consume reports without losing the outstanding G-code acknowledgement.
        next_query = 0.0
        generation = self.status_count
        held = False
        while control.pause_requested.is_set() or not held:
            if control.stop_requested.is_set():
                raise Stopped("已停止作业。")
            now = monotonic()
            if not held and now - began > 5:
                raise MachineError("未收到设备已暂停的确认。")
            if now >= next_query:
                self.send("?")
                next_query = now + .2
            self.pump(local_hold=True)
            if held and monotonic() - self.status_at > 3:
                raise MachineError("暂停期间未收到设备状态。")
            if not held and self.status_count > generation and self.last_status.state in {"Idle", "Hold:0"}:
                held = True
                self.phase("paused")
        if control.stop_requested.is_set():
            raise Stopped("已停止作业。")
        self.send("~")
        # The N1 can still report Hold:0 after cycle-start. Keep acknowledgements
        # queued and wait for Run/Idle before sending another motion segment.
        generation = self.status_count
        deadline = monotonic() + 5
        next_query = 0.0
        while monotonic() < deadline:
            if control.stop_requested.is_set():
                raise Stopped("已停止作业。")
            if monotonic() >= next_query:
                self.send("?")
                next_query = monotonic() + .1
            self.pump(local_hold=True)
            if self.status_count > generation and self.last_status.state in {"Idle", "Run"}:
                self.paused_seconds += monotonic() - began
                self.phase("running")
                return True
        raise MachineError("继续指令发出后，设备未确认恢复运动。")

    def status(self, control=None, *, timeout=2.5):
        end = self.motion_time() + timeout
        generation = self.status_count
        next_query = 0.0
        while self.motion_time() < end:
            if self.checkpoint(control):
                generation = self.status_count
                next_query = 0.0
            if self.status_count > generation:
                return self.last_status
            if monotonic() >= next_query:
                self.send("?")
                next_query = monotonic() + .25
            self.pump()
        raise StatusTimeout("设备未返回状态。")

    def command(self, command: str, control=None, *, timeout=15):
        self.checkpoint(control)
        self.send(command + "\n")
        end = self.motion_time() + timeout
        lines = []
        while self.motion_time() < end:
            # A page stop during a stationary manual Z adjustment must consume
            # this command's ACK before the return motion can own the serial link.
            if not (control and control.park_on_stop and control.pause_at_idle.is_set()):
                self.checkpoint(control)
            if self.responses:
                line = self.responses.popleft()
                if line == "ok":
                    return lines
                lines.append(line)
            else:
                self.pump()
        raise CommandTimeout(f"设备未确认 {command}。")

    def startup_idle(self, status, control=None, *, timeout=15.):
        deadline = monotonic() + timeout
        while status.state in {"Run", "Jog", "Home"}:
            if monotonic() >= deadline:
                raise MachineError("设备开机动作仍在进行。停稳后请重新读取状态。")
            sleep(.1)
            status = self.status(control)
        if status.state != "Idle":
            raise MachineError(f"设备报告 {status.state}，请检查设备后重新读取状态。")
        return status

    @staticmethod
    def step_idle_delay(settings):
        values = [line for line in settings if re.match(r"^\$1\s*=", line)]
        match = (re.fullmatch(r"\$1\s*=\s*([0-9]{1,3})(?:\.0+)?\s*(?:\([^()]*\))?", values[0])
                 if len(values) == 1 else None)
        return int(match[1]) if match and int(match[1]) <= 255 else None

    def configure_idle_delay(self, value, expected, control):
        if type(value) is not int or not 0 <= value <= 255:
            raise ValueError("电机空闲延时须在 0–255 之间。")
        state = self.require_idle(control)
        self.reported_idle_delay = None
        current = self.step_idle_delay(self.command("$$", control))
        self.reported_idle_delay = current
        if current is None:
            raise ValueError("未能核对设备的 $1，未修改设置。")
        if current == value:
            return state
        if current != expected:
            raise ValueError(f"设备的 $1 已变化（当前 {current}），请核对后重试。")
        if self.trace:
            self.trace.record("步进电机保持", f"用户确认 $1={current} → {value}")
        # Wait for acknowledgement before reading back a persistent write.
        self.reported_idle_delay = None
        if self.motion_engine is None:
            self.command(f"$1={value}", control)
        else:
            self.motion_engine.write_idle_delay(self, control, value)
        self.reported_idle_delay = self.step_idle_delay(self.command("$$", control))
        if self.reported_idle_delay != value:
            raise ValueError(f"设备未确认保存 $1={value}，读回 {self.reported_idle_delay}。")
        return self.require_idle(control)

    def connect(self, evidence=None, *, commissioning=False, control=None,
                confirm_stable=False, notice=lambda _text: None, new_port=True, allow_kenjoy_reset=False):
        initial_connection = self.last_status is None and not self.motion_active
        self._connection_deadline = monotonic() + CONNECT_TIMEOUT
        self.observing_startup = commissioning or allow_kenjoy_reset
        try:
            for attempt in (1, 2):
                try:
                    return self._connect_attempt(evidence, commissioning, control, confirm_stable,
                                                 notice, attempt, new_port, allow_kenjoy_reset)
                except _HandshakeReset as error:
                    if not initial_connection:
                        raise
                    self.discard_handshake_epoch()
                    if error.repeated:
                        raise MachineError("连接期间再次收到设备启动提示，请等待设备稳定后重新读取状态。") from error
        except (MachineError, OSError) as error:
            if self.trace:
                self.trace.record("握手失败", f"阶段={self._connection_stage} · {error}")
            raise
        finally:
            self.observing_startup = False
            self._connection_deadline = None

    def discard_handshake_epoch(self):
        self.responses.clear()
        self.native_status = self.native_offset = self.last_status = None
        self.status_at = 0.
        self.mm_per_report_unit = None
        self.xy_report = CARTESIAN_REPORT
        self.referenced_idle_xy = None
        self.stable_on_connect = False
        self.firmware_report = ""
        self.packet_bytes = 120
        self.control_verified = False
        self.machine_coordinates = False

    def _report_connection_stage(self, stage, notice, attempt):
        self._connection_stage = stage
        if self.trace:
            self.trace.record("握手阶段", f"第 {attempt} 轮 · {stage}")
        notice(stage + "…")

    def drain_handshake_input(self, control):
        # Consume a queued burst without accepting it as a reply to the next
        # command. Alarms and invalid reports still go through pump.
        deadline = monotonic() + .35
        while monotonic() < deadline:
            self.checkpoint(control)
            if not self.pump(.06, draining_handshake=True):
                break
        self.discard_handshake_epoch()

    def identify_kenjoy(self, control, notice, attempt):
        self._report_connection_stage("正在核对兼容设备的固件信息（$I）", notice, attempt)
        for _ in range(2):
            self.drain_handshake_input(control)
            try:
                identity = self.command("$I", control, timeout=KENJOY_QUERY_TIMEOUT)
            except (_HandshakeReset, CommandTimeout):
                continue
            except CommandRejected:
                return False
            if any(line.startswith("[VER:") for line in identity):
                return KENJOY_FIRMWARE in identity
        return False

    @staticmethod
    def report_unit(settings, *, allow_missing):
        lines = [line for line in settings if re.match(r"^\$13\s*=", line)]
        unit = (re.fullmatch(r"\$13\s*=\s*([01])(?:\.0+)?\s*(?:\([^()]*\))?", lines[0])
                if len(lines) == 1 else None)
        if unit is None and (lines or not allow_missing):
            raise MachineError("无法确认 Grbl 的 $13 回报单位。需要 0（毫米）或 1（英寸）。")
        return unit[1] if unit else None

    def kenjoy_idle_position(self, control):
        state = self.status(control, timeout=.8)
        position = state.machine_position or state.position
        if state.state != "Idle" or position is None:
            raise MachineError("设备尚未停稳或没有返回有效坐标，请核对设备状态。")
        return position

    def read_kenjoy_settings(self, control, notice, attempt):
        self.drain_handshake_input(control)
        self._report_connection_stage("正在读取设备设置（$$）", notice, attempt)
        settings = self.command("$$", control, timeout=KENJOY_QUERY_TIMEOUT)
        if not settings:
            raise CommandTimeout("设备未返回本轮设置。")
        unit = self.report_unit(settings, allow_missing=False)
        identity = self.command("$I", control, timeout=KENJOY_QUERY_TIMEOUT)
        if KENJOY_FIRMWARE not in identity:
            raise MachineError("当前握手未确认同一设备的固件身份。")
        scale = 25.4 if unit == "1" else 1.
        self._report_connection_stage("正在核对设备静止读数", notice, attempt)
        position = self.kenjoy_idle_position(control)
        deadline = monotonic() + KENJOY_STABLE_SECONDS
        # Check for a spontaneous restart across a full observed banner interval.
        while monotonic() < deadline:
            sleep(min(.15, max(0., deadline - monotonic())))
            if math.dist(position, self.kenjoy_idle_position(control)) * scale > STATIONARY_TOLERANCE_MM:
                raise MachineError("设备坐标尚未稳定，请等设备停稳后重新读取状态。")
        return settings, identity

    def connect_kenjoy(self, control, notice, attempt, new_port, allow_reset):
        if new_port and not self.kenjoy_lines_set:
            self._report_connection_stage("正在设置兼容设备的串口控制线", notice, attempt)
            self.kenjoy_idle_position(control)
            self.serial.set_kenjoy_lines()
            self.kenjoy_lines_set = True
        for _ in range(2):
            try:
                return self.read_kenjoy_settings(control, notice, attempt)
            except (_HandshakeReset, CommandTimeout, StatusTimeout) as error:
                if self.trace:
                    self.trace.record("兼容设备握手", f"只读验证未完成：{error}")
        if not allow_reset or self.kenjoy_reset_sent or self.startup_motion_seen:
            raise MachineError("设备连续启动或未返回完整握手，请等设备稳定后重新读取状态。")

        self._report_connection_stage("正在核对初次连接的设备状态", notice, attempt)
        try:
            self.drain_handshake_input(control)
            position = self.kenjoy_idle_position(control)
            sleep(.08)
            fresh = self.kenjoy_idle_position(control)
            # Check for a queued motion or alarm report behind the second reply.
            until = monotonic() + .05
            while monotonic() < until and self.pump(.02):
                self.checkpoint(control)
            latest = self.last_status
            if (self.startup_motion_seen or latest.state != "Idle"
                    or fresh != (latest.machine_position or latest.position)
                    or math.dist(position, fresh) * 25.4 > STATIONARY_TOLERANCE_MM):
                raise MachineError("设备尚未稳定，无法完成初次连接。")

            self._report_connection_stage("正在完成兼容设备的初次握手", notice, attempt)
            generation = self.welcome_count
            self.checkpoint(control)
            self.kenjoy_reset_sent = True
            self.send("\x18")
            deadline = monotonic() + KENJOY_QUERY_TIMEOUT
            while self.welcome_count == generation and monotonic() < deadline:
                self.checkpoint(control)
                self.pump(.05, draining_handshake=True)
            if self.welcome_count == generation:
                raise MachineError("设备没有返回初次握手所需的启动提示。")
            return self.read_kenjoy_settings(control, notice, attempt)
        except (_HandshakeReset, CommandTimeout, StatusTimeout) as error:
            raise MachineError("设备初次握手后仍未稳定，请重新读取设备状态。") from error

    def _connect_attempt(self, evidence, commissioning, control, confirm_stable, notice, attempt,
                         new_port, allow_kenjoy_reset):
        stage = "串口已打开，正在识别 GRBL" if attempt == 1 else "检测到设备启动提示，正在通过原串口重新识别 GRBL"
        self._report_connection_stage(stage, notice, attempt)
        if attempt == 1 and getattr(self.serial, "supports_kenjoy_lines", False):
            self.drain_handshake_input(control)
        try:
            state = self.status(control)
        except StatusTimeout as error:
            raise StatusTimeout("串口已打开，设备未返回 Grbl 状态。请核对所选串口和通信协议。") from error
        if commissioning:
            state = self.startup_idle(state, control)
        if state.state != "Idle":
            raise MachineError(f"设备报告 {state.state}，请在设备侧检查并恢复到 Idle 后重新连接。")
        negotiated = None
        if (state.position is None and state.machine_position is not None
                and getattr(self.serial, "supports_kenjoy_lines", False)):
            if self.identify_kenjoy(control, notice, attempt):
                negotiated = self.connect_kenjoy(control, notice, attempt, new_port,
                                                 new_port and allow_kenjoy_reset and evidence is None)
            elif self.last_status is not None and self.last_status.position is not None:
                state = self.last_status
        if negotiated is None and state.position is None:
            self._report_connection_stage("设备有回包，正在读取工作坐标与偏置", notice, attempt)
            grace = WCO_WAIT_SECONDS if state.machine_position is not None else 5.
            deadline = monotonic() + grace
            while state.position is None and monotonic() < deadline:
                sleep(.1)
                if remaining := max(0., deadline - monotonic()):
                    try:
                        state = self.status(control, timeout=remaining)
                    except StatusTimeout:
                        break
        if state.position is None and state.machine_position is None:
            raise MachineError("设备有回包，但尚未取得可核对的坐标。")
        if state.state != "Idle":
            raise MachineError(f"设备报告 {state.state}，请在设备侧检查并恢复到 Idle 后重新读取状态。")
        if negotiated is None:
            # Some controllers send a startup acknowledgement before the first status.
            self.responses.clear()
            self._report_connection_stage("正在读取设备设置（$$）", notice, attempt)
            settings, identity = self.command("$$", control), None
        else:
            settings, identity = negotiated
        from .motion_timing import MotionLimits
        self.timing_limits = MotionLimits.from_grbl(settings)
        self.reported_idle_delay = self.step_idle_delay(settings)
        # GRBL reports the individual X and Y axis caps in mm/min ($110/$111).
        limits = {"110": [], "111": []}
        for line in settings:
            match = re.fullmatch(r"\$(110|111)\s*=\s*(\d+(?:\.\d+)?)\s*(?:\([^()]*\))?", line.strip())
            if match:
                limits[match[1]].append(float(match[2]))
        rates = [items[0] for items in limits.values() if len(items) == 1]
        self.max_xy_feed = min(MAX_WRITE_FEED, int(min(rates))) if (
            len(rates) == 2 and all(math.isfinite(rate) and rate >= 60 for rate in rates)
        ) else None
        # CX-Elite appends the setting description after the numeric value.
        unit = self.report_unit(settings, allow_missing=commissioning)
        self.declared_scale = (25.4 if unit == "1" else 1.0) if unit is not None else None
        self.mm_per_report_unit = self.declared_scale or 1.
        if self.trace:
            self.trace.record("回报单位", f"$13={unit} · 每单位 {self.mm_per_report_unit:g} mm" if unit is not None else "未声明，等待实测")
        if identity is None:
            self._report_connection_stage("正在读取固件信息（$I）", notice, attempt)
            identity = self.command("$I", control)
        self.firmware_report = next((line for line in identity if line.startswith("[VER:")), "")
        for line in identity:
            capacity = re.fullmatch(r"\[OPT:[^,]*,\d+,(\d+)\]", line)
            if capacity and int(capacity[1]) >= 64:
                self.packet_bytes = min(240, int(capacity[1]) - 1)
        def use_evidence(coordinate_space):
            self.mm_per_report_unit = self.declared_scale or 1.
            self.control_verified = bool(
                evidence and evidence.coordinate_space == coordinate_space and evidence.firmware == self.firmware_report
                and evidence.declared_scale == self.declared_scale and evidence.drive == self.drive
            )
            self.xy_report = evidence.xy_report if self.control_verified else CARTESIAN_REPORT
            if self.control_verified:
                self.mm_per_report_unit = evidence.measured_scale

        def read_idle(timeout=2.5, *, allow_machine_report=False):
            state = self.status(control, timeout=timeout)
            if commissioning:
                state = self.startup_idle(state, control)
            if state.state != "Idle":
                raise MachineError(f"设备报告 {state.state}，请恢复到 Idle 后重新读取状态。")
            if state.position is None and not (allow_machine_report and state.machine_position is not None):
                raise MachineError("设备没有返回可核对的坐标。")
            return state

        use_evidence("work")
        self._report_connection_stage("正在核对设备坐标", notice, attempt)
        status = read_idle(allow_machine_report=True)
        if status.position is not None and status.offset is None:
            self._report_connection_stage("已取得工作坐标，正在等待工作偏置（WCO）", notice, attempt)
        deadline = monotonic() + WCO_WAIT_SECONDS
        while (status.offset is None and monotonic() < deadline and
               (status.position is not None or self.xy_report == COREXY_MOTOR_REPORT)):
            sleep(min(.05, max(0., deadline - monotonic())))
            remaining = deadline - monotonic()
            if remaining > 0:
                try:
                    status = read_idle(timeout=remaining, allow_machine_report=True)
                except StatusTimeout:
                    break
        if self.xy_report == COREXY_MOTOR_REPORT:
            check_corexy_offset(status.offset, required=True)
        if status.position is None:
            # MPos defines its own frame. Missing WCO does not imply a zero offset.
            if self.declared_scale is None or not re.fullmatch(r"\[VER:[^\]]+\]", self.firmware_report):
                raise MachineError("设备仅报告机器坐标，无法核实 GRBL 固件信息或回报单位。")
            self.machine_coordinates = True
            self.native_offset = None
            use_evidence("machine")
            status = read_idle()
        if confirm_stable or self.machine_coordinates:
            self._report_connection_stage("正在核对设备静止读数", notice, attempt)
            fresh = read_idle()
            self.stable_on_connect = (status.has_position_reference and fresh.reference == status.reference
                                      and math.dist(status.position, fresh.position) <= STATIONARY_TOLERANCE_MM)
            if self.machine_coordinates and not self.stable_on_connect:
                raise MachineError("设备的机器坐标尚未稳定，请等设备停稳后重新读取状态。")
            status = fresh
        if self.trace:
            if self.control_verified:
                self.trace.record("已复用设备识别", f"实测每单位 {self.mm_per_report_unit:g} mm")
            basis = "机器坐标（MPos）" if self.machine_coordinates else f"工作坐标 · 偏置={status.offset}"
            self.trace.record("握手完成", f"第 {attempt} 轮 · {basis}")
            self.trace.record("步进电机保持", f"只读 $1={self.reported_idle_delay}")
        return status

    def probe_units(self, control, area=None, physically_raised=False):
        raw, mode, scale = self.probe_report(control, area, physically_raised, (1., 0.),
                                             (CARTESIAN_REPORT,))
        return self.apply_report_probe(raw, mode, scale)

    def probe_report(self, control, area, physically_raised, direction, interpretations,
                     previous_probe=None):
        if direction not in ((1., 0.), (-1., 0.), (0., 1.), (0., -1.)):
            raise ValueError("设备识别只允许沿单轴试动 1 mm。")
        self.require_idle(control, check_reference=False)
        initial = self.native_status
        self.require_idle(control, check_reference=False)
        baseline = self.native_status
        start = baseline.position
        if (initial.reference != baseline.reference or
                math.dist(initial.position, start) * 25.4 > STATIONARY_TOLERANCE_MM):
            raise ValueError("试动前的坐标仍在变化，请等设备停稳后重试。")
        if previous_probe is not None and baseline.reference != previous_probe[1]:
            raise MachineError("两次试动的工作坐标基准不同，请重新连接后再试。")
        scales = (1., 25.4) if previous_probe is None else (previous_probe[0],)
        candidates = [(mode, s) for mode in interpretations for s in scales
                      if physically_raised or abs(start[2] * s - self.drive.up) <= Z_TOLERANCE_MM]
        if not candidates:
            raise ValueError("请先抬笔，再试动。")

        def point(xyz, candidate):
            mode, scale = candidate
            return tuple(v * scale for v in cartesian_feedback(xyz, mode))

        origins = {candidate: point(start, candidate) for candidate in candidates}
        axis = 0 if direction[0] else 1
        sign = direction[axis]
        for x, y, _ in origins.values():
            if area:
                area.require((x, y), "检测起点")
                area.require((x + direction[0], y + direction[1]), "检测终点")

        def delta(xyz, candidate):
            return tuple(b - a for a, b in zip(origins[candidate], point(xyz, candidate)))

        def observe(xyz):
            for candidate in candidates.copy():
                d = delta(xyz, candidate)
                if (not -XY_TOLERANCE_MM <= sign * d[axis] <= 1. + XY_TOLERANCE_MM or
                        abs(d[1-axis]) > XY_TOLERANCE_MM or abs(d[2]) > Z_TOLERANCE_MM or
                        area and not area.contains(point(xyz, candidate)[:2], inset=-XY_TOLERANCE_MM)):
                    candidates.remove(candidate)
            if not candidates:
                raise MachineError("相对试动的方向、距离或笔高与指令不符，已停止。")

        self.probing_jog = self.motion_active = True
        try:
            if self.motion_engine is not None and direction == (1., 0.):
                self.motion_engine.unit_probe(self, control, observe)
            else:
                self.command(f"$J=G91 G21 {'XY'[axis]}{sign:g} F60", control)
            deadline = monotonic() + 4
            previous = None
            while monotonic() < deadline:
                self.status(control)
                raw = self.native_status
                if raw.position is None or raw.reference != baseline.reference:
                    raise MachineError("检测期间设备坐标基准已变化或读数缺失。")
                observe(raw.position)
                if raw.state == "Idle" and previous is not None:
                    proven = [(mode, scale) for mode, scale in candidates
                              if math.dist(delta(raw.position, (mode, scale)), (*direction, 0.)) <= XY_TOLERANCE_MM
                              and math.dist(point(previous, (mode, scale)), point(raw.position, (mode, scale)))
                              <= STATIONARY_TOLERANCE_MM]
                    if len(proven) == 1:
                        mode, scale = proven[0]
                        self.motion_active = False
                        break
                    if len(proven) > 1:
                        raise MachineError("无法唯一确认设备坐标回报，请检查设备后重试。")
                previous = raw.position if raw.state == "Idle" else None
                sleep(.04)
            else:
                raise MachineError("未能确认试动距离和停稳位置，请核对设备状态。")
        except CommandRejected as error:
            self.motion_active = False
            raise ValueError(f"设备拒绝相对点动。请导出通信日志核对固件能力。{error}") from error
        finally:
            self.probing_jog = False
        if self.trace:
            self.trace.record("相对点动实测",
                              f"原始起点={start} 终点={raw.position} · 每单位 {scale:g} mm · 回报={mode}")
        return raw, mode, scale

    def apply_report_probe(self, raw, mode, scale):
        if mode == COREXY_MOTOR_REPORT:
            if raw.coordinate_space != "work" or self.drive.last_axis:
                raise MachineError("无法确认该设备的工作坐标或笔高回报，请重新核对设备。")
            check_corexy_offset(raw.offset, required=True)
            raw = replace(raw, position=cartesian_feedback(raw.position, mode),
                          machine_position=cartesian_feedback(raw.machine_position, mode))
        self.xy_report = mode
        self.mm_per_report_unit = scale
        self.native_status = raw
        self.last_status = raw.in_millimetres(scale)
        return self.last_status

    def require_idle(self, control=None, *, for_motion=False, timeout=2.5, check_reference=True):
        status = self.status(control, timeout=timeout)
        if self.xy_report == COREXY_MOTOR_REPORT:
            check_corexy_offset(status.offset, required=True)
        if self.mm_per_report_unit is None or status.state != "Idle" or status.position is None:
            raise MachineError(f"需要设备处于 Idle 并返回有效的毫米坐标，当前状态为 {status.state}。")
        if (check_reference and self.referenced_idle_xy is not None
                and math.dist(status.position[:2], self.referenced_idle_xy) > XY_TOLERANCE_MM):
            raise MachineError("设备待机期间的笔位读数已变化，请重新连接并对准机身基准。")
        if for_motion and not math.isfinite(status.position[2]):
            raise MachineError("设备未报告有效的 Z 坐标。")
        return status

    def confirm_datum_position(self, control, *, retry_unstable=False):
        first = self.require_idle(control)
        if abs(first.position[2] - self.drive.up) > Z_TOLERANCE_MM:
            raise ValueError("请先抬笔，再记录机身基准。")
        second = self.require_idle(control)
        if (abs(second.position[2] - self.drive.up) > Z_TOLERANCE_MM
                or math.dist(first.position[:2], second.position[:2]) > XY_TOLERANCE_MM):
            if retry_unstable:
                raise ValueError("笔尖读数尚未稳定，请保持笔尖不动后重试。")
            raise MachineError("设备读数尚未稳定，请重新连接并对准机身基准。")
        self.referenced_idle_xy = second.position[:2]
        return second

    def wait_idle(self, control, *, z: float, poll=.08, anchor=None, manual=False):
        first_mismatch = None
        end = self.motion_time() + 120
        while self.motion_time() < end:
            self.checkpoint(control)
            status = self.status(control)
            if status.state == "Idle":
                if status.position is None:
                    raise MachineError("设备已空闲，但没有返回笔位。")
                if abs(status.position[2] - z) > Z_TOLERANCE_MM:
                    if manual:
                        # Some firmware acknowledges before publishing the new Z.
                        if first_mismatch is None:
                            first_mismatch = monotonic()
                        if monotonic() - first_mismatch < .5:
                            sleep(poll)
                            continue
                        self.motion_active = False
                        raise PenHeightUnconfirmed(status, z)
                    if anchor is not None and math.dist(anchor.position[:2], status.position[:2]) <= XY_TOLERANCE_MM:
                        raise PageInterrupted("设备已停稳，但笔尖未到达指定高度。", anchor)
                    raise MachineError("设备已空闲，但 Z 工作坐标未到达预期位置。")
                return status
            sleep(poll)
        raise MachineError("等待设备 Idle 超时。")

    def pen(self, height, control, feed=None):
        if feed is None:
            feed = (control.z_feed if control is not None else None) or manual_z_feed(self.drive.positive)
        if self.motion_engine is not None:
            self.motion_engine.send_pen(self, control, height, feed)
            return
        try:
            if self.machine_coordinates:
                current = self.require_idle(control, check_reference=False)
                self.check_page_boundary(current, control)
                delta = height - current.position[2]
                if not math.isfinite(delta):
                    raise MachineError("Z 轴相对行程不是有限数值。")
                self.command(f"G1 G21 G91 G94 Z{delta:.{COORDINATE_DECIMALS}f} F{feed}", control)
            else:
                self.command(f"G1 Z{height:g} F{feed}", control)
        except CommandRejected as error:
            raise MachineError(f"设备拒绝 Z 轴升降笔指令，请核对笔控方式。{error}") from error

    def xy(self, point: Point, feed: int, control):
        if self.machine_coordinates:
            origin = self.require_idle(control).position[:2]
            line = self.path_command(point, feed, origin)
        else:
            line = self.xy_command(point, feed)
        self.command(line, control)

    def path_command(self, point, feed, origin):
        if self.machine_coordinates:
            delta = tuple(target - start for target, start in zip(point, origin, strict=True))
            return self.xy_command(delta, feed, relative=True)
        return self.xy_command(point, feed)

    @staticmethod
    def xy_command(point, feed, *, relative=False, z=None):
        x, y = point
        mode = " G21 G91 G94" if relative else ""
        z_word = "" if z is None else f" Z{z:.{COORDINATE_DECIMALS}f}"
        return f"G1{mode} X{x:.{COORDINATE_DECIMALS}f} Y{y:.{COORDINATE_DECIMALS}f}{z_word} F{feed}"

    def send_xy_packet(self, targets, lines, control, next_status):
        self.checkpoint(control)
        if monotonic() - self.status_at > .8:
            self.interrupt_xy(control, 0)
        self.xy_window.arm(targets)
        self.send("\n".join(lines) + "\n")
        remaining = len(lines)
        awaiting_status = 0
        end = self.motion_time() + 15
        while (remaining or awaiting_status > self.status_count) and self.motion_time() < end:
            self.checkpoint(control)
            now = monotonic()
            if now - self.status_at > .8:
                self.interrupt_xy(control, remaining)
            if remaining and awaiting_status <= self.status_count and now >= next_status:
                awaiting_status = self.status_count + 1
                self.send("?")
                next_status = now + STATUS_INTERVAL
            if self.responses:
                if self.responses.popleft() == "ok":
                    remaining -= 1
            else:
                self.pump(.012)
        if remaining or awaiting_status > self.status_count:
            raise MachineError("设备未确认所有已发送的笔段。")
        return next_status

    def interrupt_xy(self, control, remaining):
        # Stop adding segments. Account for every outstanding acknowledgement
        # before using the GRBL planner barrier, including on closed paths.
        deadline = monotonic() + 2.5
        while remaining and monotonic() < deadline:
            self.checkpoint(control)
            if self.responses:
                remaining -= int(self.responses.popleft() == "ok")
            else:
                self.pump(.025)
        if remaining:
            raise MachineError("运动回报超时，已发笔段仍有未确认的指令。")
        self.command("G4 P0", control)
        state = self.status(control)
        if (state.state != "Idle" or not state.has_position_reference
                or math.dist(state.position[:2], self.xy_window.points[-1]) > XY_TOLERANCE_MM):
            raise MachineError("运动回报超时，未确认已发笔段的终点。")
        raise PageInterrupted("运动回报超时，本次运动已中断。", state)

    def xy_status(self, control):
        try:
            return self.status(control, timeout=.5)
        except StatusTimeout:
            self.interrupt_xy(control, 0)

    def finish_xy(self, window, feed, control, *, descent_seconds=0.):
        end = self.motion_time() + (window.distance - window.progress) * 60 / feed + 1.5 + descent_seconds
        while self.motion_time() < end:
            self.checkpoint(control)
            status = self.xy_status(control)
            if (window.lowering_from is None and status.state == "Idle"
                    and math.dist(status.position[:2], window.points[-1]) <= XY_TOLERANCE_MM
                    and abs(status.position[2] - window.z) <= Z_TOLERANCE_MM):
                # A closed path may end at its initial coordinate before the
                # first Run report. GRBL's zero dwell is a planner barrier.
                ambiguous_endpoint = (not window.seen_run and window.distance > XY_TOLERANCE_MM and
                                      math.dist(window.points[0], window.points[-1]) <= XY_TOLERANCE_MM)
                if ambiguous_endpoint:
                    self.command("G4 P0", control)
                    sleep(.025)
                    status = self.status(control, timeout=.5)
                    if (status.state != "Idle" or
                            math.dist(status.position[:2], window.points[-1]) > XY_TOLERANCE_MM):
                        raise MachineError("设备到位复核未通过。")
                return status
            sleep(ENDPOINT_POLL)
        self.check_stalled_descent(window, control)
        raise MachineError("设备没有到达已发送行程的终点。")

    def check_stalled_descent(self, window, control):
        if window.lowering_from is not None:
            # Drain acknowledged segments before treating an intermediate height
            # as a stationary, recoverable interruption.
            self.command("G4 P0", control)
            state = self.xy_status(control)
            if window.lowering_from is not None and state.state == "Idle" and state.has_position_reference:
                raise PageInterrupted("设备已停稳，但笔尖未到达指定高度。", state)

    def move_path(self, state, points, area, feed, z, control, *, lower_pen=False, z_feed=None):
        state = self.manual_at_rest(state, control)
        if self.motion_engine is not None:
            return self.motion_engine.travel(self, state, points, area, feed, z, control)
        self.check_page_boundary(state, control)
        if not self.machine_coordinates and len(points) == 1 and z == self.drive.up and not lower_pen:
            return self.raised_path(state, points, area, feed, control)
        start = state.position[:2]
        pending = deque()
        for point in points:
            steps = math.ceil(math.dist(start, point) / (MAX_PENDING_MM / 2))
            pending.extend(machine_point(tuple(a + (b - a) * i / steps for a, b in zip(start, point, strict=True)))
                           for i in range(1, steps + 1))
            start = point
        if lower_pen:
            if z_feed is None:
                z_feed = self.drive.writing_z_feed
            if monotonic() - self.status_at > .5:
                state = self.verify_rest(control, state)
            if not pending:
                self.pen(z, control, z_feed)
                return self.wait_idle(control, z=z, poll=ENDPOINT_POLL, anchor=state)
        # Acknowledge each ink segment while the controller is executing the descent.
        packet_limit = 1 if lower_pen else MAX_PACKET_LINES
        descent_seconds = abs(z - state.position[2]) * 60 / z_feed if lower_pen else 0.
        next_status = monotonic()
        try:
            while pending:
                window = self.xy_window = XYWindow(area, z, [state.position[:2]])
                if lower_pen:
                    window.lowering_from = state.position[2]
                    self.pen(z, control, z_feed)
                    lower_pen = False
                no_progress_until = self.motion_time() + 1.5 + descent_seconds + MAX_PENDING_MM * 60 / feed
                while pending:
                    if self.page_stop_requested(control) or (window.distance and control.pause_at_idle.is_set()):
                        break
                    origin = window.points[-1]
                    distance = window.distance - window.progress
                    targets, lines = [], []
                    size = 0
                    while pending and len(lines) < packet_limit:
                        target = pending[0]
                        segment = math.dist(origin, target)
                        line = self.path_command(target, feed, origin)
                        if distance + segment > MAX_PENDING_MM or size + len(line) + 1 > self.packet_bytes:
                            break
                        targets.append(pending.popleft())
                        lines.append(line)
                        origin = target
                        distance += segment
                        size += len(line) + 1
                    if self.page_stop_requested(control):
                        break
                    if lines:
                        next_status = self.send_xy_packet(targets, lines, control, next_status)
                        no_progress_until = self.motion_time() + 1.5 + descent_seconds + MAX_PENDING_MM * 60 / feed
                    else:
                        end = self.xy_status(control)
                        if end.state == "Idle" and window.lowering_from is None:
                            if math.dist(end.position[:2], origin) > XY_TOLERANCE_MM:
                                raise MachineError("设备已空闲，但没有到达排队行程的终点。")
                            if not window.seen_run and math.dist(window.points[0], origin) <= XY_TOLERANCE_MM:
                                self.finish_xy(window, feed, control)
                            window.progress = window.distance
                        if self.motion_time() >= no_progress_until:
                            self.check_stalled_descent(window, control)
                            raise MachineError("设备未继续沿已发送的轨迹移动。")
                        sleep(.016)
                state = self.finish_xy(window, feed, control, descent_seconds=descent_seconds)
                descent_seconds = 0.
                self.xy_window = None
                self.check_page_boundary(state, control)
                state = self.manual_at_rest(state, control)
            return state
        finally:
            self.xy_window = None

    def raised_path(self, state, points, area, feed, control):
        try:
            for target in points:
                if math.dist(state.position[:2], target) < .0005:
                    continue
                self.xy_window = XYWindow(area, self.drive.up, [state.position[:2]])
                line = self.path_command(target, feed, state.position[:2])
                self.send_xy_packet([target], [line], control, monotonic())
                state = self.finish_xy(self.xy_window, feed, control)
                self.xy_window = None
                state = self.manual_at_rest(state, control)
            return state
        finally:
            self.xy_window = None

    def verify_rest(self, control, expected):
        fresh = self.status(control)
        if (fresh.state != "Idle" or not fresh.position or
                fresh.reference != expected.reference or expected.state != "Idle" or
                math.dist(fresh.position, expected.position) > STATIONARY_TOLERANCE_MM):
            raise MachineError("笔尖未确认停稳，或设备坐标已变化。")
        return fresh

    def change_height(self, state, target, control, *, manual=False, previous_drive=None, feed=None):
        if not math.isfinite(target):
            raise ValueError("请输入有效的 Z 坐标。")
        self.pen(target, control, feed)
        if manual:
            try:
                result = self.wait_idle(control, z=target, manual=True)
            except PenHeightUnconfirmed:
                self.referenced_idle_xy = None
                control.manual_reference_lost = True
                raise
            self.manual_xy(state, result, control)
            return result
        result = self.wait_idle(control, z=target)
        if math.dist(state.position[:2], result.position[:2]) > STATIONARY_TOLERANCE_MM:
            raise MachineError("升降笔过程中 XY 已变化，请重新核对位置。")
        return result

    def manual_xy(self, start, end, control):
        reference = self.referenced_idle_xy
        if (math.dist(start.position[:2], end.position[:2]) > XY_TOLERANCE_MM or
                reference is not None and math.dist(reference, end.position[:2]) > XY_TOLERANCE_MM):
            self.referenced_idle_xy = None
            if control is not None:
                control.manual_reference_lost = True
            if self.trace:
                self.trace.record("位置", f"XY 静止参考失效：原参考 {reference}，开始 {start.position}，结束 {end.position}")

    def manual_at_rest(self, state, control):
        if not control.pause_at_idle.is_set():
            return state
        anchor = state.position[:2]
        original_z = state.position[2]
        state = self.verify_rest(control, state)
        self.phase("paused")
        self.pen_state(state)
        while control.pause_at_idle.is_set():
            self.checkpoint(control)
            target = control.take_height()
            if target is not None:
                with self.trace.paused_pen(target, self.drive.up) if self.trace else nullcontext():
                    state = self.change_height(state, target, control)
                self.pen_state(state)
            if control.stop_requested.wait(.05):
                self.check_page_boundary(state, control)
                raise Stopped("已停止作业。")
            state = self.verify_rest(control, state)
            if math.dist(state.position[:2], anchor) > STATIONARY_TOLERANCE_MM:
                raise MachineError("暂停期间 XY 已变化，请重新核对位置。")
        self.check_page_boundary(state, control)
        self.checkpoint(control)
        # The user explicitly resumed. Restore the interrupted path's pen height
        # at the verified stationary XY before admitting further segments.
        if abs(state.position[2] - original_z) > Z_TOLERANCE_MM:
            state = self.change_height(state, original_z, control)
        self.phase("running")
        return state

    def park_interrupted_page(self, anchor, control, area, dock, feed):
        self.referenced_idle_xy = anchor.position[:2]
        state = self.set_pen(False, area, control, manual=False)
        if dock is None or not state.has_position_reference or (area is not None and not (
                area.contains(state.position[:2]) and area.contains(dock))):
            return state, False
        # Only the verified path below is a return. A fault may end at the pen lift.
        control.recovery_docking = True
        self.phase("running")
        state = self.move_path(state, (machine_point(dock),), area, feed, self.drive.up, control)
        state = self.verify_rest(control, state)
        if math.dist(state.position[:2], dock) > XY_TOLERANCE_MM:
            raise MachineError("未确认到达停靠点。")
        self.referenced_idle_xy = state.position[:2]
        return state, True

    def enter_motion(self, control, *, anchor=None, z_feed=None, direct_commands=False):
        self.motion_active = True
        self.phase("running")
        if self.motion_engine is None or direct_commands:
            self.command("G21 G90 G94", control)
        self.pen(self.drive.up, control, z_feed)
        return self.wait_idle(control, z=self.drive.up, anchor=anchor)

    def check_xy_feed(self, feed):
        validate_feed(feed)
        limit = self.max_xy_feed or DEFAULT_WRITE_FEED
        if feed > limit:
            raise ValueError(f"XY 运动速度超过本次连接可用上限 {limit} mm/min。")

    def pressure_segment(self, state, point, z, area, feed, z_feed, control):
        start = state.position
        start_xy = start[:2]
        distance = math.dist(start_xy, point)
        rise = abs(z - start[2])
        length = math.hypot(distance, rise)
        if length < .0005:
            return state
        # A combined feed applies to the XYZ vector. Bound both its components
        # by the same independently configured feed limits used elsewhere.
        seconds = max(distance / feed, rise / z_feed) * 60
        vector_feed = max(1., math.floor(60 * length / seconds))
        relative = self.machine_coordinates
        target = tuple(a - b for a, b in zip(point, start_xy)) if relative else point
        line = self.xy_command(target, vector_feed, relative=relative, z=z - start[2] if relative else z)
        window = self.xy_window = XYWindow(area, z, [start_xy], ramp_from=start[2])
        window.arm((point,))
        try:
            self.command(line, control)
            if distance <= XY_TOLERANCE_MM and rise <= Z_TOLERANCE_MM:
                self.command("G4 P0", control)
            state = self.finish_xy(window, vector_feed, control, descent_seconds=seconds)
        finally:
            self.xy_window = None
        self.check_page_boundary(state, control)
        return self.manual_at_rest(state, control)

    def write_pressure_stroke(self, state, stroke, heights, area, feed, z_feed, control, default):
        first = heights[0] if heights else default
        state = self.manual_at_rest(state, control)
        self.check_page_boundary(state, control)
        self.pen(first, control, z_feed)
        initial = self.wait_idle(control, z=first, poll=ENDPOINT_POLL, anchor=state)
        if math.dist(initial.position[:2], state.position[:2]) > XY_TOLERANCE_MM:
            raise MachineError("落笔时 XY 已变化，请重新核对位置。")
        state = initial
        if not heights or all(z == first for z in heights):
            return self.move_path(state, stroke.points[1:], area, feed, first, control)

        points = stroke.points
        for index, (point, target_z) in enumerate(zip(points[1:], heights[1:], strict=True), 1):
            start_xy, start_z = points[index - 1], heights[index - 1]
            steps = max(1, math.ceil(math.dist(start_xy, point) / (MAX_PENDING_MM / 2)))
            for step in range(1, steps + 1):
                self.check_page_boundary(state, control)
                fraction = step / steps
                target = machine_point(tuple(a + (b - a) * fraction for a, b in zip(start_xy, point)))
                if area is not None:
                    area.require(target, "压力映射笔段")
                z = round(start_z + (target_z - start_z) * fraction, COORDINATE_DECIMALS)
                state = self.pressure_segment(state, target, z, area, feed, z_feed, control)
        return state

    def run_page(self, page: MachinePage, area: WorkArea | None, control: MotionControl, *,
                 dry_run=False, feed=DEFAULT_WRITE_FEED, state=None,
                 height=None, start=0, journal=None, z_feed=None, pressure=None):
        self.check_xy_feed(feed)
        if z_feed is None:
            z_feed = self.drive.writing_z_feed
        validate_z_feed(z_feed)
        height = self.drive.default if height is None else height
        if not self.drive.accepts_down(height) or not 0 <= start <= len(page.strokes):
            raise ValueError('笔高或续写笔序无效。')
        pressure = None if dry_run else pressure
        if pressure is not None:
            pressure.validate(self.drive)
        if state is None:
            state = self.require_idle(control, for_motion=True)
        self.check_page_boundary(state, control)
        page.check(area, state.position[:2], dry_run=dry_run, start_index=start)
        state = self.enter_motion(control, anchor=state, z_feed=z_feed, direct_commands=pressure is not None)
        total = len(page.strokes)
        for number, stroke in enumerate(page.strokes[start:], start + 1):
            state = self.move_path(state, stroke.points[:1], area, feed, self.drive.up, control)
            if not dry_run and journal is not None:
                save_stroke_progress(journal, number, True, state, control)
            if pressure is None:
                state = self.move_path(state, stroke.points[1:], area, feed,
                                       self.drive.up if dry_run else height, control,
                                       lower_pen=not dry_run, z_feed=z_feed)
            else:
                state = self.write_pressure_stroke(state, stroke, pressure.for_stroke(stroke),
                                                   area, feed, z_feed, control, height)
            if not dry_run:
                self.check_page_boundary(state, control)
                self.pen(self.drive.up, control, z_feed)
                state = self.wait_idle(control, z=self.drive.up, poll=ENDPOINT_POLL, anchor=state)
                if journal is not None:
                    save_stroke_progress(journal, number, False, state, control)
            self.progress(number, total)
            self.check_page_boundary(state, control)
            if not dry_run and number < total and control.finish_stroke.is_set():
                self.motion_active = False
                control.interrupted_cleanly = True
                return state
        self.check_page_boundary(state, control)
        self.pen(self.drive.up, control, z_feed)
        state = self.wait_idle(control, z=self.drive.up, anchor=state)
        self.check_page_boundary(state, control)
        return state

    def setup_xy(self, offset, area, control):
        state = self.require_idle(control, for_motion=True)
        start = state.position[:2]
        end = machine_point(tuple(a + b for a, b in zip(start, offset, strict=True)))
        if area:
            area.require(start, '方向核对起点')
            area.require(end, '方向核对终点')
        if self.motion_engine is None:
            self.command('G21 G90 G94', control)
        self.motion_active = True
        return self.move_path(state, (end,), area, 300, state.position[2], control)

    def trial_axes(self, axes, area, feed, control, *, confirmed_area=None, pen_move=None, height=None, z_feed=None):
        self.check_xy_feed(feed)
        height = self.drive.default if height is None else height
        z_feed = self.drive.writing_z_feed if z_feed is None else z_feed
        validate_z_feed(z_feed)
        if not self.drive.accepts_down(height):
            raise ValueError("试画落笔高度无效。")

        origin = self.require_idle(control, for_motion=True)
        if not origin.has_position_reference:
            raise ValueError("试画前需要确认设备的坐标基准。")
        page = axis_trial(axes.register((0, 0), origin.position[:2]))
        page.check(area, origin.position[:2])
        if confirmed_area is not None and confirmed_area != area:
            page.check(confirmed_area, origin.position[:2])
        area = confirmed_area or area

        def confirm(state, point, z):
            state = self.verify_rest(control, state)
            if (state.reference != origin.reference or math.dist(state.position[:2], point) > XY_TOLERANCE_MM
                    or abs(state.position[2] - z) > Z_TOLERANCE_MM):
                raise MachineError("试画未确认笔尖到位，或设备工作坐标已变化。")
            if self.referenced_idle_xy is not None:
                self.referenced_idle_xy = state.position[:2]
            return state

        def pen_at(state, point, z):
            self.checkpoint(control)
            if pen_move is None:
                state = self.change_height(state, z, control, feed=z_feed)
            else:
                state = pen_move(self, control, z, z_feed, initial=state)
            return confirm(state, point, z)

        if self.motion_engine is None:
            self.command("G21 G90 G94", control)
        self.motion_active = True
        self.phase("running")
        state = origin
        up = self.drive.up
        if abs(state.position[2] - up) > Z_TOLERANCE_MM:
            state = pen_at(state, origin.position[:2], up)
        for number, stroke in enumerate(page.strokes, 1):
            start, *points = stroke.points
            state = self.move_path(state, (start,), area, feed, up, control)
            state = confirm(state, start, up)
            state = pen_at(state, start, height)
            # Confirm each leg before admitting the next. At the shared origin
            # we stop in XY and keep the same Z, so the two axes form one stroke.
            for point in points:
                state = self.move_path(state, (point,), area, feed, height, control)
                state = confirm(state, point, height)
            state = pen_at(state, points[-1], up)
            self.progress(number, len(page.strokes))
        return state

    def jog(self, offset: Point, area: WorkArea | None, control: MotionControl, *,
            feed=DEFAULT_WRITE_FEED, require_bounds=False):
        state = self.require_idle(control, for_motion=True)
        start = state.position[:2]
        end = machine_point(tuple(a + b for a, b in zip(start, offset, strict=True)))
        if require_bounds and area is None:
            raise ValueError("此步长需要已确认的工作范围。")
        return self.move_from(state, end, area, control, feed=feed)

    def move_to(self, target: Point, area: WorkArea | None, control: MotionControl, *, feed=DEFAULT_WRITE_FEED):
        state = self.require_idle(control, for_motion=True)
        return self.move_from(state, machine_point(target), area, control, feed=feed)

    def move_from(self, state, end, area, control, *, feed):
        self.check_xy_feed(feed)
        start = state.position[:2]
        if area is not None:
            area.require(start, "当前笔尖位置")
            area.require(end, "点动终点")
        if abs(state.position[2] - self.drive.up) > Z_TOLERANCE_MM:
            anchor = state
            state = self.enter_motion(control, anchor=anchor)
            if state.reference != anchor.reference or math.dist(start, state.position[:2]) > XY_TOLERANCE_MM:
                raise MachineError("抬笔后起点坐标或工作偏置变化，运动已停止。")
        else:
            self.motion_active = True
            self.phase("running")
            if self.motion_engine is None:
                self.command("G21 G90 G94", control)
        return self.move_path(state, (end,), area, feed, self.drive.up, control)

    def set_pen(self, down: bool, area: WorkArea | None, control: MotionControl, *, height=None, manual=True, previous_drive=None, feed=None):
        height = self.drive.default if height is None else height
        if not math.isfinite(height):
            raise ValueError('请输入有效的 Z 坐标。')
        state = self.require_idle(control, for_motion=not manual, check_reference=not manual)
        if manual:
            self.manual_xy(state, state, control)
        if not manual and down and area is not None:
            area.require(state.position[:2], "落笔位置")
        self.motion_active = True
        self.phase("running")
        height = height if down else self.drive.up
        if self.motion_engine is None:
            self.command("G21 G90 G94", control)
        result = self.change_height(state, height, control, manual=manual, previous_drive=previous_drive, feed=feed)
        return result

    def touch(self, area: WorkArea | None, control: MotionControl):
        state = self.require_idle(control, for_motion=True)
        if area is not None:
            area.require(state.position[:2], "试触纸位置")
        self.enter_motion(control)
        self.pen(self.drive.default, control)
        if self.motion_engine is None and not self.machine_coordinates:
            self.command("G4 P0.3", control)
        else:
            self.wait_idle(control, z=self.drive.default)
            control.stop_requested.wait(.3)
            self.checkpoint(control)
        self.pen(self.drive.up, control)
        return self.wait_idle(control, z=self.drive.up)

    def abort(self):
        # Try a controlled halt before clearing queued moves. Position is
        # considered untrusted after reset, even if the controller reports Idle.
        self.motion_active = False
        if self.motion_engine is not None:
            return self.motion_engine.abort_motion(self)
        try:
            self.send("!")
            deadline = monotonic() + 1.2
            while monotonic() < deadline:
                try:
                    status = self.status(timeout=.25)
                    if status.state in {"Idle", "Hold:0", "Alarm"}:
                        return status
                except MachineError:
                    pass
        finally:
            self.send("\x18")
