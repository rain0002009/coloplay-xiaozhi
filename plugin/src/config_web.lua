-------------------------------------------------------------------------------
-- config_web.lua — 插件内置运行时 Web 配置页 + 局域网 UDP 自动发现
--
-- 说明：
--   - 仅在用户主动切入“配置模式”时监听 TCP 配置端口（退出即关闭）
--   - 严格遵循 ColoX C 层 net_bind("tcp", "0.0.0.0", port) 与 net_bind("mcast", "0.0.0.0", 0)
--     签名（避免传入 nil 触发 bad argument #2 to 'net_bind'）
--   - 全链路 pcall 容错保护，并将任何异常摘要记录在 cfgweb.last_error 供圆屏展示
-------------------------------------------------------------------------------

cfgweb = {
    server = nil,
    port = 8080,
    running = false,
    discovered = {}, -- { {name=, host=, port=, mcp_url=, tools_count=} }
    scanning = false,
    status_msg = "",
    last_error = nil,
    on_save = nil,
}

local function trim(s)
    if type(s) ~= "string" then return "" end
    return (s:gsub("^%s+", ""):gsub("%s+$", ""))
end

local function html_escape(s)
    s = tostring(s or "")
    s = s:gsub("&", "&amp;"):gsub("<", "&lt;"):gsub(">", "&gt;"):gsub('"', "&quot;")
    return s
end

-- 解码 application/x-www-form-urlencoded 字段
function cfgweb.url_decode(s)
    if type(s) ~= "string" then return "" end
    s = s:gsub("+", " ")
    s = s:gsub("%%(%x%x)", function(h)
        return string.char(tonumber(h, 16))
    end)
    return s
end

function cfgweb.parse_form(body)
    local out = {}
    if type(body) ~= "string" then return out end
    for pair in body:gmatch("[^&]+") do
        local k, v = pair:match("^([^=]+)=(.*)$")
        if k then
            out[cfgweb.url_decode(k)] = cfgweb.url_decode(v)
        end
    end
    return out
end

-- 安全获取设备局域网 IP（pcall 保护，处理 nil / 0.0.0.0）
function cfgweb.get_device_ip()
    if svcget then
        local ok, ip = pcall(svcget, "$wifi.ip")
        if ok and type(ip) == "string" and #ip >= 7 and ip ~= "0.0.0.0" then
            return ip
        end
    end
    return "0.0.0.0"
end

-- 局域网 UDP 自动发现电脑端 MCP Hub（仅发现地址与工具数，不传输密钥）
-- 使用 net_bind("mcast", "0.0.0.0", 0) 而非 net_connect，以便接收来自任意电脑 IP 的单播回包
function cfgweb.discover_lan(port, wait_sec)
    port = tonumber(port) or (xz and xz.cfg and tonumber(xz.cfg.discover_udp_port)) or 18767
    wait_sec = tonumber(wait_sec) or 0.7
    if port <= 0 or not net_bind then
        cfgweb.status_msg = "自动发现未启用"
        return {}
    end

    cfgweb.scanning = true
    local found = {}
    local seen = {}
    local probe = '{"type":"coloplay_mcp_discover","v":1}'

    local targets = { "255.255.255.255" }
    local my_ip = cfgweb.get_device_ip()
    local a, b, c = my_ip:match("^(%d+)%.(%d+)%.(%d+)%.%d+$")
    if a and my_ip ~= "0.0.0.0" and my_ip ~= "127.0.0.1" then
        targets[#targets + 1] = a .. "." .. b .. "." .. c .. ".255"
    else
        targets[#targets + 1] = "127.0.0.1"
    end

    local ok_bind, sock, berr = pcall(net_bind, "mcast", "0.0.0.0", 0)
    if not ok_bind or not sock then
        ok_bind, sock, berr = pcall(net_bind, "udp", "0.0.0.0", 0)
    end

    if ok_bind and sock then
        for _, dst in ipairs(targets) do
            pcall(function() sock:sendto(probe, dst, port) end)
        end
        local deadline = time() + wait_sec
        while time() < deadline do
            local rok, data, ip = pcall(function() return sock:recvfrom(1024) end)
            if rok and type(data) == "string" and #data > 0 then
                local obj = cjson_safe.decode(data)
                if type(obj) == "table" and obj.type == "coloplay_mcp_announce" and type(obj.mcp_url) == "string" then
                    if not seen[obj.mcp_url] then
                        seen[obj.mcp_url] = true
                        found[#found + 1] = {
                            name = tostring(obj.name or ip or "MCP Hub"),
                            host = tostring(obj.host or ip or ""),
                            port = tonumber(obj.port) or 18765,
                            mcp_url = obj.mcp_url,
                            tools_count = tonumber(obj.tools_count) or 0,
                        }
                    end
                end
            else
                if copas and copas.sleep then
                    pcall(copas.sleep, 0.05)
                else
                    break
                end
            end
        end
        pcall(function() sock:close() end)
    else
        cfgweb.status_msg = "UDP发现不可用"
        if not cfgweb.last_error then
            cfgweb.last_error = "UDP发现失败: " .. tostring(berr or sock)
        end
    end

    cfgweb.discovered = found
    cfgweb.scanning = false
    if #found > 0 then
        cfgweb.status_msg = "发现 " .. tostring(#found) .. " 个 MCP Hub"
    elseif cfgweb.status_msg == "" or cfgweb.status_msg == "请在浏览器打开配置" then
        cfgweb.status_msg = "未发现局域网 Hub"
    end
    return found
end

-- 将用户输入应用到 cfg 并持久化到 xiaozhi.cfg（纯逻辑，支持单测）
function cfgweb.apply_updates(cfg, fields, save_fn)
    if type(cfg) ~= "table" or type(fields) ~= "table" then
        return false, "无效参数"
    end

    local old_ota = cfg.ota_url
    local old_dws = cfg.direct_ws_url

    if fields.mcp_url ~= nil then
        cfg.mcp_url = trim(tostring(fields.mcp_url))
    end
    if fields.clear_token == "1" or fields.clear_token == true then
        cfg.mcp_token = ""
    elseif fields.mcp_token ~= nil then
        local tok = trim(tostring(fields.mcp_token))
        if #tok > 0 then
            cfg.mcp_token = tok
        end
    end
    if fields.ota_url ~= nil then
        local u = trim(tostring(fields.ota_url))
        cfg.ota_url = (#u > 0) and u or XZ_DEFAULTS.ota_url
    end
    if fields.direct_ws_url ~= nil then
        cfg.direct_ws_url = trim(tostring(fields.direct_ws_url))
    end
    if fields.direct_ws_token ~= nil then
        local dtok = trim(tostring(fields.direct_ws_token))
        if #dtok > 0 or fields.clear_ws_token == "1" then
            cfg.direct_ws_token = dtok
        end
    end
    if fields.wake_udp_port ~= nil then
        local p = tonumber(fields.wake_udp_port)
        if p and p >= 0 and p <= 65535 then
            cfg.wake_udp_port = math.floor(p)
        end
    end
    if fields.wake_token ~= nil then
        cfg.wake_token = trim(tostring(fields.wake_token))
    end

    if mcp_client and mcp_client.reset then
        mcp_client.reset()
    end
    if save_fn then
        save_fn(cfg)
    elseif xz_cfg_save then
        xz_cfg_save(cfg)
    end

    local ota_changed = (cfg.ota_url ~= old_ota) or (cfg.direct_ws_url ~= old_dws)
    return true, ota_changed
end

-- 生成紧凑中文 Web 配置页面（体积 ~3KB，手机/PC 浏览器自适应）
function cfgweb.render_html(cfg, notice)
    local has_tok = (type(cfg.mcp_token) == "string" and #cfg.mcp_token > 0)
    local tok_ph = has_tok and "已配置（留空保持不变）" or "填写 pc_agent/config.json 中的 token"
    local banner = (type(notice) == "string" and #notice > 0)
        and ('<div class="ok">' .. html_escape(notice) .. '</div>') or ""

    local devid = (xz and type(xz.devid) == "string" and #xz.devid > 0) and xz.devid or "未知"
    return table.concat({
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        '<title>COLO PLAY 小智 MCP 配置</title>',
        '<style>body{font-family:system-ui,sans-serif;background:#10141c;color:#e4e8ee;max-width:520px;margin:20px auto;padding:0 14px}',
        'h2{color:#00cabe;margin:8px 0}label{display:block;font-size:13px;color:#9aa4b4;margin:10px 0 4px}',
        'input{width:100%;box-sizing:border-box;padding:9px;border-radius:6px;border:1px solid #2c3444;background:#1c222e;color:#fff}',
        'button{margin-top:10px;padding:9px 14px;border:0;border-radius:6px;cursor:pointer;font-weight:600}',
        '.btn{background:#00cabe;color:#081216}.btn2{background:#2d3748;color:#e4e8ee;margin-right:8px}',
        '.ok{background:#123c36;border:1px solid #00cabe;padding:8px;border-radius:6px;margin:10px 0}',
        '.box{background:#181e29;padding:12px;border-radius:8px;margin-top:10px;font-size:13px}</style></head><body>',
        '<h2>COLO PLAY 小智 MCP 配置</h2>',
        '<div style="font-size:12px;color:#9aa4b4">设备 Device-Id (MAC): <code style="color:#00cabe">', html_escape(devid), '</code>（请与 xiaozhi.me 绑定设备核对）</div>', banner,
        '<div class="box"><button class="btn2" type="button" onclick="scan()">扫描局域网 MCP Hub</button>',
        '<button class="btn2" type="button" onclick="testMcp()">测试 MCP 连接</button>',
        '<div id="msg" style="margin-top:8px;color:#9aa4b4">点击扫描可自动填入电脑 MCP 地址</div></div>',
        '<form method="POST" action="/save" id="f">',
        '<label>标准 MCP 服务地址 (mcp_url)</label>',
        '<input id="mcp_url" name="mcp_url" placeholder="http://192.168.1.100:18765/mcp" value="', html_escape(cfg.mcp_url), '">',
        '<label>MCP 认证密钥 (mcp_token)</label>',
        '<input id="mcp_token" name="mcp_token" type="password" placeholder="', tok_ph, '">',
        '<label>小智 OTA 地址 (ota_url)</label>',
        '<input id="ota_url" name="ota_url" value="', html_escape(cfg.ota_url), '">',
        '<label>可选：自建直连 WebSocket (direct_ws_url)</label>',
        '<input id="direct_ws_url" name="direct_ws_url" placeholder="留空使用 OTA" value="', html_escape(cfg.direct_ws_url), '">',
        '<label>可选：局域网 UDP 唤醒端口 (0=关闭)</label>',
        '<input id="wake_udp_port" name="wake_udp_port" value="', html_escape(cfg.wake_udp_port or 0), '">',
        '<button class="btn" type="submit">保存并立即生效</button></form>',
        '<script>',
        'async function scan(){const m=document.getElementById("msg");m.textContent="扫描中...";',
        'const r=await fetch("/api/discover");const d=await r.json();',
        'if(!d.hubs||!d.hubs.length){m.textContent="未发现局域网 MCP Hub，请确认电脑已启动 mcp_hub.py";return;}',
        'm.innerHTML=d.hubs.map(h=>`<div>发现: ${h.name} (${h.tools_count} 工具) <a href="#" style="color:#00cabe" onclick="document.getElementById(\'mcp_url\').value=\'${h.mcp_url}\';return false">填入 ${h.mcp_url}</a></div>`).join("");}',
        'async function testMcp(){const m=document.getElementById("msg");m.textContent="测试连接中...";',
        'const r=await fetch("/api/test",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({mcp_url:document.getElementById("mcp_url").value,mcp_token:document.getElementById("mcp_token").value})});',
        'const d=await r.json();m.textContent=d.ok?("连接成功！发现 "+d.tools_count+" 个工具: "+(d.tools||[]).join(", ")):("失败: "+d.error);}',
        '</script></body></html>',
    })
end

local function http_response(status, reason, ctype, body)
    body = body or ""
    return "HTTP/1.1 " .. tostring(status) .. " " .. reason .. "\r\n"
        .. "Content-Type: " .. ctype .. "\r\n"
        .. "Content-Length: " .. tostring(#body) .. "\r\n"
        .. "Connection: close\r\n\r\n" .. body
end

-- 纯 HTTP 路由分发器（同时用于真机 TCP 服务与 Lua VM 单元测试）
function cfgweb.handle_http_request(method, path, body, ctx)
    ctx = ctx or {}
    local cfg = ctx.cfg or (xz and xz.cfg) or {}
    local save_fn = ctx.save_fn or xz_cfg_save
    local on_save = ctx.on_save or cfgweb.on_save
    local discover_fn = ctx.discover_fn or cfgweb.discover_lan
    local client = ctx.mcp_client or mcp_client

    path = (path or "/"):match("^([^?]+)") or "/"
    method = (method or "GET"):upper()

    if method == "GET" and path == "/" then
        return http_response(200, "OK", "text/html; charset=utf-8", cfgweb.render_html(cfg))
    elseif method == "GET" and path == "/api/config" then
        return http_response(200, "OK", "application/json; charset=utf-8", cjson.encode({
            ok = true,
            device_id = (xz and xz.devid) or "",
            mcp_url = cfg.mcp_url or "",
            mcp_token_set = (type(cfg.mcp_token) == "string" and #cfg.mcp_token > 0),
            ota_url = cfg.ota_url or "",
            direct_ws_url = cfg.direct_ws_url or "",
            wake_udp_port = cfg.wake_udp_port or 0,
        }))
    elseif method == "GET" and path == "/api/discover" then
        local hubs = discover_fn(cfg.discover_udp_port, 0.6)
        return http_response(200, "OK", "application/json; charset=utf-8", cjson.encode({
            ok = true,
            hubs = hubs or {},
        }))
    elseif method == "POST" and path == "/api/test" then
        local fields = cjson_safe.decode(body or "") or {}
        local probe_cfg = {
            mcp_url = (type(fields.mcp_url) == "string" and #trim(fields.mcp_url) > 0) and trim(fields.mcp_url) or cfg.mcp_url,
            mcp_token = (type(fields.mcp_token) == "string" and #trim(fields.mcp_token) > 0) and trim(fields.mcp_token) or cfg.mcp_token,
            mcp_timeout = cfg.mcp_timeout or 8,
            mcp_max_tools = cfg.mcp_max_tools or 24,
        }
        client.reset()
        local tools, err = client.list_tools(probe_cfg)
        if not tools then
            return http_response(200, "OK", "application/json; charset=utf-8", cjson.encode({
                ok = false,
                error = tostring(err or "连接失败"),
            }))
        end
        local names = {}
        for _, t in ipairs(tools) do names[#names + 1] = t.name end
        return http_response(200, "OK", "application/json; charset=utf-8", cjson.encode({
            ok = true,
            tools_count = #tools,
            tools = names,
        }))
    elseif method == "POST" and (path == "/save" or path == "/api/save") then
        local fields = cjson_safe.decode(body or "")
        if type(fields) ~= "table" then
            fields = cfgweb.parse_form(body or "")
        end
        local ok, ota_changed = cfgweb.apply_updates(cfg, fields, save_fn)
        if ok then
            cfgweb.status_msg = "配置已保存生效"
            if on_save then pcall(on_save, ota_changed) end
        end
        if path == "/api/save" then
            return http_response(200, "OK", "application/json; charset=utf-8", cjson.encode({
                ok = ok,
                ota_changed = ota_changed == true,
            }))
        end
        return http_response(200, "OK", "text/html; charset=utf-8", cfgweb.render_html(cfg, "已保存到 xiaozhi.cfg 并立即生效！"))
    end

    return http_response(404, "Not Found", "application/json; charset=utf-8", '{"ok":false,"error":"not found"}')
end

-- 尝试绑定 TCP 监听端口（严格使用 ColoX C 层支持的两参/三参签名，全 pcall 保护）
local function try_bind_tcp(port)
    local ok, srv, err = pcall(net_bind, "tcp", "0.0.0.0", port)
    if ok and srv then return srv, nil end
    local ok2, srv2, err2 = pcall(net_bind, "tcp", port)
    if ok2 and srv2 then return srv2, nil end
    return nil, tostring(err or err2 or (not ok and srv) or "bind failed")
end

-- 处理单个浏览器 HTTP 连接（全 pcall 保护，浏览器预连接空断不会影响服务）
local function handle_tcp_client(client)
    local ok, err = pcall(function()
        local req_line = copas.receive(client, "*l", nil, 5)
        if type(req_line) ~= "string" or #req_line == 0 then
            return
        end
        local method, path = req_line:match("^(%u+)%s+([^%s]+)")
        if not method or not path then
            return
        end
        local cl = 0
        while true do
            local line = copas.receive(client, "*l", nil, 5)
            if not line or line == "" then break end
            local k, v = line:match("^([^:]+):%s*(.*)$")
            if k and k:lower() == "content-length" then
                cl = tonumber(v) or 0
            end
        end
        local body = ""
        if cl > 0 and cl <= 8192 then
            local data, _, partial = copas.receive(client, cl, nil, 5)
            body = data or partial or ""
        end
        local raw_resp = cfgweb.handle_http_request(method, path, body, { cfg = xz.cfg })
        copas.send(client, raw_resp, 1, #raw_resp, 5)
    end)
    if not ok then
        cfgweb.last_error = "HTTP处理异常: " .. tostring(err)
    end
    pcall(function() client:close() end)
end

-- 启动内置 Web 配置服务器（仅在进入配置模式时调用，失败时不崩溃并将错误展示到圆屏）
function cfgweb.start(on_save)
    if cfgweb.running then return true end
    cfgweb.last_error = nil
    cfgweb.on_save = on_save

    if not net_bind or not copas then
        cfgweb.status_msg = "网络模块不可用"
        cfgweb.last_error = "缺少 net_bind 或 copas"
        return false
    end

    local base_port = (xz and xz.cfg and tonumber(xz.cfg.config_http_port)) or 8080
    local candidates = { base_port, base_port + 1, 18080 }
    local srv, last_err = nil, nil
    local used_port = base_port
    for _, p in ipairs(candidates) do
        srv, last_err = try_bind_tcp(p)
        if srv then
            used_port = p
            break
        end
    end

    if not srv then
        cfgweb.status_msg = "配置服务启动失败"
        cfgweb.last_error = "TCP监听失败: " .. tostring(last_err)
        return false
    end

    local add_ok, add_err = pcall(copas.addserver, srv, handle_tcp_client)
    if not add_ok then
        pcall(function() srv:close() end)
        cfgweb.status_msg = "配置服务注册失败"
        cfgweb.last_error = "addserver: " .. tostring(add_err)
        return false
    end

    cfgweb.server = srv
    cfgweb.port = used_port
    cfgweb.running = true
    cfgweb.status_msg = "请在浏览器打开配置"

    -- 进入配置页时在独立协程中自动扫描一次局域网 MCP Hub（全 pcall 保护）
    pcall(copas.addthread, function()
        local dok, derr = pcall(cfgweb.discover_lan, xz.cfg.discover_udp_port, 0.7)
        if not dok then
            cfgweb.scanning = false
            cfgweb.last_error = "自动发现异常: " .. tostring(derr)
        end
    end)
    return true
end

function cfgweb.stop()
    if not cfgweb.running and not cfgweb.server then return end
    local srv = cfgweb.server
    cfgweb.server = nil
    cfgweb.running = false
    cfgweb.scanning = false
    if srv then
        if copas and copas.removeserver then
            pcall(copas.removeserver, srv)
        else
            pcall(function() srv:close() end)
        end
    end
end
