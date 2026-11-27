"""接收端：收 JSON、打印、可选驱动虚拟手柄、可选 HTTP 接口。"""

from __future__ import annotations

import json
import socket
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable

from . import protocol
from .config import (
    HELLO_GRACE,
    MAX_DATAGRAM,
    PRINT_HZ,
    SENDER_TIMEOUT,
    STATS_REFRESH_INTERVAL,
)
from .mapping import PadState, resolve_pad
from .outputs import OutputDevice
from .render import render_line

_PRIVATE_KEYS = ("axis_names", "button_names", "hat_names")
_PPS_WINDOW = 2.0  # 秒：实测 pps 的统计窗口


@dataclass
class SenderInfo:
    """一个发送端的会话信息。"""

    id: str
    addr: tuple[str, int]
    name: str = ""
    device: dict[str, Any] = field(default_factory=dict)
    seq: int = 0
    received: int = 0
    lost: int = 0
    first_seen: float = 0.0
    last_seen: float = 0.0
    last_state: dict[str, Any] | None = None
    interval: float = 0.0
    active: bool = True
    announced: bool = False  # 是否已打印“发现发送端”
    samples: deque[float] = field(default_factory=lambda: deque(maxlen=4096))  # 状态到达时间

    def measured_pps(self) -> float:
        """按最近 2 秒内的到达时间算实测帧率。"""
        if len(self.samples) < 2:
            return 0.0
        span = self.samples[-1] - self.samples[0]
        if span <= 0:
            return 0.0
        return (len(self.samples) - 1) / span

    def summary(self, now: float | None = None) -> dict[str, Any]:
        now = time.monotonic() if now is None else now
        return {
            "id": self.id,
            "name": self.name,
            "device": self.device.get("name") or "",
            "src": f"{self.addr[0]}:{self.addr[1]}",
            "received": self.received,
            "lost": self.lost,
            "pps": round(self.measured_pps(), 1),
            "interval": round(self.interval, 4),
            "active": self.active,
            "idle": round(now - self.last_seen, 2) if self.last_seen else None,
        }


class Receiver:
    """UDP 接收端。

    典型用法::

        receiver = Receiver(port=50007, output=create_output("auto"))
        receiver.run()          # Ctrl+C 退出
    """

    def __init__(
        self,
        port: int = 50007,
        bind: str = "0.0.0.0",
        follow: str = "latest",
        print_states: bool = True,
        output: OutputDevice | None = None,
        mapping: dict[str, Any] | None = None,
        timeout: float = SENDER_TIMEOUT,
        stop_event: threading.Event | None = None,
        log: Callable[[str], None] | None = None,
    ) -> None:
        self.bind = bind
        self.port = int(port)
        # latest / 发送端名字 / 发送端 id
        self.follow = follow
        self.print_states = print_states
        self._print_interval = 1.0 / PRINT_HZ
        # 只有真终端才原地刷新，重定向时每帧一行
        self._print_tty = sys.stdout.isatty()
        self.output = output
        self.mapping = mapping
        self.timeout = max(0.1, float(timeout))
        self._invalid_logged = False
        base_log = log or (lambda message: print(message, file=sys.stderr, flush=True))
        if self._print_tty:
            # 日志先换行，避免顶乱状态行
            def _watch_log(message: str) -> None:
                try:
                    sys.stderr.write("\n")
                    sys.stderr.flush()
                except Exception:
                    pass
                base_log(message)

            self._log = _watch_log
        else:
            self._log = base_log

        self.total_packets = 0
        self.total_states = 0
        self.invalid_packets = 0

        self._senders: dict[str, SenderInfo] = {}
        self._lock = threading.Lock()
        # 单行视图尾部的统计片段缓存（每 STATS_REFRESH_INTERVAL 秒重算一次）
        self._stats_cache = ""
        self._stats_cache_at = 0.0
        self._idle_at = 0.0  # 待机提示的刷新时间
        self._stop = stop_event if stop_event is not None else threading.Event()
        self._ready = threading.Event()
        self._sock: socket.socket | None = None
        self._follow_missed = False
        self._last_pad: PadState | None = None
        self._last_print = 0.0
        self._output_failed = False

    # ------------------------------------------------------------------ 生命周期
    def wait_ready(self, timeout: float = 5.0) -> bool:
        """等待 socket 绑定完成（便于测试/嵌入式使用）。"""
        return self._ready.wait(timeout)

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
        except OSError:
            pass
        try:
            sock.bind((self.bind, self.port))
        except OSError:
            sock.close()
            raise
        sock.settimeout(0.2)
        self._sock = sock
        self.port = sock.getsockname()[1]
        self._ready.set()
        self._log(f"[info] 监听 udp://{self.bind}:{self.port}")
        if self.print_states and self._print_tty:
            # 单行视图里直接显示待机提示
            self._refresh_idle(time.monotonic())
        else:
            self._print_stats(time.monotonic())

        try:
            while not self._stop.is_set():
                try:
                    data, addr = sock.recvfrom(MAX_DATAGRAM)
                except socket.timeout:
                    self._check_timeout()
                    self._refresh_idle(time.monotonic())
                except OSError:
                    break
                else:
                    self._handle_datagram(data, addr)
        finally:
            self._release_output()
            try:
                sock.close()
            except OSError:
                pass
            self._sock = None
            self._ready.clear()

    # ------------------------------------------------------------------ 数据处理
    def _handle_datagram(self, data: bytes, addr: tuple[str, int]) -> None:
        try:
            message = protocol.decode(data)
        except protocol.ProtocolError as exc:
            self.invalid_packets += 1
            # 只提示一次，避免刷屏
            if not self._invalid_logged:
                self._invalid_logged = True
                self._log(
                    f"[info] 丢弃来自 {addr[0]}:{addr[1]} 的无效数据: {exc}"
                    "（后续同类告警不再提示）"
                )
            return

        now = time.monotonic()
        kind = message["type"]
        sender_id = message.get("id") or f"{addr[0]}:{addr[1]}"
        reset_output = False
        stats_needed = False
        current_id: str | None = None

        with self._lock:
            self.total_packets += 1
            info = self._senders.get(sender_id)
            was_active = bool(info and info.active)

            if kind == protocol.MSG_HELLO:
                was_announced = bool(info and info.announced)
                self._handle_hello(message, sender_id, addr, now, info)
                stats_needed = not was_active or not was_announced
            elif kind == protocol.MSG_BYE:
                if info is not None:
                    self._log(f"[info] 发送端 {info.name or sender_id[:8]} 已退出")
                    # 回中，否则虚拟手柄保持最后一帧（按键卡死）
                    reset_output = sender_id == self._resolve_current()
                    # 断连即清除记录
                    self._drop_sender(sender_id)
            else:
                # state（接收端后启动时可能先到）：先建记录，等 hello 再宣告
                if info is None:
                    info = SenderInfo(id=sender_id, addr=addr, first_seen=now)
                    self._senders[sender_id] = info
                seq = message["seq"]
                if info.received:
                    delta = seq - info.seq
                    if delta > 1:
                        info.lost += delta - 1
                info.seq = seq
                info.received += 1
                info.last_seen = now
                info.active = True
                info.samples.append(now)
                while info.samples and now - info.samples[0] > _PPS_WINDOW:
                    info.samples.popleft()
                self.total_states += 1

                current_id = self._resolve_current()

                enriched = self._enrich(message, info, addr)
                info.last_state = enriched
                # 还没 hello 时不报统计
                stats_needed = not was_active and info.announced

        if stats_needed and not (self.print_states and self._print_tty):
            self._print_stats(now)

        if kind == protocol.MSG_HELLO:
            return

        if kind == protocol.MSG_BYE:
            if reset_output and self._reset_output():
                self._log("[info] 虚拟手柄已回中")
            return

        is_current = sender_id == current_id
        if is_current and self.output is not None:
            self._feed_output(enriched)
        self._print_state(enriched, now)

    def _handle_hello(
        self,
        message: dict[str, Any],
        sender_id: str,
        addr: tuple[str, int],
        now: float,
        info: SenderInfo | None,
    ) -> None:
        if info is None:
            info = SenderInfo(id=sender_id, addr=addr, first_seen=now)
            self._senders[sender_id] = info
        info.addr = addr
        info.name = message["name"] or info.name
        info.device = message["device"]
        info.interval = message.get("interval", 0.0)
        info.last_seen = now
        info.active = True

        if not info.announced:
            info.announced = True
            device_name = message["device"].get("name") or "未知手柄"
            self._log(
                f"[info] 发现发送端 {info.name or sender_id[:8]} @ {addr[0]}:{addr[1]} "
                f"手柄: {device_name}"
            )

    def _drop_sender(self, sender_id: str) -> None:
        """删除发送端记录（调用方需持有 ``self._lock``）。

        断连（bye / 超时）后不再保留任何离线数据，统计和 HTTP 接口里都不会
        再出现它；下次上线重新发现、重新计数。
        """
        self._senders.pop(sender_id, None)
        self._stats_cache = ""
        self._idle_at = 0.0  # 尽快回到待机提示

    def _enrich(
        self, message: dict[str, Any], info: SenderInfo, addr: tuple[str, int]
    ) -> dict[str, Any]:
        enriched = dict(message)
        device = info.device or {}
        enriched["axis_names"] = list(device.get("axis_names") or ())
        enriched["button_names"] = list(device.get("button_names") or ())
        enriched["hat_names"] = list(device.get("hat_names") or ())
        enriched["src"] = f"{addr[0]}:{addr[1]}"
        if info.name:
            enriched["sender"] = info.name
        return enriched

    @staticmethod
    def _printable(state: dict[str, Any]) -> dict[str, Any]:
        return {key: value for key, value in state.items() if key not in _PRIVATE_KEYS}

    def _print_state(self, enriched: dict[str, Any], now: float) -> None:
        """终端状态：单行，固定 10 Hz；终端里原地刷新，非终端每帧一行。"""
        if not self.print_states:
            return
        if now - self._last_print < self._print_interval:
            return
        self._last_print = now

        pad = resolve_pad(enriched, self.mapping)
        sender = self._sender_label(str(enriched.get("id") or ""), now)
        if not sender:
            # 还没 hello：先不画
            return
        line = render_line(pad, f"[recv] {sender}", name_width=14)
        if self._print_tty:
            # 统计并入同一行
            suffix = self._stats_suffix(str(enriched.get("id") or ""), now)
            if suffix:
                line = f"{line}  |  {suffix}"
        try:
            if self._print_tty:
                sys.stdout.write("\r\033[K" + line)
            else:
                sys.stdout.write(line + "\n")
            sys.stdout.flush()
        except (BrokenPipeError, ValueError):
            pass

    # ------------------------------------------------------------------ 虚拟手柄
    def _feed_output(self, enriched: dict[str, Any]) -> None:
        assert self.output is not None
        if self._output_failed:
            return
        pad = resolve_pad(enriched, self.mapping)
        if pad == self._last_pad:
            return
        try:
            self.output.apply(pad)
        except Exception as exc:
            self._output_failed = True
            self._log(f"[info] 写入虚拟手柄失败，后续只输出 JSON: {exc}")
            return
        self._last_pad = pad

    def _reset_output(self) -> bool:
        """把虚拟手柄回中；返回是否真的写入了设备（仅 JSON 模式返回 False）。"""
        if self.output is None or self._output_failed:
            return False
        try:
            self.output.reset()
        except Exception:
            return False
        self._last_pad = PadState()
        return self.output.name != "none"

    def _release_output(self) -> None:
        if self.output is None:
            return
        try:
            self.output.reset()
        except Exception:
            pass
        try:
            self.output.close()
        except Exception:
            pass

    # ------------------------------------------------------------------ 超时与统计
    def _check_timeout(self) -> None:
        now = time.monotonic()
        reset_output = False
        with self._lock:
            stale = [
                info
                for info in self._senders.values()
                if info.active and now - info.last_seen > self.timeout
            ]
            if not stale:
                return
            current_id = self._resolve_current()
            for info in stale:
                self._log(
                    f"[info] 发送端 {info.name or info.id} 超过 {self.timeout:.1f}s 无数据，视为离线"
                )
                if info.id == current_id:
                    reset_output = True
                self._drop_sender(info.id)
        if reset_output and self._reset_output():
            self._log("[info] 虚拟手柄已回中")

    def _resolve_current(self) -> str | None:
        """按 ``follow`` 选出要给虚拟手柄 / HTTP / ``latest_pad()`` 用的发送端 id。

        调用方需持有 ``self._lock``。``follow`` 支持三种写法：

        * ``latest``（默认）：最近活跃的那个发送端；
        * **发送端名字**：``[info] 发现发送端 <名字> …`` 里的那个（默认是主机名，
          发送端可以用 ``RJS_NAME`` / ``--name`` 改成好记的）；
        * **发送端 id**：32 位十六进制（发送端启动时打印），也允许只写前几位。

        都不匹配时返回 ``None``（不驱动虚拟手柄），并提示一次。
        """
        if not self._senders:
            return None
        if self.follow.strip().lower() in ("", "latest"):
            return max(self._senders.values(), key=lambda item: item.last_seen).id

        target = self.follow.strip()
        lowered = target.lower()
        for info in self._senders.values():
            if info.name and info.name.lower() == lowered:
                self._follow_missed = False
                return info.id
        for info in self._senders.values():
            if info.id.lower().startswith(lowered):
                self._follow_missed = False
                return info.id
        if any(not item.announced for item in self._senders.values()):
            # 还有发送端没发 hello（名字未知），先别急着报“没匹配”
            return None
        if not self._follow_missed:
            self._follow_missed = True
            self._log(
                f"[info] 没有匹配“{target}”的发送端，暂时不输出虚拟手柄（等它上线）"
            )
        return None

    def _print_stats(self, now: float) -> None:
        with self._lock:
            summaries = [info.summary(now) for info in self._senders.values()]
        if not summaries:
            self._log("[info] 尚未收到任何发送端数据")
            return
        parts: list[str] = []
        for item in summaries:
            head = f"{item['name'] or item['id'][:8]}@{item['src']}"
            if item["pps"] > 0:
                body = f"{item['pps']:.0f}pps lost={item['lost']}"
            elif item["interval"] > 0:
                # 帧数不够时先报目标频率
                body = f"刚上线（目标 {1.0 / item['interval']:.0f} Hz）"
            else:
                body = "刚上线"
            parts.append(f"{head} {body}")
        self._log("[info] 统计: " + " | ".join(parts))

    def _sender_label(self, sender_id: str, now: float) -> str:
        """状态行左侧的发送端名字；返回空字符串表示这一帧先不打印。

        接收端晚于发送端启动时，最先到的是 state 帧（里面只有一串 uuid），
        等 hello 带来名字后再画状态行——避免屏幕上多出一行 ``?  LX ...``。
        """
        with self._lock:
            info = self._senders.get(sender_id)
        if info is None:
            return ""
        if info.name:
            return info.name
        if not info.announced and now - info.first_seen < HELLO_GRACE:
            return ""
        return sender_id[:8]

    def _stats_suffix(self, sender_id: str, now: float) -> str:
        """单行视图尾部的统计片段，每 ``STATS_REFRESH_INTERVAL`` 秒重算一次。

        和状态行共用一行：状态本身 10 Hz 刷新，统计片段的内容 5 秒变一次。
        """
        if self._stats_cache and now - self._stats_cache_at < STATS_REFRESH_INTERVAL:
            return self._stats_cache
        with self._lock:
            total = len(self._senders)
            info = self._senders.get(sender_id)
            if info is None:
                text = ""
            elif info.received == 0:
                if info.interval > 0:
                    text = f"刚上线（目标 {1.0 / info.interval:.0f} Hz）"
                else:
                    text = "刚上线"
            else:
                pps = info.measured_pps()
                text = f"{pps:.0f}pps lost={info.lost}" if pps > 0 else "刚上线"
            if text and total > 1:
                text += f"  共 {total} 个发送端"
        self._stats_cache = text
        self._stats_cache_at = now
        return text

    def _refresh_idle(self, now: float) -> None:
        """没有在线发送端时，每 ``STATS_REFRESH_INTERVAL`` 秒刷新一次单行视图。

        发送端断连后状态帧停了，这里负责把那一行改成待机提示，避免屏幕上一直
        挂着最后一帧旧数据。只有终端的单行视图才做，重定向到文件时不会刷屏。
        """
        if not (self.print_states and self._print_tty):
            return
        if now - self._idle_at < STATS_REFRESH_INTERVAL:
            return
        with self._lock:
            if self._senders:
                return
        self._idle_at = now
        try:
            sys.stdout.write("\r\033[K[info] 尚未收到任何发送端数据")
            sys.stdout.flush()
        except (BrokenPipeError, ValueError):
            pass

    # ------------------------------------------------------------------ 供 HTTP 使用
    def latest_state(self) -> dict[str, Any] | None:
        with self._lock:
            current_id = self._resolve_current()
            info = self._senders.get(current_id) if current_id else None
            if info is None or info.last_state is None:
                candidates = [item for item in self._senders.values() if item.last_state]
                if not candidates:
                    return None
                info = max(candidates, key=lambda item: item.last_seen)
            assert info.last_state is not None
            return self._printable(info.last_state)

    def sender_summaries(self) -> list[dict[str, Any]]:
        now = time.monotonic()
        with self._lock:
            return [info.summary(now) for info in self._senders.values()]

    def latest_pad(self) -> PadState | None:
        """把当前发送端的最新状态解析成 :class:`PadState`（便于嵌入使用）。"""
        with self._lock:
            current_id = self._resolve_current()
            info = self._senders.get(current_id) if current_id else None
            if info is None or info.last_state is None:
                candidates = [item for item in self._senders.values() if item.last_state]
                if not candidates:
                    return None
                info = max(candidates, key=lambda item: item.last_seen)
            state = info.last_state
        return resolve_pad(state, self.mapping)


def start_http_server(receiver: Receiver, port: int, bind: str = "0.0.0.0"):
    """启动一个只读的 HTTP JSON 接口（后台线程），方便其他程序直接拉取状态。

    * ``GET /state``   最新一帧手柄状态
    * ``GET /senders`` 发送端列表与统计
    * ``GET /health``  健康检查
    """
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        server_version = "remote_joystick/0.1"

        def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler 约定
            path = self.path.split("?", 1)[0].rstrip("/") or "/"
            if path in ("/", "/state", "/senders", "/health"):
                if path == "/state":
                    payload = receiver.latest_state()
                    if payload is None:
                        self._send(503, {"error": "尚未收到手柄数据"})
                        return
                elif path == "/senders":
                    payload = {"senders": receiver.sender_summaries()}
                elif path == "/health":
                    payload = {"ok": True, "senders": len(receiver.sender_summaries())}
                else:
                    payload = {
                        "service": "remote_joystick",
                        "endpoints": ["/state", "/senders", "/health"],
                    }
                self._send(200, payload)
                return
            self._send(404, {"error": "not found"})

        def do_OPTIONS(self):  # noqa: N802 - 允许浏览器跨域预检
            self.send_response(204)
            self._cors()
            self.end_headers()

        def _cors(self) -> None:
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "*")

        def _send(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self._cors()
            self.end_headers()
            try:
                self.wfile.write(body)
            except BrokenPipeError:
                pass

        def log_message(self, *args):  # 静默访问日志
            return

    server = ThreadingHTTPServer((bind, port), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, name="rjs-http", daemon=True)
    thread.start()
    return server
