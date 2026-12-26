-------------------------------------------------------------------------------
-- lan_http.lua — 面向 Copas 协程的轻量级 HTTP/1.1 客户端（支持 http/https/chunked/SSE）
--
-- 设计目标：
-- - 体积小，适配 coloX-4 (~74KB) ROM 上限，不依赖 30KB 的 colox_http.lua
-- - 支持标准 MCP Streamable HTTP 所需的 POST/DELETE、自定义头、Mcp-Session-Id、
--   Transfer-Encoding: chunked 以及 text/event-stream (SSE) JSON-RPC 提取
-------------------------------------------------------------------------------

lan_http = {}

local function trim(s)
    if type(s) ~= "string" then return "" end
    return (s:gsub("^%s+", ""):gsub("%s+$", ""))
end

-- 解析 http:// 或 https:// URL
function lan_http.parse_url(url)
    if type(url) ~= "string" then return nil, "invalid url" end
    local scheme, host, port_str, path = url:match("^([Hh][Tt][Tt][Pp][Ss]?)://([^/:]+)(:?%d*)(.*)$")
    if not scheme or not host then
        return nil, "only http:// and https:// are supported"
    end
    scheme = scheme:lower()
    local default_port = (scheme == "https") and 443 or 80
    local port = default_port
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
        scheme = scheme,
        secure = (scheme == "https"),
        host = host,
        port = port,
        path = path,
    }
end

-- 构造 HTTP/1.1 请求报文（纯函数，便于单测）
function lan_http.build_request(method, host, port, path, headers, body, secure)
    method = (method or "GET"):upper()
    body = body or ""
    local default_port = secure and 443 or 80
    local host_hdr = (port == default_port) and host or (host .. ":" .. tostring(port))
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

-- 从 SSE (text/event-stream) 响应体中提取最后一条包含 result/error 的 JSON-RPC 对象字符串
function lan_http.extract_sse_json(raw)
    if type(raw) ~= "string" then return nil end
    local last_json = nil
    local buf = {}

    local function flush()
        if #buf == 0 then return end
        local payload = trim(table.concat(buf, "\n"))
        buf = {}
        if #payload > 0 and payload ~= "[DONE]" then
            local obj = cjson_safe and cjson_safe.decode(payload) or nil
            if type(obj) == "table" and (obj.result ~= nil or obj.error ~= nil) then
                last_json = payload
            end
        end
    end

    for line in (raw .. "\n"):gmatch("([^\r\n]*)\r?\n") do
        if line:sub(1, 5) == "data:" then
            buf[#buf + 1] = trim(line:sub(6))
        elseif line == "" then
            flush()
        end
    end
    flush()
    return last_json
end

-- 解码 Transfer-Encoding: chunked 响应体
local function read_chunked_body(sock, timeout)
    local chunks = {}
    local total = 0
    local max_bytes = 65536
    while true do
        local sz_line, err = copas.receive(sock, "*l", nil, timeout)
        if not sz_line then return nil, "chunk size read failed: " .. tostring(err) end
        local hex = sz_line:match("^%s*([%da-fA-F]+)")
        local sz = hex and tonumber(hex, 16) or nil
        if not sz then return nil, "invalid chunk size" end
        if sz == 0 then
            -- 读取尾部空行
            copas.receive(sock, "*l", nil, timeout)
            break
        end
        if total + sz > max_bytes then
            return nil, "response too large"
        end
        local data, derr, partial = copas.receive(sock, sz, nil, timeout)
        local piece = data or partial or ""
        if #piece < sz then
            return nil, "chunk body truncated: " .. tostring(derr)
        end
        chunks[#chunks + 1] = piece
        total = total + #piece
        copas.receive(sock, "*l", nil, timeout) -- CRLF
    end
    return table.concat(chunks)
end

-- 发起 HTTP/1.1 请求（必须在 copas 协程中调用）
-- opts: { method="POST", url="http://...", headers={...}, body="...", timeout=8 }
-- 返回: { status=200, headers={...}, body="..." } | nil, err
function lan_http.request(opts)
    if type(opts) ~= "table" then return nil, "invalid opts" end
    local parsed, perr = lan_http.parse_url(opts.url)
    if not parsed then return nil, perr end

    local timeout = tonumber(opts.timeout) or 8
    local sock, cerr
    if parsed.secure then
        sock, cerr = net_connect("tcp", parsed.host, parsed.port, 1, true)
    else
        sock, cerr = net_connect("tcp", parsed.host, parsed.port)
    end
    if not sock then
        return nil, "connect failed: " .. tostring(cerr)
    end

    local raw_req = lan_http.build_request(
        opts.method or "GET",
        parsed.host,
        parsed.port,
        parsed.path,
        opts.headers,
        opts.body,
        parsed.secure
    )

    local ok, serr = copas.send(sock, raw_req, 1, #raw_req, timeout)
    if not ok then
        pcall(function() sock:close() end)
        return nil, "send failed: " .. tostring(serr)
    end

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

    local body = ""
    local te = (resp_headers["transfer-encoding"] or ""):lower()
    local cl = tonumber(resp_headers["content-length"])
    if status == 204 or status == 202 and cl == 0 then
        body = ""
    elseif te:find("chunked", 1, true) then
        local cbody, cerr2 = read_chunked_body(sock, timeout)
        if not cbody then
            pcall(function() sock:close() end)
            return nil, cerr2
        end
        body = cbody
    elseif cl and cl > 0 then
        if cl > 65536 then
            pcall(function() sock:close() end)
            return nil, "response too large"
        end
        local data, berr, partial = copas.receive(sock, cl, nil, timeout)
        body = data or partial or ""
        if not data and #body == 0 and berr ~= "closed" then
            pcall(function() sock:close() end)
            return nil, "body read failed: " .. tostring(berr)
        end
    elseif cl == nil and status ~= 202 then
        local chunks = {}
        local total = 0
        while total < 65536 do
            local data, _, partial = copas.receivePartial(sock, 2048, nil, timeout)
            local piece = data or partial
            if piece and #piece > 0 then
                chunks[#chunks + 1] = piece
                total = total + #piece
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
