-------------------------------------------------------------------------------
-- mcp_client.lua — 标准 MCP Streamable HTTP 客户端（运行在 Copas 协程中）
--
-- 协议特性：
-- - POST <mcp_url> 发送标准 JSON-RPC 2.0 请求（initialize / notifications/initialized /
--   tools/list / tools/call）
-- - 自动管理 Mcp-Session-Id 会话头，并在会话过期 (400/404) 时自动重新初始化一次
-- - 同时携带 Authorization: Bearer <token> 与 X-Auth-Token: <token>（兼容各类标准 MCP 服务）
-- - 同时解析 application/json 与 text/event-stream (SSE) 响应
-- - 内置预缓存与连接状态跟踪（供首页展示 MCP 连接状态，避免小智握手时首次查询超时）
-------------------------------------------------------------------------------

mcp_client = {
    http_request = nil, -- 可由单元测试注入替代 lan_http.request
    session_id = nil,
    initialized_url = nil,
    req_seq = 0,
    cached_tools = nil,
    cached_at = 0,
    status = "unconfigured", -- unconfigured | checking | connected | error
    probing = false,
    last_error = nil,
}

local function now_sec()
    return (time and time()) or 0
end

function mcp_client.reset()
    mcp_client.session_id = nil
    mcp_client.initialized_url = nil
    mcp_client.cached_tools = nil
    mcp_client.cached_at = 0
    mcp_client.status = "unconfigured"
    mcp_client.probing = false
    mcp_client.last_error = nil
end

local function is_configured(cfg)
    return type(cfg) == "table" and type(cfg.mcp_url) == "string" and #cfg.mcp_url > 0
end

-- 规整 inputSchema，规避 ColoX cjson 将空数组 required:[] 往返编码成 {} 的问题
function mcp_client.sanitize_schema(schema)
    if type(schema) ~= "table" then
        return { type = "object", properties = {} }
    end
    local out = {
        type = (type(schema.type) == "string" and #schema.type > 0) and schema.type or "object",
        properties = (type(schema.properties) == "table") and schema.properties or {},
    }
    if type(schema.required) == "table" and #schema.required > 0 then
        local req = {}
        for i = 1, #schema.required do
            if type(schema.required[i]) == "string" then
                req[#req + 1] = schema.required[i]
            end
        end
        if #req > 0 then
            out.required = req
        end
    end
    return out
end

local function make_headers(cfg)
    local h = {
        ["Content-Type"] = "application/json",
        ["Accept"] = "application/json, text/event-stream",
    }
    local tok = cfg and cfg.mcp_token or ""
    if type(tok) == "string" and #tok > 0 then
        h["Authorization"] = tok:find(" ") and tok or ("Bearer " .. tok)
        h["X-Auth-Token"] = tok
    end
    if mcp_client.session_id and #mcp_client.session_id > 0 then
        h["Mcp-Session-Id"] = mcp_client.session_id
    end
    return h
end

local function decode_rpc_response(resp)
    if not resp then return nil, "no response" end
    if resp.status == 202 or not resp.body or #resp.body == 0 then
        return nil, nil
    end
    local ct = (resp.headers and resp.headers["content-type"] or ""):lower()
    local json_text = resp.body
    if ct:find("text/event-stream", 1, true) then
        json_text = lan_http.extract_sse_json(resp.body)
        if not json_text then
            return nil, "empty sse stream"
        end
    end
    local obj, err = cjson_safe.decode(json_text)
    if type(obj) ~= "table" then
        return nil, "invalid json: " .. tostring(err)
    end
    return obj, nil
end

local function post_jsonrpc(cfg, payload)
    local requester = mcp_client.http_request or lan_http.request
    local resp, err = requester({
        method = "POST",
        url = cfg.mcp_url,
        headers = make_headers(cfg),
        body = cjson.encode(payload),
        timeout = tonumber(cfg.mcp_timeout) or 6,
    })
    if not resp then
        return nil, nil, "无法连接 MCP 服务: " .. tostring(err)
    end
    if resp.headers and resp.headers["mcp-session-id"] and #resp.headers["mcp-session-id"] > 0 then
        mcp_client.session_id = resp.headers["mcp-session-id"]
    end
    if resp.status == 401 or resp.status == 403 then
        return resp.status, nil, "MCP 认证失败(HTTP " .. tostring(resp.status) .. ")，请在插件配置页检查密钥"
    end
    local obj, derr = decode_rpc_response(resp)
    if resp.status >= 400 then
        local detail = (obj and obj.error and obj.error.message) or ("HTTP " .. tostring(resp.status))
        return resp.status, obj, detail
    end
    if derr then
        return resp.status, nil, derr
    end
    return resp.status, obj, nil
end

-- 确保与远程 MCP 服务完成 initialize + notifications/initialized 握手
function mcp_client.ensure_initialized(cfg)
    if not is_configured(cfg) then
        mcp_client.status = "unconfigured"
        return false, "未配置 MCP 服务地址"
    end
    if mcp_client.initialized_url == cfg.mcp_url then
        return true, nil
    end

    mcp_client.session_id = nil
    mcp_client.req_seq = mcp_client.req_seq + 1
    local status, obj, err = post_jsonrpc(cfg, {
        jsonrpc = "2.0",
        id = mcp_client.req_seq,
        method = "initialize",
        params = {
            protocolVersion = "2024-11-05",
            capabilities = {},
            clientInfo = {
                name = "coloplay-xiaozhi-mcp",
                version = "2.1.0",
            },
        },
    })
    if err or not obj or obj.error then
        local msg = err or (obj and obj.error and obj.error.message) or ("initialize 失败 (" .. tostring(status) .. ")")
        mcp_client.last_error = msg
        mcp_client.status = "error"
        return false, msg
    end

    -- 发送标准 MCP notifications/initialized 通知（允许服务端返回 202）
    post_jsonrpc(cfg, {
        jsonrpc = "2.0",
        method = "notifications/initialized",
        params = {},
    })

    mcp_client.initialized_url = cfg.mcp_url
    mcp_client.last_error = nil
    return true, nil
end

-- 发送带会话失效自动重试的标准 JSON-RPC 请求
local function rpc_call(cfg, method, params)
    for attempt = 1, 2 do
        local ok, ierr = mcp_client.ensure_initialized(cfg)
        if not ok then
            return nil, ierr
        end
        mcp_client.req_seq = mcp_client.req_seq + 1
        local status, obj, err = post_jsonrpc(cfg, {
            jsonrpc = "2.0",
            id = mcp_client.req_seq,
            method = method,
            params = params or {},
        })
        if (status == 400 or status == 404) and attempt == 1 and mcp_client.session_id then
            mcp_client.session_id = nil
            mcp_client.initialized_url = nil
        else
            if err then
                mcp_client.last_error = err
                mcp_client.status = "error"
                return nil, err
            end
            if not obj then
                mcp_client.last_error = "MCP 返回空响应"
                mcp_client.status = "error"
                return nil, mcp_client.last_error
            end
            if obj.error then
                local emsg = (type(obj.error) == "table" and obj.error.message) or tostring(obj.error)
                mcp_client.last_error = emsg
                return nil, emsg
            end
            mcp_client.last_error = nil
            return obj.result, nil
        end
    end
    mcp_client.status = "error"
    return nil, "MCP 请求重试失败"
end

-- 动态拉取远程标准 MCP 服务暴露的工具列表（支持预缓存命中与 mcp_max_tools 内存上限保护）
function mcp_client.list_tools(cfg, opts)
    if not is_configured(cfg) then
        mcp_client.cached_tools = {}
        mcp_client.cached_at = 0
        mcp_client.status = "unconfigured"
        return {}, nil
    end

    opts = type(opts) == "table" and opts or {}
    local max_age = tonumber(opts.max_age) or 30
    if opts.use_cache and type(mcp_client.cached_tools) == "table" and mcp_client.initialized_url == cfg.mcp_url then
        if (now_sec() - (mcp_client.cached_at or 0)) < max_age then
            return mcp_client.cached_tools, nil
        end
    end

    local max_tools = tonumber(cfg.mcp_max_tools) or 24
    local tools = {}
    local cursor = nil
    for _ = 1, 8 do
        local params = {}
        if cursor and #cursor > 0 then
            params.cursor = cursor
        end
        local res, err = rpc_call(cfg, "tools/list", params)
        if not res then
            mcp_client.status = "error"
            return nil, err
        end
        if type(res.tools) == "table" then
            for _, t in ipairs(res.tools) do
                if type(t) == "table" and type(t.name) == "string" and #t.name > 0 then
                    tools[#tools + 1] = {
                        name = t.name,
                        description = tostring(t.description or ""),
                        inputSchema = mcp_client.sanitize_schema(t.inputSchema),
                    }
                    if #tools >= max_tools then
                        mcp_client.cached_tools = tools
                        mcp_client.cached_at = now_sec()
                        mcp_client.status = "connected"
                        return tools, nil
                    end
                end
            end
        end
        cursor = (type(res.nextCursor) == "string" and #res.nextCursor > 0) and res.nextCursor or nil
        if not cursor then break end
    end

    mcp_client.cached_tools = tools
    mcp_client.cached_at = now_sec()
    mcp_client.status = "connected"
    return tools, nil
end

-- 后台异步探测并预缓存远程 MCP 工具（不阻塞 UI 与 WebSocket 握手）
function mcp_client.probe_async(cfg)
    if not is_configured(cfg) then
        mcp_client.status = "unconfigured"
        mcp_client.cached_tools = nil
        mcp_client.cached_at = 0
        return
    end
    if mcp_client.probing then return end
    if not copas or not copas.addthread then return end

    mcp_client.probing = true
    if mcp_client.status ~= "connected" then
        mcp_client.status = "checking"
    end
    pcall(copas.addthread, function()
        pcall(function()
            mcp_client.list_tools(cfg, { use_cache = false })
        end)
        mcp_client.probing = false
    end)
end

-- 将小智 AI 的 tools/call 透传到远程标准 MCP 服务
function mcp_client.call_tool(cfg, name, args)
    if not is_configured(cfg) then
        return false, "未配置远程 MCP 服务地址，请在 COLO PLAY 插件配置页填写 MCP URL 与密钥"
    end
    local res, err = rpc_call(cfg, "tools/call", {
        name = name,
        arguments = type(args) == "table" and args or {},
    })
    if not res then
        return false, "调用 MCP 工具 " .. tostring(name) .. " 失败: " .. tostring(err)
    end

    mcp_client.status = "connected"
    local is_err = (res.isError == true)
    local parts = {}
    if type(res.content) == "table" then
        for _, item in ipairs(res.content) do
            if type(item) == "table" and type(item.text) == "string" then
                parts[#parts + 1] = item.text
            end
        end
    end
    local text = (#parts > 0) and table.concat(parts, "\n") or cjson.encode(res)
    return (not is_err), text, res
end
