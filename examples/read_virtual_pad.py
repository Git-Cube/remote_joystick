#!/usr/bin/env python3
"""用 pygame 读取手柄（含接收端创建的虚拟手柄）并打印数据。

用法：

    pip install pygame            # 本项目 .venv 里已经装好了
    python examples/read_virtual_pad.py --list
    python examples/read_virtual_pad.py                 # 自动选 “Remote Joystick”
    python examples/read_virtual_pad.py --index 0
"""

from __future__ import annotations

import argparse
import os
import sys
import time

# 关掉 pygame 的导入横幅
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

import pygame  # noqa: E402  （必须在设环境变量之后导入）


def init_sdl() -> None:
    """Linux 上没有显示器时给 SDL 一个假的视频/音频驱动，否则初始化可能失败。"""
    if sys.platform.startswith("linux"):
        os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
        os.environ.setdefault("SDL_AUDIODRIVER", "dummy")


def open_joysticks() -> list[pygame.joystick.JoystickType]:
    pygame.init()
    pygame.joystick.init()
    joysticks = []
    for index in range(pygame.joystick.get_count()):
        joystick = pygame.joystick.Joystick(index)
        joystick.init()
        joysticks.append(joystick)
    return joysticks


def normalize(value: float) -> float:
    """有的平台/版本 pygame 返回原始 int16（-32768~32767），统一成 -1~1。"""
    if abs(value) > 1.0:
        return max(-1.0, min(1.0, value / 32767.0))
    return max(-1.0, min(1.0, value))


def describe(
    axes: list[float], buttons: list[int], hats: list[tuple[int, int]]
) -> str:
    axes_text = " ".join(f"ax{i}{value:+.2f}" for i, value in enumerate(axes))
    pressed = [str(i) for i, on in enumerate(buttons) if on]
    hats_text = " ".join(f"({x:+d},{y:+d})" for x, y in hats) or "-"
    return f"{axes_text}  buttons=[{','.join(pressed) or '-'}]  hats=[{hats_text}]"


def main() -> int:
    parser = argparse.ArgumentParser(description="用 pygame 读取手柄并打印数据")
    parser.add_argument("--index", type=int, help="手柄序号（默认按名字自动选）")
    parser.add_argument("--name", default="Remote Joystick", help="自动选择时的名字关键字")
    parser.add_argument("--list", action="store_true", help="列出手柄后退出")
    parser.add_argument("--hz", type=float, default=30.0, help="轮询频率，默认 30 Hz")
    args = parser.parse_args()

    init_sdl()
    joysticks = open_joysticks()
    if not joysticks:
        print(
            "[info] 没检测到手柄；先运行 "
            "python -m remote_joystick recv --output uinput（Windows 用 vgamepad）",
            file=sys.stderr,
        )
        return 2

    if args.list:
        for joystick in joysticks:
            print(
                f"[{joystick.get_id()}] {joystick.get_name()}  "
                f"axes={joystick.get_numaxes()} buttons={joystick.get_numbuttons()} "
                f"hats={joystick.get_numhats()}"
            )
        return 0

    index = args.index
    if index is None:
        match = next(
            (j for j in joysticks if args.name.lower() in j.get_name().lower()), None
        )
        joystick = match or joysticks[0]
    else:
        joystick = joysticks[index]

    print(f"[info] 手柄 [{joystick.get_id()}] {joystick.get_name()}（Ctrl+C 退出）", file=sys.stderr)
    period = 1.0 / max(1.0, args.hz)
    last = None
    try:
        while True:
            pygame.event.pump()
            axes = [normalize(joystick.get_axis(i)) for i in range(joystick.get_numaxes())]
            buttons = [joystick.get_button(i) for i in range(joystick.get_numbuttons())]
            hats = [joystick.get_hat(i) for i in range(joystick.get_numhats())]
            signature = (tuple(round(v, 3) for v in axes), tuple(buttons), tuple(hats))
            if signature != last:
                last = signature
                print(f"{time.strftime('%H:%M:%S')}  {describe(axes, buttons, hats)}", flush=True)
            time.sleep(period)
    except KeyboardInterrupt:
        pass
    finally:
        pygame.quit()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
