"""User-scoped local transport between the stdio MCP companion and a shared editor."""

import json
import os
from pathlib import Path
from time import monotonic

from PySide6 import QtCore, QtNetwork

from .document.schema import digest


LIMIT = 2 * 1024 * 1024
NOT_SHARED = {"status": "not_shared",
              "message": "请在 InkStruct 排版页打开目标文档，点击「与 AI 协作」。"}
_app = None


def socket_name(workspace):
    return "inkstruct-document-" + digest(os.path.normcase(str(Path(workspace).resolve())))[:32]


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8") + b"\n"


def exchange(workspace, tool, arguments):
    global _app
    if QtCore.QCoreApplication.instance() is None:
        _app = QtCore.QCoreApplication(["InkStruct MCP"])
    socket = QtNetwork.QLocalSocket()
    socket.connectToServer(socket_name(workspace))
    if not socket.waitForConnected(1200):
        return NOT_SHARED, ()
    try:
        request = encode({"tool": tool, "arguments": arguments})
        if len(request) > LIMIT:
            raise ValueError("当前文档编辑请求过长。")
        socket.write(request)
        deadline = monotonic() + 8
        while not socket.canReadLine():
            if socket.bytesAvailable() >= LIMIT:
                raise ValueError("当前文档回复过长。")
            if not socket.waitForReadyRead(max(0, int((deadline - monotonic()) * 1000))):
                if socket.canReadLine():
                    break
                return {"status": "check_document",
                        "message": "未收到编辑器回复。请重新检查当前文档，确认操作结果后再继续。"}, ()
        data, attachments = json.loads(bytes(socket.readLine(LIMIT + 1)))
        return data, attachments
    finally:
        socket.abort()


class LiveDocumentServer(QtCore.QObject):
    def __init__(self, parent, handler):
        super().__init__(parent)
        self.handler = handler
        self.listener = QtNetwork.QLocalServer(self)
        self.listener.setSocketOptions(QtNetwork.QLocalServer.SocketOption.UserAccessOption)
        self.listener.newConnection.connect(self.accept)
        self.clients = set()
        self.lock = None

    def start(self, workspace):
        name = socket_name(workspace)
        folder = Path(QtCore.QStandardPaths.writableLocation(
            QtCore.QStandardPaths.StandardLocation.GenericDataLocation)) / "InkStruct" / "ai-connections"
        folder.mkdir(parents=True, exist_ok=True)
        lock = QtCore.QLockFile(str(folder / f"{name}.lock"))
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            raise ValueError("这个 AI 工作文件夹已有一份共享文档。请先结束那份文档的协作。")
        if not self.listener.listen(name):
            lock.unlock()
            raise OSError("无法开启当前文档协作，请重试。")
        self.lock = lock

    def stop(self):
        self.listener.close()
        for socket in tuple(self.clients):
            socket.abort()
        if self.lock:
            self.lock.unlock()
            self.lock = None

    def accept(self):
        while self.listener.hasPendingConnections():
            socket = self.listener.nextPendingConnection()
            socket.setReadBufferSize(LIMIT + 1)
            self.clients.add(socket)
            socket.disconnected.connect(lambda socket=socket: self.release(socket))
            socket.readyRead.connect(lambda socket=socket: self.receive(socket))
            timer = QtCore.QTimer(socket, singleShot=True, interval=3000)
            timer.timeout.connect(socket.abort)
            timer.start()
            self.receive(socket)

    def release(self, socket):
        self.clients.discard(socket)
        socket.deleteLater()

    def receive(self, socket):
        if socket.bytesAvailable() > LIMIT:
            socket.abort()
            return
        if not socket.canReadLine():
            return
        try:
            request = json.loads(bytes(socket.readLine(LIMIT)))
            response = encode(self.handler(request["tool"], request["arguments"]))
            if len(response) > LIMIT:
                raise ValueError("回复过长，请缩小检查范围。")
        except (ValueError, TypeError, KeyError, OSError, RuntimeError, RecursionError) as error:
            response = encode(({"status": "error", "message": str(error)}, ()))
        socket.write(response)
        socket.disconnectFromServer()
