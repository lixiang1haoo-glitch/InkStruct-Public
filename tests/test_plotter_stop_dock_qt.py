"""Sidebar stop with the bundled OpenInk worker and a simulated serial controller."""
from dataclasses import replace
from threading import Event
from time import monotonic, sleep
import sys
from types import SimpleNamespace

import pytest
from PySide6 import QtWidgets

from inkstruct.document.schema import PageProfile
from inkstruct.editor.machine_panel import MachinePanel
from inkstruct.plotter.grbl import PenDrive
from inkstruct.plotter.profiles import DeviceDatum, DeviceProfile, PageAlignment
from inkstruct.plotter.qt_connection import N1Worker
from inkstruct.scene.schema import LayoutSnapshot, Page, PaintOp
from test_plotter_machine import SimulatedGrbl


@pytest.mark.parametrize("scenario", [
    "n1", "com4", "paused", "dry", "xy-rebased", "wco-changed", "alarm", "usb-lost", "lift-stuck", "dock-missed",
])
def test_stop_from_sidebar(tmp_path, monkeypatch, scenario):
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    wire = SimulatedGrbl()
    dock = (20., 30.)
    wire.position[:2] = dock
    drive = PenDrive(positive=True, up=2., down=4.) if scenario == "com4" else PenDrive()
    wire.position[2] = drive.up
    offset = [3., -4., 0.]
    def report(state, coords):
        if scenario == "com4":
            mpos = ",".join(str(v + w) for v, w in zip(wire.position, offset))
            return f"<{state}|MPos:{mpos}|WCO:{','.join(map(str, offset))}>"
        return f"<{state}|WPos:{coords},0|WCO:{','.join(map(str, offset))},0>"
    wire.report = report
    monkeypatch.setattr("inkstruct.editor.machine_panel.workspace_for", lambda _: tmp_path)
    panel = MachinePanel(None, worker_factory=lambda p: N1Worker(p, serial_factory=lambda _: wire),
                         ports=lambda: [SimpleNamespace(portName=lambda: "test")])
    panel.confirm = lambda *_: True
    entered, release = Event(), Event()
    def wait(predicate):
        end = monotonic() + 12
        while not predicate():
            assert monotonic() < end, (panel.busy, panel.report.text(), wire.commands[-10:])
            app.processEvents()
            sleep(.003)
        app.processEvents()

    pen_prefix = b"G1 G90 Z" if sys.platform == "win32" else b"G1 Z"

    def observe(cmd):
        if cmd.startswith(b"G90 G53 G1 Z"):
            wire.position[2] = float(cmd.split()[3][1:]) - offset[2]
        if not entered.is_set() and cmd.startswith(b"G1 X") and (
                wire.position[2] == drive.default or scenario == "dry"):
            entered.set()
            assert release.wait(10)
        elif cmd == b"\x18":
            if scenario == "usb-lost":
                wire.unavailable = True
                raise OSError("USB disconnected")
            if scenario == "xy-rebased":
                wire.position[0] += 5.
            if scenario == "wco-changed":
                offset[1] += 1.
            if scenario == "alarm":
                wire.responses.append("ALARM:1")
        elif scenario == "lift-stuck" and cmd.startswith(pen_prefix + b"0 "):
            wire.position[2] = drive.default
        elif scenario == "dock-missed" and cmd.startswith(b"G1 X") and wire.position[:2] == list(dock):
            wire.position[0] += 2.
    try:
        profile = DeviceProfile("fixture", "测试", "test", pen_drive=drive, writing_z_feed=9000 if scenario == "com4" else None)
        panel.save_profile(replace(wire.verified_profile(profile),
                                   datum=replace(DeviceDatum.create(profile, "停靠点"), boot_mode="manual")))
        panel.refresh_ports()
        ops = tuple(PaintOp(str(i), ((1.+i, 2.), (3.+i, 4.), (4.+i, 5.)), .25) for i in range(10))
        panel.set_document(LayoutSnapshot("snapshot", "key", "doc", 0, PageProfile(70, 60, 5),
                                          (Page(0, (), ops),), (), "r", "t"), 0, True)
        panel.link_button.click()
        wait(lambda: panel.device and not panel.busy)
        panel.confirm_physical_dock()
        wait(lambda: panel.datum_located and not panel.busy)
        panel.measure_sheet(panel.sheet_context()[0], PageAlignment((0, 0)), panel.device)
        wait(panel.write_button.isEnabled)
        session = panel.connection_id
        wire.on_write = observe
        (panel.dry_button if scenario == "dry" else panel.write_button).click()
        wait(entered.is_set)
        if scenario == "paused":
            panel.write_button.click()
            release.set()
            wait(lambda: panel.motion_phase == "paused")
        panel.stop_button.click()
        release.set()
        wait(lambda: not panel.busy)
        if scenario in {"xy-rebased", "wco-changed", "alarm", "usb-lost", "lift-stuck", "dock-missed"}:
            assert panel.worker.retained_port and not panel.datum_located
            assert "笔尖已抬起并回到停靠点" not in panel.report.text()
            if scenario == "lift-stuck":
                assert not any(c.startswith(b"G1 X") for c in wire.commands[wire.commands.index(b"\x18")+1:])
            elif scenario != "dock-missed":
                assert not any(c.startswith((b"G1 ", b"G90 G53")) for c in wire.commands[wire.commands.index(b"\x18")+1:])
            return
        assert panel.device and panel.connection_id == session and panel.datum_located, panel.report.text()
        assert panel.device.position == (*dock, drive.up) and panel.frame == dock
        assert panel.registration and not panel.worker.retained_port and not wire.closed
        assert "回到停靠点" in panel.report.text() and 0 not in panel.completed_pages
        if scenario != "paused":
            stop = wire.commands.index(b"!")
            tail = wire.commands[stop:]
            assert tail.count(b"\x18") == 1 and b"~" not in tail
            assert next(c for c in tail if c.startswith(b"G1 ")).startswith(pen_prefix + f"{drive.up:g} ".encode())
            if scenario == "com4":
                assert pen_prefix + b"2 F9000\n" in tail
            assert sum(c.startswith(pen_prefix) for c in tail) == 1
        if scenario != "dry":
            completed, uncertain = panel.journal.read()
            assert completed < len(ops) and (completed or uncertain)
            assert "续写" in panel.write_button.text()
    finally:
        release.set()
        panel.shutdown()
        panel.close()
