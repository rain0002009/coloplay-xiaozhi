"""默认用户脚本：取消正在倒计时的 Windows 关机计划（极简 Runner 写法，可自由修改或删除）。"""

import json
import platform
import subprocess
import time
from pathlib import Path

import mcp_helper as mcp


def _clear_state(ctx) -> bool:
    base = Path(ctx.cache_dir) if ctx.cache_dir else (Path.cwd().parent / ".cache")
    sf = base / "shutdown_state.json"
    was_active = False
    if sf.is_file():
        try:
            st = json.loads(sf.read_text(encoding="utf-8"))
            was_active = float(st.get("deadline", 0)) > time.time()
        except Exception:
            pass
        try:
            sf.unlink()
        except OSError:
            pass
    return was_active


def run(args, ctx):
    if ctx.dry_run:
        was_active = _clear_state(ctx)
        if was_active:
            return "[演练模式] 已取消模拟的关机倒计时。"
        return "[演练模式] 当前没有进行中的关机倒计时（已执行取消指令）。"

    if platform.system() != "Windows":
        mcp.fail("当前操作系统不是 Windows。")

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run(
        ["shutdown", "/a"],
        capture_output=True,
        text=True,
        timeout=10,
        shell=False,
        creationflags=creationflags,
    )
    _clear_state(ctx)
    if proc.returncode == 1116:
        return "当前没有正在进行的关机计划。"
    if proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip() or f"exit={proc.returncode}"
        mcp.fail(f"取消关机失败: {detail}")
    return "已成功取消 Windows 电脑关机计划。"
