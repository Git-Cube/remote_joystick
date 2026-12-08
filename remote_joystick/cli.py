"""命令行入口：``python -m remote_joystick send|recv``。"""

from __future__ import annotations

import argparse
import json
import signal
import sys
import threading
from typing import Any

from . import __version__, env as env_config
from .config import (
    DEFAULT_HZ,
    DEFAULT_PORT,
    HEARTBEAT_INTERVAL,
    SENDER_TIMEOUT,
    find_mapping_file,
    load_mapping,
)
from .inputs import InputDevice, InputError, create_input, list_inputs
from .outputs import NullOutput, OutputError, create_output
from .receiver import Receiver, start_http_server
from .sender import Sender

BROADCAST_ADDRESS = "255.255.255.255"
_INPUT_RETRY_INTERVAL = 1.0  # 秒：等手柄重试间隔


def _stderr(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _sender_print_default() -> str:
    """``RJS_SEND_PRINT`` 只认 off/on；旧值（line/json/raw/1/true）统一视为 on。"""
    value = (env_config.get_str("RJS_SEND_PRINT", "off") or "off").lower()
    return "off" if value in {"off", "0", "false", "no"} else "on"


def _extract_env_path(argv: list[str]) -> str | None:
    """在解析参数前找出 ``--env``，因为默认值要依赖配置文件。"""
    for index, item in enumerate(argv):
        if item == "--env":
            return argv[index + 1] if index + 1 < len(argv) else None
        if item.startswith("--env="):
            return item.partition("=")[2] or None
    return None


def _install_stop_handlers(stop: threading.Event) -> None:
    def handler(signum, frame):  # noqa: ARG001
        if not stop.is_set():
            _stderr("\n[info] 收到退出信号，正在停止…")
        stop.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, handler)
        except (ValueError, OSError):  # 非主线程等场景
            pass


# ---------------------------------------------------------------------- send
def cmd_send(args: argparse.Namespace) -> int:
    if args.list:
        report = list_inputs()
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    if args.probe:
        try:
            from .inputs.pygame_backend import probe as probe_pygame

            probe_pygame(0 if args.device is None else args.device)
        except InputError as exc:
            _stderr(f"[probe] {exc}")
            return 1
        return 0

    stop = threading.Event()
    _install_stop_handlers(stop)

    host = args.host or BROADCAST_ADDRESS
    sender = Sender(
        host=host,
        port=args.port,
        hz=args.hz,
        deadzone=args.deadzone,
        name=args.name,
        heartbeat=args.heartbeat,
        print_out=(args.print_out == "on"),
        log=_stderr,
    )

    _stderr(f"[info] remote_joystick {__version__}")
    _stderr(
        f"[info] 目标: udp://{sender.host}:{sender.port}  "
        f"频率 {args.hz:g} Hz  死区 {args.deadzone:g}"
    )
    # 打印 id，方便接收端用 --follow
    _stderr(f"[info] 发送端 id: {sender.id}")
    if sender.host == BROADCAST_ADDRESS:
        _stderr("[info] 使用局域网广播；若网络不稳定，建议用 --host <接收端IP> 直接指定。")
    if args.print_out == "on":
        _stderr("[info] 数据打印: 10 Hz（stdout）")

    # 没有手柄也允许启动：每秒重试，插上后自动开始（热插拔）
    device = _wait_for_input(
        args.input, args.device, stop, hint="等待手柄连接中…插上后会自动开始（Ctrl+C 退出）"
    )
    if device is None:
        sender.close()
        return 0

    _stderr(f"[info] 手柄: {device.describe()}")
    _stderr(
        "[info] 轴: " + (",".join(device.axis_names) or "-")
        + " | 键: " + (",".join(device.button_names) or "-")
        + " | 帽: " + (",".join(device.hat_names) or "-")
    )
    if getattr(device, "is_gamecontroller", None) is False:
        _stderr(
            "[info] 注意: SDL 未把该设备识别为 GameController，"
            "已按通用 Joystick 读取（轴顺序可能不同，可改 mapping.json 调整）"
        )

    exit_code = 0
    try:
        while not stop.is_set():
            try:
                sender.run(device, stop=stop)
                break
            except InputError as exc:
                _stderr(f"[info] 手柄连接中断: {exc}")
                device.close()
                device = _wait_for_input(
                    args.input,
                    args.device,
                    stop,
                    hint="等待手柄重新连接…（Ctrl+C 退出）",
                )
                if device is None:
                    break
                _stderr(f"[info] 手柄已重新连接: {device.describe()}")
            except OSError as exc:
                _stderr(f"[info] 网络错误: {exc}")
                exit_code = 1
                break
    except KeyboardInterrupt:
        pass
    finally:
        try:
            device.close()
        except Exception:
            pass
        sender.close()
    return exit_code


def _wait_for_input(
    kind: str, device_spec: Any, stop: threading.Event, hint: str
) -> InputDevice | None:
    """等手柄可用；每秒重试一次，``stop`` 被置位时返回 ``None``。"""
    hinted = False
    while not stop.is_set():
        try:
            return create_input(kind, device_spec)
        except InputError as exc:
            if not hinted:
                _stderr(f"[info] {exc}")
                _stderr(f"[info] {hint}")
                hinted = True
            stop.wait(_INPUT_RETRY_INTERVAL)
    return None


# ---------------------------------------------------------------------- recv
def cmd_recv(args: argparse.Namespace) -> int:
    mapping = None
    mapping_file = find_mapping_file()
    if mapping_file is not None:
        try:
            mapping = load_mapping(mapping_file)
        except ValueError as exc:
            _stderr(f"[info] {exc}")
            return 2

    try:
        output = create_output(args.output)
    except OutputError as exc:
        if args.output != "auto":
            _stderr(f"[info] {exc}")
            _stderr("[info] 若只需要 JSON 数据，请使用 --output none")
            return 1
        _stderr(f"[info] 警告: {exc}")
        _stderr("[info] 已自动退回“仅输出 JSON”，可显式使用 --output none 关闭该提示")
        output = NullOutput()

    stop = threading.Event()
    _install_stop_handlers(stop)

    receiver = Receiver(
        port=args.port,
        bind=args.bind,
        follow=args.follow,
        print_states=not args.no_print,
        output=output,
        mapping=mapping,
        timeout=args.timeout,
        stop_event=stop,
        log=_stderr,
    )

    server = None
    if args.http:
        try:
            server = start_http_server(receiver, args.http, args.http_bind)
        except OSError as exc:
            _stderr(f"[info] 无法启动 HTTP 服务: {exc}")
            return 1
        _stderr(f"[info] HTTP 接口: http://{args.http_bind}:{args.http}/state")

    _stderr(f"[info] remote_joystick {__version__}")
    _stderr(
        f"[info] 虚拟手柄: {output.name}"
        + ("（仅输出 JSON）" if output.name == "none" else "")
    )
    _stderr(
        f"[info] 映射: {mapping_file if mapping_file is not None else '内置默认'}"
    )
    if args.no_print:
        output_mode = "关闭"
    else:
        output_mode = "开启（10 Hz）"
    _stderr(f"[info] 数据打印: {output_mode}")
    exit_code = 0
    try:
        receiver.run()
    except KeyboardInterrupt:
        receiver.stop()
    except OSError as exc:
        _stderr(f"[info] 无法监听 udp://{args.bind}:{args.port}: {exc}")
        exit_code = 1
    finally:
        receiver.stop()
        if server is not None:
            try:
                server.shutdown()
            except Exception:
                pass
    return exit_code


# ---------------------------------------------------------------------- 解析
def _add_env_option(parser: argparse.ArgumentParser, default: Any) -> None:
    parser.add_argument(
        "--env",
        default=default,
        metavar="PATH",
        help=".env 配置文件路径（默认自动查找 ./.env）",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="remote_joystick",
        description="通过局域网传输游戏手柄数据（JSON over UDP）",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"remote_joystick {__version__}")
    _add_env_option(parser, None)
    sub = parser.add_subparsers(dest="command", required=True)

    send = sub.add_parser(
        "send",
        help="读取本机手柄并发送 JSON",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    _add_env_option(send, argparse.SUPPRESS)
    send.add_argument(
        "--host",
        default=env_config.get_str("RJS_HOST"),
        help=f"接收端 IP（默认广播 {BROADCAST_ADDRESS}）",
    )
    send.add_argument(
        "--port", type=int, default=env_config.get_int("RJS_PORT", DEFAULT_PORT), help="接收端 UDP 端口"
    )
    send.add_argument(
        "--input",
        choices=("auto", "pygame", "evdev", "demo"),
        default=env_config.get_str("RJS_INPUT", "auto"),
        help="输入后端",
    )
    send.add_argument(
        "--device",
        default=env_config.get_str("RJS_DEVICE"),
        help="手柄序号（pygame）或 /dev/input/eventX（evdev）",
    )
    send.add_argument("--list", action="store_true", help="列出本机手柄后退出")
    send.add_argument(
        "--probe",
        action="store_true",
        help="实时打印该手柄的全部原始轴/键（不做映射，排错用）",
    )
    send.add_argument("--hz", type=float, default=env_config.get_float("RJS_HZ", DEFAULT_HZ), help="发送频率")
    send.add_argument(
        "--deadzone", type=float, default=env_config.get_float("RJS_DEADZONE", 0.0), help="摇杆死区（0~1）"
    )
    send.add_argument(
        "--heartbeat",
        type=float,
        default=env_config.get_float("RJS_HEARTBEAT", HEARTBEAT_INTERVAL),
        help="无变化时的心跳间隔（秒）",
    )
    send.add_argument(
        "--print",
        dest="print_out",
        choices=("off", "on"),
        default=_sender_print_default(),
        help="同步打印发出的状态（单行，10 Hz）",
    )
    send.add_argument(
        "--name", default=env_config.get_str("RJS_NAME"), help="发送端显示名称（默认主机名）"
    )
    send.set_defaults(func=cmd_send)

    recv = sub.add_parser(
        "recv",
        help="接收 JSON，并可选映射为虚拟手柄",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    _add_env_option(recv, argparse.SUPPRESS)
    recv.add_argument("--bind", default=env_config.get_str("RJS_BIND", "0.0.0.0"), help="监听地址")
    recv.add_argument(
        "--port", type=int, default=env_config.get_int("RJS_PORT", DEFAULT_PORT), help="监听 UDP 端口"
    )
    recv.add_argument(
        "--output",
        choices=("auto", "none", "uinput", "vgamepad", "macos"),
        default=env_config.get_str("RJS_OUTPUT", "auto"),
        help="虚拟设备后端（none 表示只输出 JSON）",
    )
    recv.add_argument(
        "--no-print",
        action="store_true",
        default=env_config.get_bool("RJS_NO_PRINT", False),
        help="不输出终端状态",
    )
    recv.add_argument(
        "--http",
        type=int,
        default=env_config.get_int("RJS_HTTP_PORT", 0),
        metavar="PORT",
        help="同时提供 HTTP JSON 接口",
    )
    recv.add_argument(
        "--http-bind", default=env_config.get_str("RJS_HTTP_BIND", "0.0.0.0"), help="HTTP 监听地址"
    )
    recv.add_argument(
        "--follow",
        default=env_config.get_str("RJS_FOLLOW", "latest"),
        help="跟随哪个发送端：latest / 发送端名字 / 发送端 id",
    )
    recv.add_argument(
        "--timeout",
        type=float,
        default=env_config.get_float("RJS_TIMEOUT", SENDER_TIMEOUT),
        help="发送端离线判定时间（秒）",
    )
    recv.set_defaults(func=cmd_recv)

    return parser


def main(argv: list[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    try:
        env_file = env_config.load_dotenv(_extract_env_path(args_list))
    except (OSError, ValueError) as exc:
        _stderr(f"[info] {exc}")
        return 2
    if env_file is not None:
        _stderr(f"[info] 已加载配置: {env_file}")

    parser = build_parser()
    args = parser.parse_args(args_list)
    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        return 0


def send_main() -> None:
    raise SystemExit(main(["send"] + sys.argv[1:]))


def recv_main() -> None:
    raise SystemExit(main(["recv"] + sys.argv[1:]))


if __name__ == "__main__":
    raise SystemExit(main())
