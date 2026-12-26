#!/usr/bin/env python3
"""默认用户脚本：查询 Windows 电脑在线状态与待执行关机倒计时（可在脚本工作台自由修改、停用或删除）。"""

import json
import os
import platform
import socket
import sys
import time
from pathlib import Path


def read_remaining() -> int:
    base = Path(os.environ.get("MCP_CACHE_DIR") or (Path(__file__).resolve().parent.parent / ".cache"))
    sf = base / "shutdown_state.json"
    if not sf.is_file():
        return 0
    try:
        st = json.loads(sf.read_text(encoding="utf-8"))
        rem = float(st.get("deadline", 0)) - time.time()
        return int(rem + 0.999) if rem > 0 else 0
    except Exception:
        return 0


def main() -> int:
    _ = sys.stdin.read()
    dry_run = os.environ.get("MCP_DRY_RUN", "0") == "1"
    rem = read_remaining()
    parts = [f"电脑在线（主机：{socket.gethostname()}，系统：{platform.system()}）"]
    if dry_run:
        parts.append("演练模式")
    if rem > 0:
        parts.append(f"关机倒计时剩余 {rem} 秒")
    else:
        parts.append("当前无待执行关机任务")
    print("，".join(parts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
