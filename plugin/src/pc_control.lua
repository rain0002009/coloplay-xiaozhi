-------------------------------------------------------------------------------
-- pc_control.lua — Windows 电脑电源控制模块
--
-- 主方案（推荐）：局域网 HTTP + X-Auth-Token 认证（双向状态反馈，锁屏/熄屏/独立供电均可用）
-- 备选方案（实验性）：USB HID 键盘模拟 svcreq("usbkey", ...)（仅在 pc_mode="usbkey_winx" 显式开启时生效）
-------------------------------------------------------------------------------

pc_control = {
    http_request = nil, -- 可由测试注入替代 lan_http.request
    usb_seq_sn = 0,
}

local function clamp_int(val, lo, hi, fallback)
    local n = tonumber(val)
    if not n then return fallback end
    n = math.floor(n)
    if n < lo then n = lo end
    if n > hi then n = hi end
    return n
end

local function is_valid_host(host)
    return type(host) == "string" and #host > 0 and host ~= "0.0.0.0"
end

-- 解析局域网 PC 代理返回的 JSON 响应
local function parse_agent_response(resp, err)
    if not resp then
        return false, "无法连接电脑关机服务: " .. tostring(err)
    end
    local decoded = nil
    if type(resp.body) == "string" and #resp.body > 0 and cjson_safe then
        decoded = cjson_safe.decode(resp.body)
    end
    if resp.status == 401 or resp.status == 403 then
        local detail = (type(decoded) == "table" and decoded.error) or ("HTTP " .. tostring(resp.status))
        return false, "电脑关机服务鉴权失败(" .. tostring(detail) .. ")，请检查 pc_token 与局域网访问限制"
    end
    if resp.status < 200 or resp.status >= 300 then
        local detail = (type(decoded) == "table" and (decoded.error or decoded.message)) or ("HTTP " .. tostring(resp.status))
        return false, "电脑关机服务返回错误: " .. tostring(detail)
    end
    if type(decoded) == "table" then
        if decoded.ok == false then
            return false, tostring(decoded.error or decoded.message or "执行失败"), decoded
        end
        return true, tostring(decoded.message or "操作成功"), decoded
    end
    return true, "操作成功", nil
end

local function call_lan_api(cfg, method, path, payload_tbl)
    if not is_valid_host(cfg.pc_host) then
        return false, "未配置电脑局域网 IP (pc_host)，请在 config.lua 或 xiaozhi.cfg 中填写"
    end
    if type(cfg.pc_token) ~= "string" or #cfg.pc_token == 0 then
        return false, "未配置电脑关机密钥 (pc_token)，请与 pc_agent/config.json 保持一致"
    end

    local port = clamp_int(cfg.pc_port, 1, 65535, 18765)
    local timeout = clamp_int(cfg.pc_timeout, 1, 30, 5)
    local url = "http://" .. cfg.pc_host .. ":" .. tostring(port) .. path
    local body = ""
    local headers = {
        ["X-Auth-Token"] = cfg.pc_token,
        ["Accept"] = "application/json",
    }
    if payload_tbl ~= nil then
        body = cjson.encode(payload_tbl)
        headers["Content-Type"] = "application/json"
    end

    local requester = pc_control.http_request or lan_http.request
    local resp, err = requester({
        method = method,
        url = url,
        headers = headers,
        body = body,
        timeout = timeout,
    })
    return parse_agent_response(resp, err)
end

-- 实验性回退：通过 COLO PLAY 原生 USB HID 发送 Win+X -> U -> U
-- 注意：仅在 USB 直连 PC、桌面已解锁且非全屏/非中文输入法拦截时可能生效，无双向确认。
local function trigger_usbkey_winx_shutdown()
    if not svcset or not svcreq then
        return false, "当前运行环境不支持 svcreq('usbkey')"
    end
    if svcget and not svcget("$sys.USB") then
        return false, "设备未通过 USB 连接到电脑，无法使用 usbkey 模式"
    end
    pc_control.usb_seq_sn = pc_control.usb_seq_sn + 1
    -- seq 协议: 5=Modifier(LeftGUI=0x08, len=1, X=0x1B), 1=delayms(250), 3=key(U=0x18), 1=delayms(200), 3=key(U=0x18)
    local seq = string.char(
        5, 0x08, 1, 0x1B,
        1, 250,
        3, 0x18,
        1, 200,
        3, 0x18
    )
    svcset("xzpc", "usbkey1", { sn = pc_control.usb_seq_sn, stat = 0, seq = seq })
    svcreq("usbkey", "xzpc.usbkey1")
    return true, "已通过实验性 USB HID 发送 Win+X U U 关机快捷键（无系统确认反馈）", {
        mode = "usbkey_winx",
        scheduled = true,
        delay_seconds = 0,
    }
end

-- 执行关机（带安全默认延迟，避免误触立即断电）
function pc_control.shutdown(cfg, args)
    args = type(args) == "table" and args or {}
    local default_delay = clamp_int(cfg.pc_shutdown_delay, 0, 300, 5)
    local delay = clamp_int(args.delay_seconds, 0, 300, default_delay)
    local force = args.force == true

    if cfg.pc_mode == "usbkey_winx" then
        return trigger_usbkey_winx_shutdown()
    end

    local ok, msg, data = call_lan_api(cfg, "POST", "/api/power/shutdown", {
        delay_seconds = delay,
        force = force,
        reason = "coloplay_xiaozhi_voice",
    })
    if ok then
        local actual_delay = (type(data) == "table" and tonumber(data.delay_seconds)) or delay
        return true, msg, {
            mode = "lan",
            scheduled = true,
            delay_seconds = actual_delay,
            dry_run = type(data) == "table" and data.dry_run == true or false,
        }
    end
    return false, msg, data
end

-- 取消正在倒计时的关机
function pc_control.cancel_shutdown(cfg)
    if cfg.pc_mode == "usbkey_winx" then
        return false, "usbkey_winx 模式不支持取消关机，请改用默认的局域网 HTTP 模式 (pc_mode='lan')"
    end

    local ok, msg, data = call_lan_api(cfg, "POST", "/api/power/cancel", {})
    if ok then
        return true, msg, {
            mode = "lan",
            scheduled = false,
            dry_run = type(data) == "table" and data.dry_run == true or false,
        }
    end
    return false, msg, data
end

-- 查询电脑关机代理在线状态与倒计时
function pc_control.status(cfg)
    if cfg.pc_mode == "usbkey_winx" then
        local usb_ok = (svcget and svcget("$sys.USB")) and true or false
        return true, usb_ok and "USB 已连接（实验性 usbkey_winx 模式）" or "USB 未连接", {
            mode = "usbkey_winx",
            usb_connected = usb_ok,
        }
    end

    return call_lan_api(cfg, "GET", "/api/power/status", nil)
end
