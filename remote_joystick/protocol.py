"""remote_joystick 线路协议。

一条消息就是一个 JSON 对象，放在一个 UDP 数据报里发送（UTF-8，无换行）。
稳定状态下有三种消息：

``hello``
    宣告发送端身份、手柄名称，以及 ``axes`` / ``buttons`` / ``hats``
    三个原始数组每一格的含义。接收端据此按名字映射（不依赖顺序）。
``state``
    手柄当前状态，按固定频率发送。
``bye``
    发送端主动退出。

数据约定：

* ``version`` 协议版本字符串，形如 ``"1.0"``（主版本.小版本）。
  主版本不同 = 不兼容；小版本只做向后兼容的增量。
* ``axes``    浮点数组，范围 ``[-1.0, 1.0]``。
  摇杆 -1 左/上，+1 右/下；扳机 -1 松开，+1 按到底。
* ``buttons`` 整数数组（0/1），顺序由 ``hello.button_names`` 给出。
* ``hats``    ``[x, y]`` 整数对，取值 ``{-1, 0, 1}``，也就是十字键。
"""

from __future__ import annotations

import json
import time
from typing import Any, Iterable, Mapping, Sequence

#: 协议版本（主.小）
PROTOCOL_VERSION = "1.0"

#: 兼容性：主版本必须一致
PROTOCOL_MAJOR = 1

MAX_AXES = 32
MAX_BUTTONS = 64
MAX_HATS = 8
MAX_TEXT = 128

MSG_HELLO = "hello"
MSG_STATE = "state"
MSG_BYE = "bye"
MESSAGE_TYPES = (MSG_HELLO, MSG_STATE, MSG_BYE)


class ProtocolError(ValueError):
    """收到的数据不是合法的协议消息。"""


def _parse_version(value: Any) -> tuple[int, int] | None:
    """把 ``"1.0"`` / ``1`` / ``1.5`` 解析成 ``(major, minor)``。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        text = str(value)
    elif isinstance(value, float):
        text = repr(value)
    elif isinstance(value, str):
        text = value.strip()
    else:
        return None

    parts = text.split(".")
    if not text or len(parts) > 2:
        return None
    numbers: list[int] = []
    for part in parts:
        if not part.isdigit():
            return None
        numbers.append(int(part))
    major = numbers[0]
    minor = numbers[1] if len(parts) > 1 else 0
    return major, minor


def _finite(value: Any) -> float | None:
    """转成有限浮点数；布尔值、NaN、Infinity 都返回 None。"""
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _clamp(value: float, low: float, high: float) -> float:
    if value < low:
        return low
    if value > high:
        return high
    return value


def _text(value: Any, default: str = "") -> str:
    if value is None:
        return default
    return str(value)[:MAX_TEXT]


def _items(value: Any, limit: int) -> list[Any]:
    if not isinstance(value, (list, tuple)):
        return []
    return list(value[:limit])


def _array(message: Mapping[str, Any], key: str, limit: int) -> list[Any]:
    """取数组字段；缺失视为空，类型不对则视为协议错误。"""
    value = message.get(key)
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise ProtocolError(f"{key} 必须是数组")
    return list(value[:limit])


def _count(value: Any, limit: int) -> int:
    number = _finite(value)
    if number is None or number <= 0:
        return 0
    return int(min(number, limit))


def _names(value: Any, count: int, prefix: str) -> list[str]:
    names = [name for name in (_text(item) for item in _items(value, count)) if name]
    while len(names) < count:
        names.append(f"{prefix}{len(names)}")
    return names


def _button_on(raw: Any) -> bool:
    if isinstance(raw, bool):
        return raw
    number = _finite(raw)
    return bool(number is not None and number > 0.5)


def _hat_value(raw: Any) -> int:
    number = _finite(raw)
    if number is None:
        return 0
    return int(round(_clamp(number, -1.0, 1.0)))


def encode(message: Mapping[str, Any]) -> bytes:
    """把消息序列化成紧凑 JSON 字节串（单播/广播都直接用它）。"""
    return json.dumps(dict(message), separators=(",", ":"), allow_nan=False).encode("utf-8")


def decode(payload: bytes | bytearray | str) -> dict[str, Any]:
    """解析并校验一个数据报；不合法时抛出 :class:`ProtocolError`。"""
    if isinstance(payload, (bytes, bytearray)):
        try:
            payload = bytes(payload).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ProtocolError("数据不是合法 UTF-8") from exc
    try:
        message = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise ProtocolError(f"JSON 解析失败: {exc.msg}") from exc
    return validate(message)


def validate(message: Any) -> dict[str, Any]:
    """校验并清理一条消息，返回只包含已知字段的新字典。"""
    if not isinstance(message, Mapping):
        raise ProtocolError("消息必须是 JSON 对象")

    raw_version = message.get("version", PROTOCOL_VERSION)
    parsed = _parse_version(raw_version)
    if parsed is None:
        raise ProtocolError(f"版本号不合法: {raw_version!r}")
    if parsed[0] != PROTOCOL_MAJOR:
        raise ProtocolError(
            f"不兼容的协议版本: {raw_version!r}"
            f"（本程序支持 {PROTOCOL_VERSION}，主版本必须为 {PROTOCOL_MAJOR}）"
        )

    kind = message.get("type")
    if kind == MSG_STATE:
        return _validate_state(message)
    if kind == MSG_HELLO:
        return _validate_hello(message)
    if kind == MSG_BYE:
        return {
            "version": PROTOCOL_VERSION,
            "type": MSG_BYE,
            "id": _text(message.get("id")),
        }
    raise ProtocolError(f"未知消息类型: {kind!r}")


def _validate_state(message: Mapping[str, Any]) -> dict[str, Any]:
    axes: list[float] = []
    for raw in _array(message, "axes", MAX_AXES):
        value = _finite(raw)
        axes.append(0.0 if value is None else round(_clamp(value, -1.0, 1.0), 4))

    buttons = [1 if _button_on(raw) else 0 for raw in _array(message, "buttons", MAX_BUTTONS)]

    hats: list[list[int]] = []
    for raw in _array(message, "hats", MAX_HATS):
        x = y = 0
        if isinstance(raw, (list, tuple)):
            if raw:
                x = _hat_value(raw[0])
            if len(raw) > 1:
                y = _hat_value(raw[1])
        hats.append([x, y])

    timestamp = _finite(message.get("ts"))
    sequence = _finite(message.get("seq"))
    return {
        "version": PROTOCOL_VERSION,
        "type": MSG_STATE,
        "id": _text(message.get("id")),
        "seq": max(0, int(sequence)) if sequence is not None else 0,
        "ts": time.time() if timestamp is None else timestamp,
        "axes": axes,
        "buttons": buttons,
        "hats": hats,
    }


def _validate_hello(message: Mapping[str, Any]) -> dict[str, Any]:
    device = message.get("device")
    if not isinstance(device, Mapping):
        device = {}

    n_axes = _count(device.get("axes"), MAX_AXES)
    n_buttons = _count(device.get("buttons"), MAX_BUTTONS)
    n_hats = _count(device.get("hats"), MAX_HATS)

    hello: dict[str, Any] = {
        "version": PROTOCOL_VERSION,
        "type": MSG_HELLO,
        "id": _text(message.get("id")),
        "name": _text(message.get("name")),
        "device": {
            "name": _text(device.get("name")),
            "guid": _text(device.get("guid")),
            "axes": n_axes,
            "buttons": n_buttons,
            "hats": n_hats,
            "axis_names": _names(device.get("axis_names"), n_axes, "axis"),
            "button_names": _names(device.get("button_names"), n_buttons, "btn"),
            "hat_names": _names(device.get("hat_names"), n_hats, "hat"),
        },
    }
    interval = _finite(message.get("interval"))
    hello["interval"] = interval if interval and interval > 0 else 0.0
    return hello


def build_hello(
    sender_id: str,
    name: str,
    device: Mapping[str, Any],
    interval: float = 0.0,
) -> dict[str, Any]:
    """构造 hello 消息。``device`` 由输入后端提供（见 InputDevice.device_info）。"""
    return {
        "version": PROTOCOL_VERSION,
        "type": MSG_HELLO,
        "id": sender_id,
        "name": name,
        "interval": round(float(interval), 6),
        "device": {
            "name": _text(device.get("name")),
            "guid": _text(device.get("guid")),
            "axes": len(device.get("axis_names") or ()),
            "buttons": len(device.get("button_names") or ()),
            "hats": len(device.get("hat_names") or ()),
            "axis_names": list(device.get("axis_names") or ()),
            "button_names": list(device.get("button_names") or ()),
            "hat_names": list(device.get("hat_names") or ()),
        },
    }


def build_state(
    sender_id: str,
    seq: int,
    axes: Sequence[float],
    buttons: Sequence[int],
    hats: Iterable[Sequence[int]],
    timestamp: float | None = None,
) -> dict[str, Any]:
    """构造 state 消息；坐标保留 4 位小数以减小报文体积。"""
    return {
        "version": PROTOCOL_VERSION,
        "type": MSG_STATE,
        "id": sender_id,
        "seq": int(seq),
        "ts": time.time() if timestamp is None else round(float(timestamp), 6),
        "axes": [round(float(value), 4) for value in axes],
        "buttons": [1 if value else 0 for value in buttons],
        "hats": [[int(hat[0]), int(hat[1])] for hat in hats],
    }


def build_bye(sender_id: str) -> dict[str, Any]:
    """构造 bye 消息。"""
    return {"version": PROTOCOL_VERSION, "type": MSG_BYE, "id": sender_id}
