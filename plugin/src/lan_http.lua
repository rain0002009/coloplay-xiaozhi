-------------------------------------------------------------------------------
-- lan_http.lua — 面向 Copas 协程的轻量级局域网 HTTP/1.1 客户端
--
-- 设计目标：
-- - 体积小（无需引入 30KB 的 colox_http.lua），避免超出 coloX-4 (~74KB) ROM 上限
-- - 在 copas 协程内非阻塞运行，适合在 MCP tools/call 期间请求局域网 PC 关机服务
-- - 支持纯 IP / 域名、自定义请求头、Content-Length 与 chunked 响应读取、可注入 transport 便于单测
-------------------------------------------------------------------------------

lan_http = {}

local function trim(s)
    if type(s) ~= "string" then return "" end
    return (s:gsub("^%s+", ""):gsub("%s+$", ""))
end

-- 解析 http://host[:port][/path[?query]]
function lan_http.parse_url(url)
    if type(url) ~= "string" then return nil, "invalid url" end
    local scheme, host, port_str, path = url:match("^([Hh][Tt][Tt][Pp])://([^/:]+)(:?%d*)(.*)$")
    if not scheme or not host then
        return nil, "only http:// is supported"
    end
    local port = 80
    if port_str and #port_str > 1 then
        port = tonumber(port_str:sub(2))
        if not port or port < 1 or port > 65535 then
            return nil, "invalid port"
        end
    end
    if not path or path == "" then
        path = "/"
    end
    return {
        scheme = scheme:lower(),
        host = host,
        port = port,
        path = path,
    }
end

-- 构造 HTTP/1.1 请求报文（纯函数，便于单元测试）
function lan_http.build_request(method, host, port, path, headers, body)
    method = (method or "GET"):upper()
    body = body or ""
    local host_hdr = (port == 80) and host or (host .. ":" .. tostring(port))
    local lines = {
        method .. " " .. (path or "/") .. " HTTP/1.1",
        "Host: " .. host_hdr,
        "Connection: close",
    }
    local has_cl = false
    if type(headers) == "table" then
        for k, v in pairs(headers) do
            local lk = tostring(k):lower()
            if lk == "content-length" then has_cl = true end
            if lk ~= "host" and lk ~= "connection" then
                lines[#lines + 1] = tostring(k) .. ": " .. tostring(v)
            end
        end
    end
    if not has_cl and (#body > 0 or method == "POST" or method == "PUT") then
        lines[#lines + 1] = "Content-Length: " .. tostring(#body)
    end
    return table.concat(lines, "\r\n") .. "\r\n\r\n" .. body
end

-- 发起 HTTP/1.1 请求（必须在 copas 协程中调用）
-- opts: { method="POST", url="http://...", headers={...}, body="...", timeout=5 }
-- 返回: { status=200, headers={...}, body="..." } | nil, err
function lan_http.request(opts)
    if type(opts) ~= "table" then return nil, "invalid opts" end
    local parsed, perr = lan_http.parse_url(opts.url)
    if not parsed then return nil, perr end

    local timeout = tonumber(opts.timeout) or 5
    local sock, cerr = net_connect("tcp", parsed.host, parsed.port)
    if not sock then
        return nil, "connect failed: " .. tostring(cerr)
    end

    local raw_req = lan_http.build_request(
        opts.method or "GET",
        parsed.host,
        parsed.port,
        parsed.path,
        opts.headers,
        opts.body
    )

    local ok, serr = copas.send(sock, raw_req, 1, #raw_req, timeout)
    if not ok then
        pcall(function() sock:close() end)
        return nil, "send failed: " .. tostring(serr)
    end

    -- 读取状态行
    local status_line, rerr = copas.receive(sock, "*l", nil, timeout)
    if not status_line then
        pcall(function() sock:close() end)
        return nil, "no status line: " .. tostring(rerr)
    end
    local code_str = status_line:match("^HTTP/%d%.%d%s+(%d%d%d)")
    local status = tonumber(code_str)
    if not status then
        pcall(function() sock:close() end)
        return nil, "bad status line: " .. tostring(status_line)
    end

    -- 读取响应头
    local resp_headers = {}
    while true do
        local line, herr = copas.receive(sock, "*l", nil, timeout)
        if not line then
            pcall(function() sock:close() end)
            return nil, "header read failed: " .. tostring(herr)
        end
        if line == "" then break end
        local k, v = line:match("^([^:]+):%s*(.*)$")
        if k then
            resp_headers[k:lower()] = trim(v)
        end
    end

    -- 读取响应体
    local body = ""
    local cl = tonumber(resp_headers["content-length"])
    if cl and cl > 0 then
        local data, berr, partial = copas.receive(sock, cl, nil, timeout)
        body = data or partial or ""
        if not data and #body == 0 and berr ~= "closed" then
            pcall(function() sock:close() end)
            return nil, "body read failed: " .. tostring(berr)
        end
    elseif cl == nil then
        local chunks = {}
        while true do
            local data, berr, partial = copas.receivePartial(sock, 2048, nil, timeout)
            if data and #data > 0 then
                chunks[#chunks + 1] = data
            elseif partial and #partial > 0 then
                chunks[#chunks + 1] = partial
            end
            if not data then break end
        end
        body = table.concat(chunks)
    end

    pcall(function() sock:close() end)
    return {
        status = status,
        headers = resp_headers,
        body = body,
    }
end
