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
