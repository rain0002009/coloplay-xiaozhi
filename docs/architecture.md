# 架构设计与 PC 关机路径调研报告

## 1. 整体架构

```text
+-----------------------------------+          WSS (Opus 16kHz/60ms + JSON-RPC MCP)          +----------------------------+
|  COLO PLAY v1 (ESP32-S3, ColoX)   | <====================================================> |  小智 AI 后端               |
|  plugin/play_xiaozhi_pc.clx       |                                                        |  (官方 xiaozhi.me 或        |
|  - OTA + xiaozhi.me 激活绑定       |                                                        |   自建 xiaozhi-esp32-server)|
|  - micpoll / wave 双向 Opus       |                                                        +----------------------------+
|  - MCP 服务端 (JSON-RPC 2.0)      |
|  - 240x240 圆屏 UI + 旋钮音量     |          LAN HTTP POST (X-Auth-Token)                  +----------------------------+
|  - 可选 UDP 唤醒监听 (默认关闭)    | =====================================================> |  Windows PC 后台关机代理     |
+-----------------------------------+          http://<pc_ip>:18765/api/power/*              |  pc_agent/pc_power_agent.py|
                                                                                             |  - 仅局域网来源放行         |
                                                                                             |  - Token 恒定时间校验       |
                                                                                             |  - shutdown /s /t 5 & /a   |
                                                                                             +----------------------------+
```

## 2. 电脑关机执行路径调研：原生 USB HID (`usbkey`) vs 局域网 HTTP 接收端

### 调研依据（官方 ColoX `coloplay_ext.md`）

ColoPLAY 的 ColoX 运行时提供以下平台服务（均通过 `svcset` + `svcreq` 调用）：

1. **`svcreq("usbkey", datapoint)`** — 原生 USB HID 键盘/鼠标/多媒体键模拟。
   - 支持序列类型：`1=delayms`、`2=delaysec`、`3=key`、`4=keys`、`5=Modifier keys`、`6=push keys`、`7=mouse`、`8/9=Consumer control`、`10=push custom keys`。
2. **`usemod("net")` + `copas` + `net_connect("tcp", ...)`** — 完整非阻塞 TCP/UDP/TLS 套接字与协程调度。
3. **`svcreq("http", datapoint)`** — 固件原生 HTTP/HTTPS 客户端（用于 `https://api.tenclass.net/xiaozhi/ota/`）。

### 方案对比

| 维度 | 方案 A：原生 USB HID (`usbkey`) | 方案 B：局域网 HTTP 接收端（**本仓库主方案**） |
|---|---|---|
| **ACPI 关机键支持** | `usbkey` 暴露键盘/鼠标/Consumer Control (`0x0C`)，不含标准 Generic Desktop System Power Down (`0x01/0x81`)；Consumer `0x0030` 在多数 Windows 上默认不关机或仅休眠 | 直接调用 Windows 原生 `shutdown /s /t <delay>` 与 `shutdown /a`，语义 100% 确定 |
| **锁屏 / 熄屏 / 全屏游戏** | 依赖 `Win+X -> U -> U` 或 `Win+R` 盲打，锁屏、UAC、中文输入法或全屏应用下极易失效甚至误操作当前窗口 | **完全不受影响**（锁屏、熄屏、全屏、中文输入法下均可靠） |
| **供电方式限制** | 必须插在目标 PC 的 USB 口上；插充电头供电时不可用 | 仅需同一局域网 Wi-Fi（小智对话本身就依赖 Wi-Fi），插任意充电头即可 |
| **反悔取消 (`cancel_shutdown`)** | 无法可靠取消 | 原生支持 `shutdown /a`，默认延迟 5 秒并可随时语音说“取消关机” |
| **双向状态反馈给 AI** | 单向盲发，无法确认是否关机成功 | 同步返回 HTTP 状态与 JSON 结果，小智 AI 能准确播报“已安排 5 秒后关机”或“电脑未开机/密钥错误” |
| **安全性** | 无密钥，误触发即无条件键入 | 强制 `X-Auth-Token` + 仅限局域网私有 IP + 延迟范围校验 (`0..300s`) |

### 最终选型结论

- **默认采用方案 B（局域网 HTTP + `pc_power_agent.py`）**，通过轻量级 `lan_http.lua` 在 Copas 协程内异步调用，不阻塞 WebSocket 音频与心跳，兼顾可靠性、安全性与双向语音反馈。
- **保留方案 A 作为显式开启的实验性选项**（`pc_mode = "usbkey_winx"`，默认关闭），便于在特殊纯 USB 演示场景下验证 `svcreq("usbkey", ...)`。

## 3. ColoX 规格与内存考量

- 参考官方 `play_xiaozhi`（作者 `pulleyzzz`），选用 **`coloX-4`**（240×240 圆屏，4bpp 16 色自定义 `palrgb` 调色板），而非 `coloX-16`，以在 ESP32-S3 上为 `wss://` TLS 握手 + Opus 编解码保留更充裕的堆内存。
- 编译后的完整 ROM 约 **24 KB**，远低于 `coloX-4` 的 ~74 KB 上限。
- 音频编码复杂度设为 `statctl("oecp", 0)`，采样率 16kHz、帧长 60ms；收到服务端 `hello` 后若下行采样率为 24kHz 则自动同步调整 `statctl("odrs", sr)` 与 `statctl("oddm", fd)`。
