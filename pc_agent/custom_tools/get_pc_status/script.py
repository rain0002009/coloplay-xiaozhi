"""默认用户脚本：查询 Windows 电脑在线状态与关机倒计时（极简 Runner 写法，可自由修改或删除）。"""

import json
import platform
import socket
import time
from pathlib import Path


def _read_remaining(ctx) -> int:
    base = Path(ctx.cache_dir) if ctx.cache_dir else (Path.cwd().parent / ".cache")
    sf = base / "shutdown_state.json"
    if not sf.is_file():
        return 0
    try:
        st = json.loads(sf.read_text(encoding="utf-8"))
        rem = float(st.get("deadline", 0)) - time.time()
        return int(rem + 0.999) if rem > 0 else 0
    except Exception:
        return 0


def run(args, ctx):
    rem = _read_remaining(ctx)
    parts = [f"电脑在线（主机：{socket.gethostname()}，系统：{platform.system()}）"]
    if ctx.dry_run:
        parts.append("演练模式")
    if rem > 0:
        parts.append(f"关机倒计时剩余 {rem} 秒")
    else:
        parts.append("当前无待执行关机任务")
    return "，".join(parts)
