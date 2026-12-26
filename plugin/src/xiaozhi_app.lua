-------------------------------------------------------------------------------
-- xiaozhi_app.lua — COLO PLAY 小智 AI 语音助手主程序（标准 MCP 动态聚合 + 内置 Web 配置页）
--
-- 核心功能：
-- 1. OTA 与 xiaozhi.me 激活绑定（兼容官方接口及自建 xiaozhi-esp32-server）
-- 2. wss:// / ws:// 双向 Opus 语音对话（micpoll 16kHz/60ms 上行 + wave 下行 + 打断 + 回声排空）
-- 3. 动态标准 MCP 代理聚合（自动拉取远程标准 MCP Hub 工具并路由调用）
-- 4. 内置运行时 Web 配置页 (http://<设备IP>:8080) + 局域网 UDP 自动发现，免重编译 ROM
-- 5. 预留可选局域网 UDP 唤醒监听（wake_udp_port > 0 时启用）
-------------------------------------------------------------------------------

cjson = cjson or require("cjson")
cjson_safe = cjson_safe or require("cjson_safe")

xz = {
    OTA_URL = XZ_DEFAULTS.ota_url,
    UA = XZ_DEFAULTS.user_agent,
    state = "boot", -- boot | ota | activate | ready | config | connecting | listening | speaking | error
    prev_state = "ready",
    err = nil,
    cfg = {},
    devid = "",
    session_id = nil,
    ws = nil,
    last_rx = 0,
    reauth = false,
    msgs = {},
    audio_n = 0,
    abort_req = false,
    pending_resume = false,
    thinking = false,
    sess_gen = 0,
    vol = 60,
    vol_t = nil,
    t0 = -10,
    http_cb = nil,
    http_done = true,
    act_code = nil,
    act_msg = nil,
    act_t = 0,
    act_tries = 0,
    pc_notice = nil,
    pc_notice_t = nil,
    pc_deadline = nil,
    mcp_diag = nil,
    wake_srv = nil,
    ota_dirty = false,
}

-- 生成 RFC 4122 UUID v4
function xz_gen_uuid()
    local bytes = {}
    for i = 1, 16 do
        bytes[i] = math.floor(rnd(256))
    end
    bytes[7] = (bytes[7] & 0x0f) | 0x40
    bytes[9] = (bytes[9] & 0x3f) | 0x80
    local function h(i) return string.format("%02x", bytes[i]) end
    return h(1)..h(2)..h(3)..h(4).."-"..h(5)..h(6).."-"..h(7)..h(8).."-"..h(9)..h(10).."-"..h(11)..h(12)..h(13)..h(14)..h(15)..h(16)
end

function xz_mac()
    local m = svcget and svcget("$wifi.mac") or nil
    if type(m) == "string" and m ~= "00:00:00:00:00:00" and #m >= 17 then
        return m:lower()
    end
    local hex = (xz.cfg.uuid or "000000000000"):gsub("%-", "")
    local b = {}
    for i = 1, 6 do
        b[i] = tonumber(hex:sub(i * 2 - 1, i * 2), 16) or 0
    end
    b[1] = (b[1] & 0xfc) | 0x02
    return string.format("02:%02x:%02x:%02x:%02x:%02x", b[2], b[3], b[4], b[5], b[6])
end

local function xz_apply_cfg_runtime(c)
    xz.cfg = c
    xz.OTA_URL = (type(c.ota_url) == "string" and #c.ota_url > 0) and c.ota_url or XZ_DEFAULTS.ota_url
    xz.UA = (type(c.user_agent) == "string" and #c.user_agent > 0) and c.user_agent or XZ_DEFAULTS.user_agent
    if type(c.deviceid) == "string" and #c.deviceid == 17 then
        xz.devid = c.deviceid:lower()
    else
        xz.devid = xz_mac()
    end
end

-- 联网前动态刷新一次硬件 Wi-Fi MAC，避免启动瞬间 Wi-Fi 未就绪误落入随机 MAC
local function xz_refresh_devid()
    if xz.cfg and type(xz.cfg.deviceid) == "string" and #xz.cfg.deviceid == 17 then
        xz.devid = xz.cfg.deviceid:lower()
        return
    end
    xz.devid = xz_mac()
end

function xz_in_conversation()
    return xz.state == "connecting" or xz.state == "listening" or xz.state == "speaking"
end

-- 读取设备持久化 xiaozhi.cfg 并与默认值合并（同时兼容旧版 pc_host/pc_port/pc_token 字段平滑迁移）
function xz_cfg_load()
    local raw = __cfgread and __cfgread("xiaozhi.cfg") or nil
    local c = raw and cjson_safe.decode(raw) or nil
    if type(c) ~= "table" then c = {} end

    -- 向后兼容：若旧配置里有 pc_host 且无 mcp_url，则自动迁移为标准 MCP URL
    if (type(c.mcp_url) ~= "string" or #c.mcp_url == 0) and type(c.pc_host) == "string" and #c.pc_host > 0 then
        local port = tonumber(c.pc_port) or 18765
        c.mcp_url = "http://" .. c.pc_host .. ":" .. tostring(port) .. "/mcp"
    end
    if (type(c.mcp_token) ~= "string" or #c.mcp_token == 0) and type(c.pc_token) == "string" and #c.pc_token > 0 then
        c.mcp_token = c.pc_token
    end

    for k, v in pairs(XZ_DEFAULTS) do
        if c[k] == nil then
            c[k] = v
        end
    end

    local dirty = false
    if type(c.uuid) ~= "string" or #c.uuid ~= 36 then
        c.uuid = xz_gen_uuid()
        dirty = true
    end

    xz_apply_cfg_runtime(c)
    if dirty then xz_cfg_save(c) end
end

function xz_cfg_save(c)
    c = c or xz.cfg
    xz_apply_cfg_runtime(c)
    if __cfgwrite then
        __cfgwrite("xiaozhi.cfg", cjson.encode(c))
    end
end

-- 发起 HTTP 请求（真机走 svcreq("http") 原生 TLS；无 svcreq 且 http:// 时回落 lan_http）
function xz_http(method, url, headers, reqdata, timeout, cb)
    if svcset and svcreq then
        xz.http_cb = cb
        xz.http_done = false
        svcset("xz", "h1", {
            sn = 1,
            stat = 0,
            url = url,
            method = method,
            headers = headers,
            reqdata = reqdata or "",
            conntm = 8000,
            timeout = timeout or 15000,
        })
        svcreq("http", "xz.h1")
        return
    end

    if url:sub(1, 7):lower() == "http://" and copas and copas.addthread then
        copas.addthread(function()
            local resp, err = lan_http.request({
                method = (method == 1) and "POST" or "GET",
                url = url,
                headers = headers,
                body = reqdata or "",
                timeout = math.max(2, math.floor((timeout or 15000) / 1000)),
            })
            if cb then
                if resp then
                    cb({ ret = resp.status, rdata = resp.body }, resp.body)
                else
                    cb(nil, err)
                end
            end
        end)
    elseif cb then
        cb(nil, "当前环境不支持 HTTPS HTTP 服务")
    end
end

function xz_http_poll()
    if xz.http_cb == nil or xz.http_done then return end
    local st = svcget and svcget("xz.h1.stat") or nil
    if st == 3 then
        xz.http_done = true
        local d = svcget("xz.h1")
        local cb = xz.http_cb
        xz.http_cb = nil
        cb(d, d and d.rdata or nil)
    elseif st == -1 then
        xz.http_done = true
        local cb = xz.http_cb
        xz.http_cb = nil
        cb(nil, "svc error")
    end
end

function xz_ota()
    xz_refresh_devid()
    if type(xz.cfg.direct_ws_url) == "string" and #xz.cfg.direct_ws_url > 0 then
        xz.cfg.url = xz.cfg.direct_ws_url
        xz.cfg.token = xz.cfg.direct_ws_token or ""
        xz.reauth = false
        xz.state = "ready"
        if mcp_client and mcp_client.probe_async then
            mcp_client.probe_async(xz.cfg)
        end
        return
    end

    xz.state = "ota"
    local body = cjson.encode({
        version = 2,
        language = "zh-CN",
        mac_address = xz.devid,
        uuid = xz.cfg.uuid,
        chip_model_name = "esp32s3",
        application = {
            name = xz.cfg.app_name or XZ_DEFAULTS.app_name,
            version = xz.cfg.app_version or XZ_DEFAULTS.app_version,
        },
        board = {
            type = "coloplay-clx",
            name = "coloplay-v1",
            mac = xz.devid,
        },
        display = {
            monochrome = false,
            width = 240,
            height = 240,
        },
    })

    xz_http(1, xz.OTA_URL, {
        ["Content-Type"] = "application/json",
        ["Activation-Version"] = "1",
        ["Device-Id"] = xz.devid,
        ["Client-Id"] = xz.cfg.uuid,
        ["User-Agent"] = xz.UA,
        ["Accept-Language"] = "zh-CN",
    }, body, 15000, function(resp, rdata)
        if not resp or resp.ret ~= 200 or not rdata then
            xz.state = "error"
            xz.err = "OTA 失败 " .. tostring(resp and resp.ret or rdata)
            return
        end
        local data = cjson_safe.decode(rdata)
        if type(data) ~= "table" then
            xz.state = "error"
            xz.err = "OTA 响应解析失败"
            return
        end

        if type(data.websocket) == "table" and type(data.websocket.url) == "string" then
            xz.cfg.url = data.websocket.url
            xz.cfg.token = type(data.websocket.token) == "string" and data.websocket.token or ""
            xz_cfg_save()
        end

        if type(data.activation) == "table" and type(data.activation.code) == "string" and #data.activation.code > 0 then
            xz.act_code = data.activation.code
            xz.act_msg = data.activation.message or "请在 xiaozhi.me 绑定本设备"
            xz.act_tries = 0
            xz.state = "activate"
            xz.act_t = time()
            return
        end

        if not xz.cfg.url or #xz.cfg.url == 0 then
            xz.state = "error"
            xz.err = "OTA 未下发 websocket 配置"
            return
        end

        xz.reauth = false
        xz.state = "ready"
        if mcp_client and mcp_client.probe_async then
            mcp_client.probe_async(xz.cfg)
        end
    end)
end

function xz_activate_poll()
    if (time() - xz.act_t) < 3 then return end
    xz.act_t = time()
    xz.act_tries = xz.act_tries + 1
    if xz.act_tries > 10 then
        xz_ota()
        return
    end
    local act_url = xz.OTA_URL
    if act_url:sub(-1) ~= "/" then act_url = act_url .. "/" end
    xz_http(1, act_url .. "activate", {
        ["Content-Type"] = "application/json",
        ["Activation-Version"] = "1",
        ["Device-Id"] = xz.devid,
        ["Client-Id"] = xz.cfg.uuid,
        ["User-Agent"] = xz.UA,
    }, "{}", 10000, function(resp)
        if resp and resp.ret == 200 then
            xz.act_code = nil
            xz_ota()
        end
    end)
end

function xz_send_json(tbl)
    if not xz.ws or xz.ws:isclosed() then return nil, "closed" end
    if xz.session_id and tbl.session_id == nil then
        tbl.session_id = xz.session_id
    end
    return xz.ws:send(cjson.encode(tbl), "text")
end

function xz_hello()
    xz_send_json({
        type = "hello",
        version = 1,
        features = {
            mcp = true,
        },
        transport = "websocket",
        audio_params = {
            format = "opus",
            sample_rate = 16000,
            channels = 1,
            frame_duration = 60,
        },
    })
end

function xz_listen_start()
    xz_send_json({
        type = "listen",
        state = "start",
        mode = "auto",
    })
end

function xz_abort()
    xz.abort_req = true
    if wave then wave("R") end
end

function xz_set_volume(v)
    xz.vol = math.max(0, math.min(70, math.floor(v)))
    if svcreq then
        svcreq("ex", "config:vol:" .. tostring(xz.vol))
    end
    xz.vol_t = time()
end

local function xz_on_pc_notice(text, countdown_sec)
    xz.pc_notice = text
    xz.pc_notice_t = time()
    if countdown_sec and countdown_sec > 0 then
        xz.pc_deadline = time() + countdown_sec
    else
        xz.pc_deadline = nil
    end
    xz_ui_add("sys", text)
end

local function xz_audio_init(dec_sr, dec_fd)
    if statctl then
        statctl("oers", 16000)
        statctl("oedm", 60)
        statctl("oecp", 0)
        statctl("orst", 0)
        statctl("odrs", dec_sr or 16000)
        statctl("oddm", dec_fd or 60)
        statctl("orst", 1)
    end
    if wave then wave("I") end
    if micpoll then micpoll(1) end
end

local function xz_handle_mcp(msg)
    if type(msg.payload) ~= "table" then return end
    local sid = msg.session_id or xz.session_id
    mcp.handle_payload(msg.payload, function(reply_payload)
        local ok, serr = xz_send_json({
            session_id = sid,
            type = "mcp",
            payload = reply_payload,
        })
        if not ok then
            xz.mcp_diag = "ws send ERR:" .. tostring(serr)
        end
    end, {
        cfg = xz.cfg,
        set_volume = xz_set_volume,
        on_pc_notice = xz_on_pc_notice,
        on_mcp_event = function(summary)
            xz.mcp_diag = summary
        end,
        mcp_client = mcp_client,
    })
end

-- 进入运行时配置模式（全 pcall 保护，任何网络限制绝不导致插件崩溃）
function xz_config_enter()
    if xz.state == "config" then return end
    pcall(xz_session_stop)
    xz.prev_state = (xz.state == "error") and "error" or "ready"
    xz.ota_dirty = false
    xz.state = "config"
    local ok, err = pcall(cfgweb.start, function(ota_changed)
        if ota_changed then
            xz.ota_dirty = true
        end
    end)
    if not ok then
        cfgweb.running = false
        cfgweb.status_msg = "配置页启动异常"
        cfgweb.last_error = tostring(err)
    end
end

-- 退出配置模式（关闭 TCP 配置端口监听，异步探测新 MCP 配置，若改动了 OTA/WS 则自动刷新）
function xz_config_exit()
    if xz.state ~= "config" then return end
    pcall(cfgweb.stop)
    if xz.ota_dirty then
        xz.ota_dirty = false
        xz_ota()
    else
        xz.state = "ready"
        if mcp_client and mcp_client.probe_async then
            mcp_client.probe_async(xz.cfg)
        end
    end
end

function xz_session_start()
    if xz.state ~= "ready" and xz.state ~= "error" then return end
    xz_refresh_devid()
    if not xz.cfg.url or #xz.cfg.url == 0 then
        xz_ota()
        return
    end

    -- 建立 WebSocket 前并行预拉取一次远程 MCP 工具缓存，避免小智握手后 tools/list 首次超时
    if mcp_client and mcp_client.probe_async and type(xz.cfg.mcp_url) == "string" and #xz.cfg.mcp_url > 0 then
        if mcp_client.cached_tools == nil or (time() - (mcp_client.cached_at or 0)) > 30 then
            mcp_client.probe_async(xz.cfg)
        end
    end

    xz.state = "connecting"
    xz.msgs = {}
    xz.audio_n = 0
    xz.abort_req = false
    xz.pending_resume = false
    xz.thinking = false
    xz.sess_gen = (xz.sess_gen or 0) + 1
    local my_gen = xz.sess_gen

    copas.addthread(function()
        local sock, err
        local retries = 0
        while true do
            local headers = {
                ["Protocol-Version"] = "1",
                ["Device-Id"] = xz.devid,
                ["Client-Id"] = xz.cfg.uuid,
                ["User-Agent"] = xz.UA,
            }
            local tok = xz.cfg.token or ""
            if #tok > 0 then
                headers["Authorization"] = tok:find(" ") and tok or ("Bearer " .. tok)
            end

            sock, err = ws_connect(xz.cfg.url, {
                headers = headers,
                timeout = 15,
            })
            if sock or tostring(err):find("401") or retries >= 2 then
                break
            end
            retries = retries + 1
            if xz.sess_gen ~= my_gen then return end
            copas.sleep(retries)
        end

        if xz.sess_gen ~= my_gen then
            if sock then pcall(function() sock:close(1000) end) end
            return
        end

        if not sock then
            xz.state = "error"
            xz.err = "连接失败: " .. tostring(err)
            if not xz.reauth and tostring(err):find("401") then
                xz.reauth = true
                xz_ota()
            end
            return
        end

        xz.ws = sock
        sock.timeout = 10
        xz.last_rx = time()
        xz_hello()
        -- 保持 connecting 状态直到收到服务端 hello（拿到 session_id 并避免提前刷麦干扰 MCP 握手）

        copas.addthread(function()
            while not sock:isclosed() and xz.ws == sock do
                copas.sleep(0.033)
                if xz.abort_req then
                    xz.abort_req = false
                    xz_send_json({ type = "abort", reason = "touch" })
                    xz_on_tts_stop(true)
                end
                if xz.state == "listening" then
                    if xz.pending_resume then
                        local buffered = wave and wave("L") or 0
                        if buffered < 8000 then
                            if micpoll then micpoll(1) end
                            xz.pending_resume = false
                        end
                    else
                        xz_mic_send(sock)
                    end
                end
            end
        end)

        copas.addthread(function()
            while not sock:isclosed() and xz.ws == sock do
                copas.sleep(45)
                if not sock:isclosed() and xz.ws == sock then
                    sock:send_control("ping")
                end
            end
        end)

        while not sock:isclosed() do
            local frame, rerr = sock:receive()
            if frame then
                xz.last_rx = time()
                if frame.op == "binary" then
                    xz_on_audio(frame.data)
                elseif frame.op == "text" then
                    local msg = cjson_safe.decode(frame.data)
                    if type(msg) == "table" then
                        local mtype = msg.type
                        if mtype == "hello" then
                            xz.session_id = msg.session_id
                            sock.timeout = 30
                            -- 严格对齐 COLO PLAY 原厂 16kHz 播放管线与 play_xiaozhi_2D6E83_u2.rom：
                            -- Opus 编码本身采样率无关，16kHz 解码器可直接以原速原调解码 24kHz 下行流；
                            -- 若改为 odrs=24000 会导致 16kHz I2S 播放变慢变粗、声音完全不像 xiaozhi.me 配置音色！
                            xz_audio_init(16000, 60)
                            xz.state = "listening"
                            xz_listen_start()
                        elseif mtype == "stt" then
                            xz.thinking = true
                            xz_ui_add("user", msg.text or "")
                        elseif mtype == "tts" then
                            if msg.state == "start" then
                                xz.thinking = false
                                xz.state = "speaking"
                            elseif msg.state == "sentence_start" then
                                xz_ui_add("ai", msg.text or "")
                            elseif msg.state == "stop" then
                                xz_on_tts_stop(false)
                            end
                        elseif mtype == "mcp" then
                            xz_handle_mcp(msg)
                        elseif mtype == "system" and msg.command == "reboot" then
                            break
                        end
                    end
                elseif frame.op == "close" then
                    break
                end
            else
                if rerr == "timeout" then
                    if (time() - xz.last_rx) > 120 then break end
                elseif rerr then
                    break
                end
            end
        end

        xz_ws_cleanup()
    end)
end

function xz_ws_cleanup()
    if xz.ws then
        pcall(function() xz.ws:close(1000) end)
    end
    xz.ws = nil
    xz.session_id = nil
    xz.thinking = false
    if wave then wave("R") end
    if micpoll then micpoll(1) end
    if xz.state ~= "config" then
        xz.state = "ready"
    end
    xz_ui_add("sys", "-- 会话结束 --")
end

function xz_session_stop()
    xz.sess_gen = (xz.sess_gen or 0) + 1
    if xz.ws then
        pcall(function()
            if not xz.ws:isclosed() then
                xz_send_json({ type = "abort", reason = "touch" })
            end
        end)
        xz_ws_cleanup()
    elseif xz.state == "connecting" then
        xz.state = "ready"
    end
end

function xz_mic_send(ws)
    if not micpoll then return end
    local raw = micpoll(3, 960, 3)
    if type(raw) ~= "string" or #raw < 3 then return end
    local pos = 1
    local total = #raw
    while pos + 1 <= total do
        local flen = string.byte(raw, pos) * 256 + string.byte(raw, pos + 1)
        if flen <= 0 or (pos + 1 + flen) > total then break end
        ws:send(raw:sub(pos + 2, pos + 1 + flen), "binary")
        pos = pos + 2 + flen
    end
end

function xz_on_audio(data)
    if type(data) ~= "string" or #data == 0 or not wave then return end
    xz.audio_n = xz.audio_n + #data
    if (#data + 1024) < wave() then
        local hdr = string.char((#data >> 8) & 255, #data & 255)
        wave(hdr .. data, nil, nil, 3)
    end
end

function xz_on_tts_stop(aborted)
    if aborted and wave then wave("R") end
    if micpoll then micpoll(1) end
    if xz.ws and not xz.ws:isclosed() then
        xz.state = "listening"
        xz.pending_resume = true
        xz_listen_start()
    else
        xz.state = "ready"
    end
end

local function xz_wake_init()
    local port = tonumber(xz.cfg.wake_udp_port) or 0
    if port <= 0 or not net_bind or not copas then return end
    local ok, srv = pcall(net_bind, "udp", "0.0.0.0", math.floor(port))
    if not ok or not srv then return end
    xz.wake_srv = srv
    pcall(copas.addserver, srv, function(skt)
        while true do
            local data, ip, rport = copas.receivefrom(skt, 512, 10)
            if type(data) == "string" and #data > 0 then
                local msg = cjson_safe.decode(data)
                if type(msg) == "table" then
                    local expect_tok = xz.cfg.wake_token or ""
                    local tok_ok = (#expect_tok == 0) or (msg.token == expect_tok)
                    if tok_ok and msg.cmd == "wake" then
                        if xz.state == "ready" or xz.state == "error" then
                            xz_session_start()
                        end
                        copas.sendto(skt, '{"ok":true,"state":"' .. tostring(xz.state) .. '"}', ip, rport)
                    elseif tok_ok and msg.cmd == "stop" then
                        xz_session_stop()
                        copas.sendto(skt, '{"ok":true,"state":"ready"}', ip, rport)
                    end
                end
            end
        end
    end)
end

function xz_init()
    xz_cfg_load()
    if btnpcfg then btnpcfg(255, 0) end
    xz_ui_init()
    xz_wake_init()
    xz_ota()
end

function xz_tick()
    xz_http_poll()
    if xz.state == "activate" then
        xz_activate_poll()
    end
end

function _init()
    xz_init()
end

local function xz_handle_config_input()
    if btnp(0) then
        xz_config_exit()
        return
    end
    if btnp(1) or btnp(4) then
        local ok, err = pcall(function()
            local hub = cfgweb.discovered and cfgweb.discovered[1] or nil
            if hub and hub.mcp_url and hub.mcp_url ~= xz.cfg.mcp_url then
                cfgweb.apply_updates(xz.cfg, { mcp_url = hub.mcp_url }, xz_cfg_save)
                cfgweb.status_msg = "已填入发现的 MCP 地址"
                cfgweb.last_error = nil
            elseif not cfgweb.scanning and copas and copas.addthread then
                cfgweb.last_error = nil
                copas.addthread(function()
                    local dok, derr = pcall(cfgweb.discover_lan, xz.cfg.discover_udp_port, 0.7)
                    if not dok then
                        cfgweb.scanning = false
                        cfgweb.last_error = "扫描异常: " .. tostring(derr)
                    end
                end)
            end
        end)
        if not ok then
            cfgweb.last_error = "操作异常: " .. tostring(err)
        end
    end
end

function _update()
    if xz.state == "config" then
        xz_handle_config_input()
        xz_tick()
        return
    end

    -- 对话中交互（connecting / listening / speaking）：
    --   返回键（按键 0）单击立刻结束对话回到首页；确认键（1/4）打断 AI 播报；方向/旋钮调音量
    if xz_in_conversation() then
        if btnp(0) then
            xz.t0 = -10
            xz_session_stop()
            xz_tick()
            return
        end
        if (btnp(1) or btnp(4)) and xz.state == "speaking" then
            xz_abort()
        end
        if btnp(2) or btnp(3) then
            xz_set_volume((xz.vol or 60) + (btnp(3) and 5 or -5))
        end
        if btnp(5) or btnp(6) then
            xz_set_volume((xz.vol or 60) + (btnp(6) and 5 or -5))
        end
        xz_tick()
        return
    end

    -- 首页 / 错误页 / 激活页交互：
    --   确认键（按键 1 或 4）开始语音对话；左键（按键 2）进入内置配置页；双击返回键退出插件回系统菜单
    if btnp(1) or btnp(4) then
        if xz.state == "ready" or xz.state == "error" then
            xz_session_start()
        end
    end

    if xz.state == "ready" or xz.state == "error" then
        if btnp(2) then
            xz_config_enter()
            return
        end
    end

    if btnp(5) or btnp(6) then
        xz_set_volume((xz.vol or 60) + (btnp(6) and 5 or -5))
    end

    -- 首页双击按键 0（0.5s 内）：安全退出插件回到 COLO PLAY 系统菜单，避免误退
    if btnp(0) then
        if (time() - (xz.t0 or -10)) < 0.5 then
            xz.t0 = -10
            cfgweb.stop()
            xz_session_stop()
            if toidle then toidle() end
        else
            xz.t0 = time()
        end
    end

    xz_tick()
end

function _draw()
    local dok, derr = pcall(xz_ui_draw)
    if not dok then
        cls(0)
        print("UI ERR:", 16, 80, 8, 0, 16)
        print(tostring(derr), 16, 104, 7, 0, 8)
    end
    pcall(copas.step)
end

-- 同时对接 ColoX 原生设备端配置界面回调（若 BIOS 调起则复用内置 Web 配置页）
function _cfg_update()
    if xz.state ~= "config" then
        xz_config_enter()
    end
    xz_handle_config_input()
end

function _cfg_draw()
    local dok, derr = pcall(xzui_config)
    if not dok then
        cls(0)
        print("CFG ERR:", 16, 80, 8, 0, 16)
        print(tostring(derr), 16, 104, 7, 0, 8)
    end
    pcall(copas.step)
end

function _idle_update()
end

function _idle_draw()
end
