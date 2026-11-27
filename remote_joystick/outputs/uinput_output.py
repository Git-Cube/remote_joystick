"""Linux 虚拟手柄输出（``/dev/uinput``，基于 python-evdev）。

对游戏而言就是一个普通的手柄设备（Xbox 布局），无需额外内核模块。
要求当前用户对 ``/dev/uinput`` 有写权限：

.. code-block:: bash

    sudo usermod -aG input $USER        # 之后重新登录
    # 或者临时：sudo chmod 666 /dev/uinput
"""

from __future__ import annotations

from ..mapping import PadState
from .base import OutputDevice, OutputError

# 逻辑按键 → evdev KEY 代码名
_BUTTON_CODES = (
    ("a", "BTN_A"),
    ("b", "BTN_B"),
    ("x", "BTN_X"),
    ("y", "BTN_Y"),
    ("lb", "BTN_TL"),
    ("rb", "BTN_TR"),
    ("back", "BTN_SELECT"),
    ("start", "BTN_START"),
    ("guide", "BTN_MODE"),
    ("ls", "BTN_THUMBL"),
    ("rs", "BTN_THUMBR"),
)


def _axis(value: float) -> int:
    return int(round(max(-1.0, min(1.0, value)) * 32767))


def _trigger(value: float) -> int:
    return int(round(max(0.0, min(1.0, value)) * 255))


class UinputOutput(OutputDevice):
    name = "uinput"

    def __init__(self, device_name: str = "Remote Joystick") -> None:
        try:
            from evdev import AbsInfo, UInput
            from evdev import ecodes as e
        except ImportError as exc:
            raise OutputError(
                "未安装 evdev（pip install evdev），无法创建 uinput 虚拟手柄"
            ) from exc

        self._e = e
        self._last: PadState | None = None

        axis_caps = [
            (e.ABS_X, AbsInfo(0, -32767, 32767, 0, 128, 0)),
            (e.ABS_Y, AbsInfo(0, -32767, 32767, 0, 128, 0)),
            (e.ABS_RX, AbsInfo(0, -32767, 32767, 0, 128, 0)),
            (e.ABS_RY, AbsInfo(0, -32767, 32767, 0, 128, 0)),
            (e.ABS_Z, AbsInfo(0, 0, 255, 0, 0, 0)),
            (e.ABS_RZ, AbsInfo(0, 0, 255, 0, 0, 0)),
            (e.ABS_HAT0X, AbsInfo(0, -1, 1, 0, 0, 0)),
            (e.ABS_HAT0Y, AbsInfo(0, -1, 1, 0, 0, 0)),
        ]

        self._buttons: list[tuple[str, int]] = []
        for target, code_name in _BUTTON_CODES:
            code = getattr(e, code_name, None)
            if isinstance(code, int):
                self._buttons.append((target, code))

        try:
            self._ui = UInput(
                {e.EV_KEY: [code for _, code in self._buttons], e.EV_ABS: axis_caps},
                name=device_name,
                vendor=0x1209,
                product=0x0001,
                version=1,
                bustype=e.BUS_USB,
            )
        except Exception as exc:
            raise OutputError(
                "无法创建 uinput 虚拟手柄："
                f"{exc}\n"
                "需要写权限，可执行：sudo usermod -aG input $USER（重新登录生效），"
                "或临时 sudo chmod 666 /dev/uinput"
            ) from exc

    def apply(self, pad: PadState) -> None:
        if pad == self._last:
            return
        self._last = pad

        e = self._e
        ui = self._ui

        ui.write(e.EV_ABS, e.ABS_X, _axis(pad.left_x))
        ui.write(e.EV_ABS, e.ABS_Y, _axis(pad.left_y))
        ui.write(e.EV_ABS, e.ABS_RX, _axis(pad.right_x))
        ui.write(e.EV_ABS, e.ABS_RY, _axis(pad.right_y))
        ui.write(e.EV_ABS, e.ABS_Z, _trigger(pad.left_trigger))
        ui.write(e.EV_ABS, e.ABS_RZ, _trigger(pad.right_trigger))

        hat_x = int("dpad_right" in pad.buttons) - int("dpad_left" in pad.buttons)
        hat_y = int("dpad_down" in pad.buttons) - int("dpad_up" in pad.buttons)
        ui.write(e.EV_ABS, e.ABS_HAT0X, hat_x)
        ui.write(e.EV_ABS, e.ABS_HAT0Y, hat_y)

        for name, code in self._buttons:
            ui.write(e.EV_KEY, code, 1 if name in pad.buttons else 0)

        ui.syn()

    def close(self) -> None:
        try:
            self._ui.close()
        except Exception:
            pass
