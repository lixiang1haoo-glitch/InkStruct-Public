"""OpenInk's synchronous GRBL worker borrows the active Qt serial connection."""
import ctypes
import json
import sys
from functools import cache
from math import ceil, dist
from pathlib import Path
from time import monotonic, sleep

from .grbl import (
    RAISED_SEGMENT_MM, STATIONARY_TOLERANCE_MM, CommandRejected, MachineError,
    PenHeightUnconfirmed, PageInterrupted, PageStopped, Stopped,
    decode_status, machine_point, retry_progress,
)

_CALLBACK = ctypes.CFUNCTYPE(ctypes.c_ssize_t, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_size_t)


@cache
def _library():
    name = "inkstruct_openink.dll"
    if getattr(sys, "frozen", False):
        path = Path(sys._MEIPASS) / "inkstruct" / "plotter" / name
    else:
        root = Path(__file__).resolve().parents[3]
        path = root / "native" / "openink-control" / "target" / "release" / name
    dll = ctypes.CDLL(str(path))
    run = dll.openink_run
    run.argtypes = (ctypes.c_char_p, ctypes.c_size_t, _CALLBACK)
    run.restype = ctypes.c_int
    clear = dll.openink_clear_queue
    clear.argtypes = (_CALLBACK,)
    clear.restype = ctypes.c_int
    pen = dll.openink_pen
    pen.argtypes = (ctypes.c_double, ctypes.c_double, _CALLBACK)
    pen.restype = ctypes.c_int
    travel = dll.openink_travel
    travel.argtypes = (ctypes.c_char_p, ctypes.c_size_t, _CALLBACK)
    travel.restype = ctypes.c_int
    for function in (dll.openink_unit_probe, dll.openink_abort_motion):
        function.argtypes = (_CALLBACK,)
        function.restype = ctypes.c_int
    dll.openink_idle_delay.argtypes = (ctypes.c_uint8, _CALLBACK)
    dll.openink_idle_delay.restype = ctypes.c_int
    return dll


def _worker():
    return _library().openink_run


class SerialJob:
    def __init__(self, link, control, page, start, journal):
        self.link = link
        self.control = control
        self.page = page
        self.start = self.done = self.possible = start
        self.journal = journal
        self.rx = bytearray()
        self.expected_reset = False
        self.terminal = ""
        self.error = None
        self.paused = self.stopping = False
        self.probe_observer = None

    def action(self):
        if self.terminal:
            return -1
        if self.stopping:
            return 0
        if (self.error and not isinstance(self.error, PageInterrupted)) or self.control.stop_requested.is_set():
            self.stopping = True
            return 1
        wanted = self.control.pause_requested.is_set()
        if wanted != self.paused:
            if not wanted and self.link.last_status.state not in ("Hold:0", "Idle"):
                return 0
            self.paused = wanted
            self.link.phase("pausing" if wanted else "running")
            return 2 if wanted else 3
        if self.control.finish_stroke.is_set() or self.control.pause_at_idle.is_set():
            return 4
        return 0

    def read(self, address, capacity):
        link = self.link
        if not self.rx:
            line = link.serial.readline(.002)
            while line is not None:
                if line:
                    self.receive_line(line)
                if len(self.rx) >= capacity or not getattr(link.serial, "buffer", b""):
                    break
                line = link.serial.readline(0)
        n = min(capacity, len(self.rx))
        ctypes.memmove(address, bytes(self.rx[:n]), n)
        del self.rx[:n]
        return n

    def receive_line(self, line):
        link = self.link
        if link.trace and not getattr(link.serial, "trace_raw", False):
            link.trace.record("RX", line)
        if line.startswith("<"):
            status = decode_status(line, link.native_offset, last_axis=link.drive.last_axis)
            link.native_status = status
            if self.probe_observer is not None and status.position is not None:
                self.probe_observer(status.position)
            link.native_offset = status.offset
            state = status.in_millimetres(link.mm_per_report_unit)
            link.last_status = state
            link.status_count += 1
            link.status_at = monotonic()
            link.recent_reports.append(line[:512])
            if link.preview_observer:
                link.preview_observer(state)
            # The native parser accepts three millimetre axes. Preserve the GRBL state
            # and normalize the representation already measured in this device profile.
            fields = [state.state]
            for key, values in (("WPos", state.position), ("WCO", state.offset if "|WCO:" in line else None)):
                if values is not None:
                    fields.append(key + ":" + ",".join(map(str, values)))
            line = "<" + "|".join(fields) + ">"
        elif self.stopping and line.lower().startswith("alarm:"):
            raise MachineError(f"停止期间设备报告 {line}。")
        elif line.startswith("Grbl "):
            if link.preview_observer:
                link.preview_observer(None)
                link.preview_observer = None
            if not self.expected_reset:
                raise MachineError("设备意外复位，请核对笔尖与停靠点。")
            self.expected_reset = False
            link.saw_reset = True
            link.native_offset = None
        self.rx.extend((line + "\n").encode("ascii", errors="replace"))

    def event(self, name, payload):
        if name == "started":
            self.link.motion_active = True
            self.link.phase("running")
        elif name == "before_stroke":
            self.possible = self.start + payload + 1
            if self.journal and self.error is None:
                retry_progress(lambda: self.journal.save_range(self.done, self.possible),
                               self.possible, self.link.last_status, self.control)
        elif name == "stroke":
            self.done = self.start + payload + 1
            if self.journal and not self.error:
                retry_progress(lambda: self.journal.save_range(self.done, self.possible),
                               self.done, self.link.last_status, self.control)
            self.link.progress(self.done, len(self.page.strokes))
        elif name == "status" and self.paused and payload["state"] in ("Hold:0", "Idle"):
            self.link.phase("paused")
        elif name in ("completed", "stopped", "error", "rejected"):
            self.terminal = name
            if name in ("completed", "stopped"):
                self.link.openink_queue_unresolved = False
            if name in ("error", "rejected") and self.error is None:
                self.error = (ValueError if name == "rejected" else MachineError)(str(payload))

    def callback(self, op, address, size):
        try:
            if op == 0:
                return self.read(address, size)
            if op == 1:
                line = ctypes.string_at(address, size).decode("ascii")
                if line == "\x18":
                    self.expected_reset = True
                self.link.send(line)
                if line == "!":
                    self.link.openink_queue_unresolved = True
                return size
            if op == 2:
                return self.action()
            if op == 5:
                return int(self.control.park_on_stop)
            if op == 4:
                if self.control.stop_requested.is_set() or (self.error and not isinstance(self.error, PageInterrupted)):
                    return 2
                return int(isinstance(self.error, PageInterrupted))
            self.event(*json.loads(ctypes.string_at(address, size)))
            return 0
        except Exception as error:
            # ctypes cannot propagate an exception through Rust. Return I/O failure or
            # request a controlled stop at the next iteration before accepting more work.
            if self.error is None:
                self.error = error
            return -1

    def run(self, state, feed, height, z_feed, dry_run):
        if state.offset is None:
            raise ValueError("尚未取得设备工作偏置，请重新读取状态。")
        job = dict(feed=feed, travel_feed=feed, z_feed=z_feed, z_down=height, document=dict(
            name="", width_mm=0, height_mm=0,
            strokes=[[dict(x=x, y=-y) for x, y in stroke.points]
                     for stroke in self.page.strokes[self.start:]]))
        request = json.dumps(dict(status=dict(state=state.state, position=state.position, wco=state.offset),
                                  job=job, up=self.link.drive.up, dry=dry_run), allow_nan=False).encode()
        worker = _worker()
        code = worker(request, len(request), _CALLBACK(self.callback))
        self.link.motion_active = False
        if (self.terminal == "stopped" and self.control.park_on_stop
                and (self.error is None or isinstance(self.error, Stopped))):
            stopped = self.link.last_status
            if stopped.state != "Idle" or stopped.position is None or stopped.offset != state.offset:
                raise MachineError("停止后工作坐标已变化，请恢复停靠点。")
            raise PageStopped("作业已停止。", stopped)
        if self.error:
            if isinstance(self.error, PageInterrupted):
                if self.terminal == "completed" and not self.control.stop_requested.is_set():
                    raise PageInterrupted(str(self.error), self.link.last_status) from self.error
                raise MachineError(str(self.error) + " 当前运动状态需重新核对。") from self.error
            raise self.error
        if self.terminal == "stopped":
            raise Stopped("已停止书写并清除控制器队列，请核对纸面和设备位置。")
        if code or self.terminal != "completed":
            raise MachineError(f"OpenInk 控制器未确认书写结束（{code}）。")
        return self.link.last_status


def stopped_pause_position(link, state):
    # The native writer drained the queue before handing off to the paused UI.
    deadline = monotonic() + 5.
    while monotonic() < deadline:
        fresh = link.status()
        if (fresh.state not in {"Run", "Idle"} or fresh.position is None
                or dist(fresh.position[:2], state.position[:2]) > STATIONARY_TOLERANCE_MM
                or fresh.offset != state.offset):
            raise MachineError("暂停期间设备坐标已变化，请恢复停靠点。")
        if fresh.state == "Idle":
            return fresh
        sleep(.05)
    raise MachineError("停止后未确认原地升降笔已结束。")


def write_page(link, page, area, control, *, feed, start=0, height=None, z_feed=None, journal=None, dry_run=False):
    link.check_xy_feed(feed)
    height = link.drive.default if height is None else height
    z_feed = link.drive.writing_z_feed if z_feed is None else z_feed
    # Before admission there is no job queue to clear.
    try:
        state = link.require_idle(control)
    except Stopped:
        if not control.park_on_stop:
            raise
        state = link.require_idle()
        raise PageStopped("作业已停止。", state)
    page.check(area, state.position[:2])
    while start < len(page.strokes):
        task = SerialJob(link, control, page, start, journal)
        state = task.run(state, feed, height, z_feed, dry_run)
        if task.done <= start:
            raise MachineError("控制器未确认本次提交的笔迹。")
        start = task.done
        # Close the manual-pause admission gate in this same exception scope
        # so a last-moment pause/stop cannot escape to generic fault handling.
        final_batch = start == len(page.strokes) or control.finish_stroke.is_set()
        while True:
            try:
                state = link.manual_at_rest(state, control)
            except Stopped:
                if not control.park_on_stop:
                    raise
                raise PageStopped("作业已停止。", stopped_pause_position(link, state))
            if control.park_on_stop and control.stop_requested.is_set():
                raise PageStopped("作业已停止。", state)
            if not final_batch or control.finish_unless_paused():
                break
        if start < len(page.strokes) and control.finish_stroke.is_set():
            control.interrupted_cleanly = True
            break
    return state

def clear_retained_queue(link, control):
    session = SerialJob(link, control, None, 0, None)
    code = _library().openink_clear_queue(_CALLBACK(session.callback))
    if session.error is not None:
        raise session.error
    if code:
        raise MachineError("未确认控制器旧队列已清除。")
    link.openink_queue_unresolved = False

def _manual_command(link, control, function, *arguments, probe_observer=None):
    session = SerialJob(link, control, None, 0, None)
    session.probe_observer = probe_observer

    def transfer(operation, pointer, size):
        if control is not None and control.stop_requested.is_set() and operation in (0, 1):
            session.error = Stopped("已停止设备运动。")
            return -1
        return session.callback(operation, pointer, size)

    code = function(*arguments, _CALLBACK(transfer))
    if session.error is not None:
        if probe_observer is not None and "error:" in str(session.error):
            raise CommandRejected(str(session.error)) from session.error
        raise session.error
    if code:
        raise MachineError(f"OpenInk 未确认设备操作完成（{code}）。")
    return link.last_status


def travel(link, state, points, area, feed, z, control, *, segment_travel=True):
    points = tuple(points)
    if link.segment_unbounded_travel and segment_travel and area is None and z == link.drive.up:
        for end in points:
            start = state.position[:2]
            count = ceil(dist(start, end) / RAISED_SEGMENT_MM)
            for index in range(1, count + 1):
                target = machine_point(tuple(a + (b - a) * index / count
                                             for a, b in zip(start, end, strict=True)))
                state = _travel(link, state, (target,), None, feed, z, control)
                state = link.manual_at_rest(state, control)
        return state
    if not points:
        return state
    return _travel(link, state, points, area, feed, z, control)


def _travel(link, state, points, area, feed, z, control):
    bounds = [area.left, area.top, area.right, area.bottom] if area is not None else None
    body = json.dumps({"status": {"state": state.state, "position": state.position, "wco": state.offset},
                       "points": points, "feed": feed, "z": z, "area": bounds}, allow_nan=False).encode()
    link.motion_active = True
    return _manual_command(link, control, _library().openink_travel, body, len(body))


def unit_probe(link, control, observe):
    _manual_command(link, control, _library().openink_unit_probe, probe_observer=observe)


def abort_motion(link):
    _manual_command(link, None, _library().openink_abort_motion)
    link.openink_queue_unresolved = False


def write_idle_delay(link, control, value):
    _manual_command(link, control, _library().openink_idle_delay, value)


def send_pen(link, control, target, feed):
    link.motion_active = True
    _manual_command(link, control, _library().openink_pen, target, feed)


def manual_pen(link, control, target, feed, *, initial=None):
    if initial is None:
        initial = link.require_idle(control, check_reference=False)
    link.manual_xy(initial, initial, control)
    send_pen(link, control, target, feed)
    try:
        actual = link.wait_idle(control, z=target, manual=True)
    except PenHeightUnconfirmed:
        control.manual_reference_lost = True
        link.referenced_idle_xy = None
        raise
    link.manual_xy(initial, actual, control)
    return actual
