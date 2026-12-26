# coloplay-xiaozhi

适用于 **Cololight COLO PLAY v1** 的 **ColoX Lua 插件（`.clx` / `.rom`）**，实现 **小智 AI 双向语音对话 + 语音控制 Windows 电脑安全关机（MCP 工具）**。

## 核心特性

- **完整小智 AI 协议支持**
  - 兼容官方 OTA 接口 `https://api.tenclass.net/xiaozhi/ota/`，支持在 240×240 圆屏展示 6 位 `xiaozhi.me` 激活码并自动轮询绑定，配置持久化到 `xiaozhi.cfg`。
  - 支持自定义 `ota_url` 或 `direct_ws_url` 直连自建 `xiaozhi-esp32-server`。
  - `wss://` / `ws://` WebSocket 双向 Opus 语音流（16kHz / 60ms 单声道上行，自动适配服务端下行采样率），支持 `auto` 连续对话、按键打断（`abort`）、回声缓冲排空、旋钮调音量、中英混排自动换行字幕。
- **语音控制 Windows 关机（小智 MCP JSON-RPC 2.0）**
  - 握手声明 `features = { mcp = true }`，实现标准 MCP `initialize`、`tools/list`、`tools/call`、`ping`（并对 `2026-07-28` 网关的 `server/discover` 返回 `-32601` 优雅回落）。
  - 注册工具：
    - `shutdown_pc`：关闭 Windows 电脑（默认延迟 **5 秒**，支持 0–300 秒与可选强制模式，圆屏同步显示倒计时警示条）。
    - `cancel_shutdown`：立即取消正在倒计时的关机计划（`shutdown /a`），避免误触断电。
    - `get_pc_status`：查询电脑关机代理在线状态及剩余倒计时。
    - `set_volume`：语音调节 COLO PLAY 播报音量（0–70）。
- **安全稳定的 Windows 后台接收端**
  - 零第三方依赖（仅 Python 3 标准库），默认仅放行局域网私网/本机来源，强制 `X-Auth-Token` 恒定时间校验。
  - 提供无窗口开机自启脚本与 `--dry-run` 安全演练模式。
- **可选语音唤醒预留**
  - 预留局域网 UDP 唤醒监听接口（默认关闭，详见 [docs/wake_word_bridge.md](docs/wake_word_bridge.md)）。

## 项目目录结构

```text
coloplay-xiaozhi/
├── plugin/
│   ├── play_xiaozhi_pc.clx      # ColoX 插件入口（coloX-4 规格，240x240 圆屏）
│   ├── lib/
│   │   ├── colox_net.lua        # 官方 ColoX Copas 异步网络调度库
│   │   └── colox_ws.lua         # 官方 ColoX RFC6455 WebSocket 客户端（ws/wss）
│   └── src/
│       ├── config.lua           # 编译期默认配置（OTA/PC IP/端口/Token/延迟）
│       ├── lan_http.lua         # 轻量 Copas 异步 HTTP/1.1 客户端
│       ├── pc_control.lua       # PC 电源控制（局域网 HTTP 主路径 + 可选 usbkey）
│       ├── mcp.lua              # 小智 MCP JSON-RPC 2.0 服务端与工具注册
│       ├── ui.lua               # 240x240 圆屏 UI（首页/激活页/对话字幕/倒计时条）
│       └── xiaozhi_app.lua      # 小智主状态机、Opus 音频收发、按键旋钮、UDP 唤醒
├── pc_agent/
│   ├── pc_power_agent.py        # Windows 局域网关机代理（支持 --dry-run）
│   ├── config.example.json      # PC 端配置文件模板
│   ├── run_hidden.vbs           # 无黑框后台静默启动包装器
│   ├── install_autostart.ps1    # 一键生成密钥、配置开机自启与局域网防火墙
│   └── uninstall_autostart.ps1  # 卸载开机自启与防火墙规则
├── scripts/
│   └── build_rom.ps1            # 调用官方 coloXtool.exe 一键编译 .clx -> .rom
├── tests/
│   ├── run_lua_tests.clx        # ColoX Lua 5.4 VM 内的 MCP/HTTP 单元测试卡带
│   ├── test_lua_mcp.py          # ROM 编译校验 + 无窗口 VM 自动化测试入口
│   └── test_pc_power_agent.py   # PC 关机代理干跑/鉴权/参数校验自动化测试
└── docs/
    ├── architecture.md          # 架构说明与关机路径调研（usbkey vs 局域网 HTTP）
    └── wake_word_bridge.md      # 可选语音唤醒桥接设计说明
```

## 为什么选择局域网 HTTP 而非原生 USB HID (`usbkey`)？

ColoPLAY 虽支持 `svcreq("usbkey", ...)` 模拟 USB 键盘/多媒体键，但存在明显局限：不支持标准 ACPI Power Down 键码、锁屏/全屏/中文输入法下盲打 `Win+X U U` 极易失败、无法双向反馈结果给 AI、且不支持安全取消关机。因此本插件默认采用**局域网 HTTP + `X-Auth-Token` + 仅局域网监听**方案（同时保留 `pc_mode = "usbkey_winx"` 作为显式开启的实验性备选）。详细对比见 [docs/architecture.md](docs/architecture.md)。

---

## 快速开始

### 第 1 步：配置并启动 Windows 电脑关机接收端

在目标 Windows 电脑上打开 PowerShell（如需自动添加仅局域网防火墙规则，请以管理员身份运行）：

```powershell
cd E:\workspace\coloplay-xiaozhi
.\pc_agent\install_autostart.ps1 -StartNow
```

脚本会自动：
1. 生成包含强随机密钥的 `pc_agent\config.json`（已加入 `.gitignore`，不会误提交）。
2. 注册无窗口开机自启（任务计划程序 / 用户启动目录）。
3. 添加仅限 `LocalSubnet`（局域网）访问 TCP `18765` 的防火墙入站规则。
4. 在终端打印你的电脑局域网 IP 和密钥片段。

> **安全演练建议**：正式使用前可先手工以 `--dry-run` 启动观察请求日志，确认不会误关机：
> ```powershell
> python .\pc_agent\pc_power_agent.py --dry-run
> ```

### 第 2 步：填写电脑 IP 与密钥并编译 `.rom`

1. 编辑 [plugin/src/config.lua](plugin/src/config.lua)，将第 1 步输出的 `pc_host` 和 `pc_token` 填进去（如接入自建小智后端，也可在此修改 `ota_url` 或 `direct_ws_url`）：

   ```lua
   pc_host = "192.168.1.100",
   pc_port = 18765,
   pc_token = "<你在 pc_agent/config.json 中的随机密钥>",
   pc_shutdown_delay = 5,
   ```

2. 运行构建脚本编译 `.rom`（首次加 `-Download` 会自动从 Cololight 官方文档站下载 Windows `coloXtool.exe` 到 `tools/`）：

   ```powershell
   .\scripts\build_rom.ps1 -Download
   ```

   编译产物输出至 `dist\play_xiaozhi_pc.rom`（约 24 KB，远小于 `coloX-4` 的 ~74 KB 上限）。

   > 也可在 VS Code 中安装官方 **`clx-language`** 插件，打开 `plugin/play_xiaozhi_pc.clx` 按 `F5` 在模拟器中运行并生成 `.rom`。

### 第 3 步：将 `.rom` 导入 COLO PLAY v1

1. 用 USB 线将 COLO PLAY v1 连接到电脑，打开 **Colo Play Desktop**。
2. 在应用/卡带管理界面导入生成的 `dist\play_xiaozhi_pc.rom` 并推送到设备（请勿修改或替换 `AppData\Roaming\LifeSmart Inc` 下的官方内置目录文件）。
3. 确保 COLO PLAY 已连接与电脑相同的局域网 Wi-Fi。

### 第 4 步：在 `xiaozhi.me` 激活设备

1. 在 COLO PLAY 上打开 **xiaozhi_pc** 插件，插件会自动请求官方 OTA 接口。
2. 首次使用时圆屏会显示 **6 位数字激活码** 和设备 MAC 地址。
3. 浏览器打开 [https://xiaozhi.me](https://xiaozhi.me) 登录控制台 -> 添加设备 -> 输入屏幕上的 6 位激活码。
4. 等待约 3–5 秒，设备轮询检测到绑定成功后自动进入“按确认键开始对话”就绪页，配置将持久化到设备内 `xiaozhi.cfg`。

### 第 5 步：按键操作与语音控电脑

- **确认键（按键 1 / 4）**：就绪页开始语音对话；AI 播报期间按下可立即打断（`abort`）。
- **旋钮 / 方向键（按键 2/3 或 5/6）**：调节播报音量（0–70）。
- **双击返回键（按键 0，0.4 秒内）**：结束对话并返回主界面。
- **语音示例**：
  - “帮我把电脑关机” -> AI 调用 `shutdown_pc`（默认 5 秒延迟），圆屏弹出红色倒计时提示。
  - “十秒后关闭电脑” -> AI 调用 `shutdown_pc(delay_seconds=10)`。
  - “取消关机” / “先别关机” -> AI 调用 `cancel_shutdown`，立即取消倒计时。
  - “看看电脑在线吗” -> AI 调用 `get_pc_status`。

---

## 自动化测试（严格安全，绝不真正关机）

```powershell
# 1. 运行 PC 关机服务干跑、鉴权与参数校验测试
python -m unittest tests/test_pc_power_agent.py -v

# 2. 运行插件静态检查、官方 coloXtool 编译校验与 ColoX Lua 5.4 VM MCP 协议单元测试
$env:COLOX_TOOL = ".\tools\coloXtool_win32\coloXtool.exe"
python -m unittest tests/test_lua_mcp.py -v
```
