"""Local evidence for an assistant client that genuinely invoked an InkStruct tool."""

import json
import os
from pathlib import Path
import re

from .editor.review import atomic_write, file_hash
from .fonts import APP_VERSION


def valid_connection_id(value):
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{32}", value) is not None


def receipt_path(connection_id):
    if not valid_connection_id(connection_id):
        raise ValueError("无效的 AI 客户端连接编号。")
    root = os.environ.get("INKSTRUCT_AI_RECEIPTS_HOME")
    if not root:
        profile = os.environ.get("LOCALAPPDATA")
        root = Path(profile) / "InkStruct/ai-connections" if profile else Path.home() / ".inkstruct/ai-connections"
    return Path(root) / f"{connection_id}-{APP_VERSION}.json"


def record_call(connection_id):
    path = receipt_path(connection_id)
    if confirmed(connection_id):
        return True
    try:
        atomic_write(path, json.dumps({"version": APP_VERSION}).encode("utf-8"), file_hash(path))
    except (OSError, ValueError):
        return confirmed(connection_id)
    return True


def confirmed(connection_id):
    try:
        version = json.loads(receipt_path(connection_id).read_text(encoding="utf-8"))
        return version == {"version": APP_VERSION}
    except (OSError, ValueError):
        return False
