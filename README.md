# coloplay-xiaozhi

适用于 **Cololight COLO PLAY v1** 的 **ColoX Lua 插件（`.clx` / `.rom`）** + **标准 MCP Streamable HTTP Hub**，实现：
- **小智 AI 双向语音对话**（官方 `xiaozhi.me` 激活与自建 `xiaozhi-esp32-server` 双兼容）
- **动态标准 MCP 代理与聚合**（接入任意标准 `stdio` / `http` MCP 服务，新增工具**无需重新编译 ROM**）
- **可视化脚本 MCP 工作台（离线 Monaco Editor + Python / Go / Node.js）**（在电脑浏览器打开 `http://127.0.0.1:18765/` 使用 VS Code 同款 Monaco Editor 可视化编写脚本、配置参数 Schema、在线试运行并热发布为标准 MCP 工具，内含手把手「MCP 编写教程」页，**无需重启服务、无需重编译 ROM**）
- **插件内置运行时 Web 配置页 + 局域网自动发现**（在手机/电脑浏览器填写 MCP 地址、Token、OTA 地址并持久化保存到 `xiaozhi.cfg`，**无需修改 `config.lua` 重新编译 ROM**）
- **默认可编辑的电脑电源控制脚本**（`shutdown_pc` 默认 5 秒延迟、`cancel_shutdown` 取消关机、`get_pc_status` 查询状态均以普通默认脚本保存在 `pc_agent/custom_tools/`，支持自由修改、启停或彻底删除）

## 项目目录结构

```text
coloplay-xiaozhi/
├── plugin/
│   ├── play_xiaozhi_pc.clx        # ColoX 插件入口（coloX-4 规格，240x240 圆屏）
│   ├── lib/
│   │   ├── colox_net.lua          # 官方 ColoX Copas 异步网络调度库
│   │   └── colox_ws.lua           # 官方 ColoX RFC6455 WebSocket 客户端（ws/wss）
│   └── src/
│       ├── config.lua             # 兜底默认配置（运行时全部可在 Web 配置页修改）
│       ├── lan_http.lua           # 轻量 HTTP/1.1 客户端（支持 http/https、chunked、SSE）
│       ├── mcp_client.lua         # 标准 MCP Streamable HTTP 客户端（Mcp-Session-Id / Bearer / SSE）
│       ├── mcp.lua                # 小智动态 MCP 聚合代理（本机工具 + 远程 MCP + 8000B 自动分页）
│       ├── config_web.lua         # 内置运行时 Web 配置页 (:8080) + 局域网 UDP 自动发现
│       ├── ui.lua                 # 240x240 圆屏 UI（首页/配置页/激活页/对话字幕/倒计时条）
│       └── xiaozhi_app.lua        # 小智主状态机、Opus 音频流、按键旋钮、_cfg_update/_cfg_draw
├── pc_agent/
│   ├── mcp_hub.py                 # 零依赖标准 MCP Streamable HTTP Hub（聚合脚本工具 + 外部 stdio/http MCP）
│   ├── script_tools.py            # 自定义脚本 MCP 工具引擎（Python/Go/Node.js、Go SHA-256 编译缓存、超时进程树强杀）
│   ├── runners/                   # 三语言内置轻量 Runner / Helper（3 行代码写完 MCP，100% 兼容传统 stdin/stdout）
│   │   ├── py_runner.py           # Python Runner（支持 def run(args[, ctx]) 与异步函数）
│   │   ├── mcp_helper.py          # Python 辅助模块（自动加入 PYTHONPATH）
│   │   ├── node_runner.js         # Node.js Runner（支持 CJS / ESM / async 与 globalThis.mcp）
│   │   ├── mcp_helper.js          # Node.js 辅助模块（自动加入 NODE_PATH）
│   │   └── go_helper.go           # Go Runner 辅助代码（Args/Context/MCP，编译期注入且共享 SHA-256 缓存）
│   ├── studio/                    # 零依赖中文可视化 MCP 脚本工作台 Web UI（仅 127.0.0.1 访问）
│   │   ├── index.html             # 脚本工作台 + MCP 编写教程单页
│   │   ├── style.css
│   │   ├── app.js                 # Monaco Editor 集成、多语言教程示例与一键导入
│   │   └── vendor/monaco/         # 本地离线精简版 Monaco Editor（python/go/javascript/json，免 CDN）
│   ├── custom_tools/              # 持久化脚本工具目录（含默认可自由编辑/删除的 shutdown_pc/cancel_shutdown/get_pc_status/get_local_time）
│   ├── pc_power_agent.py          # 向后兼容入口（委托给 mcp_hub.py）
│   ├── config.example.json        # 含 mcpServers（stdio / http 示例）的配置模板
│   ├── run_hidden.vbs             # 无窗口后台静默启动包装器
│   ├── install_autostart.ps1      # 一键生成密钥、配置无窗口自启与仅局域网防火墙规则
│   └── uninstall_autostart.ps1    # 卸载自启与防火墙规则
├── scripts/
│   └── build_rom.ps1              # 调用官方 coloXtool.exe 一键编译 .clx -> dist/play_xiaozhi_pc.rom
├── tests/
│   ├── mock_stdio_mcp_server.py   # 标准 stdio MCP 测试桩
│   ├── test_mcp_hub.py            # 标准 MCP Streamable HTTP 聚合/路由/SSE/UDP 发现测试
│   ├── test_script_studio.py      # 可视化脚本工作台与 Python/Go/Node 端到端及安全边界测试
│   ├── test_pc_power_agent.py     # 内置关机控制干跑/鉴权/参数校验测试
│   ├── run_lua_tests.clx          # ColoX Lua 5.4 VM 单元测试卡带（MCP 透传 + Web 配置页）
│   ├── run_config_mode_e2e.clx    # 真实 usemod('net') 配置模式端到端测试卡带
│   └── test_lua_mcp.py            # ROM 编译校验 + 无窗口 ColoX VM 自动化测试入口
└── docs/
    ├── architecture.md            # 架构说明与 ColoPlayDesktop 原生配置页实查结论
    └── wake_word_bridge.md        # 可选局域网 UDP 语音唤醒桥接设计说明
```

## 关于 Colo Play Desktop 原生插件配置页的调研结论

经实查 ColoX 官方文档（`getting_started.md`、`system.md`、`coloplay_ext.md`）、`AppData\Roaming\LifeSmart Inc\Colo Play Desktop\appdata\config\` 以及 `Colo Play Desktop\data\app.so`：
- 官方桌面端的配置页面均为内置应用硬编码格式，**未向第三方 `.rom`/`.clx` 插件开放自定义配置表单**；`_cfg_update`/`_cfg_draw` 属于设备端画布回调。
- 因此本插件同时对接了 `_cfg_update`/`_cfg_draw` 与首页快捷键，在设备端内置**轻量 HTTP Web 配置页（`http://<设备IP>:8080`）+ 局域网 UDP 自动发现**，所有参数持久化写入设备内 `xiaozhi.cfg`，无需改代码或重编译 ROM（详细证据见 [docs/architecture.md](docs/architecture.md)）。

---

## 快速上手（零代码改写、免重编译配置）

### 第 1 步：启动 Windows 端标准 MCP Hub

在 Windows 电脑打开 PowerShell（建议管理员身份以便自动添加仅限局域网的防火墙规则）：

```powershell
cd E:\workspace\coloplay-xiaozhi
.\pc_agent\install_autostart.ps1 -StartNow
```

脚本会自动生成含随机密钥的 `pc_agent\config.json`、注册无窗口开机自启、放行局域网 TCP `18765` 与 UDP `18767`，并打印你的：
- **MCP 服务地址**：`http://<电脑局域网IP>:18765/mcp`
- **认证密钥**：`<自动生成的随机 token>`

> **安全演练模式**：正式使用前可先手工干跑测试（绝不真正关机）：
> ```powershell
> python .\pc_agent\mcp_hub.py --dry-run
> ```

### 第 2 步：编译并导入通用 `.rom`（只需编译一次）

```powershell
.\scripts\build_rom.ps1 -Download
```

生成的通用 `dist\play_xiaozhi_pc.rom`（约 30 KB，远低于 `coloX-4` 的 ~74 KB 上限）**不含任何写死的 IP 或密钥**。通过 **Colo Play Desktop** 将其导入到 COLO PLAY v1 即可。

### 第 3 步：在插件配置页可视化填写 MCP 地址与密钥

1. 在 COLO PLAY 上打开 **xiaozhi_mcp** 插件，首次启动会显示 6 位激活码，前往 [https://xiaozhi.me](https://xiaozhi.me) 绑定设备。
2. 进入就绪首页后，**按左键（按键 2）**进入**插件配置模式**：
   - 圆屏会显示局域网配置地址（例如 `http://192.168.1.66:8080`），并自动广播扫描局域网内的电脑 MCP Hub。
   - 若屏幕显示已发现电脑 Hub，可直接按确认键一键填入 MCP 地址；
   - 或用电脑/手机浏览器打开 `http://<设备IP>:8080`：
     1. 点击 **「扫描局域网 MCP Hub」** 一键填入 `mcp_url`（也可手动填写任意第三方标准 MCP Streamable HTTP 地址）；
     2. 粘贴第 1 步的 **MCP 认证密钥 (`mcp_token`)**；
     3. 如接入自建 `xiaozhi-esp32-server`，可同时修改 `ota_url` 或 `direct_ws_url`；
     4. 点击 **「测试 MCP 连接」** 确认已拉取到工具列表，再点 **「保存并立即生效」**。
3. 在 COLO PLAY 上按返回键（按键 0）退出配置模式，TCP 8080 自动关闭，配置永久保存在设备 `xiaozhi.cfg`。

---

## 可视化编写自定义脚本并发布为 MCP 工具（Monaco Editor + Python / Go / Node.js）

启动 `mcp_hub.py` 后，在本机电脑浏览器打开：

```text
http://127.0.0.1:18765/          # 脚本工作台（离线 Monaco Editor）
http://127.0.0.1:18765/tutorial  # 手把手 MCP 编写教程（Python / Go / Node.js 实战示例 + 一键导入）
```

1. **输入密钥登录**：粘贴 `pc_agent/config.json` 中的 `token`（工作台页面、离线 Monaco 静态资源与 `/api/studio/*` 接口**严格仅允许本机 `127.0.0.1` / `::1` 访问**，局域网其他设备会被 403 拦截，防止未授权上传/执行任意脚本）。
2. **VS Code 同款 Monaco Editor（离线本地托管）**：
   - 支持 **Python / Go / JavaScript / JSON** 语法高亮、行号、自动缩进/括号补全、`Ctrl+S` 快捷保存；静态资源全部离线托管在 `pc_agent/studio/vendor/monaco/`，断网也能秒开（如加载异常自动降级到轻量文本框不卡死）。
   - 默认提供的 `shutdown_pc`、`cancel_shutdown`、`get_pc_status` 与 `get_local_time` 均为普通可编辑脚本，存放在 `pc_agent/custom_tools/` 下，用户可在左侧栏自由点开修改、停用或彻底删除（删除后重启服务不会复活）。
3. **内置三语言轻量 Runner / Helper（3–10 行写完 MCP，100% 兼容老脚本）**：
   - **Python**：只需写 `def run(args)` 或 `def run(args, ctx):`（支持 `async`、`dict`/`list` 自动转中文 JSON、可导入 `mcp_helper`）。
   - **Node.js**：只需写 `module.exports = async (args, ctx) => ...`（同时支持同步、`exports.run`、ESM `export default` 及全局 `mcp` / `require("mcp_helper")`）。
   - **Go**：只需写 `package main` + `func Run(args Args, ctx Context) (any, error)`，免写 `func main()`、`os.Stdin` 与 `json.Unmarshal`，提供 `args.String/Int/Float/Bool/Bind` 与自动 SHA-256 二进制缓存。
   - **向后兼容**：传统顶层读 `stdin` JSON / 打印 `stdout`（或 Go 自写 `func main()`）的老脚本零改动继续运行。
4. **手把手「MCP 编写教程」页 & 一键试运行热发布**：
   - 点击顶部导航 **「MCP 编写教程」** 可查看三语言 3 行速览、API 速查表、3 个极简 Runner 实战示例（支持 **Python / Go / Node.js** 切换、**一键复制**、**一键导入工作台新建**），以及使用官方/社区 MCP SDK（`FastMCP`、`@modelcontextprotocol/sdk`、`mcp-go`）挂载独立服务的进阶指引。
   - 点击 **「生成默认参数」** -> **「▶ 试运行」** 实时查看结果；点击 **「保存并发布 (Ctrl+S)」** 立即热生效，**无需重启 `mcp_hub.py`、无需重新编译 COLO PLAY `.rom`**！

---

## 如何挂载任意标准外部 MCP 服务（无需改插件）

编辑电脑端的 `pc_agent/config.json`，在 `mcpServers` 中按 Claude Desktop / Cursor 相同风格添加任意标准 **`stdio`** 或 **`http` (Streamable HTTP)** MCP 服务：

```json
{
  "mcpServers": {
    "notes_fs": {
      "enabled": true,
      "transport": "stdio",
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-filesystem", "D:/notes"],
      "tool_prefix": "fs_"
    },
    "home_assistant": {
      "enabled": true,
      "transport": "http",
      "url": "http://192.168.1.50:8123/mcp",
      "headers": { "Authorization": "Bearer <HA_MCP_TOKEN>" },
      "tool_prefix": "ha_"
    }
  }
}
```

保存后无需重新编译 COLO PLAY 插件，重启 `mcp_hub.py` 或执行热重载即可让小智自动发现新工具：

```powershell
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:18765/api/mcp/reload" -Headers @{ Authorization = "Bearer <你的token>" }
```

### 按键说明

- **首页**：确认键（按键 1/4）开始对话；左键（按键 2）进入内置配置模式；双击返回键（按键 0）退回主菜单。
- **配置页**：确认键（按键 1/4）一键应用发现的 MCP 地址或重新扫描；返回键（按键 0）退出配置模式。
- **对话中**：确认键（按键 1/4）打断 AI 播报；旋钮/方向键（按键 2/3 或 5/6）调节音量（0–70）；双击返回键结束会话。

---

## 自动化测试（严格安全，绝不触发真实关机）

```powershell
# 运行全套测试（MCP Hub 聚合/SSE/stdio/UDP发现 + PC 干跑关机 + 官方 coloXtool ROM 编译 + ColoX Lua 5.4 VM 单元测试）
$env:COLOX_TOOL = ".\tools\coloXtool_win32\coloXtool.exe"
python -m unittest discover -s tests -p "test_*.py" -v
```
