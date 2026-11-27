"""手柄输入后端工厂。"""

from __future__ import annotations

import sys
from typing import Any

from .base import InputDevice, InputError, InputSnapshot

__all__ = ["InputDevice", "InputError", "InputSnapshot", "create_input", "list_inputs"]


def _is_evdev_path(device: Any) -> bool:
    return isinstance(device, str) and device.startswith("/dev/")


def create_input(kind: str = "auto", device: str | int | None = None) -> InputDevice:
    """创建输入后端。

    * ``kind="demo"``                演示数据（无需手柄）
    * ``kind="pygame"``              SDL2（跨平台，推荐）
    * ``kind="evdev"``               Linux 直接读 /dev/input
    * ``kind="auto"``                有手柄就用 pygame，Linux 上再退回 evdev
    """
    kind = (kind or "auto").lower()

    if kind == "demo":
        from .demo import DemoInput

        return DemoInput()

    if kind == "pygame":
        from .pygame_backend import PygameInput

        return PygameInput(0 if device is None else device)

    if kind == "evdev":
        from .evdev_backend import EvdevInput, find_gamepads

        if device is None:
            pads = find_gamepads()
            if not pads:
                raise InputError("没有找到 evdev 手柄设备（/dev/input/event*）")
            device = pads[0]["path"]
        return EvdevInput(device)

    if kind != "auto":
        raise InputError(f"未知的输入后端: {kind}")

    # ---- auto ----
    if _is_evdev_path(device):
        return create_input("evdev", device)

    from .pygame_backend import PygameInput, list_devices

    if device is not None:
        try:
            return PygameInput(int(device))
        except InputError:
            if sys.platform.startswith("linux"):
                return create_input("evdev", str(device))
            raise

    if list_devices():
        return PygameInput(0)

    if sys.platform.startswith("linux"):
        from .evdev_backend import find_gamepads

        pads = find_gamepads()
        if pads:
            return create_input("evdev", pads[0]["path"])

    raise InputError(
        "没有检测到手柄。请确认手柄已连接（USB / 蓝牙），"
        "或用 `--input demo` 先验证网络链路。"
    )


def list_inputs() -> dict[str, Any]:
    """返回各后端能看到的设备列表，用于 ``--list``。"""
    report: dict[str, Any] = {}

    try:
        from .pygame_backend import list_devices

        report["pygame"] = list_devices()
    except Exception as exc:
        report["pygame_error"] = str(exc)

    if sys.platform.startswith("linux"):
        try:
            from .evdev_backend import find_gamepads

            report["evdev"] = find_gamepads()
        except Exception as exc:
            report["evdev_error"] = str(exc)

    return report
