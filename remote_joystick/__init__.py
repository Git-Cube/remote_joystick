"""remote_joystick —— 通过局域网传输游戏手柄数据。

发送端读取本机手柄（USB / 蓝牙），以 JSON 数据报的形式发到局域网；
接收端既可以直接消费 JSON，也可以把数据映射成本机虚拟手柄。
"""

from __future__ import annotations

__version__ = "0.1.0"

__all__ = ["__version__"]
