-------------------------------------------------------------------------------
-- mcp.lua — 小智 AI MCP (Model Context Protocol) JSON-RPC 2.0 服务端
--
-- 协议对齐 xiaozhi-esp32 docs/mcp-protocol.md：
-- - 外层 WebSocket JSON: { session_id=..., type="mcp", payload={ jsonrpc="2.0", ... } }
-- - 支持 initialize (2024-11-05) / notifications/initialized / ping / tools/list / tools/call
-- - 对于 2026-07-28 网关发来的 server/discover 探测返回 -32601，按官方规范自动回落到 legacy 流程
-- - 注册工具：shutdown_pc、cancel_shutdown、get_pc_status、set_volume
-------------------------------------------------------------------------------

mcp = {
    PROTOCOL_VERSION = "2024-11-05",
    SERVER_NAME = "coloplay-xiaozhi-pc",
    SERVER_VERSION = "1.0.0",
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

-- 返回所有已注册工具的 MCP Schema 定义
function mcp.get_tools()
    return {
        {
            name = "shutdown_pc",
            description = "关闭用户的 Windows 电脑。默认延迟 5 秒关机以便反悔，期间可通过 cancel_shutdown 取消。",
            inputSchema = {
                type = "object",
                properties = {
                    delay_seconds = {
                        type = "integer",
                        description = "延迟关机秒数（默认 5 秒，范围 0 到 300）",
                        minimum = 0,
                        maximum = 300,
                    },
                    force = {
                        type = "boolean",
                        description = "是否强制关闭未保存程序（默认 false）",
                    },
                },
            },
        },
        {
            name = "cancel_shutdown",
            description = "取消正在倒计时的 Windows 电脑关机计划。",
            inputSchema = {
                type = "object",
                properties = {},
            },
        },
        {
            name = "get_pc_status",
            description = "查询 Windows 电脑关机代理是否在线，以及当前是否存在待执行的关机倒计时。",
            inputSchema = {
                type = "object",
                properties = {},
            },
        },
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
    }
end

-- 执行单个工具调用（可在 copas 协程中执行网络请求）
-- ctx: { cfg=table, set_volume=fn(vol), on_pc_notice=fn(text, countdown_sec), pc=pc_control }
function mcp.execute_tool(name, args, ctx)
    args = type(args) == "table" and args or {}
    local pc = (ctx and ctx.pc) or pc_control
    local cfg = (ctx and ctx.cfg) or XZ_DEFAULTS or {}

    if name == "shutdown_pc" then
        local ok, msg, data = pc.shutdown(cfg, args)
        if ok and ctx and ctx.on_pc_notice then
            local sec = (type(data) == "table" and tonumber(data.delay_seconds)) or tonumber(cfg.pc_shutdown_delay) or 5
            local tag = (type(data) == "table" and data.dry_run) and "关机演练" or "电脑关机"
            ctx.on_pc_notice(tag .. "倒计时 " .. tostring(sec) .. "s", sec)
        end
        return ok, msg
    elseif name == "cancel_shutdown" then
        local ok, msg = pc.cancel_shutdown(cfg)
        if ok and ctx and ctx.on_pc_notice then
            ctx.on_pc_notice("已取消电脑关机", 0)
        end
        return ok, msg
    elseif name == "get_pc_status" then
        local ok, msg, data = pc.status(cfg)
        if ok and type(data) == "table" then
            local parts = { "电脑代理在线" }
            if data.hostname then parts[#parts + 1] = "主机:" .. tostring(data.hostname) end
            if data.dry_run then parts[#parts + 1] = "(演练模式)" end
            if data.shutdown_scheduled then
                parts[#parts + 1] = "关机倒计时剩余 " .. tostring(data.remaining_seconds or 0) .. " 秒"
            else
                parts[#parts + 1] = "当前无待执行关机任务"
            end
            return true, table.concat(parts, "，")
        end
        return ok, msg
    elseif name == "set_volume" then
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
    end

    return nil, "Unknown tool: " .. tostring(name)
end

-- 处理来自 WebSocket 的一条 MCP payload (JSON-RPC 2.0)
-- send_reply(payload_table): 发送回复回调
-- ctx: { cfg, set_volume, on_pc_notice, pc, spawn }
-- 返回: true 表示已处理
function mcp.handle_payload(payload, send_reply, ctx)
    if type(payload) ~= "table" then
        return false
    end

    local method = payload.method
    local id = payload.id
    local params = type(payload.params) == "table" and payload.params or {}

    -- 忽略无 method 的响应包
    if type(method) ~= "string" then
        return false
    end

    -- 通知类消息（无 id），按 JSON-RPC 2.0 不回包
    if id == nil or method == "notifications/initialized" or method:sub(1, 14) == "notifications/" then
        return true
    end

    if method == "initialize" then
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
        local cursor = params.cursor
        if cursor ~= nil and cursor ~= "" then
            send_reply(make_error_reply(id, -32602, "Invalid cursor"))
            return true
        end
        send_reply(make_result_reply(id, {
            tools = mcp.get_tools(),
        }))
        return true
    elseif method == "tools/call" then
        local tool_name = params.name
        if type(tool_name) ~= "string" or #tool_name == 0 then
            send_reply(make_error_reply(id, -32602, "Missing tool name"))
            return true
        end
        local tool_args = type(params.arguments) == "table" and params.arguments or {}

        local function run_call()
            local ok, result_text = mcp.execute_tool(tool_name, tool_args, ctx)
            if ok == nil then
                send_reply(make_error_reply(id, -32602, result_text))
            else
                send_reply(make_tool_result(id, result_text, not ok))
            end
        end

        -- 网络工具调用放到独立协程执行，避免阻塞 WebSocket 接收和心跳
        if ctx and ctx.spawn then
            ctx.spawn(run_call)
        elseif copas and copas.addthread and tool_name ~= "set_volume" then
            copas.addthread(run_call)
        else
            run_call()
        end
        return true
    end

    -- 未知方法（包括 2026-07-28 网关的 server/discover 探测）：返回 -32601 触发回落
    send_reply(make_error_reply(id, -32601, "Method not found: " .. tostring(method)))
    return true
end
