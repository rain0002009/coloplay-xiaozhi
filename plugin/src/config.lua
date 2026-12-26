-------------------------------------------------------------------------------
-- config.lua — 运行时配置默认值（无需修改本文件重编译 ROM！）
--
-- 使用方式：
--   在 COLO PLAY 插件首页按左键（或通过配置入口）进入“配置模式”，
--   用手机/电脑浏览器打开屏幕显示的 http://<设备IP>:8080 即可可视化填写
--   MCP 服务地址、Token、小智 OTA 地址等并持久化保存到设备 xiaozhi.cfg。
--   本文件仅提供首次启动时的兜底默认值。
-------------------------------------------------------------------------------

XZ_DEFAULTS = {
    -- 小智 OTA 接口地址（默认官方；可在配置页改为自建 xiaozhi-esp32-server）
    ota_url = "https://api.tenclass.net/xiaozhi/ota/",

    -- 可选：跳过 OTA 直连自建 WebSocket（如 "ws://192.168.1.50:8000/xiaozhi/v1/"）
    direct_ws_url = "",
    direct_ws_token = "",

    -- 设备标识
    user_agent = "coloplay-xiaozhi-mcp/2.0.0",
    app_name = "coloplay_xiaozhi_mcp",
    app_version = "2.0.0",

    -- 标准 MCP Streamable HTTP 服务端配置（推荐在设备 Web 配置页填写，留空则仅启用本机工具）
    mcp_url = "",              -- 例如 "http://192.168.1.100:18765/mcp"
    mcp_token = "",            -- Authorization: Bearer <token> / X-Auth-Token
    mcp_timeout = 8,           -- MCP HTTP 请求超时（秒）
    mcp_max_tools = 24,        -- 最多从上游 MCP 拉取的工具数量（保护 ESP32-S3 内存）
    mcp_list_max_bytes = 1400, -- 单页 tools/list JSON 上限（适配 ESP32 单包 TLS 发送并自动 nextCursor 分页）

    -- 内置运行时 Web 配置页 & 局域网 UDP 自动发现端口
    config_http_port = 8080,
    discover_udp_port = 18767,

    -- 可选：局域网轻量语音唤醒桥接（0 = 关闭）
    wake_udp_port = 0,
    wake_token = "",
}
