"""Late GRBL welcome messages during read-only negotiation."""
from time import monotonic, sleep

import pytest
from PySide6 import QtWidgets

from inkstruct.editor.machine_panel import MachinePanel
from inkstruct.plotter import grbl
from inkstruct.plotter.communication import CommunicationLog
from inkstruct.plotter.grbl import ControlEvidence, GrblLink, MachineError, MotionControl
from inkstruct.plotter.profiles import DeviceProfile
from inkstruct.plotter.qt_connection import N1Worker
from test_plotter_machine import MachinePositionGrbl, SimulatedGrbl


WELCOME = "Grbl 1.1f ['$' for help]"
READ_ONLY = {b"?", b"$$\n", b"$I\n"}


class LateWelcome(SimulatedGrbl):
    def __init__(self, *, repeat=False, offset=True):
        super().__init__()
        self.repeat = repeat
        self.offset = offset
        self.polls = 0
        self.report = self.status_report

    def status_report(self, state, _coords):
        self.polls += 1
        if self.polls == 7 or (self.repeat and self.polls == 8):
            return WELCOME
        if self.polls < 7 or not self.offset:
            return f"<{state}|MPos:0.000,0.000,0.000|FS:0,0>"
        return f"<{state}|MPos:11,22,33|FS:0,0|WCO:1,2,3>"


class KenjoyConnectionReplay(MachinePositionGrbl):
    supports_kenjoy_lines = True

    def __init__(self, *, needs_reset=False, stays_unstable=False):
        super().__init__()
        self.needs_reset = needs_reset
        self.stays_unstable = stays_unstable
        self.line_changes = 0
        self.resets = 0
        self.events = []

    def set_kenjoy_lines(self):
        self.events.append("DTR/RTS")
        self.line_changes += 1
        # The line transition can leave startup output in the serial buffer.
        self.responses.extend([WELCOME, "ok"])

    def write_line(self, data):
        self.events.append(data)
        if data == b"$$\n" and (self.stays_unstable or (self.needs_reset and not self.resets)):
            self.commands.append(data)
            # A welcome from the next boot invalidates an incomplete reply.
            self.responses.extend(["$1=25", WELCOME])
            return
        if data == b"\x18":
            self.resets += 1
        super().write_line(data)


@pytest.fixture
def quick_kenjoy(monkeypatch):
    monkeypatch.setattr(grbl, "KENJOY_STABLE_SECONDS", .05)
    monkeypatch.setattr(grbl, "KENJOY_QUERY_TIMEOUT", .3)


@pytest.mark.parametrize("needs_reset", [False, True])
def test_kenjoy_prefers_read_only_and_falls_back_once_on_first_open(quick_kenjoy, needs_reset):
    serial = KenjoyConnectionReplay(needs_reset=needs_reset)
    serial.responses.extend([WELCOME, WELCOME])
    link = GrblLink(serial)
    state = link.connect(commissioning=True, confirm_stable=True, allow_kenjoy_reset=True)
    assert state.reference == ("machine", None) and link.stable_on_connect and not serial.closed
    assert serial.line_changes == 1 and serial.resets == int(needs_reset)
    assert serial.events.index(b"$I\n") < serial.events.index("DTR/RTS") < serial.events.index(b"$$\n")
    if needs_reset:
        before = serial.events[:serial.events.index(b"\x18")]
        assert before.count(b"$$\n") == 2 and before[-2:] == [b"?", b"?"]
        assert serial.commands[serial.commands.index(b"\x18") + 1] == b"$$\n"
    assert set(serial.commands) <= READ_ONLY | {b"\x18"} and serial.motion == []


@pytest.mark.parametrize("new_port,established", [(False, False), (True, True)])
def test_kenjoy_recovery_and_calibrated_profiles_do_not_reset(quick_kenjoy, new_port, established):
    serial = KenjoyConnectionReplay(needs_reset=True)
    link = GrblLink(serial)
    evidence = ControlEvidence(serial.firmware, 1., 1., link.drive, "machine") if established else None
    with pytest.raises(MachineError, match="连续启动"):
        link.connect(evidence, commissioning=True, new_port=new_port, allow_kenjoy_reset=True)
    assert serial.line_changes == int(new_port) and serial.resets == 0 and not serial.closed


def test_kenjoy_persistent_restart_after_reset_fails_without_a_second_reset(quick_kenjoy):
    serial = KenjoyConnectionReplay(stays_unstable=True)
    with pytest.raises(MachineError, match="初次握手后仍未稳定"):
        GrblLink(serial).connect(commissioning=True, allow_kenjoy_reset=True)
    assert serial.resets == 1 and set(serial.commands) <= READ_ONLY | {b"\x18"} and not serial.closed


@pytest.mark.parametrize("report", ["<Jog|MPos:0,0,0>", "ALARM:1"])
def test_kenjoy_does_not_reset_with_queued_motion_or_alarm(quick_kenjoy, report):
    serial = KenjoyConnectionReplay(needs_reset=True)

    def pending_report(data):
        if data == b"?" and serial.commands.count(b"?") == 4:
            serial.responses.append(report)

    serial.on_write = pending_report
    with pytest.raises(MachineError, match="尚未稳定|ALARM:1"):
        GrblLink(serial).connect(commissioning=True, allow_kenjoy_reset=True)
    assert serial.resets == 0 and set(serial.commands) <= READ_ONLY and not serial.closed


def test_kenjoy_startup_during_idle_verification_retries_before_reset(quick_kenjoy):
    serial = KenjoyConnectionReplay()
    idle_checks = 0

    def inject_during_second_poll(data):
        nonlocal idle_checks
        if data == b"$$\n":
            idle_checks = 0
        if data == b"?" and b"$$\n" in serial.commands and not serial.resets:
            idle_checks += 1
            if idle_checks == 2 and serial.commands.count(b"$$\n") <= 2:
                serial.responses.appendleft(WELCOME)

    serial.on_write = inject_during_second_poll
    assert GrblLink(serial).connect(commissioning=True, allow_kenjoy_reset=True).coordinate_space == "machine"
    assert serial.resets == 1 and serial.commands.count(b"$$\n") == 3


def test_ch340_with_a_different_firmware_keeps_normal_control_lines(quick_kenjoy, monkeypatch):
    monkeypatch.setattr(grbl, "WCO_WAIT_SECONDS", .05)
    serial = KenjoyConnectionReplay()
    serial.firmware = "[VER:1.1h:]"
    assert GrblLink(serial).connect(allow_kenjoy_reset=True).coordinate_space == "machine"
    assert serial.line_changes == serial.resets == 0
    assert set(serial.commands) <= READ_ONLY


def test_late_welcome_after_six_idle_reports_recovers_in_one_open_port():
    serial = LateWelcome()
    trace, messages = CommunicationLog(), []
    link = GrblLink(serial, trace=trace)
    status = link.connect(confirm_stable=True, notice=messages.append)
    assert status.position == (10, 20, 30) and status.offset == (1, 2, 3)
    assert link.stable_on_connect and link.saw_reset and not serial.closed
    assert serial.commands[:8] == [b"?"] * 8 and set(serial.commands) == READ_ONLY
    assert serial.commands.count(b"$$\n") == serial.commands.count(b"$I\n") == 1
    assert any("设备启动提示" in message for message in messages)
    log = trace.render()
    assert "已有状态=True" in log and "已有工作坐标=False" in log
    assert "第 2 轮" in log and "握手完成" in log


def test_startup_welcome_before_first_status_uses_normal_handshake():
    serial = SimulatedGrbl()
    serial.responses.append(WELCOME)
    trace = CommunicationLog()
    link = GrblLink(serial, trace=trace)
    assert link.connect().position == (0, 0, 0)
    assert link.saw_reset and "第 2 轮" not in trace.render()
    assert set(serial.commands) == READ_ONLY


def test_welcome_during_final_idle_discards_previous_offset_and_queries_again():
    class FinalWelcome(SimulatedGrbl):
        def __init__(self):
            super().__init__()
            self.polls = 0
            self.report = self.status_report

        def status_report(self, state, _coords):
            self.polls += 1
            if self.polls <= 2:
                return f"<{state}|WPos:9,8,7|WCO:6,5,4>"
            if self.polls == 3:
                return WELCOME
            if self.polls == 4:
                return f"<{state}|MPos:11,22,33>"
            return f"<{state}|MPos:11,22,33|WCO:1,2,3>"

    serial = FinalWelcome()
    status = GrblLink(serial).connect(confirm_stable=True)
    assert status.position == (10, 20, 30) and status.offset == (1, 2, 3)
    assert serial.commands == [b"?", b"$$\n", b"$I\n", b"?", b"?",
                               b"?", b"?", b"$$\n", b"$I\n", b"?", b"?"]


def test_repeated_welcome_exits_before_reading_settings_or_sending_motion():
    serial, trace = LateWelcome(repeat=True), CommunicationLog()
    with pytest.raises(MachineError, match="再次收到设备启动提示"):
        GrblLink(serial, trace=trace).connect()
    assert serial.commands == [b"?"] * 8 and not serial.closed
    assert "重复=True" in trace.render() and "握手失败" in trace.render()


def test_recovery_shares_total_timeout_and_reports_missing_work_coordinates(monkeypatch):
    monkeypatch.setattr(grbl, "CONNECT_TIMEOUT", 1.0)
    serial, trace = LateWelcome(offset=False), CommunicationLog()
    began = monotonic()
    with pytest.raises(MachineError, match="连接超时.*工作坐标"):
        GrblLink(serial, trace=trace).connect()
    assert monotonic() - began < 1.5
    assert serial.polls > 7 and set(serial.commands) == {b"?"}
    assert "第 2 轮" in trace.render() and "偏置" in trace.render()


def test_mpos_only_recovers_after_late_welcome_without_assuming_offset(monkeypatch):
    monkeypatch.setattr(grbl, "WCO_WAIT_SECONDS", .12)
    serial = MachinePositionGrbl()
    serial.position[:] = (-23.5, 31., 7.25)
    # A different simulated firmware name exercises capability-based detection.
    serial.firmware = "[VER:1.1h:]"
    first = True
    def report(state, coords):
        nonlocal first
        if b"$I\n" in serial.commands and first:
            first = False
            return WELCOME
        return f"<{state}|MPos:{coords}|FS:0,0>"

    serial.report = report
    link = GrblLink(serial)
    previous_work = ControlEvidence(serial.firmware, 1., 1., link.drive)
    result = link.connect(previous_work, confirm_stable=True)
    assert result.position == (-23.5, 31., 7.25)
    assert result.reference == ("machine", None)
    assert result.has_position_reference and link.stable_on_connect and link.saw_reset
    assert not link.control_verified and not serial.closed
    assert set(serial.commands) == READ_ONLY
    assert serial.commands.count(b"$I\n") == 2

    # Later WCO is irrelevant to relative moves in this session. Losing
    # MPos, receiving a reset, or a real alarm still aborts the request.
    serial.responses.append("<Idle|MPos:-23.5,31,7.25|WCO:100,200,9>")
    link.pump()
    assert link.last_status.position == result.position and link.last_status.offset is None
    for packet, reason in (
        ("<Idle|WPos:0,0,0|WCO:100,200,9>", "没有|未返回"),
        ("ALARM:1", "ALARM:1"),
        (WELCOME, "已复位"),
    ):
        serial.responses.append(packet)
        with pytest.raises(MachineError, match=reason):
            link.pump()
    assert set(serial.commands) == READ_ONLY


@pytest.mark.parametrize("replies,reason", [
    (["<Idle|FS:0,0>"], "坐标"),
    (["<Idle|MPos:1,2>"], "Z 轴"),
    (["<Idle|MPos:1,2,nan>"], "有限数值"),
])
def test_missing_or_invalid_mpos_never_unlocks_motion(replies, reason, monkeypatch):
    monkeypatch.setattr(grbl, "CONNECT_TIMEOUT", .2)
    serial = MachinePositionGrbl()
    serial.report = lambda *args: replies[0]
    with pytest.raises(MachineError, match=reason):
        GrblLink(serial).connect()
    assert set(serial.commands) == {b"?"}


def test_welcome_during_motion_is_still_a_fault():
    serial, trace = SimulatedGrbl(), CommunicationLog()
    link = GrblLink(serial, trace=trace)
    link.connect()
    commands_after_connect = list(serial.commands)
    link.motion_active = True
    serial.responses.append(WELCOME)
    with pytest.raises(MachineError, match="已复位"):
        link.pump()
    assert serial.commands == commands_after_connect and "第 2 轮" not in trace.render()


@pytest.mark.parametrize("repeat", [False, True])
def test_sidebar_connections_display_handshake_progress_and_keep_same_serial(tmp_path, repeat):
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    serial = LateWelcome(repeat=repeat)
    opened, displayed = [], []
    def open_serial(name):
        opened.append(name)
        return serial

    panel = MachinePanel(None, worker_factory=lambda parent: N1Worker(parent, serial_factory=open_serial))
    panel.set_workspace(tmp_path)
    profile = DeviceProfile.create("回放设备", "COM6", "fake")
    panel.save_profile(profile)
    panel.worker.handshake_notice.connect(displayed.append)
    try:
        assert panel.submit("connect", "COM6", profile.serial)
        deadline = monotonic() + 5
        while panel.busy and monotonic() < deadline:
            app.processEvents()
            sleep(.01)
        assert panel.busy is None and opened == ["COM6"]
        assert panel.frame is None and set(serial.commands) <= READ_ONLY
        assert any("设备启动提示" in message for message in displayed)
        if repeat:
            assert panel.device is None and panel.worker.retained_port == "COM6"
            assert panel.link_button.text() == "重新读取状态" and not serial.closed
            panel.link_button.click()
            assert panel.busy == "connect"
            deadline = monotonic() + 5
            while panel.busy and monotonic() < deadline:
                app.processEvents()
                sleep(.01)
            assert panel.device is not None and panel.worker.retained_port is None
            assert opened == ["COM6"] and set(serial.commands) <= READ_ONLY
        else:
            assert panel.device is not None and panel.worker.retained_port is None
            assert panel.worker.reset_on_connect and panel.worker.stable_on_connect
    finally:
        panel.shutdown()
        panel.close()
