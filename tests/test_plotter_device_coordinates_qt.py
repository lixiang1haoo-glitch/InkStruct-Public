"""Device manager coordinate readouts, using the normal Qt and serial worker."""
import os
from dataclasses import replace
from time import monotonic, sleep
from types import SimpleNamespace

from inkstruct.plotter.grbl import ControlEvidence
from inkstruct.plotter.profiles import DeviceAxes, DeviceDatum, DeviceProfile
from test_plotter_control_probe import ProbeController


def test_manager_work_and_calibrated_coordinates(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtWidgets
    from inkstruct.editor.machine_devices import DeviceDialog
    from inkstruct.editor.machine_panel import MachinePanel
    from inkstruct.plotter.qt_connection import N1Worker

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    serial = ProbeController(1, 25.4)
    serial.position[:] = [25.4, 50.8, 0.]
    def connect(_):
        serial.closed = False
        return serial

    port = SimpleNamespace(portName=lambda: "SIM", serialNumber=lambda: "reader")
    panel = MachinePanel(None, worker_factory=lambda parent: N1Worker(parent, serial_factory=connect),
                         ports=lambda: [port])
    panel.set_workspace(tmp_path)
    profile = replace(DeviceProfile.create("设备", "SIM", "reader"),
                      axes=DeviceAxes(x_scale=2., y_scale=.5, mirror_y=True, swap=True))
    panel.save_profile(profile)
    panel.open_devices()
    app.processEvents()
    dialog = panel.findChild(DeviceDialog)

    def wait():
        end = monotonic() + 8
        while panel.busy and monotonic() < end:
            app.processEvents()
            sleep(.002)
        assert not panel.busy, panel.report.text()

    try:
        dialog.link.click()
        wait()
        assert dialog.position.text() == "设备上报坐标（单位待核对）  X 1.000    Y 2.000    Z 0.000"
        dialog.link.click()
        wait()
        assert dialog.position.text() == "设备尚未连接"
        datum = replace(DeviceDatum.create(profile, "停靠点"), boot_mode="retained")
        panel.save_profile(replace(profile, datum=datum, control_evidence=ControlEvidence(
            serial.firmware, 25.4, 25.4, profile.pen_drive)))
        # Keep the existing calibration, but start in a new session without a located dock.
        dialog.link.click()
        wait()
        raw = "设备上报坐标（英寸）  X 1.000    Y 2.000    Z 0.000"
        assert dialog.position.text() == raw
        panel._set_frame((23.4, 46.8))
        assert dialog.position.text().splitlines() == [raw, "虚拟坐标（停靠点为零，mm）  X 2.000    Y -4.000"]
        before = list(serial.commands)
        dialog.refresh()
        assert serial.commands == before
        dialog.nudge.buttons[(0, 1)].click()
        wait()
        # The simulator rounds its inch report to three decimals.
        assert "X 0.980" in dialog.position.text() and "Y -2.984" in dialog.position.text()
        dialog.datum_reset.click()
        assert "虚拟坐标" not in dialog.position.text() and "X 0.980" in dialog.position.text()
        dialog.link.click()
        wait()
        assert dialog.position.text() == "设备尚未连接"
        serial.unit_setting = "$13=0"
        serial.scale = 1.
        serial.position[:] = [-9., -59., -1.57]
        panel.save_profile(serial.verified_profile(DeviceProfile.create("第二台", "SIM", "reader")))
        dialog.link.click()
        wait()
        assert dialog.position.text() == "设备上报坐标（mm）  X -9.000    Y -59.000    Z -1.570"
        serial.fail_next_motion = True
        dialog.nudge.buttons[(1, 0)].click()
        wait()
        assert panel.worker.retained_port and dialog.position.text() == "串口已保留 · 待核对设备状态"
    finally:
        dialog.close()
        panel.shutdown()
        panel.close()
