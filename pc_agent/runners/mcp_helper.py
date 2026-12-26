"""COLO PLAY MCP Python 轻量辅助模块（自动加入 PYTHONPATH，零第三方依赖）。

用法 1（极简 Runner 模式，推荐）：
    def run(args, ctx):
        return f"你好，{args.get('name', '世界')}"

用法 2（辅助函数模式）：
    import mcp_helper as mcp
    name = mcp.arg("name", "世界")
    mcp.ok(f"你好，{name}")
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Context:
    tool: str
    dry_run: bool
    default_delay: int
    cache_dir: str


_CACHED_TOOL: str | None = None
_CACHED_ARGS: dict[str, Any] | None = None
_CACHED_CTX: Context | None = None


def _build_context(tool_override: str | None = None) -> Context:
    tool = tool_override if tool_override is not None else os.environ.get("MCP_TOOL_NAME", "")
    dry_run = os.environ.get("MCP_DRY_RUN", "0") == "1"
    try:
        delay = int(os.environ.get("MCP_DEFAULT_DELAY", "5") or "5")
    except ValueError:
        delay = 5
    cdir = os.environ.get("MCP_CACHE_DIR", "")
    return Context(tool=tool, dry_run=dry_run, default_delay=delay, cache_dir=cdir)


def _set_runtime_payload(tool: str, arguments: dict[str, Any], ctx: Context) -> None:
    """由 py_runner 内部调用，注入已解析的 stdin payload 与上下文。"""
    global _CACHED_TOOL, _CACHED_ARGS, _CACHED_CTX
    _CACHED_TOOL = tool
    _CACHED_ARGS = dict(arguments)
    _CACHED_CTX = ctx


def _ensure_loaded() -> None:
    global _CACHED_TOOL, _CACHED_ARGS, _CACHED_CTX
    if _CACHED_ARGS is not None and _CACHED_CTX is not None:
        return

    env_args = os.environ.get("MCP_ARGS_JSON")
    parsed_args: dict[str, Any] = {}
    tool_name = os.environ.get("MCP_TOOL_NAME", "")

    if env_args is not None:
        try:
            obj = json.loads(env_args)
            if isinstance(obj, dict):
                parsed_args = obj
        except json.JSONDecodeError:
            parsed_args = {}
    else:
        try:
            raw = sys.stdin.read().strip()
            if raw:
                payload = json.loads(raw)
                if isinstance(payload, dict):
                    if isinstance(payload.get("tool"), str):
                        tool_name = payload["tool"]
                    if isinstance(payload.get("arguments"), dict):
                        parsed_args = payload["arguments"]
        except Exception:
            parsed_args = {}

    _CACHED_TOOL = tool_name
    _CACHED_ARGS = parsed_args
    _CACHED_CTX = _build_context(tool_name)


def args() -> dict[str, Any]:
    """返回本次调用的参数字典（副本）。"""
    _ensure_loaded()
    return dict(_CACHED_ARGS or {})


def arg(key: str, default: Any = None) -> Any:
    """按参数名取值，缺失或为 None 时返回默认值。"""
    _ensure_loaded()
    val = (_CACHED_ARGS or {}).get(key, default)
    return default if val is None else val


def context() -> Context:
    """返回当前调用上下文 Context(tool, dry_run, default_delay, cache_dir)。"""
    _ensure_loaded()
    assert _CACHED_CTX is not None
    return _CACHED_CTX


def is_dry_run() -> bool:
    return context().dry_run


def default_delay() -> int:
    return context().default_delay


def cache_dir() -> str:
    return context().cache_dir


def format_result(data: Any) -> str | None:
    """将 Python 返回值格式化为标准 MCP stdout 文本。"""
    if data is None:
        return None
    if isinstance(data, str):
        return data
    if isinstance(data, (dict, list)):
        return json.dumps(data, ensure_ascii=False)
    return str(data)


def ok(data: Any) -> None:
    """输出成功结果并正常退出 (exit 0)。"""
    text = format_result(data)
    if text is not None:
        print(text)
    raise SystemExit(0)


def fail(msg: str, code: int = 1) -> None:
    """输出错误信息到 stderr 并以非 0 退出码退出。"""
    print(str(msg), file=sys.stderr)
    raise SystemExit(code if code != 0 else 1)
