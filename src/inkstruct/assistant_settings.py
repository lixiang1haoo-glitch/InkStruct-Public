"""Set up the local InkStruct companion in an external AI client."""

import json
from pathlib import Path
import subprocess
import sys

from PySide6 import QtCore, QtGui, QtWidgets

from .studio_style import DisclosureButton
from .fonts import APP_VERSION
from .mcp_connection import confirmed
from .mcp_server import PROTOCOLS
from .settings_pages import label
from .theme import set_tone

WORKSPACE_KEY = "ai_workspace_v1"
HARNESS_KEY = "ai_harness_connection_v1"
VERIFY_MESSAGE = "请调用 InkStruct 的 verify_connection 工具，确认连接。"
FORMATS = {
    "json": ("通用 JSON", ".json", "inkstruct-mcp.json", "适用于 Claude Desktop、Cursor 等使用 mcpServers 的客户端。"),
    "vscode": ("VS Code JSON", ".json", "mcp.json", "将 InkStruct 条目加入 VS Code 的 mcp.json。"),
    "codex": ("Codex TOML", ".toml", "inkstruct-mcp.toml", "将 InkStruct 条目加入 Codex 的 config.toml。"),
    "harness": ("DeepSeek Harness", ".patch.yml", "inkstruct.patch.yml", "若插件页提供实验性功能「连接器」，可启用后手动添加。命令行可用 --patch 加载。"),
}


def local_server(workspace):
    executable = Path(sys.executable)
    if getattr(sys, "frozen", False):
        command = str(executable.with_name("InkStructTool.exe"))
        args = ["--inkstruct-mcp"]
    else:
        command = str(executable)
        args = ["-B", "-m", "inkstruct.mcp_server"]
    return {"command": command, "args": [*args, "--workspace", str(workspace)]}


def connection_config(server, kind):
    if kind == "codex":
        command = json.dumps(server["command"], ensure_ascii=False)
        args = json.dumps(server["args"], ensure_ascii=False)
        return f"[mcp_servers.inkstruct]\ncommand = {command}\nargs = {args}\n"
    if kind == "harness":
        config = [{"insert": [{"id": "mcp-inkstruct", "name": "@deepseek-ai/dsh-mcp-client",
                               "config": {"serverName": "inkstruct", "transport": "stdio", **server}}]}]
    elif kind == "vscode":
        config = {"servers": {"inkstruct": {"type": "stdio", **server}}}
    else:
        config = {"mcpServers": {"inkstruct": server}}
    # JSON is also valid YAML for Harness's --patch entry point.
    return json.dumps(config, indent=2, ensure_ascii=False) + "\n"


def probe_input():
    messages = [
        {"id": 1, "method": "initialize", "params": {
            "protocolVersion": PROTOCOLS[0], "capabilities": {},
            "clientInfo": {"name": "InkStruct", "version": APP_VERSION},
        }},
        {"method": "notifications/initialized"},
        {"id": 2, "method": "tools/list"},
    ]
    return b"".join(json.dumps({"jsonrpc": "2.0", **item}).encode("utf-8") + b"\n" for item in messages)


def probe_result(output):
    try:
        replies = {}
        for line in output.splitlines():
            reply = json.loads(line)
            replies[reply["id"]] = reply["result"]
        server = replies[1]["serverInfo"]
        tools = {item["name"] for item in replies[2]["tools"]}
        if server["name"] != "inkstruct" or not {"inspect_template_image", "create_project"} <= tools:
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise ValueError("没有收到完整的 InkStruct 工具列表。请重试。") from None
    if server.get("version") != APP_VERSION:
        raise ValueError("本机工具与应用版本不一致。请重新安装当前版本。")
    return len(tools)


class AssistantPage(QtWidgets.QWidget):
    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self.workspace = settings.value(WORKSPACE_KEY, "", str)
        stored = settings.value(HARNESS_KEY, {})
        self.harness = stored if isinstance(stored, dict) else {}
        self.timed_out = False
        column = QtWidgets.QVBoxLayout(self)
        column.setSpacing(8)

        column.addWidget(label("连接 AI 客户端，就能在聊天里请它制作模板、排版或检查文档。"))
        column.addSpacing(10)
        column.addWidget(self.section("工作文件夹"))
        column.addWidget(label("把需要 AI 处理的文件副本放在这里，生成的文件也会保存在这里。"))
        self.choose = self.button("选择文件夹…", self.choose_folder)
        self.choose.setProperty("inkRole", "primary")
        column.addWidget(self.choose, alignment=QtCore.Qt.AlignmentFlag.AlignLeft)
        self.folder_row = QtWidgets.QWidget()
        folder_layout = QtWidgets.QHBoxLayout(self.folder_row)
        folder_layout.setContentsMargins(0, 0, 0, 0)
        self.folder_field = self.field("工作文件夹")
        self.open_folder = self.button("打开文件夹", self.show_folder)
        self.change = self.button("更换…", self.choose_folder)
        self.change.setAccessibleName("更换工作文件夹")
        folder_layout.addWidget(self.folder_field, 1)
        folder_layout.addWidget(self.open_folder)
        folder_layout.addWidget(self.change)
        column.addWidget(self.folder_row)
        self.folder_note = label("")
        self.folder_note.hide()
        column.addWidget(self.folder_note)

        self.connection = QtWidgets.QWidget()
        connection = QtWidgets.QVBoxLayout(self.connection)
        connection.setContentsMargins(0, 0, 0, 0)
        connection.setSpacing(8)
        connection.addSpacing(10)
        connection.addWidget(self.section("连接客户端"))
        self.privacy = label("选择你用的 AI 客户端或配置格式。使用云端模型时，交给 AI 处理的内容可能会发送到模型服务。")
        connection.addWidget(self.privacy)
        self.formats = QtWidgets.QHBoxLayout()
        self.format = QtWidgets.QComboBox()
        self.format.setAccessibleName("连接配置格式")
        for key, (title, _, _, _) in FORMATS.items():
            self.format.addItem(title, key)
        self.copy = self.button("复制配置", self.copy_config)
        self.copy.setProperty("inkRole", "primary")
        self.save = self.button("保存配置…", self.save_config)
        self.add_harness = self.button("添加到 DeepSeek Harness", self.install_harness)
        self.add_harness.setProperty("inkRole", "primary")
        self.formats.addWidget(self.format)
        self.formats.addWidget(self.add_harness)
        self.formats.addStretch()
        connection.addLayout(self.formats)
        self.harness_actions = QtWidgets.QWidget()
        harness_layout = QtWidgets.QVBoxLayout(self.harness_actions)
        harness_layout.setContentsMargins(0, 0, 0, 0)
        self.harness_status = label("")
        harness_layout.addWidget(self.harness_status)
        followup = QtWidgets.QHBoxLayout()
        self.open_harness = self.button("打开 DeepSeek Harness", self.launch_harness)
        self.copy_verify = self.button("复制验证消息", self.copy_verify_message)
        followup.addWidget(self.open_harness)
        followup.addWidget(self.copy_verify)
        followup.addStretch()
        harness_layout.addLayout(followup)
        connection.addWidget(self.harness_actions)
        self.config_note = label("")
        connection.addWidget(self.config_note)
        self.config_feedback = label("")
        self.config_feedback.hide()
        connection.addWidget(self.config_feedback)
        self.format.currentIndexChanged.connect(self.show_format_hint)

        self.manual = DisclosureButton("手动配置")
        self.manual.setProperty("inkRole", "compact")
        self.manual.toggled.connect(self.show_manual)
        connection.addWidget(self.manual, alignment=QtCore.Qt.AlignmentFlag.AlignLeft)
        self.details = QtWidgets.QWidget()
        detail_column = QtWidgets.QVBoxLayout(self.details)
        detail_column.setContentsMargins(0, 0, 0, 0)
        self.manual_exports = QtWidgets.QHBoxLayout()
        self.manual_exports.addStretch()
        detail_column.addLayout(self.manual_exports)
        detail_column.addWidget(label("名称填 inkstruct，连接方式选「本机程序」或 stdio。"))
        form = QtWidgets.QFormLayout()
        self.command_field = self.field("程序路径")
        self.args_field = self.field("启动参数")
        for title, field in (("程序路径", self.command_field), ("启动参数", self.args_field)):
            row = QtWidgets.QHBoxLayout()
            row.addWidget(field, 1)
            row.addWidget(self.button(f"复制{title}", lambda _, control=field: self.copy_field(control)))
            form.addRow(title, row)
        detail_column.addLayout(form)
        connection.addWidget(self.details)
        self.details.hide()

        connection.addSpacing(8)
        check = QtWidgets.QHBoxLayout()
        self.test = self.button("测试本机连接", self.test_connection)
        self.status = label("检查 InkStruct 工具能否在这台电脑上启动。")
        self.status.setAccessibleName("本机连接状态")
        check.addWidget(self.test)
        check.addWidget(self.status, 1)
        connection.addLayout(check)
        column.addWidget(self.connection)
        column.addStretch()

        self.process = QtCore.QProcess(self)
        self.process.started.connect(self.send_probe)
        self.process.finished.connect(self.finish_probe)
        self.process.errorOccurred.connect(self.probe_error)
        self.timeout = QtCore.QTimer(self, singleShot=True, interval=18000)
        self.timeout.timeout.connect(self.stop_probe)
        self.harness_timer = QtCore.QTimer(self, interval=1200)
        self.harness_timer.timeout.connect(self.refresh_harness)
        self.harness_timer.start()
        self.show_format_hint()
        self.refresh_folder()

    @staticmethod
    def field(name):
        widget = QtWidgets.QLineEdit()
        widget.setReadOnly(True)
        widget.setAccessibleName(name)
        return widget

    @staticmethod
    def button(text, slot):
        widget = QtWidgets.QPushButton(text)
        widget.setAutoDefault(False)
        widget.clicked.connect(slot)
        return widget

    @staticmethod
    def section(text):
        widget = label(text)
        widget.setProperty("inkRole", "sectionTitle")
        return widget

    def refresh_folder(self):
        available = bool(self.workspace and Path(self.workspace).is_dir())
        self.choose.setVisible(not available)
        self.folder_row.setVisible(available)
        self.connection.setVisible(available)
        self.test.setEnabled(available)
        self.folder_note.setVisible(bool(self.workspace) and not available)
        self.folder_note.setText("找不到原工作文件夹，请重新选择。")
        set_tone(self.folder_note, "danger")
        if available:
            self.set_field(self.folder_field, self.workspace, end=True)
            server = local_server(self.workspace)
            self.set_field(self.command_field, server["command"])
            self.set_field(self.args_field, subprocess.list2cmdline(server["args"]))
            self.report("检查 InkStruct 工具能否在这台电脑上启动。")
            self.show_format_hint()

    @staticmethod
    def set_field(field, text, *, end=False):
        field.setText(text)
        field.setToolTip(text)
        field.setCursorPosition(len(text) if end else 0)

    def report(self, message, tone=""):
        self.status.setText(message)
        set_tone(self.status, tone)

    def choose_folder(self):
        start = self.workspace if self.workspace and Path(self.workspace).is_dir() else str(Path.home())
        selected = QtWidgets.QFileDialog.getExistingDirectory(self, "选择 AI 工作文件夹", start)
        if not selected:
            return
        changed = str(Path(selected).resolve())
        if changed == self.workspace:
            return
        previous = self.workspace
        self.workspace = changed
        self.settings.setValue(WORKSPACE_KEY, self.workspace)
        self.settings.sync()
        self.refresh_folder()
        if previous:
            self.show_config_feedback("工作文件夹已更换。请更新 AI 客户端中的连接配置。", "")
        (self.add_harness if self.format.currentData() == "harness" else self.copy).setFocus()

    def current_server(self):
        if not self.workspace or not Path(self.workspace).is_dir():
            self.refresh_folder()
            return None
        return local_server(self.workspace)

    def show_folder(self):
        if self.current_server() and not QtGui.QDesktopServices.openUrl(
                QtCore.QUrl.fromLocalFile(self.workspace)):
            self.folder_note.setText("无法打开工作文件夹。")
            self.folder_note.show()

    def show_manual(self, show):
        self.details.setVisible(show)
        self.manual.setText("收起手动配置" if show else "手动配置")
        self.show_format_hint()

    def show_format_hint(self):
        harness = self.format.currentData() == "harness"
        self.add_harness.setVisible(harness)
        # Harness already has an installation button alongside the format.
        # Keep its file-based alternatives with the manual instructions.
        target = self.manual_exports if harness else self.formats
        if target.indexOf(self.copy) < 0:
            for button in (self.copy, self.save):
                target.insertWidget(target.count() - 1, button)
        show_export = not harness or self.manual.isChecked()
        self.copy.setVisible(show_export)
        self.save.setVisible(show_export)
        self.config_note.setVisible(show_export)
        self.config_note.setText(FORMATS[self.format.currentData()][3])
        self.config_feedback.hide()
        self.refresh_harness()

    def current_harness(self):
        return self.harness if self.harness.get("workspace") == self.workspace else {}

    def refresh_harness(self):
        showing = self.format.currentData() == "harness"
        self.harness_actions.setVisible(showing)
        if not showing:
            return
        setup = self.current_harness()
        self.open_harness.setVisible(bool(setup))
        self.copy_verify.setVisible(bool(setup))
        if not setup:
            self.harness_status.setText(
                "添加后可打开桌面版验证。请先结束正在运行的 Harness 会话，并从托盘退出应用。"
            )
        elif confirmed(setup.get("connection_id")):
            self.harness_status.setText("客户端已验证。DeepSeek Harness 已实际调用 InkStruct。")
        else:
            self.harness_status.setText("配置已添加。打开 DeepSeek Harness，在聊天中发送验证消息。")

    def install_harness(self):
        from .harness_setup import desktop_running, install_connection, locate_desktop

        if not (server := self.current_server()):
            return
        try:
            if desktop_running():
                raise ValueError("请先结束正在运行的会话，并从托盘退出 DeepSeek Harness，再添加连接。")
            try:
                desktop = locate_desktop()
            except FileNotFoundError:
                program, _ = QtWidgets.QFileDialog.getOpenFileName(
                    self, "选择 DeepSeek Harness 程序", "", "DeepSeek Harness (DeepSeek Harness.exe)"
                )
                if not program:
                    return
                desktop = locate_desktop(Path(program))
            confirmation = QtWidgets.QMessageBox(self)
            confirmation.setWindowTitle("添加到 DeepSeek Harness")
            confirmation.setText(
                f"DeepSeek Harness {desktop.version} 将通过 InkStruct 读取和写入所选工作文件夹。"
            )
            confirmation.setInformativeText(
                f"工作文件夹\n{self.workspace}\n\n"
                "InkStruct 会保存一份配置备份，只新增或更新自己的连接条目。"
            )
            add = confirmation.addButton("添加连接", QtWidgets.QMessageBox.ButtonRole.AcceptRole)
            confirmation.addButton("取消", QtWidgets.QMessageBox.ButtonRole.RejectRole)
            confirmation.exec()
            if confirmation.clickedButton() is not add:
                return
            if desktop_running():
                raise ValueError("DeepSeek Harness 已打开，请从托盘退出后重试。")
            connection_id, _ = install_connection(desktop, server)
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            self.show_config_feedback(str(error), "danger")
            return
        self.harness = {"workspace": self.workspace, "program": str(desktop.program),
                        "connection_id": connection_id}
        self.settings.setValue(HARNESS_KEY, self.harness)
        self.settings.sync()
        self.config_feedback.hide()
        self.refresh_harness()
        self.open_harness.setFocus()

    def launch_harness(self):
        program = self.current_harness().get("program")
        if program and not QtCore.QProcess.startDetached(program, [])[0]:
            self.show_config_feedback("无法打开 DeepSeek Harness，请从开始菜单打开。", "danger")

    def copy_verify_message(self):
        QtWidgets.QApplication.clipboard().setText(VERIFY_MESSAGE)
        self.show_config_feedback("已复制。请把消息粘贴到 DeepSeek Harness 聊天中。")

    def show_config_feedback(self, message, tone="success"):
        self.config_feedback.setText(message)
        set_tone(self.config_feedback, tone)
        self.config_feedback.show()

    def copy_field(self, field):
        if self.current_server():
            QtWidgets.QApplication.clipboard().setText(field.text())
            self.show_config_feedback(f"已复制{field.accessibleName()}。")

    def copy_config(self):
        if server := self.current_server():
            key = self.format.currentData()
            QtWidgets.QApplication.clipboard().setText(connection_config(server, key))
            self.show_config_feedback("已复制连接配置。")

    def save_config(self):
        if not (server := self.current_server()):
            return
        key = self.format.currentData()
        title, suffix, filename, _ = FORMATS[key]
        name, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "保存 AI 连接配置", str(Path(self.workspace) / filename), f"{title} (*{suffix})",
        )
        if not name:
            return
        target = Path(name if name.lower().endswith(suffix) else name + suffix)
        try:
            # An implicit suffix can change the file confirmed in the dialog.
            mode = "w" if target == Path(name) else "x"
            with target.open(mode, encoding="utf-8", newline="\n") as stream:
                stream.write(connection_config(server, key))
        except OSError:
            self.show_config_feedback("无法保存配置。请选择可写位置和新文件名。", "danger")
            return
        self.show_config_feedback(f"已保存 {target.name}。")

    def test_connection(self):
        if self.process.state() != QtCore.QProcess.ProcessState.NotRunning or not (server := self.current_server()):
            return
        if not Path(server["command"]).is_file():
            self.report("找不到本机连接程序。请重新安装 InkStruct。", "danger")
            return
        self.timed_out = False
        self.change.setEnabled(False)
        self.test.setEnabled(False)
        self.report("正在测试本机连接…")
        environment = QtCore.QProcessEnvironment.systemEnvironment()
        environment.insert("PYINSTALLER_RESET_ENVIRONMENT", "1")
        self.process.setProcessEnvironment(environment)
        self.timeout.start()
        self.process.start(server["command"], server["args"])

    def send_probe(self):
        self.process.write(probe_input())
        self.process.closeWriteChannel()

    def stop_probe(self):
        self.timed_out = True
        self.process.kill()

    def probe_error(self, error):
        if error == QtCore.QProcess.ProcessError.FailedToStart:
            self.finish_probe(-1, QtCore.QProcess.ExitStatus.CrashExit)

    def finish_probe(self, exit_code, _exit_status):
        self.timeout.stop()
        self.change.setEnabled(True)
        self.test.setEnabled(True)
        output = bytes(self.process.readAllStandardOutput())
        self.process.readAllStandardError()
        if self.timed_out:
            self.report("连接超时，请再试一次。", "danger")
        elif exit_code:
            self.report("无法启动本机连接。请确认文件夹可用，或重新安装 InkStruct。", "danger")
        else:
            try:
                count = probe_result(output)
            except ValueError as error:
                self.report(str(error), "danger")
            else:
                self.report(f"本机连接通过，发现 {count} 项 InkStruct 工具。", "success")
