# 架构设计、标准 MCP 聚合与配置页机制调研报告

## 1. 整体架构（v2：标准 MCP 动态聚合 + 免重编译运行时配置）

```text
+--------------------------------------+     WSS (Opus 16kHz/60ms + MCP JSON-RPC)     +-------------------------------+
|  COLO PLAY v1 (ESP32-S3, ColoX)      | <==========================================> |  小智 AI 后端                  |
|  plugin/play_xiaozhi_pc.clx          |                                              |  (官方 xiaozhi.me 或           |
|  - 本机最小工具: set_volume 等        |                                              |   自建 xiaozhi-esp32-server)  |
|  - 动态 MCP 代理 (mcp_client.lua)     |                                              +-------------------------------+
|    自动合并远程工具 + 8000B 自动分页  |
|  - 内置 Web 配置页 (:8080)            |   Standard MCP Streamable HTTP (POST /mcp)   +-------------------------------+
|    浏览器填写参数 -> xiaozhi.cfg 持久 | ===========================================> |  Windows PC MCP Hub           |
|  - 局域网 UDP 自动发现 (UDP 18767)   | <------------------------------------------- |  pc_agent/mcp_hub.py          |
+--------------------------------------+       UDP 自动发现应答 (不含密钥)            |  - POST /mcp (JSON-RPC 2.0)   |
                                                                                      |  - 内置电源控制工具 (可开关)   |
                                                                                      |  - mcpServers 聚合任意标准MCP: |
                                                                                      |    * stdio 子进程 MCP Server   |
                                                                                      |    * 上游 Streamable HTTP MCP  |
                                                                                      +-------------------------------+
```

## 2. Colo Play Desktop 原生「插件配置页」开放情况实查结论

针对“能否直接接入 Colo Play Desktop 的插件配置表单，让用户在桌面软件里填写参数”，我们对以下三个权威来源做了逐一查证（全程只读，未改动任何官方文件）：

1. **ColoX 官方文档（`getting_started.md`、`system.md`、`coloplay_ext.md`）**：
   - `.clx` 文件头仅支持规格声明、`version`、`style`、`name`、`author`、`desc`，数据区段仅含 `__lua__`/`__svc__`/`__gfx__`/`__pal__`/`__gff__`/`__map__`/`__sfx__`/`__music__`，**不存在任何自定义表单字段 Schema 或桌面端配置页声明机制**。
   - 生命周期中的 `_cfg_update()` / `_cfg_draw()` 是**设备端 240×240 屏幕的 Lua 画布回调**，并非 PC 端 Colo Play Desktop 表单接口。
   - 配置文件持久化仅提供设备端内部函数 `__cfgread(filename)` / `__cfgwrite(filename, str)` / `__cfgdel(filename)`。
2. **本机 `AppData\Roaming\LifeSmart Inc\Colo Play Desktop\appdata\config\` 查证**：
   - 桌面端配置目录中全部为**官方内置应用专属的硬编码配置格式**（`keyboard/*.keycfg`、`roulette/*.rltcfg`、`saiyan/*.sycfg`、`mvsiliconeq/*.mveqcfg`、`nanoiceq/*.neqcfg`、`cxusvideo`、`livestream`、`macro`、`pcinfo`、`shortcut`、`ytblive`）。
3. **本机 `Colo Play Desktop\data\app.so` 与已下载的 8 个官方/第三方 `.rom` 查证**：
   - 桌面端对扩展应用仅提供基础列表项管理（`_buildExtAppList` / `_buildExtAppItem`），无第三方 `.rom` 自定义配置表单渲染引擎或 `xiaozhi.cfg` 桌面下发协议。
   - 包括官方作者 `pulleyzzz` 编写的 `play_xiaozhi_2D6E83_u2.rom` 在内，均只使用设备端 `__cfgread`/`__cfgwrite` 读写 `xiaozhi.cfg`，未对接桌面配置页。

**结论与落地实现**：
- 官方 Colo Play Desktop **未向第三方 `.rom`/`.clx` 插件开放自定义配置表单页面**。
- 因此本插件在设备端实现了**免重新编译 ROM 的运行时配置系统（`config_web.lua`）**：
  - 在首页按左键（或经由 BIOS `_cfg_update`/`_cfg_draw`）进入**配置模式**，设备临时开启 TCP `8080` 内置轻量 Web 配置页并在圆屏展示 `http://<设备IP>:8080`；
  - 同时发起 **UDP `18767` 局域网广播发现**，自动扫描本机在线的 MCP Hub，支持在圆屏一键应用或在浏览器点击填入；
  - 浏览器保存后即时写入设备 `__cfgwrite("xiaozhi.cfg", ...)` 并热重载生效，退出配置模式自动关闭 `8080` 端口。

## 3. 标准 MCP Streamable HTTP 聚合与内存/帧长保护

- **COLO PLAY 端 (`mcp_client.lua` + `mcp.lua`)**：
  - 实现标准 MCP Streamable HTTP 客户端（`initialize`、`notifications/initialized`、`Mcp-Session-Id` 会话管理与 404 自动重建、`Authorization: Bearer` + `X-Auth-Token`、同时兼容 `application/json` 与 `text/event-stream` SSE 响应）。
  - 针对小智协议对单条 `tools/list` 回复的 **8000 字节硬上限**，实现了基于字节预算（默认 `7200` 字节）的 `nextCursor` 自动分页，并在 `mcp_max_tools`（默认 24）处做好 ESP32-S3 堆内存保护。
  - 若远程 MCP 未配置或暂时离线，自动优雅降级为仅暴露本机工具（`set_volume`、`get_device_info`），绝不阻塞或中断小智语音对话。
- **电脑端 (`pc_agent/mcp_hub.py`)**：
  - 零第三方依赖实现标准 MCP Streamable HTTP 服务端（`POST /mcp`、`DELETE /mcp`），任何标准 MCP 客户端均可直接连接。
  - 通过类似 Claude Desktop / Cursor 的 `mcpServers` 配置支持任意数量外部 **`stdio` 子进程 MCP** 和 **`http` Streamable HTTP MCP**，配合 `POST /api/mcp/reload` 热重载，新增工具完全不需要改动或重编译 COLO PLAY 插件。

## 4. 电脑关机执行路径说明

相比原生 `svcreq("usbkey", ...)`（不支持标准 ACPI Power Down 键码、锁屏/全屏/中文输入法下盲打易失效、单向无反馈且无法取消），通过标准 MCP Hub 内置的 `shutdown_pc` / `cancel_shutdown` / `get_pc_status` 工具经局域网 HTTP + 密钥鉴权执行 `shutdown /s /t <delay>` 与 `shutdown /a`，具备锁屏可用、独立供电可用、可取消、双向反馈等显著优势。
