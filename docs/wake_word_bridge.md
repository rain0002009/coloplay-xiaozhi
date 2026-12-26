# 可选语音唤醒桥接设计说明（预留接口）

## 背景

在 COLO PLAY v1 的 ColoX Lua 沙箱环境中，固件默认不直接向卡带暴露片上 ESP-SR WakeNet 唤醒词引擎，因此小智插件主流程采用**按确认键发起对话 + `auto` 模式连续对话**（零额外依赖、最省电且不干扰直连小智）。

如果希望实现“喊一声唤醒词即自动进入对话”，本插件已在 `plugin/src/xiaozhi_app.lua` 中**无侵入预留了局域网 UDP 唤醒触发接口**（默认 `wake_udp_port = 0` 关闭，开启后不影响原有按键逻辑）。

## 预留协议：LAN UDP 唤醒触发

1. 在 `plugin/src/config.lua` 或设备 `xiaozhi.cfg` 中配置：

   ```lua
   wake_udp_port = 18766,
   wake_token = "your_wake_secret",
   ```

2. 插件启动后会自动调用 `net_bind("udp", nil, 18766)` 并在 Copas 中监听以下 JSON 数据报：

   - **触发进入对话**：
     ```json
     {"cmd": "wake", "token": "your_wake_secret"}
     ```
     当插件处于 `ready` 或 `error` 状态时，立即调用 `xz_session_start()` 建立小智 WebSocket 会话并开始聆听，返回 `{"ok":true,"state":"connecting"}`。

   - **远程结束会话**：
     ```json
     {"cmd": "stop", "token": "your_wake_secret"}
     ```
     立即调用 `xz_session_stop()` 结束当前会话并返回 `{"ok":true,"state":"ready"}`。

## 推荐搭配方式

| 唤醒采集端 | 检测引擎 | 触发动作 |
|---|---|---|
| 电脑麦克风 / 桌面麦克风 | `openWakeWord` / `Porcupine` / `Sherpa-ONNX KWS` | 检测到唤醒词后向 `<COLOPLAY_IP>:18766` 发送 UDP `{"cmd":"wake","token":"..."}` |
| COLO PLAY USB `airdata` 上行流（参考官方 `play_airrec.clx`） | PC 端接收 `airdata_send(16, opus)` 解码并做本地 KWS | 命中后通过 UDP 唤醒或调试器端口 `3563` 注入按键 |

## 快速手工测试唤醒接口（PowerShell）

```powershell
$udp = New-Object System.Net.Sockets.UdpClient
$payload = [Text.Encoding]::UTF8.GetBytes('{"cmd":"wake","token":"your_wake_secret"}')
$udp.Send($payload, $payload.Length, "<COLOPLAY_LAN_IP>", 18766) | Out-Null
$udp.Close()
```
