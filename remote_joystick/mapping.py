"""把手柄原始状态转换成统一的 ``PadState`` 模型。

发送端只负责上报原始数组 + 名字；接收端用这里的映射表决定
"哪个轴 → 虚拟手柄的哪个轴"、"哪个按键 → 哪个按钮"，
因此不同平台/不同手柄之间不需要改代码，改映射文件即可。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

# 逻辑轴
STICK_AXES = ("left_x", "left_y", "right_x", "right_y")
TRIGGER_AXES = ("left_trigger", "right_trigger")
PAD_AXES = STICK_AXES + TRIGGER_AXES

# 逻辑按键（十字键由 hats 推导）
PAD_BUTTONS = ("a", "b", "x", "y", "lb", "rb", "back", "start", "guide", "ls", "rs")
DPAD_BUTTONS = ("dpad_up", "dpad_down", "dpad_left", "dpad_right")
ALL_BUTTONS = PAD_BUTTONS + DPAD_BUTTONS

DEFAULT_DEADZONE = 0.0

#: 默认映射（名字优先，下标兜底）
DEFAULT_MAPPING: dict[str, Any] = {
    "deadzone": DEFAULT_DEADZONE,
    "axes": {
        "left_x": {"name": "lx", "index": 0},
        "left_y": {"name": "ly", "index": 1},
        "right_x": {"name": "rx", "index": 2},
        "right_y": {"name": "ry", "index": 3},
        "left_trigger": {"name": "lt", "index": 4},
        "right_trigger": {"name": "rt", "index": 5},
    },
    "buttons": {
        "a": {"name": "a", "index": 0},
        "b": {"name": "b", "index": 1},
        "x": {"name": "x", "index": 2},
        "y": {"name": "y", "index": 3},
        "lb": {"name": "lb", "index": 4},
        "rb": {"name": "rb", "index": 5},
        "back": {"name": "back", "index": 6},
        "start": {"name": "start", "index": 7},
        "guide": {"name": "guide", "index": 8},
        "ls": {"name": "ls", "index": 9},
        "rs": {"name": "rs", "index": 10},
    },
    "dpad": {
        "hat": {"name": "hat0", "index": 0},
        "threshold": 0.5,
    },
}


@dataclass(frozen=True)
class PadState:
    """虚拟手柄的一帧状态（与平台无关）。"""

    left_x: float = 0.0
    left_y: float = 0.0
    right_x: float = 0.0
    right_y: float = 0.0
    left_trigger: float = 0.0
    right_trigger: float = 0.0
    buttons: frozenset[str] = frozenset()

    def pressed(self, name: str) -> bool:
        return name in self.buttons

    def is_neutral(self) -> bool:
        if self.buttons:
            return False
        return not any(
            abs(value) > 1e-6
            for value in (
                self.left_x,
                self.left_y,
                self.right_x,
                self.right_y,
                self.left_trigger,
                self.right_trigger,
            )
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "left_x": round(self.left_x, 4),
            "left_y": round(self.left_y, 4),
            "right_x": round(self.right_x, 4),
            "right_y": round(self.right_y, 4),
            "left_trigger": round(self.left_trigger, 4),
            "right_trigger": round(self.right_trigger, 4),
            "buttons": sorted(self.buttons),
        }


def _spec(ref: Any, index: int | None = None, invert: bool = False) -> dict[str, Any] | None:
    """把映射项统一成 ``{"name": ..., "index": ..., "invert": ...}``。"""
    if ref is None:
        return None
    if isinstance(ref, bool):
        raise TypeError("映射项不能是布尔值")
    if isinstance(ref, int):
        return {"name": None, "index": ref, "invert": invert}
    if isinstance(ref, str):
        return {"name": ref, "index": index, "invert": invert}
    if isinstance(ref, Mapping):
        name = ref.get("name")
        idx = ref.get("index", index)
        return {
            "name": None if name is None else str(name),
            "index": None if idx is None else int(idx),
            "invert": bool(ref.get("invert", invert)),
        }
    raise TypeError(f"无法解析的映射项: {ref!r}")


def normalize_mapping(mapping: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """把用户映射（可以只写一部分）合并进默认映射。"""
    user = dict(mapping or {})
    axes_user = user.get("axes") or {}
    buttons_user = user.get("buttons") or {}
    if not isinstance(axes_user, Mapping):
        raise ValueError("mapping.axes 必须是对象")
    if not isinstance(buttons_user, Mapping):
        raise ValueError("mapping.buttons 必须是对象")

    axes: dict[str, dict[str, Any]] = {}
    for target in PAD_AXES:
        spec = _spec(axes_user.get(target, DEFAULT_MAPPING["axes"][target]))
        if spec is not None:
            axes[target] = spec

    buttons: dict[str, dict[str, Any]] = {}
    for target in PAD_BUTTONS:
        spec = _spec(buttons_user.get(target, DEFAULT_MAPPING["buttons"][target]))
        if spec is not None:
            buttons[target] = spec

    dpad_user = user.get("dpad") or {}
    if not isinstance(dpad_user, Mapping):
        raise ValueError("mapping.dpad 必须是对象")
    threshold = dpad_user.get("threshold", DEFAULT_MAPPING["dpad"]["threshold"])

    deadzone = user.get("deadzone", DEFAULT_MAPPING["deadzone"])
    try:
        deadzone_value = float(deadzone)
    except (TypeError, ValueError):
        deadzone_value = DEFAULT_DEADZONE

    return {
        "deadzone": min(max(deadzone_value, 0.0), 0.95),
        "axes": axes,
        "buttons": buttons,
        "dpad": {
            "hat": _spec(dpad_user.get("hat", DEFAULT_MAPPING["dpad"]["hat"])),
            "threshold": min(max(float(threshold), 0.01), 1.0),
        },
    }


def _index_of(names: Mapping[str, int], spec: Mapping[str, Any]) -> int | None:
    name = spec.get("name")
    if name and name in names:
        return names[name]
    index = spec.get("index")
    return None if index is None else int(index)


def _read(values: list[Any], spec: Mapping[str, Any], names: Mapping[str, int]) -> float | None:
    index = _index_of(names, spec)
    if index is None or not (0 <= index < len(values)):
        return None
    try:
        return float(values[index])
    except (TypeError, ValueError):
        return None


def _read_pair(
    values: list[Any], spec: Mapping[str, Any], names: Mapping[str, int]
) -> tuple[int, int] | None:
    index = _index_of(names, spec)
    if index is None or not (0 <= index < len(values)):
        return None
    pair = values[index]
    if not isinstance(pair, (list, tuple)) or len(pair) < 2:
        return None
    try:
        return int(pair[0]), int(pair[1])
    except (TypeError, ValueError):
        return None


def _apply_deadzone(value: float, deadzone: float) -> float:
    if deadzone <= 0.0 or abs(value) >= 1.0:
        return value
    if abs(value) <= deadzone:
        return 0.0
    sign = 1.0 if value > 0 else -1.0
    return sign * (abs(value) - deadzone) / (1.0 - deadzone)


def _clamp(value: float, low: float, high: float) -> float:
    if value < low:
        return low
    if value > high:
        return high
    return value


def resolve_pad(state: Mapping[str, Any], mapping: Mapping[str, Any] | None = None) -> PadState:
    """把一条 state 消息（最好带有 ``*_names``）解析成 :class:`PadState`。"""
    spec = normalize_mapping(mapping)

    axes = list(state.get("axes") or ())
    buttons = list(state.get("buttons") or ())
    hats = list(state.get("hats") or ())
    axis_names = {str(name): i for i, name in enumerate(state.get("axis_names") or ())}
    button_names = {str(name): i for i, name in enumerate(state.get("button_names") or ())}
    hat_names = {str(name): i for i, name in enumerate(state.get("hat_names") or ())}

    deadzone = float(spec["deadzone"])

    def read_axis(target: str) -> float:
        item = spec["axes"].get(target)
        if item is None:
            return 0.0
        value = _read(axes, item, axis_names)
        if value is None:
            return 0.0
        value = _clamp(value, -1.0, 1.0)
        return -value if item["invert"] else value

    pressed: set[str] = set()
    for target in PAD_BUTTONS:
        item = spec["buttons"].get(target)
        if item is None:
            continue
        value = _read(buttons, item, button_names)
        if value is not None and value > 0.5:
            pressed.add(target)

    hat_spec = spec["dpad"]["hat"]
    if hat_spec is not None:
        pair = _read_pair(hats, hat_spec, hat_names)
        if pair is not None:
            threshold = float(spec["dpad"]["threshold"])
            hat_x, hat_y = pair
            if hat_x <= -threshold:
                pressed.add("dpad_left")
            elif hat_x >= threshold:
                pressed.add("dpad_right")
            if hat_y <= -threshold:
                pressed.add("dpad_up")
            elif hat_y >= threshold:
                pressed.add("dpad_down")

    return PadState(
        left_x=_apply_deadzone(read_axis("left_x"), deadzone),
        left_y=_apply_deadzone(read_axis("left_y"), deadzone),
        right_x=_apply_deadzone(read_axis("right_x"), deadzone),
        right_y=_apply_deadzone(read_axis("right_y"), deadzone),
        left_trigger=_clamp((read_axis("left_trigger") + 1.0) / 2.0, 0.0, 1.0),
        right_trigger=_clamp((read_axis("right_trigger") + 1.0) / 2.0, 0.0, 1.0),
        buttons=frozenset(pressed),
    )
