#!/usr/bin/env python3
"""COLO PLAY MCP Python 内置轻量 Runner。

特性：
  - 极简 Runner 模式：脚本定义 `def run(args)` 或 `def run(args, ctx)`（同步/异步均支持），
    自动解析 stdin JSON，注入 ctx，自动格式化返回值（dict/list 转中文 JSON）并捕获异常。
  - 100% 向后兼容：若脚本未定义顶层 `run`，按传统顶层脚本模式（`__name__ == "__main__"`）
    原样透传 stdin 执行。
"""

from __future__ import annotations

import ast
import asyncio
import inspect
import io
import json
import os
import sys
from pathlib import Path
from typing import Any

# 确保同目录 mcp_helper 可直接导入
_RUNNER_DIR = str(Path(__file__).resolve().parent)
if _RUNNER_DIR not in sys.path:
    sys.path.insert(0, _RUNNER_DIR)

import mcp_helper  # noqa: E402


def _has_top_level_run(source: str) -> bool:
    """使用 AST 判断用户脚本是否在顶层定义了 `run` 函数或赋值。"""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return False
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "run":
            return True
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "run":
                    return True
    return False


def _invoke_run(fn: Any, args_dict: dict[str, Any], ctx: mcp_helper.Context) -> Any:
    sig = inspect.signature(fn)
    params = [
        p
        for p in sig.parameters.values()
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in sig.parameters.values())

    if has_varargs or len(params) >= 2:
        result = fn(args_dict, ctx)
    elif len(params) == 1:
        result = fn(args_dict)
    else:
        result = fn()

    if inspect.isawaitable(result):
        result = asyncio.run(result)
    return result


def main() -> int:
    if len(sys.argv) < 2:
        print("py_runner error: missing script path", file=sys.stderr)
        return 1

    script_path = Path(sys.argv[1]).resolve()
    if not script_path.is_file():
        print(f"py_runner error: script not found: {script_path}", file=sys.stderr)
        return 1

    # 读取 stdin 一次，并恢复为 StringIO 供传统脚本无感读取
    raw_stdin = sys.stdin.read()
    payload: dict[str, Any] = {}
    if raw_stdin.strip():
        try:
            parsed = json.loads(raw_stdin)
            if isinstance(parsed, dict):
                payload = parsed
        except json.JSONDecodeError:
            payload = {}

    tool_name = str(payload.get("tool") or os.environ.get("MCP_TOOL_NAME") or "")
    args_dict = payload.get("arguments") if isinstance(payload.get("arguments"), dict) else {}
    if not args_dict and os.environ.get("MCP_ARGS_JSON"):
        try:
            env_parsed = json.loads(os.environ["MCP_ARGS_JSON"])
            if isinstance(env_parsed, dict):
                args_dict = env_parsed
        except json.JSONDecodeError:
            pass

    ctx = mcp_helper._build_context(tool_name)
    mcp_helper._set_runtime_payload(tool_name, args_dict, ctx)
    sys.stdin = io.StringIO(raw_stdin)

    source = script_path.read_text(encoding="utf-8", errors="replace")
    is_runner_mode = _has_top_level_run(source)

    # 调整 sys.argv 与 sys.path 以贴近直接执行脚本的环境
    script_dir = str(script_path.parent)
    if script_dir not in sys.path:
        sys.path.insert(0, script_dir)
    sys.argv = [str(script_path)]

    try:
        compiled = compile(source, str(script_path), "exec")
    except SyntaxError as exc:
        print(f"Python 语法错误 (第 {exc.lineno} 行): {exc.msg}", file=sys.stderr)
        return 1

    ns: dict[str, Any] = {
        "__file__": str(script_path),
        "__name__": "__mcp_runner__" if is_runner_mode else "__main__",
        "__package__": None,
        "mcp": mcp_helper,
    }

    try:
        exec(compiled, ns)
    except SystemExit as exc:
        if exc.code is None:
            return 0
        if isinstance(exc.code, int):
            return exc.code
        print(str(exc.code), file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    if not is_runner_mode:
        return 0

    run_fn = ns.get("run")
    if not callable(run_fn):
        print("脚本定义了 run 但不可调用。", file=sys.stderr)
        return 1

    try:
        result = _invoke_run(run_fn, args_dict, ctx)
    except SystemExit as exc:
        if exc.code is None:
            return 0
        if isinstance(exc.code, int):
            return exc.code
        print(str(exc.code), file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    formatted = mcp_helper.format_result(result)
    if formatted is not None:
        print(formatted)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
