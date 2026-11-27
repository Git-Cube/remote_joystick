"""极简 ``.env`` 读取与类型化环境变量工具（只用标准库）。

优先级：**命令行参数 > 系统环境变量 > .env 文件 > 代码内置默认值**。

* ``load_dotenv()`` 默认按顺序查找 ``./.env``、项目根目录的 ``.env``；
* 也可以用环境变量 ``RJS_ENV`` 或命令行 ``--env <路径>`` 指定其他文件；
* 已存在的系统环境变量不会被 ``.env`` 覆盖（与常见 dotenv 行为一致）。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ENV_FILE_NAME = ".env"
ENV_PATH_VAR = "RJS_ENV"


def _warn(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _is_env_name(key: str) -> bool:
    if not key:
        return False
    if not (key[0].isalpha() or key[0] == "_"):
        return False
    return all(char.isalnum() or char == "_" for char in key)


def _parse_value(raw: str) -> str:
    value = raw.strip()
    if not value or value.startswith("#"):
        return ""
    if value[0] in {"'", '"'}:
        quote = value[0]
        end = value.find(quote, 1)
        return value[1:end] if end != -1 else value[1:]
    for marker in (" #", "\t#"):
        index = value.find(marker)
        if index != -1:
            value = value[:index]
    return value.strip()


def parse_dotenv(text: str) -> dict[str, str]:
    """解析 ``KEY=VALUE`` 文本；忽略注释、空行和不合法的键。"""
    values: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        key, separator, raw_value = line.partition("=")
        if not separator:
            continue
        key = key.strip()
        if not _is_env_name(key):
            continue
        values[key] = _parse_value(raw_value)
    return values


def find_dotenv(explicit: str | os.PathLike[str] | None = None) -> Path | None:
    """定位配置文件；``explicit`` / ``RJS_ENV`` 指定的文件必须存在。"""
    if explicit:
        target = Path(explicit).expanduser()
        if not target.is_file():
            raise FileNotFoundError(f"找不到配置文件: {target}")
        return target

    from_env = os.environ.get(ENV_PATH_VAR)
    if from_env:
        target = Path(from_env).expanduser()
        if not target.is_file():
            raise FileNotFoundError(f"{ENV_PATH_VAR} 指向的配置文件不存在: {target}")
        return target

    candidates = (
        Path.cwd() / ENV_FILE_NAME,
        Path(__file__).resolve().parent.parent / ENV_FILE_NAME,
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def load_dotenv(
    explicit: str | os.PathLike[str] | None = None,
    override: bool = False,
) -> Path | None:
    """加载 .env 到 ``os.environ``，返回实际使用的文件（没找到则 None）。"""
    target = find_dotenv(explicit)
    if target is None:
        return None
    values = parse_dotenv(target.read_text(encoding="utf-8"))
    for key, value in values.items():
        if override or key not in os.environ:
            os.environ[key] = value
    return target


# ---------------------------------------------------------------------- 类型化读取
def get_str(name: str, default: str | None = None) -> str | None:
    """读取字符串；空值视为未设置。"""
    value = os.environ.get(name)
    if value is None:
        return default
    value = value.strip()
    return value if value else default


def get_int(name: str, default: int) -> int:
    value = get_str(name)
    if value is None:
        return default
    try:
        return int(value, 10)
    except ValueError:
        _warn(f"[env] {name}={value!r} 不是合法整数，使用默认值 {default}")
        return default


def get_float(name: str, default: float) -> float:
    value = get_str(name)
    if value is None:
        return default
    try:
        return float(value)
    except ValueError:
        _warn(f"[env] {name}={value!r} 不是合法数字，使用默认值 {default}")
        return default


def get_bool(name: str, default: bool = False) -> bool:
    """``1/true/yes/on`` 为真，``0/false/no/off`` 为假，其他按默认值。"""
    value = get_str(name)
    if value is None:
        return default
    lowered = value.lower()
    if lowered in {"1", "true", "yes", "on", "y", "t"}:
        return True
    if lowered in {"0", "false", "no", "off", "n", "f"}:
        return False
    _warn(f"[env] {name}={value!r} 不是合法布尔值，使用默认值 {default}")
    return default
