-------------------------------------------------------------------------------
-- 默认配置（编译期默认值，可被设备内 xiaozhi.cfg 覆盖）
--
-- 说明：
-- 1. 首次使用前，请将 pc_host 和 pc_token 改为你 Windows 电脑的局域网 IP
--    和 pc_agent/config.json 中的 token，然后运行 scripts/build_rom.ps1 编译。
-- 2. 如需接入自建 xiaozhi-esp32-server，可修改 ota_url（或填写 direct_ws_url）。
-- 3. 设备运行时会优先读取 __cfgread("xiaozhi.cfg") 中的同名字段覆盖此处默认值。
-------------------------------------------------------------------------------

XZ_DEFAULTS = {
    -- 小智 OTA 接口地址（默认官方；自建后端如 "http://192.168.1.50:8003/xiaozhi/ota/"）
    ota_url = "https://api.tenclass.net/xiaozhi/ota/",

    -- 可选：跳过 OTA 直连自建 WebSocket（非空时直接使用，如 "ws://192.168.1.50:8000/xiaozhi/v1/"）
    direct_ws_url = "",
    direct_ws_token = "",

    -- User-Agent 与设备标识
    user_agent = "coloplay-xiaozhi-pc/1.0.0",
    app_name = "coloplay_xiaozhi_pc",
    app_version = "1.0.0",

    -- Windows 电脑关机接收端配置（局域网 HTTP 主方案）
    pc_mode = "lan",             -- "lan"（推荐，稳定双向反馈）或 "usbkey_winx"（实验性 HID 回退）
    pc_host = "192.168.1.100",   -- Windows 电脑局域网 IP（运行 install_autostart.ps1 会自动打印）
    pc_port = 18765,             -- Windows 关机代理端口
    pc_token = "",               -- 共享密钥（必须与 pc_agent/config.json 的 token 一致）
    pc_timeout = 5,              -- 局域网请求超时（秒）
    pc_shutdown_delay = 5,       -- 默认关机延迟秒数（避免误触立即断电）

    -- 可选：局域网轻量语音唤醒桥接（0 = 关闭；设为如 18766 开启 UDP 唤醒监听）
    wake_udp_port = 0,
    wake_token = "",
}
