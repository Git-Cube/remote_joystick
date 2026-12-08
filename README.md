# remote_joystick

通过**局域网**把一边的**游戏手柄**（USB / 蓝牙）实时传输到另一台机器：发送端读取手柄并以 **JSON over UDP** 发出；接收端可以在终端里实时看状态（单行、10 Hz），也可以把数据交给其他程序（HTTP / Python），或映射成本机的**虚拟手柄**（Windows / Linux / macOS）。

- 发送端：Windows / macOS / Linux（pygame/SDL2，USB 与蓝牙手柄；Linux 可选 evdev 直读）
- 接收端：Windows / Linux / macOS
  - 终端：单行、10 Hz 原地刷新
  - 数据：`--http` 拉 JSON，或嵌入 Python `Receiver`
  - 虚拟手柄：Windows → ViGEm；Linux → `/dev/uinput`；macOS → `IOHIDUserDevice`（实验性）
- Python 3.10 + 独立虚拟环境；默认 250 Hz、约 50 KB/s；支持多发送端、掉线回中、心跳、热插拔重连

## 架构

```mermaid
flowchart LR
    A[手柄<br/>USB / 蓝牙] --> B[发送端<br/>send]
    B -->|UDP JSON<br/>hello / state / bye| C[接收端<br/>recv]
    C --> D[终端单行状态]
    C -->|--http PORT| E[HTTP /state]
    C --> F[虚拟手柄<br/>ViGEm / uinput / IOHIDUserDevice]
```

发送端只负责上报原始数据 + 每一格的含义（`hello`），接收端用映射表决定怎么用，所以换手柄/换平台不需要改代码。

## 安装

### 1. 创建虚拟环境

Linux / macOS：

```bash
cd remote_joystick
python -m venv .venv
source .venv/bin/activate
pip install -U pip
pip install -r requirements.txt
```

Windows（PowerShell）：

```powershell
cd remote_joystick
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -U pip
python -m pip install -r requirements.txt
```

### 2. 平台附加依赖

| 平台 | 输入 | 虚拟手柄输出 | 额外步骤 |
| --- | --- | --- | --- |
| Windows | pygame（`requirements.txt` 已含） | `vgamepad` | 先安装 [ViGEmBus 驱动](https://github.com/nefarius/ViGEmBus/releases)，重启 |
| Linux | pygame 或 `evdev` | `evdev`（uinput） | 需要 `/dev/uinput` 写权限，见下文 |
| macOS | pygame | 内置 `IOHIDUserDevice` 实现 | 实验性，可能需要在系统设置里允许输入监控 |

Linux 虚拟手柄权限（二选一）：

```bash
# 推荐：udev 规则 + input 组
sudo cp examples/99-uinput.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules && sudo udevadm trigger
sudo usermod -aG input "$USER"     # 重新登录生效

# 或者临时（重启失效）
sudo chmod 666 /dev/uinput
```

## 快速开始

### 本机自测（不需要真手柄）

终端 A：

```bash
python -m remote_joystick recv --output none --port 50007
```

终端 B：

```bash
python -m remote_joystick send --input demo --host 127.0.0.1 --hz 100
```

接收端会在终端里以单行、10 Hz 刷新显示。

### 两台机器（推荐用法）

接收端（B 机，接虚拟手柄）：

```bash
python -m remote_joystick recv                 # --output auto：按平台自动选虚拟设备
```

发送端（A 机，插着手柄）：

```bash
python -m remote_joystick send --host 192.168.1.50     # 换成接收端 IP
```

不指定 `--host` 时默认发往 `255.255.255.255`（局域网广播），接收端会自动发现。网络不稳时建议用 `--host` 单播。

`--output auto` 会按平台选择虚拟设备；如果创建失败（例如 Linux 没有 `/dev/uinput` 权限、Windows 没装 ViGEmBus），接收端会打印警告并**自动退回仅输出 JSON**，不会中断。想完全安静就用 `--output none`。

### 只要数据（不创建虚拟设备）

```bash
# 只开 HTTP JSON 接口，不打印终端状态
python -m remote_joystick recv --output none --no-print --http 8080
curl http://192.168.1.50:8080/state
curl http://192.168.1.50:8080/senders
```

`examples/consume_json.py` 是最小消费示例（只用标准库）：

```bash
python examples/consume_json.py http --url http://192.168.1.50:8080/state --hz 30
python examples/consume_json.py udp --port 50007    # 不开接收端时直收发送端 UDP
```

其他获取数据的方式：`RJS_HTTP_PORT=8080` + `GET /state`；或在 Python 里嵌入 `Receiver`
（`latest_state()` / `latest_pad()`）；或参考 `examples/consume_json.py`。

### 查看本机手柄

```bash
python -m remote_joystick send --list
```

输出 pygame 与 evdev 两个后端看到的设备（序号、名称、轴/键数量、是否被识别为 GameController）。

## 配置文件（.env）

程序启动时会自动读取 `.env`（当前目录或项目根目录），把它作为**命令行参数的默认值**：

```text
命令行参数  >  系统环境变量  >  .env  >  代码内置默认值
```

- 模板：`cp .env.example .env`；指定其它文件用 `--env other.env` 或 `export RJS_ENV=…`；
- 空值 = 用代码默认值，改完重启生效；启动时会打印 `[info] 已加载配置: …`；
- `.env` 已加入 `.gitignore`，共享用 `.env.example`。

常用键（完整列表见 `.env.example`）：

| 键 | 作用 | 默认 |
| --- | --- | --- |
| `RJS_HOST` | 接收端 IP | `255.255.255.255`（广播） |
| `RJS_PORT` | UDP 端口（发送/接收共用） | `50007` |
| `RJS_INPUT` | `send` 输入后端 | `auto` |
| `RJS_DEVICE` | 手柄序号 / `/dev/input/eventX` | 空（自动） |
| `RJS_HZ` | 发送频率 | `250` |
| `RJS_DEADZONE` | 摇杆死区 | `0` |
| `RJS_OUTPUT` | `recv` 虚拟设备后端 | `auto` |
| `RJS_HTTP_PORT` | HTTP 接口端口（0=关闭） | `0` |
| `RJS_SEND_PRINT` | 发送端同步打印（`off`/`on`） | `off` |
| `RJS_TIMEOUT` | 掉线判定秒数（回中） | `1.0` |
| `RJS_NO_PRINT` | 不输出终端状态（1/0） | `0` |

## 命令行参考

> 下表只列出常见参数；所有参数都可以写成 `.env` 里的 `RJS_*` 键（见上一节），命令行显式传参优先。

### `send`

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `--host` | `255.255.255.255` | 接收端 IP |
| `--port` | `50007` | 接收端 UDP 端口 |
| `--env` | 自动查找 `.env` | 指定配置文件路径 |
| `--input` | `auto` | `auto` / `pygame` / `evdev` / `demo` |
| `--device` | 无 | pygame 手柄序号（0、1…）或 `/dev/input/eventX` |
| `--list` | 关 | 列出本机手柄后退出 |
| `--hz` | `250` | 发送频率 |
| `--deadzone` | `0` | 摇杆死区（0~1），只作用于 `lx/ly/rx/ry` |
| `--heartbeat` | `0.1` | 状态无变化时的心跳间隔（秒） |
| `--print` | `off` | `off` / `on`：同步打印发出的状态（单行，10 Hz） |
| `--name` | 主机名 | 接收端显示的发送端名称 |

`auto` 的规则：先用 pygame（SDL2，跨平台）；没有可用手柄时在 Linux 上退回 evdev。

**热插拔**：没插手柄也能启动，程序每秒重试，插上后自动开始；运行中拔掉会打印
`手柄连接中断`，进入等待并自动重连（Ctrl+C 退出）。

### `recv`

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `--bind` / `--port` | `0.0.0.0` / `50007` | UDP 监听 |
| `--env` | 自动查找 `.env` | 指定配置文件路径 |
| `--output` | `auto` | `auto` / `none` / `uinput` / `vgamepad` / `macos` |
| `--no-print` | 关 | 不输出终端状态（终端固定单行、10 Hz） |
| `--http PORT` | 关 | 同时提供 HTTP JSON 接口 |
| `--follow` | `latest` | 跟随哪个发送端：`latest`（最近活跃）/ 发送端名字 / 发送端 id（发送端启动时会打印 `发送端 id: …`）|
| `--timeout` | `1.0` | 超过该时间无数据视为离线（虚拟手柄回中） |

## JSON 协议

一条消息 = 一个 UDP 数据报 = 一个 UTF-8 JSON 对象。`version` 是协议版本字符串，形如 `"1.0"`（主版本.小版本）：**主版本必须一致**，小版本只做向后兼容的增量（接收端接受 `1.x`，统一回显为当前版本 `1.0`）。

### `hello`（每 2 秒 + 启动时）

```json
{
  "version": "1.0",
  "type": "hello",
  "id": "b3f1...",
  "name": "gaming-pc",
  "interval": 0.004,
  "device": {
    "name": "Xbox Wireless Controller",
    "guid": "030000005e040000ea02000000007801",
    "axes": 6,
    "buttons": 11,
    "hats": 1,
    "axis_names": ["lx", "ly", "rx", "ry", "lt", "rt"],
    "button_names": ["a", "b", "x", "y", "lb", "rb", "back", "start", "guide", "ls", "rs"],
    "hat_names": ["hat0"]
  }
}
```

`*_names` 决定数组每一格的含义，接收端优先按名字映射。

### `state`（默认 250 Hz，无变化时 10 Hz 心跳）

```json
{
  "version": "1.0",
  "type": "state",
  "id": "b3f1...",
  "seq": 1234,
  "ts": 1764300000.123,
  "axes": [-0.5123, 0.2001, 0.0, 0.0, -1.0, -1.0],
  "buttons": [0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0],
  "hats": [[0, -1]]
}
```

数据约定：

| 字段 | 说明 |
| --- | --- |
| `axes` | `-1.0 ~ 1.0`。摇杆：-1 左/上，+1 右/下；扳机：-1 松开，+1 按到底 |
| `buttons` | 0/1，顺序见 `hello.device.button_names` |
| `hats` | `[x, y]`，取值 `-1/0/1`，十字键（上为 y=-1） |
| `seq` | 递增序号，接收端用它统计丢包 |
| `ts` | Unix 时间戳（秒） |

### `bye`

发送端退出时发送，接收端据此立即把虚拟手柄回中。

需要 JSON 时用 `--http` 的 `/state`（附带 `src` / `sender`），或嵌入 `Receiver` 调 `latest_state()`。

## 映射到虚拟手柄

默认映射（名字优先、下标兜底）：

| 虚拟手柄 | 来源 |
| --- | --- |
| 左摇杆 | `lx` / `ly`（或下标 0/1） |
| 右摇杆 | `rx` / `ry`（或下标 2/3） |
| 左/右扳机 | `lt` / `rt`（或下标 4/5，自动把 -1~1 转成 0~1） |
| A/B/X/Y、LB/RB、Back/Start/Guide、L3/R3 | 同名按键 |
| 十字键 | `hats[0]` |

自定义映射：直接编辑 `mapping.json`（接收端启动时自动读取，改完重启生效；没有就用内置默认）。

```json
{
  "deadzone": 0.08,
  "axes": {
    "left_x": { "name": "lx", "index": 0 },
    "left_y": { "name": "ly", "index": 1, "invert": true }
  },
  "buttons": {
    "a": { "name": "a", "index": 0 },
    "b": { "name": "b", "index": 1 }
  },
  "dpad": { "hat": { "name": "hat0", "index": 0 }, "threshold": 0.5 }
}
```

- 只写一部分也可以，其余沿用默认；
- 每项可写成 `"lx"`（按名字）、`0`（按下标）或 `{name, index, invert}`；Y 轴反了就加 `"invert": true`；
- 想知道手柄实际暴露了哪些轴/键：`send --list` + `send --probe`。

### 各平台虚拟设备

- **Windows**：`vgamepad`（ViGEmBus）创建虚拟 Xbox 360 手柄，需先装驱动。
- **Linux**：`evdev` 写 `/dev/uinput` 创建标准手柄（Xbox 布局），需要权限，见安装章节。
- **macOS**：IOKit `IOHIDUserDevice`，**实验性**；创建失败可能需要 `sudo` 或改用 `--output none`。

### 读取虚拟手柄的数据

想确认虚拟手柄真的在输出，可以把它当普通手柄读出来打印（pygame，跨平台）：

```bash
python -m remote_joystick recv --output uinput       # 先创建虚拟手柄
python examples/read_virtual_pad.py --list           # 另开终端：看有哪些手柄
python examples/read_virtual_pad.py                  # 自动选名字含 Remote Joystick 的
```

`ax0`…是轴下标，`buttons=[…]` 是当前按下的按键下标，未做任何映射。

## 目录结构

```
remote_joystick/
├── remote_joystick/
│   ├── protocol.py          # JSON 协议：编解码与校验（version = "1.0"）
│   ├── mapping.py           # 原始状态 → 统一 PadState
│   ├── sender.py            # 发送循环、死区、心跳
│   ├── receiver.py          # 接收循环、打印、HTTP、虚拟设备驱动
│   ├── env.py               # .env 读取与环境变量工具
│   ├── cli.py               # 命令行
│   ├── render.py            # 终端单行状态渲染
│   ├── inputs/              # pygame / evdev / demo 输入后端
│   └── outputs/             # uinput / vgamepad / macOS HID / none
├── examples/
│   ├── consume_json.py      # 标准库消费 JSON 示例
│   ├── read_virtual_pad.py  # 用 pygame 读虚拟手柄并打印变化
│   └── 99-uinput.rules      # Linux uinput 权限 udev 规则
├── mapping.json             # 映射配置（接收端自动读取，直接改这里）
├── tests/                   # pytest 单元 + 端到端测试
├── .env                     # 本地配置（已 gitignore）
├── .env.example             # 配置模板
├── requirements.txt
├── LICENSE
└── pyproject.toml
```

## 许可

MIT
