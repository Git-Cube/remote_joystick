"""演示用输入后端：不需要真实手柄，产生可预测的变化数据。

用途：
* 没接手柄时验证网络链路；
* 单元测试 / 联调；
* 演示接收端的虚拟手柄映射。
"""

from __future__ import annotations

import math
import time

from ..mapping import PAD_BUTTONS
from .base import InputDevice, InputSnapshot


class DemoInput(InputDevice):
    name = "demo-pad"
    axis_names = ["lx", "ly", "rx", "ry", "lt", "rt"]
    button_names = list(PAD_BUTTONS)
    hat_names = ["hat0"]

    #: 十字键 8 个方向的 (x, y)
    _HAT_DIRECTIONS = [
        (0, -1),
        (1, -1),
        (1, 0),
        (1, 1),
        (0, 1),
        (-1, 1),
        (-1, 0),
        (-1, -1),
    ]

    def __init__(self, button_period: float = 2.0, hat_period: float = 4.0) -> None:
        self._t0 = time.monotonic()
        self._button_period = max(0.5, float(button_period))
        self._hat_period = max(0.5, float(hat_period))

    def poll(self) -> InputSnapshot:
        elapsed = time.monotonic() - self._t0

        # 左摇杆画圆，右摇杆慢速正弦
        left_x = math.sin(elapsed * math.tau / 3.0)
        left_y = -math.cos(elapsed * math.tau / 3.0)
        right_x = math.sin(elapsed * math.tau / 1.5) * 0.6
        right_y = 0.0

        # 扳机：左右交替按到底再松开
        wave = math.sin(elapsed * math.tau / 5.0)
        left_trigger = max(0.0, wave) * 2.0 - 1.0
        right_trigger = max(0.0, -wave) * 2.0 - 1.0

        # 按键：每 button_period 秒轮换按下一个键
        step = int(elapsed / self._button_period) % len(self.button_names)
        buttons = [1 if index == step else 0 for index in range(len(self.button_names))]

        # 十字键：每 hat_period 秒转一个方向
        direction = self._HAT_DIRECTIONS[int(elapsed / self._hat_period) % len(self._HAT_DIRECTIONS)]

        return InputSnapshot(
            axes=[
                round(left_x, 4),
                round(left_y, 4),
                round(right_x, 4),
                round(right_y, 4),
                round(left_trigger, 4),
                round(right_trigger, 4),
            ],
            buttons=buttons,
            hats=[[direction[0], direction[1]]],
        )
