#!/usr/bin/env python3
"""默认用户脚本：关闭 Windows 电脑（可在脚本工作台自由修改、停用或删除）。"""

import json
import os
import platform
import subprocess
import sys
import time
from pathlib import Path


def state_file() -> Path:
    base = Path(os.environ.get("MCP_CACHE_DIR") or (Path(__file__).resolve().parent.parent / ".cache"))
    base.mkdir(parents=True, exist_ok=True)
    return base / "shutdown_state.json"


def save_deadline(delay: int, cmd: list[str], dry_run: bool) -> None:
    payload = {
        "deadline": time.time() + max(delay, 1),
        "delay_seconds": delay,
        "command": cmd,
        "dry_run": dry_run,
    }
    state_file().write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def main() -> int:
    raw = sys.stdin.read().strip()
    data = json.loads(raw) if raw else {}
    args = data.get("arguments") or {}

    default_delay = int(os.environ.get("MCP_DEFAULT_DELAY", "5") or "5")
    delay_val = args.get("delay_seconds", default_delay)
    if isinstance(delay_val, bool) or not isinstance(delay_val, (int, float)) or (
        isinstance(delay_val, float) and not delay_val.is_integer()
    ):
        print("参数错误：delay_seconds 必须是 0 到 300 之间的整数。", file=sys.stderr)
        return 1
    delay = int(delay_val)
    if delay < 0 or delay > 300:
        print("参数错误：delay_seconds 必须在 0 到 300 秒之间。", file=sys.stderr)
        return 1

    force = bool(args.get("force", False))
    dry_run = os.environ.get("MCP_DRY_RUN", "0") == "1"

    cmd = ["shutdown", "/s", "/t", str(delay)]
    if force:
        cmd.append("/f")
    cmd.extend(["/c", "ColoPlay Xiaozhi: voice shutdown"])

    if dry_run:
        save_deadline(delay, cmd, True)
        print(f"[演练模式] 已模拟安排电脑在 {delay} 秒后关机，不会真正断电。（命令: {' '.join(cmd)}）")
        return 0

    if platform.system() != "Windows":
        print("当前操作系统不是 Windows，无法执行 shutdown.exe。", file=sys.stderr)
        return 1

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10, shell=False, creationflags=creationflags)
    if proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip() or f"exit={proc.returncode}"
        print(f"关机命令执行失败: {detail}", file=sys.stderr)
        return 1

    save_deadline(delay, cmd, False)
    print(f"已安排 Windows 电脑在 {delay} 秒后关机，如需反悔请说取消关机。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
