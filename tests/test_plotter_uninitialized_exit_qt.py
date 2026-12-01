"""Exercise application close and serial release after cancelling commissioning."""
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic, sleep
from types import SimpleNamespace


def test_close_after_incomplete_setup(tmp_path):
    subprocess.run([sys.executable, __file__, str(tmp_path)], check=True, timeout=50,
                   env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})


def exercise(root):
    from PySide6 import QtCore, QtWidgets
    from inkstruct.application import InkStructWindow
    from inkstruct.plotter.profiles import DeviceProfile
    from test_plotter_machine import SimulatedGrbl

    app = QtWidgets.QApplication([])
    QtCore.QSettings.setDefaultFormat(QtCore.QSettings.IniFormat)
    QtCore.QSettings.setPath(QtCore.QSettings.IniFormat, QtCore.QSettings.UserScope, str(root))
    window = InkStructWindow(workspace=root / "workspace")
    panel = window.editor.machine_panel
    serial = SimulatedGrbl()
    serial.position[2] = -1.57
    def connect(_):
        serial.closed = False
        return serial
    panel.worker.serial_factory = connect
    panel.ports = lambda: [SimpleNamespace(portName=lambda: "SIM", serialNumber=lambda: "test")]
    profile = DeviceProfile.create("尚未初始化", "SIM", "test")
    panel.save_profile(profile)
    window.show()
    def wait():
        end = monotonic() + 8
        while panel.busy and monotonic() < end:
            app.processEvents()
            sleep(.002)
        assert not panel.busy, panel.report.text()

    panel.toggle_connection()
    wait()
    assert panel.needs_control_probe and not panel.pen_raised
    QtCore.QTimer.singleShot(0, lambda: app.activeModalWidget().reject())
    panel.open_initialization()
    assert panel.setup_profile is None and not panel.datum_located
    assert panel.link_button.isEnabled()
    serial.commands.clear()
    panel.link_button.click()
    wait()
    assert serial.closed and set(serial.commands) <= {b"?"}
    panel.link_button.click()
    wait()
    assert panel.device is not None and not panel.datum_located
    serial.commands.clear()
    assert window.close()
    assert serial.closed and set(serial.commands) <= {b"?"}
    assert not panel.worker.isRunning() and not panel.store.devices()[0].datum
    assert profile.id not in panel.store.read().get("reconnect_positions", {})
    QtCore.QThreadPool.globalInstance().waitForDone()


if __name__ == "__main__":
    exercise(Path(sys.argv[1]))
