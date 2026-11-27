"""默认配置与配置读取工具。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

DEFAULT_PORT = 50007
DEFAULT_HZ = 250.0  # Hz
HELLO_INTERVAL = 2.0  # 秒
HELLO_GRACE = 3.0  # 秒：等 hello 的宽限期
HEARTBEAT_INTERVAL = 0.1  # 秒
SENDER_TIMEOUT = 1.0  # 秒
PRINT_HZ = 10.0  # 终端状态刷新频率，固定
STATS_REFRESH_INTERVAL = 5.0  # 秒：单行统计片段的刷新间隔
MAX_DATAGRAM = 8192
MAPPING_FILE_NAME = "mapping.json"


def find_mapping_file() -> Path | None:
    """查找 ``mapping.json``：先看当前目录，再看项目根目录；都没有则用内置默认映射。"""
    for candidate in (
        Path.cwd() / MAPPING_FILE_NAME,
        Path(__file__).resolve().parent.parent / MAPPING_FILE_NAME,
    ):
        if candidate.is_file():
            return candidate
    return None


def load_mapping(path: str | os.PathLike[str]) -> dict[str, Any]:
    """读取映射文件；文件内容必须是一个 JSON 对象。"""
    target = Path(path).expanduser()
    try:
        text = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"无法读取映射文件 {target}: {exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"映射文件不是合法 JSON ({target}): {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"映射文件必须是 JSON 对象: {target}")
    return data
