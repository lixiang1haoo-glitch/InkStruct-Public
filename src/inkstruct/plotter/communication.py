"""Bounded in-memory plotter trace. All file I/O happens on explicit export."""
from collections import deque
from contextlib import contextmanager
from datetime import datetime, timezone
from threading import Lock
from time import monotonic

from ..fonts import APP_VERSION


class CommunicationLog:
    def __init__(self):
        self._lock = Lock()
        self.start = monotonic()
        self.utc = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        self.events = deque(maxlen=2048)
        self.saved = {}
        self.last_pen_click = {}
        self.active = ""
        self.sequence = 0
        self.session = 0
        self.operation = "未连接"

    def record(self, direction, message):
        if isinstance(message, bytes):
            # Preserve CR/LF, realtime bytes, invalid ASCII and partial fragments.
            message = repr(message[:1024]) + (f" … 共 {len(message)} 字节" if len(message) > 1024 else "")
        with self._lock:
            self._append(direction, str(message))

    def _append(self, direction, message):
        self.sequence += 1
        entry = (self.sequence, f"+{monotonic() - self.start:.3f}s [连接{self.session} {self.operation}] {direction} {message[:1600]}")
        self.events.append(entry)
        if self.active:
            head, tail = self.saved[self.active]
            if len(head) < 20:
                head.append(entry)
            else:
                tail.append(entry)

    def pen_click(self, down, message, *, blocked=False):
        with self._lock:
            self._append("点击被拦截" if blocked else "点击", message)
            self.last_pen_click[down] = self.events[-1]

    def begin(self, operation, slot="", detail=""):
        with self._lock:
            if operation == "connect":
                self.session += 1
            self.operation = operation
            self.active = slot
            if slot:
                self.saved[slot] = ([], deque(maxlen=160))
            self._append("开始", detail or operation)

    def end(self):
        with self._lock:
            self.active = ""
            self.operation = "待机"

    @contextmanager
    def paused_pen(self, target, up=0.):
        operation, slot = self.operation, self.active
        self.begin("暂停原地升降笔", "抬笔" if target == up else "落笔", f"目标 Z={target:g} mm")
        try:
            yield
            self.record("结果", "到位")
        except Exception as error:
            self.record("失败", str(error))
            raise
        finally:
            with self._lock:
                self.operation, self.active = operation, slot

    def render(self):
        with self._lock:
            rows = dict(self.events)
            rows.update(self.last_pen_click.values())
            for head, tail in self.saved.values():
                rows.update(head)
                rows.update(tail)
        lines = [f"InkStruct {APP_VERSION} 写字机通信日志", f"起始 UTC {self.utc}",
                 "TX 表示请求发送，TX完成表示串口写入完成。RX 为设备回包；ok 仅代表控制器应答。"]
        prev = 0
        for seq, entry in sorted(rows.items()):
            if seq != prev + 1:
                lines.append(f"… 较早的 {seq-prev-1} 条记录已滚动移出 …")
            lines.append(f"{seq:06d} {entry}")
            prev = seq
        return "\n".join(lines) + "\n"
