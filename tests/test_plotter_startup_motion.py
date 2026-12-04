"""Firmware startup travel is observed, never used as a physical docking witness."""
from collections import deque
from dataclasses import replace
from time import monotonic, sleep
from types import SimpleNamespace

import pytest

from inkstruct.plotter.docking import idle_checkpoint, restored_frame
from inkstruct.plotter.grbl import GrblLink, MachineError
from inkstruct.plotter.profiles import PageAlignment
from test_dock_registration import device, reading
from test_plotter_machine import SimulatedGrbl


def test_handshake_observes_self_test_and_travel_across_idle_gap():
    serial = SimulatedGrbl()
    reports = deque([("Run", "8,7,1"), ("Idle", "8,7,2"),
                     ("Run", "4,3,0"), ("Idle", "0,0,0")])
    def report(state, xyz):
        state, xyz = reports.popleft() if reports else (state, xyz)
        return f"<{state}|WPos:{xyz}|WCO:0,0,0>"
    serial.report = report
    link = GrblLink(serial)
    assert link.connect(commissioning=True).position == (0., 0., 0.)
    assert link.startup_motion_seen and not reports
    assert set(serial.commands) == {b"?", b"$$\n", b"$I\n"}


def test_alarm_and_timeout_during_startup_never_issue_motion():
    serial = SimulatedGrbl()
    serial.report = lambda *_: "ALARM:1"
    link = GrblLink(serial)
    with pytest.raises(MachineError, match="ALARM:1"):
        link.connect(commissioning=True)
    with pytest.raises(MachineError, match="开机动作"):
        link.startup_idle(reading(10, 5, state="Run"), timeout=0)
    assert serial.commands == [b"?"]


def test_moving_boot_rejects_even_matching_legacy_proof():
    old = device()
    proof = idle_checkpoint(old, (12, 13), reading(3, 4))
    profile = replace(old, datum=replace(old.datum, boot_mode="moving"))
    for xy in [(0, 0), (3, 4)]:
        assert restored_frame(profile, proof, reading(*xy)) is None
        assert idle_checkpoint(profile, (12, 13), reading(*xy)) is None


@pytest.mark.parametrize("delayed_start", [False, True])
def test_distinct_physical_landings_and_existing_mark_qt(tmp_path, monkeypatch, delayed_start):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtWidgets
    from inkstruct.editor.machine_devices import DeviceDialog
    from inkstruct.editor.machine_panel import MachinePanel
    from inkstruct.plotter.qt_connection import N1Worker

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    serial = SimulatedGrbl()
    old = serial.verified_profile(device())
    if not delayed_start:
        old = replace(old, datum=replace(old.datum, boot_mode="moving"))
    opened = []
    def serial_factory(port):
        serial.closed = False
        opened.append(port)
        return serial
    port = SimpleNamespace(portName=lambda: old.port, serialNumber=lambda: old.serial)
    panel = MachinePanel(None, worker_factory=lambda parent: N1Worker(parent, serial_factory=serial_factory),
                         ports=lambda: [port])
    panel.set_workspace(tmp_path)
    panel.save_profile(old)
    key = "printed-layout"
    mark = PageAlignment((2, 3))
    panel.store.save_sheet(old, key, mark.a, (80, 95), 1)
    manager = DeviceDialog(panel)
    manager.show()
    def wait(condition):
        end = monotonic() + 6
        while not condition() and monotonic() < end:
            app.processEvents()
            sleep(.002)
        app.processEvents()
        assert condition(), panel.report.text()
    def click(button):
        assert button.isVisible() and button.isEnabled(), button.text()
        button.click()
        wait(lambda: not panel.busy)
    try:
        # Firmware reaches reported zero at physical (0,0) on first boot.
        serial.position[0] = 2  # Nonzero at first; a zero-only docking prompt would be premature.
        serial.run_reports = 0 if delayed_start else 1
        click(manager.link)
        serial.position[0] = 0
        if delayed_start:
            serial.run_reports = 1
            wait(lambda: panel.startup_pending)
            serial.run_reports = 0
        assert panel.startup_pending and panel.frame is None
        assert not panel.submit("device-jog", (1, 0), None, 300)
        # An intermediate Idle followed by Run does not qualify the operator's click.
        serial.run_reports = 2
        click(manager.physical_dock)
        assert panel.startup_pending and panel.frame is None
        click(manager.physical_dock)
        assert panel.datum_located and panel.frame == (0, 0)
        assert panel.profile.datum == old.datum
        assert panel.store.sheet(panel.profile, key)["generation"] == old.datum.id
        click(manager.link)

        # New physical zero is displaced by (60,60); USB opens after motion ended.
        serial.position[:] = (0, 0, 0)
        click(manager.link)
        assert panel.frame is None and not panel.park_at_datum()
        if panel.startup_pending:
            click(manager.boot_rest)
        assert panel.frame is None and manager.sheet_restore.isVisible()
        assert set(serial.commands) <= {b"?", b"$$\n", b"$I\n"}
        assert panel.submit("device-jog", (20, 35), None, 300)
        wait(lambda: not panel.busy)
        assert panel.capture_position(lambda status: panel.restore_from_sheet(key, mark, status), datum=True)
        wait(lambda: not panel.busy)
        assert panel.frame == (-60, -60)

        if delayed_start:
            return
        # Motion starts again after a gap: revoke the witness without a host move.
        before = len(serial.commands)
        serial.position[1] += 1
        wait(lambda: panel.startup_pending)
        assert panel.frame is None and not panel.park_at_datum()
        assert set(serial.commands[before:]) <= {b"?"}
        click(manager.physical_dock)
        assert panel.frame == (20, 36)  # Explicit confirmation works at nonzero coordinates too.
        assert len(opened) == 2
    finally:
        manager.close()
        panel.shutdown()
        panel.close()
