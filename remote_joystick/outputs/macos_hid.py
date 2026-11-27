"""macOS 虚拟手柄（实验性，基于 IOKit ``IOHIDUserDevice``）。

macOS 没有 Linux 的 uinput，也没有 Windows 的 ViGEm。可行的用户态方案是
发布一个自定义 HID 设备（Generic Desktop / Game Pad），然后不断推送
Input Report。SDL2、浏览器、以及大多数读取 HID 手柄的程序都能识别它。

限制：
* 这是"通用手柄"，不含 Xbox 专属描述符；
* 某些只认 Apple GameController 框架的设备标识的程序可能需要额外映射；
* 部分 macOS 版本可能要求较高权限（如以 sudo 运行）。

因此该后端默认不会被 ``--output auto`` 选中以外的场景强行使用，
出错时会给出明确提示，可以随时退回 ``--output none`` 只消费 JSON。
"""

from __future__ import annotations

import ctypes
import ctypes.util
import struct
import sys

from ..mapping import PadState
from .base import OutputDevice, OutputError

# Generic Desktop / Game Pad 的 HID 报告描述符。
# 布局：Report ID(1) + 16 个按键位 + 6 个 16 位轴 + 1 个十字键字节
_REPORT_DESCRIPTOR = bytes(
    [
        0x05, 0x01,  # Usage Page (Generic Desktop)
        0x09, 0x05,  # Usage (Game Pad)
        0xA1, 0x01,  # Collection (Application)
        0x85, 0x01,  #   Report ID (1)
        0x05, 0x09,  #   Usage Page (Button)
        0x19, 0x01,  #   Usage Minimum (1)
        0x29, 0x10,  #   Usage Maximum (16)
        0x15, 0x00,  #   Logical Minimum (0)
        0x25, 0x01,  #   Logical Maximum (1)
        0x75, 0x01,  #   Report Size (1)
        0x95, 0x10,  #   Report Count (16)
        0x81, 0x02,  #   Input (Data,Var,Abs)
        0x05, 0x01,  #   Usage Page (Generic Desktop)
        0x09, 0x30,  #   Usage (X)
        0x09, 0x31,  #   Usage (Y)
        0x09, 0x32,  #   Usage (Z)
        0x09, 0x33,  #   Usage (Rx)
        0x09, 0x34,  #   Usage (Ry)
        0x09, 0x35,  #   Usage (Rz)
        0x16, 0x00, 0x80,  #   Logical Minimum (-32768)
        0x26, 0xFF, 0x7F,  #   Logical Maximum (32767)
        0x75, 0x10,  #   Report Size (16)
        0x95, 0x06,  #   Report Count (6)
        0x81, 0x02,  #   Input (Data,Var,Abs)
        0x09, 0x39,  #   Usage (Hat switch)
        0x15, 0x00,  #   Logical Minimum (0)
        0x25, 0x07,  #   Logical Maximum (7)
        0x35, 0x00,  #   Physical Minimum (0)
        0x46, 0x3B, 0x01,  #   Physical Maximum (315)
        0x65, 0x14,  #   Unit (Eng Rot: Degree)
        0x75, 0x04,  #   Report Size (4)
        0x95, 0x01,  #   Report Count (1)
        0x81, 0x42,  #   Input (Data,Var,Abs,Null State)
        0x65, 0x00,  #   Unit (None)
        0x75, 0x04,  #   Report Size (4)
        0x95, 0x01,  #   Report Count (1)
        0x81, 0x03,  #   Input (Const,Var,Abs) padding
        0xC0,        # End Collection
    ]
)

_BUTTON_ORDER = ("a", "b", "x", "y", "lb", "rb", "back", "start", "guide", "ls", "rs")

# 十字键 → HID Hat switch 取值（0=北，顺时针；8=居中）
_HAT_TABLE = {
    (0, -1): 0,
    (1, -1): 1,
    (1, 0): 2,
    (1, 1): 3,
    (0, 1): 4,
    (-1, 1): 5,
    (-1, 0): 6,
    (-1, -1): 7,
    (0, 0): 8,
}

_KCF_STRING_ENCODING_UTF8 = 0x08000100
_KCF_NUMBER_SINT32 = 3


class _CFDictionaryCallBacks(ctypes.Structure):
    _fields_ = [
        ("version", ctypes.c_long),
        ("retain", ctypes.c_void_p),
        ("release", ctypes.c_void_p),
        ("copyDescription", ctypes.c_void_p),
        ("equal", ctypes.c_void_p),
        ("hash", ctypes.c_void_p),
    ]


def _load_frameworks():
    cf_path = ctypes.util.find_library("CoreFoundation")
    iokit_path = ctypes.util.find_library("IOKit")
    if not cf_path or not iokit_path:
        raise OutputError("找不到 CoreFoundation / IOKit 框架，无法创建虚拟 HID 设备")

    cf = ctypes.cdll.LoadLibrary(cf_path)
    iokit = ctypes.cdll.LoadLibrary(iokit_path)

    cf.CFStringCreateWithCString.restype = ctypes.c_void_p
    cf.CFStringCreateWithCString.argtypes = [
        ctypes.c_void_p,
        ctypes.c_char_p,
        ctypes.c_uint32,
    ]
    cf.CFNumberCreate.restype = ctypes.c_void_p
    cf.CFNumberCreate.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.POINTER(ctypes.c_int32),
    ]
    cf.CFDataCreate.restype = ctypes.c_void_p
    cf.CFDataCreate.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_long]
    cf.CFDictionaryCreate.restype = ctypes.c_void_p
    cf.CFDictionaryCreate.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_long,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    cf.CFRunLoopGetCurrent.restype = ctypes.c_void_p
    cf.CFRunLoopGetCurrent.argtypes = []
    cf.CFRunLoopRunInMode.restype = ctypes.c_int32
    cf.CFRunLoopRunInMode.argtypes = [ctypes.c_void_p, ctypes.c_double, ctypes.c_bool]

    iokit.IOHIDUserDeviceCreate.restype = ctypes.c_void_p
    iokit.IOHIDUserDeviceCreate.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    iokit.IOHIDUserDeviceScheduleWithRunLoop.restype = ctypes.c_int
    iokit.IOHIDUserDeviceScheduleWithRunLoop.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    iokit.IOHIDUserDeviceUnscheduleFromRunLoop.restype = ctypes.c_int
    iokit.IOHIDUserDeviceUnscheduleFromRunLoop.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    iokit.IOHIDUserDeviceHandleReport.restype = ctypes.c_int
    iokit.IOHIDUserDeviceHandleReport.argtypes = [
        ctypes.c_void_p,
        ctypes.c_char_p,
        ctypes.c_long,
    ]
    return cf, iokit


class MacOSHidOutput(OutputDevice):
    name = "macos"

    def __init__(self, device_name: str = "Remote Joystick") -> None:
        if sys.platform != "darwin":
            raise OutputError("macOS HID 后端只能在 macOS 上运行")

        self._cf, self._iokit = _load_frameworks()
        self._last: PadState | None = None

        properties = self._build_properties(device_name)
        device = self._iokit.IOHIDUserDeviceCreate(None, properties)
        if not device:
            raise OutputError(
                "IOHIDUserDeviceCreate 失败：当前系统可能不允许用户态虚拟 HID 设备"
                "（可尝试以 sudo 运行，或改用 --output none 只消费 JSON）"
            )
        self._device = device

        self._run_loop = self._cf.CFRunLoopGetCurrent()
        self._run_loop_mode = ctypes.c_void_p.in_dll(
            self._cf, "kCFRunLoopDefaultMode"
        ).value
        self._iokit.IOHIDUserDeviceScheduleWithRunLoop(
            self._device, self._run_loop, self._run_loop_mode
        )

    # ------------------------------------------------------------------ 属性
    def _cfstring(self, value: str) -> int:
        return int(
            self._cf.CFStringCreateWithCString(
                None, value.encode("utf-8"), _KCF_STRING_ENCODING_UTF8
            )
        )

    def _cfnumber(self, value: int) -> int:
        number = ctypes.c_int32(int(value))
        return int(
            self._cf.CFNumberCreate(None, _KCF_NUMBER_SINT32, ctypes.byref(number))
        )

    def _cfdata(self, data: bytes) -> int:
        buffer = ctypes.create_string_buffer(data, len(data))
        return int(
            self._cf.CFDataCreate(None, ctypes.cast(buffer, ctypes.c_void_p), len(data))
        )

    def _cfdictionary(self, items: dict[str, int]) -> int:
        keys = (ctypes.c_void_p * len(items))(*[self._cfstring(key) for key in items])
        values = (ctypes.c_void_p * len(items))(*items.values())
        key_callbacks = _CFDictionaryCallBacks.in_dll(
            self._cf, "kCFTypeDictionaryKeyCallBacks"
        )
        value_callbacks = _CFDictionaryCallBacks.in_dll(
            self._cf, "kCFTypeDictionaryValueCallBacks"
        )
        return int(
            self._cf.CFDictionaryCreate(
                None,
                ctypes.cast(keys, ctypes.c_void_p),
                ctypes.cast(values, ctypes.c_void_p),
                len(items),
                ctypes.cast(ctypes.byref(key_callbacks), ctypes.c_void_p),
                ctypes.cast(ctypes.byref(value_callbacks), ctypes.c_void_p),
            )
        )

    def _build_properties(self, device_name: str) -> int:
        return self._cfdictionary(
            {
                "ReportDescriptor": self._cfdata(_REPORT_DESCRIPTOR),
                "VendorID": self._cfnumber(0x1209),
                "ProductID": self._cfnumber(0x0001),
                "VersionNumber": self._cfnumber(0x0100),
                "Product": self._cfstring(device_name),
                "Manufacturer": self._cfstring("remote_joystick"),
                "SerialNumber": self._cfstring("rjs-0001"),
                "Transport": self._cfstring("USB"),
                "PrimaryUsagePage": self._cfnumber(0x01),
                "PrimaryUsage": self._cfnumber(0x05),
            }
        )

    # ------------------------------------------------------------------ 写入
    @staticmethod
    def _build_report(pad: PadState) -> bytes:
        buttons = 0
        for index, name in enumerate(_BUTTON_ORDER):
            if name in pad.buttons:
                buttons |= 1 << index

        axes = (
            pad.left_x,
            pad.left_y,
            pad.right_x,
            pad.right_y,
            pad.left_trigger * 2.0 - 1.0,
            pad.right_trigger * 2.0 - 1.0,
        )
        hat_x = int("dpad_right" in pad.buttons) - int("dpad_left" in pad.buttons)
        hat_y = int("dpad_down" in pad.buttons) - int("dpad_up" in pad.buttons)
        hat = _HAT_TABLE.get((hat_x, hat_y), 8)

        payload = struct.pack(
            "<H6hB",
            buttons,
            *(int(round(max(-1.0, min(1.0, value)) * 32767)) for value in axes),
            hat,
        )
        return b"\x01" + payload

    def apply(self, pad: PadState) -> None:
        if pad == self._last:
            return
        self._last = pad

        # 跑一次 run loop，及时响应系统请求
        try:
            self._cf.CFRunLoopRunInMode(self._run_loop_mode, 0.0, True)
        except Exception:
            pass

        report = self._build_report(pad)
        self._iokit.IOHIDUserDeviceHandleReport(self._device, report, len(report))

    def close(self) -> None:
        try:
            self._iokit.IOHIDUserDeviceUnscheduleFromRunLoop(
                self._device, self._run_loop, self._run_loop_mode
            )
        except Exception:
            pass
