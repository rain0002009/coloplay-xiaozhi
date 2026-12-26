(() => {
  const TOKEN_KEY = "coloplay_studio_token";
  const LANG_FILE = { py: "script.py", node: "script.js", go: "main.go" };
  const NAME_RE = /^[a-zA-Z][a-zA-Z0-9_-]{0,63}$/;

  const state = {
    token: sessionStorage.getItem(TOKEN_KEY) || "",
    overview: null,
    mode: "new", // "new" | "edit" | "readonly"
    selectedName: null,
    schemaTab: "visual",
    params: [],
  };

  const $ = (id) => document.getElementById(id);

  function toast(msg, isErr = false) {
    const el = $("toast");
    el.textContent = msg;
    el.className = "toast" + (isErr ? " err" : "");
    clearTimeout(toast._t);
    toast._t = setTimeout(() => el.classList.add("hidden"), 3200);
  }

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

  function escapeHtml(s) {
    return String(s || "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  function renderSidebar() {
    const kw = ($("searchInput").value || "").trim().toLowerCase();
    const tools = (state.overview && state.overview.tools) || { custom: [], builtin: [], external: [] };
    const filterFn = (t) => !kw || (t.name || "").toLowerCase().includes(kw) || (t.description || "").toLowerCase().includes(kw);

    const parts = [];
    const custom = tools.custom.filter(filterFn);
    parts.push(`<div class="group-title">自定义脚本工具 (${custom.length})</div>`);
    if (!custom.length) {
      parts.push(`<div class="muted-hint" style="padding:4px 6px">暂无匹配的脚本工具</div>`);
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

    const builtin = tools.builtin.filter(filterFn);
    parts.push(`<div class="group-title">内置工具 (${builtin.length})</div>`);
    for (const t of builtin) {
      const active = state.mode === "readonly" && state.selectedName === "builtin:" + t.name ? " active" : "";
      parts.push(`
        <div class="tool-item${active}" data-kind="builtin" data-name="${escapeHtml(t.name)}">
          <div class="tool-item-main">
            <div class="tool-item-name">${escapeHtml(t.name)}</div>
            <div class="tool-item-desc">${escapeHtml(t.description || "")}</div>
          </div>
          <span class="lang-tag lang-builtin">内置</span>
        </div>`);
    }

    const external = tools.external.filter(filterFn);
    parts.push(`<div class="group-title">外部 MCP 工具 (${external.length})</div>`);
    if (!external.length) {
      parts.push(`<div class="muted-hint" style="padding:4px 6px">可在 config.json 的 mcpServers 挂载</div>`);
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
        else openReadonlyTool(kind, name);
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
    $("schemaJsonInput").value = JSON.stringify(paramsToSchema(state.params), null, 2);
  }

  function getCurrentSchema() {
    if (state.schemaTab === "json") {
      const parsed = JSON.parse($("schemaJsonInput").value || "{}");
      return parsed;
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

  function openNewTool(lang = "py") {
    state.mode = "new";
    state.selectedName = null;
    $("readonlyPanel").classList.add("hidden");
    $("scriptEditorPanel").classList.remove("hidden");
    $("toolName").value = "";
    $("toolName").disabled = false;
    $("toolDesc").value = "";
    $("toolLang").value = lang;
    $("toolTimeout").value = 15;
    $("toolEnabled").checked = true;
    $("btnDeleteTool").classList.add("hidden");

    state.params = [{ name: "target", type: "string", description: "示例目标参数", defaultVal: "小智", required: false }];
    renderParamRows();
    syncJsonFromVisual();
    const tpl = (state.overview && state.overview.templates && state.overview.templates[lang]) || "";
    $("codeEditor").value = tpl;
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
    $("toolLang").value = t.language || "py";
    $("toolTimeout").value = t.timeout || 15;
    $("toolEnabled").checked = !!t.enabled;
    $("btnDeleteTool").classList.remove("hidden");

    state.params = schemaToParams(t.inputSchema);
    renderParamRows();
    $("schemaJsonInput").value = JSON.stringify(t.inputSchema || { type: "object", properties: {} }, null, 2);
    $("codeEditor").value = t.code || "";
    generateDefaultTestArgs();
    $("runMetaPills").innerHTML = "";
    $("runOutput").textContent = "点击「试运行」在当前电脑执行脚本并查看返回给小智的结果...";
    updateRuntimeWarning();
    renderSidebar();
  }

  function openReadonlyTool(kind, name) {
    const list = (state.overview && state.overview.tools && state.overview.tools[kind]) || [];
    const t = list.find((x) => x.name === name);
    if (!t) return;
    state.mode = "readonly";
    state.selectedName = (kind === "builtin" ? "builtin:" : "ext:") + name;
    $("scriptEditorPanel").classList.add("hidden");
    $("readonlyPanel").classList.remove("hidden");
    $("roName").textContent = t.name;
    $("roBadge").className = "lang-tag " + (kind === "builtin" ? "lang-builtin" : "lang-ext");
    $("roBadge").textContent = kind === "builtin" ? "内置工具" : ("外部 MCP · " + (t.server || ""));
    $("roDesc").textContent = t.description || "无描述";
    $("roSchema").textContent = JSON.stringify(t.inputSchema || {}, null, 2);
    renderSidebar();
  }

  async function saveCurrentTool() {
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
      code: $("codeEditor").value,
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
      code: $("codeEditor").value,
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

  function renderDrawer() {
    const info = (state.overview && state.overview.hub_info) || {};
    $("hubMcpUrl").value = info.mcp_url || "";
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
    if (!keepSelection) {
      const custom = (data.tools && data.tools.custom) || [];
      if (custom.length > 0) openCustomTool(custom[0].name);
      else openNewTool("py");
    }
  }

  // 事件绑定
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
  $("btnLogout").addEventListener("click", () => showAuthModal());

  $("btnNewTool").addEventListener("click", () => openNewTool($("toolLang").value || "py"));
  $("searchInput").addEventListener("input", renderSidebar);
  $("toolLang").addEventListener("change", () => {
    updateRuntimeWarning();
    if (state.mode === "new" && state.overview && state.overview.templates) {
      $("codeEditor").value = state.overview.templates[$("toolLang").value] || "";
    }
  });
  $("btnApplyTemplate").addEventListener("click", () => {
    const lang = $("toolLang").value;
    if (state.overview && state.overview.templates && state.overview.templates[lang]) {
      $("codeEditor").value = state.overview.templates[lang];
      toast(`已填入 ${lang.toUpperCase()} 入门模板`);
    }
  });
  $("btnSaveTool").addEventListener("click", saveCurrentTool);
  $("btnDeleteTool").addEventListener("click", async () => {
    const name = state.selectedName;
    if (!name || state.mode !== "edit") return;
    if (!confirm(`确定要永久删除自定义脚本工具「${name}」吗？`)) return;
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
          const parsed = JSON.parse($("schemaJsonInput").value || "{}");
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
    });
  });

  // 代码编辑器 Tab 缩进 + Ctrl+S 快捷保存
  $("codeEditor").addEventListener("keydown", (e) => {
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
      if (!$("scriptEditorPanel").classList.contains("hidden")) {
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

  const openDrawer = () => { $("drawerBackdrop").classList.remove("hidden"); $("hubDrawer").classList.remove("hidden"); };
  const closeDrawer = () => { $("drawerBackdrop").classList.add("hidden"); $("hubDrawer").classList.add("hidden"); };
  $("btnDrawer").addEventListener("click", openDrawer);
  $("btnCloseDrawer").addEventListener("click", closeDrawer);
  $("drawerBackdrop").addEventListener("click", closeDrawer);
  $("btnCopyUrl").addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText($("hubMcpUrl").value);
      toast("已复制 MCP 接入地址");
    } catch (_) {
      $("hubMcpUrl").select();
      document.execCommand("copy");
      toast("已复制 MCP 接入地址");
    }
  });
  $("btnReloadServers").addEventListener("click", async () => {
    try {
      await api("POST", "/api/mcp/reload", {});
      await loadOverview(false, true);
      toast("已热重载外部 mcpServers");
    } catch (err) {
      toast(err.message, true);
    }
  });

  // 启动加载
  if (state.token) {
    loadOverview(false, false).catch(() => {});
  } else {
    showAuthModal();
  }
})();
