"""发送端：读取手柄并通过 UDP 发送 JSON。"""

from __future__ import annotations

import socket
import sys
import time
import uuid
from typing import Any, Callable

from . import protocol
from .config import HEARTBEAT_INTERVAL, HELLO_INTERVAL, PRINT_HZ
from .inputs.base import InputDevice
from .mapping import resolve_pad
from .render import render_line

#: 需要做死区的摇杆轴
_STICK_AXIS_NAMES = ("lx", "ly", "rx", "ry")


def apply_deadzone(
    axes: list[float], axis_names: list[str], deadzone: float
) -> list[float]:
    """对左右摇杆做死区处理（重新拉伸到 0..1，避免"台阶感"）。"""
    result = list(axes)
    if deadzone <= 0.0:
        return result
    for index, name in enumerate(axis_names):
        if index >= len(result):
            break
        if name not in _STICK_AXIS_NAMES:
            continue
        try:
            value = max(-1.0, min(1.0, float(result[index])))
        except (TypeError, ValueError):
            continue
        if abs(value) <= deadzone:
            result[index] = 0.0
        else:
            sign = 1.0 if value > 0 else -1.0
            result[index] = round(sign * (abs(value) - deadzone) / (1.0 - deadzone), 4)
    return result


class Sender:
    """把 :class:`InputDevice` 的状态按固定频率发给接收端。"""

    def __init__(
        self,
        host: str,
        port: int,
        hz: float = 250.0,
        deadzone: float = 0.0,
        name: str | None = None,
        sender_id: str | None = None,
        heartbeat: float = HEARTBEAT_INTERVAL,
        hello_interval: float = HELLO_INTERVAL,
        print_out: bool = False,
        log: Callable[[str], None] | None = None,
    ) -> None:
        self.host = host
        self.port = int(port)
        self.hz = max(1.0, float(hz))
        self.deadzone = max(0.0, min(0.95, float(deadzone)))
        self.name = name or socket.gethostname()
        self.id = sender_id or uuid.uuid4().hex
        self.heartbeat = max(0.0, float(heartbeat))
        self.hello_interval = max(0.5, float(hello_interval))
        self.print_out = bool(print_out)
        self._print_interval = 1.0 / PRINT_HZ
        # 只有真终端才原地刷新
        self._print_tty = sys.stdout.isatty()
        self._line_open = False
        base_log = log or (lambda message: print(message, file=sys.stderr, flush=True))
        if self._print_tty and self.print_out:
            # 日志先换行，避免顶乱状态行
            def _watch_log(message: str) -> None:
                if self._line_open:
                    try:
                        sys.stdout.write("\n")
                        sys.stdout.flush()
                    except (BrokenPipeError, ValueError):
                        pass
                    self._line_open = False
                base_log(message)

            self._log = _watch_log
        else:
            self._log = base_log

        self.sent_states = 0
        self.sent_packets = 0
        self._seq = 0
        self._last_print = 0.0
        self._sock: socket.socket | None = None

    # ------------------------------------------------------------------ 网络
    def open(self) -> None:
        if self._sock is not None:
            return
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        # 广播权限（单播不受影响）
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        except OSError:
            pass
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1 << 20)
        except OSError:
            pass
        self._sock = sock

    def close(self) -> None:
        if self._line_open:
            # 别让提示符接在状态行后面
            try:
                sys.stdout.write("\n")
                sys.stdout.flush()
            except (BrokenPipeError, ValueError):
                pass
            self._line_open = False
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def _send(self, message: dict[str, Any]) -> None:
        if self._sock is None:
            self.open()
        assert self._sock is not None
        payload = protocol.encode(message)
        self._sock.sendto(payload, (self.host, self.port))
        self.sent_packets += 1
        if message.get("type") == protocol.MSG_STATE:
            self.sent_states += 1

    def send_hello(self, device: InputDevice) -> None:
        message = protocol.build_hello(
            self.id,
            self.name,
            device.device_info(),
            interval=1.0 / self.hz,
        )
        self._send(message)

    def send_bye(self) -> None:
        if self._sock is None:
            return
        try:
            self._send(protocol.build_bye(self.id))
        except OSError:
            pass

    # ------------------------------------------------------------------ 主循环
    def run(self, device: InputDevice, stop=None, max_seconds: float | None = None) -> None:
        """主循环；``stop`` 是 ``threading.Event``（可选）。"""
        if self._sock is None:
            self.open()

        period = 1.0 / self.hz
        self.send_hello(device)
        next_hello = time.monotonic() + self.hello_interval
        deadline = None if max_seconds is None else time.monotonic() + max_seconds

        last_signature: tuple | None = None
        last_sent = 0.0
        next_tick = time.perf_counter()

        while True:
            if stop is not None and stop.is_set():
                break
            now = time.monotonic()
            if deadline is not None and now >= deadline:
                break

            snapshot = device.poll()
            axes = apply_deadzone(snapshot.axes, device.axis_names, self.deadzone)
            signature = (
                tuple(round(float(value), 4) for value in axes),
                tuple(1 if value else 0 for value in snapshot.buttons),
                tuple((int(hat[0]), int(hat[1])) for hat in snapshot.hats),
            )

            if signature != last_signature or now - last_sent >= self.heartbeat:
                self._seq += 1
                message = protocol.build_state(
                    self.id, self._seq, axes, snapshot.buttons, snapshot.hats
                )
                self._send(message)
                last_signature = signature
                last_sent = now
                self._print_state(device, axes, snapshot, now)

            if now >= next_hello:
                self.send_hello(device)
                next_hello = now + self.hello_interval

            next_tick += period
            delay = next_tick - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            elif delay < -period:
                # 落后太多就重置节拍，避免突发
                next_tick = time.perf_counter()

        self.send_bye()
        self._log(
            f"[info] 结束：共发送 {self.sent_states} 帧 → {self.host}:{self.port}"
        )

    # ------------------------------------------------------------------ 打印
    def _print_state(
        self,
        device: InputDevice,
        axes: list[float],
        snapshot: Any,
        now: float,
    ) -> None:
        """打印实际发出去的状态（单行，固定 10 Hz，用于和接收端对比）。"""
        if not self.print_out:
            return
        if now - self._last_print < self._print_interval:
            return
        self._last_print = now

        state = {
            "axes": axes,
            "buttons": snapshot.buttons,
            "hats": snapshot.hats,
            "axis_names": list(device.axis_names),
            "button_names": list(device.button_names),
            "hat_names": list(device.hat_names),
        }
        try:
            line = render_line(resolve_pad(state), "[send]")
        except Exception:
            return
        try:
            if self._print_tty:
                sys.stdout.write("\r\033[K" + line)
                self._line_open = True
            else:
                sys.stdout.write(line + "\n")
            sys.stdout.flush()
        except (BrokenPipeError, ValueError):
            pass
