"""把 :class:`PadState` 渲染成一行可读文本（发送端 --print on / 接收端终端状态）。"""

from __future__ import annotations

from .mapping import PAD_BUTTONS, PadState

_ARROWS = {
    (0, 0): "·",
    (0, -1): "↑",
    (0, 1): "↓",
    (-1, 0): "←",
    (1, 0): "→",
    (-1, -1): "↖",
    (1, -1): "↗",
    (-1, 1): "↙",
    (1, 1): "↘",
}


def _stick(value: float) -> str:
    """-1~1 → ``+50`` / ``-100`` / ``  +0``（含符号，固定 4 位宽）。"""
    percent = int(round(max(-1.0, min(1.0, float(value))) * 100))
    return f"{percent:+4d}"


def _trigger(value: float) -> str:
    """0~1 → ``  0`` ~ ``100``（固定 3 位宽）。"""
    percent = int(round(max(0.0, min(1.0, float(value))) * 100))
    return f"{percent:3d}"


def dpad_arrow(pad: PadState) -> str:
    """十字键方向字符。"""
    x = int("dpad_right" in pad.buttons) - int("dpad_left" in pad.buttons)
    y = int("dpad_down" in pad.buttons) - int("dpad_up" in pad.buttons)
    return _ARROWS.get((x, y), "·")


def render_line(pad: PadState, sender: str = "", name_width: int = 10) -> str:
    """生成一行状态（不含回车 / 清行控制符）。

    例：``HS         LX +50 LY -12  RX  +0 RY  +0  LT  0 RT 75  [a+b]  ↗``
    """
    pressed = [name for name in PAD_BUTTONS if name in pad.buttons]
    buttons = "+".join(pressed) if pressed else "-"
    label = (str(sender) or "?")[:name_width].ljust(name_width)
    return (
        f"{label} "
        f"LX{_stick(pad.left_x)} LY{_stick(pad.left_y)}  "
        f"RX{_stick(pad.right_x)} RY{_stick(pad.right_y)}  "
        f"LT{_trigger(pad.left_trigger)} RT{_trigger(pad.right_trigger)}  "
        f"[{buttons}]  {dpad_arrow(pad)}"
    )
