"""空输出：只消费 JSON，不创建虚拟设备。"""

from __future__ import annotations

from ..mapping import PadState
from .base import OutputDevice


class NullOutput(OutputDevice):
    name = "none"

    def apply(self, pad: PadState) -> None:  # noqa: D401 - 无需实现
        return
