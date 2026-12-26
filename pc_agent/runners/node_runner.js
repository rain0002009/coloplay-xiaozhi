"use strict";
/**
 * COLO PLAY MCP Node.js 内置轻量 Runner。
 *
 * 特性：
 *  - 极简 Runner 模式：支持
 *      * module.exports = (args, ctx) => ...
 *      * module.exports = async (args, ctx) => ...
 *      * exports.run = async (args, ctx) => ...
 *      * export default async function run(args, ctx) { ... }  (ESM)
 *      * export async function run(args, ctx) { ... }          (ESM)
 *  - 100% 向后兼容：若脚本未导出函数（传统顶层直接读 fs.readFileSync(0) / process.stdin），
 *    Runner 不读取 fd 0，直接加载运行以完整保留原有行为。
 */

const fs = require("fs");
const path = require("path");
const { pathToFileURL } = require("url");
const mcpHelper = require("./mcp_helper");

function stripComments(src) {
  return src
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/^\s*\/\/.*$/gm, "");
}

function detectMode(src) {
  const clean = stripComments(src);
  const isEsm =
    /(?:^|\n)\s*export\s+(?:default\b|async\s+function\b|function\b|const\b|let\b|var\b)/.test(clean) ||
    /(?:^|\n)\s*import\s+(?:[\w*{}\s,]+\s+from\s+)?["']/.test(clean);
  if (isEsm) return "esm";

  const isCjsExport =
    /\bmodule\.exports\s*=/.test(clean) ||
    /\bexports\.run\s*=/.test(clean) ||
    /\bexports\.default\s*=/.test(clean);
  if (isCjsExport) return "cjs_runner";

  return "legacy";
}

function readArgsForRunner() {
  if (process.env.MCP_ARGS_JSON) {
    try {
      const obj = JSON.parse(process.env.MCP_ARGS_JSON);
      if (obj && typeof obj === "object" && !Array.isArray(obj)) {
        return obj;
      }
    } catch (_) {}
  }
  try {
    const raw = fs.readFileSync(0, "utf8").trim();
    if (raw) {
      const payload = JSON.parse(raw);
      if (payload && typeof payload.arguments === "object" && payload.arguments !== null) {
        return payload.arguments;
      }
    }
  } catch (_) {}
  return {};
}

function extractHandler(mod) {
  if (typeof mod === "function") return mod;
  if (mod && typeof mod.default === "function") return mod.default;
  if (mod && typeof mod.run === "function") return mod.run;
  if (mod && mod.default && typeof mod.default.run === "function") return mod.default.run;
  return null;
}

async function main() {
  const scriptArg = process.argv[2];
  if (!scriptArg) {
    process.stderr.write("node_runner error: missing script path\n");
    process.exit(1);
  }
  const scriptPath = path.resolve(scriptArg);
  if (!fs.existsSync(scriptPath)) {
    process.stderr.write(`node_runner error: script not found: ${scriptPath}\n`);
    process.exit(1);
  }

  // 全局注入 mcp，方便脚本零 import 直接使用
  globalThis.mcp = mcpHelper;

  const source = fs.readFileSync(scriptPath, "utf8");
  const mode = detectMode(source);

  // 传统顶层脚本模式：绝不提前消耗 stdin (fd 0)，直接 require 执行
  if (mode === "legacy") {
    try {
      require(scriptPath);
    } catch (err) {
      process.stderr.write((err && err.stack ? err.message : String(err)) + "\n");
      process.exit(1);
    }
    return;
  }

  // Runner 模式：解析参数与上下文
  const args = readArgsForRunner();
  mcpHelper._setRuntimeArgs(args);
  const ctx = mcpHelper.context();

  let mod;
  let tempMjsPath = null;
  try {
    if (mode === "esm") {
      // 将脚本另存为同目录 .mjs 临时文件，让 Node.js 以原生 ESM 方式加载
      tempMjsPath = path.join(path.dirname(scriptPath), `.runner_esm_${process.pid}.mjs`);
      fs.writeFileSync(tempMjsPath, source, "utf8");
      mod = await import(pathToFileURL(tempMjsPath).href);
    } else {
      mod = require(scriptPath);
    }
  } catch (err) {
    process.stderr.write(`脚本加载失败: ${err && err.message ? err.message : String(err)}\n`);
    process.exit(1);
  } finally {
    if (tempMjsPath && fs.existsSync(tempMjsPath)) {
      try {
        fs.unlinkSync(tempMjsPath);
      } catch (_) {}
    }
  }

  const handler = extractHandler(mod);
  if (!handler) {
    // 导出的是普通对象/非函数，兼容可能已在顶层打印结果的脚本
    return;
  }

  try {
    const result = await handler(args, ctx);
    const text = mcpHelper._formatResult(result);
    if (text !== null) {
      process.stdout.write(text.endsWith("\n") ? text : text + "\n");
    }
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    process.stderr.write(msg + "\n");
    process.exit(1);
  }
}

main().catch((err) => {
  process.stderr.write((err instanceof Error ? err.message : String(err)) + "\n");
  process.exit(1);
});
