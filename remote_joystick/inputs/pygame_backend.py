"""基于 pygame（SDL2）的输入后端，Windows / macOS / Linux 通用。

优先使用 SDL2 的 GameController API（pygame >= 2.5 自带
``pygame._sdl2.controller``）：它能给出"语义化"的轴/键，USB 与蓝牙手柄
都走同一条 SDL 驱动链路。若控制器无法识别，则回退到通用 Joystick API。
"""

from __future__ import annotations

import os
import sys
import time
from typing import Any

from ..mapping import PAD_BUTTONS
from .base import InputDevice, InputError, InputSnapshot

# 避免 pygame 导入时打印横幅
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

_CONTROLLER_BUTTONS = (
    ("a", "CONTROLLER_BUTTON_A"),
    ("b", "CONTROLLER_BUTTON_B"),
    ("x", "CONTROLLER_BUTTON_X"),
    ("y", "CONTROLLER_BUTTON_Y"),
    ("lb", "CONTROLLER_BUTTON_LEFTSHOULDER"),
    ("rb", "CONTROLLER_BUTTON_RIGHTSHOULDER"),
    ("back", "CONTROLLER_BUTTON_BACK"),
    ("start", "CONTROLLER_BUTTON_START"),
    ("guide", "CONTROLLER_BUTTON_GUIDE"),
    ("ls", "CONTROLLER_BUTTON_LEFTSTICK"),
    ("rs", "CONTROLLER_BUTTON_RIGHTSTICK"),
)


def _init_sdl():
    # 只有无头 Linux 才用 dummy 驱动
    if sys.platform.startswith("linux"):
        os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
        os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
    os.environ.setdefault("SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", "1")
    try:
        import pygame
    except ImportError as exc:  # pragma: no cover - 环境问题
        raise InputError("未安装 pygame（pip install pygame），无法使用 pygame 输入后端") from exc

    try:
        pygame.display.init()  # 无头环境下 pygame.event.pump() 需要视频子系统
    except Exception:
        pass
    # 重新枚举：热插拔后 SDL 的列表可能还是旧的，quit + init 强制刷新
    try:
        pygame.joystick.quit()
    except Exception:
        pass
    pygame.joystick.init()
    try:
        pygame.event.pump()  # 不泵事件的话，热插拔新增的设备不会出现在列表里
    except Exception:
        pass
    module = _controller_module()
    if module is not None:
        try:
            module.init()
        except Exception:
            pass
    return pygame


def _controller_module():
    """返回 ``pygame._sdl2.controller``；老版本 pygame 没有该模块时返回 None。"""
    try:
        from pygame._sdl2 import controller
    except Exception:
        return None
    if not hasattr(controller, "get_count") or not hasattr(controller, "is_controller"):
        return None
    return controller


def _controller_attached(handle: Any) -> bool:
    """SDL 是否还持有这个控制器。

    ``Controller.attached`` 在 pygame 里是**方法**（不是属性），直接 ``getattr``
    会拿到方法对象（永远为真），必须真正调用才能检测到拔线。
    """
    value = getattr(handle, "attached", None)
    try:
        return bool(value() if callable(value) else value)
    except Exception:
        return False


def _trigger(value: float) -> float:
    """归一化后的扳机（0.0~1.0）转成协议约定的 -1~1。"""
    return max(-1.0, min(1.0, value * 2.0 - 1.0))


def _clamp(value: float) -> float:
    return max(-1.0, min(1.0, float(value)))


def _normalize_axis(value: Any) -> float:
    """把 pygame 的轴值归一化到 [-1, 1]。

    ``pygame._sdl2.controller.Controller.get_axis()`` 返回的是 **int16 原始值**
    （-32768~32767，扳机为 0~32767），并不是文档里说的 -1~1；直接用会把摇杆
    变成"数字量"。某些版本/平台若已归一化，这里也兼容。
    """
    number = float(value)
    if abs(number) > 1.0:
        number /= 32767.0
    return _clamp(number)


def list_devices() -> list[dict[str, Any]]:
    """列出当前可用的手柄（pygame 视角）。"""
    pygame = _init_sdl()
    module = _controller_module()
    devices: list[dict[str, Any]] = []
    for index in range(pygame.joystick.get_count()):
        try:
            joystick = pygame.joystick.Joystick(index)
            joystick.init()
            entry: dict[str, Any] = {
                "index": index,
                "name": joystick.get_name() or f"joystick-{index}",
                "guid": joystick.get_guid() or "",
                "axes": joystick.get_numaxes(),
                "buttons": joystick.get_numbuttons(),
                "hats": joystick.get_numhats(),
                "gamecontroller": False,
            }
            joystick.quit()
        except Exception as exc:  # pragma: no cover - 依赖运行环境
            devices.append({"index": index, "name": f"<无法打开: {exc}>"})
            continue
        if module is not None:
            try:
                entry["gamecontroller"] = bool(module.is_controller(index))
            except Exception:
                pass
        devices.append(entry)
    return devices


def probe(index: int | str = 0, interval: float = 0.1) -> None:
    """实时打印某个手柄的**全部**原始轴/键/帽（走底层 Joystick API，不做任何映射）。

    用于判断"某个控件到底有没有上报"：如果拨动摇杆时下面的下标都不变，
    说明系统/驱动层就没收到该控件，与本程序无关。
    """
    pygame = _init_sdl()
    count = pygame.joystick.get_count()
    if count == 0:
        raise InputError("没有检测到手柄（pygame.joystick 为空），请确认已连接并被系统识别")

    idx = int(index)
    if not 0 <= idx < count:
        raise InputError(f"手柄序号 {idx} 超出范围（共 {count} 个）")

    joystick = pygame.joystick.Joystick(idx)
    joystick.init()
    module = _controller_module()
    recognized = False
    if module is not None:
        try:
            recognized = bool(module.is_controller(idx))
        except Exception:
            recognized = False

    print(
        f"设备 {idx}: {joystick.get_name() or '?'}  "
        f"axes={joystick.get_numaxes()} buttons={joystick.get_numbuttons()} "
        f"hats={joystick.get_numhats()}  GameController={recognized}"
    )
    if recognized and module is not None:
        try:
            handle = module.Controller(idx)
            try:
                mapping = handle.get_mapping()
            finally:
                handle.quit()
            if isinstance(mapping, dict) and mapping:
                print("SDL 映射: " + " ".join(f"{key}={value}" for key, value in mapping.items()))
        except Exception:
            pass
    print("逐个拨动摇杆/扳机、按按键，看哪个下标在变；Ctrl+C 退出", flush=True)

    try:
        while True:
            try:
                pygame.event.pump()
            except Exception:
                pass
            axes = " ".join(
                f"{i}:{joystick.get_axis(i):+.3f}" for i in range(joystick.get_numaxes())
            )
            pressed = ",".join(
                str(i) for i in range(joystick.get_numbuttons()) if joystick.get_button(i)
            )
            hats = " ".join(
                f"{i}:{tuple(joystick.get_hat(i))}" for i in range(joystick.get_numhats())
            )
            print(
                f"axes  {axes or '-'}    btn {pressed or '-'}    hat {hats or '-'}",
                flush=True,
            )
            time.sleep(max(0.02, float(interval)))
    except KeyboardInterrupt:
        pass
    finally:
        try:
            joystick.quit()
        except Exception:
            pass


class PygameInput(InputDevice):
    """读取一个 pygame 手柄。``index`` 是设备序号（默认 0）。"""

    def __init__(self, index: int | str = 0) -> None:
        self._pygame = _init_sdl()
        self._controller = _controller_module()
        self._index = int(index)
        self._handle = None
        self._joystick = None
        self._using_controller = False
        self._button_constants: list[tuple[str, int]] = []
        self._instance_id: int = -1
        self._open_count: int = 0

        if self._controller is not None and self._controller.get_count() > 0:
            try:
                self._open_controller()
                return
            except Exception:
                self._handle = None
        self._open_joystick()

    # ------------------------------------------------------------------ 打开设备
    def _open_controller(self) -> None:
        module = self._controller
        pygame = self._pygame
        handle = module.Controller(self._index)
        handle.init()
        self._handle = handle
        self._using_controller = True
        self.is_gamecontroller = True
        self.name = handle.name or f"controller-{self._index}"
        self.guid = ""
        self._instance_id = int(getattr(handle, "id", -1))
        self._open_count = pygame.joystick.get_count()
        self.axis_names = ["lx", "ly", "rx", "ry", "lt", "rt"]
        self.button_names = list(PAD_BUTTONS)
        self.hat_names = ["hat0"]

        constants = []
        for target, const_name in _CONTROLLER_BUTTONS:
            const = getattr(self._pygame, const_name, None)
            if const is not None:
                constants.append((target, const))
        self._button_constants = constants

    def _open_joystick(self) -> None:
        pygame = self._pygame
        pygame.joystick.init()
        try:
            pygame.event.pump()  # 刷新设备列表，否则刚插上的手柄看不到
        except Exception:
            pass
        if self._index >= pygame.joystick.get_count():
            raise InputError(
                f"没有找到手柄（索引 {self._index}）。"
                "请确认手柄已连接，或用 `--list` 查看设备列表。"
            )
        try:
            joystick = pygame.joystick.Joystick(self._index)
            joystick.init()
        except Exception as exc:
            raise InputError(f"无法打开手柄 {self._index}: {exc}") from exc

        self._joystick = joystick
        self._using_controller = False
        self.is_gamecontroller = False
        self.name = joystick.get_name() or f"joystick-{self._index}"
        self._instance_id = int(joystick.get_instance_id())
        self._open_count = pygame.joystick.get_count()
        try:
            self.guid = joystick.get_guid() or ""
        except Exception:
            self.guid = ""

        n_axes = joystick.get_numaxes()
        n_buttons = joystick.get_numbuttons()
        n_hats = joystick.get_numhats()

        self.axis_names = ["lx", "ly", "rx", "ry", "lt", "rt"][:n_axes]
        self.axis_names += [f"axis{i}" for i in range(len(self.axis_names), n_axes)]
        self.button_names = list(PAD_BUTTONS)[:n_buttons]
        self.button_names += [f"btn{i}" for i in range(len(self.button_names), n_buttons)]
        self.hat_names = [f"hat{i}" for i in range(n_hats)]

    # ------------------------------------------------------------------ 读取
    def poll(self) -> InputSnapshot:
        try:
            self._pygame.event.pump()
        except Exception:
            pass
        if not self._device_present():
            raise InputError("手柄已断开")
        if self._using_controller:
            return self._poll_controller()
        return self._poll_joystick()

    def _device_present(self) -> bool:
        """SDL 层面确认设备还在（热插拔检测）。"""
        if self._using_controller:
            return _controller_attached(self._handle)
        joystick = self._joystick
        if joystick is None:
            return False
        try:
            if not joystick.get_init():
                return False
            count = self._pygame.joystick.get_count()
            if count == 0:
                return False
            if count == self._open_count:
                return True  # 数量没变，不每帧枚举
            alive = {
                self._pygame.joystick.Joystick(i).get_instance_id()
                for i in range(count)
            }
        except Exception:
            return True  # 查询本身失败时不误判为断开
        return self._instance_id in alive

    def _poll_controller(self) -> InputSnapshot:
        module = self._controller
        pygame = self._pygame
        handle = self._handle
        if handle is None or not _controller_attached(handle):
            raise InputError("手柄已断开")

        try:
            module.update()
            axes = [
                _normalize_axis(handle.get_axis(pygame.CONTROLLER_AXIS_LEFTX)),
                _normalize_axis(handle.get_axis(pygame.CONTROLLER_AXIS_LEFTY)),
                _normalize_axis(handle.get_axis(pygame.CONTROLLER_AXIS_RIGHTX)),
                _normalize_axis(handle.get_axis(pygame.CONTROLLER_AXIS_RIGHTY)),
                _trigger(_normalize_axis(handle.get_axis(pygame.CONTROLLER_AXIS_TRIGGERLEFT))),
                _trigger(_normalize_axis(handle.get_axis(pygame.CONTROLLER_AXIS_TRIGGERRIGHT))),
            ]
            buttons = [1 if handle.get_button(const) else 0 for _, const in self._button_constants]

            dpad = {
                "up": bool(handle.get_button(pygame.CONTROLLER_BUTTON_DPAD_UP)),
                "down": bool(handle.get_button(pygame.CONTROLLER_BUTTON_DPAD_DOWN)),
                "left": bool(handle.get_button(pygame.CONTROLLER_BUTTON_DPAD_LEFT)),
                "right": bool(handle.get_button(pygame.CONTROLLER_BUTTON_DPAD_RIGHT)),
            }
        except Exception as exc:
            raise InputError(f"读取手柄失败: {exc}") from exc

        hat_x = int(dpad["right"]) - int(dpad["left"])
        hat_y = int(dpad["down"]) - int(dpad["up"])
        return InputSnapshot(
            axes=[round(value, 4) for value in axes],
            buttons=buttons,
            hats=[[hat_x, hat_y]],
        )

    def _poll_joystick(self) -> InputSnapshot:
        joystick = self._joystick
        if joystick is None or not joystick.get_init():
            raise InputError("手柄已断开")
        try:
            axes = [_clamp(joystick.get_axis(i)) for i in range(len(self.axis_names))]
            buttons = [1 if joystick.get_button(i) else 0 for i in range(len(self.button_names))]
            hats: list[list[int]] = []
            for index in range(len(self.hat_names)):
                hat_x, hat_y = joystick.get_hat(index)
                # pygame 的 hat y 轴向上为正，协议约定向下为正
                hats.append([int(hat_x), -int(hat_y)])
        except Exception as exc:
            raise InputError(f"读取手柄失败: {exc}") from exc
        return InputSnapshot(
            axes=[round(value, 4) for value in axes],
            buttons=buttons,
            hats=hats,
        )

    def close(self) -> None:
        for handle in (self._handle, self._joystick):
            if handle is not None:
                try:
                    handle.quit()
                except Exception:
                    pass
        self._handle = None
        self._joystick = None
