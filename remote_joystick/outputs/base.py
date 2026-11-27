"""虚拟手柄输出后端的公共接口。"""

from __future__ import annotations

from abc import ABC, abstractmethod

from ..mapping import PadState


class OutputError(RuntimeError):
    """创建/写入虚拟设备失败（缺依赖、缺驱动、缺权限等）。"""


class OutputDevice(ABC):
    """接收 :class:`PadState` 并映射成本机设备。"""

    name = "output"

    @abstractmethod
    def apply(self, pad: PadState) -> None:
        """写入一帧状态。"""

    def reset(self) -> None:
        """回中（松开所有按键）。"""
        self.apply(PadState())

    def close(self) -> None:
        """释放设备。"""
