"""Linux evdev 输入后端（直接读 ``/dev/input/event*``）。

适合不想依赖 SDL 的场景；USB 与蓝牙手柄都由内核 input 子系统统一暴露。
需要当前用户对设备节点有读权限（通常在 ``input`` 组里）。
"""

from __future__ import annotations

import select
from typing import Any

from .base import InputDevice, InputError, InputSnapshot

# 逻辑轴 → 候选 ABS 代码
_AXIS_ALIASES: dict[str, tuple[str, ...]] = {
    "lx": ("ABS_X",),
    "ly": ("ABS_Y",),
    "rx": ("ABS_RX",),
    "ry": ("ABS_RY",),
    "lt": ("ABS_Z", "ABS_BRAKE"),
    "rt": ("ABS_RZ", "ABS_GAS"),
}

# 逻辑按键 → 候选 KEY 代码（Xbox 物理位置，与 SDL 一致）
_BUTTON_ALIASES: dict[str, tuple[str, ...]] = {
    "a": ("BTN_SOUTH", "BTN_A"),
    "b": ("BTN_EAST", "BTN_B"),
    "x": ("BTN_NORTH", "BTN_X"),
    "y": ("BTN_WEST", "BTN_Y"),
    "lb": ("BTN_TL",),
    "rb": ("BTN_TR",),
    "back": ("BTN_SELECT", "BTN_BACK"),
    "start": ("BTN_START",),
    "guide": ("BTN_MODE",),
    "ls": ("BTN_THUMBL",),
    "rs": ("BTN_THUMBR",),
}

_DPAD_ALIASES: dict[str, tuple[int, int]] = {
    "BTN_DPAD_UP": (0, -1),
    "BTN_DPAD_DOWN": (0, 1),
    "BTN_DPAD_LEFT": (-1, 0),
    "BTN_DPAD_RIGHT": (1, 0),
}


def _code(ecodes: Any, *names: str) -> int | None:
    for name in names:
        value = getattr(ecodes, name, None)
        if isinstance(value, int):
            return value
    return None


def _normalize(value: float, info: Any) -> float:
    """按 AbsInfo 的 min/mid/max 归一化到 [-1, 1]。"""
    if info is None:
        return 0.0
    low = float(info.min)
    high = float(info.max)
    if high <= low:
        return 0.0
    mid = low + (high - low) / 2.0
    span = max(mid - low, high - mid)
    if span <= 0:
        return 0.0
    result = (float(value) - mid) / span
    return max(-1.0, min(1.0, result))


def _flatten(items: Any) -> set[int]:
    codes: set[int] = set()
    for item in items or ():
        if isinstance(item, (tuple, list)):
            if item:
                codes.add(int(item[0]))
        else:
            codes.add(int(item))
    return codes


class EvdevInput(InputDevice):
    """读取 ``/dev/input/eventX``。"""

    def __init__(self, path: str | int) -> None:
        try:
            from evdev import InputDevice as EvdevDevice
            from evdev import ecodes
        except ImportError as exc:
            raise InputError("未安装 evdev（pip install evdev），无法使用 evdev 输入后端") from exc

        self._ecodes = ecodes
        self._abs_values: dict[int, int] = {}
        self._key_values: dict[int, int] = {}
        self._slots: list[tuple[str, int, Any]] = []
        self._button_slots: list[tuple[str, int]] = []
        self._hat_codes: tuple[int | None, int | None] = (None, None)
        self._hat_from_buttons = False
        self._dpad_buttons: dict[int, tuple[int, int]] = {}

        try:
            device = EvdevDevice(str(path))
        except Exception as exc:
            raise InputError(
                f"无法打开输入设备 {path}: {exc}\n"
                "提示：需要读权限（把当前用户加入 input 组），或用 `sudo` / udev 规则。"
            ) from exc

        self._device = device
        self.path = device.path
        self.name = device.name or str(path)
        self.guid = ""

        try:
            self._setup()
        except InputError:
            device.close()
            raise
        except Exception as exc:
            device.close()
            raise InputError(f"解析设备能力失败: {exc}") from exc

    # ------------------------------------------------------------------ 初始化
    def _setup(self) -> None:
        ecodes = self._ecodes
        caps = self._device.capabilities(absinfo=True)

        abs_caps: dict[int, Any] = {}
        for item in caps.get(ecodes.EV_ABS, []) or ():
            if isinstance(item, (tuple, list)):
                code = int(item[0])
                info = item[1] if len(item) > 1 else None
            else:
                code, info = int(item), None
            abs_caps[code] = info

        key_caps = _flatten(caps.get(ecodes.EV_KEY, []))

        for target, aliases in _AXIS_ALIASES.items():
            for name in aliases:
                code = _code(ecodes, name)
                if code is not None and code in abs_caps:
                    self._slots.append((target, code, abs_caps[code]))
                    self._abs_values.setdefault(code, _initial_value(abs_caps[code]))
                    break

        if not self._slots:
            raise InputError(f"{self.path} 没有可用的摇杆/扳机轴，可能不是手柄设备")

        for target, aliases in _BUTTON_ALIASES.items():
            for name in aliases:
                code = _code(ecodes, name)
                if code is not None and code in key_caps:
                    self._button_slots.append((target, code))
                    self._key_values.setdefault(code, 0)
                    break

        hat_x = _code(ecodes, "ABS_HAT0X")
        hat_y = _code(ecodes, "ABS_HAT0Y")
        if hat_x in abs_caps or hat_y in abs_caps:
            self._hat_codes = (
                hat_x if hat_x in abs_caps else None,
                hat_y if hat_y in abs_caps else None,
            )
            if self._hat_codes[0] is not None:
                self._abs_values.setdefault(self._hat_codes[0], 0)
            if self._hat_codes[1] is not None:
                self._abs_values.setdefault(self._hat_codes[1], 0)
            self.hat_names = ["hat0"]
        else:
            for code_name, direction in _DPAD_ALIASES.items():
                code = _code(ecodes, code_name)
                if code is not None and code in key_caps:
                    self._dpad_buttons[code] = direction
                    self._key_values.setdefault(code, 0)
            if self._dpad_buttons:
                self._hat_from_buttons = True
                self.hat_names = ["hat0"]

        self.axis_names = [target for target, _, _ in self._slots]
        self.button_names = [target for target, _ in self._button_slots]

    # ------------------------------------------------------------------ 读取
    def poll(self) -> InputSnapshot:
        ecodes = self._ecodes
        try:
            ready, _, _ = select.select([self._device.fd], [], [], 0)
        except (OSError, ValueError) as exc:
            raise InputError(f"设备 {self.path} 已不可用: {exc}") from exc

        if ready:
            while True:
                try:
                    event = self._device.read_one()
                except BlockingIOError:
                    break
                except OSError as exc:
                    raise InputError(f"读取 {self.path} 失败: {exc}") from exc
                if event is None:
                    break
                if event.type == ecodes.EV_SYN:
                    if event.code == getattr(ecodes, "SYN_DROPPED", -1):
                        self._resync()
                elif event.type == ecodes.EV_ABS:
                    self._abs_values[event.code] = event.value
                elif event.type == ecodes.EV_KEY:
                    self._key_values[event.code] = 1 if event.value else 0

        return self._snapshot()

    def _resync(self) -> None:
        """SYN_DROPPED 之后重新读一遍绝对轴，避免状态错乱。"""
        for _, code, _ in self._slots:
            try:
                self._abs_values[code] = self._device.absinfo(code).value
            except Exception:
                pass

    def _snapshot(self) -> InputSnapshot:
        axes = [
            round(_normalize(self._abs_values.get(code, 0), info), 4)
            for _, code, info in self._slots
        ]
        buttons = [
            1 if self._key_values.get(code, 0) else 0 for _, code in self._button_slots
        ]

        hats: list[list[int]] = []
        if self.hat_names:
            if self._hat_from_buttons:
                hat_x = sum(
                    direction[0]
                    for code, direction in self._dpad_buttons.items()
                    if self._key_values.get(code, 0)
                )
                hat_y = sum(
                    direction[1]
                    for code, direction in self._dpad_buttons.items()
                    if self._key_values.get(code, 0)
                )
            else:
                hat_x = (
                    int(self._abs_values.get(self._hat_codes[0], 0))
                    if self._hat_codes[0] is not None
                    else 0
                )
                hat_y = (
                    int(self._abs_values.get(self._hat_codes[1], 0))
                    if self._hat_codes[1] is not None
                    else 0
                )
            hats.append([max(-1, min(1, hat_x)), max(-1, min(1, hat_y))])

        return InputSnapshot(axes=axes, buttons=buttons, hats=hats)

    def close(self) -> None:
        try:
            self._device.close()
        except Exception:
            pass


def _initial_value(info: Any) -> int:
    value = getattr(info, "value", 0)
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def find_gamepads() -> list[dict[str, Any]]:
    """扫描 ``/dev/input/event*``，返回看起来是手柄的设备。"""
    try:
        from evdev import InputDevice as EvdevDevice
        from evdev import ecodes
        from evdev import list_devices
    except ImportError:
        return []

    gamepad_keys = {
        code
        for code in (
            _code(ecodes, "BTN_SOUTH"),
            _code(ecodes, "BTN_A"),
            _code(ecodes, "BTN_EAST"),
            _code(ecodes, "BTN_TL"),
            _code(ecodes, "BTN_TR"),
            _code(ecodes, "BTN_THUMBL"),
        )
        if code is not None
    }

    found: list[dict[str, Any]] = []
    for path in list_devices():
        try:
            device = EvdevDevice(path)
        except OSError:
            continue
        try:
            caps = device.capabilities(absinfo=False)
            keys = _flatten(caps.get(ecodes.EV_KEY, []))
            abs_codes = _flatten(caps.get(ecodes.EV_ABS, []))
            if not (keys & gamepad_keys):
                continue
            if not {_code(ecodes, "ABS_X"), _code(ecodes, "ABS_Y")} <= abs_codes:
                continue
            found.append(
                {
                    "path": path,
                    "name": device.name or path,
                    "buttons": len(keys),
                    "axes": len(abs_codes),
                }
            )
        except Exception:
            continue
        finally:
            try:
                device.close()
            except Exception:
                pass
    return found
