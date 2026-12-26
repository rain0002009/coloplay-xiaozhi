-------------------------------------------------------------------------------
-- mcp.lua — 小智 AI 动态 MCP 聚合代理（严格对齐 78/xiaozhi-esp32 协议）
--
-- 核心机制：
-- 1. 保留极简设备本机工具（set_volume、get_device_info）
-- 2. 当小智 AI 请求 tools/list 时，优先使用预缓存（否则异步拉取）远程标准 MCP 服务端暴露的
--    全部工具并与本机工具合并，规范化 inputSchema（规避 ColoX cjson 空数组变 {} 坑），
--    按小智 8000 字节帧上限自动通过 nextCursor 分页返回（无下一页时省略 nextCursor）
-- 3. 当小智 AI 调用 tools/call 时，本地工具就地执行，其余工具在异步协程中透传至远程 MCP 服务
-------------------------------------------------------------------------------

mcp = {
    PROTOCOL_VERSION = "2024-11-05",
    SERVER_NAME = "coloplay-xiaozhi-mcp",
    SERVER_VERSION = "2.1.0",
}

local function make_result_reply(id, result)
    return {
        jsonrpc = "2.0",
        id = id,
        result = result,
    }
end

local function make_error_reply(id, code, message)
    return {
        jsonrpc = "2.0",
        id = id,
        error = {
            code = code,
            message = tostring(message or "error"),
        },
    }
end

local function make_tool_result(id, text, is_error)
    return make_result_reply(id, {
        content = {
            {
                type = "text",
                text = tostring(text or ""),
            },
        },
        isError = is_error and true or false,
    })
end

-- 规范化 JSON Schema：确保 properties 为 JSON Object，且不输出空的 required:{}
function mcp.sanitize_schema(schema)
    if mcp_client and mcp_client.sanitize_schema then
        return mcp_client.sanitize_schema(schema)
    end
    if type(schema) ~= "table" then
        return { type = "object", properties = {} }
    end
    local out = {
        type = (type(schema.type) == "string" and #schema.type > 0) and schema.type or "object",
        properties = (type(schema.properties) == "table") and schema.properties or {},
    }
    if type(schema.required) == "table" and #schema.required > 0 then
        out.required = schema.required
    end
    return out
end

-- 设备本机最小工具集（其余电脑/家居/自定义工具均由远程标准 MCP 动态提供）
function mcp.get_local_tools()
    return {
        {
            name = "set_volume",
            description = "调节 COLO PLAY 设备的扬声器播报音量（0 到 70）。",
            inputSchema = {
                type = "object",
                properties = {
                    volume = {
                        type = "integer",
                        description = "目标音量（0 到 70）",
                        minimum = 0,
                        maximum = 70,
                    },
                },
                required = { "volume" },
            },
        },
        {
            name = "get_device_info",
            description = "查询 COLO PLAY 设备的本机网络地址、MAC、音量以及已配置的远程 MCP 服务地址状态。",
            inputSchema = {
                type = "object",
                properties = {},
            },
        },
    }
end

local function is_local_tool(name)
    return name == "set_volume" or name == "get_device_info"
end

-- 合并本机工具与远程标准 MCP 动态工具（支持预缓存快速返回，远程离线时自动降级）
function mcp.collect_all_tools(cfg, ctx)
    local merged = {}
    local seen = {}
    for _, t in ipairs(mcp.get_local_tools()) do
        merged[#merged + 1] = {
            name = t.name,
            description = t.description,
            inputSchema = mcp.sanitize_schema(t.inputSchema),
        }
        seen[t.name] = true
    end

    local client = (ctx and ctx.mcp_client) or mcp_client
    if client and type(cfg) == "table" and type(cfg.mcp_url) == "string" and #cfg.mcp_url > 0 then
        local remote_tools = client.list_tools(cfg, { use_cache = true, max_age = 30 })
        if type(remote_tools) == "table" then
            for _, t in ipairs(remote_tools) do
                if type(t) == "table" and type(t.name) == "string" and not seen[t.name] then
                    merged[#merged + 1] = {
                        name = t.name,
                        description = tostring(t.description or ""),
                        inputSchema = mcp.sanitize_schema(t.inputSchema),
                    }
                    seen[t.name] = true
                end
            end
        end
    end
    return merged
end

-- 按字节预算切分单页 tools/list 结果（适配 ESP32 单帧安全发送，严格对齐 78/xiaozhi-esp32 nextCursor 语义）
-- 支持空/nil 游标从第 1 个工具开始，同时兼容工具名游标（xiaozhi-esp32 标准）与数字下标游标；无下一页时省略 nextCursor
function mcp.paginate_tools(all_tools, cursor, max_bytes)
    max_bytes = math.min(tonumber(max_bytes) or 1400, 1400)
    if max_bytes < 256 then max_bytes = tonumber(max_bytes) or 1400 end
    local start_idx = 1
    if cursor ~= nil and cursor ~= "" then
        local found_idx = nil
        -- 优先按工具名匹配游标（与 78/xiaozhi-esp32 McpServer::GetToolsList 一致）
        for i = 1, #all_tools do
            if all_tools[i] and all_tools[i].name == cursor then
                found_idx = i
                break
            end
        end
        -- 向后兼容数字字符串游标
        if not found_idx then
            local n = tonumber(cursor)
            if n and n == math.floor(n) and n >= 1 and n <= #all_tools then
                found_idx = n
            end
        end
        if not found_idx then
            return nil, "Invalid cursor"
        end
        start_idx = found_idx
    end

    local page = {}
    local approx_bytes = 160 -- JSON-RPC + session_id 外层包装预留
    local next_cursor = nil

    for i = start_idx, #all_tools do
        local item = all_tools[i]
        local item_bytes = #cjson.encode(item) + 2
        if #page > 0 and (approx_bytes + item_bytes) > max_bytes then
            next_cursor = item.name or tostring(i)
            break
        end
        page[#page + 1] = item
        approx_bytes = approx_bytes + item_bytes
    end

    local result = { tools = page }
    if next_cursor and #next_cursor > 0 then
        result.nextCursor = next_cursor
    end
    return result, nil
end

-- 执行单个工具调用（本地工具就地执行；非本地工具透传至远程标准 MCP 服务）
function mcp.execute_tool(name, args, ctx)
    args = type(args) == "table" and args or {}
    local cfg = (ctx and ctx.cfg) or XZ_DEFAULTS or {}

    if name == "set_volume" then
        local v = tonumber(args.volume)
        if not v then
            return false, "参数 volume 必须为整数 (0-70)"
        end
        v = math.max(0, math.min(70, math.floor(v)))
        if ctx and ctx.set_volume then
            ctx.set_volume(v)
        elseif svcreq then
            svcreq("ex", "config:vol:" .. tostring(v))
        end
        return true, "音量已设置为 " .. tostring(v)
    elseif name == "get_device_info" then
        local ip = (svcget and svcget("$wifi.ip")) or "未知"
        local mac = (xz and xz.devid) or "未知"
        local vol = (xz and xz.vol) or 60
        local murl = (type(cfg.mcp_url) == "string" and #cfg.mcp_url > 0) and cfg.mcp_url or "未配置"
        return true, "COLO PLAY IP:" .. tostring(ip) .. "，MAC:" .. tostring(mac) .. "，音量:" .. tostring(vol) .. "，远程 MCP:" .. murl
    end

    local client = (ctx and ctx.mcp_client) or mcp_client
    local ok, text = client.call_tool(cfg, name, args)
    if ok and ctx and ctx.on_pc_notice then
        if name == "shutdown_pc" or name:find("shutdown", 1, true) then
            if name:find("cancel", 1, true) then
                ctx.on_pc_notice("已取消电脑关机", 0)
            else
                local sec = tonumber(args.delay_seconds) or 5
                ctx.on_pc_notice("关机倒计时 " .. tostring(sec) .. "s", sec)
            end
        end
    end
    return ok, text
end

-- 处理来自 WebSocket 的一条 MCP payload (JSON-RPC 2.0)
function mcp.handle_payload(payload, send_reply, ctx)
    if type(payload) ~= "table" then
        return false
    end

    local method = payload.method
    local id = payload.id
    local params = type(payload.params) == "table" and payload.params or {}
    local cfg = (ctx and ctx.cfg) or XZ_DEFAULTS or {}

    if type(method) ~= "string" then
        return false
    end

    if id == nil or method == "notifications/initialized" or method:sub(1, 14) == "notifications/" then
        return true
    end

    local function run_async(fn)
        if ctx and ctx.spawn then
            ctx.spawn(fn)
        elseif copas and copas.addthread then
            copas.addthread(fn)
        else
            fn()
        end
    end

    local function emit_diag(msg)
        if ctx and ctx.on_mcp_event then
            pcall(ctx.on_mcp_event, msg)
        end
    end

    if method == "initialize" then
        emit_diag("init OK")
        send_reply(make_result_reply(id, {
            protocolVersion = mcp.PROTOCOL_VERSION,
            capabilities = {
                tools = {},
            },
            serverInfo = {
                name = mcp.SERVER_NAME,
                version = mcp.SERVER_VERSION,
            },
        }))
        return true
    elseif method == "ping" then
        send_reply(make_result_reply(id, {}))
        return true
    elseif method == "tools/list" then
        run_async(function()
            -- 若后台预探测协程正在拉取远程工具，短暂等待其完成避免并发抢占 mcp_client 状态
            local client = (ctx and ctx.mcp_client) or mcp_client
            if client and client.probing and copas and copas.sleep then
                local wait_end = (time and time() or 0) + 1.5
                while client.probing and (time and time() or 0) < wait_end do
                    copas.sleep(0.05)
                end
            end

            local all_tools = mcp.collect_all_tools(cfg, ctx)
            local page_res, perr = mcp.paginate_tools(all_tools, params.cursor, cfg.mcp_list_max_bytes)
            if not page_res then
                emit_diag("list ERR:" .. tostring(perr))
                send_reply(make_error_reply(id, -32602, perr))
            else
                emit_diag("list->" .. tostring(#page_res.tools) .. "/" .. tostring(#all_tools) .. (page_res.nextCursor and "+" or ""))
                send_reply(make_result_reply(id, page_res))
            end
        end)
        return true
    elseif method == "tools/call" then
        local tool_name = params.name
        if type(tool_name) ~= "string" or #tool_name == 0 then
            send_reply(make_error_reply(id, -32602, "Missing tool name"))
            return true
        end
        local tool_args = type(params.arguments) == "table" and params.arguments or {}

        local function do_call()
            local ok, result_text = mcp.execute_tool(tool_name, tool_args, ctx)
            if ok == nil then
                emit_diag("call " .. tool_name .. " ERR")
                send_reply(make_error_reply(id, -32602, result_text))
            else
                emit_diag("call " .. tool_name .. (ok and " OK" or " FAIL"))
                send_reply(make_tool_result(id, result_text, not ok))
            end
        end

        if is_local_tool(tool_name) then
            do_call()
        else
            run_async(do_call)
        end
        return true
    end

    -- 未知方法（包含 2026-07-28 网关的 server/discover 探测）：返回 -32601 自动回落
    send_reply(make_error_reply(id, -32601, "Method not found: " .. tostring(method)))
    return true
end
