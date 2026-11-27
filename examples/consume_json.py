#!/usr/bin/env python3
"""示例：只用标准库消费接收端输出的 JSON。

方式一：自己直接收发送端发出的 UDP 数据报（不开接收端时才可用——
        接收端也监听同一端口，两者会抢同一个数据报）
    python examples/consume_json.py udp --port 50007

方式二：轮询接收端的 HTTP 接口（推荐，接收端启动时加 --http 8080）
    python examples/consume_json.py http --url http://127.0.0.1:8080/state
"""

from __future__ import annotations

import argparse
import json
import socket
import sys
import time
import urllib.error
import urllib.request


def udp_loop(port: int, bind: str) -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((bind, port))
    print(f"监听 udp://{bind}:{port} …", file=sys.stderr)
    while True:
        data, addr = sock.recvfrom(8192)
        try:
            message = json.loads(data)
        except json.JSONDecodeError:
            continue
        if message.get("type") == "state":
            # 在这里写你自己的逻辑，例如驱动仿真 / 转发给游戏
            print(json.dumps(message, ensure_ascii=False), flush=True)
        else:
            print(f"# 来自 {addr[0]}: {json.dumps(message, ensure_ascii=False)}", file=sys.stderr)


def http_loop(url: str, hz: float) -> None:
    period = 1.0 / max(0.1, hz)
    print(f"轮询 {url} @ {hz:g} Hz …", file=sys.stderr)
    while True:
        started = time.monotonic()
        try:
            with urllib.request.urlopen(url, timeout=2.0) as response:
                message = json.loads(response.read().decode("utf-8"))
            print(json.dumps(message, ensure_ascii=False), flush=True)
        except urllib.error.HTTPError as exc:
            if exc.code != 503:
                print(f"# HTTP {exc.code}", file=sys.stderr)
        except Exception as exc:  # noqa: BLE001 - 示例脚本
            print(f"# 请求失败: {exc}", file=sys.stderr)
        time.sleep(max(0.0, period - (time.monotonic() - started)))


def main() -> int:
    parser = argparse.ArgumentParser(description="消费 remote_joystick 的 JSON 数据")
    sub = parser.add_subparsers(dest="mode", required=True)

    udp = sub.add_parser("udp", help="监听 UDP 数据报")
    udp.add_argument("--port", type=int, default=50007)
    udp.add_argument("--bind", default="0.0.0.0")

    http = sub.add_parser("http", help="轮询 HTTP 接口")
    http.add_argument("--url", default="http://127.0.0.1:8080/state")
    http.add_argument("--hz", type=float, default=30.0)

    args = parser.parse_args()
    try:
        if args.mode == "udp":
            udp_loop(args.port, args.bind)
        else:
            http_loop(args.url, args.hz)
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
