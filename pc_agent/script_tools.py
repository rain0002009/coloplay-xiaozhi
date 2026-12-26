#!/usr/bin/env python3
"""自定义脚本 MCP 工具引擎（支持 Python / Go / Node.js，零第三方依赖）。

核心特性：
  - 持久化目录：pc_agent/custom_tools/<tool_name>/{tool.json, script.py|main.go|script.js}
  - 运行时自动探测：python（优先当前 Python 解释器）/ go / node 及版本号
  - Go 编译缓存：按源码 SHA-256 缓存 `go build -o <cache_exe>`，首次编译后毫秒级调用
  - 统一脚本 I/O 协议：
      * stdin 传入 UTF-8 JSON: {"tool": "<name>", "arguments": {...}}
      * 环境变量同时注入 MCP_TOOL_NAME 与 MCP_ARGS_JSON
      * stdout 作为 MCP text 结果返回；非零退出码返回 isError=True 与 stderr/stdout 诊断
  - 严格安全防护：工具名正则校验、路径穿越拦截、超时强杀进程树防僵尸进程
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

LOG = logging.getLogger("coloplay_script_tools")

RUNNERS_DIR = (Path(__file__).resolve().parent / "runners").resolve()
PY_RUNNER_SCRIPT = RUNNERS_DIR / "py_runner.py"
NODE_RUNNER_SCRIPT = RUNNERS_DIR / "node_runner.js"
GO_HELPER_TEMPLATE = RUNNERS_DIR / "go_helper.go"
GO_RUNNER_VERSION = "v1"

TOOL_NAME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_-]{0,63}$")
DEFAULT_TIMEOUT = 15
MIN_TIMEOUT = 1
MAX_TIMEOUT = 120
MAX_CODE_BYTES = 256 * 1024
MAX_OUTPUT_CHARS = 32000

LANGUAGE_ALIASES = {
    "py": "py",
    "python": "py",
    "python3": "py",
    "go": "go",
    "golang": "go",
    "node": "node",
    "js": "node",
    "nodejs": "node",
    "javascript": "node",
}

LANGUAGE_FILENAMES = {
    "py": "script.py",
    "go": "main.go",
    "node": "script.js",
}

STARTER_TEMPLATES: dict[str, str] = {
    "py": """def run(args, ctx):
    target = args.get("target", "世界")
    return f"你好，{target}！这是来自 Python MCP 脚本的回复。"
""",
    "node": """module.exports = async (args, ctx) => {
  const target = args.target || "世界";
  return `你好，${target}！这是来自 Node.js MCP 脚本的回复。`;
};
""",
    "go": """package main

import "fmt"

func Run(args Args, ctx Context) (any, error) {
\ttarget := args.String("target", "世界")
\treturn fmt.Sprintf("你好，%s！这是来自 Go MCP 脚本的回复。", target), nil
}
""",
}

_GO_STRING_OR_COMMENT_RE = re.compile(
    r'`[^`]*`|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|//[^\n]*|/\*[\s\S]*?\*/'
)


def _strip_go_comments(code: str) -> str:
    """移除 Go 源码中的注释（保留字符串字面量），便于准确探测 main()/Run() 签名。"""
    def _repl(match: re.Match[str]) -> str:
        text = match.group(0)
        if text.startswith("//") or text.startswith("/*"):
            return " "
        return text

    return _GO_STRING_OR_COMMENT_RE.sub(_repl, code)


def _prepare_go_build_files(code: str) -> dict[str, str]:
    """根据 Go 用户源码自动选择 Runner 注入模式或 100% 兼容传统 main() 模式。"""
    stripped = _strip_go_comments(code)
    files: dict[str, str] = {"main.go": code}
    has_main = bool(re.search(r"\bfunc\s+main\s*\(", stripped))

    helper_src = GO_HELPER_TEMPLATE.read_text(encoding="utf-8") if GO_HELPER_TEMPLATE.is_file() else ""

    if has_main:
        # 传统 main() 模式：仅当用户主动引用 Args/Context/MCP 且未自行声明时才注入辅助文件，避免任何命名冲突
        uses_helper = bool(re.search(r"\b(Args|Context|MCP)\b", stripped))
        declares_own = bool(re.search(r"\btype\s+(Args|Context)\b|\bvar\s+MCP\b", stripped))
        if helper_src and uses_helper and not declares_own:
            files["mcp_helper_gen.go"] = helper_src
        return files

    # 极简 Runner 模式：自动注入 go_helper.go 与适配用户 Run 签名的 main()
    if helper_src:
        files["mcp_helper_gen.go"] = helper_src

    run_call = "Run(args)"
    m_run = re.search(r"\bfunc\s+Run\s*\(([^)]*)\)", stripped)
    if m_run:
        params_str = m_run.group(1).strip()
        if not params_str:
            run_call = "Run()"
        elif "," in params_str:
            run_call = "Run(args, ctx)"
        else:
            run_call = "Run(args)"

    files["mcp_main_gen.go"] = (
        "package main\n\n"
        "func main() {\n"
        "\targs, ctx := mcpReadInput()\n"
        "\t_, _ = args, ctx\n"
        f"\tres, err := {run_call}\n"
        "\tmcpWriteOutput(res, err)\n"
        "}\n"
    )
    return files


def normalize_language(lang: Any) -> Optional[str]:
    if not isinstance(lang, str):
        return None
    return LANGUAGE_ALIASES.get(lang.strip().lower())


def validate_tool_name(name: Any) -> tuple[bool, Optional[str]]:
    if not isinstance(name, str) or not name:
        return False, "工具名不能为空"
    if "/" in name or "\\" in name or ".." in name:
        return False, "工具名包含非法路径字符"
    if not TOOL_NAME_RE.match(name):
        return False, "工具名必须以英文字母开头，仅含字母/数字/下划线/短横线，最长 64 位"
    return True, None


def validate_timeout(value: Any, default: int = DEFAULT_TIMEOUT) -> tuple[Optional[int], Optional[str]]:
    if value is None or value == "":
        return default, None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None, "超时时间必须为整数（秒）"
    sec = int(value)
    if sec < MIN_TIMEOUT or sec > MAX_TIMEOUT:
        return None, f"超时时间必须在 {MIN_TIMEOUT} 到 {MAX_TIMEOUT} 秒之间"
    return sec, None


def validate_input_schema(schema: Any) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    if schema is None:
        return {"type": "object", "properties": {}}, None
    if not isinstance(schema, dict):
        return None, "inputSchema 必须是 JSON 对象"
    out = dict(schema)
    out.setdefault("type", "object")
    if out["type"] != "object":
        return None, "inputSchema.type 必须为 'object'"
    props = out.get("properties")
    if props is None:
        out["properties"] = {}
    elif not isinstance(props, dict):
        return None, "inputSchema.properties 必须是对象"
    req = out.get("required")
    if req is not None:
        if not isinstance(req, list) or not all(isinstance(x, str) for x in req):
            return None, "inputSchema.required 必须是字符串数组"
    return out, None


def _probe_executable(candidates: list[str], version_args: list[str]) -> dict[str, Any]:
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    seen: set[str] = set()
    last_err = "未安装或不在 PATH 中"
    for cand in candidates:
        if not cand:
            continue
        resolved = cand if Path(cand).is_file() else (shutil.which(cand) or "")
        if not resolved:
            continue
        norm = os.path.normcase(os.path.abspath(resolved))
        if norm in seen:
            continue
        seen.add(norm)
        try:
            proc = subprocess.run(
                [resolved, *version_args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
                shell=False,
                creationflags=creationflags,
            )
            if proc.returncode == 0:
                ver = (proc.stdout.strip() or proc.stderr.strip()).splitlines()[0] if (proc.stdout.strip() or proc.stderr.strip()) else "unknown"
                return {"available": True, "executable": resolved, "version": ver}
            last_err = (proc.stderr.strip() or proc.stdout.strip() or f"exit {proc.returncode}")[:120]
        except Exception as exc:
            last_err = str(exc)[:120]
    return {"available": False, "executable": None, "version": None, "error": last_err}


def detect_runtimes(overrides: Optional[dict[str, Optional[str]]] = None) -> dict[str, dict[str, Any]]:
    """探测本机可用的 Python / Go / Node.js 运行时路径与版本。"""
    ov = overrides or {}

    # Python 优先使用当前进程解释器（若为 pythonw.exe 则优先找同目录 python.exe）
    py_cands: list[str] = []
    if "py" in ov:
        if ov["py"]:
            py_cands.append(ov["py"])
    else:
        cur_py = Path(sys.executable)
        if cur_py.name.lower() == "pythonw.exe":
            sibling = cur_py.with_name("python.exe")
            if sibling.is_file():
                py_cands.append(str(sibling))
        py_cands.extend([sys.executable, "python", "python3"])

    go_cands = [ov["go"]] if "go" in ov and ov["go"] else ([] if "go" in ov else ["go"])
    node_cands = [ov["node"]] if "node" in ov and ov["node"] else ([] if "node" in ov else ["node"])

    return {
        "py": _probe_executable(py_cands, ["--version"]),
        "go": _probe_executable(go_cands, ["version"]),
        "node": _probe_executable(node_cands, ["--version"]),
    }


def _kill_process_tree(proc: subprocess.Popen[str]) -> None:
    """强制终止子进程及其子孙进程树，防止超时产生僵尸进程。"""
    if proc.poll() is not None:
        return
    if platform.system() == "Windows":
        try:
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=5,
                shell=False,
                creationflags=creationflags,
            )
        except Exception:
            pass
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.wait(timeout=3)
    except Exception:
        pass


class ScriptToolManager:
    """管理持久化自定义脚本工具的 CRUD、Go 编译缓存与安全执行。"""

    def __init__(
        self,
        tools_dir: Optional[Path] = None,
        *,
        runtime_overrides: Optional[dict[str, Optional[str]]] = None,
        dry_run: bool = False,
        default_delay: int = 5,
    ) -> None:
        self.tools_dir = (tools_dir or (Path(__file__).resolve().parent / "custom_tools")).resolve()
        self.cache_dir = self.tools_dir / ".cache" / "go_bins"
        self.state_cache_dir = self.tools_dir / ".cache"
        self.dry_run = bool(dry_run)
        self.default_delay = int(default_delay)
        self.tools_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._runtime_overrides = runtime_overrides
        self._runtimes = detect_runtimes(runtime_overrides)

    def refresh_runtimes(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            self._runtimes = detect_runtimes(self._runtime_overrides)
            return {k: dict(v) for k, v in self._runtimes.items()}

    def get_runtimes(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {k: dict(v) for k, v in self._runtimes.items()}

    def _safe_tool_dir(self, name: str) -> Path:
        ok, err = validate_tool_name(name)
        if not ok:
            raise ValueError(err or "非法工具名")
        candidate = (self.tools_dir / name).resolve()
        if candidate.parent != self.tools_dir:
            raise ValueError("检测到非法路径穿越")
        return candidate

    def _read_tool_from_dir(self, tool_dir: Path) -> Optional[dict[str, Any]]:
        meta_path = tool_dir / "tool.json"
        if not meta_path.is_file():
            return None
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception as exc:
            LOG.warning("跳过损坏的脚本工具配置 %s: %s", meta_path, exc)
            return None
        if not isinstance(meta, dict):
            return None
        name = str(meta.get("name") or tool_dir.name)
        ok, _ = validate_tool_name(name)
        if not ok or name != tool_dir.name:
            return None
        lang = normalize_language(meta.get("language"))
        if not lang:
            return None
        src_path = tool_dir / LANGUAGE_FILENAMES[lang]
        code = src_path.read_text(encoding="utf-8", errors="replace") if src_path.is_file() else ""
        schema, serr = validate_input_schema(meta.get("inputSchema"))
        if serr or schema is None:
            schema = {"type": "object", "properties": {}}
        timeout, terr = validate_timeout(meta.get("timeout"), DEFAULT_TIMEOUT)
        if terr or timeout is None:
            timeout = DEFAULT_TIMEOUT
        return {
            "name": name,
            "description": str(meta.get("description") or ""),
            "language": lang,
            "enabled": bool(meta.get("enabled", True)),
            "timeout": timeout,
            "inputSchema": schema,
            "code": code,
            "source_file": LANGUAGE_FILENAMES[lang],
            "updated_at": meta.get("updated_at"),
        }

    def list_tools(self, *, include_code: bool = True, enabled_only: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            items: list[dict[str, Any]] = []
            if not self.tools_dir.exists():
                return items
            for child in sorted(self.tools_dir.iterdir(), key=lambda p: p.name.lower()):
                if not child.is_dir() or child.name.startswith("."):
                    continue
                tool = self._read_tool_from_dir(child)
                if not tool:
                    continue
                if enabled_only and not tool["enabled"]:
                    continue
                if not include_code:
                    tool = {k: v for k, v in tool.items() if k != "code"}
                items.append(tool)
            return items

    def get_tool(self, name: str) -> Optional[dict[str, Any]]:
        with self._lock:
            tool_dir = self._safe_tool_dir(name)
            if not tool_dir.is_dir():
                return None
            return self._read_tool_from_dir(tool_dir)

    def get_mcp_tool_schemas(self) -> list[dict[str, Any]]:
        schemas: list[dict[str, Any]] = []
        for t in self.list_tools(include_code=False, enabled_only=True):
            schemas.append(
                {
                    "name": t["name"],
                    "description": t["description"] or f"自定义 {t['language']} 脚本工具",
                    "inputSchema": t["inputSchema"],
                }
            )
        return schemas

    def save_tool(
        self,
        *,
        name: str,
        description: str,
        language: str,
        code: str,
        input_schema: Any = None,
        timeout: Any = DEFAULT_TIMEOUT,
        enabled: bool = True,
        create_only: bool = False,
        reserved_names: Optional[set[str]] = None,
    ) -> tuple[int, dict[str, Any]]:
        ok_name, name_err = validate_tool_name(name)
        if not ok_name:
            return 400, {"ok": False, "error": name_err}

        norm_lang = normalize_language(language)
        if not norm_lang:
            return 400, {"ok": False, "error": "不支持的语言，仅支持 py / go / node"}

        if not isinstance(code, str) or not code.strip():
            return 400, {"ok": False, "error": "脚本源码不能为空"}
        if len(code.encode("utf-8")) > MAX_CODE_BYTES:
            return 400, {"ok": False, "error": f"脚本源码超过上限 ({MAX_CODE_BYTES} 字节)"}

        sec, t_err = validate_timeout(timeout, DEFAULT_TIMEOUT)
        if t_err or sec is None:
            return 400, {"ok": False, "error": t_err}

        schema, s_err = validate_input_schema(input_schema)
        if s_err or schema is None:
            return 400, {"ok": False, "error": s_err}

        if reserved_names and name in reserved_names:
            return 409, {"ok": False, "error": f"工具名 '{name}' 与现有内置或外部 MCP 工具冲突，请更换名称"}

        with self._lock:
            tool_dir = self._safe_tool_dir(name)
            exists = (tool_dir / "tool.json").is_file()
            if create_only and exists:
                return 409, {"ok": False, "error": f"自定义工具 '{name}' 已存在"}

            tool_dir.mkdir(parents=True, exist_ok=True)
            # 清理切换语言后遗留的旧源码文件
            target_filename = LANGUAGE_FILENAMES[norm_lang]
            for lang_key, fname in LANGUAGE_FILENAMES.items():
                if lang_key != norm_lang:
                    old_src = tool_dir / fname
                    if old_src.is_file():
                        old_src.unlink()

            (tool_dir / target_filename).write_text(code, encoding="utf-8")
            meta = {
                "name": name,
                "description": str(description or "").strip(),
                "language": norm_lang,
                "enabled": bool(enabled),
                "timeout": sec,
                "inputSchema": schema,
                "updated_at": int(time.time()),
            }
            (tool_dir / "tool.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            saved = self._read_tool_from_dir(tool_dir)
            assert saved is not None
            return (201 if not exists else 200), {"ok": True, "tool": saved}

    def toggle_tool(self, name: str, enabled: bool) -> tuple[int, dict[str, Any]]:
        with self._lock:
            try:
                tool_dir = self._safe_tool_dir(name)
            except ValueError as exc:
                return 400, {"ok": False, "error": str(exc)}
            tool = self._read_tool_from_dir(tool_dir)
            if not tool:
                return 404, {"ok": False, "error": f"工具不存在: {name}"}
            meta = {
                "name": tool["name"],
                "description": tool["description"],
                "language": tool["language"],
                "enabled": bool(enabled),
                "timeout": tool["timeout"],
                "inputSchema": tool["inputSchema"],
                "updated_at": int(time.time()),
            }
            (tool_dir / "tool.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            updated = self._read_tool_from_dir(tool_dir)
            return 200, {"ok": True, "tool": updated}

    def delete_tool(self, name: str) -> tuple[int, dict[str, Any]]:
        with self._lock:
            try:
                tool_dir = self._safe_tool_dir(name)
            except ValueError as exc:
                return 400, {"ok": False, "error": str(exc)}
            if not tool_dir.is_dir():
                return 404, {"ok": False, "error": f"工具不存在: {name}"}
            shutil.rmtree(tool_dir)
            self._purge_go_cache_for_tool(name)
            return 200, {"ok": True, "deleted": name}

    def _purge_go_cache_for_tool(self, name: str, *, keep_path: Optional[Path] = None) -> None:
        if not self.cache_dir.is_dir():
            return
        prefix = f"{name}_"
        for f in self.cache_dir.iterdir():
            if f.is_file() and f.name.startswith(prefix):
                if keep_path is not None and f.resolve() == keep_path.resolve():
                    continue
                try:
                    f.unlink()
                except OSError:
                    pass

    def _compile_go_cached(self, tool_name: str, code: str, go_exe: str, timeout: int) -> tuple[Optional[Path], bool, Optional[str]]:
        """按源码 + Runner 版本 SHA-256 编译并缓存 Go 可执行文件；命中缓存时直接复用。"""
        build_files = _prepare_go_build_files(code)
        hasher = hashlib.sha256()
        hasher.update(GO_RUNNER_VERSION.encode("utf-8"))
        for fname in sorted(build_files.keys()):
            hasher.update(b"\x00" + fname.encode("utf-8") + b"\x00")
            hasher.update(build_files[fname].encode("utf-8"))
        digest = hasher.hexdigest()[:16]
        ext = ".exe" if platform.system() == "Windows" else ""
        safe_prefix = re.sub(r"[^a-zA-Z0-9_-]", "_", tool_name)
        bin_path = self.cache_dir / f"{safe_prefix}_{digest}{ext}"
        if bin_path.is_file():
            return bin_path, True, None

        self.cache_dir.mkdir(parents=True, exist_ok=True)
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        with tempfile.TemporaryDirectory(prefix="coloplay_gobuild_") as build_dir:
            bdir = Path(build_dir)
            (bdir / "go.mod").write_text("module coloplay_tool\n\ngo 1.21\n", encoding="utf-8")
            for fname, content in build_files.items():
                (bdir / fname).write_text(content, encoding="utf-8")
            tmp_out = self.cache_dir / f".tmp_{safe_prefix}_{digest}_{os.getpid()}{ext}"
            try:
                proc = subprocess.run(
                    [go_exe, "build", "-o", str(tmp_out), "."],
                    cwd=str(bdir),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=max(30, timeout),
                    shell=False,
                    creationflags=creationflags,
                )
            except subprocess.TimeoutExpired:
                if tmp_out.exists():
                    try:
                        tmp_out.unlink()
                    except OSError:
                        pass
                return None, False, "Go 编译超时"
            if proc.returncode != 0:
                if tmp_out.exists():
                    try:
                        tmp_out.unlink()
                    except OSError:
                        pass
                err = (proc.stderr.strip() or proc.stdout.strip() or f"go build exit {proc.returncode}")[:4000]
                return None, False, f"Go 编译失败:\n{err}"

            os.replace(tmp_out, bin_path)
            self._purge_go_cache_for_tool(safe_prefix, keep_path=bin_path)
            return bin_path, False, None

    def run_source(
        self,
        *,
        name: str,
        language: str,
        code: str,
        arguments: Optional[dict[str, Any]] = None,
        timeout: int = DEFAULT_TIMEOUT,
        cwd: Optional[Path] = None,
    ) -> dict[str, Any]:
        """执行一段指定语言的脚本代码并返回结构化执行结果（含耗时、退出码与缓存命中）。"""
        t0 = time.monotonic()
        norm_lang = normalize_language(language)
        if not norm_lang:
            return {
                "ok": False,
                "stdout": "",
                "stderr": f"不支持的脚本语言: {language}",
                "exit_code": -1,
                "duration_ms": 0,
                "timed_out": False,
                "compiled_cached": False,
            }

        rt = self.get_runtimes().get(norm_lang, {})
        if not rt.get("available") or not rt.get("executable"):
            friendly = {"py": "Python", "go": "Go", "node": "Node.js"}[norm_lang]
            return {
                "ok": False,
                "stdout": "",
                "stderr": f"本机未检测到可用的 {friendly} 运行时，请安装后重启或刷新环境检测。",
                "exit_code": -1,
                "duration_ms": int((time.monotonic() - t0) * 1000),
                "timed_out": False,
                "compiled_cached": False,
            }

        args_dict = arguments if isinstance(arguments, dict) else {}
        args_json = json.dumps(args_dict, ensure_ascii=False)
        stdin_json = json.dumps({"tool": name, "arguments": args_dict}, ensure_ascii=False) + "\n"

        env = os.environ.copy()
        env["MCP_TOOL_NAME"] = str(name)
        env["MCP_ARGS_JSON"] = args_json
        env["MCP_DRY_RUN"] = "1" if self.dry_run else "0"
        env["MCP_DEFAULT_DELAY"] = str(self.default_delay)
        env["MCP_CACHE_DIR"] = str(self.state_cache_dir)
        if norm_lang == "py":
            env["PYTHONIOENCODING"] = "utf-8"
            env["PYTHONUTF8"] = "1"
            old_pypath = env.get("PYTHONPATH", "")
            env["PYTHONPATH"] = f"{RUNNERS_DIR}{os.pathsep}{old_pypath}" if old_pypath else str(RUNNERS_DIR)
        elif norm_lang == "node":
            old_nodepath = env.get("NODE_PATH", "")
            env["NODE_PATH"] = f"{RUNNERS_DIR}{os.pathsep}{old_nodepath}" if old_nodepath else str(RUNNERS_DIR)

        compiled_cached = False
        tmp_dir_obj: Optional[tempfile.TemporaryDirectory[str]] = None
        try:
            if norm_lang == "go":
                bin_path, compiled_cached, compile_err = self._compile_go_cached(
                    name, code, str(rt["executable"]), timeout
                )
                if compile_err or bin_path is None:
                    return {
                        "ok": False,
                        "stdout": "",
                        "stderr": compile_err or "Go 编译失败",
                        "exit_code": -1,
                        "duration_ms": int((time.monotonic() - t0) * 1000),
                        "timed_out": False,
                        "compiled_cached": False,
                    }
                cmd = [str(bin_path)]
                run_cwd = str(cwd) if cwd and cwd.is_dir() else str(self.tools_dir)
            else:
                tmp_dir_obj = tempfile.TemporaryDirectory(prefix="coloplay_script_")
                script_file = Path(tmp_dir_obj.name) / LANGUAGE_FILENAMES[norm_lang]
                script_file.write_text(code, encoding="utf-8")
                if norm_lang == "py" and PY_RUNNER_SCRIPT.is_file():
                    cmd = [str(rt["executable"]), str(PY_RUNNER_SCRIPT), str(script_file)]
                elif norm_lang == "node" and NODE_RUNNER_SCRIPT.is_file():
                    cmd = [str(rt["executable"]), str(NODE_RUNNER_SCRIPT), str(script_file)]
                else:
                    cmd = [str(rt["executable"]), str(script_file)]
                run_cwd = str(cwd) if cwd and cwd.is_dir() else tmp_dir_obj.name

            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                cwd=run_cwd,
                shell=False,
                creationflags=creationflags,
            )
            timed_out = False
            try:
                stdout_raw, stderr_raw = proc.communicate(input=stdin_json, timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                _kill_process_tree(proc)
                try:
                    stdout_raw, stderr_raw = proc.communicate(timeout=2)
                except Exception:
                    stdout_raw, stderr_raw = "", ""

            duration_ms = int((time.monotonic() - t0) * 1000)
            stdout_str = (stdout_raw or "")[:MAX_OUTPUT_CHARS]
            stderr_str = (stderr_raw or "")[:MAX_OUTPUT_CHARS]
            rc = -1 if timed_out else int(proc.returncode or 0)
            if timed_out:
                stderr_str = (f"脚本执行超时（>{timeout}s），已强制中止进程树。\n" + stderr_str).strip()

            return {
                "ok": (not timed_out) and (rc == 0),
                "stdout": stdout_str,
                "stderr": stderr_str,
                "exit_code": rc,
                "duration_ms": duration_ms,
                "timed_out": timed_out,
                "compiled_cached": compiled_cached,
            }
        except Exception as exc:
            return {
                "ok": False,
                "stdout": "",
                "stderr": f"启动脚本失败: {exc}",
                "exit_code": -1,
                "duration_ms": int((time.monotonic() - t0) * 1000),
                "timed_out": False,
                "compiled_cached": compiled_cached,
            }
        finally:
            if tmp_dir_obj is not None:
                try:
                    tmp_dir_obj.cleanup()
                except OSError:
                    pass

    def call_tool_mcp(self, name: str, arguments: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        """按标准 MCP tools/call 格式执行已保存的自定义脚本工具。"""
        tool = self.get_tool(name)
        if not tool:
            return {"content": [{"type": "text", "text": f"自定义脚本工具不存在: {name}"}], "isError": True}
        if not tool["enabled"]:
            return {"content": [{"type": "text", "text": f"自定义脚本工具已停用: {name}"}], "isError": True}

        tool_dir = self._safe_tool_dir(name)
        res = self.run_source(
            name=tool["name"],
            language=tool["language"],
            code=tool["code"],
            arguments=arguments,
            timeout=tool["timeout"],
            cwd=tool_dir,
        )
        if res["ok"]:
            out_text = res["stdout"].strip() or "(脚本执行完成，无输出)"
            return {"content": [{"type": "text", "text": out_text}], "isError": False}

        diag_parts = [f"脚本执行失败 (exit={res['exit_code']})"]
        if res["stderr"].strip():
            diag_parts.append(res["stderr"].strip())
        if res["stdout"].strip():
            diag_parts.append("stdout: " + res["stdout"].strip())
        return {"content": [{"type": "text", "text": "\n".join(diag_parts)}], "isError": True}
