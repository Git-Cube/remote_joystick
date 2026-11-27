"""手柄输入后端的公共接口。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


class InputError(RuntimeError):
    """打开/读取手柄失败（设备不存在、无权限、已拔出等）。"""


@dataclass
class InputSnapshot:
    """一帧原始输入。

    ``axes`` 每一格范围为 ``[-1, 1]``，``buttons`` 为 0/1，
    ``hats`` 为 ``[x, y]``（-1/0/1）。
    """

    axes: list[float] = field(default_factory=list)
    buttons: list[int] = field(default_factory=list)
    hats: list[list[int]] = field(default_factory=list)

    def signature(self) -> tuple:
        """用于判断"这一帧和上一帧是否相同"。"""
        return (
            tuple(round(value, 4) for value in self.axes),
            tuple(1 if value else 0 for value in self.buttons),
            tuple((int(hat[0]), int(hat[1])) for hat in self.hats),
        )


class InputDevice(ABC):
    """所有输入后端的基类。"""

    name: str = "unknown"
    guid: str = ""
    axis_names: list[str] = []
    button_names: list[str] = []
    hat_names: list[str] = []

    @abstractmethod
    def poll(self) -> InputSnapshot:
        """返回当前状态；设备不可用时应抛出 :class:`InputError`。"""

    def close(self) -> None:
        """释放底层资源（可选实现）。"""

    def device_info(self) -> dict[str, Any]:
        """发给接收端的 hello.device 字段。"""
        return {
            "name": self.name,
            "guid": self.guid,
            "axis_names": list(self.axis_names),
            "button_names": list(self.button_names),
            "hat_names": list(self.hat_names),
        }

    def describe(self) -> str:
        return (
            f"{self.name} (axes={len(self.axis_names)}, "
            f"buttons={len(self.button_names)}, hats={len(self.hat_names)})"
        )
