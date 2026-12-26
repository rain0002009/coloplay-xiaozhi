-------------------------------------------------------------------------------
-- ui.lua — COLO PLAY 240×240 圆屏 UI（coloX-4 调色板模式）
--
-- 页面：
-- - 首页 (boot / ota / ready / error)：呼吸光球、状态提示、电脑代理 IP、设备 MAC
-- - 激活页 (activate)：6 位 xiaozhi.me 激活码卡片、绑定轮询动画
-- - 对话页 (connecting / listening / speaking)：状态胶囊、电脑关机倒计时警示条、中英混排自动换行气泡
-- - 顶部/底部覆盖层：旋钮音量调节条
-------------------------------------------------------------------------------

xzui = {
    pal = {},
    anim = 0,
    MAXL = 5,
}

function xz_ui_init()
    xzui.pal.bg   = palrgb(8,  16,  18,  24)
    xzui.pal.card = palrgb(9,  34,  40,  52)
    xzui.pal.acnt = palrgb(10, 0,   202, 190)
    xzui.pal.txt  = palrgb(11, 228, 232, 238)
    xzui.pal.dim  = palrgb(12, 120, 128, 140)
    xzui.pal.user = palrgb(13, 64,  120, 220)
    xzui.pal.ai   = palrgb(14, 42,  112, 102)
    xzui.pal.warn = palrgb(15, 224, 92,  60)
    xzui.MAXL = 5
end

-- 估算 UTF-8 字符串像素宽度（ASCII=8px，CJK=16px，适配 ColoPLAY print size=16）
function xzui_measure(s, sz)
    sz = sz or 16
    s = tostring(s or "")
    local w = 0
    local i = 1
    local n = #s
    while i <= n do
        local b = string.byte(s, i)
        if b >= 128 then
            w = w + sz
            if b < 224 then
                i = i + 2
            elseif b < 240 then
                i = i + 3
            else
                i = i + 4
            end
        else
            w = w + (sz >= 16 and 8 or 8)
            i = i + 1
        end
    end
    return w
end

function xzui_print(s, x, y, col, sz)
    print(tostring(s or ""), x, y, col, 0, sz or 16)
end

function xzui_printc(s, y, col, sz)
    s = tostring(s or "")
    local w = xzui_measure(s, sz)
    print(s, (240 - w) // 2, y, col, 0, sz or 16)
end

function xzui_printr(s, rx, y, col, sz)
    s = tostring(s or "")
    local w = xzui_measure(s, sz)
    print(s, rx - w, y, col, 0, sz or 16)
end

function xzui_trunc(s, maxw, sz)
    s = tostring(s or "")
    if xzui_measure(s, sz) <= maxw then return s end
    local ell = "…"
    local limit = maxw - xzui_measure(ell, sz)
    local out = ""
    for p, _ in utf8.codes(s) do
        local nxt = utf8.offset(s, 2, p)
        local ch = nxt and s:sub(p, nxt - 1) or s:sub(p)
        if xzui_measure(out .. ch, sz) > limit then break end
        out = out .. ch
    end
    return out .. ell
end

function xzui_wrap(s, maxw, max_lines, sz)
    s = tostring(s or "")
    local lines = {}
    local cur = ""
    for p, _ in utf8.codes(s) do
        local nxt = utf8.offset(s, 2, p)
        local ch = nxt and s:sub(p, nxt - 1) or s:sub(p)
        if ch == "\n" then
            lines[#lines + 1] = cur
            cur = ""
            if #lines >= max_lines then break end
        elseif xzui_measure(cur .. ch, sz) > maxw then
            lines[#lines + 1] = cur
            cur = ch
            if #lines >= max_lines then break end
        else
            cur = cur .. ch
        end
    end
    if #cur > 0 and #lines < max_lines then
        lines[#lines + 1] = cur
    elseif #cur > 0 and #lines == max_lines then
        lines[max_lines] = xzui_trunc(lines[max_lines], maxw, sz)
    end
    if #lines == 0 then lines[1] = "" end
    return lines
end

function xz_ui_add(who, text)
    xz.msgs[#xz.msgs + 1] = { who = who, text = tostring(text or "") }
    while #xz.msgs > 8 do
        table.remove(xz.msgs, 1)
    end
end

-- 绘制关机倒计时 / PC 通知浮条
local function xzui_draw_pc_banner()
    if not xz.pc_notice or #xz.pc_notice == 0 then return end
    local now = time()
    if xz.pc_deadline and xz.pc_deadline > 0 then
        local rem = math.ceil(xz.pc_deadline - now)
        if rem <= 0 then
            xz.pc_notice = nil
            xz.pc_deadline = nil
            return
        end
        local txt = "关机倒计时 " .. tostring(rem) .. "s (可说取消)"
        rectfill(24, 34, 216, 54, xzui.pal.warn)
        xzui_printc(xzui_trunc(txt, 184, 16), 36, xzui.pal.txt, 16)
    elseif xz.pc_notice_t and (now - xz.pc_notice_t) < 4 then
        rectfill(32, 34, 208, 54, xzui.pal.card)
        xzui_printc(xzui_trunc(xz.pc_notice, 168, 16), 36, xzui.pal.acnt, 16)
    else
        xz.pc_notice = nil
    end
end

function xzui_home()
    cls(xzui.pal.bg)
    xzui_printc("小智 AI · 控电脑", 24, xzui.pal.txt, 16)

    -- 呼吸圆环
    local r = 30 + math.floor(math.sin(xzui.anim * 0.15) * 4)
    local ring_col = (xz.state == "error") and xzui.pal.warn or xzui.pal.acnt
    circ(120, 102, r + 6, xzui.pal.card)
    circ(120, 102, r, ring_col)
    circfill(120, 102, 22, xzui.pal.card)

    -- 麦克风简笔图标
    rectfill(116, 91, 124, 105, ring_col)
    line(112, 104, 112, 108, ring_col)
    line(128, 104, 128, 108, ring_col)
    line(112, 108, 128, 108, ring_col)
    line(120, 108, 120, 114, ring_col)

    -- 状态文字
    if xz.state == "ready" then
        xzui_printc("按确认键开始对话", 150, xzui.pal.txt, 16)
    elseif xz.state == "connecting" then
        xzui_printc("连接小智中...", 150, xzui.pal.acnt, 16)
    elseif xz.state == "ota" or xz.state == "boot" then
        xzui_printc("正在获取配置...", 150, xzui.pal.dim, 16)
    elseif xz.state == "error" then
        xzui_printc(xzui_trunc("出错: " .. tostring(xz.err or ""), 200, 16), 150, xzui.pal.warn, 16)
    end

    -- 显示 PC 代理配置状态 & 设备 MAC
    local pc_hint = (xz.cfg and xz.cfg.pc_host and #xz.cfg.pc_host > 0)
        and ("PC " .. xz.cfg.pc_host)
        or "PC 未配置"
    xzui_printc(xzui_trunc(pc_hint, 180, 16), 178, xzui.pal.dim, 16)
    xzui_printc(xzui_trunc(xz.devid or "", 170, 8), 204, xzui.pal.dim, 8)
end

function xzui_activate()
    cls(xzui.pal.bg)
    xzui_printc("设备激活", 22, xzui.pal.txt, 16)
    xzui_printc(xzui_trunc(xz.act_msg or "请在 xiaozhi.me 绑定", 196, 16), 50, xzui.pal.dim, 16)

    local code = tostring(xz.act_code or "......")
    rectfill(42, 82, 198, 126, xzui.pal.card)
    rect(42, 82, 198, 126, xzui.pal.acnt)
    xzui_printc(code, 96, xzui.pal.acnt, 16)

    xzui_printc("xiaozhi.me 输入激活码", 142, xzui.pal.txt, 16)
    local dots = string.rep(".", (math.floor(xzui.anim / 12) % 3) + 1)
    xzui_printc("等待绑定中" .. dots, 168, xzui.pal.dim, 16)
    xzui_printc(xzui_trunc(xz.devid or "", 170, 8), 198, xzui.pal.dim, 8)
end

function xzui_chat()
    cls(xzui.pal.bg)

    -- 顶部状态栏
    local status_txt = "聆听中·请说话"
    local status_col = xzui.pal.acnt
    if xz.state == "connecting" then
        status_txt = "连接中..."
        status_col = xzui.pal.dim
    elseif xz.state == "speaking" then
        status_txt = "回答中·可打断"
        status_col = xzui.pal.warn
    elseif xz.thinking then
        status_txt = "思考中..."
        status_col = xzui.pal.dim
    end

    local pulse = 4 + math.floor(math.abs(math.sin(xzui.anim * 0.2)) * 3)
    circfill(52, 20, pulse, status_col)
    xzui_print(status_txt, 66, 12, status_col, 16)

    -- 可选关机倒计时浮条
    xzui_draw_pc_banner()

    -- 自底向上绘制最近消息气泡（适配 240×240 圆屏安全边距）
    local top_y = (xz.pc_notice and #xz.pc_notice > 0) and 58 or 38
    local cur_y = 212
    for idx = #xz.msgs, 1, -1 do
        local m = xz.msgs[idx]
        local maxw = (m.who == "sys") and 196 or 168
        local lines = xzui_wrap(m.text, maxw, xzui.MAXL, 16)
        local h = #lines * 18 + 8
        if cur_y - h < top_y then break end

        local box_y0 = cur_y - h
        local box_y1 = cur_y - 2
        if m.who == "sys" then
            xzui_printc(lines[1], box_y0 + 4, xzui.pal.dim, 16)
        elseif m.who == "user" then
            local bw = 0
            for _, ln in ipairs(lines) do
                bw = math.max(bw, xzui_measure(ln, 16))
            end
            local bx0 = math.max(36, 212 - bw - 12)
            rectfill(bx0, box_y0, 212, box_y1, xzui.pal.user)
            for li, ln in ipairs(lines) do
                xzui_printr(ln, 206, box_y0 + 4 + (li - 1) * 18, xzui.pal.txt, 16)
            end
        else
            local bw = 0
            for _, ln in ipairs(lines) do
                bw = math.max(bw, xzui_measure(ln, 16))
            end
            local bx1 = math.min(204, 28 + bw + 12)
            rectfill(28, box_y0, bx1, box_y1, xzui.pal.ai)
            for li, ln in ipairs(lines) do
                xzui_print(ln, 34, box_y0 + 4 + (li - 1) * 18, xzui.pal.txt, 16)
            end
        end
        cur_y = box_y0 - 4
    end
end

function xz_ui_draw()
    xzui.anim = xzui.anim + 1
    if xz.state == "activate" then
        xzui_activate()
    elseif xz.state == "ready" or xz.state == "ota" or xz.state == "boot" or xz.state == "error" then
        xzui_home()
    else
        xzui_chat()
    end

    -- 音量调节浮层（持续 1.5 秒）
    if xz.vol_t and (time() - xz.vol_t) < 1.5 then
        local v = xz.vol or 60
        local fill_w = math.floor(120 * v / 70)
        rectfill(60, 214, 180, 224, xzui.pal.card)
        if fill_w > 0 then
            rectfill(60, 214, 60 + fill_w, 224, xzui.pal.acnt)
        end
    end
end
