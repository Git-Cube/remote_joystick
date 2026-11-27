"""虚拟手柄输出后端工厂。"""

from __future__ import annotations

import sys

from .base import OutputDevice, OutputError
from .null import NullOutput

__all__ = ["OutputDevice", "OutputError", "NullOutput", "create_output", "default_output_name"]

_OUTPUT_NAMES = ("none", "uinput", "vgamepad", "macos")


def default_output_name() -> str:
    """按平台选择默认的虚拟设备后端。"""
    if sys.platform.startswith("win"):
        return "vgamepad"
    if sys.platform.startswith("linux"):
        return "uinput"
    if sys.platform == "darwin":
        return "macos"
    return "none"


def create_output(kind: str = "auto") -> OutputDevice:
    """创建输出后端。``kind="auto"`` 按平台自动选择。"""
    name = default_output_name() if (not kind or kind == "auto") else kind.lower()

    if name in ("none", "null", "json", "stdout"):
        return NullOutput()

    if name == "uinput":
        from .uinput_output import UinputOutput

        return UinputOutput()

    if name == "vgamepad":
        from .vgamepad_output import VgamepadOutput

        return VgamepadOutput()

    if name in ("macos", "hid"):
        from .macos_hid import MacOSHidOutput

        return MacOSHidOutput()

    raise OutputError(f"未知的输出后端: {kind}（可选: auto, none, {', '.join(_OUTPUT_NAMES[1:])}）")
