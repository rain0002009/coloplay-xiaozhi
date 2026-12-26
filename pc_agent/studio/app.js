(() => {
  const TOKEN_KEY = "coloplay_studio_token";
  const LANG_FILE = { py: "script.py", node: "script.js", go: "main.go" };
  const LANG_MONACO = { py: "python", node: "javascript", go: "go" };
  const NAME_RE = /^[a-zA-Z][a-zA-Z0-9_-]{0,63}$/;

  // 教程页 3 个递进式多语言实战示例（全部采用内置轻量 Runner 极简写法，零第三方依赖）
  const TUTORIAL_EXAMPLES = [
    {
      id: "calc_bmi",
      level: "示例 1 · 入门",
      levelClass: "pill-ok",
      title: "读取多类型参数并格式化语音回复（BMI 计算器）",
      name: "calc_bmi",
      description: "根据用户的身高（厘米）和体重（公斤）计算 BMI 身体质量指数，并给出健康建议。",
      timeout: 10,
      inputSchema: {
        type: "object",
        properties: {
          height_cm: { type: "number", description: "身高（厘米），例如 175", default: 175 },
          weight_kg: { type: "number", description: "体重（公斤），例如 68", default: 68 },
        },
        required: ["height_cm", "weight_kg"],
      },
      codes: {
        py: `def run(args):
    h = float(args.get("height_cm") or 0)
    w = float(args.get("weight_kg") or 0)
    if h <= 0 or w <= 0:
        raise ValueError("身高和体重必须大于 0。")

    bmi = w / ((h / 100.0) ** 2)
    if bmi < 18.5:
        advice = "偏瘦，注意均衡营养。"
    elif bmi < 24.0:
        advice = "标准健康范围，继续保持！"
    elif bmi < 28.0:
        advice = "轻微超重，建议适当增加有氧运动。"
    else:
        advice = "偏胖，建议合理控制饮食并坚持锻炼。"

    return f"身高 {h:.0f} 厘米、体重 {w:.1f} 公斤，BMI 为 {bmi:.1f}，属于{advice}"
`,
        go: `package main

import (
	"errors"
	"fmt"
)

func Run(args Args) (any, error) {
	h := args.Float("height_cm", 0)
	w := args.Float("weight_kg", 0)
	if h <= 0 || w <= 0 {
		return nil, errors.New("身高和体重必须大于 0。")
	}

	bmi := w / ((h / 100.0) * (h / 100.0))
	advice := "标准健康范围，继续保持！"
	switch {
	case bmi < 18.5:
		advice = "偏瘦，注意均衡营养。"
	case bmi >= 28.0:
		advice = "偏胖，建议合理控制饮食并坚持锻炼。"
	case bmi >= 24.0:
		advice = "轻微超重，建议适当增加有氧运动。"
	}
	return fmt.Sprintf("身高 %.0f 厘米、体重 %.1f 公斤，BMI 为 %.1f，属于%s", h, w, bmi, advice), nil
}
`,
        node: `module.exports = (args) => {
  const h = Number(args.height_cm || 0);
  const w = Number(args.weight_kg || 0);
  if (!(h > 0) || !(w > 0)) {
    throw new Error("身高和体重必须大于 0。");
  }

  const bmi = w / Math.pow(h / 100, 2);
  let advice = "标准健康范围，继续保持！";
  if (bmi < 18.5) advice = "偏瘦，注意均衡营养。";
  else if (bmi >= 28) advice = "偏胖，建议合理控制饮食并坚持锻炼。";
  else if (bmi >= 24) advice = "轻微超重，建议适当增加有氧运动。";

  return ` + "`身高 ${h.toFixed(0)} 厘米、体重 ${w.toFixed(1)} 公斤，BMI 为 ${bmi.toFixed(1)}，属于${advice}`" + `;
};
`,
      },
    },
    {
      id: "pc_system_info",
      level: "示例 2 · 本机操作",
      levelClass: "pill-info",
      title: "安全查询 Windows 本机系统与磁盘空间",
      name: "pc_system_info",
      description: "查询当前 Windows 电脑的主机名、系统版本、CPU 核心数以及指定盘符（如 C:）的剩余磁盘空间。",
      timeout: 10,
      inputSchema: {
        type: "object",
        properties: {
          drive: { type: "string", description: "要查询的盘符，例如 C: 或 D:", default: "C:" },
        },
      },
      codes: {
        py: `import os
import platform
import shutil
import socket


def run(args, ctx):
    drive = str(args.get("drive") or "C:").strip().upper()
    if len(drive) == 1 and drive.isalpha():
        drive += ":"
    target = drive + "\\\\" if os.name == "nt" else "/"

    total, used, free = shutil.disk_usage(target)
    gb = 1024 ** 3
    mode = "（演练模式）" if ctx.dry_run else ""
    return (
        f"主机 {socket.gethostname()}{mode}（{platform.system()} {platform.release()}，"
        f"{os.cpu_count() or 0} 核 CPU），磁盘 {drive} 总容量 {total / gb:.1f} GB，"
        f"剩余可用 {free / gb:.1f} GB（已用 {used * 100 / total:.0f}%）。"
    )
`,
        go: `package main

import (
	"fmt"
	"os"
	"runtime"
	"strings"
)

func Run(args Args, ctx Context) (any, error) {
	drive := strings.TrimSpace(strings.ToUpper(args.String("drive", "C:")))
	if len(drive) == 1 {
		drive += ":"
	}
	host, _ := os.Hostname()
	cwd, _ := os.Getwd()
	return fmt.Sprintf(
		"主机 %s（%s/%s，%d 核 CPU，dryRun=%v），查询盘符 %s，目录 %s。",
		host, runtime.GOOS, runtime.GOARCH, runtime.NumCPU(), ctx.DryRun, drive, cwd,
	), nil
}
`,
        node: `const fs = require("fs");
const os = require("os");

module.exports = (args, ctx) => {
  let drive = String(args.drive || "C:").trim().toUpperCase();
  if (drive.length === 1) drive += ":";

  const totalMemGb = (os.totalmem() / 1024 ** 3).toFixed(1);
  const freeMemGb = (os.freemem() / 1024 ** 3).toFixed(1);
  let diskText = "";
  if (typeof fs.statfsSync === "function") {
    try {
      const st = fs.statfsSync(process.platform === "win32" ? drive + "\\\\" : "/");
      const totalGb = ((st.blocks * st.bsize) / 1024 ** 3).toFixed(1);
      const freeGb = ((st.bavail * st.bsize) / 1024 ** 3).toFixed(1);
      diskText = ` + "`，磁盘 ${drive} 剩余 ${freeGb}/${totalGb} GB`" + `;
    } catch (_) {}
  }

  const mode = ctx.dryRun ? "（演练模式）" : "";
  return ` + "`主机 ${os.hostname()}${mode}（${os.cpus().length} 核 CPU），内存剩余 ${freeMemGb}/${totalMemGb} GB${diskText}。`" + `;
};
`,
      },
    },
    {
      id: "call_http_webhook",
      level: "示例 3 · 联网集成",
      levelClass: "pill-warn",
      title: "零依赖调用 HTTP API / 智能家居 Webhook",
      name: "call_http_webhook",
      description: "向指定的 HTTP API 或局域网智能家居 Webhook（如 Home Assistant）发送请求，并将返回摘要汇报给用户。",
      timeout: 15,
      inputSchema: {
        type: "object",
        properties: {
          url: {
            type: "string",
            description: "目标 HTTP/HTTPS 接口地址（默认演示只读 GET 请求）",
            default: "https://httpbin.org/get?source=coloplay",
          },
          method: { type: "string", description: "请求方法：GET 或 POST", default: "GET" },
          message: { type: "string", description: "当使用 POST 时附带的消息内容", default: "你好小智" },
        },
        required: ["url"],
      },
      codes: {
        py: `import json
import urllib.request


def run(args):
    url = str(args.get("url") or "").strip()
    method = str(args.get("method") or "GET").upper()
    message = str(args.get("message") or "")
    if not url.startswith(("http://", "https://")):
        raise ValueError("仅支持 http:// 或 https:// 地址。")

    data = None
    headers = {"User-Agent": "coloplay-mcp-script/1.0"}
    if method == "POST":
        data = json.dumps({"message": message}, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=10) as resp:
        body = resp.read(512).decode("utf-8", errors="replace").strip()
        return f"请求成功（HTTP {resp.status}），返回摘要：{body[:180]}"
`,
        go: `package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"strings"
	"time"
)

func Run(args Args) (any, error) {
	u := strings.TrimSpace(args.String("url", ""))
	if !strings.HasPrefix(u, "http://") && !strings.HasPrefix(u, "https://") {
		return nil, errors.New("仅支持 http:// 或 https:// 地址。")
	}
	method := strings.ToUpper(strings.TrimSpace(args.String("method", "GET")))

	var body io.Reader
	if method == "POST" {
		b, _ := json.Marshal(map[string]string{"message": args.String("message", "")})
		body = bytes.NewReader(b)
	}
	req, err := http.NewRequest(method, u, body)
	if err != nil {
		return nil, err
	}
	if method == "POST" {
		req.Header.Set("Content-Type", "application/json")
	}

	client := &http.Client{Timeout: 10 * time.Second}
	resp, err := client.Do(req)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()

	buf, _ := io.ReadAll(io.LimitReader(resp.Body, 512))
	summary := strings.TrimSpace(string(buf))
	if len(summary) > 180 {
		summary = summary[:180]
	}
	return fmt.Sprintf("请求成功（HTTP %d），返回摘要：%s", resp.StatusCode, summary), nil
}
`,
        node: `module.exports = async (args) => {
  const url = String(args.url || "").trim();
  const method = String(args.method || "GET").toUpperCase();
  const message = String(args.message || "");

  if (!url.startsWith("http://") && !url.startsWith("https://")) {
    throw new Error("仅支持 http:// 或 https:// 地址。");
  }

  const opts = { method, headers: { "User-Agent": "coloplay-mcp-script/1.0" } };
  if (method === "POST") {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify({ message });
  }

  const resp = await fetch(url, opts);
  const text = (await resp.text()).trim().slice(0, 180);
  return ` + "`请求成功（HTTP ${resp.status}），返回摘要：${text}`" + `;
};
`,
      },
    },
  ];

  const state = {
    token: sessionStorage.getItem(TOKEN_KEY) || "",
    overview: null,
    activeView: window.location.pathname === "/tutorial" || window.location.hash === "#tutorial" ? "tutorial" : "studio",
    mode: "new", // "new" | "edit" | "readonly"
    selectedName: null,
    schemaTab: "visual",
    params: [],
    pendingImport: null,
    tutorialLangs: { calc_bmi: "py", pc_system_info: "py", call_http_webhook: "py" },
    // Monaco 编辑器状态
    monacoReady: false,
    monacoFailed: false,
    codeEditor: null,
    schemaEditor: null,
    pendingCodeValue: "",
    pendingCodeLang: "py",
    pendingSchemaValue: "{\n  \"type\": \"object\",\n  \"properties\": {}\n}",
  };

  const $ = (id) => document.getElementById(id);

  function escapeHtml(s) {
    return String(s || "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  function toast(msg, isErr = false) {
    const el = $("toast");
    el.textContent = msg;
    el.className = "toast" + (isErr ? " err" : "");
    clearTimeout(toast._t);
    toast._t = setTimeout(() => el.classList.add("hidden"), 3200);
  }

  async function copyText(text, successMsg = "已复制到剪贴板") {
    try {
      await navigator.clipboard.writeText(text);
      toast(successMsg);
    } catch (_) {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      document.body.removeChild(ta);
      toast(successMsg);
    }
  }

  // ====== Monaco Editor 初始化与降级封装 ======
  function enableFallbackEditor(reason) {
    if (state.monacoReady || state.monacoFailed) return;
    state.monacoFailed = true;
    $("monacoContainer").classList.add("hidden");
    $("codeEditorFallback").classList.remove("hidden");
    $("codeEditorFallback").value = state.pendingCodeValue;

    $("schemaMonacoContainer").classList.add("hidden");
    $("schemaJsonInput").classList.remove("hidden");
    $("schemaJsonInput").value = state.pendingSchemaValue;

    const badge = $("monacoStatusBadge");
    badge.className = "pill pill-warn";
    badge.textContent = "降级文本框模式";

    const banner = $("monacoFallbackBanner");
    banner.textContent = `Monaco Editor 未能加载（${reason}），已自动切换为轻量文本编辑器，所有保存与试运行功能不受影响。`;
    banner.classList.remove("hidden");
  }

  function initMonaco() {
    if (typeof window.require !== "function") {
      enableFallbackEditor("缺少 loader.js");
      return;
    }

    const baseOrigin = window.location.origin;
    const workerBootstrap =
      `self.MonacoEnvironment = { baseUrl: '${baseOrigin}/studio/vendor/monaco/' };` +
      `importScripts('${baseOrigin}/studio/vendor/monaco/vs/base/worker/workerMain.js');`;
    let workerBlobUrl = null;
    try {
      workerBlobUrl = URL.createObjectURL(new Blob([workerBootstrap], { type: "text/javascript" }));
    } catch (_) {
      workerBlobUrl = "data:text/javascript;charset=utf-8," + encodeURIComponent(workerBootstrap);
    }

    window.MonacoEnvironment = {
      getWorkerUrl: () => workerBlobUrl,
    };

    const loadTimer = setTimeout(() => {
      if (!state.monacoReady) enableFallbackEditor("加载超时");
    }, 6000);

    try {
      window.require.config({
        paths: { vs: "/studio/vendor/monaco/vs" },
        "vs/nls": { availableLanguages: { "*": "zh-cn" } },
      });

      window.require(
        ["vs/editor/editor.main"],
        () => {
          clearTimeout(loadTimer);
          if (state.monacoFailed || !window.monaco) return;
          try {
            state.codeEditor = window.monaco.editor.create($("monacoContainer"), {
              value: state.pendingCodeValue,
              language: LANG_MONACO[state.pendingCodeLang] || "python",
              theme: "vs-dark",
              automaticLayout: true,
              minimap: { enabled: false },
              fontSize: 13,
              lineHeight: 20,
              fontFamily: '"Cascadia Code", "JetBrains Mono", Consolas, "Courier New", monospace',
              scrollBeyondLastLine: false,
              roundedSelection: true,
              autoClosingBrackets: "always",
              autoIndent: "full",
              tabSize: state.pendingCodeLang === "node" ? 2 : 4,
              insertSpaces: true,
              padding: { top: 8, bottom: 8 },
            });

            state.codeEditor.addCommand(window.monaco.KeyMod.CtrlCmd | window.monaco.KeyCode.KeyS, () => {
              saveCurrentTool();
            });

            state.schemaEditor = window.monaco.editor.create($("schemaMonacoContainer"), {
              value: state.pendingSchemaValue,
              language: "json",
              theme: "vs-dark",
              automaticLayout: true,
              minimap: { enabled: false },
              fontSize: 12.5,
              fontFamily: '"Cascadia Code", "JetBrains Mono", Consolas, "Courier New", monospace',
              scrollBeyondLastLine: false,
              tabSize: 2,
              insertSpaces: true,
              padding: { top: 6, bottom: 6 },
            });

            state.monacoReady = true;
            const badge = $("monacoStatusBadge");
            badge.className = "pill pill-ok";
            badge.textContent = "Monaco Editor · 离线本地";

            // 监听容器手动拖拽 resize
            if (typeof ResizeObserver === "function") {
              const ro = new ResizeObserver(() => {
                if (state.codeEditor) state.codeEditor.layout();
                if (state.schemaEditor) state.schemaEditor.layout();
              });
              ro.observe($("monacoContainer"));
              ro.observe($("schemaMonacoContainer"));
            }
          } catch (err) {
            enableFallbackEditor(err && err.message ? err.message : "初始化异常");
          }
        },
        (err) => {
          clearTimeout(loadTimer);
          enableFallbackEditor(err && err.message ? err.message : "资源加载失败");
        }
      );
    } catch (err) {
      clearTimeout(loadTimer);
      enableFallbackEditor(err && err.message ? err.message : "配置失败");
    }
  }

  function getCodeValue() {
    if (state.monacoReady && state.codeEditor) {
      return state.codeEditor.getValue();
    }
    if (state.monacoFailed) {
      return $("codeEditorFallback").value;
    }
    return state.pendingCodeValue;
  }

  function setCodeValue(code, lang) {
    const text = String(code || "");
    state.pendingCodeValue = text;
    if (lang) state.pendingCodeLang = lang;
    if (state.monacoReady && state.codeEditor) {
      state.codeEditor.setValue(text);
      if (lang) setCodeLanguage(lang);
    } else if (state.monacoFailed) {
      $("codeEditorFallback").value = text;
    }
  }

  function setCodeLanguage(lang) {
    state.pendingCodeLang = lang || "py";
    if (state.monacoReady && state.codeEditor && window.monaco) {
      const model = state.codeEditor.getModel();
      if (model) {
        window.monaco.editor.setModelLanguage(model, LANG_MONACO[lang] || "plaintext");
        model.updateOptions({ tabSize: lang === "node" ? 2 : 4, insertSpaces: true });
      }
    }
  }

  function getSchemaJsonValue() {
    if (state.monacoReady && state.schemaEditor) {
      return state.schemaEditor.getValue();
    }
    if (state.monacoFailed) {
      return $("schemaJsonInput").value;
    }
    return state.pendingSchemaValue;
  }

  function setSchemaJsonValue(text) {
    const val = String(text || "");
    state.pendingSchemaValue = val;
    if (state.monacoReady && state.schemaEditor) {
      state.schemaEditor.setValue(val);
    } else if (state.monacoFailed) {
      $("schemaJsonInput").value = val;
    }
  }

  // ====== 顶部主视图切换 ======
  function switchView(view) {
    state.activeView = view === "tutorial" ? "tutorial" : "studio";
    $("studioView").classList.toggle("hidden", state.activeView !== "studio");
    $("tutorialView").classList.toggle("hidden", state.activeView !== "tutorial");
    document.querySelectorAll("[data-nav]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.nav === state.activeView);
    });
    const targetHash = state.activeView === "tutorial" ? "#tutorial" : "#studio";
    if (window.location.hash !== targetHash) {
      try {
        history.replaceState(null, "", state.activeView === "tutorial" ? "/tutorial" : "/");
      } catch (_) {}
    }
    if (state.activeView === "studio") {
      if (state.codeEditor) setTimeout(() => state.codeEditor.layout(), 20);
      if (state.schemaEditor) setTimeout(() => state.schemaEditor.layout(), 20);
      if (!state.overview) {
        if (state.token) {
          loadOverview(false, false).catch(() => {});
        } else {
          showAuthModal();
        }
      }
    }
  }

  // ====== API 与认证 ======
  async function api(method, path, body = null) {
    const headers = { Accept: "application/json" };
    if (state.token) headers["Authorization"] = "Bearer " + state.token;
    const opts = { method, headers };
    if (body !== null) {
      headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    const resp = await fetch(path, opts);
    const data = await resp.json().catch(() => ({ ok: false, error: "HTTP " + resp.status }));
    if (resp.status === 401) {
      showAuthModal("密钥无效或已更改，请重新输入 config.json 中的 token。");
      throw new Error(data.error || "Unauthorized");
    }
    if (!resp.ok) {
      throw new Error(data.error || "HTTP " + resp.status);
    }
    return data;
  }

  function showAuthModal(errMsg = "") {
    $("authModal").classList.remove("hidden");
    const errEl = $("authError");
    if (errMsg) {
      errEl.textContent = errMsg;
      errEl.classList.remove("hidden");
    } else {
      errEl.classList.add("hidden");
    }
    $("authTokenInput").value = state.token;
    setTimeout(() => $("authTokenInput").focus(), 30);
  }

  function hideAuthModal() {
    $("authModal").classList.add("hidden");
  }

  // ====== 运行时徽章与侧边栏 ======
  function renderRuntimes() {
    const rts = (state.overview && state.overview.runtimes) || {};
    const labels = { py: "Python", go: "Go", node: "Node" };
    $("runtimeBadges").innerHTML = ["py", "go", "node"].map((k) => {
      const info = rts[k] || {};
      const ok = !!info.available;
      const tip = ok ? `${info.version} (${info.executable})` : `未检测到: ${info.error || "未安装"}`;
      return `<span class="rt-badge ${ok ? "ok" : "miss"}" title="${escapeHtml(tip)}">${labels[k]} ${ok ? "✓" : "✗"}</span>`;
    }).join("");
    updateRuntimeWarning();
  }

  function updateRuntimeWarning() {
    const lang = $("toolLang").value;
    const info = state.overview && state.overview.runtimes && state.overview.runtimes[lang];
    const bar = $("runtimeWarnBar");
    if (info && !info.available) {
      bar.textContent = `提示：本机未检测到 ${lang.toUpperCase()} 运行时（${info.error || "未安装"}），可保存代码但暂无法运行。`;
      bar.classList.remove("hidden");
    } else {
      bar.classList.add("hidden");
    }
    $("codeFileHint").textContent = LANG_FILE[lang] || "script";
  }

  function renderSidebar() {
    const kw = ($("searchInput").value || "").trim().toLowerCase();
    const tools = (state.overview && state.overview.tools) || { custom: [], external: [] };
    const filterFn = (t) => !kw || (t.name || "").toLowerCase().includes(kw) || (t.description || "").toLowerCase().includes(kw);

    const parts = [];
    const custom = (tools.custom || []).filter(filterFn);
    parts.push(`<div class="group-title">脚本工具 (${custom.length})</div>`);
    if (!custom.length) {
      parts.push(`<div class="muted-hint" style="padding:4px 6px">暂无匹配的脚本工具，可点上方新建或从教程导入</div>`);
    }
    for (const t of custom) {
      const active = state.mode === "edit" && state.selectedName === t.name ? " active" : "";
      parts.push(`
        <div class="tool-item${active}" data-kind="custom" data-name="${escapeHtml(t.name)}">
          <div class="tool-item-main">
            <div class="tool-item-name">${escapeHtml(t.name)}</div>
            <div class="tool-item-desc">${escapeHtml(t.description || "无描述")}</div>
          </div>
          <div class="tool-item-right">
            <span class="lang-tag lang-${escapeHtml(t.language)}">${escapeHtml(t.language)}</span>
            <label class="switch" title="${t.enabled ? "已启用" : "已停用"}" onclick="event.stopPropagation()">
              <input type="checkbox" data-toggle="${escapeHtml(t.name)}" ${t.enabled ? "checked" : ""}>
              <span class="slider"></span>
            </label>
          </div>
        </div>`);
    }

    const external = (tools.external || []).filter(filterFn);
    parts.push(`<div class="group-title">外部 MCP 工具 (${external.length})</div>`);
    if (!external.length) {
      parts.push(`<div class="muted-hint" style="padding:4px 6px">可在 config.json 的 mcpServers 挂载外部服务</div>`);
    }
    for (const t of external) {
      const active = state.mode === "readonly" && state.selectedName === "ext:" + t.name ? " active" : "";
      parts.push(`
        <div class="tool-item${active}" data-kind="external" data-name="${escapeHtml(t.name)}">
          <div class="tool-item-main">
            <div class="tool-item-name">${escapeHtml(t.name)}</div>
            <div class="tool-item-desc">${escapeHtml(t.description || "")}</div>
          </div>
          <span class="lang-tag lang-ext">${escapeHtml(t.server || "MCP")}</span>
        </div>`);
    }

    $("toolList").innerHTML = parts.join("");

    $("toolList").querySelectorAll(".tool-item").forEach((el) => {
      el.addEventListener("click", () => {
        const kind = el.dataset.kind;
        const name = el.dataset.name;
        if (kind === "custom") openCustomTool(name);
        else openReadonlyTool(name);
      });
    });

    $("toolList").querySelectorAll("input[data-toggle]").forEach((cb) => {
      cb.addEventListener("change", async () => {
        const name = cb.dataset.toggle;
        try {
          await api("POST", `/api/studio/tools/${encodeURIComponent(name)}/toggle`, { enabled: cb.checked });
          toast(`${name} 已${cb.checked ? "启用并发布" : "停用"}`);
          await loadOverview(false, true);
        } catch (err) {
          cb.checked = !cb.checked;
          toast(err.message, true);
        }
      });
    });
  }

  // ====== 参数 Schema 编排 ======
  function schemaToParams(schema) {
    const props = (schema && schema.properties) || {};
    const reqSet = new Set((schema && Array.isArray(schema.required) ? schema.required : []));
    return Object.entries(props).map(([name, def]) => ({
      name,
      type: (def && def.type) || "string",
      description: (def && def.description) || "",
      defaultVal: def && def.default !== undefined ? String(def.default) : "",
      required: reqSet.has(name),
    }));
  }

  function paramsToSchema(rows) {
    const properties = {};
    const required = [];
    for (const r of rows) {
      const key = (r.name || "").trim();
      if (!key) continue;
      const item = { type: r.type || "string" };
      if ((r.description || "").trim()) item.description = r.description.trim();
      const rawDef = (r.defaultVal || "").trim();
      if (rawDef !== "") {
        if (item.type === "integer") {
          const n = parseInt(rawDef, 10);
          if (!Number.isNaN(n)) item.default = n;
        } else if (item.type === "number") {
          const n = parseFloat(rawDef);
          if (!Number.isNaN(n)) item.default = n;
        } else if (item.type === "boolean") {
          item.default = rawDef.toLowerCase() === "true";
        } else {
          item.default = rawDef;
        }
      }
      properties[key] = item;
      if (r.required) required.push(key);
    }
    const schema = { type: "object", properties };
    if (required.length) schema.required = required;
    return schema;
  }

  function renderParamRows() {
    const tbody = $("paramRows");
    $("paramEmptyHint").classList.toggle("hidden", state.params.length > 0);
    tbody.innerHTML = state.params.map((p, idx) => `
      <tr>
        <td><input class="input mono" data-pidx="${idx}" data-pkey="name" value="${escapeHtml(p.name)}" placeholder="arg_name"></td>
        <td>
          <select class="input" data-pidx="${idx}" data-pkey="type">
            ${["string", "integer", "number", "boolean"].map((t) => `<option value="${t}" ${p.type === t ? "selected" : ""}>${t}</option>`).join("")}
          </select>
        </td>
        <td><input class="input" data-pidx="${idx}" data-pkey="description" value="${escapeHtml(p.description)}" placeholder="参数含义"></td>
        <td><input class="input mono" data-pidx="${idx}" data-pkey="defaultVal" value="${escapeHtml(p.defaultVal)}" placeholder="可选"></td>
        <td style="text-align:center"><input type="checkbox" data-pidx="${idx}" data-pkey="required" ${p.required ? "checked" : ""}></td>
        <td><button class="btn btn-ghost btn-xs" data-pdel="${idx}" title="删除">✕</button></td>
      </tr>`).join("");

    tbody.querySelectorAll("[data-pidx]").forEach((el) => {
      const handler = () => {
        const i = Number(el.dataset.pidx);
        const k = el.dataset.pkey;
        state.params[i][k] = el.type === "checkbox" ? el.checked : el.value;
        syncJsonFromVisual();
      };
      el.addEventListener("input", handler);
      el.addEventListener("change", handler);
    });
    tbody.querySelectorAll("[data-pdel]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.params.splice(Number(btn.dataset.pdel), 1);
        renderParamRows();
        syncJsonFromVisual();
      });
    });
  }

  function syncJsonFromVisual() {
    setSchemaJsonValue(JSON.stringify(paramsToSchema(state.params), null, 2));
  }

  function getCurrentSchema() {
    if (state.schemaTab === "json") {
      return JSON.parse(getSchemaJsonValue() || "{}");
    }
    return paramsToSchema(state.params);
  }

  function generateDefaultTestArgs() {
    try {
      const schema = getCurrentSchema();
      const props = (schema && schema.properties) || {};
      const sample = {};
      for (const [k, def] of Object.entries(props)) {
        if (def.default !== undefined) sample[k] = def.default;
        else if (def.type === "integer" || def.type === "number") sample[k] = 1;
        else if (def.type === "boolean") sample[k] = true;
        else sample[k] = "测试";
      }
      $("testArgsInput").value = JSON.stringify(sample, null, 2);
    } catch (e) {
      toast("JSON Schema 语法有误: " + e.message, true);
    }
  }

  // ====== 打开/导入/保存/运行工具 ======
  function openNewTool(lang = "py", preset = null) {
    state.mode = "new";
    state.selectedName = null;
    $("readonlyPanel").classList.add("hidden");
    $("scriptEditorPanel").classList.remove("hidden");

    const chosenLang = (preset && preset.language) || lang || "py";
    $("toolName").value = (preset && preset.name) || "";
    $("toolName").disabled = false;
    $("toolDesc").value = (preset && preset.description) || "";
    $("toolLang").value = chosenLang;
    $("toolTimeout").value = (preset && preset.timeout) || 15;
    $("toolEnabled").checked = true;
    $("btnDeleteTool").classList.add("hidden");

    if (preset && preset.inputSchema) {
      state.params = schemaToParams(preset.inputSchema);
      renderParamRows();
      setSchemaJsonValue(JSON.stringify(preset.inputSchema, null, 2));
    } else {
      state.params = [{ name: "target", type: "string", description: "示例目标参数", defaultVal: "小智", required: false }];
      renderParamRows();
      syncJsonFromVisual();
    }

    const code =
      preset && typeof preset.code === "string"
        ? preset.code
        : ((state.overview && state.overview.templates && state.overview.templates[chosenLang]) || "");
    setCodeValue(code, chosenLang);
    generateDefaultTestArgs();
    $("runMetaPills").innerHTML = "";
    $("runOutput").textContent = "点击「试运行」在当前电脑执行脚本并查看返回给小智的结果...";
    updateRuntimeWarning();
    renderSidebar();
  }

  function openCustomTool(name) {
    const tools = (state.overview && state.overview.tools && state.overview.tools.custom) || [];
    const t = tools.find((x) => x.name === name);
    if (!t) return;
    state.mode = "edit";
    state.selectedName = name;
    $("readonlyPanel").classList.add("hidden");
    $("scriptEditorPanel").classList.remove("hidden");
    $("toolName").value = t.name;
    $("toolName").disabled = true;
    $("toolDesc").value = t.description || "";
    const lang = t.language || "py";
    $("toolLang").value = lang;
    $("toolTimeout").value = t.timeout || 15;
    $("toolEnabled").checked = !!t.enabled;
    $("btnDeleteTool").classList.remove("hidden");

    state.params = schemaToParams(t.inputSchema);
    renderParamRows();
    setSchemaJsonValue(JSON.stringify(t.inputSchema || { type: "object", properties: {} }, null, 2));
    setCodeValue(t.code || "", lang);
    generateDefaultTestArgs();
    $("runMetaPills").innerHTML = "";
    $("runOutput").textContent = "点击「试运行」在当前电脑执行脚本并查看返回给小智的结果...";
    updateRuntimeWarning();
    renderSidebar();
  }

  function openReadonlyTool(name) {
    const list = (state.overview && state.overview.tools && state.overview.tools.external) || [];
    const t = list.find((x) => x.name === name);
    if (!t) return;
    state.mode = "readonly";
    state.selectedName = "ext:" + name;
    $("scriptEditorPanel").classList.add("hidden");
    $("readonlyPanel").classList.remove("hidden");
    $("roName").textContent = t.name;
    $("roBadge").className = "lang-tag lang-ext";
    $("roBadge").textContent = "外部 MCP · " + (t.server || "");
    $("roDesc").textContent = t.description || "无描述";
    $("roSchema").textContent = JSON.stringify(t.inputSchema || {}, null, 2);
    renderSidebar();
  }

  async function saveCurrentTool() {
    if (state.activeView !== "studio" || $("scriptEditorPanel").classList.contains("hidden")) {
      return;
    }
    const name = $("toolName").value.trim();
    if (!NAME_RE.test(name)) {
      toast("工具名必须以英文字母开头，仅含字母/数字/下划线/短横线", true);
      $("toolName").focus();
      return;
    }
    let schema;
    try {
      schema = getCurrentSchema();
    } catch (e) {
      toast("JSON Schema 语法错误: " + e.message, true);
      return;
    }
    const payload = {
      name,
      description: $("toolDesc").value.trim(),
      language: $("toolLang").value,
      timeout: Number($("toolTimeout").value) || 15,
      enabled: $("toolEnabled").checked,
      inputSchema: schema,
      code: getCodeValue(),
    };

    try {
      $("btnSaveTool").disabled = true;
      if (state.mode === "new") {
        await api("POST", "/api/studio/tools", payload);
        toast(`已创建并热发布工具「${name}」到标准 MCP！`);
      } else {
        await api("PUT", `/api/studio/tools/${encodeURIComponent(name)}`, payload);
        toast(`已保存并热更新工具「${name}」！`);
      }
      await loadOverview(false, true);
      openCustomTool(name);
    } catch (err) {
      toast(err.message, true);
    } finally {
      $("btnSaveTool").disabled = false;
    }
  }

  async function runCurrentScript() {
    let argsObj = {};
    try {
      const raw = ($("testArgsInput").value || "").trim();
      argsObj = raw ? JSON.parse(raw) : {};
      if (typeof argsObj !== "object" || Array.isArray(argsObj) || argsObj === null) {
        throw new Error("必须为 JSON 对象");
      }
    } catch (e) {
      toast("测试参数 JSON 格式错误: " + e.message, true);
      return;
    }

    const name = ($("toolName").value || "").trim() || "preview_script";
    const payload = {
      name: NAME_RE.test(name) ? name : "preview_script",
      language: $("toolLang").value,
      code: getCodeValue(),
      timeout: Number($("toolTimeout").value) || 15,
      arguments: argsObj,
    };

    try {
      $("btnRunScript").disabled = true;
      $("runOutput").textContent = "正在执行脚本...";
      const res = await api("POST", "/api/studio/tools/run", payload);
      const pills = [];
      pills.push(`<span class="pill ${res.ok ? "pill-ok" : "pill-err"}">${res.timed_out ? "超时中止" : (res.ok ? "执行成功" : "执行失败")}</span>`);
      pills.push(`<span class="pill">exit=${res.exit_code}</span>`);
      pills.push(`<span class="pill">${res.duration_ms} ms</span>`);
      if (payload.language === "go") {
        pills.push(`<span class="pill pill-info">${res.compiled_cached ? "Go 缓存命中" : "Go 已编译缓存"}</span>`);
      }
      $("runMetaPills").innerHTML = pills.join("");

      const blocks = [];
      if (res.mcp_result && res.mcp_result.content && res.mcp_result.content[0]) {
        blocks.push("=== 返回给小智的 MCP 文本 ===\n" + res.mcp_result.content[0].text);
      }
      if (res.stdout) blocks.push("=== stdout ===\n" + res.stdout.trimEnd());
      if (res.stderr) blocks.push("=== stderr ===\n" + res.stderr.trimEnd());
      $("runOutput").textContent = blocks.join("\n\n") || "(无输出)";
    } catch (err) {
      $("runMetaPills").innerHTML = `<span class="pill pill-err">请求失败</span>`;
      $("runOutput").textContent = err.message;
    } finally {
      $("btnRunScript").disabled = false;
    }
  }

  // ====== 教程页示例渲染与一键导入 ======
  function renderTutorialExamples() {
    const container = $("tutorialExamples");
    if (!container) return;

    container.innerHTML = TUTORIAL_EXAMPLES.map((ex) => {
      const activeLang = state.tutorialLangs[ex.id] || "py";
      const code = ex.codes[activeLang] || "";
      const paramNames = Object.keys((ex.inputSchema && ex.inputSchema.properties) || {});
      const paramSummary = paramNames.length ? paramNames.map((k) => `<code>${escapeHtml(k)}</code>`).join(" · ") : "无参";
      return `
        <article class="example-card" data-ex-id="${escapeHtml(ex.id)}">
          <div class="example-head">
            <div>
              <div class="example-title-row">
                <span class="pill ${escapeHtml(ex.levelClass)}">${escapeHtml(ex.level)}</span>
                <h3 class="example-title">${escapeHtml(ex.title)}</h3>
                <span class="muted-tag">${escapeHtml(ex.name)}</span>
              </div>
              <p class="example-desc">${escapeHtml(ex.description)}</p>
            </div>
            <div class="example-actions">
              <button class="btn btn-secondary btn-sm" data-ex-copy="${escapeHtml(ex.id)}">复制代码</button>
              <button class="btn btn-primary btn-sm" data-ex-import="${escapeHtml(ex.id)}">一键导入到工作台新建</button>
            </div>
          </div>
          <div class="example-meta">
            <div class="tabs">
              ${[
                { k: "py", label: "Python" },
                { k: "go", label: "Go" },
                { k: "node", label: "Node.js" },
              ]
                .map(
                  (item) =>
                    `<button class="tab ${activeLang === item.k ? "active" : ""}" data-ex-lang="${escapeHtml(ex.id)}:${item.k}">${item.label}</button>`
                )
                .join("")}
            </div>
            <div class="muted-hint">文件名：<code>${escapeHtml(LANG_FILE[activeLang])}</code> · 输入参数：${paramSummary}</div>
          </div>
          <div class="example-code-wrap">
            <pre class="example-code">${escapeHtml(code)}</pre>
          </div>
        </article>`;
    }).join("");

    container.querySelectorAll("[data-ex-lang]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const [exId, lang] = btn.dataset.exLang.split(":");
        state.tutorialLangs[exId] = lang;
        renderTutorialExamples();
      });
    });

    container.querySelectorAll("[data-ex-copy]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const ex = TUTORIAL_EXAMPLES.find((x) => x.id === btn.dataset.exCopy);
        if (!ex) return;
        const lang = state.tutorialLangs[ex.id] || "py";
        copyText(ex.codes[lang] || "", `已复制 ${ex.name} (${lang.toUpperCase()}) 代码`);
      });
    });

    container.querySelectorAll("[data-ex-import]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const ex = TUTORIAL_EXAMPLES.find((x) => x.id === btn.dataset.exImport);
        if (!ex) return;
        const lang = state.tutorialLangs[ex.id] || "py";
        importExampleToStudio(ex, lang);
      });
    });
  }

  function importExampleToStudio(ex, lang) {
    const existingNames = new Set(
      ((state.overview && state.overview.tools && state.overview.tools.custom) || []).map((t) => t.name)
    );
    let suggestedName = ex.name;
    if (existingNames.has(suggestedName)) {
      let n = 2;
      while (existingNames.has(`${ex.name}_${n}`)) n++;
      suggestedName = `${ex.name}_${n}`;
    }

    const preset = {
      name: suggestedName,
      description: ex.description,
      language: lang,
      timeout: ex.timeout || 15,
      inputSchema: ex.inputSchema,
      code: ex.codes[lang] || "",
    };

    if (!state.overview) {
      state.pendingImport = preset;
      switchView("studio");
      toast("请先输入认证密钥，验证后将自动预填所选示例");
      return;
    }

    switchView("studio");
    openNewTool(lang, preset);
    toast(`已导入「${suggestedName}」(${lang.toUpperCase()})，直接点「▶ 试运行」即可体验！`);
  }

  // ====== 抽屉与总览加载 ======
  function renderDrawer() {
    const info = (state.overview && state.overview.hub_info) || {};
    $("hubMcpUrl").value = info.mcp_url || "";
    const lanIps = Array.isArray(info.lan_ips) ? info.lan_ips : [];
    const lanBox = $("hubLanIps");
    if (lanBox) {
      if (lanIps.length) {
        lanBox.innerHTML = lanIps
          .map(
            (item) => `
          <div class="server-row" style="display:flex;align-items:center;justify-content:space-between;gap:8px">
            <div style="min-width:0">
              <div class="mono" style="font-size:12px">${escapeHtml(item.mcp_url)}</div>
              <div class="muted-hint">${escapeHtml(item.interface)}${item.has_gateway ? " · 默认网关网卡" : ""}</div>
            </div>
            <button class="btn btn-ghost btn-xs" data-copy-lan="${escapeHtml(item.mcp_url)}">复制</button>
          </div>`
          )
          .join("");
        lanBox.querySelectorAll("[data-copy-lan]").forEach((btn) => {
          btn.addEventListener("click", () => copyText(btn.dataset.copyLan, "已复制该局域网 MCP 地址"));
        });
      } else {
        lanBox.innerHTML = `<div class="muted-hint">未检测到物理局域网 IPv4，请检查电脑网络连接。</div>`;
      }
    }
    $("hubFlags").textContent = `模式：${info.dry_run ? "安全演练 (--dry-run)" : "正常运行"} · 局域网访问限制：${info.lan_only ? "开启" : "关闭"}`;
    const servers = (state.overview && state.overview.servers) || [];
    $("serverList").innerHTML = servers.map((s) => `
      <div class="server-row">
        <div class="server-row-top">
          <strong class="mono">${escapeHtml(s.name)}</strong>
          <span class="pill ${s.status === "ok" ? "pill-ok" : "pill-err"}">${escapeHtml(s.transport)} · ${escapeHtml(s.status)}</span>
        </div>
        <div class="server-tools">工具 (${(s.tools || []).length}): ${escapeHtml((s.tools || []).join(", ") || "(无)")}</div>
        ${s.last_error ? `<div class="error-text">${escapeHtml(s.last_error)}</div>` : ""}
      </div>`).join("");
  }

  async function loadOverview(refreshRt = false, keepSelection = false) {
    const data = await api("GET", "/api/studio/overview" + (refreshRt ? "?refresh=1" : ""));
    state.overview = data;
    hideAuthModal();
    renderRuntimes();
    renderDrawer();
    renderSidebar();
    if (state.pendingImport) {
      const preset = state.pendingImport;
      state.pendingImport = null;
      openNewTool(preset.language, preset);
      toast(`已导入示例「${preset.name}」，可直接试运行或保存发布`);
      return;
    }
    if (!keepSelection) {
      const custom = (data.tools && data.tools.custom) || [];
      if (custom.length > 0) openCustomTool(custom[0].name);
      else openNewTool("py");
    }
  }

  // ====== 事件绑定 ======
  document.querySelectorAll("[data-nav]").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.nav));
  });

  $("btnTutGoStudio").addEventListener("click", () => switchView("studio"));
  $("btnTutNewBlank").addEventListener("click", () => {
    switchView("studio");
    if (state.overview) openNewTool("py");
  });
  document.querySelectorAll("[data-tut-all-lang]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const lang = btn.dataset.tutAllLang;
      for (const ex of TUTORIAL_EXAMPLES) state.tutorialLangs[ex.id] = lang;
      renderTutorialExamples();
    });
  });

  $("btnAuthSubmit").addEventListener("click", async () => {
    const tok = $("authTokenInput").value.trim();
    if (!tok) {
      showAuthModal("请输入认证密钥");
      return;
    }
    state.token = tok;
    sessionStorage.setItem(TOKEN_KEY, tok);
    try {
      await loadOverview(false, false);
      toast("认证成功，欢迎使用 MCP 脚本工作台");
    } catch (_) {}
  });
  $("authTokenInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter") $("btnAuthSubmit").click();
  });
  $("btnAuthGoTutorial").addEventListener("click", () => {
    hideAuthModal();
    switchView("tutorial");
  });
  $("btnLogout").addEventListener("click", () => showAuthModal());

  $("btnNewTool").addEventListener("click", () => openNewTool($("toolLang").value || "py"));
  $("searchInput").addEventListener("input", renderSidebar);
  $("toolLang").addEventListener("change", () => {
    const lang = $("toolLang").value;
    updateRuntimeWarning();
    setCodeLanguage(lang);
    if (state.mode === "new" && state.overview && state.overview.templates) {
      setCodeValue(state.overview.templates[lang] || "", lang);
    }
  });
  $("btnApplyTemplate").addEventListener("click", () => {
    const lang = $("toolLang").value;
    if (state.overview && state.overview.templates && state.overview.templates[lang]) {
      setCodeValue(state.overview.templates[lang], lang);
      toast(`已填入 ${lang.toUpperCase()} 入门模板`);
    }
  });
  $("btnSaveTool").addEventListener("click", saveCurrentTool);
  $("btnDeleteTool").addEventListener("click", async () => {
    const name = state.selectedName;
    if (!name || state.mode !== "edit") return;
    if (!confirm(`确定要永久删除脚本工具「${name}」吗？（删除后不会自动恢复）`)) return;
    try {
      await api("DELETE", `/api/studio/tools/${encodeURIComponent(name)}`);
      toast(`已删除工具「${name}」`);
      await loadOverview(false, false);
    } catch (err) {
      toast(err.message, true);
    }
  });

  $("btnAddParam").addEventListener("click", () => {
    state.params.push({ name: "", type: "string", description: "", defaultVal: "", required: false });
    renderParamRows();
    syncJsonFromVisual();
  });

  document.querySelectorAll("[data-schema-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.schemaTab;
      if (target === state.schemaTab) return;
      if (target === "visual") {
        try {
          const parsed = JSON.parse(getSchemaJsonValue() || "{}");
          state.params = schemaToParams(parsed);
          renderParamRows();
        } catch (e) {
          toast("JSON Schema 有语法错误，请修正后再切换: " + e.message, true);
          return;
        }
      } else {
        syncJsonFromVisual();
      }
      state.schemaTab = target;
      document.querySelectorAll("[data-schema-tab]").forEach((b) => b.classList.toggle("active", b.dataset.schemaTab === target));
      $("schemaVisualPane").classList.toggle("hidden", target !== "visual");
      $("schemaJsonPane").classList.toggle("hidden", target !== "json");
      $("btnAddParam").classList.toggle("hidden", target !== "visual");
      if (target === "json" && state.schemaEditor) {
        setTimeout(() => state.schemaEditor.layout(), 20);
      }
    });
  });

  // 降级文本框 Tab 缩进支持
  $("codeEditorFallback").addEventListener("keydown", (e) => {
    if (e.key === "Tab") {
      e.preventDefault();
      const el = e.target;
      const start = el.selectionStart;
      const end = el.selectionEnd;
      const indent = $("toolLang").value === "node" ? "  " : "    ";
      el.value = el.value.substring(0, start) + indent + el.value.substring(end);
      el.selectionStart = el.selectionEnd = start + indent.length;
    }
  });

  window.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
      if (state.activeView === "studio" && !$("scriptEditorPanel").classList.contains("hidden")) {
        e.preventDefault();
        saveCurrentTool();
      }
    }
  });

  $("btnGenTestArgs").addEventListener("click", generateDefaultTestArgs);
  $("btnRunScript").addEventListener("click", runCurrentScript);

  $("btnRefreshRt").addEventListener("click", async () => {
    try {
      await loadOverview(true, true);
      toast("已重新检测本机运行时环境");
    } catch (err) {
      toast(err.message, true);
    }
  });

  const openDrawer = () => {
    if (!state.overview && !state.token) {
      showAuthModal("请先输入认证密钥以查看连接信息与外部 MCP 服务。");
      return;
    }
    $("drawerBackdrop").classList.remove("hidden");
    $("hubDrawer").classList.remove("hidden");
  };
  const closeDrawer = () => {
    $("drawerBackdrop").classList.add("hidden");
    $("hubDrawer").classList.add("hidden");
  };
  $("btnDrawer").addEventListener("click", openDrawer);
  $("btnCloseDrawer").addEventListener("click", closeDrawer);
  $("drawerBackdrop").addEventListener("click", closeDrawer);
  $("btnCopyUrl").addEventListener("click", () => copyText($("hubMcpUrl").value, "已复制 MCP 接入地址"));
  $("btnReloadServers").addEventListener("click", async () => {
    try {
      await api("POST", "/api/mcp/reload", {});
      await loadOverview(false, true);
      toast("已热重载外部 mcpServers");
    } catch (err) {
      toast(err.message, true);
    }
  });

  // ====== 启动初始化 ======
  renderTutorialExamples();
  initMonaco();
  switchView(state.activeView);
  if (state.activeView === "tutorial" && state.token) {
    loadOverview(false, false).catch(() => {});
  }
})();
