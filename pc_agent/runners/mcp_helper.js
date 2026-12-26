"use strict";
/**
 * COLO PLAY MCP Node.js 轻量辅助模块（自动加入 NODE_PATH 并注入 globalThis.mcp）。
 *
 * 用法 1（极简 Runner 模式，推荐）：
 *   module.exports = async (args, ctx) => `你好，${args.name || "世界"}`;
 *
 * 用法 2（辅助对象模式）：
 *   const mcp = require("mcp_helper"); // 或直接使用全局 mcp
 *   mcp.ok(`你好，${mcp.arg("name", "世界")}`);
 */

let cachedArgs = null;

function parseEnvArgs() {
  if (cachedArgs !== null) return cachedArgs;
  const raw = process.env.MCP_ARGS_JSON;
  if (raw) {
    try {
      const obj = JSON.parse(raw);
      if (obj && typeof obj === "object" && !Array.isArray(obj)) {
        cachedArgs = obj;
        return cachedArgs;
      }
    } catch (_) {}
  }
  cachedArgs = {};
  return cachedArgs;
}

function setRuntimeArgs(argsObj) {
  if (argsObj && typeof argsObj === "object" && !Array.isArray(argsObj)) {
    cachedArgs = { ...argsObj };
  } else {
    cachedArgs = {};
  }
}

function getContext() {
  const delayNum = Number(process.env.MCP_DEFAULT_DELAY || "5");
  return {
    tool: process.env.MCP_TOOL_NAME || "",
    dryRun: process.env.MCP_DRY_RUN === "1",
    defaultDelay: Number.isFinite(delayNum) ? delayNum : 5,
    cacheDir: process.env.MCP_CACHE_DIR || "",
  };
}

function formatResult(data) {
  if (data === undefined || data === null) return null;
  if (typeof data === "string") return data;
  if (typeof data === "object") return JSON.stringify(data);
  return String(data);
}

const helper = {
  get tool() {
    return getContext().tool;
  },
  get dryRun() {
    return getContext().dryRun;
  },
  get defaultDelay() {
    return getContext().defaultDelay;
  },
  get cacheDir() {
    return getContext().cacheDir;
  },
  context() {
    return getContext();
  },
  args() {
    return { ...parseEnvArgs() };
  },
  arg(key, def = undefined) {
    const a = parseEnvArgs();
    return a[key] !== undefined && a[key] !== null ? a[key] : def;
  },
  ok(data) {
    const text = formatResult(data);
    if (text !== null) {
      process.stdout.write(text.endsWith("\n") ? text : text + "\n");
    }
    process.exit(0);
  },
  fail(msg, code = 1) {
    process.stderr.write(String(msg || "error") + "\n");
    process.exit(code && code !== 0 ? code : 1);
  },
  _setRuntimeArgs: setRuntimeArgs,
  _formatResult: formatResult,
};

module.exports = helper;
