"""默认用户脚本：关闭 Windows 电脑（极简 Runner 写法，可在工作台自由修改、停用或删除）。"""

import json
import platform
import subprocess
import time
from pathlib import Path

import mcp_helper as mcp


def _state_file(ctx) -> Path:
    base = Path(ctx.cache_dir) if ctx.cache_dir else (Path.cwd().parent / ".cache")
    base.mkdir(parents=True, exist_ok=True)
    return base / "shutdown_state.json"


def _save_deadline(ctx, delay: int, cmd: list[str], dry_run: bool) -> None:
    payload = {
        "deadline": time.time() + max(delay, 1),
        "delay_seconds": delay,
        "command": cmd,
        "dry_run": dry_run,
    }
    _state_file(ctx).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def run(args, ctx):
    delay_val = args.get("delay_seconds", ctx.default_delay)
    if isinstance(delay_val, bool) or not isinstance(delay_val, (int, float)) or (
        isinstance(delay_val, float) and not delay_val.is_integer()
    ):
        mcp.fail("参数错误：delay_seconds 必须是 0 到 300 之间的整数。")
    delay = int(delay_val)
    if delay < 0 or delay > 300:
        mcp.fail("参数错误：delay_seconds 必须在 0 到 300 秒之间。")

    cmd = ["shutdown", "/s", "/t", str(delay)]
    if bool(args.get("force", False)):
        cmd.append("/f")
    cmd.extend(["/c", "ColoPlay Xiaozhi: voice shutdown"])

    if ctx.dry_run:
        _save_deadline(ctx, delay, cmd, True)
        return f"[演练模式] 已模拟安排电脑在 {delay} 秒后关机，不会真正断电。（命令: {' '.join(cmd)}）"

    if platform.system() != "Windows":
        mcp.fail("当前操作系统不是 Windows，无法执行 shutdown.exe。")

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10, shell=False, creationflags=creationflags)
    if proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip() or f"exit={proc.returncode}"
        mcp.fail(f"关机命令执行失败: {detail}")

    _save_deadline(ctx, delay, cmd, False)
    return f"已安排 Windows 电脑在 {delay} 秒后关机，如需反悔请说取消关机。"
