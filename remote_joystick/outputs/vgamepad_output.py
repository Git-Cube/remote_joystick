"""Windows 虚拟 Xbox 360 手柄（ViGEmBus + vgamepad）。

安装步骤：

1. 安装 ViGEmBus 驱动：https://github.com/nefarius/ViGEmBus/releases
2. ``pip install vgamepad``
"""

from __future__ import annotations

from ..mapping import PadState
from .base import OutputDevice, OutputError

_BUTTON_ATTRS = (
    ("a", "XUSB_GAMEPAD_A"),
    ("b", "XUSB_GAMEPAD_B"),
    ("x", "XUSB_GAMEPAD_X"),
    ("y", "XUSB_GAMEPAD_Y"),
    ("lb", "XUSB_GAMEPAD_LEFT_SHOULDER"),
    ("rb", "XUSB_GAMEPAD_RIGHT_SHOULDER"),
    ("back", "XUSB_GAMEPAD_BACK"),
    ("start", "XUSB_GAMEPAD_START"),
    ("guide", "XUSB_GAMEPAD_GUIDE"),
    ("ls", "XUSB_GAMEPAD_LEFT_THUMB"),
    ("rs", "XUSB_GAMEPAD_RIGHT_THUMB"),
    ("dpad_up", "XUSB_GAMEPAD_DPAD_UP"),
    ("dpad_down", "XUSB_GAMEPAD_DPAD_DOWN"),
    ("dpad_left", "XUSB_GAMEPAD_DPAD_LEFT"),
    ("dpad_right", "XUSB_GAMEPAD_DPAD_RIGHT"),
)


def _clamp(value: float) -> float:
    return max(-1.0, min(1.0, float(value)))


def _trigger(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


class VgamepadOutput(OutputDevice):
    name = "vgamepad"

    def __init__(self) -> None:
        try:
            import vgamepad as vg
        except ImportError as exc:
            raise OutputError(
                "未安装 vgamepad（pip install vgamepad），无法创建 Windows 虚拟手柄"
            ) from exc

        self._vg = vg
        try:
            self._pad = vg.VX360Gamepad()
        except Exception as exc:
            raise OutputError(
                "创建 ViGEm 虚拟手柄失败：请先安装 ViGEmBus 驱动 "
                "（https://github.com/nefarius/ViGEmBus/releases）。\n"
                f"原始错误: {exc}"
            ) from exc

        self._buttons: list[tuple[str, int]] = []
        for target, attr in _BUTTON_ATTRS:
            const = getattr(vg.XUSB_BUTTON, attr, None)
            if const is not None:
                self._buttons.append((target, const))
        self._last: PadState | None = None

    def apply(self, pad: PadState) -> None:
        if pad == self._last:
            return
        self._last = pad

        gamepad = self._pad
        # vgamepad 的 y 轴向上为正，协议里向下为正
        gamepad.left_joystick_float(
            x_value_float=_clamp(pad.left_x), y_value_float=_clamp(-pad.left_y)
        )
        gamepad.right_joystick_float(
            x_value_float=_clamp(pad.right_x), y_value_float=_clamp(-pad.right_y)
        )
        gamepad.left_trigger_float(value_float=_trigger(pad.left_trigger))
        gamepad.right_trigger_float(value_float=_trigger(pad.right_trigger))

        for name, const in self._buttons:
            if name in pad.buttons:
                gamepad.press_button(button=const)
            else:
                gamepad.release_button(button=const)

        gamepad.update()

    def close(self) -> None:
        try:
            self._pad.reset()
        except Exception:
            pass
        try:
            self._pad.close()
        except Exception:
            pass
