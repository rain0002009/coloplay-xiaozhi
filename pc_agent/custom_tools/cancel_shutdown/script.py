#!/usr/bin/env python3
"""默认用户脚本：取消正在倒计时的 Windows 关机计划（可在脚本工作台自由修改、停用或删除）。"""

import json
import os
import platform
import subprocess
import sys
import time
from pathlib import Path


def state_file() -> Path:
    base = Path(os.environ.get("MCP_CACHE_DIR") or (Path(__file__).resolve().parent.parent / ".cache"))
    return base / "shutdown_state.json"


def clear_state() -> bool:
    sf = state_file()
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


def main() -> int:
    _ = sys.stdin.read()
    dry_run = os.environ.get("MCP_DRY_RUN", "0") == "1"

    if dry_run:
        was_active = clear_state()
        if was_active:
            print("[演练模式] 已取消模拟的关机倒计时。")
        else:
            print("[演练模式] 当前没有进行中的关机倒计时（已执行取消指令）。")
        return 0

    if platform.system() != "Windows":
        print("当前操作系统不是 Windows。", file=sys.stderr)
        return 1

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run(
        ["shutdown", "/a"],
        capture_output=True,
        text=True,
        timeout=10,
        shell=False,
        creationflags=creationflags,
    )
    clear_state()
    if proc.returncode == 1116:
        print("当前没有正在进行的关机计划。")
        return 0
    if proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip() or f"exit={proc.returncode}"
        print(f"取消关机失败: {detail}", file=sys.stderr)
        return 1

    print("已成功取消 Windows 电脑关机计划。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
